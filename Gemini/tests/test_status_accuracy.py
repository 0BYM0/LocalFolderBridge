"""In-memory pairing, heartbeat and Tk checks without a live service or account."""

import secrets
import tkinter as tk
from types import SimpleNamespace

import pytest

import desktop
from connection import Connection
from filesystem import Denied
from pairing import Pairing, challenge
from permissions import Permissions
from selfcheck import ORIGIN, REDIRECT


def test_countdown_is_earliest_active_code_not_registration_window():
    now = [1000.0]
    pair = Pairing(ORIGIN, Permissions(), path=None, clock=lambda: now[0])
    client = pair.register({"redirect_uris": [REDIRECT]})
    assert pair.status() == ("open", 900)

    def start():
        pair.begin(dict(client_id=client["client_id"], redirect_uri=REDIRECT,
                        response_type="code", state="offline", resource=ORIGIN+"/mcp",
                        code_challenge_method="S256", code_challenge=challenge(secrets.token_urlsafe(48))))

    start()
    now[0] += 100
    start()
    now[0] += 199
    assert pair.status() == ("waiting", 1)
    now[0] += 2
    assert pair.status() == ("waiting", 99)
    now[0] += 99
    assert pair.status() == ("open", 500)


def test_pairing_and_connectivity_have_independent_indicators(view):
    ui, conn, _ = view
    conn.pair = SimpleNamespace(status=lambda: ("waiting", 12))
    ui.refresh()
    assert "码" in ui.pair_timer.cget("text") and "00:12" in ui.pair_timer.cget("text")
    ui.root.update_idletasks()
    assert ui.pair_timer.master.winfo_reqwidth() <= ui.px(560)
    conn.pair = SimpleNamespace(status=lambda: ("paired", 0))
    conn.checked = False
    ui.refresh()
    assert "公网" in ui.pair_timer.cget("text")
    conn.checked = True
    conn.first_beat_deadline = 0
    ui.refresh()
    assert "心跳" in ui.pair_timer.cget("text") and conn.connected.is_set()
    conn._beat(1)
    ui.refresh()
    assert not ui.pair_timer.cget("text")


def test_first_heartbeat_warning_starts_at_connection_and_does_not_revoke(monkeypatch):
    import connection
    from unittest.mock import AsyncMock, MagicMock

    now = [1000.0]
    monkeypatch.setattr(connection, "time", SimpleNamespace(monotonic=lambda: now[0]))
    # Simulate only the SDK transport and the external probe, never call ngrok.
    transport = MagicMock()
    for name in ("authtoken", "handle_disconnection", "handle_heartbeat", "http_endpoint", "scheme"):
        getattr(transport, name).return_value = transport
    transport.connect = AsyncMock(return_value=transport)
    transport.listen_and_forward = AsyncMock(return_value=transport)
    transport.url.return_value = ORIGIN
    transport.close = AsyncMock()
    c = Connection(lambda *args: None, path=None, public_path=None,
                   builder=lambda: transport, probe=lambda *args: "ok")
    c.start(secrets.token_urlsafe(32))
    try:
        assert c.connected.wait(timeout=3)
        now[0] += 119
        assert not c.heartbeat_unconfirmed
        now[0] += 2
        assert c.heartbeat_unconfirmed and not c.lost.is_set()
        c._beat(1)
        assert not c.heartbeat_unconfirmed
    finally:
        c.stop()
        c.thread.join(timeout=3)
        assert not c.thread.is_alive()


@pytest.fixture
def view(tk_session, monkeypatch):
    root = tk.Toplevel(tk_session)
    root.withdraw()
    ui = desktop.Desktop(root, load_config=False)
    conn = Connection(lambda *args: None, path=None, public_path=None)
    conn.url = ORIGIN + "/mcp"
    conn.pair = SimpleNamespace(status=lambda: ("paired", 0))
    conn.server.gate.bind("owner")
    conn.checked = True
    conn.connected.set()
    ui.connection = conn
    try:
        copied = intercept(ui, monkeypatch)
        ui.on_connected()
        yield ui, conn, copied
    finally:
        ui.dismiss()
        conn.stop()
        ui.connection = None
        for job in root.tk.splitlist(root.tk.call("after", "info")):
            root.after_cancel(job)
        root.destroy()


