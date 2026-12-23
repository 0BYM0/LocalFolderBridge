"""Withdrawn Tk only. No saved login, network, real dialogs or clipboard."""
import threading
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import desktop
from filesystem import Denied
from permissions import Permissions


@pytest.fixture
def ui(tk_session, files, monkeypatch):
    window = tk.Toplevel(tk_session)
    window.withdraw()
    if hasattr(desktop, "CONNECTION_LOG"):
        monkeypatch.setattr(desktop, "CONNECTION_LOG", files / "history.log")
    app = desktop.Desktop(window, load_config=False)
    if hasattr(app, "tid"):
        app.tid.set("tunnel_" + "a" * 32)
        app.key.set("sk-" + "a" * 40)
    else:
        app.key.set("a" * 40)
    conn = SimpleNamespace(
        connected=threading.Event(), stop_event=threading.Event(), start=Mock(), stop=Mock(),
        server=SimpleNamespace(gate=Mock(session_paused=False), calls=0, requests=0, lists=0,
                               attempts=0, _counter_lock=threading.Lock()),
        pair=Mock(), url="https://example.invalid", checked=True,
    )
    conn.pair.status.return_value = ("paired", 0)
    monkeypatch.setattr(desktop, "Connection", Mock(return_value=conn))
    monkeypatch.setattr(window, "clipboard_clear", Mock())
    monkeypatch.setattr(window, "clipboard_append", Mock())
    monkeypatch.setattr(desktop.filedialog, "askdirectory", Mock(return_value=""))
    try:
        yield app
    finally:
        for job in window.tk.splitlist(window.tk.call("after", "info")):
            window.after_cancel(job)
        window.destroy()


def pick(view, path):
    desktop.filedialog.askdirectory.return_value = str(path)
    view.add()


def test_selection_is_explicit_and_ephemeral(ui, files):
    v = ui.session
    assert not v.opened and not v.selection.roots
    v.open()
    assert v.start.cget("state") == "disabled"
    assert not v.text_layer.get() and not v.options.winfo_manager()
    assert not v.pdf_option.winfo_viewable() and "PDF 仅画面" in v.summary["text"]
    v.start.invoke()
    desktop.Connection.assert_not_called()
    for i in range(8):
        path = files / str(i)
        path.mkdir()
        pick(v, path)
        if not i:
            child = path / "child"
            child.mkdir()
            pick(v, child)
            pick(v, files)
            pick(v, "")
            assert [r.path for r in v.selection.roots] == [str(path)]
    assert str(8) in v.start.cget("text")
    paths = v.selection.roots
    (files / "ninth").mkdir()
    pick(v, files / "ninth")
    assert len(paths) == 8 and v.selection.roots == paths
    assert "8" in v.notice.cget("text") and "最多" in v.notice.cget("text")
    ui.root.update_idletasks()
    assert ui.root.winfo_reqheight() <= ui.root.minsize()[1]
    assert not ui.connection
    desktop.Connection.assert_not_called()
    assert v.start.cget("state") == "normal"
    v.clear()
    assert not v.selection.roots and v.start.cget("state") == "disabled"
    v.cancel()
    assert not v.opened and not v.selection.roots
    assert ui.setup.winfo_manager() == "pack"
    ui.connect()
    assert ui.connection.start.called
    ui.connection.server.gate.prepare_session.assert_not_called()


def test_only_authorize_button_can_submit_current_selection(ui, files):
    v = ui.session
    v.open()
    pick(v, files)
    assert v.start["state"] == "normal" and "授权" in v.start["text"]
    assert ("整条隧道" if hasattr(ui, "tid") else "当前配对") in v.start["text"]
    v.remove(0)
    assert not v.selection.roots and v.start["state"] == "disabled"
    pick(v, files)
    # Hidden login action or direct calls cannot grant the staged folders.
    ui.connect()
    conn = desktop.Connection.return_value
    conn.server.gate.prepare_session.assert_not_called()
    conn.start.assert_not_called()
    assert not ui.connection and not v.selection.roots and not v.opened


def test_consent_does_not_survive_changed_entry(ui, files):
    v = ui.session
    v.open()
    pick(v, files)
    if hasattr(ui, "tid"):
        ui.tid.set("tunnel_" + "b" * 32)
    else:
        assert ui.chrome_button.cget("state") == "disabled"
        ui.key.set("b" * 40)
        assert ui.chrome_button.cget("state") == "normal"
    v.start.invoke()
    desktop.Connection.assert_not_called()
    assert not v.opened and not v.selection.roots and not ui.connection


