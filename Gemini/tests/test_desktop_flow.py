"""Offline desktop flow. No real account, clipboard, user configuration or browser."""

import threading
import time
import tkinter as tk
from types import SimpleNamespace

import pytest

import desktop
from endpoint import LocalServer
from selfcheck import ORIGIN


def controls(parent):
    for widget in parent.winfo_children():
        if isinstance(widget, tk.Button):
            yield widget
        yield from controls(widget)


@pytest.fixture
def session(tk_session, monkeypatch):
    root = tk.Toplevel(tk_session)
    root.withdraw()
    copied, urls = [], []
    # Capture at the two OS boundaries so these tests never affect the desktop.
    monkeypatch.setattr(root, "clipboard_clear", copied.clear)
    monkeypatch.setattr(root, "clipboard_append", copied.append)
    monkeypatch.setattr(desktop, "open_link", urls.append)
    ui = desktop.Desktop(root, load_config=False)
    server = LocalServer()
    conn = SimpleNamespace(
        connected=threading.Event(), stop_event=threading.Event(),
        server=server, url=ORIGIN + "/mcp", checked=True, stage="open",
    )
    conn.pair = SimpleNamespace(status=lambda: (conn.stage, 90))
    conn.connected.set()
    ui.connection = conn
    try:
        ui.on_connected()
        yield ui, conn, copied, urls
    finally:
        server.stop()
        ui.connection = None
        for job in root.tk.splitlist(root.tk.call("after", "info")):
            root.after_cancel(job)
        root.destroy()


def connect(ui, conn):
    conn.server.gate.bind("offline")
    conn.stage = "paired"
    ui.refresh()
    return conn.server.gate


def test_live_shortcut_routes_by_pairing_and_never_sends_a_directory(session, files):
    ui, conn, copied, urls = session

    def open_live():
        for button in controls(ui.live):
            if "↗" in button.cget("text") and button.winfo_manager():
                button.invoke()

    open_live()
    assert urls == ["https://gemini.google.com/apps"]
    gate = connect(ui, conn)
    gate.preauthorize(str(files))
    ui.refresh()
    open_live()
    assert urls[-1] == "https://gemini.google.com/app"
    assert not copied
    conn.stage = "open"
    gate.bind(None)
    ui.refresh()
    open_live()
    assert urls[-1] == "https://gemini.google.com/apps"


def test_bundled_link_allowlist_accepts_devmode_without_query(monkeypatch):
    opened = []
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(desktop.webbrowser, "open", opened.append)
    desktop.open_link("https://gemini.google.com/devmode")
    desktop.open_link("https://gemini.google.com/app")
    desktop.open_link("https://gemini.google.com/app?path=D:/private")
    desktop.open_link("https://gemini.google.com/devmode?path=D:/private")
    desktop.open_link("https://gemini.google.com.test.invalid/devmode")
    assert opened == ["https://gemini.google.com/devmode", "https://gemini.google.com/app"]


def test_template_does_not_grant_a_folder_or_reuse_an_expired_path(session, files):
    ui, conn, copied, urls = session
    ui.copy_btn.invoke()
    assert not copied
    gate = connect(ui, conn)
    gate.preauthorize(str(files))
    ui.refresh()
    ui.revoke()
    ui.copy_btn.invoke()
    assert copied and "[FOLDER_PATH]" in copied[0]
    assert str(files) not in copied[0]
    assert gate.state()[:3] == (None, None, None)
    assert not urls


def test_english_draft_preserves_preapproved_unicode_and_spaces(session, files):
    ui, conn, copied, urls = session
    gate = connect(ui, conn)
    gate.preauthorize(str(files))
    ui.refresh()
    ui.copy_btn.invoke()
    assert copied and copied[0].startswith(f'Please open the folder "{files}"')
    assert copied[0].count(str(files)) == 1
    assert copied[0].replace(str(files), "").isascii()
    assert not urls and gate.state()[0] is None and gate.state()[2] is not None


def test_follow_up_does_not_reopen_or_disclose_identifier(session, files):
    ui, conn, copied, urls = session
    gate = connect(ui, conn)
    gate.preauthorize(str(files))
    key = gate.request(str(files), "offline")["folder_id"]
    ui.refresh()
    ui.copy_btn.invoke()
    assert copied and copied[0].isascii() and "already" in copied[0]
    assert str(files) not in copied[0] and key not in copied[0] and "open the folder" not in copied[0]
    assert gate.get(key, "offline") and not urls


def test_screen_distinguishes_authenticated_traffic_from_tool_execution(session):
    ui, conn, _, _ = session
    connect(ui, conn)
    conn.server.requests, conn.server.calls = 9, 4
    ui.refresh()
    counts = ui.count.cget("text")
    assert "9" in counts and "4" in counts and "MCP" in counts


