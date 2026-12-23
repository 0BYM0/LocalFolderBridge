"""Local-only checks for side-panel consent, stale selection and manual continuations."""

import os
import secrets

import pytest

import chat_packets
from chat_bridge import Desk
from filesystem import Denied


@pytest.fixture
def exchange(files):
    who = secrets.token_hex(32)
    desk = Desk()

    def run(op, **params):
        return desk.dispatch(who, {"op": op, **params})

    run("request", path=str(files))
    assert desk.decide(desk.gate.state()[1].request_id, True, 60)
    try:
        yield run
    finally:
        run("close")


def follow(run, packet, action):
    return run("next", reply=f"LF {packet['token']} {action}")


def test_stale_number_does_not_acquire_a_new_meaning_after_refresh(files, exchange):
    run = exchange
    (files / "b.txt").write_bytes(b"ORIGINAL")
    before = run("snapshot")
    assert before["paths"] == ["b.txt"]
    (files / "a.txt").write_bytes(b"UNVERIFIED")
    after = run("refresh", revision=before["revision"])
    assert after["paths"] == ["a.txt", "b.txt"] and after["revision"] != before["revision"]
    for stale in ({}, {"revision": before["revision"]}):
        for op in ("subset", "direct"):
            with pytest.raises(Denied):
                run(op, ids=[1], **stale)
    selected = run("direct", ids=[2], revision=after["revision"])
    assert "ORIGINAL" in selected["text"] and "UNVERIFIED" not in selected["text"]
    assert after["revision"] not in selected["text"]


def test_snapshot_status_is_private_to_the_approved_client(files):
    desk = Desk()
    who, other = secrets.token_hex(32), secrets.token_hex(32)
    request = {"op": "direct", "ids": [1]}
    with pytest.raises(Denied) as absent:
        desk.dispatch(other, request)
    desk.dispatch(who, {"op": "request", "path": str(files)})
    assert desk.decide(desk.gate.state()[1].request_id, True, 60)
    try:
        desk.dispatch(who, {"op": "snapshot"})
        with pytest.raises(Denied) as foreign:
            desk.dispatch(other, request)
        assert foreign.value.code == absent.value.code
    finally:
        desk.dispatch(who, {"op": "close"})


def test_refresh_keeps_layer_discards_stale_indices_and_does_not_read(files, exchange, monkeypatch):
    run = exchange
    sub = files / "scope"
    sub.mkdir()
    (files / "outside.txt").write_text("OUT", encoding="utf8")
    (sub / "b.txt").write_text("BEFORE", encoding="utf8")
    run("catalog")
    layer = run("browse", id=1)
    first = run("subset", ids=[1])
    (sub / "a.txt").write_text("NEW", encoding="utf8")
    assert run("catalog") == layer
    with monkeypatch.context() as mp:
        mp.setattr(chat_packets.Library, "read", lambda *a, **kw: pytest.fail("read during refresh"))
        again = run("refresh")
    assert again["paths"] == ["scope/a.txt", "scope/b.txt"] and again["folder"] == "scope"
    assert "NEW" not in str(again)
    with pytest.raises(Denied):
        follow(run, first, "READ 1")
    second = run("subset", ids=[2])
    assert second["token"] != first["token"]
    assert "BEFORE" in follow(run, second, "READ 1")["text"]


def test_end_of_round_does_not_claim_the_tail_was_read(files, exchange):
    run = exchange
    (files / "scope.txt").write_text("A" * 100000 + "FINAL", encoding="utf8")
    run("catalog")
    packet = run("index")
    for start in range(0, 86400, 14400):
        packet = follow(run, packet, f"READ 1:1:{start}")
    assert "FINAL" not in packet["text"] and not packet["token"]
    assert "提供完毕" not in packet["text"] and "继续阅读的编号" not in packet["text"]
    assert "未读" in packet["text"] and packet["resume"]
    assert packet["resume"] not in packet["text"] and " READ " not in packet["text"]
    with pytest.raises(Denied):
        run("resume", key=secrets.token_hex(16))
    with pytest.raises(Denied):
        run("resume", key=packet["resume"], offset=0)
    tail = run("resume", key=packet["resume"])
    assert "FINAL" in tail["text"] and "从字符 86400" in tail["text"]
    assert not tail["token"] and not tail.get("resume") and tail["step"] == packet["step"]
    with pytest.raises(Denied):
        run("resume", key=packet["resume"])


