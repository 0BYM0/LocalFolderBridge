"""No real credentials or upstream traffic. The proxy listener never forwards requests."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import tunnel


@pytest.fixture
def internet(monkeypatch):
    for variable in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"):
        monkeypatch.delenv(variable, raising=False)
    proxy = {"https": "http://127.0.0.1:1080/"}
    monkeypatch.setattr(tunnel.urllib.request, "getproxies_registry", lambda: proxy)
    monkeypatch.setattr(tunnel.urllib.request, "proxy_bypass_registry", lambda host: False)
    return proxy


def test_private_proxy_with_no_global_change(internet):
    env = tunnel.child_env("fake", "fake")
    assert env["FOLDERBRIDGE_WINDOWS_PROXY"] == "http://127.0.0.1:1080"
    assert "HTTPS_PROXY" not in env and "HTTPS_PROXY" not in os.environ
    assert "FOLDERBRIDGE_WINDOWS_PROXY" not in tunnel.child_env("fake", "fake", offline=True)


@pytest.mark.parametrize(
    "address",
    [
        "socks4://host:1080",
        "https://user:pass@host:3128",
        "file:///C:/untrusted",
        "http://host:12345/mcp",
        "https://host:65536",
        "https://not a host",
        "http://host:0",
    ],
)
def test_ignore_unsupported_registry_values(internet, address):
    internet["https"] = address
    assert not tunnel.windows_proxy()


def test_honor_proxy_exceptions_and_environment(internet, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://my-proxy.invalid:1080")
    assert not tunnel.windows_proxy()
    assert tunnel.child_env("mock", "mock")["HTTPS_PROXY"] == "http://my-proxy.invalid:1080"
    monkeypatch.delenv("HTTPS_PROXY")
    monkeypatch.setenv("NO_PROXY", ".openai.com")
    assert not tunnel.windows_proxy()
    monkeypatch.delenv("NO_PROXY")
    monkeypatch.setattr(
        tunnel.urllib.request, "proxy_bypass_registry", lambda host: host == "api.openai.com"
    )
    assert not tunnel.windows_proxy()


def test_network_failure_explained_after_repeated_errors(monkeypatch):
    state = {"failure_category": "network_error", "consecutive_failures": 2}
    info = {"component": "control-plane", "status": "degraded", "details": state}
    monkeypatch.setattr(tunnel, "_health", lambda *_: json.dumps(info).encode())
    assert not tunnel.ready("unused")
    state["consecutive_failures"] = 3
    with pytest.raises(tunnel.TunnelError, match="代理"):
        tunnel.ready("unused")
    state["last_success"] = "earlier"
    assert not tunnel.ready("unused")


def test_official_client_routes_only_control_requests_via_windows_proxy(internet, files, monkeypatch):
    seen = []
    request = threading.Event()

    class Mock(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            seen.append(
                (self.path, self.headers.get("Authorization"), self.headers.get("X-FolderBridge-Key"))
            )
            self.send_error(502)
            request.set()

        def log_message(self, *args):
            return

    real_profile = tunnel.profile

    def redirect(folder, url, tid):
        args = real_profile(folder, url, tid)
        yaml = folder / "bridge.yaml"
        value = yaml.read_text(encoding="utf8")
        yaml.write_text(
            value.replace("https://api.openai.com", "https://control.invalid"), encoding="utf8"
        )
        return args

    monkeypatch.setattr(tunnel, "profile", redirect)
    with ThreadingHTTPServer(("127.0.0.1", 0), Mock) as mock:
        internet["https"] = f"http://127.0.0.1:{mock.server_port}"
        thread = threading.Thread(target=mock.serve_forever, daemon=True)
        thread.start()
        events = []
        conn = tunnel.Connection(lambda *e: events.append(e))
        try:
            conn.start("tunnel_" + "7" * 32, "sk-" + "offline-example" * 2)
            assert request.wait(timeout=12), events
            assert set(seen) == {("control.invalid:443", None, None)}
            assert not conn.connected.is_set()
        finally:
            conn.stop()
            conn.thread.join(8)
            mock.shutdown()
        assert not conn.thread.is_alive()