def intercept(ui, monkeypatch):
    copied = []
    monkeypatch.setattr(ui.root, "clipboard_clear", copied.clear)
    monkeypatch.setattr(ui.root, "clipboard_append", copied.append)
    open_window = ui.window

    def hidden(title, width, height, alert=False):
        popup, pane = open_window(title, width, height, False)
        popup.withdraw()
        monkeypatch.setattr(popup, "bell", lambda: None)
        monkeypatch.setattr(popup, "lift", lambda: None)
        return popup, pane

    monkeypatch.setattr(ui, "window", hidden)
    monkeypatch.setattr(desktop.messagebox, "showerror", lambda *a, **k: pytest.fail(str(a)))
    return copied


def test_explicit_add_precedence_and_individual_revocation(view, files, monkeypatch):
    ui, conn, copied = view
    gate = conn.server.gate
    a, b = files / "report", files / "notes"
    a.mkdir()
    b.mkdir()
    gate.preauthorize(str(a))
    first = gate.request(str(a), "owner")["folder_id"]
    ui.refresh()
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kw: str(b))
    monkeypatch.setattr(desktop.messagebox, "askyesnocancel", lambda *a, **kw: True)
    monkeypatch.setattr(desktop.messagebox, "askokcancel", lambda *a, **kw: False)
    ui.choose_btn.invoke()
    assert gate.get(first, "owner") and not gate.state()[2]
    monkeypatch.setattr(desktop.messagebox, "askokcancel", lambda *a, **kw: True)
    ui.choose_btn.invoke()
    assert gate.get(first, "owner") and gate.state()[2].path == str(b)
    assert str(b)[-16:] in ui.location.cget("text")
    ui.copy_btn.invoke()
    assert str(b) in copied[-1] and first not in copied[-1]
    ui.manage_btn.invoke()
    assert ui.manager.winfo_exists()
    assert len(ui.manage_rows) == 2
    ui.manage_rows[-1][1].invoke()
    assert gate.state()[2] is None and gate.get(first, "owner")
    ui.choose_btn.invoke()
    second = gate.request(str(b), "owner")["folder_id"]
    ui.refresh()
    assert "2" in ui.share_heading.cget("text")
    ui.manage_rows[0][1].invoke()
    assert len(gate.grants()) == 1 and gate.get(second, "owner")
    with pytest.raises(Denied):
        gate.get(first, "owner")
    ui.revoke_btn.invoke()
    assert not gate.grants() and ui.manager is None


def test_remote_consent_checkbox_is_off_for_each_new_ticket(view, files):
    ui, conn, _ = view
    gate = conn.server.gate
    gate.wait = 0
    a, b, c = (files / s for s in "ABC")
    for path in (a, b, c):
        path.mkdir()
    gate.preauthorize(str(a))
    first = gate.request(str(a), "owner")["folder_id"]
    ticket = gate.request(str(b), "owner")["approval_id"]
    ui.refresh()
    assert not ui.keep_existing.get()
    ui.keep_box.invoke()
    ui.decide(ticket, True)
    assert gate.get(first, "owner") and len(gate.grants()) == 2
    ticket = gate.request(str(c), "owner")["approval_id"]
    ui.refresh()
    assert not ui.keep_existing.get()
    ui.decide(ticket, True)
    assert [g.root.path for g in gate.grants()] == [str(c)]
    # The user can accept or dismiss before the delayed enable callback runs.
    # A callback owned by a destroyed dialog leaves an invalid Tcl command.
    for job in ui.root.tk.splitlist(ui.root.tk.call("after", "info")):
        command = ui.root.tk.call("after", "info", job)[0]
        assert ui.root.tk.call("info", "commands", command)


def test_local_add_cancel_and_replace(view, files, monkeypatch):
    ui, conn, _ = view
    gate = conn.server.gate
    a, b = files / "report", files / "notes"
    a.mkdir()
    b.mkdir()
    gate.preauthorize(str(a))
    first = gate.request(str(a), "owner")["folder_id"]
    ui.refresh()
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kw: str(b))
    monkeypatch.setattr(desktop.messagebox, "askyesnocancel", lambda *a, **kw: None)
    monkeypatch.setattr(desktop.messagebox, "askokcancel", lambda *a, **kw: True)
    ui.choose_btn.invoke()
    assert gate.get(first, "owner") and gate.state()[2] is None
    monkeypatch.setattr(desktop.messagebox, "askyesnocancel", lambda *a, **kw: False)
    ui.choose_btn.invoke()
    assert not gate.grants() and gate.state()[2].path == str(b)