def test_manual_continuation_is_scoped_to_actual_unread_segments(files, exchange, monkeypatch):
    run = exchange
    monkeypatch.setattr(chat_packets, "MAX_STEPS", 1)
    (files / "a.txt").write_text("DONE", encoding="utf8")
    (files / "b.txt").write_text("乙" * 42000 + "LAST", encoding="utf8")
    (files / "c.txt").write_text("UNSELECTED", encoding="utf8")
    run("catalog")
    packet = follow(run, run("subset", ids=[1, 2]), "READ 1,2")
    assert "DONE" in packet["text"]
    second = run("resume", key=packet["resume"])
    assert "从字符 7200" in second["text"]
    assert "DONE" not in second["text"] and "UNSELECTED" not in second["text"]
    assert second["resume"] != packet["resume"] and not second["token"]
    with pytest.raises(Denied):
        run("resume", key=packet["resume"])
    run("refresh")
    with pytest.raises(Denied):
        run("resume", key=second["resume"])


def test_changed_content_cannot_be_combined_with_previous_text(files, exchange):
    run = exchange
    f = files / "a.txt"
    f.write_bytes(b"A" * 30000)
    before = f.stat()
    run("catalog")
    packet = follow(run, run("index"), "READ 1")
    f.write_bytes(b"B" * 30000)
    os.utime(f, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(Denied):
        follow(run, packet, "READ 1:1:14400")


def test_manual_tail_after_last_step_still_requires_original_bytes(files, exchange, monkeypatch):
    run = exchange
    monkeypatch.setattr(chat_packets, "MAX_STEPS", 1)
    f = files / "a.txt"
    f.write_bytes(b"A" * 20000)
    before = f.stat()
    run("catalog")
    packet = follow(run, run("index"), "READ 1")
    assert packet.get("resume")
    f.write_bytes(b"B" * 20000)
    os.utime(f, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(Denied):
        run("resume", key=packet["resume"])


def test_mixed_pdf_warning_never_invites_unavailable_panel_tools(files, exchange, monkeypatch):
    import excerpts

    run = exchange
    (files / "page.txt").write_bytes(b"Page 1")
    run("catalog")
    part = {"page": 1, "label": "page", "text": "Page 1", "truncated": False,
            "warnings": ["本页含图片，未做 OCR，可按页使用 ocr=true 或 read_image 核对。"]}
    monkeypatch.setattr(excerpts, "extract", lambda *a, **k: {"segments": [part], "pages": 1, "partial": False})
    monkeypatch.setattr(chat_packets.Library, "read", lambda *a, **k: dict(
        part, pages=1, extraction_capped=False, next_page=None, next_offset=None, version="fixture"))
    for outcome in (run("direct", ids=[1]), follow(run, run("index"), "READ 1")):
        assert "OCR" in outcome["text"] and "Page 1" in outcome["text"]
        assert "ocr=true" not in outcome["text"] and "read_image" not in outcome["text"]


def test_replacement_after_listing_cannot_be_auto_selected(files, exchange):
    run = exchange
    f = files / "a.txt"
    f.write_bytes(b"A" * 32)
    run("catalog")
    packet = run("index")
    fresh = files / "b.txt"
    fresh.write_bytes(b"B" * 32)
    fresh.replace(f)
    with pytest.raises(Denied):
        follow(run, packet, "READ 1")
    with pytest.raises(Denied):
        run("direct", ids=[1])
    run("refresh")
    assert "BBBB" in run("direct", ids=[1])["text"]


def test_capped_or_warned_documents_do_not_claim_full_coverage(files, exchange, monkeypatch):
    import excerpts
    run = exchange
    (files / "source.txt").write_text("real text", encoding="utf8")
    run("catalog")
    sample = {"page": 1, "text": "real text", "truncated": True, "label": "title",
              "warnings": ["检查图像，可能遗漏扫描文字"]}
    monkeypatch.setattr(excerpts, "extract", lambda *a, **k: {
        "segments": [sample], "pages": 1, "partial": True})
    direct = run("direct", ids=[1])
    assert "遗漏扫描" in direct["text"] and "节选" in direct["text"]
    monkeypatch.setattr(chat_packets.Library, "read", lambda *a, **k: dict(
        sample, pages=1, extraction_capped=True, next_page=None, next_offset=None, version="synthetic"))
    part = follow(run, run("index"), "READ 1")
    assert "遗漏扫描" in part["text"] and "提供完毕" not in part["text"]
    assert not part.get("resume")


def test_file_changed_between_initial_view_and_lookup_is_not_trusted(files, exchange):
    run = exchange
    f = files / "original.csv"
    f.write_bytes(b"42")
    run("catalog")
    original = run("index")
    tmp = files / "replacement.csv"
    tmp.write_bytes(b"92")
    tmp.replace(f)
    with pytest.raises(Denied):
        follow(run, original, "FIND original.csv")


def test_failed_selection_does_not_disclose_its_successful_siblings(files, exchange):
    run = exchange
    (files / "a.txt").write_bytes(b"CONFIDENTIAL")
    (files / "b.txt").touch()
    run("catalog")
    with pytest.raises(Denied) as exc:
        run("direct", ids=[1, 2])
    assert "b.txt" in str(exc.value) and "CONFIDENTIAL" not in str(exc.value)
    assert str(files) not in str(exc.value)
