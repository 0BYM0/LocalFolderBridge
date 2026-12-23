"""No Platform calls. All transports are loopback and use disposable mock values."""

import asyncio
import concurrent.futures
import contextlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
import tunnel
from endpoint import LocalServer, PrivateApp
from permissions import Permissions
from selfcheck import TOOLS, rpc, run_check


def test_private_profile(files, monkeypatch):
    marker = "test-marker-for-key"
    monkeypatch.setenv("OPENAI_API_KEY", marker)
    monkeypatch.setenv("CONTROL_PLANE_BASE_URL", "https://other.invalid")
    monkeypatch.setenv("MCP_COMMAND", "should-never-be-used")
    monkeypatch.setenv("ADMIN_UI_ENABLED", "true")
    for name in ("TRACING_ENABLED", "TRACING_FILE", "OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_SDK_DISABLED"):
        monkeypatch.setenv(name, marker)
    env = tunnel.child_env("offline", "private-local")
    assert not any(k.upper().startswith(("TRACING_", "OTEL_")) for k in env)
    assert env["CONTROL_PLANE_API_KEY"] == "offline" and env["FOLDERBRIDGE_HEADER"] == "private-local"
    assert not {"OPENAI_API_KEY", "CONTROL_PLANE_BASE_URL", "MCP_COMMAND", "ADMIN_UI_ENABLED"} & set(env)
    tunnel.profile(files, "http://127.0.0.1:23456/mcp", tunnel.DEMO_ID)
    config = (files / "bridge.yaml").read_text(encoding="utf-8")
    assert marker not in config and "private-local" not in config
    assert "env:CONTROL_PLANE_API_KEY" in config and "https://api.openai.com" in config
    assert "env:FOLDERBRIDGE_HEADER" in config
    assert "admin_ui:\n  enabled: false\n" in config
    assert "tracing:\n  enabled: false\n" in config
    with pytest.raises(tunnel.TunnelError):
        tunnel.profile(files, "http://other.invalid/mcp", tunnel.DEMO_ID)


@pytest.mark.parametrize("method", ["POST", "GET"])
def test_private_headers_stop_at_the_gateway(method):
    forwarded, replies, reads = [], [], []
    body = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'

    async def app(scope, receive, send):
        forwarded.append(scope["headers"])
        if method == "POST":
            assert (await receive())["body"] == body

    async def receive():
        reads.append(1)
        return {"type": "http.request", "body": body}

    async def send(message):
        if "status" in message:
            replies.append(message["status"])

    server = SimpleNamespace(streamable_http_app=lambda **options: app)
    guard = PrivateApp(server, "temporary", 12345, lambda *args: None)
    protocol = [
        (b"host", b"127.0.0.1:12345"), (b"content-type", b"application/json"),
        (b"accept", b"application/json"), (b"content-length", str(len(body)).encode()),
        (b"mcp-protocol-version", b"2025-06-18"), (b"mcp-session-id", b"mock"),
        (b"last-event-id", b"1"), (b"mcp-method", b"ping"),
    ]
    private = [(key, b"not-for-mcp") for key in (
        b"authorization", b"proxy-authorization", b"cookie", b"baggage", b"traceparent", b"tracestate",
    )]
    scope = dict(type="http", method=method, path="/mcp", query_string=b"")
    key = (b"x-folderbridge-key", b"temporary")
    refused = ([], [(key[0], b"wrong")], [key, key], [key, (b"X-FolderBridge-Key", b"other")],
               [key, (b"Origin", b"https://example.invalid")], [key, (b"Host", b"other.invalid")])
    for auth in refused:
        asyncio.run(guard(dict(scope, headers=protocol + private + auth), receive, send))
    assert replies == [404] * len(refused) and not forwarded and not reads
    headers = protocol + private + [key]
    asyncio.run(guard(dict(scope, headers=headers), receive, send))
    assert forwarded == [protocol]
    assert headers == protocol + private + [key]
    assert len(reads) == int(method == "POST")


