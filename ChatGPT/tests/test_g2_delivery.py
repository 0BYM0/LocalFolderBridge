"""Observe the final MCP response rather than intermediate parser output."""
import asyncio
import json
import pytest

import endpoint
import selfcheck
from filesystem import validate_root

BLUE = hasattr(selfcheck, "pair_test")


@pytest.fixture
def wire(files):
    app = endpoint.LocalServer()
    roots = (validate_root(str(files)),)
    app.gate.prepare_session(roots, verified=True)
    app.start()
    try:
        if BLUE:
            app.app.activate(selfcheck.ORIGIN)
            token = selfcheck.pair_test(app)[0]["access_token"]
        app.gate.activate_session()
        def call(name, **args):
            packet = dict(name=name, arguments=args)
            result = (selfcheck.rpc(app, token, "tools/call", packet) if BLUE else
                      selfcheck.rpc(app.url, "tools/call", packet, app.key))
            return result["structuredContent"]
        yield app.gate, call, roots[0]
    finally:
        app.stop()


def test_reports_survive_task_close_but_not_parent_revocation(wire, files):
    gate, call, root = wire
    (files / "run.txt").write_bytes(b"private words")
    key = call("open_folder", path=str(files))["folder_id"]
    first = call("read_file", folder_id=key, path="run.txt", max_chars=7)
    assert first["text"] == "private"
    row = gate.reports()[0]
    assert "7 / 13" in row["summary"] and row["priority"] == 1
    assert row["status"] == "已交给本机传输层"
    call("read_file", folder_id=key, path="RUN.txt", **first["next"])
    assert "取齐" in gate.reports()[0]["summary"]
    call("search_text", folder_id=key, query="private")
    assert "1" in gate.reports()[0]["summary"]
    call("close_folder", folder_id=key)
    rows = gate.reports()
    assert len(rows) == 3 and all(x["root"] == str(files) for x in rows)
    assert "private" not in str(rows) and key not in str(rows)
    assert gate.revoke_root(root) and not gate.reports()


@pytest.mark.parametrize("mode", ["cancel", "failed", "substitute", "revoke"])
def test_error_or_cancelled_delivery_cannot_complete_coverage(files, grant, mode):
    lib, g = grant
    gate = lib.gate
    (files / "x.txt").write_text("not-shared")
    async def app(scope, receive, send):
        item = lib.read(g, "x.txt")
        from delivery import stage
        stage(g, "读取文件", item)
        response = endpoint.response(item)
        assert not g.progress
        if mode == "cancel":
            raise asyncio.CancelledError
        await send({"type":"http.response.start", "status":200, "headers":[]})
        if mode == "revoke":
            gate.revoke()
        res = {"error":"replaced"} if mode == "substitute" else {"result":{
            "content":[{"type":"text","text":response.content[0].text}], "structuredContent": item}}
        await send({"type":"http.response.body", "body":json.dumps(res).encode()})

    async def transport(data):
        if data["type"] == "http.response.body" and mode == "failed":
            raise ConnectionError

    try:
        asyncio.run(gate.guard_mcp(app)({"type":"http"}, None, transport))
    except (asyncio.CancelledError, ConnectionError):
        assert mode in ("cancel", "failed", "revoke")
    assert not g.progress
    if mode == "revoke":
        assert not gate.reports()
    else:
        row = gate.reports()[0]
        assert row["priority"] == 0 and "取齐" not in row["summary"]
        assert "not-shared" not in str(row)

def test_visible_scope_and_failures_have_locations_without_protected_names(wire, files):
    gate, call, root = wire
    d = files / "samples"
    d.mkdir()
    (d / "raw.bin").write_bytes(b"\x93NUMPYprivate contents")
    (d / "private-key.bin").write_bytes(b"forbidden")
    key = call("open_folder", path=str(files))["folder_id"]
    call("list_files", folder_id=key, subfolder="samples")
    call("search_text", folder_id=key, subfolder="samples", query="unshared")
    assert all(r["path"]=="samples" for r in gate.reports())
    call("read_file", folder_id=key, path="samples/raw.bin")
    row = gate.reports()[0]
    assert "raw.bin" in row["path"] and "NPY" in row["detail"]
    call("read_file", folder_id=key, path="samples/private-key.bin")
    out = str(gate.reports())
    assert "private-key" not in out and "private contents" not in out and "unshared" not in out