def test_advanced_settings_are_optional_and_visible_in_summary(ui, files):
    v = ui.session
    v.open()
    pick(v, files)
    assert v.start["state"] == "normal" and not v.options.winfo_manager()
    v.advanced.invoke()
    assert v.options.winfo_manager() == "pack"
    assert "遮挡" in v.pdf_option["text"]
    v.pdf_option.invoke()
    if hasattr(v, "per_request"):
        assert v.per_request.get() and "逐请求只读" in v.summary["text"]
        v.query_option.invoke()
        assert "任务模式" in v.summary["text"]
    v.advanced.invoke()
    assert not v.options.winfo_manager() and "PDF 文字层" in v.summary["text"]
    v.clear()
    assert not v.text_layer.get() and "PDF 仅画面" in v.summary["text"]
    assert v.start["state"] == "disabled" and not ui.connection
    v.advanced.invoke()
    v.pdf_option.invoke()
    v.cancel()
    v.open()
    assert not v.text_layer.get() and not v.options.winfo_manager()
    desktop.Connection.assert_not_called()


@pytest.mark.parametrize("mutation", ["pdf", "entry", "roots"])
def test_consent_bound_to_snapshot_even_if_selection_mutates(ui, files, monkeypatch, mutation):
    v = ui.session
    v.open()
    pick(v, files)
    conn = desktop.Connection.return_value

    def changed(_):
        if mutation == "pdf":
            v.text_layer.set(True)
        elif mutation == "entry":
            ui.key.set("b" * 40)
        else:
            v.remove(0)
        return conn

    monkeypatch.setattr(desktop, "Connection", changed)
    v.start.invoke()
    conn.server.gate.prepare_session.assert_not_called()
    conn.start.assert_not_called()
    assert not ui.connection and not v.selection.roots and not v.text_layer.get()


@pytest.mark.parametrize("outcome", ["cancel", "failure", "prepare"])
def test_connect_failure_forgets_choices(ui, files, outcome):
    v = ui.session
    v.open()
    pick(v, files)
    v.advanced.invoke()
    v.pdf_option.invoke()
    roots = v.selection.roots
    conn = desktop.Connection.return_value
    if outcome == "prepare":
        conn.server.gate.prepare_session.side_effect = Denied("changed", "目录已变化")
    v.start.invoke()
    conn.server.gate.prepare_session.assert_called_once_with(roots, visual_only=False, verified=True, per_request=True)
    if outcome == "prepare":
        conn.start.assert_not_called()
    else:
        assert conn.start.called and not v.selection.roots
        if outcome == "cancel":
            ui.disconnect()
            conn.stop.assert_called_once()
        ui.event(ui.group, "_ended", "连接失败")
    assert not ui.connection and not v.selection.roots and not v.opened
    assert v.per_request.get() and not v.text_layer.get()
    assert ui.setup.winfo_manager() == "pack"


def test_roots_and_tasks_have_distinct_lifetimes(ui, files):
    v = ui.session
    v.open()
    v.advanced.invoke()
    v.query_option.invoke()
    for parent in ("a", "b"):
        path = files / parent / "同名"
        path.mkdir(parents=True)
        pick(v, path)
    a, b = v.selection.roots
    v.start.invoke()
    conn = ui.connection
    gate = conn.server.gate
    gate.prepare_session.assert_called_once_with((a, b), visual_only=True, verified=True, per_request=False)
    assert not v.live.winfo_manager()
    gate.session_roots.return_value = (a, b)
    gate.grants.return_value = (SimpleNamespace(parent=a),)
    conn.connected.set()
    ui.event(ui.group, "_connected")
    assert v.live.winfo_manager() == "pack"
    assert "2" in v.heading.cget("text") and "1" in v.heading.cget("text")
    assert not ui.live.winfo_manager()
    v.copy(b)
    example = ui.root.clipboard_append.call_args.args[0]
    assert b.path in example and a.path not in example and "open_folder" not in example
    conn.server.requests, conn.server.calls = 13, 11
    actions = ("搜索文字", "列出目录", "读取文件", "读取文件 OCR", "查看图片", "批读未完成")
    for action in actions:
        ui.event(ui.group, action, a.path)
    ui.event(ui.group, "未知" + a.path, b.path)
    ui.refresh()
    history = "\n".join(v.recent.get(0, "end"))
    assert all(action in history for action in actions)
    assert a.path not in history and b.path not in history
    assert "13" in v.traffic.cget("text") and "11" in v.traffic.cget("text")
    gate.grants.return_value = ()
    ui.event(ui.group, "任务已关闭", a.path)
    ui.refresh()
    assert "任务已关闭" in v.activity.cget("text") and "仍共享" in v.activity.cget("text")
    assert "模型" in v.recent.get(0)
    assert "2" in v.heading.cget("text") and "0" in v.heading.cget("text")
    gate.session_paused = True
    ui.refresh()
    assert "暂停" in v.heading.cget("text")
    gate.session_paused = False

    def revoke(root):
        gate.session_roots.return_value = (b,)
        return True

    gate.revoke_root.side_effect = revoke
    v.revoke(a)
    gate.revoke_root.assert_called_once_with(a)
    assert v.roots == (b,)
    v.copy(a)
    ui.root.clipboard_append.assert_called_once()
    from session_access import Activity
    ui.event(ui.group, Activity("读取文件", (a,)))
    assert not v.recent.size()
    ui.event(ui.group, Activity("读取文件", (b,)))
    assert "读取文件" in v.recent.get(0)
    assert ui.history.size() == 0 and a.path not in v.activity.cget("text")
    gate.session_roots.return_value = ()
    ui.event(ui.group, "连接核验已过期")
    ui.refresh()
    assert "未共享" in v.heading.cget("text") and not v.roots
    assert "核验已过期" in v.activity.cget("text")
    assert not v.recent.size()
    ui.choose()
    assert desktop.filedialog.askdirectory.call_count == 2
    old_group = ui.group
    ui.disconnect()
    ui.event(old_group, "_ended")
    ui.event(old_group, "读取文件", a.path)
    assert ui.history.size() == 0 and not v.live.winfo_manager()
    assert not v.recent.size()
    assert not v.opened and not v.selection.roots


