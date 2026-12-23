"""User-facing routing, evidence positions and answer boundaries. Real offline MCP, no browser."""
import json

import pytest

import endpoint
from local_status import sample
from test_linked_evidence import KEY, OUTCOME, place, record, setup_search
from test_local_status import running
from test_request_reads import site
from test_session_view import ui, pick


def test_active_example_is_an_editable_task_not_a_badge_or_script(ui, files):
    view = ui.session
    view.open()
    for name in ("first", "second"):
        path = files / name
        path.mkdir()
        pick(view, path)
    roots = view.selection.roots
    view.start.invoke()
    conn = ui.connection
    gate = conn.server.gate
    gate.session_roots.return_value = roots
    gate.grants.return_value = ()
    conn.connected.set()
    ui.event(ui.group, "_connected")
    view.copy(roots[0])
    text = ui.root.clipboard_append.call_args.args[0]
    assert "只用本条消息中选定的应用" in text and "相对路径" in text
    assert text.count(roots[0].path) == 1 and roots[1].path not in text
    assert all(s not in text for s in ("@", "read_file", "read_shared_folder", "open_folder", "search_text"))
    message = view.activity.cget("text")
    assert "@" in message and "选择 Local Folders" in message and "未发送" in message
    gate.session_paused = True
    view.copy(roots[1])
    ui.root.clipboard_append.assert_called_once()


@pytest.mark.parametrize(("numbered", "at"), [(True, 390), (False, 460)])
def test_single_file_has_exact_citations_and_root_relative_local_landmarks(site, numbered, at):
    server, call, docs, _ = site
    sub = docs / "nested"
    sub.mkdir()
    place(sub, record(numbered))
    args = setup_search(call, docs)
    result = call("search_text", **args, subfolder="nested")
    hit, = result["results"]
    assert hit["context"]["items"][0]["line"] == at
    hint = result["task_hint"]
    assert f"lines 1 and {at}" in hint and "context.items" in hint
    assert "if supported" in hint.lower() and "conflict" in hint.lower()
    assert KEY not in hint and OUTCOME not in hint and hit["path"] not in hint
    details = server.gate.reports()[0]["detail"]
    assert r"docs\nested\candidate.txt" in details
    assert "命中位置" in details and "第 1 行" in details and f"第 {at} 行" in details
    assert "不计入全文覆盖" in details
    for item in (KEY, OUTCOME, args["folder_id"], hit["version"]):
        assert item not in details
    status = json.dumps(sample(running(server), endpoint.VERSION), ensure_ascii=False)
    assert "candidate.txt" not in status and "nested" not in status
    assert server.gate.revoke_root(server.gate.session_roots()[0])
    assert not server.gate.reports()


def test_many_matches_have_a_bounded_local_guide_and_no_unfounded_finality(site):
    server, call, docs, _ = site
    args = setup_search(call, docs)
    data = call("search_text", folder_id=args["folder_id"], query="cobalt", snippets=False)
    assert data["matched_files"] == 4 and "Positions only" in data["task_hint"]
    info = server.gate.reports()[0]["detail"]
    assert info.count("命中位置") == 3 and "仅列前 3 处" in info
    assert "cobalt" not in info and "sample" not in info
    assert "docs" in info
    place(docs, record(True))
    place(docs, "pointer " + KEY, "summary.md")
    multi = call("search_text", **args)
    assert len(multi["results"]) == 2
    assert "lines 1 and 390" not in multi["task_hint"]


def test_short_file_locations_are_relative_to_main_grant_even_after_auto_release(site):
    server, call, docs, _ = site
    place(docs, "Title\n" + KEY + " no other text")
    result = call("search_text", **setup_search(call, docs))
    assert result["results"][0]["matches"][0]["line"] == 2
    detail = server.gate.reports()[0]["detail"]
    assert r"docs\candidate.txt" in detail and "第 2 行" in detail
    assert "no other text" not in detail and KEY not in detail
    assert not server.gate.grants() and server.gate.released == 2


def test_wrong_subfolder_does_not_disprove_a_link_elsewhere(site):
    server, call, docs, _ = site
    wrong = docs / "other"
    wrong.mkdir()
    place(wrong, "unrelated")
    place(docs, record(True))
    args = setup_search(call, docs)
    no = call("search_text", **args, subfolder="other")
    assert no["scope_complete"] and no["matched_files"] == 0
    hint = no["task_hint"]
    assert "subfolder" in hint and "record ID" in hint and "user" in hint
    assert "命中位置" not in server.gate.reports()[0]["detail"]
    assert call("search_text", **args)["matched_files"] == 1


