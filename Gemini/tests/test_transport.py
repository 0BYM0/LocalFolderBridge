"""Loopback protocol tests using only a synthetic host, fixtures and in-memory tokens."""

import asyncio
import contextlib
import json
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import vault
from connection import Connection, explain
from endpoint import LocalServer
from filesystem import Denied
from permissions import Permissions
from selfcheck import ORIGIN, REDIRECT, TOOLS, pair_test, request, rpc, run_check


@contextlib.contextmanager
def opened(**kwargs):
    server = LocalServer(gate=Permissions(**kwargs))
    server.start()
    try:
        server.app.activate(ORIGIN)
        yield server
    finally:
        server.stop()


@pytest.fixture(scope="module")
def server():
    with opened(wait=0) as s:
        yield s


def test_full_frozen_path(files):
    steps = run_check(parent=files)
    assert len(steps) == 10 and any("本机摘录" in item for item in steps)
    assert any("侧栏直连" in item for item in steps)
    assert any("短文" in item and "分段计时" in item for item in steps)


@pytest.mark.parametrize(
    "verb,path,headers,expected",
    [
        ("POST", "/mcp", {}, 401),
        ("POST", "/mcp", {"Authorization": "Bearer unknown"}, 401),
        ("POST", "/mcp?access_token=ignored", {}, 400),
        ("GET", "/mcp", {}, 405),
        ("GET", "/pair", {}, 404),
        ("GET", "/files", {}, 404),
        ("POST", "/approve", {}, 404),
        ("POST", "/read_file", {}, 404),
        ("POST", "/token", {"Content-Type": "application/json"}, 415),
        ("POST", "/register", {"Content-Encoding": "gzip"}, 415),
        ("POST", "/finish", {"Content-Type": "application/x-www-form-urlencoded"}, 403),
        ("POST", "/mcp", {"Host": "127.0.0.1"}, 421),
        ("POST", "/mcp", {"Host": "alt.ngrok-free.dev"}, 421),
        ("POST", "/mcp", {"X-Forwarded-Proto": "http"}, 403),
        ("POST", "/mcp", {"X-Forwarded-Proto": "https, http"}, 403),
        ("POST", "/mcp", {"Origin": "null"}, 403),
        ("POST", "/mcp", {"Origin": "https://notgemini.google.com"}, 403),
        ("POST", "/mcp", {"Origin": "https://gemini.google.com.evil.invalid"}, 403),
        ("GET", "/.well-known/oauth-authorization-server", {}, 200),
        ("GET", "/.well-known/oauth-protected-resource/mcp", {}, 200),
        ("GET", "/.well-known/oauth-protected-resource", {}, 200),
        ("GET", "/mcp/.well-known/oauth-authorization-server", {}, 200),
    ],
)
def test_ingress(server, verb, path, headers, expected):
    status, h, _body = request(server, verb, path, {}, headers=headers)
    assert status == expected
    assert h["cache-control"] == "no-store"
    assert h["referrer-policy"] == "no-referrer"
    assert h["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    if status == 401:
        assert (
            f'resource_metadata="{ORIGIN}/.well-known/oauth-protected-resource/mcp"'
            in h["www-authenticate"]
        )
    assert not server.requests
    assert not server.calls


@pytest.mark.parametrize(
    "origin", ["null", "", "https://gemini.google.com", "https://unrelated.invalid"]
)
def test_finish_preserves_origin_validation(server, origin):
    status, h, raw = request(
        server, "POST", "/finish", {"flow": "fake"}, form=True, headers={"Origin": origin}
    )
    assert status == 403 and "来源" in raw.decode()
    assert h["referrer-policy"] == "no-referrer"
    assert "location" not in h


def test_registration_limits(server):
    assert request(server, "POST", "/register", b'{"redirect_uris":[],"redirect_uris":[]}')[0] == 400
    assert request(server, "POST", "/register", b"z" * 32769)[0] == 413
    assert request(server, "POST", "/register", b"[false]")[0] == 400
    assert request(server, "POST", "/token", b"client_id=fake&client_id=duplicate", form=True)[0] == 400
    assert request(server, "GET", "/authorize?foo=" + "f" * 8192)[0] == 400


def test_authenticated_with_gui_decision(files):
    (files / "hello.txt").write_text("fixture only", encoding="utf-8")
    with opened(wait=2) as s:
        result, _ = pair_test(s)
        token = result["access_token"]
        tools = rpc(s, token, "tools/list", {})["tools"]
        assert {v["name"] for v in tools} == TOOLS
        for tool in tools:
            assert tool["inputSchema"]["additionalProperties"] is False
            assert not tool["annotations"]["destructiveHint"]
            assert "noauth" not in str(tool)

        def call(name, **args):
            response = rpc(
                s,
                token,
                "tools/call",
                {"name": name, "arguments": args, "_meta": {"pretendUser": "fake"}},
            )
            return response["structuredContent"]

        assert call("list_files", folder_id="x")["code"] == "expired"
        assert call("open_folder", path=str(files), yes=True)["code"] == "invalid_input"
        assert s.gate.state()[1] is None
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(call, "open_folder", path=str(files))
            end = time.monotonic() + 1.6
            while not s.gate.state()[1] and time.monotonic() < end:
                time.sleep(0.01)
            req = s.gate.state()[1]
            assert req and not s.gate.state()[0]
            s.gate.decide(req.request_id, True)
            key = f.result(timeout=3)["folder_id"]
        assert call("read_file", folder_id=key, path="hello.txt")["text"] == "fixture only"
        assert call("read_file", folder_id=key, path="hello.txt", offset=True)["code"] == "invalid_input"
        assert call("read_file", folder_id=key, path="hello.txt", offset="0")["code"] == "invalid_input"
        s.gate.revoke()
        assert call("read_file", folder_id=key, path="hello.txt")["code"] == "expired"
        s.app.pair.unlink()
        assert request(s, "POST", "/mcp", {}, headers={"Authorization": "Bearer " + token})[0] == 401


def test_slow_approval_resume(files):
    with opened(wait=0) as s:
        tokens, _ = pair_test(s)
        token = tokens["access_token"]

        def call(**args):
            return rpc(s, token, "tools/call", {"name": "open_folder", "arguments": args})[
                "structuredContent"
            ]

        pending = call(path=str(files))
        assert pending["status"] == "waiting_for_local_approval"
        assert s.gate.decide(pending["approval_id"], True)
        ok = call(path=str(files), approval_id=pending["approval_id"])
        assert ok["status"] == "ready"
        s.gate.revoke()
        assert call(path=str(files), approval_id=pending["approval_id"])["code"] == "approval_ended"


def test_compatible_initialization():
    with opened(wait=0) as s:
        tokens, _ = pair_test(s)
        for version in ("2025-11-25", "2025-06-18", "2025-03-26"):
            body = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": version,
                    "capabilities": {},
                    "clientInfo": {"name": "gemini-offline", "version": "1"},
                },
            }
            status, _, raw = request(
                s, "POST", "/mcp", body, headers={"Authorization": "Bearer " + tokens["access_token"]}
            )
            assert status == 200 and json.loads(raw)["result"]["protocolVersion"] == version


