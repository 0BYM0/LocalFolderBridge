"""Exercise only local test processes. No user ngrok installation or account is needed."""
import asyncio
import contextlib
import json
import os
import secrets
import sys
import threading
from pathlib import Path

import pytest
import external_agent as agent
from selfcheck import ORIGIN
from vault import SetupError

LOCAL = "http://127.0.0.1:53210"


def test_missing_and_unapproved_executables_never_start(tmp_path):
    bad = tmp_path / "ngrok.exe"
    with pytest.raises(SetupError):
        with agent.verified_executable([bad]):
            pytest.fail("missing executable")
    bad.write_bytes(b"not an ngrok client")
    with pytest.raises(SetupError):
        with agent.verified_executable([bad]):
            pytest.fail("wrong client")


def test_only_the_child_receives_the_token(tmp_path, monkeypatch):
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("NGROK_API_KEY", "unrelated")
    excluded = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NGROK_CONFIG",
                "NGROK_PROXY_URL", "OTEL_EXPORTER_OTLP_ENDPOINT")
    for name in excluded:
        monkeypatch.setenv(name, "https://example.invalid")
    monkeypatch.setenv("GITHUB_TOKEN", "unrelated")
    command = agent.arguments(Path("ngrok.exe"), LOCAL, tmp_path / "agent.yml")
    env = agent.environment(tmp_path, token)
    assert env["NGROK_AUTHTOKEN"] == token
    assert not {"NGROK_API_KEY", "GITHUB_TOKEN", *excluded}.intersection(k.upper() for k in env)
    assert "proxy_url" not in agent.CONFIG and "https://example.invalid" not in str(command)
    options = [arg.split("=", 1)[0] for arg in command if arg.startswith("--")]
    assert options.count("--config") == 1 and not any("proxy" in name for name in options)
    assert command[command.index("--config") + 1] == str(tmp_path / "agent.yml")
    assert token not in str(command) + agent.CONFIG
    assert "--inspect=false" in command and "web_addr: false" in agent.CONFIG
    assert all(k + ": false" in agent.CONFIG for k in ("update_check", "remote_management"))
    with pytest.raises(SetupError):
        agent.arguments(Path("ngrok.exe"), "http://example.invalid", tmp_path / "agent.yml")


def test_only_matching_https_endpoint_announcements_count():
    good = {"msg": "started tunnel", "url": ORIGIN, "addr": LOCAL}
    assert agent.endpoint(good, LOCAL) == ORIGIN
    assert agent.endpoint({**good, "msg": "open config file"}, LOCAL) is None
    for changed in ({"url": ORIGIN.replace("https:", "http:")}, {"url": "https://example.invalid"},
                    {"addr": "http://127.0.0.1:1"}, {"url": ORIGIN + "/extra"}):
        with pytest.raises(SetupError):
            agent.endpoint({**good, **changed}, LOCAL)


@pytest.mark.parametrize("mode", ["normal", "cancel", "lost", "refused", "different"])
def test_child_shutdown_and_output_privacy(mode, monkeypatch, tmp_path):
    token = secrets.token_urlsafe(32)
    other = secrets.token_urlsafe(32)
    baseline = os.environ.get("NGROK_AUTHTOKEN")
    events = threading.Event()
    monkeypatch.setattr(agent, "verified_executable", lambda: contextlib.nullcontext(Path(sys.executable)))
    announce = json.dumps({"msg": "started tunnel", "url": ORIGIN, "addr": LOCAL})
    record = json.dumps({"msg": "failed", "lvl": "eror", "err": other + " ERR_NGROK_105"})
    script = (
        "import os,time,json; assert os.environ.get('NGROK_AUTHTOKEN');"
        "print(json.dumps({'msg':os.environ['NGROK_AUTHTOKEN']}),flush=True);"
    )
    if mode == "refused":
        script += f"print({record!r},flush=True);"
    elif mode != "cancel":
        script += f"print({announce!r},flush=True);"
    if mode == "different":
        second_origin = ORIGIN.replace("https://", "https://other-", 1)
        assert agent.vault.check_origin(second_origin) != ORIGIN
        changed = json.dumps({"msg": "started tunnel", "url": second_origin, "addr": LOCAL})
        script += "time.sleep(.15);" + f"print({changed!r},flush=True);"
    script += "time.sleep(.2)" if mode == "lost" else "time.sleep(20)"
    monkeypatch.setattr(agent, "arguments", lambda exe, *_: [str(exe), "-B", "-c", script])

    async def exercise():
        transport = agent.Agent()
        try:
            task = asyncio.create_task(transport.start(token, LOCAL, events.set))
            await asyncio.sleep(.08)
            if mode == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif mode == "refused":
                with pytest.raises(Exception, match="ERR_NGROK_105") as ex:
                    await asyncio.wait_for(task, 3)
                assert token not in str(ex.value) and other not in str(ex.value)
            else:
                assert await asyncio.wait_for(task, 3) == ORIGIN
                if mode in ("lost", "different"):
                    assert await asyncio.to_thread(events.wait, 3)
                else:
                    assert not events.is_set()
            child = transport.process
            folder = transport.directory.name
        finally:
            await transport.close()
            await transport.close()
        assert child.poll() is not None
        assert not Path(folder).exists()
        assert os.environ.get("NGROK_AUTHTOKEN") == baseline

    asyncio.run(exercise())