@pytest.mark.parametrize("fields", [["Received", "missing", "unknown"], ["Received", "receipt", "unknown"]])
def test_zero_optional_label_count_does_not_hide_an_exact_link(site, fields):
    _, call, docs, _ = site
    place(docs, record(True))
    data = call("search_text", **setup_search(call, docs), context_terms=fields)
    row, = data["results"]
    assert row["context"]["counts"][-1] == 0
    hint = data["task_hint"]
    assert "lines 1 and 390" in hint and "context.items" in hint
    assert "counts" in hint and "literal" in hint and "only" in hint
    assert "if supported" in hint.lower() and "conflict" in hint.lower()
    assert "No reread" not in hint and all(field not in hint for field in fields)


def test_a_filtered_miss_need_not_be_an_identifier_search(site):
    _, call, docs, _ = site
    args = setup_search(call, docs)
    hint = call("search_text", folder_id=args["folder_id"], pattern="*.md", query="correction")["task_hint"]
    assert "If tracing a record ID" in hint and "Keep the record ID" not in hint


def test_replaced_response_has_no_recovery_locations(site, monkeypatch):
    import delivery
    server, call, docs, _ = site
    place(docs, record())
    args = setup_search(call, docs)
    monkeypatch.setattr(delivery, "_same_result", lambda *a: False)
    call("search_text", **args)
    row = server.gate.reports()[0]
    assert row["status"] == "未返回"
    assert "candidate.txt" not in str(row) and "命中位置" not in str(row)
    assert OUTCOME not in str(row) and KEY not in str(row)


@pytest.mark.parametrize(("name", "location"), [("a.pdf", "第 7 页"), ("a.xlsx", "第 7 张工作表"),
                                                 ("a.pptx", "第 7 张幻灯片"), ("a.docx", "提取文字")])
def test_page_numbers_not_reused_as_excel_rows_or_docx_pages(name, location):
    import delivery
    text = delivery.match_location(name, 7, 3)
    assert location in text and "第 3 行" in text
    if not name.endswith(".pdf"):
        assert "第 7 页" not in text


def test_late_or_out_of_scope_request_never_counts_as_a_temporary_grant(site):
    server, call, docs, other = site
    ui = running(server)
    snapshot = lambda: sample(ui, endpoint.VERSION)
    gate = server.gate
    # A surrounding directory can be a valid Windows folder but is outside both roots.
    assert call("read_shared_folder", path=str(other.parent))["code"] == "outside_scope"
    s = snapshot()
    assert s["executions"] == 1 and s["tasks"] == s["released"] == 0
    assert s["query_access"] == dict(issued=0, denied=1, outside_scope=1, stale_reference=0)
    assert not s["recent"] and s["last_end"] is None
    s["query_access"]["denied"] = 500  # Snapshots must not mutate the live counter.
    ref = call("read_shared_folder", path=str(docs))["folder_id"]
    assert call("read_file", folder_id=ref, path="0.txt")["text"] == "cobalt sample 0"
    assert "code" in call("read_file", folder_id=ref, path="missing-private.txt")
    assert gate.revoke_root(gate.session_roots()[0])
    assert call("list_files", folder_id=ref)["code"] == "stale_reference"
    assert call("read_shared_folder", path=str(other))["entries"]
    assert call("list_files", nonsense=True)["code"]  # Rejected before dispatch.
    s = snapshot()
    assert s["executions"] == 6 and s["released"] == 4 and s["tasks"] == 0
    assert s["query_access"] == dict(issued=4, denied=2, outside_scope=1, stale_reference=1)
    assert not any(value in json.dumps(s) for value in (ref, "missing-private", "cobalt", other.parent.name))
    gate.stop()
    assert "query_access" not in snapshot()
    assert gate.query_access() == dict(issued=0, denied=0, outside_scope=0, stale_reference=0)


