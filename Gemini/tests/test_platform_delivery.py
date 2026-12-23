"""Native Gemini, standard MCP content blocks and conservative coverage."""
import base64
import io
import json
import os

import pytest
from PIL import Image

import delivery
import endpoint
import library
import selfcheck
from filesystem import validate_root
from test_evidence_progress import latest
from test_request_reads import site


def test_advice_distinguishes_missing_links_from_independent_searches(site):
    server, call, docs, _ = site
    (docs / "overview.md").write_text("Case JD5-124", encoding="utf8")
    listing = call("read_shared_folder", path=str(docs))
    assert "JD5-124" not in str(listing) and server.calls == 1
    assert "independent" in endpoint.QUERY_INSTRUCTIONS.lower()
    assert "brief" in endpoint.QUERY_INSTRUCTIONS.lower()
    assert "relative sources" in endpoint.QUERY_INSTRUCTIONS.lower()
    assert "record IDs" in endpoint.QUERY_INSTRUCTIONS
    assert "before" in listing["next_action"].lower() and "id" in listing["next_action"].lower()
    assert "project name" in endpoint.QUERY_DESCRIPTIONS["search_text"]
    ref = listing["folder_id"]
    empty = call("search_text", folder_id=ref, pattern="*.txt", query="project")
    assert "record ID" in empty["task_hint"] and "JD5-124" not in str(empty)
    actual = call("search_text", folder_id=ref, pattern="*.txt", query="cobalt")
    assert actual["matched_files"] == 4 and "No hits" not in actual["task_hint"]
    assert server.calls == server.gate.released == 3


def test_optional_zero_counts_refer_only_to_hit_not_the_whole_folder(site):
    _, call, docs, _ = site
    (docs / "memo.txt").write_text("RK1534\n" + "line\n" * 30 + "voided", encoding="utf8")
    (docs / "extra.txt").write_text("correction outside the hit", encoding="utf8")
    folder = call("read_shared_folder", path=str(docs))["folder_id"]
    args = dict(folder_id=folder, query="RK1534")
    empty = call("search_text", **args, context_terms=["correction", "cancelled"])
    assert empty["results"][0]["context"] == dict(kind="fields", counts=[0, 0], items=[])
    assert "counts" in empty["task_hint"] and "this file version only" in empty["task_hint"]
    assert "outside the hit" not in str(empty) and "voided" not in str(empty)
    repeated = call("search_text", **args, context_terms=["line", "cancelled"])
    assert "All counts are zero" not in repeated["task_hint"]
    exact = call("search_text", **args, context_terms=["voided"])
    assert exact["results"][0]["context"]["items"][0]["text"] == "voided"


@pytest.mark.parametrize("queries", [True, False])
def test_platform_wire_retains_document_errors_and_picture(files, queries):
    server = endpoint.LocalServer()
    gate = server.gate
    doc = '原文 "x"\n正文含 \\ 引号与换行。'
    (files / "test.txt").write_text(doc, encoding="utf8")
    Image.new("RGB", (16, 16), "green").save(files / "test.png")
    gate.prepare_session([validate_root(str(files))], verified=True, per_request=queries)
    server.start()
    try:
        server.app.activate(selfcheck.ORIGIN)
        token = selfcheck.pair_test(server)[0]["access_token"]
        gate.activate_session()
        tools = selfcheck.rpc(server, token, "tools/list", {})["tools"]
        if queries:
            assert {v["name"] for v in tools} == endpoint.QUERY_TOOLS
            assert all(not v.get("outputSchema") for v in tools)

        def call(name, *, failed=False, **arguments):
            out = selfcheck.rpc(server, token, "tools/call", dict(name=name, arguments=arguments))
            assert bool(out.get("isError")) == failed
            blocks = out["content"]
            text = blocks[0]
            assert text["type"] == "text"
            body = json.loads(text["text"])
            if queries:
                assert "structuredContent" not in out
                assert not gate.grants()
            else:
                assert out["structuredContent"] == body
            if name == "read_image" and not failed:
                assert len(blocks) == 2
                picture = blocks[1]
                assert (picture["type"], picture["mimeType"]) == ("image", "image/jpeg")
                with Image.open(io.BytesIO(base64.b64decode(picture["data"], validate=True))) as image:
                    assert image.format == "JPEG" and image.size == (16, 16)
            else:
                assert len(blocks) == 1
            return body

        assert call("read_file", failed=True, unknown=True)["code"] == "invalid_input"
        assert call("check_connection")["version"] == endpoint.VERSION
        ref = call("read_shared_folder" if queries else "open_folder", path=str(files))["folder_id"]
        assert call("read_file", path="test.txt", folder_id=ref)["text"] == doc
        assert call("read_image", path="test.png", folder_id=ref)["version"]
        assert gate._rows[0][1]["metrics"]["delivery"] == "sent_to_transport"
        if queries:
            assert call("read_shared_folder", failed=True, path=str(files.parent))["code"] == "outside_scope"
            assert call("open_folder", failed=True, path=str(files))["code"] == "query_only"
    finally:
        server.stop()


