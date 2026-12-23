"""Offline startup, persistence, and lifecycle regression checks."""

import contextlib
import json
import threading
import uuid
from types import SimpleNamespace

import desktop
from instance import first_instance
import pytest
import tunnel
from filesystem import Denied
from permissions import Permissions

IDENT = "tunnel_" + "u" * 32
KEY = "sk-" + "u" * 38


def test_one_interactive_copy_per_windows_session():
    name = "Local\\FolderBridge-test-" + uuid.uuid4().hex
    with first_instance(name) as first:
        assert first
        with first_instance(name) as second:
            assert not second
    with first_instance(name) as after_exit:
        assert after_exit


def test_saved_login_loads_without_connecting_or_restoring_grants(monkeypatch, files, tk_window):
    monkeypatch.setattr(desktop, "recall", lambda: (IDENT, KEY))
    monkeypatch.setattr(desktop, "Connection", lambda *a: pytest.fail("auto connect"))
    root = tk_window
    ui = desktop.Desktop(root)
    assert root.title().startswith("LocalFolderBridge  ·  Tunnel")
    assert ui.loaded_saved and ui.save.get() and ui.key.get() == KEY
    assert ui.tid.get() == IDENT and ui.connection is None
    assert ui.key_entry.cget("show")
    assert "本次连接持续只读" in ui.msg.cget("text")
    assert not ui.session.opened and not ui.session.selection.roots
    clock = [30]
    gate = Permissions(wait=0, clock=lambda: clock[0])
    ui.connection = SimpleNamespace(
        connected=threading.Event(), server=SimpleNamespace(gate=gate, calls=0)
    )
    ui.connection.connected.set()
    gate.preauthorize(str(files))
    ui.refresh()
    assert "5 分钟" in ui.hint.cget("text")
    clock[0] += 301
    ui.refresh()
    assert ui.copy_btn.cget("state") == "disabled"
    assert "默认只读" in ui.hint.cget("text")
    gate.preauthorize(str(files))
    gate.request(str(files), "demo")
    ui.refresh()
    assert "追问" in ui.hint.cget("text")
    clock[0] += 3601
    ui.refresh()
    assert "追问" not in ui.hint.cget("text")
    assert "当前未共享" in ui.share_heading.cget("text")


def test_late_success_after_drop_does_not_update_saved_login(monkeypatch):
    monkeypatch.setattr(desktop, "remember", lambda *a: pytest.fail("stale save"))
    conn = SimpleNamespace(connected=threading.Event(), stop_event=threading.Event())
    desktop.Desktop.on_connected(SimpleNamespace(connection=conn))


@pytest.mark.parametrize("bad", [(None, KEY), (IDENT, []), (IDENT, 12)])
def test_prevent_invalid_login_types(bad):
    with pytest.raises(tunnel.TunnelError):
        tunnel.validate_login(*bad)


def test_disk_error_keeps_previous_login_and_cleans_partial_write(files, monkeypatch):
    path = files / "test.dpapi"
    tunnel.remember(IDENT, KEY, path)

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(tunnel.os, "fsync", fail)
    with pytest.raises(OSError):
        tunnel.remember(IDENT, KEY + "b", path)
    assert tunnel.recall(path) == (IDENT, KEY)
    assert list(files.iterdir()) == [path]