def test_real_permissions_idle_revoke_and_disconnect(ui, files):
    now = [0]
    gate = Permissions(ui.log, wait=0, clock=lambda: now[0])
    conn = desktop.Connection.return_value
    conn.server.gate = gate
    conn.stop.side_effect = lambda: (gate.stop(), conn.connected.clear())
    v = ui.session
    ui.session_btn.invoke()
    v.advanced.invoke()
    v.query_option.invoke()
    for i in range(8):
        path = files / str(i) / ("长路径" * 28)
        path.mkdir(parents=True)
        pick(v, path)
    v.start.invoke()
    assert not gate.per_request and not gate.session_roots()
    if hasattr(gate, "bind"):
        gate.bind("owner")
    gate.activate_session()
    conn.connected.set()
    ui.event(ui.group, "_connected")
    ui.root.update_idletasks()
    assert ui.root.winfo_reqheight() <= ui.root.minsize()[1]
    assert len(v.roots) == len(v.counts) == 8
    path = v.roots[-1].path
    task = gate.request(path, "owner")["folder_id"]
    ui.refresh()
    assert v.counts[-1].cget("text") == "1 个任务"
    gate.close(task, "owner")
    ui.refresh()
    assert "任务已关闭" in v.activity.cget("text")
    gate.request(path, "owner")
    now[0] += 901
    ui.refresh()
    assert "空闲" in v.activity.cget("text")
    assert len(v.roots) == 8 and not gate.grants()
    v.revoke(v.roots[0])
    assert len(v.roots) == 7
    v.revoke_all.invoke()
    assert not v.roots and not v.rows.winfo_children()
    assert "未共享" in v.heading.cget("text")
    ui.disconnect()
    ui.event(ui.group, "_ended")
    assert not ui.connection and not v.opened
    assert not v.selection.roots and not ui.history.size()
    ui.session_btn.invoke()
    assert v.opened and v.per_request.get() and not v.selection.roots
    assert not v.options.winfo_manager() and not v.text_layer.get() and v.start["state"] == "disabled"


def test_primary_mode_only_stages_and_secondary_can_cancel(ui, files):
    first, other = ui.session_btn, ui.start_btn
    assert first.pack_info()["side"] == "left" and first.pack_info()["expand"]
    assert other.pack_info()["side"] == "right"
    assert first["fg"] == "white" and other["fg"] != "white"
    assert "持续只读" in first["text"] and "逐次确认" in other["text"]
    first.invoke()
    assert ui.session.opened and not ui.connection
    assert ui.session.start["state"] == "disabled"
    pick(ui.session, files)
    assert ui.session.start["state"] == "normal" and not ui.connection
    ui.session.cancel()
    assert not ui.session.selection.roots
    other.invoke()
    conn = ui.connection
    assert conn and conn.start.called and not ui.session.opened
    conn.server.gate.prepare_session.assert_not_called()
    assert first["state"] == "disabled" and other["text"] == "取消连接"
    first.invoke()
    assert not ui.session.opened
    other.invoke()
    conn.stop.assert_called_once()
    ui.event(ui.group, "_ended", "取消")
    assert first["state"] == "normal" and "逐次确认" in other["text"]


def test_primary_keyboard_guards(ui):
    for target in (ui.key_entry, ui.session_btn):
        assert target.bind("<Return>") and target.bind("<KP_Enter>")
    ui.lock_setup(True)
    assert ui.open_session(None) == "break"
    assert not ui.session.opened
    ui.lock_setup(False)
    assert ui.open_session(None) == "break"
    ui.open_session(None)
    assert ui.session.opened and not ui.connection
    assert not ui.session.options.winfo_manager() and not ui.session.selection.roots
    assert not ui.session.text_layer.get()
    assert ui.session.per_request.get()
    desktop.Connection.assert_not_called()