def test_progress_window_excludes_private_fields_and_disappears_on_expiry(view, files):
    ui, conn, _ = view
    gate = conn.server.gate
    now = [100]
    gate.clock = lambda: now[0]
    a, b = files / "a", files / "b"
    a.mkdir()
    b.mkdir()
    gate.minutes = 15
    gate.preauthorize(str(a))
    first = gate.get(gate.request(str(a), "owner")["folder_id"], "owner")
    gate.minutes = 60
    gate.preauthorize(str(b), keep_existing=True)
    other = gate.get(gate.request(str(b), "owner")["folder_id"], "owner")
    ui.refresh()
    ui.manage_btn.invoke()
    ui.manage_rows[0][3].invoke()
    assert "暂无" in ui.progress_text.get("1.0", "end")
    with gate.lock:
        other.progress["elsewhere.txt"] = {"summary": "other-grant"}
        for n in range(103):
            first.progress[f"dir/{n:03d}.pdf"] = {"summary": f"已交付第 {n} 页", "text": "hidden-body"}
    ui.refresh()
    rendered = ui.progress_text.get("1.0", "end")
    assert rendered.index("dir/102.pdf") < rendered.index("dir/003.pdf")
    assert "已交付第 102 页" in rendered and "dir/002.pdf" not in rendered
    for private in ("hidden-body", "elsewhere", "other-grant", first.key):
        assert private not in rendered
    assert ui.progress_text.cget("state") == "disabled"
    now[0] += 900
    ui.refresh()
    assert not first.progress and other.progress and ui.progress_window is None
    ui.manage_rows[0][3].invoke()
    assert "elsewhere.txt" in ui.progress_text.get("1.0", "end")
    ui.manage_rows[0][1].invoke()
    assert not other.progress and ui.manager is None and ui.progress_window is None


def test_eight_grants_keep_management_and_paths_distinct(view, files):
    ui, conn, _ = view
    gate = conn.server.gate
    for i in range(8):
        item = files / f"folder-{i}"
        item.mkdir()
        gate.preauthorize(str(item), keep_existing=True)
        gate.request(str(item), "owner")
    ui.refresh()
    ui.manage_btn.invoke()
    ui.root.update_idletasks()
    assert len(ui.manage_rows) == 8
    assert ui.manage_body.winfo_reqheight() < ui.px(48 * 8 + 25)
    assert ui.manage_btn.master.winfo_reqwidth() <= ui.px(560)
    ui.manage_rows[-1][3].invoke()
    ui.disconnect()
    assert ui.manager is None and ui.progress_window is None and not gate.grants()


def test_single_decision_view(view,files):
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    ui, conn, _ = view
    gate = conn.server.gate
    a,b = files/"A",files/"B"
    a.mkdir()
    b.mkdir()
    event = Event()
    gate.emit = lambda *args: event.set()

    def work():
        with gate.batch([str(a),str(b)], "owner", "view-test") as grants:
            return len(grants)

    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(work)
        assert event.wait(2)
        ui.refresh()
        ui.root.update_idletasks()
        assert not ui.keep_box.winfo_manager()
        def descendants(w):
            for child in w.winfo_children():
                yield child
                yield from descendants(child)
        field, = [w for w in descendants(ui.dialog) if isinstance(w, tk.Text)]
        assert field.get("1.0","end-1c") == f"1. {a}\n2. {b}"
        ui.decide(gate.state()[1].request_id, True)
        assert job.result() == 2 and not gate.grants()


def test_task_default_and_fixed_duration_choice(view, files):
    ui, conn, _ = view
    gate = conn.server.gate
    gate.wait = 0
    ticket = gate.request(str(files), "owner")["approval_id"]
    ui.refresh()
    assert ui.minutes.get() == 0
    ui.decide(ticket, True)
    grant, = gate.grants()
    assert grant.task and grant.deadline < grant.until
    assert "空闲" in ui.hint.cget("text")
    gate.revoke()
    ticket = gate.request(str(files), "owner")["approval_id"]
    ui.refresh()
    ui.minutes.set(60)
    ui.decide(ticket, True)
    fixed, = gate.grants()
    assert not fixed.task and fixed.deadline == fixed.until