def test_denials_do_not_cross_the_grant_boundary_or_leak_between_connections(files):
    from concurrent.futures import ThreadPoolExecutor
    from filesystem import Denied
    from test_request_reads import setup_gate
    gate = setup_gate(files)

    def denied(i):
        with pytest.raises(Denied):
            if i % 2:
                with gate.query_scope("qa", reference="expired"):
                    pytest.fail()
            else:
                with gate.query_scope("qa", path=str(files)):
                    raise Denied("outside_scope", "after the grant")

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(denied, range(32)))
    assert gate.query_access() == dict(issued=16, denied=16, outside_scope=0, stale_reference=16)
    assert gate.released == 16 and not gate.grants()
    second = setup_gate(files)
    assert second.query_access() == dict(issued=0, denied=0, outside_scope=0, stale_reference=0)
    gate.stop()
    second.stop()
    denied(1)
    assert not any(gate.query_access().values())


def test_traffic_distinguishes_invocation_and_grant_on_current_root(ui, site):
    import desktop
    server, call, docs, other = site
    conn = desktop.Connection.return_value
    conn.server = server
    conn.connected.set()
    ui.connection = conn
    ui.session.opened = True
    ui.on_connected()
    call("tools/list")
    ui.refresh()
    discovery = ui.session.traffic["text"]
    assert "清单请求 1" in discovery and "工具执行 0" in discovery and "未读取文件" in discovery
    call("read_shared_folder", path=str(other.parent))
    call("read_shared_folder", path=str(docs))
    ui.refresh()
    label = ui.session.traffic["text"]
    assert "工具执行 2" in label and "临时授权 1" in label and "授权前拒绝 1" in label
    assert "未读取文件" not in label
    ui.log("未完成", "outside_scope")
    assert "超出共享范围" in ui.session.activity["text"]
    ui.log("未完成", "stale_reference")
    assert "目录引用失效" in ui.session.activity["text"]
    assert "第 1 次" in ui.session.recent.get(0)
    ui.log("未完成", "outside_scope")
    assert "第 2 次" in ui.session.recent.get(0)
    ui.log("未完成", "not-a-code-" + str(docs))
    assert "not-a-code" not in ui.session.activity["text"] + str(ui.session.recent.get(0, "end"))
    ui.connection = None
    ui.session.refresh()
    assert not ui.session.traffic["text"]


def test_discovery_and_tool_replies_preserve_request_id_type_and_value(files):
    """A 200 with an ID the client cannot match may be ignored until its timeout."""
    from concurrent.futures import ThreadPoolExecutor
    import selfcheck
    from filesystem import validate_root
    root = files / "only"
    root.mkdir()
    server = endpoint.LocalServer()
    gate = server.gate
    gate.prepare_session((validate_root(str(root)),), verified=True, per_request=True)
    server.start()
    try:
        server.app.activate(selfcheck.ORIGIN)
        token = selfcheck.pair_test(server)[0]["access_token"]
        gate.activate_session()
        headers = {"Authorization": "Bearer " + token, "MCP-Protocol-Version": "2025-11-25"}

        def rpc(rid, method, params):
            status, _, payload = selfcheck.request(server, "POST", "/mcp",
                dict(jsonrpc="2.0", id=rid, method=method, params=params), headers=headers)
            assert status == 200
            data = json.loads(payload)
            assert data["jsonrpc"] == "2.0" and "error" not in data
            assert type(data["id"]) is type(rid) and data["id"] == rid
            return data["result"]

        init = rpc(0, "initialize", dict(protocolVersion="2025-11-25", capabilities={},
                                       clientInfo=dict(name="loopback", version="1")))
        assert init["protocolVersion"] == "2025-11-25"
        status, _, _ = selfcheck.request(server, "POST", "/mcp",
            dict(jsonrpc="2.0", method="notifications/initialized"), headers=headers)
        assert status == 202
        identifiers = (1, "1", "001", "qa-fc403", -3, 9007199254740991)
        with ThreadPoolExecutor(max_workers=3) as pool:
            batches = list(pool.map(lambda rid: rpc(rid, "tools/list", {}), identifiers))
        assert all({tool["name"] for tool in batch["tools"]} == endpoint.QUERY_TOOLS for batch in batches)
        for rid, path, denied in (("00042", files, True), (42, root, False)):
            result = rpc(rid, "tools/call", dict(name="read_shared_folder", arguments=dict(path=str(path))))
            assert result.get("isError", False) is denied
        assert gate.released == 1 and not gate.grants()
    finally:
        server.stop()
