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


@pytest.mark.skipif(not BLUE, reason="Gemini native batch only")
def test_over_budget_second_record_is_not_coverage(wire, files):
    gate, call, root = wire
    for file in ("one.txt", "two.txt"):
        (files / file).write_bytes(b"PRIVATE"*6000)
    data = call("read_batch", folders=[str(files)], request_id="two-steps", steps=[
        dict(folder=1, path="one.txt", max_chars=32000),
        dict(folder=1, path="two.txt", max_chars=16000)])
    one, two = data["results"]
    assert len(one["text"]) == 32000 and two["error"] == "output_limit" and "text" not in two
    assert two["path"] == "two.txt"
    failure, success = gate.reports()[:2]
    assert success["path"] == "one.txt" and "32,000" in success["summary"]
    assert failure["path"] == "two.txt" and failure["status"] == "未返回"
    assert "PRIVATE" not in str(gate.reports()) and "取齐" not in failure["summary"]
    assert not gate.grants()
    gate.revoke_root(root)
    assert not gate.reports()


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


def test_final_batch_limit_includes_metadata_errors_and_repeated_steps(wire, files):
    gate, call, root = wire
    path = "a" * 180 + ".txt"
    (files / path).write_bytes(b"z" * 50000)
    (files / "raw.bin").write_bytes(b"\x93NUMPYprivate")
    data = call("read_batch", folders=[str(files)], request_id="budget", steps=[
        dict(folder=1, path=path, max_chars=32000), dict(folder=1, path=path, max_chars=14200),
        dict(folder=1, path="raw.bin"), *[dict(folder=1, path=path, max_chars=10000)]*5])
    assert len(json.dumps(data, ensure_ascii=False, separators=(",",":"))) <= 48000
    assert len(data["results"]) == 8
    assert "NPY" in data["results"][2]["detail"] and "private" not in str(data)
    assert "output_limit" in str(data["results"][-1])
    assert all("text" not in x for x in data["results"] if "error" in x)
    assert len(gate.reports()) == 8


def test_same_batch_steps_can_close_a_gap(wire, files):
    gate, call, root = wire
    (files / "r.txt").write_bytes(b"abcdef")
    data = call("read_batch", folders=[str(files)], request_id="steps2", steps=[
        dict(folder=1, path="r.txt", max_chars=3), dict(folder=1, path="r.txt", offset=3)])
    assert [x["text"] for x in data["results"]] == ["abc","def"]
    assert "取齐" in gate.reports()[0]["summary"]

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