class Stub:
    def __init__(self, delay=False):
        self.closes = 0
        self.delay = delay
        self.entered = threading.Event()

    def authtoken(self, key):
        vault.check_token(key)
        return self

    def handle_disconnection(self, fn):
        self.drop = fn
        return self

    def handle_heartbeat(self, fn):
        self.beat = fn
        return self

    async def connect(self):
        self.entered.set()
        if self.delay:
            await asyncio.sleep(7)
        self.beat(1)
        return self

    def http_endpoint(self):
        return self

    def scheme(self, s):
        assert s == "https"
        return self

    async def listen_and_forward(self, url):
        assert url.startswith("http://127.0.0.1:")
        return self

    def url(self):
        return ORIGIN

    async def close(self):
        self.closes += 1


@pytest.mark.parametrize("mode", ["ok", "unknown", "mismatch", "cancel", "drop"])
def test_lifecycle(files, mode):
    events = []
    stub = Stub(delay=mode == "cancel")
    public = files / "public-url.txt"

    def probe(origin, instance):
        assert origin == ORIGIN
        assert instance == c.server.app.probe
        return mode

    c = Connection(
        lambda *e: events.append(e),
        path=files / "state.dpapi",
        public_path=public,
        builder=lambda: stub,
        probe=probe,
    )
    fake = secrets.token_urlsafe(32)
    c.start(fake)
    assert stub.entered.wait(timeout=3)
    if mode == "cancel":
        c.stop()
    if mode not in ("cancel", "mismatch"):
        assert c.connected.wait(timeout=3)
        assert c.checked == (mode == "ok")
        assert public.read_text("ascii").strip() == ORIGIN + "/mcp"
        assert c.pair.status()[0] == "open"
        with pytest.raises(Denied):
            c.server.gate.preauthorize(str(files))
        pair_test(c.server)
        c.server.gate.preauthorize(str(files))
        if mode == "drop":
            stub.drop("host", fake)
        else:
            c.stop()
        assert not c.server.gate.state()[2]
    c.thread.join(timeout=4)
    assert not c.thread.is_alive()
    assert not public.exists()
    assert "_ended" == events[-1][0] and fake not in str(events)
    assert not c.connected.is_set()
    if mode != "cancel":
        assert stub.closes == 2