def test_dpapi_and_admin_key_denial(files):
    path = files / "local.dpapi"
    tid = "tunnel_" + "0" * 31 + "1"
    key = "sk-" + "offline-test-value" * 2
    with pytest.raises(tunnel.TunnelError):
        tunnel.remember(tid, "sk-admin-" + "0" * 24, path)
    with pytest.raises(tunnel.TunnelError):
        tunnel.remember(tunnel.DEMO_ID, key, path)
    tunnel.remember(tid, key, path)
    assert key.encode() not in path.read_bytes()
    assert tunnel.recall(path) == (tid, key)
    tunnel.forget(path)
    assert tunnel.recall(path) == ("", "")


def test_all_actions_via_official_in_memory_proxy(files):
    assert len(run_check(parent=files)) == 6
    assert not list(files.iterdir())


def test_sdk_requests_manual_approval_and_stop(files):
    (files / "问题.txt").write_text("人工检查已通过", encoding="utf8")
    server = LocalServer(gate=Permissions(wait=4))
    server.start()
    try:
        url = server.url
        key = server.key
        assert rpc(url, "tools/list", {}, key, {"Host": "not-local.invalid"}, True) == 404
        assert rpc(url, "tools/list", {}, "wrong", plain=True) == 404
        assert rpc(url + "?x=1", "tools/list", {}, key, plain=True) == 404
        assert rpc(url + "/admin", "tools/list", {}, key, plain=True) == 404
        actions = rpc(url, "tools/list", {}, key)["tools"]
        assert {t["name"] for t in actions} == TOOLS
        for t in actions:
            assert not t["annotations"]["openWorldHint"] and not t["annotations"]["destructiveHint"]
            assert t["annotations"]["readOnlyHint"] == (t["name"] not in ("open_folder", "close_folder"))
            assert "ctx" not in t["inputSchema"]["properties"]
            assert t["inputSchema"]["additionalProperties"] is False

        def call(name, **kw):
            return rpc(url, "tools/call", {"name": name, "arguments": kw}, key)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            req = pool.submit(call, "open_folder", path=str(files))
            for _ in range(150):
                ticket = server.gate.state()[1]
                if ticket:
                    break
                time.sleep(0.01)
            assert ticket and server.gate.state()[0] is None
            assert call("list_files", folder_id="untrusted")["isError"]
            server.gate.decide(ticket.request_id, True)
            folder_id = req.result(timeout=3)["structuredContent"]["folder_id"]
        assert (
            call("read_file", folder_id=folder_id, path="问题.txt")["structuredContent"]["text"]
            == "人工检查已通过"
        )
        assert call("read_file", folder_id=folder_id, path="问题.txt", max_chars=999999)["isError"]
        assert call("read_file", folder_id=folder_id, path="问题.txt", offset=-2)["isError"]
        assert call("list_files", folder_id=folder_id, limit=0)["isError"]
        assert call("list_files", folder_id=folder_id, recursive="false")["isError"]
        assert call("read_file", folder_id=folder_id, path="问题.txt", unexpected=True)["isError"]
        assert call("list_files", folder_id=folder_id)["structuredContent"]["entries"]
    finally:
        server.stop()
    assert not server.thread.is_alive()
    assert server.gate.state()[0] is None
    assert server.socket.fileno() == -1


def test_simulator_rejects_invalid_second_client(files, monkeypatch):
    """A second client with a dummy key must not pass based on /readyz alone."""
    seed = LocalServer().start()
    fake_key = "sk-" + "offline-sample" * 3
    connection = None
    try:
        with tunnel.offline_proxy(seed, files):
            metadata = json.loads(next(files.glob("fb-test-*/test.json")).read_text(encoding="utf8"))
            cp = metadata["control_plane_base_url"]
            assert re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}", cp)
            original_profile = tunnel.profile
            original_env = tunnel.child_env

            def redirect(folder, url, tid):
                args = original_profile(folder, url, tunnel.DEMO_ID)
                return [*args, "--control-plane.base-url", cp]

            monkeypatch.setattr(tunnel, "profile", redirect)
            monkeypatch.setattr(
                tunnel, "child_env", lambda key, local_key: original_env(key, local_key, offline=True)
            )
            events = []
            connection = tunnel.Connection(lambda *ev: events.append(ev))
            connection.start("tunnel_" + "1" * 32, fake_key)
            connection.thread.join(timeout=12)
            assert not connection.thread.is_alive()
            assert not connection.connected.is_set()
            assert all(e[0] != "_connected" and fake_key not in str(e) for e in events)
            assert events[-1][0] == "_ended" and "401" in events[-1][1]
    finally:
        if connection is not None:
            connection.stop()
        seed.stop()


