"""Offline state transitions and Tk controls. No real login or tunnel."""

import pytest

import desktop
import tunnel
from connection_history import ConnectionHistory
from filesystem import Denied


def test_first_check_error_is_still_specific_after_reopening(files):
    path = files / "history.log"
    log = ConnectionHistory(path)
    marker = b"internal-private-details"
    for issue in [b"401", b"403", b"404", b"429", b"timeout", b"certificate", b"upgrade required", b"no such host"]:
        log.record("_ended", tunnel.diagnosis(issue + b" " + marker))
    log.record("_ended", tunnel.diagnosis(b"401") + str(marker))
    log.record("_ended", tunnel.HTTP_MESSAGES[403])
    saved = ConnectionHistory(path)
    assert marker not in path.read_bytes()
    assert [v for _, v in saved.entries][-2:] == ["failed", "end_403"]
    lines = list(reversed(saved.lines()))
    for number, expected in enumerate(("401", "403", "404", "429", "超时", "证书", "升级", "网络")):
        assert expected in lines[number]


@pytest.fixture
def view(tk_window, monkeypatch):
    ui = desktop.Desktop(tk_window, load_config=False)
    conn = tunnel.Connection(lambda *args: None)
    ui.connection = conn
    conn.connected.set()
    try:
        copied = intercept(ui, monkeypatch)
        ui.on_connected()
        yield ui, conn, copied
    finally:
        ui.dismiss()
        conn.stop()
        ui.connection = None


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
