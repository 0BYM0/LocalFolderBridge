"""Contract at the query-only HTTP boundary. Every continuation reopens its scope."""
from test_request_reads import site
from test_document_windows import pages


def test_large_text_next_round_trip_is_complete_and_versioned(site):
    server, call, docs, _ = site
    path = docs / "long.txt"
    text = "中文ab" * 30000
    path.write_text(text, encoding="utf8")
    ref = call("read_shared_folder", path=str(docs))["folder_id"]
    args = dict(folder_id=ref, path=path.name)
    opts = dict(max_chars=32000)
    pieces = []
    while opts:
        result = call("read_file", **args, **opts)
        assert result["offset"] == sum(map(len, pieces))
        assert result["version_checked"] == bool(pieces)
        pieces.append(result["text"])
        opts = result["next"]
        assert len(pieces) < 20
    assert "".join(pieces) == text
    assert list(map(len, pieces)) == [32000, 32000, 32000, 24000]
    assert server.gate.released == 5
    cursor = call("read_file", **args, max_chars=24000)["next"]
    assert cursor["max_chars"] == 24000
    path.write_text("different", encoding="utf8")
    assert call("read_file", **args, **cursor)["code"] == "file_changed"
    assert server.gate.revoke_root(server.gate.session_roots()[0])
    assert call("read_file", **args, **cursor)["code"] == "stale_reference"


def test_default_small_cut_and_bookend_controls(site):
    _, call, docs, _ = site
    path = docs / "long.txt"
    path.write_text("x" * 54000, encoding="utf8")
    ref = call("read_shared_folder", path=str(docs))["folder_id"]
    args = dict(folder_id=ref, path=path.name)
    for opts in ({}, {"max_chars": 4}):
        pos = call("read_file", **args, **opts)["next"]
        assert set(pos) == {"page", "offset", "version", "ocr"}
        assert call("read_file", **args, **pos)["returned_chars"] == 7000
    result = call("read_file", **args, bookends=True, max_chars=30000)
    pos = result["next"]
    assert pos["stop_offset"] == result["omitted"]["end"]
    assert pos["max_chars"] == result["omitted"]["end"] - result["omitted"]["start"]
    gap = call("read_file", **args, **pos)
    assert gap["next"] is None
    assert gap["returned_chars"] + result["returned_chars"] == 54000


def test_multi_page_next_keeps_page_count_and_ocr_limit(site):
    _, call, docs, _ = site
    path = docs / "paper.pdf"
    pages(path, ["Row number %s" % i for i in range(1, 6)])
    args = dict(folder_id=call("read_shared_folder", path=str(docs))["folder_id"], path=path.name)
    first = call("read_file", **args, page_count=5, max_chars=24000)
    assert [r["page"] for r in first["ranges"]] == [1, 2]
    assert first["next"]["ocr"] is True
    second = call("read_file", **args, **first["next"])
    assert [r["page"] for r in second["ranges"]] == [3, 4]
    assert second["version_checked"] and second["next"]["max_chars"] == 24000
    final = call("read_file", **args, **second["next"])
    assert [r["page"] for r in final["ranges"]] == [5] and final["next"] is None



def test_specific_field_crossing_the_primary_excerpt_is_not_silently_cut(site):
    _, call, docs, _ = site
    path = docs / "detail.txt"
    args = dict(folder_id=call("read_shared_folder", path=str(docs))["folder_id"],
                pattern=path.name, query="Q", context_terms=["REF:"])
    value = "1234567890123456789012345678END"
    for prefix in (78, 79, 80, 81, 82):
        text = "Q" + "x" * prefix + "REF:" + value
        path.write_text(text, encoding="utf8")
        reply = call("search_text", **args)
        hit, = reply["results"]
        ctx = hit["context"]
        assert reply["match_count"] == 1 and ctx["counts"] == [1]
        assert hit["matches"][0]["excerpt"] == text[:101]
        item, = ctx["items"]
        assert item["text"] == text[item["offset"]:item["end"]]
        assert item["text"].endswith(value) and len(item["text"]) <= 96
        assert item["clipped_start"] and not item.get("clipped_end")

    # The bounded window already fits. A longer value outside the primary
    # excerpt needs a visible boundary, not another copy of the same text.
    path.write_text("Q REF:" + "y" * 200, encoding="utf8")
    result = call("search_text", **args)
    ctx = result["results"][0]["context"]
    assert not ctx["items"] and ctx["primary_clipped_end"]
    assert "primary_clipped_end" in result["note"]


def test_field_when_the_whole_line_is_shown_or_the_label_is_ambiguous(site):
    _, call, docs, _ = site
    path = docs / "detail.txt"
    args = dict(folder_id=call("read_shared_folder", path=str(docs))["folder_id"],
                pattern=path.name, query="Q", context_terms=["REF:"])
    for text, expected in (("Q REF:abc\n" + "z"*200, 1), ("Q REF:abc\nREF:def", 2), ("Q no data", 0)):
        path.write_text(text, encoding="utf8")
        ctx = call("search_text", **args)["results"][0]["context"]
        assert not ctx["items"] and ctx["counts"] == [expected]
        assert not ctx.get("primary_clipped_end")