@pytest.mark.parametrize("retry", [False, True], ids=["normal", "single-503-long-poll"])
def test_successful_poll_then_shutdown(monkeypatch, retry):
    polls = []
    recovered = threading.Event()

    class ControlPlane(BaseHTTPRequestHandler):
        def do_GET(self):
            with contextlib.suppress(ConnectionError):
                if self.path.split("?")[0].endswith("/poll"):
                    polls.append(time.monotonic())
                    n = len(polls)
                    if retry and n == 2:
                        connection.connected.wait(10)
                        self.send_response(503)
                    else:
                        # This is the real CLI's default wait, longer than the old watchdog.
                        time.sleep(30 if retry and n == 3 else 0.2)
                        self.send_response(204)
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.end_headers()
                    self.wfile.write(
                        json.dumps(
                            {"id": tunnel.DEMO_ID, "name": "local fixture", "object": "tunnel"}
                        ).encode()
                    )

        def log_message(self, *a):
            pass

    events = []
    key = "sk-" + "offline-demo" * 3
    def record(*event):
        events.append(event)
        if event[0] == "_recovered":
            recovered.set()

    connection = tunnel.Connection(record)
    original_profile = tunnel.profile
    original_env = tunnel.child_env
    paths = []
    with ThreadingHTTPServer(("127.0.0.1", 0), ControlPlane) as mock:
        web = threading.Thread(target=mock.serve_forever, daemon=True)
        web.start()
        try:

            def redirect(folder, url, tid):
                args = original_profile(folder, url, tunnel.DEMO_ID)
                paths.append(folder / "health.url")
                return [*args, "--control-plane.base-url", f"http://127.0.0.1:{mock.server_port}"]

            monkeypatch.setattr(tunnel, "profile", redirect)
            monkeypatch.setattr(
                tunnel, "child_env", lambda k, local_key: original_env(k, local_key, offline=True)
            )
            connection.start("tunnel_" + "1" * 32, key)
            assert connection.connected.wait(12), events
            assert connection.server.requests >= 1 and not connection.server.calls
            assert len(paths) == 1
            url = paths[0].read_text(encoding="utf8").strip()
            if retry:
                assert recovered.wait(44), events
                assert len(polls) >= 4 and polls[3] - polls[2] >= 29
                assert ("_recovering", "http_503") in events
                assert connection.connected.is_set()
            assert tunnel.ready(url)
            steps = ["_phase", "_phase", "_phase", "_connected"]
            if retry:
                steps += ["_recovering", "_recovered"]
            assert [e[0] for e in events if e[0].startswith("_")] == steps
            assert all(key not in str(e) for e in events)
        finally:
            connection.stop()
            connection.thread.join(timeout=8)
            mock.shutdown()
        assert not connection.thread.is_alive()
        assert not connection.connected.is_set() and not paths[0].exists()
        assert events[-1] == ("_ended", "")


@pytest.mark.parametrize("code", [401, 403, 404, 407, 426])
def test_readiness_error_codes(monkeypatch, code):
    value = {
        "component": "control-plane",
        "status": "degraded",
        "details": {"http_status": code, "consecutive_failures": 1},
    }
    monkeypatch.setattr(
        tunnel, "_health", lambda u, p: json.dumps(value).encode() if "control-plane" in p else b"ok"
    )
    with pytest.raises(tunnel.TunnelError, match=str(code)):
        tunnel.ready("http://127.0.0.1:1234")


def test_rate_limit_is_not_ready_but_retryable(monkeypatch):
    value = {"component": "control-plane", "status": "degraded",
             "details": {"http_status": 429, "consecutive_failures": 1}}
    monkeypatch.setattr(tunnel, "_health", lambda *_: json.dumps(value).encode())
    assert not tunnel.ready("http://127.0.0.1:1234")


def test_unobserved_first_poll_not_ready(monkeypatch):
    value = {"component": "control-plane", "status": "unknown", "details": {"consecutive_failures": 0}}
    monkeypatch.setattr(
        tunnel, "_health", lambda u, p: json.dumps(value).encode() if "control-plane" in p else b"ok"
    )
    assert not tunnel.ready("http://127.0.0.1:1234")