@pytest.fixture
def supervision(monkeypatch):
    """Stub processes and the local probe, keeping real health checks and lifecycle."""
    events, clock = [], [0]
    c = tunnel.Connection(lambda *args: events.append(args))
    monkeypatch.setattr(tunnel, "verify_client", lambda: None)
    monkeypatch.setattr(tunnel, "child_env", lambda *_: {})
    monkeypatch.setattr(tunnel, "profile", lambda *_: [])
    monkeypatch.setattr(tunnel, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(c, "_doctor", lambda *_: None)
    monkeypatch.setattr(c.server, "start", lambda: None)
    c.server.key, c.server.url = "local", "http://127.0.0.1"
    c.server.thread = SimpleNamespace(is_alive=lambda: True)
    c.server.gate.clock = lambda: clock[0]
    c.server.stop = lambda: None
    proc = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(tunnel, "child", lambda *_: contextlib.nullcontext(proc))
    state = SimpleNamespace(
        events=events, connection=c, proc=proc, clock=clock, step=lambda now: None,
        sample=lambda now: good("first"), ready=True, limit=200,
    )

    def health(_, path):
        if path == "/readyz":
            return b"ready" if state.ready else None
        sample = state.sample(clock[0])
        return json.dumps(sample).encode() if sample is not None else None

    def wait(seconds):
        state.step(clock[0])
        clock[0] += seconds
        if clock[0] > state.limit:
            c.stop()

    monkeypatch.setattr(tunnel, "_health", health)
    monkeypatch.setattr(c.stop_event, "wait", wait)
    return state


def good(stamp):
    return {"component": "control-plane", "status": "ok",
            "details": {"last_success": stamp, "consecutive_failures": 0}}


def failed(code=None):
    return {"component": "control-plane", "status": "degraded", "details": {
        "last_success": "first", "consecutive_failures": 1,
        "failure_category": "http_error" if code else "network_error", "http_status": code,
    }}


@pytest.mark.parametrize("fault", ["brief", "worker", "client", "cleanup", "cancel"])
def test_tunnel_supervision_and_no_unexpected_restart(supervision, files, fault):
    rig = supervision
    c, events, clock = rig.connection, rig.events, rig.clock
    c.server.thread = SimpleNamespace(is_alive=lambda: not (fault == "worker" and clock[0] > 0))

    def finish():
        if fault == "cleanup":
            raise OSError("socket closed")

    c.server.stop = finish
    rig.proc.poll = lambda: 1 if fault == "client" and clock[0] > 0 else None

    def step(now):
        if now == 0 and fault != "cancel":
            c.server.gate.preauthorize(str(files))

    def sample(now):
        if fault == "cancel":
            c.stop()
        return good(str(now)) if now == 0 or now >= 6 else failed()

    rig.step, rig.sample, rig.limit = step, sample, 8
    c._run(IDENT, KEY)
    kinds = [e[0] for e in events]
    assert kinds.count("_connected") == (0 if fault == "cancel" else 1)
    assert kinds[-1] == "_ended" and not c.connected.is_set()
    assert not any(c.server.gate.state()[:3])
    assert KEY not in str(events)
    if fault in ("client", "worker"):
        assert events[-1][1] and clock[0] < 24
    if fault == "brief":
        assert kinds.count("_recovering") == kinds.count("_recovered") == 1


@pytest.mark.parametrize("failure", [failed(), failed(503), failed(429), None, {"status": "ok"}])
def test_retry_lasts_through_long_poll_without_renewing_grant(supervision, files, failure):
    rig = supervision
    c, seen = rig.connection, []
    gate = c.server.gate

    def step(now):
        if now == 0:
            gate.preauthorize(str(files))
            ident = gate.request(str(files), "one")["folder_id"]
            seen.append(gate.get(ident, "one"))
        if now >= 34:
            seen.append(gate.get(seen[0].key, "one"))
            c.stop()

    rig.sample = lambda now: good("first") if not now else failure if now < 34 else good("next")
    rig.step = step
    c._run(IDENT, KEY)
    assert len(seen) == 2 and seen[0] is seen[1] and seen[1].until == 3600
    transitions = [e[0] for e in rig.events if e[0].startswith("_") and e[0] != "_phase"]
    assert transitions == ["_connected", "_recovering", "_recovered", "_ended"]
    assert rig.events[-1][1] == ""
    assert not any(gate.state()[:3])


@pytest.mark.parametrize("code", [401, 403, 404, 407, 426])
def test_terminal_rejection_while_retrying_clears_state(supervision, code, files):
    rig = supervision
    c = rig.connection
    rig.sample = lambda now: good("first") if not now else failed() if now < 4 else failed(code)
    rig.step = lambda now: c.server.gate.preauthorize(str(files)) if not now else None
    c._run(IDENT, KEY)
    assert rig.clock[0] == 4 and str(code) in rig.events[-1][1]
    assert not any(c.server.gate.state()[:3]) and not c.connected.is_set()
    assert KEY not in str(rig.events)


def test_no_recovery_from_repeated_old_success_or_missing_ready(supervision):
    rig = supervision

    def sample(now):
        rig.ready = not (6 <= now < 10)
        if now == 2:
            return failed()
        return good("first" if now < 6 else "second")

    rig.limit, rig.sample = 12, sample
    times = []
    rig.step = lambda now: times.append(now) if ("_recovered" in [e[0] for e in rig.events]) else None
    rig.connection._run(IDENT, KEY)
    assert times and min(times) >= 10


def test_initial_connection_has_a_deadline(supervision):
    rig = supervision
    rig.sample = lambda now: None
    rig.connection._run(IDENT, KEY)
    assert 60 < rig.clock[0] < 80 and not rig.connection.connected.is_set()
    assert not any(e[0] == "_connected" for e in rig.events)
    assert rig.events[-1][0] == "_ended" and rig.events[-1][1]


def test_user_stop_during_network_retry_is_final(supervision):
    rig = supervision
    rig.sample = lambda now: good("first") if not now else failed(429)
    rig.step = lambda now: rig.connection.stop() if now >= 20 else None
    rig.connection._run(IDENT, KEY)
    assert 20 <= rig.clock[0] <= 23
    assert rig.events[-1] == ("_ended", "")
    assert not any(e[0] == "_recovered" for e in rig.events)


@pytest.mark.parametrize("mode", ["active", "pending", "pre"])
@pytest.mark.parametrize("stall", ["fail", "frozen", "suspend"])
def test_no_old_access_during_or_after_long_outage(supervision, files, mode, stall):
    rig = supervision
    c = rig.connection
    gate = c.server.gate
    gate.wait = 0
    path = str(files)
    old, checks = [], []

    def sample(now):
        if now >= 110:
            return good("fresh")
        return failed() if now and stall == "fail" else good("first")

    def step(now):
        if not now:
            if mode == "pending":
                old.append(gate.request(path, "a")["approval_id"])
            else:
                gate.preauthorize(path)
                if mode == "active":
                    old.append(gate.request(path, "a")["folder_id"])
            if stall == "suspend":
                # A command can arrive after sleep before the next GUI or health tick.
                rig.clock[0] = 108
                with pytest.raises(Denied):
                    gate.request(path, "a")
                assert not any(gate.state()[:3])
                checks.append("cleared")
        if now == 88:
            assert any(gate.state()[:3])
        if now == 90:
            assert not any(gate.state()[:3])
            with pytest.raises(Denied):
                gate.preauthorize(path)
            with pytest.raises(Denied):
                gate.request(path, "a")
            checks.append("cleared")
        if now >= 110:
            assert c.connected.is_set() and not any(gate.state()[:3])
            if mode == "active":
                with pytest.raises(Denied):
                    gate.get(old[0], "a")
            if mode == "pending":
                assert not gate.decide(old[0], True)
                with pytest.raises(Denied):
                    gate.request(path, "a", old[0])
            assert gate.request(path, "a")["status"] == "waiting_for_local_approval"
            checks.append("new request only")
            c.stop()

    rig.step, rig.sample = step, sample
    c._run(IDENT, KEY)
    assert checks == ["cleared", "new request only"]
    kinds = [e[0] for e in rig.events]
    assert kinds.count("_access_paused") == 1 and kinds.count("_recovered") == 1
    assert kinds.index("_access_paused") < kinds.index("_recovered")


def test_delayed_first_access_after_sleep_drops_grant_before_monitor(supervision, files):
    rig = supervision
    c = rig.connection
    gate = c.server.gate
    checked = []

    def step(now):
        gate.preauthorize(str(files))
        key = gate.request(str(files), "a")["folder_id"]
        grant = gate.get(key, "a")
        rig.clock[0] += 95
        with pytest.raises(Denied):
            gate.get(key, "a")
        with pytest.raises(Denied):
            gate.check(grant)
        checked.append(True)
        c.stop()

    rig.step = step
    c._run(IDENT, KEY)
    assert checked == [True]


def test_healthy_polls_do_not_extend_directory_lifetime(supervision, files):
    rig = supervision
    gate = rig.connection.server.gate
    gate.minutes = 2
    seen = []

    def step(now):
        if not now:
            gate.preauthorize(str(files))
            seen.append(gate.request(str(files), "a")["folder_id"])
        if now == 118:
            assert gate.get(seen[0], "a")
        if now == 120:
            with pytest.raises(Denied):
                gate.get(seen[0], "a")
            seen.append("expired")
            rig.connection.stop()

    rig.step, rig.sample = step, lambda now: good(str(int(now / 30)))
    rig.connection._run(IDENT, KEY)
    assert seen[-1] == "expired" and not any(e[0] == "_access_paused" for e in rig.events)


def test_loss_of_last_success_metadata_cannot_end_established_session(supervision):
    rig = supervision
    outage = failed()
    outage["details"].pop("last_success")
    outage["details"]["consecutive_failures"] = 4
    rig.sample = lambda now: good("a") if now == 0 else outage if now < 40 else good("b")
    rig.limit = 42
    rig.connection._run(IDENT, KEY)
    assert ("_recovering", "network") in rig.events and ("_recovered",) in rig.events
    assert rig.events[-1] == ("_ended", "")


def test_withdrawal_during_retry_is_permanent(supervision, files):
    rig = supervision
    gate = rig.connection.server.gate
    seen = []

    def step(now):
        if now == 0:
            gate.preauthorize(str(files))
            seen.append(gate.request(str(files), "a")["folder_id"])
        if now == 4:
            gate.revoke()
        if now == 32:
            with pytest.raises(Denied):
                gate.get(seen[0], "a")
            seen.append("closed")
            rig.connection.stop()

    rig.sample = lambda now: good("a") if not now else failed() if now < 30 else good("b")
    rig.step = step
    rig.connection._run(IDENT, KEY)
    assert seen[-1] == "closed" and ("_recovered",) in rig.events


def test_continuous_supervision(supervision, files):
    from filesystem import validate_root
    rig = supervision
    c = rig.connection
    gate = c.server.gate
    gate.prepare_session([validate_root(str(files))], verified=True)
    traces = []
    def step(now):
        traces.append((len(gate.session_roots()), gate.session_paused))
        if now >= 6:
            c.stop()
    rig.step = step
    rig.sample = lambda n: good(str(n)) if n == 0 or n >= 6 else failed()
    c._run(IDENT, KEY)
    assert traces == [(1,False),(1,True),(1,True),(1,False)]
    assert not gate.session_roots()


def test_stop_before_client_cleanup(supervision, files, monkeypatch):
    from filesystem import validate_root
    rig = supervision
    c = rig.connection
    gate = c.server.gate
    gate.prepare_session([validate_root(str(files))], verified=True)
    rig.sample = lambda n: good(str(n)) if n == 0 else failed(401)
    log = []

    @contextlib.contextmanager
    def exiting(*args):
        try:
            yield rig.proc
        finally:
            log.append((c.connected.is_set(), bool(gate.session_roots())))

    monkeypatch.setattr(tunnel, "child", exiting)
    c._run(IDENT, KEY)
    assert log == [(False, False)]
