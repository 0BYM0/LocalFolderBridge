"""Exactness and limits, including changes that preserve size and mtime."""
import os
import pytest

from filesystem import Denied


def test_modified_prefix_with_restored_timestamp_forces_restart(files, grant):
    lib, g = grant
    for i in range(102):
        (files / f"{i:03}.txt").write_bytes(b"needle" if i == 101 else b"absent")
    first = lib.search(g, "needle", snippets=False)
    assert first["next"]["start_file"] == 100 and not first["results"]
    p = files / "002.txt"
    st = p.stat()
    p.write_bytes(b"needle")
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    with pytest.raises(Denied) as stale:
        lib.search(g, "needle", snippets=False, **first["next"])
    assert stale.value.code == "listing_changed"
    new = lib.search(g, "needle", snippets=False)
    assert [i["path"] for i in new["results"]] == ["002.txt"]
    assert not new["scope_complete"]
    last = lib.search(g, "needle", snippets=False, **new["next"])
    assert [i["path"] for i in last["results"]] == ["101.txt"]
    assert last["next"] is None and not last["scope_complete"]


def test_nonzero_offsets_do_not_turn_sample_counts_into_totals(files, grant):
    lib, g = grant
    (files / "log.txt").write_text("6.08 " * 9 + "6X08")
    page = lib.search(g, "6.08")
    assert page["scope_complete"] and page["matched_files"] == 1
    assert page["match_count"] == 9 and page["sample_count"] == 3
    more = lib.search(g, "6.08", **page["results"][0]["next_match"])
    assert more["match_count"] == 6 and not more["scope_complete"]
    assert not lib.search(g, "6.08", start_offset=1)["scope_complete"]


def test_cursor_rejects_a_different_resume_or_a_lost_snapshot(files, grant):
    lib, g = grant
    for f in ("a.txt", "b.txt"):
        (files / f).write_text("abc")
    nxt = lib.search(g, "abc", limit=1)["next"]
    for override in (dict(start_offset=2), dict(start_page=2), dict(only_file=True)):
        with pytest.raises(Denied) as stale:
            lib.search(g, "abc", **{**nxt, **override})
        assert stale.value.code == "listing_changed"
    with pytest.raises(Denied) as missing:
        lib.search(g, "other", start_file=1)
    assert missing.value.code == "listing_changed"


def test_search_caps_and_unsupported_files_keep_incomplete_status(files, grant, monkeypatch):
    import filesystem
    lib, g = grant
    for i in range(5):
        (files / f"{i}.bin").write_bytes(b"abc")
    monkeypatch.setattr(filesystem, "MAX_TREE", 3)
    r = lib.search(g, "x")
    assert "tree_limit" in r["scan_reasons"] and not r["scope_complete"]
    assert r["skipped_files"] == 3 and "unsupported" in r["skip_advice"]
    assert "abc" not in str(r["skip_advice"])
