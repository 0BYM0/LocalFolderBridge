"""Withdrawn Tk with independent report snapshots. No browser, saved state or clipboard."""
from types import SimpleNamespace
import tkinter as tk
from tkinter import font

import pytest

import desktop
from test_session_view import ui


def report(n, root, priority=1):
    return dict(id=n, time="12:13:14", root=root, task=f"任务 {n}", action="读取文件 OCR",
                path="长路径样本/" * 18 + f"尾部记录{n}.pdf", summary="第 5 页已返回 40 字符，仍有后续",
                detail=f"第 5 页位置 {n}\n建议继续读取。", status="已纳入响应", priority=priority,
                risk="数字需核对" if priority == 1 else "未返回" if not priority else "")


def connected(ui, session):
    conn = desktop.Connection.return_value
    conn.server.lists = conn.server.attempts = 0
    conn.connected.set()
    ui.connection = conn
    gate = conn.server.gate
    gate.state.return_value = (None, None, None, 0)
    gate.grants.return_value = ()
    roots = tuple(SimpleNamespace(path=f"D:\\{n}\\同名") for n in range(8))
    gate.session_roots.return_value = roots
    ui.session.opened = session
    gate.reports.return_value = tuple(report(n, root.path, n % 3) for n, root in enumerate(roots))
    ui.on_connected()
    ui.root.update_idletasks()
    return gate, (ui.session if session else ui).reports


@pytest.fixture(autouse=True)
def scaled(request, monkeypatch):
    if "scale" in request.fixturenames:
        scale = request.getfixturevalue("scale")
        monkeypatch.setattr(tk.Toplevel, "winfo_fpixels", lambda self, _: 96 * scale)
        monkeypatch.setattr(tk.Toplevel, "winfo_screenwidth", lambda self: 3840)
        monkeypatch.setattr(tk.Toplevel, "winfo_screenheight", lambda self: 2160)


@pytest.fixture(autouse=True)
def hidden(scaled, ui, monkeypatch):
    original = ui.window

    def create(*args):
        popup, content = original(*args)
        popup.withdraw()
        return popup, content

    monkeypatch.setattr(ui, "window", create)


@pytest.mark.parametrize("session", [False, True])
def test_report_filters_details_and_revoke_no_stale_refresh(ui, session):
    gate, view = connected(ui, session)
    assert view.tree.bind("<Return>") and view.tree.bind("<Double-1>")
    assert view.tree.cget("takefocus")
    view.button.invoke()
    ui.root.update_idletasks()
    assert view.popup.bind("<Escape>")
    assert view.table.get_children()[:3] == ("0", "3", "6")
    assert len(view.root_filter["values"]) == 9
    assert len(set(view.root_filter["values"])) == 9
    view.task_filter.current(2)
    view.task_filter.event_generate("<<ComboboxSelected>>")
    ui.root.update_idletasks()
    assert view.table.get_children() == ("1",)
    row = gate.reports.return_value[1]
    read = lambda: view.body.get("1.0", "end")
    for field in ("root", "path", "task", "status", "detail", "risk"):
        assert row[field] in read()
    view.root_filter.current(2)
    view.root_filter.event_generate("<<ComboboxSelected>>")
    assert view.table.get_children() == ("1",)
    assert len(view.task_filter["values"]) == 2
    gate.reports.return_value = tuple(r for r in gate.reports.return_value if r["id"] != 1)
    gate.session_roots.return_value = tuple(r for r in gate.session_roots.return_value if r.path != row["root"])
    ui.refresh()
    assert row["root"] not in read() and row["path"] not in read()
    assert not view.tree.exists("1") and not view.table.exists("1")
    assert len(view.table.get_children()) == 7
    assert not ui.root.clipboard_append.called
    old_popup = view.popup
    view.close()
    gate.reports.return_value = ()
    ui.log("读取文件", row["path"])
    ui.refresh()
    assert not old_popup.winfo_exists() and view.popup is None
    assert not view.tree.get_children()
    assert row["path"][:18] not in str(ui.history.get(0, "end"))


def test_delivered_result_cannot_establish_answer_or_storage_and_deselection_clears(ui):
    gate, view = connected(ui, True)
    gate.reports.return_value = (dict(report(10, "example"), status="已交给本机传输层"),)
    ui.refresh()
    view.button.invoke()
    body = view.body.get("1.0", "end-1c")
    assert "无法确认" in body and "回答" in body and "保存" in body
    view.table.selection_remove(*view.table.selection())
    view._detail()
    assert not view.body.get("1.0", "end-1c")
    assert not ui.root.clipboard_append.called


def test_selection_persists_and_stopped_session_has_no_report_cache(ui):
    gate, view = connected(ui, True)
    view.tree.selection_set("1")
    view.open_selected()
    assert view.table.selection() == ("1",)
    gate.reports.return_value = (report(9, "D:\\0\\同名"), *gate.reports.return_value)
    ui.refresh()
    assert view.table.selection() == ("1",)
    assert "尾部记录1.pdf" in view.body.get("1.0", "end")
    ui.connection.stop_event.set()
    ui.refresh()
    assert view.popup is None and not view.tree.get_children() and not view.records
    view.open_selected()
    assert view.popup is None


def test_no_records_when_connection_state_is_incomplete(ui):
    gate, view = connected(ui, False)
    view.button.invoke()
    del ui.connection.stop_event
    gate.reports.reset_mock()
    ui.refresh()
    gate.reports.assert_not_called()
    assert view.popup is None and not view.records