def test_chat_sharing_needs_explicit_desktop_consent(session, files, monkeypatch):
    ui, conn, copied, urls = session
    assert ui.chat_btn.cget("state") == "disabled"
    gate = connect(ui, conn)
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kw: str(files))
    monkeypatch.setattr(desktop.messagebox, "askokcancel", lambda *a, **k: False)
    ui.chat_btn.invoke()
    assert not any(gate.state()[:3]) and not copied
    confirmations = []

    def consent(title, message, **kwargs):
        confirmations.append(message)
        return True

    monkeypatch.setattr(desktop.messagebox, "askokcancel", consent)
    ui.chat_btn.invoke()
    active = gate.chat_grant(str(files), "offline")
    assert str(files) in confirmations[0] and "15" in confirmations[0]
    assert "Chat" in ui.share_heading.cget("text") and not copied
    ui.copy_btn.invoke()
    assert "read_shared_folder" in copied[0] and str(files) in copied[0]
    assert active.key not in copied[0] and not urls
    ui.revoke_btn.invoke()
    assert not any(gate.state()[:3])
    ui.copy_btn.invoke()
    assert str(files) not in copied[0]


def test_queued_success_cannot_persist_after_connection_has_ended(monkeypatch):
    monkeypatch.setattr(desktop, "remember", lambda *a: pytest.fail("stale save"))
    conn = SimpleNamespace(connected=threading.Event(), stop_event=threading.Event())
    desktop.Desktop.on_connected(SimpleNamespace(connection=conn))


def test_models_are_not_restricted_and_expired_preapproval_is_not_advertised(session, files):
    ui, conn, _, _ = session
    gate = connect(ui, conn)
    assert "Auto" in ui.pair_info.cget("text") and "Hydrogen" in ui.pair_info.cget("text")
    assert "Neon" in ui.pair_info.cget("text") and "Task" in ui.pair_info.cget("text")
    clock = [time.monotonic()]
    gate.clock = lambda: clock[0]
    gate.preauthorize(str(files))
    ui.refresh()
    assert "5 分钟" in ui.hint.cget("text")
    gate.request(str(files), "offline")
    ui.refresh()
    assert "5 分钟" not in ui.hint.cget("text") and "追问" in ui.hint.cget("text")
    ui.copy()
    ui.refresh()
    assert "已复制" in ui.hint.cget("text")
    clock[0] += 3601
    ui.refresh()
    assert "已复制" not in ui.hint.cget("text") and "未共享" in ui.share_heading.cget("text")
    gate.preauthorize(str(files))
    ui.refresh()
    ui.copy()
    clock[0] += 301
    ui.refresh()
    assert "已复制" not in ui.hint.cget("text")
    assert "模板" in ui.copy_btn.cget("text")


def finish_local_job(view):
    deadline = time.monotonic() + 5
    while view.busy and time.monotonic() < deadline:
        view.poll()
        time.sleep(0.005)
    assert not view.busy, "local worker did not finish"


def test_detached_preview_matches_copy_and_does_not_open_a_grant(session, files, monkeypatch):
    ui, conn, copied, urls = session
    (files / "介绍.md").write_text("只供预览", encoding="utf-8")
    (files / "资料.txt").write_text("其他资料", encoding="utf-8")
    gate = conn.server.gate
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kw: str(files))
    ui.connection = None
    ui.excerpt_button.invoke()
    view = ui.excerpt_window
    ui.excerpt_button.invoke()
    assert view is ui.excerpt_window
    assert not copied and view.copy_button.cget("state") == "disabled"
    view.choose()
    finish_local_job(view)
    assert view.listing.size() == 2 and not view.listing.curselection()
    view.listing.selection_set(0)
    view.changed()
    view.preview_button.invoke()
    finish_local_job(view)
    expected = view.body.get("1.0", "end-1c")
    assert "只供预览" in expected and "其他资料" not in expected and str(files) not in expected
    assert not copied
    view.copy_button.invoke()
    assert copied == [expected]
    view.listing.selection_set(1)
    view.changed()
    assert view.body.get("1.0", "end-1c") == ""
    assert view.copy_button.cget("state") == "disabled"
    view.preview_button.invoke()
    finish_local_job(view)
    assert "其他资料" in view.body.get("1.0", "end-1c")
    view.copy_button.invoke()
    assert len(copied) == 1 and "其他资料" in copied[0]
    view.close()
    assert ui.excerpt_window is None
    assert not urls and gate.state()[:3] == (None, None, None)


def test_local_excerpt_does_not_replace_a_live_grant_or_copy_on_error(session, files, monkeypatch):
    ui, conn, copied, urls = session
    gate = connect(ui, conn)
    gate.preauthorize(str(files))
    key = gate.request(str(files), "offline")["folder_id"]
    another = files / "其他"
    another.mkdir()
    (another / "空文档.txt").touch()
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kw: str(another))
    ui.excerpt_button.invoke()
    view = ui.excerpt_window
    view.choose()
    finish_local_job(view)
    view.listing.selection_set(0)
    view.changed()
    view.preview_button.invoke()
    finish_local_job(view)
    assert view.copy_button.cget("state") == "disabled"
    assert "空文档.txt" in view.note.cget("text")
    view.choose()
    view.close()
    assert view.stopped.is_set() and ui.excerpt_window is None
    assert gate.get(key, "offline").root.path == str(files)
    assert not copied and not urls and conn.server.calls == 0


