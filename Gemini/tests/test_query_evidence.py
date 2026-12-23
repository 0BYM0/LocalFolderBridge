"""Query-mode evidence is optional, single-source, complete and version-bound."""
import asyncio
import json
import os

import pytest

import endpoint
import filesystem
import library
import selfcheck
from local_status import sample
from test_local_status import running
from test_request_reads import site


def root_ref(call, docs):
    return call("read_shared_folder", path=str(docs))["folder_id"]


def test_discovery_is_compact_strict_and_mode_specific(site):
    _, call, docs, _ = site
    raw = call("tools/list")
    tools = {t["name"]: t for t in raw}
    assert tools.keys() == endpoint.QUERY_TOOLS
    schema = tools["search_text"]["inputSchema"]
    flag = schema["properties"]["include_short_file"]
    assert flag["type"] == "boolean" and flag["default"] is False
    assert "include_short_file" not in schema["required"]
    assert "short" in tools["search_text"]["description"] and "subfolder" in tools["search_text"]["description"]
    for t in tools.values():
        assert t["annotations"]["readOnlyHint"] and t["inputSchema"]["additionalProperties"] is False
        assert all("title" not in arg for arg in t["inputSchema"]["properties"].values())
    assert len(json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode()) < 7100
    assert len(endpoint.QUERY_INSTRUCTIONS.encode()) < 590
    ref = root_ref(call, docs)
    for bad in (1, "yes", None):
        assert call("search_text", folder_id=ref, query="cobalt", include_short_file=bad)["code"] == "invalid_input"
    assert call("search_text", folder_id=ref, query="cobalt", unknown=True)["code"] == "invalid_input"
    legacy = endpoint.service(endpoint.Permissions())
    standard = {t.name: t for t in asyncio.run(legacy.list_tools())}
    assert "include_short_file" not in standard["search_text"].input_schema["properties"]
    assert "open_folder" in standard and "close_folder" in standard
    assert asyncio.run(legacy.call_tool("search_text", dict(folder_id="same", query="x",
                                                            include_short_file=True))).is_error


def test_only_explicit_unique_plain_file_gets_bounded_evidence(site, monkeypatch):
    server, call, docs, _ = site
    unique = "unique-code\n" + "中" * 1001 + "\nTAIL-69231"
    assert len(unique) == 1024
    (docs / "plain.txt").write_text(unique, encoding="utf8", newline="\n")
    ref = root_ref(call, docs)
    args = dict(folder_id=ref, query="unique-code")
    old = call("search_text", **args)
    assert old["scope_complete"] and "TAIL-69231" not in str(old)
    assert "excerpt" in old["results"][0]["matches"][0]
    no_text = call("search_text", **args, include_short_file=True, snippets=False)
    assert "short_file" not in no_text["results"][0] and "excerpt" not in str(no_text["results"])
    assert "snippets" not in no_text["task_hint"].lower()
    seen = []
    read = library.read_bytes

    def count(root, path, **kw):
        seen.append(path)
        return read(root, path, **kw)

    monkeypatch.setattr(library, "read_bytes", count)
    result = call("search_text", **args, include_short_file=True)
    assert seen.count("plain.txt") == 1
    assert result["checked_files"] == 5 and result["matched_files"] == 1
    assert result["scope_complete"] and not result["review"] and not result["next"]
    hit, = result["results"]
    assert hit["path"] == "plain.txt" and hit["version"] == old["results"][0]["version"]
    assert hit["short_file"] == dict(offset=0, end=1024, text=unique)
    assert hit["matches"][0]["line"] == 1 and "excerpt" not in hit["matches"][0]
    assert "short_file" in result["task_hint"]
    assert not server.gate.grants() and server.gate.released == server.calls
    stats = sample(running(server), endpoint.VERSION)
    assert stats["recent"][0]["evidence_chars"] == 1024 and stats["recent"][0]["kind"] == "search"
    assert "TAIL-69231" not in str(stats) + str(server.gate.reports())
    assert "plain.txt" not in str(stats)
    assert call("read_file", folder_id=ref, path=hit["path"], version=hit["version"])["text"] == unique
    (docs / "plain.txt").write_text(unique + "1", encoding="utf8", newline="\n")
    large = call("search_text", **args, include_short_file=True)
    assert large["scope_complete"] and "short_file" not in large["results"][0]
    assert "TAIL-69231" not in str(large)
    assert call("read_file", folder_id=ref, path=hit["path"], version=hit["version"])["code"] == "file_changed"


def test_disambiguation_incomplete_search_and_continuation(site):
    server, call, docs, _ = site
    args = dict(folder_id=root_ref(call, docs), query="cobalt", include_short_file=True)
    multi = call("search_text", **args)
    assert multi["matched_files"] == 4 and multi["scope_complete"]
    assert all("short_file" not in row for row in multi["results"])
    first = call("search_text", **args, limit=3)
    assert first["next"] and all("short_file" not in row for row in first["results"])
    tail = call("search_text", **args, **first["next"])
    assert not tail["scope_complete"] and "short_file" not in tail["results"][0]
    assert not call("search_text", **{**args, "query": "missing"})["results"]
    (docs / "x.bin").write_bytes(b"hidden")
    skip = call("search_text", **{**args, "query": "sample 1"})
    assert skip["skipped_files"] == 1 and "short_file" not in skip["results"][0]
    assert skip["skipped"][0]["reason"] == "unsupported"
    selected = call("search_text", **args, pattern="1.txt")
    assert selected["scope_complete"] and selected["results"][0]["short_file"]["text"].endswith("1")
    assert server.gate.revoke_root(server.gate.session_roots()[0])
    assert call("search_text", **args)["code"] == "stale_reference"
    assert not server.gate.reports()