def test_real_report_book_eviction_and_late_response_after_revoke(ui, grant):
    library, authorization = grant
    gate = library.gate
    _, view = connected(ui, False)
    ui.connection.server.gate = gate
    items = [(authorization, "列出目录", dict(path=f"目录-{n:03d}", count=1, more=False,
                                          filtered=False), "", False) for n in range(101)]
    pending = {"epoch": gate._epoch, "items": items}
    gate._finalize(pending, "已交给本机传输层")
    ui.refresh()
    assert len(view.tree.get_children()) == len(view.records) == 100
    assert view.records[0]["path"] == "目录-100"
    assert view.records[-1]["path"] == "目录-001"
    view.button.invoke()
    assert len(view.table.get_children()) == 100
    assert "目录-100" in view.body.get("1.0", "end")
    ui.root.after_idle(view.refresh)
    ui.root.after_idle(view._detail)
    gate.revoke_one(authorization.key)
    gate._finalize(pending, "已交给本机传输层")
    ui.refresh()
    ui.root.update_idletasks()
    assert not gate.reports() and not view.records and view.popup is None
    assert not view.tree.get_children()
    assert not view.roots and not view.tasks


def test_no_path_for_closed_batch_and_truthful_status_on_failure(ui):
    gate, view = connected(ui, False)
    failed = dict(report(88, "", 0), path="", summary="已处理，超出响应预算", status="未返回",
                  risk="output_limit", detail="已处理，超出响应预算")
    unknown = dict(report(89, "", 0), path="", risk="", status="传输状态未知", summary="传输状态未知")
    missing = dict(report(90, "D:\\资料", 1), risk="", summary="已覆盖 42 / 50 字符")
    gate.reports.return_value = (failed, unknown, missing)
    ui.refresh()
    assert view.tree.item("88", "values")[-1] == "未返回"
    assert view.tree.item("89", "values")[-1] == "传输状态未知"
    assert view.tree.item("90", "values")[-1] == "待补读"
    view.button.invoke()
    body = view.body.get("1.0", "end")
    assert "当前目录" not in body and "未保留路径" in body
    assert "超出响应预算" in body


@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 2])
@pytest.mark.parametrize("session", [True, False])
def test_compact_report_legibility_at_minimum_size(ui, scale, session):
    window = ui.root
    gate, view = connected(ui, session)
    assert ui.scale == scale
    assert window.winfo_reqheight() <= window.minsize()[1]
    assert view.tree.master.winfo_reqwidth() <= ui.px(560)
    face = font.Font(window, font=ui.font(12))
    cells = view.tree.item("1", "values")
    assert cells[0] == "12:13:14" and cells[1] == "读取文件 OCR"
    assert cells[2].endswith("尾部记录1.pdf") and "核对" in cells[4]
    for col, text in zip(view.tree["columns"], cells):
        assert face.measure(text) + ui.px(7) <= view.tree.column(col, "width")
    assert len(view.tree.get_children()) == 8
    if session:
        assert len(ui.session.rows.winfo_children()) == 8
    view.button.invoke()
    window.update_idletasks()
    assert view.popup.winfo_reqwidth() <= view.popup.minsize()[0]
    assert view.popup.winfo_reqheight() <= view.popup.minsize()[1]
    view.close()

@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 2])
def test_query_denials_fit_the_footer_and_reset_on_disconnect(ui, scale):
    gate, _ = connected(ui, True)
    gate.per_request = True
    gate.query_access.return_value = dict(issued=9876, denied=125, stale_reference=25, outside_scope=99)
    ui.connection.server.requests = 25930
    ui.connection.server.calls = 10001
    ui.refresh()
    ui.root.update_idletasks()
    tip = ui.session.traffic
    assert "临时授权 9876" in tip["text"] and "授权前拒绝 125" in tip["text"]
    assert tip.master.winfo_reqwidth() <= ui.root.minsize()[0] - 2 * ui.px(25)
    ui.session.reset()
    assert not tip["text"] and not ui.session.activity["text"]


@pytest.mark.parametrize("scale", [0.78, 1, 1.25, 1.5, 2])
def test_invocation_counts_fit_with_eight_shared_folders(ui, scale):
    gate, _ = connected(ui, True)
    gate.per_request = True
    gate.query_access.return_value = dict(issued=9876, denied=125, stale_reference=25, outside_scope=99)
    server = ui.connection.server
    server.requests, server.attempts, server.lists = 25930, 10002, 1012
    for calls in (0, 10001):
        server.calls = calls
        ui.refresh()
        if calls:
            ui.session.event("本次读取已释放")
        ui.root.update_idletasks()
        view = ui.session
        assert "调用尝试 10002" in view.traffic["text"]
        if calls:
            status = view.activity["text"]
            assert "已释放" in status and "主目录仍共享" in status and "网页核对" in status
            assert "已保存" not in status and "已收到" not in status
            assert view.activity.winfo_reqwidth() <= ui.px(455)
        assert view.traffic.master.winfo_reqwidth() <= ui.root.minsize()[0] - 2 * ui.px(25)
        assert ui.root.winfo_reqheight() <= ui.root.minsize()[1]
        assert len(view.rows.winfo_children()) == 8
        for row in view.rows.winfo_children():
            assert row.winfo_reqwidth() + ui.px(150) <= ui.root.minsize()[0] - 2 * ui.px(25)


def test_session_completion_and_keyboard_feedback_with_reports(ui):
    _, view = connected(ui, True)
    ui.session.event("任务已关闭")
    text = ui.session.activity.cget("text")
    assert "模型" in text and "仍共享" in text and ":" in text
    assert view.records
    actions = [ui.session.revoke_all, ui.session.rows.winfo_children()[0].winfo_children()[-1]]
    for b in actions:
        assert b.bind("<FocusIn>") and b.bind("<FocusOut>")