def test_reject_outdated_preview_even_if_selection_changes_during_extraction(session, files, monkeypatch):
    ui, _, copied, _ = session
    (files / "第一.txt").write_text("第一", encoding="utf-8")
    (files / "第二.txt").write_text("第二", encoding="utf-8")
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kw: str(files))
    ui.excerpt_button.invoke()
    view = ui.excerpt_window
    view.choose()
    finish_local_job(view)
    view.listing.selection_set(0)
    view.preview()
    view.listing.configure(state="normal")
    view.listing.selection_set(1)
    finish_local_job(view)
    assert view.body.get("1.0", "end-1c") == ""
    view.copy()
    assert not copied and view.copy_button.cget("state") == "disabled"
    view.close()


def test_index_and_reply_are_ephemeral(session, files, monkeypatch):
    ui, c, copied, urls = session
    (files / "简表.csv").write_text("数据 632", encoding="utf-8")
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kw: str(files))
    ui.excerpt_button.invoke()
    view = ui.excerpt_window
    assert view.index_button["state"] == "disabled"
    view.choose()
    finish_local_job(view)
    view.index_button.invoke()
    first = view.packet
    assert first and "简表.csv" in first.text and "数据 632" not in first.text and not copied
    view.copy_button.invoke()
    assert copied == [first.text]
    monkeypatch.setattr(desktop.simpledialog, "askstring", lambda *a, **kw: "选1")
    view.reply_button.invoke()
    finish_local_job(view)
    assert "数据 632" in view.packet.text and copied == [first.text]
    view.copy_button.invoke()
    assert "数据 632" in copied[0] and str(files) not in copied[0]
    view.listing.selection_set(0)
    view.changed()
    assert view.packet is None and view.copy_button["state"] == "disabled"
    assert not any(c.server.gate.state()[:3]) and not urls
    view.close()


def test_local_manual_continue_after_six_steps(session, files, monkeypatch):
    from dataclasses import replace
    ui, _, copied, _ = session
    (files / "long.txt").write_text("a"*86400+"TAIL")
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kw: str(files))
    ui.excerpt_button.invoke()
    view = ui.excerpt_window
    view.choose()
    finish_local_job(view)
    view.index_button.invoke()
    view.present_packet(replace(view.packet, step=6, token="", remaining=((1,1,86400),)))
    view.reply_button.invoke()
    finish_local_job(view)
    assert "TAIL" in view.packet.text and not copied
    view.close()


def test_chrome_mode_approval_and_stop(session, files, monkeypatch):
    import chat_bridge

    ui, _, copied, urls = session
    ui.on_ended("")
    client = "1"*64
    monkeypatch.setattr(desktop, "ChatServer", lambda *args: chat_bridge.ChatServer(*args, port=0))
    ui.chrome_button.invoke()
    panel = ui.chrome
    assert panel and ui.start_btn["state"] == "disabled" and not ui.connection
    try:
        ui.connect()
        assert not ui.connection and not urls and not copied
        desk = panel.server.desk
        request = desk.dispatch(client, {"op": "request", "path": str(files)})
        ui.refresh()
        assert request["tag"] in panel.heading["text"]
        assert str(files) in panel.path.get("1.0", "end-1c")
        ticket = desk.gate.state()[1]
        panel.decide("earlier", True)
        assert desk.gate.state()[1] is ticket
        assert panel.duration.get() == "60"
        panel.duration.set("37")
        panel.decide(ticket.request_id, True)
        assert 2218 <= desk.dispatch(client, {"op": "status"})["seconds"] <= 2220
        assert panel.duration.instate(["disabled"])
        assert "只读" in panel.heading["text"]
        panel.cancel.invoke()
        assert desk.dispatch(client, {"op": "status"})["state"] == "closed"
    finally:
        panel.close()
    assert not ui.chrome and not panel.server.thread.is_alive()
    assert ui.start_btn["state"] == "normal"


def test_switch_cannot_replace_live_grant(session, files, monkeypatch):
    ui, conn, _, _ = session
    gate = connect(ui, conn)
    gate.share_chat(str(files))
    grant = gate.state()[0]
    monkeypatch.setattr(desktop.messagebox, "showinfo", lambda *a, **k: None)
    monkeypatch.setattr(desktop.messagebox, "askokcancel", lambda *a, **k: True)
    ui.chrome_button.invoke()
    assert ui.connection is conn and not ui.chrome and gate.state()[0] is grant
    gate.revoke()
    monkeypatch.setattr(desktop.messagebox, "askokcancel", lambda *a, **k: False)
    ui.chrome_button.invoke()
    assert ui.connection is conn and not ui.chrome
