"""Ordinary Chat routing indicators. Synthetic loopback only, no account or real UI input."""
import tkinter as tk

import pytest

from test_request_reads import site
from test_session_view import pick, ui


@pytest.fixture
def active_view(ui, site):
    import desktop

    server, call, docs, _ = site
    conn = desktop.Connection.return_value
    conn.server = server
    conn.connected.set()
    ui.connection = conn
    ui.session.opened = True
    ui.on_connected()
    return ui, call, docs


@pytest.mark.parametrize("discovery", [True, False])
def test_attempt_that_never_enters_execution_is_distinct_from_no_attempt(active_view, discovery):
    ui, call, docs = active_view
    if discovery:
        call("tools/list")
    ui.refresh()
    initial = ui.session.traffic.cget("text")
    assert "工具执行 0" in initial and "调用尝试 1" not in initial
    if discovery:
        assert "清单请求 1" in initial

    # A translated key must fail schema validation before any path can be read.
    bad = call("read_shared_folder", 路径=str(docs))
    assert bad["code"] == "invalid_input"
    ui.refresh()
    label = ui.session.traffic.cget("text")
    assert "调用尝试 1" in label and "工具执行 0" in label
    assert "未读取文件" in label and str(docs) not in label
    assert "授权前拒绝 1" not in label


def test_discovery_without_a_tool_attempt_does_not_imply_denied_access(active_view):
    ui, call, _ = active_view
    call("tools/list")
    ui.refresh()
    label = ui.session.traffic.cget("text")
    assert "清单请求 1" in label and "调用尝试 0" in label
    assert "未读取文件" in label and "拒绝" not in label


def test_execution_after_invalid_input_does_not_relabel_it_as_a_denial(active_view):
    ui, call, docs = active_view
    call("tools/list")
    assert call("read_shared_folder", path=2)["code"] == "invalid_input"
    assert call("read_shared_folder", path=str(docs))["entries"]
    ui.refresh()
    label = ui.session.traffic.cget("text")
    assert "调用尝试 2" in label and "工具执行 1" in label
    assert "临时授权 1" in label and "授权前拒绝 0" in label
    assert "未读取文件" not in label
    ui.connection = None
    ui.session.refresh()
    assert not ui.session.traffic.cget("text")


def test_counter_snapshot_does_not_hold_the_lock_while_querying_permissions(active_view, monkeypatch):
    """The status reader can hold the grant lock before taking the counter lock."""
    from contextlib import contextmanager

    ui, call, docs = active_view
    call("read_shared_folder", path=str(docs))
    server = ui.connection.server
    lock, query = server._counter_lock, server.gate.query_access
    events = []

    @contextmanager
    def sample():
        with lock:
            events.append("sample")
            yield

    def permissions():
        assert not lock.locked()
        events.append("grants")
        return query()

    monkeypatch.setattr(server, "_counter_lock", sample())
    monkeypatch.setattr(server.gate, "query_access", permissions)
    ui.session.refresh()
    assert events == ["sample", "grants"]


@pytest.fixture
def shared_examples(ui, files, monkeypatch):
    # Keep the OS clipboard intact even if an unexpected click clears the draft.
    clipboard = ["original"]
    monkeypatch.setattr(ui.root, "clipboard_clear", clipboard.clear)
    monkeypatch.setattr(ui.root, "clipboard_append", clipboard.append)
    view = ui.session
    view.open()
    for label in ("Station A", "中文资料 @ 第二组"):
        directory = files / label
        directory.mkdir()
        pick(view, directory)
    roots = view.selection.roots
    view.start.invoke()
    conn = ui.connection
    server = conn.server
    server.attempts = server.lists = 0
    server.gate.per_request = True
    server.gate.session_roots.return_value = roots
    server.gate.grants.return_value = ()
    conn.connected.set()
    ui.event(ui.group, "_connected")
    rows = view.rows.winfo_children()
    assert len(rows) == 2
    buttons = [{item.cget("text"): item for item in row.winfo_children()
                if isinstance(item, tk.Button)} for row in rows]
    return ui, roots, buttons, clipboard


@pytest.mark.parametrize("which", [0, 1])
@pytest.mark.parametrize("action", ["复制中文提问", "复制英文提问"])
def test_language_copy_is_scoped_and_leaves_tool_selection_to_gemini(shared_examples, which, action):
    ui, roots, buttons, clipboard = shared_examples
    assert action in buttons[which]
    assert list(buttons[which])[:2] == ["复制英文提问", "复制中文提问"]
    buttons[which][action].invoke()
    assert len(clipboard) == 1
    message = clipboard[0]
    path = roots[which].path
    assert message.count(path) == 1 and roots[1 - which].path not in message
    task = message.replace(path, "")
    assert not any(s in task for s in ("@", "read_file", "open_folder", "read_shared_folder",
                                       "search_text", "list_files", "Local Folders"))
    if action == "复制英文提问":
        assert task.isascii()
        assert "selected" in task and "relative paths" in task and "other sources" in task
    else:
        assert "选定的应用" in task and "相对路径" in task and "其他来源" in task
    notice = ui.session.activity.cget("text")
    assert "未发送" in notice and "选择 Local Folders" in notice


@pytest.mark.parametrize("state", ["paused", "revoked", "stopping", "disconnected"])
def test_stale_copy_does_not_touch_the_clipboard(shared_examples, state):
    ui, roots, buttons, clipboard = shared_examples
    conn = ui.connection
    gate = conn.server.gate
    if state == "paused":
        gate.session_paused = True
    elif state == "revoked":
        gate.session_roots.return_value = (roots[0],)
    elif state == "stopping":
        conn.stop_event.set()
    else:
        conn.connected.clear()
    assert "复制英文提问" in buttons[1]
    buttons[1]["复制英文提问"].invoke()
    assert clipboard == ["original"]
