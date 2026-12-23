"""Exercise the real Tk state without reading a saved login or using the mouse."""
import tkinter as tk

import pytest

import desktop
import tunnel

PRIVATE = "D:\\private\\case.sensitive sk-never-persist tunnel_never_persist"


@pytest.fixture
def window(tk_window):
    ui = desktop.Desktop(tk_window, load_config=False)
    ui.connection = tunnel.Connection(lambda *e: None)
    ui.group = 1
    ui.connection.connected.set()
    try:
        yield ui, desktop.CONNECTION_LOG
    finally:
        if ui.connection:
            ui.connection.stop()
            ui.connection = None


def test_retry_status_clear_and_resume(window, files):
    ui, path = window
    ui.event(1, "_connected")
    gate = ui.connection.server.gate
    gate.preauthorize(str(files))
    gate.request(str(files), "one")
    ui.refresh()
    ui.event(1, "_recovering", "http_503")
    ui.refresh()
    assert "恢复" in ui.status.cget("text")
    assert "503" in ui.hint.cget("text")
    assert ui.choose_btn.cget("state") == "disabled"
    assert ui.revoke_btn.cget("state") == ui.disconnect_btn.cget("state") == "normal"
    assert "正在只读共享" in ui.share_heading.cget("text")
    ui.event(1, "_recovered")
    ui.refresh()
    assert "就绪" in ui.status.cget("text") and "追问" in ui.hint.cget("text")
    assert ui.choose_btn.cget("state") == "normal"
    ui.event(1, "_recovering", "network")
    gate.revoke()
    ui.event(1, "_access_paused")
    ui.refresh()
    assert "清空" in ui.hint.cget("text")
    assert ui.revoke_btn.cget("state") == ui.choose_btn.cget("state") == "disabled"
    ui.event(1, "_recovered")
    ui.refresh()
    assert ui.choose_btn.cget("state") == "normal" and "重新" in ui.hint.cget("text")
    assert "未共享" in ui.share_heading.cget("text")
    assert "503" in path.read_text(encoding="utf8")


def test_only_connection_transitions_survive_reopen(window):
    ui, path = window
    ui.event(1, "_connected")
    ui.event(1, "读取文件", PRIVATE)
    ui.event(1, "请求本机确认", PRIVATE)
    ui.event(1, "_phase", PRIVATE)
    ui.event(2, "_recovering", "http_503")
    ui.event(1, "_recovering", PRIVATE)
    ui.event(1, "_recovering", "http_429")
    ui.event(1, "_recovered")
    ui.event(1, "_ended", tunnel.HTTP_MESSAGES[401])
    assert "未连接" in ui.status.cget("text")
    reopened = desktop.ConnectionHistory(path)
    texts = "\n".join(reopened.lines())
    assert "429" in texts and "恢复" in texts and "401" in texts
    assert "503" not in texts
    for value in ("private", "sk-", "tunnel_", "读取文件", "请求本机"):
        assert value not in texts and value not in path.read_text(encoding="utf8")
    assert len(reopened.lines()) == 5


def test_history_is_bounded_and_does_not_display_injected_text(window):
    ui, path = window
    path.write_text("2026-10-01 12:15:00 " + PRIVATE + "\n", encoding="utf8")
    ui.event(1, "_connected")
    for n in range(125):
        ui.event(1, "_recovering", "health" if n % 2 else "http_502")
        ui.event(1, "_recovered")
    assert len(desktop.ConnectionHistory(path).lines()) == 100
    assert path.stat().st_size < 16384 and PRIVATE not in path.read_text(encoding="utf8")
    with path.open("a", encoding="utf8") as stream:
        stream.write("2026-10-01 12:15:00 " + PRIVATE + "\n")
    assert PRIVATE not in "\n".join(desktop.ConnectionHistory(path).lines())


def test_unwritable_history_does_not_stop_ui(window, files):
    ui, path = window
    path.mkdir()
    ui.event(1, "_connected")
    ui.event(1, "_recovering", "network")
    ui.event(1, "_recovered")
    assert "就绪" in ui.status.cget("text")
    gate = ui.connection.server.gate
    gate.preauthorize(str(files))
    ui.disconnect()
    assert not any(gate.state()[:3])
    ui.event(1, "_ended")
    assert ui.connection is None and "未连接" in ui.status.cget("text")
    assert ui.journal.unavailable


def test_history_view_can_scroll_and_refresh_without_changing_authorization(window):
    ui, _ = window
    ui.event(1, "_connected")
    ui.show_history()
    history, = [child for child in ui.root.winfo_children() if isinstance(child, tk.Toplevel)]
    history.withdraw()

    def descendants(parent):
        for child in parent.winfo_children():
            yield child
            yield from descendants(child)

    widgets = list(descendants(history))
    text, = [w for w in widgets if isinstance(w, tk.Text)]
    assert text.cget("state") == "disabled"
    assert text.cget("yscrollcommand") and any(isinstance(w, tk.Scrollbar) for w in widgets)
    ui.event(1, "_recovering", "http_503")
    refresh, = [w for w in widgets if isinstance(w, tk.Button) and w.cget("text") == "刷新"]
    refresh.invoke()
    assert "503" in text.get("1.0", "2.0") and text.cget("state") == "disabled"
    assert not any(ui.connection.server.gate.state()[:3])