@pytest.mark.parametrize("queries", [True, False])
def test_receipt_rejects_missing_replaced_or_additional_blocks(queries):
    pending = {"items": []}
    token = delivery._pending.set(pending)
    try:
        original = endpoint.response({"image": "YWJj", "version": "fixed"}, **({"text_only": True} if queries else {}))
    finally:
        delivery._pending.reset(token)
    body = original.model_dump(by_alias=True, exclude_none=True)
    clean = json.dumps(dict(result=body))
    assert delivery._same_result(pending, clean)
    for change in ("missing", "mime", "extra", "data", "text", "error", "format",
                   "swapped", "type", "malformed", "jsonrpc_error"):
        out = json.loads(clean)
        result = out["result"]
        blocks = result["content"]
        if change == "missing":
            blocks.pop()
        elif change == "mime":
            blocks[-1]["mimeType"] = "image/png"
        elif change == "extra":
            blocks.append(blocks[0])
        elif change == "data":
            blocks[-1]["data"] = "YWJk"
        elif change == "text":
            blocks[0]["text"] = "{}"
        elif change == "error":
            result["isError"] = True
        elif change == "format":
            if queries:
                result["structuredContent"] = json.loads(blocks[0]["text"])
            else:
                del result["structuredContent"]
        elif change == "swapped":
            blocks.reverse()
        elif change == "type":
            blocks[0]["type"] = "other"
        elif change == "malformed":
            result["content"] = None
        else:
            out["error"] = {}
        assert not delivery._same_result(pending, json.dumps(out)), change
    assert not delivery._same_result(pending, b"{bad")
    assert "YWJj" not in str(pending)


def test_short_source_means_the_existing_excerpt_is_exactly_the_file(site, monkeypatch):
    server, call, docs, _ = site
    path = docs / "start.md"
    body = "引言\nproject ALPHA-248，记录在下一处。\n"
    path.write_bytes(body.replace("\n", "\r\n").encode())
    ref = call("read_shared_folder", path=str(docs))["folder_id"]
    orig, opened = library.read_bytes, []

    def counted(root, rel, **options):
        opened.append(rel)
        return orig(root, rel, **options)

    monkeypatch.setattr(library, "read_bytes", counted)
    args = dict(folder_id=ref, query="ALPHA-248", pattern="*.md")
    out = call("search_text", **args)
    hit, = out["results"]
    match, = hit["matches"]
    assert opened == [path.name] and out["checked_files"] == 1
    assert match["excerpt"] == body and match["line"] == 2 and match["offset"] == body.index(args["query"])
    assert hit["excerpt_is_full"] is True and "short_file" not in hit
    assert "excerpt_is_full" in out["task_hint"]
    assert call("read_file", folder_id=ref, path=hit["path"], version=hit["version"])["text"] == body
    assert "short_file" in call("search_text", **args, include_short_file=True)["results"][0]
    assert server.gate.released == server.calls


def test_full_excerpt_requires_unchanged_unique_unambiguous_coverage(site, monkeypatch):
    _, call, docs, _ = site
    path = docs / "start.txt"
    key = "ALPHA-248"
    base = "开头 " + key + "。"
    ref = call("read_shared_folder", path=str(docs))["folder_id"]
    args = dict(folder_id=ref, query=key)

    def search(**options):
        result = call("search_text", **args, **options)
        assert result["matched_files"] >= 1
        assert "excerpt_is_full" not in str(result)
        return result

    for body in [base + "X" * 100 + "VOID", "X" * 66 + base, base * 2]:
        path.write_text(body, encoding="utf8")
        search()
    path.write_text(base, encoding="utf8")
    search(also=["开头"])
    search(context_terms=["未知"])
    assert "excerpt" not in search(snippets=False)["results"][0]["matches"][0]
    (docs / "unknown.bin").write_bytes(b"skip")
    assert not search()["scope_complete"]
    (docs / "unknown.bin").unlink()
    other = docs / "twin.txt"
    other.write_text(base, encoding="utf8")
    assert search()["matched_files"] == 2
    first = search(limit=1)
    assert first["next"]
    assert not search(**first["next"])["scope_complete"]
    other.unlink()
    orig = library.extract

    def replace(*a, **kwargs):
        result = orig(*a, **kwargs)
        if key in result["segments"][0]["text"]:
            st = path.stat()
            path.write_text(base.replace("248", "000"), encoding="utf8")
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        return result

    monkeypatch.setattr(library, "extract", replace)
    out = call("search_text", **args)
    assert out.get("code") == "file_changed" and key not in str(out)


@pytest.mark.parametrize("explicit", [False, True])
def test_issued_whole_hit_is_distinct_from_a_repeat_or_a_follow_up(site, explicit):
    server, call, docs, _ = site
    text = "Index AX9F28 > VX4418"
    file = docs / "chapter.md"
    file.write_text(text, encoding="utf8")
    ref = call("read_shared_folder", path=str(docs))["folder_id"]
    out = call("search_text", folder_id=ref, query="Index", include_short_file=explicit)
    assert "full_hit_chars" not in str(out)
    row = latest(server)
    assert row["full_hit_chars"] == len(text) and not row["from_full_hit"]
    assert ("evidence_chars" in row) == explicit
    assert "AX9F28" not in str(row) and "chapter.md" not in str(row)
    if not explicit:
        assert "片段已含全文" in server.gate.reports()[0]["summary"]
    call("search_text", folder_id=ref, query="VX4418", snippets=False)
    row = latest(server)
    assert row["from_full_hit"] and not row["from_read"] and not row["from_context"]
    call("read_file", folder_id=ref, path=file.name)
    row = latest(server)
    assert row["full_hit_overlap"] == len(text) and row["context_overlap"] == row["read_overlap"] == 0
    file.write_text(text + " edited", encoding="utf8")
    call("read_file", folder_id=ref, path=file.name)
    assert latest(server)["full_hit_overlap"] == 0
