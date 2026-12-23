"""Regression tests for Gemini schema hygiene, multi-file read budget,
JobObject-isolated document worker pool, and strict OAuth rotation."""
from __future__ import annotations

import asyncio
import json
import time

import pytest

import documents
import endpoint
import pairing
import selfcheck
from filesystem import Denied, validate_root
from permissions import Permissions
from test_document_windows import pages
from test_pairing import consent, pair
from test_request_reads import site


def test_query_tools_annotations_english_titles_and_window_guidance(site):
    _, call, _, _ = site
    declared = call("tools/list")
    by_name = {t["name"]: t for t in declared}
    assert by_name.keys() == endpoint.QUERY_TOOLS
    for tool in declared:
        ann = tool["annotations"]
        assert ann["readOnlyHint"] is True
        assert ann["destructiveHint"] is False
        assert ann["openWorldHint"] is False
        assert ann["idempotentHint"] is True, tool["name"]
        assert tool["title"] and tool["title"].isascii(), tool["name"]
    assert "max_chars=32000" in by_name["read_file"]["description"]
    assert "page_count=8" in by_name["read_file"]["description"]
    wire = json.dumps(declared, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(wire) < 7100

    legacy = endpoint.service(Permissions())
    legacy_tools = {t.name: t for t in asyncio.run(legacy.list_tools())}
    assert legacy_tools["read_shared_folder"].annotations.idempotent_hint is False


def test_per_request_shared_folder_multi_file_budget_and_multipage(files):
    (files / "a.txt").write_text("A" * 20000, encoding="utf-8")
    (files / "b.txt").write_text("B" * 20000, encoding="utf-8")
    pages(files / "paper.pdf", [f"Paper page {i} content" for i in range(1, 7)])

    server = endpoint.LocalServer()
    gate = server.gate
    gate.prepare_session((validate_root(str(files)),), visual_only=False, verified=True, per_request=True)
    server.start()
    try:
        server.app.activate(selfcheck.ORIGIN)
        token = selfcheck.pair_test(server)[0]["access_token"]
        gate.activate_session()

        def call(name, **kw):
            raw = selfcheck.rpc(server, token, "tools/call", dict(name=name, arguments=kw))
            return json.loads(raw["content"][0]["text"])

        res = call("read_shared_folder", path=str(files), files=["a.txt", "b.txt"])
        assert len(res["documents"]) == 2
        assert res["documents"][0]["returned_chars"] == 16000
        assert res["documents"][1]["returned_chars"] == 16000
        assert res["documents"][0]["next"]["max_chars"] == 16000

        pdf_res = call("read_shared_folder", path=str(files), files=["paper.pdf"])
        doc = pdf_res["documents"][0]
        assert [r["page"] for r in doc["ranges"]] == [1, 2, 3, 4]
        assert doc["next"]["page"] == 5
        assert doc["next"]["page_count"] == 4
    finally:
        server.stop()


def test_per_request_shared_folder_visual_only_still_caps_ocr_to_two_pages(files):
    pages(files / "scan.pdf", [f"Scan page {i} marker" for i in range(1, 6)])
    server = endpoint.LocalServer()
    gate = server.gate
    gate.prepare_session((validate_root(str(files)),), visual_only=True, verified=True, per_request=True)
    server.start()
    try:
        server.app.activate(selfcheck.ORIGIN)
        token = selfcheck.pair_test(server)[0]["access_token"]
        gate.activate_session()
        raw = selfcheck.rpc(
            server, token, "tools/call",
            dict(name="read_shared_folder", arguments=dict(path=str(files), files=["scan.pdf"])),
        )
        doc = json.loads(raw["content"][0]["text"])["documents"][0]
        assert [r["page"] for r in doc["ranges"]] == [1, 2]
        assert doc["ranges"][0]["source"] == "ocr"
        assert doc["next"]["page_count"] == 2
    finally:
        server.stop()


def test_document_worker_pool_reuse_recycle_and_discard_on_error(files, monkeypatch):
    documents.shutdown_workers()
    pdf_path = files / "multi.pdf"
    pages(pdf_path, ["Alpha line 1", "Beta line 2"])
    raw = pdf_path.read_bytes()

    try:
        first = documents.extract("pdf", raw, page=1, page_count=2)
        assert "Alpha line 1" in first["segments"][0]["text"]
        with documents._POOL_LOCK:
            assert len(documents._POOL) == 1
            pid1 = documents._POOL[0].proc.pid

        second = documents.extract("pdf", raw, page=1, page_count=2)
        assert "Beta line 2" in second["segments"][1]["text"]
        with documents._POOL_LOCK:
            assert len(documents._POOL) == 1
            assert documents._POOL[0].proc.pid == pid1
            assert documents._POOL[0].jobs == 2

        # Corrupt bytes must discard the worker rather than returning it to the pool.
        with pytest.raises(Denied) as exc:
            documents.extract("pdf", b"not-a-pdf", page=1)
        assert exc.value.code == "unreadable"
        with documents._POOL_LOCK:
            assert len(documents._POOL) == 0

        # Cancellation during checkout and after poll are covered by test_parser_lifecycle.
        fresh = documents.extract("pdf", raw, page=1)
        assert fresh["pages"] == 2
        with documents._POOL_LOCK:
            pid2 = documents._POOL[0].proc.pid
        assert pid2 != pid1

        # Recycling at MAX_WORKER_JOBS discards old worker and spawns a new one next time.
        monkeypatch.setattr(documents, "MAX_WORKER_JOBS", 2)
        documents.extract("pdf", raw, page=1)
        with documents._POOL_LOCK:
            assert len(documents._POOL) == 0
    finally:
        documents.shutdown_workers()
        with documents._POOL_LOCK:
            assert len(documents._POOL) == 0


def test_loopback_keepalive_and_strict_oauth_rotation(pair):
    import inspect
    import loopback

    src = inspect.getsource(loopback.Loopback.start)
    assert "timeout_keep_alive=65" in src

    # Strict rotation invariant: refreshing immediately invalidates old access and refresh tokens.
    args, cred, header = consent(pair, "client_secret_basic")
    first = pair.token(args, header)
    old_auth = "Bearer " + first["access_token"]
    who = pair.verify(old_auth)
    assert who

    pair.counter[0] += 600
    second = pair.token({**cred, "grant_type": "refresh_token", "refresh_token": first["refresh_token"]}, header)
    new_auth = "Bearer " + second["access_token"]
    assert pair.verify(new_auth) == who
    assert pair.verify(old_auth) == ""
    with pytest.raises(pairing.Refused):
        pair.token({**cred, "grant_type": "refresh_token", "refresh_token": first["refresh_token"]}, header)
