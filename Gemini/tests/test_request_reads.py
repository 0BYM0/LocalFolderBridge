"""Request-only Gemini connection, no public tunnel or human input."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

import endpoint
import selfcheck
import session_access
from filesystem import Denied, validate_root
from permissions import Permissions
from library import Library
from test_session_view import ui, pick


@pytest.fixture
def site(files):
    a = files / "a"
    b = files / "b"
    docs = a / "docs"
    docs.mkdir(parents=True)
    b.mkdir()
    for i in range(4):
        (docs / f"{i}.txt").write_text("cobalt sample " + str(i), encoding="utf8")
    (b / "data.txt").write_text("cobalt sample 0", encoding="utf8")
    server = endpoint.LocalServer()
    gate = server.gate
    gate.prepare_session((validate_root(str(a)), validate_root(str(b))), verified=True, per_request=True)
    server.start()
    try:
        server.app.activate(selfcheck.ORIGIN)
        token = selfcheck.pair_test(server)[0]["access_token"]
        gate.activate_session()

        def call(name, **kw):
            if name == "tools/list":
                return selfcheck.rpc(server, token, name, {})["tools"]
            raw = selfcheck.rpc(server, token, "tools/call", dict(name=name, arguments=kw))
            assert not gate.grants() and not gate._pending
            assert "structuredContent" not in raw
            return json.loads(raw["content"][0]["text"])

        yield server, call, docs, b
    finally:
        server.stop()


def test_tool_contract_and_continuation(site):
    server, call, docs, b = site
    gate = server.gate
    declared = call("tools/list")
    assert {t["name"] for t in declared} == endpoint.QUERY_TOOLS
    assert all(t["annotations"]["readOnlyHint"] for t in declared)
    for name in ("open_folder", "close_folder", "read_batch"):
        assert call(name, path=str(docs))["code"] == "query_only"
    assert call("read_shared_folder", path=str(b.parent))["code"] == "outside_scope"
    first = call("read_shared_folder", path=str(docs))
    ref = first["folder_id"]
    assert first["task"] is False and len(first["entries"]) == 4
    assert gate.last_end["reason"] == "request"
    assert not gate._find(ref)
    listing = call("list_files", folder_id=ref, limit=1)
    assert call("list_files", folder_id=ref, offset=1, snapshot=listing["snapshot"])["entries"]
    search = call("search_text", folder_id=ref, query="cobalt", limit=1)
    assert call("search_text", folder_id=ref, query="cobalt", **search["next"])["results"]
    assert call("search_text", folder_id=ref, query="sample", **search["next"])["code"] == "listing_changed"
    head = call("read_file", folder_id=ref, path="0.txt", max_chars=6)
    assert head["text"] == "cobalt"
    assert call("read_file", folder_id=ref, path="0.txt", **head["next"])["text"] == " sample 0"
    assert call("read_file", folder_id=ref, path="0.txt", offset=6)["code"] == "file_changed"
    other = call("read_shared_folder", path=str(docs), files=["0.txt"])
    assert other["folder_id"] != ref and other["documents"][0]["text"] == "cobalt sample 0"
    assert call("read_file", folder_id=other["folder_id"], path="0.txt", **head["next"])["code"] == "file_changed"
    (docs / "0.txt").write_text("cobalt sample x", encoding="utf8")
    assert call("read_file", folder_id=ref, path="0.txt", **head["next"])["code"] == "file_changed"
    assert gate.reports() and gate.released >= 11
    assert gate.revoke_root(gate.session_roots()[0])
    assert not gate.reports()
    assert call("list_files", folder_id=ref)["code"] == "stale_reference"
    assert call("read_shared_folder", path=str(b))["entries"]


def test_replaced_directory_and_live_revocation(site):
    server, call, docs, b = site
    ref = call("read_shared_folder", path=str(docs))["folder_id"]
    docs.rename(docs.parent / "old")
    docs.mkdir()
    (docs / "0.txt").write_text("replacement", encoding="utf8")
    assert call("read_file", folder_id=ref, path="0.txt")["code"] == "changed_root"
    assert not server.gate.grants()


def setup_gate(files):
    gate = Permissions()
    gate.prepare_session((validate_root(str(files)),), verified=True, per_request=True)
    gate.bind("qa")
    gate.activate_session()
    return gate


def test_cancel_parallel_eviction_and_disconnect(files, monkeypatch):
    gate = setup_gate(files)
    with pytest.raises(Denied):
        gate.request(str(files), "qa")
    with pytest.raises(Denied):
        gate.chat_grant(str(files), "qa")
    with gate.query_scope("qa", path=str(files)) as g:
        ref = g.locator
    def invoke(_):
        with gate.query_scope("qa", reference=ref) as x:
            Library(gate).listing(x)
            return x.key
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(invoke, range(40)))) == 40
    assert gate.released == 41 and not gate.grants()
    with pytest.raises(asyncio.CancelledError):
        with gate.query_scope("qa", reference=ref):
            raise asyncio.CancelledError
    assert not gate.grants()
    with pytest.raises(Denied):
        with gate.query_scope("wrong", reference=ref):
            pytest.fail()
    monkeypatch.setattr(session_access, "MAX_REFERENCES", 1)
    with gate.query_scope("qa", path=str(files)) as g:
        current = g.locator
    with pytest.raises(Denied):
        invoke(0)
    gate.stop()
    assert not gate._references
    gate = setup_gate(files)
    with pytest.raises(Denied):
        with gate.query_scope("qa", reference=current):
            pytest.fail()
    gate.stop()


def test_release_is_not_permission_to_send(files):
    gate = setup_gate(files)
    messages = []
    async def app(scope, receive, send):
        with gate.query_scope("qa", path=str(files)):
            pass
        assert not gate.grants()
        await send({"type":"http.response.start", "status":200, "headers":[]})
        await send({"type":"http.response.body", "body":b"must not leak"})

    async def send(m):
        messages.append(m)
        gate.revoke_root(gate.session_roots()[0])

    with pytest.raises(ConnectionAbortedError):
        asyncio.run(gate.guard_mcp(app)({"type":"http"}, None, send))
    assert len(messages) == 1 and gate.last_end["reason"] == "revoked"
    assert not gate._references and not gate.grants()


def test_default_connection_exposes_only_queries(ui, files):
    import desktop
    gate = Permissions(ui.log, wait=0)
    desktop.Connection.return_value.server.gate = gate
    v = ui.session
    ui.session_btn.invoke()
    assert v.per_request.get() and not v.selection.roots
    pick(v, files)
    assert not v.options.winfo_manager() and not v.text_layer.get()
    assert "逐请求只读" in v.summary["text"]
    desktop.Connection.assert_not_called()
    v.start.invoke()
    assert gate.per_request and "逐请求只读" in v.policy["text"]
    assert {t.name for t in asyncio.run(endpoint.service(gate).list_tools())} == endpoint.QUERY_TOOLS


@pytest.mark.parametrize("action", ["clear", "cancel"])
def test_opt_out_lasts_only_for_this_selection(ui, files, action):
    v = ui.session
    v.open()
    v.advanced.invoke()
    v.query_option.invoke()
    pick(v, files)
    v.remove(0)
    pick(v, files)
    assert not v.per_request.get()
    v.pdf_option.invoke()
    if action == "cancel":
        v.cancel()
        v.open()
    else:
        v.clear()
    assert v.per_request.get() and not v.selection.roots
    assert not v.text_layer.get() and not v.options.winfo_manager() and not ui.connection


def test_cross_root_preview_long_text_and_probe(site):
    from PIL import Image
    from test_local_status import running
    from local_status import sample
    server, call, docs, b = site
    (docs / "long.txt").write_text("a" * 35000 + "tail", encoding="utf8")
    Image.new("RGB", (32, 32), "#123456").save(docs / "test.png")
    a_ref = call("read_shared_folder", path=str(docs))["folder_id"]
    b_ref = call("read_shared_folder", path=str(b))["folder_id"]
    assert call("read_image", folder_id=a_ref, path="test.png")["version"]
    first = call("read_file", folder_id=a_ref, path="long.txt", max_chars=32000)
    assert first["returned_chars"] == 32000
    assert call("read_file", folder_id=a_ref, path="long.txt", **first["next"])["text"].endswith("tail")
    assert call("read_file", folder_id=b_ref, path="data.txt", **first["next"])["code"] == "file_changed"
    assert call("read_file", folder_id=a_ref, path="../b/data.txt").get("code")
    stats = sample(running(server), endpoint.VERSION)
    assert stats["released"] == 7 and stats["per_request"] and stats["tasks"] == 0
    assert stats["roots"] == 2 and stats["last_end"]["reason"] == "request"
    assert all(ref not in str(stats) for ref in [a_ref, b_ref, "long.txt", "test.png"])
    server.gate.revoke_root(server.gate.session_roots()[0])
    assert call("read_file", folder_id=b_ref, path="data.txt")["text"] == "cobalt sample 0"
    server.gate.bind("other")
    assert not server.gate._references and not server.gate.session_roots()


def test_pause_and_timeout(files):
    ticks = [0]
    g = Permissions(clock=lambda: ticks[0])
    g.prepare_session([validate_root(str(files))], verified=True, per_request=True)
    g.bind("qa")
    g.activate_session()
    g.confirm_heartbeat()
    with g.query_scope("qa", path=str(files)) as grant:
        ref = grant.locator
    for t in [65, 121]:
        ticks[0] = t
        with pytest.raises(Denied):
            with g.query_scope("qa", reference=ref):
                pytest.fail()
        assert not g.grants()
    assert not g._references and not g.session_roots()
    g.stop()