def test_changed_file_cannot_supply_outdated_evidence(site, monkeypatch):
    _, call, docs, _ = site
    target = docs / "0.txt"
    ref = root_ref(call, docs)
    original = library.extract
    changed = []

    def mutation(*a, **kw):
        doc = original(*a, **kw)
        if not changed:
            st = target.stat()
            target.write_text("cobalt sample Q", encoding="utf8")
            os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
            changed.append(True)
        return doc

    monkeypatch.setattr(library, "extract", mutation)
    r = call("search_text", folder_id=ref, query="sample 0", include_short_file=True)
    assert changed and r["code"] == "file_changed" and "results" not in r


def test_nontext_warnings_and_partial_records_do_not_gain_evidence(site, monkeypatch):
    _, call, docs, _ = site
    ref = root_ref(call, docs)
    (docs / "test.docx").write_bytes(b"synthetic")
    original = library.extract

    def extract(kind, *a, **kw):
        if kind == "docx":
            return dict(pages=1, segments=[dict(page=1, text="sample D", start=0, first_line=1,
                                                warnings=[], truncated=False, source="text")])
        doc = original(kind, *a, **kw)
        doc["segments"][0]["warnings"].append("uncertain")
        return doc

    monkeypatch.setattr(library, "extract", extract)
    for pattern in ["test.docx", "0.txt"]:
        s = call("search_text", folder_id=ref, query="sample", pattern=pattern, include_short_file=True)
        assert len(s["results"]) == 1 and "short_file" not in s["results"][0]
        if pattern == "0.txt":
            assert s["review"] and not s["scope_complete"]


def test_no_hint_to_repeat_a_completed_operation(site):
    _, call, docs, _ = site
    listing = call("read_shared_folder", path=str(docs))
    assert "stop" in listing["next_action"].lower() and "recursive" in listing["next_action"]
    ref = listing["folder_id"]
    empty = call("search_text", folder_id=ref, query="not found", include_short_file=True)
    assert empty["scope_complete"] and not empty["results"]
    assert "snippets" not in empty["task_hint"].lower() and "scope" in empty["task_hint"].lower()
    source = call("read_file", folder_id=ref, path="1.txt")
    assert "include_short_file" in source["task_hint"] and "stop" in source["task_hint"].lower()


def test_one_hit_in_truncated_tree_is_not_unique(site, monkeypatch):
    _, call, docs, _ = site
    ref = root_ref(call, docs)
    monkeypatch.setattr(filesystem, "MAX_TREE", 3)
    page = call("search_text", folder_id=ref, query="sample", pattern="?.txt",
                include_short_file=True, limit=1)
    assert not page["scope_complete"] and page["matched_files"] == 1
    assert "short_file" not in page["results"][0]
    hit = page["results"][0]["path"]
    cut = call("search_text", folder_id=ref, query="sample", pattern=hit, include_short_file=True)
    assert cut["scan_capped"] and not cut["scope_complete"] and cut["matched_files"] == 1
    assert "short_file" not in cut["results"][0]


def test_overlapping_terms_and_more_examples_keep_position_cursors(site):
    _, call, docs, _ = site
    (docs / "0.txt").write_text("abc " * 4 + "end", encoding="utf8")
    args = dict(folder_id=root_ref(call, docs), query="a", also=["abc", "end"],
                pattern="0.txt", include_short_file=True)
    result = call("search_text", **args)
    hit, = result["results"]
    assert "short_file" not in hit and hit["term_counts"] == [0, 4, 1] and hit["next_match"]
    assert "other_terms" in result["note"] and hit["other_terms"][0]["term_index"] == 2
    more = call("search_text", **args, **hit["next_match"])
    assert not more["scope_complete"] and more["match_count"] == 2
    assert "short_file" not in more["results"][0]


def test_revocation_during_candidate_check_never_returns_the_text(site, monkeypatch):
    server, call, docs, _ = site
    name = "0.txt"
    ref = root_ref(call, docs)
    original = library.pin_batch_file

    def invalidate(*args, **kwargs):
        assert server.gate.revoke_root(server.gate.session_roots()[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(library, "pin_batch_file", invalidate)
    request = selfcheck.request
    bodies = []

    def capture(*args, **kw):
        result = request(*args, **kw)
        bodies.append(result[-1])
        return result

    monkeypatch.setattr(selfcheck, "request", capture)
    with pytest.raises(RuntimeError, match="HTTP 403"):
        call("search_text", folder_id=ref, query="sample", pattern=name, include_short_file=True)
    assert len(bodies) == 1 and b"results" not in bodies[0] and b"cobalt" not in bodies[0]
    assert not server.gate.grants() and not server.gate.reports()