@pytest.mark.parametrize(
    "url",
    [
        "https://foo.invalid",
        "http://demo.ngrok-free.dev",
        ORIGIN + "/mcp",
        ORIGIN + "?name=x",
        ORIGIN + "@example.invalid",
        ORIGIN + "/",
        None,
    ],
)
def test_unexpected_origin(url):
    with pytest.raises(vault.SetupError):
        vault.check_origin(url)


@pytest.mark.parametrize("failure", ["during_probe", "worker_exit", "bad_public", "stale_beat"])
def test_failure_always_ends_and_revokes(failure, files):
    stub, events = Stub(), []
    public = files / "public-url.txt"
    def probe(*args):
        if failure == "during_probe":
            stub.drop("private", "must-never-appear")
        return "ok"
    c = Connection(
        lambda *args: events.append(args), path=files / "paired.dpapi",
        public_path=public, builder=lambda: stub, probe=probe,
    )
    c.start(secrets.token_urlsafe(32))
    try:
        if failure != "during_probe":
            assert c.connected.wait(4)
            pair_test(c.server)
            c.server.gate.preauthorize(str(files))
            if failure == "worker_exit":
                c.server.server.should_exit = True
            elif failure == "stale_beat":
                c.last_beat = time.monotonic() - 180
            elif failure == "bad_public":
                public.write_bytes(b"\xffinvalid")
                c.stop()
        c.thread.join(2.5)
        assert not c.thread.is_alive()
        assert not c.connected.is_set() and not any(c.server.gate.state()[:3])
        assert events[-1][0] == "_ended" and "must-never-appear" not in str(events)
        if failure == "during_probe":
            assert ("_connected",) not in events
        if failure != "bad_public":
            assert events[-1][1]
        else:
            assert public.read_bytes() == b"\xffinvalid"
    finally:
        c.stop()
        c.thread.join(5)


@pytest.mark.parametrize(
    "arg",
    [
        "",
        "sk-" + "a" * 62,
        "AIza" + "b" * 40,
        "ngrok config add-authtoken " + "a" * 42,
        "https://example.invalid/",
        "tunnel_" + "x" * 52,
    ],
)
def test_no_other_services(arg):
    with pytest.raises(vault.SetupError):
        vault.check_token(arg)


def test_no_echo():
    sample = secrets.token_urlsafe(52)
    assert sample not in explain(RuntimeError("ngrok ERR_NGROK_105 Failed: " + sample))
    assert sample not in explain(ValueError("secret=" + sample))
    assert sample not in explain(ValueError("connect " + sample))
    assert REDIRECT not in explain(ValueError(REDIRECT))


def test_broken_tls_runtime_fails_before_any_network(monkeypatch):
    import connection

    def missing():
        raise FileNotFoundError("synthetic missing TLS data")

    monkeypatch.setattr(connection.ssl, "create_default_context", missing)
    with pytest.raises(vault.SetupError, match="HTTPS"):
        connection.health_client()
    events = []
    called = []
    c = Connection(
        lambda *a: events.append(a), path=None, public_path=None, builder=lambda: called.append(1)
    )
    c.start(secrets.token_urlsafe(32))
    c.thread.join(timeout=3)
    assert not called and not c.connected.is_set()
    assert events[-1][0] == "_ended" and "HTTPS" in events[-1][1]
    assert "synthetic missing" not in str(events)


def test_https_verification_required(monkeypatch):
    import connection

    ctx = connection.ssl.create_default_context()
    ctx.check_hostname = False
    monkeypatch.setattr(connection.ssl, "create_default_context", lambda: ctx)
    with pytest.raises(vault.SetupError, match="HTTPS"):
        connection.health_client()


@pytest.mark.parametrize("mode", ["paired", "unpaired", "unknown"])
def test_existing_binding_only(files, mode):
    from filesystem import validate_root
    from unittest.mock import patch
    from pairing import Pairing
    stub = Stub()
    events = []
    c = Connection(lambda *a: events.append(a), path=None, public_path=None,
                   builder=lambda:stub, probe=lambda *a: "unknown" if mode=="unknown" else "ok")
    original = Pairing.__init__
    def load_pair(self, *a, **kw):
        original(self,*a,**kw)
        if mode != "unpaired":
            self.gate.bind("fixture")
            self.bound = {"owner":"fixture","refresh_until":time.time()+100}
    gate = c.server.gate
    gate.prepare_session([validate_root(str(files))], verified=True)
    try:
        with patch.object(Pairing,"__init__",load_pair):
            c.start(secrets.token_urlsafe(32))
            if mode == "paired":
                assert c.connected.wait(3)
                assert gate.session_roots()
                stub.drop()
            c.thread.join(2)
            assert not c.connected.is_set()
            assert not gate.session_roots()
            assert (("_connected",) in events) == (mode=="paired")
    finally:
        c.stop()
        c.thread.join(3)
