"""Local-only counterexamples for continuation, stamps, limits and directory drift."""
import os

import pytest

from filesystem import Denied, Tree, read_bytes


def test_enum_stamp_checked_before_read(files, grant):
    lib, g = grant
    path = files / "a.md"
    path.write_text("original")
    entry = next(iter(Tree(g.root, "", False, "*", with_stamp=True)))
    assert read_bytes(g.root, "a.md", expected_stamp=entry["stamp"])[1] == b"original"
    replacement = files / "b.md"
    replacement.write_text("replaced")
    os.replace(replacement, path)
    with pytest.raises(Denied) as changed:
        read_bytes(g.root, "a.md", expected_stamp=entry["stamp"])
    assert changed.value.code == "file_changed"


def test_change_between_reads_even_when_size_and_time_preserved(files, grant):
    lib, g = grant
    path = files / "two.txt"
    path.write_text("AAAAAAAA")
    before = path.stat()
    part = lib.read(g, path.name, max_chars=4)
    path.write_text("BBBBBBBB")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(Denied) as changed:
        lib.read(g, path.name, offset=part["next_offset"])
    assert changed.value.code == "file_changed"
    new = lib.read(g, path.name, max_chars=4)
    assert new["text"] == "BBBB" and new["version"] != part["version"]
    with pytest.raises(Denied) as stale:
        lib.read(g, path.name, offset=4, version=part["version"])
    assert stale.value.code == "file_changed"
    assert lib.read(g, path.name, offset=4, version=new["version"])["text"] == "BBBB"


def test_listing_not_silently_shifted(files, grant):
    lib, g = grant
    for n in [1, 2, 3]:
        (files / f"{n}.txt").write_text(str(n))
    a = lib.listing(g, limit=1)
    (files / "0.txt").write_text("0")
    with pytest.raises(Denied) as changed:
        lib.listing(g, limit=1, offset=a["next_offset"])
    assert changed.value.code == "listing_changed"
    stable = lib.listing(g, limit=1)
    next_page = lib.listing(g, offset=1, snapshot=stable["snapshot"])
    assert [e["path"] for e in next_page["entries"]] == ["1.txt", "2.txt", "3.txt"]
    with pytest.raises(Denied):
        lib.listing(g, pattern="*.txt", offset=1, snapshot=stable["snapshot"])


def test_search_resume_rejects_new_earlier_entry(files, grant):
    lib, g = grant
    for f in ("1.txt", "2.txt"):
        (files / f).write_text("test")
    first = lib.search(g, "test", limit=1)
    (files / "0.txt").write_text("test")
    with pytest.raises(Denied) as changed:
        lib.search(g, "test", start_file=first["next_file"])
    assert changed.value.code == "listing_changed"


def test_following_samples_cannot_drift_to_identical_sibling(files,grant):
    lib,g=grant
    for f in ("a.txt","b.txt"):
        (files/f).write_text("match "*5)
    first=lib.search(g,"match")
    nxt=first["results"][0]["next_match"]
    follow=lib.search(g,"match",**nxt)
    assert [r["path"] for r in follow["results"]]==["a.txt"]
    assert follow["next"] is None and follow["results"][0]["match_count"]==2
    (files/"a.txt").unlink()
    with pytest.raises(Denied):
        lib.search(g,"match",**nxt)
    (files/"b.txt").unlink()
    with pytest.raises(Denied):
        lib.search(g,"match",**nxt)


def test_restart_does_not_allow_ambiguous_old_offset(files,grant):
    lib,g=grant
    f=files/"note.txt"
    f.write_text("AAAAAA")
    lib.read(g,f.name,max_chars=3)
    f.write_text("BBBBBB")
    new=lib.read(g,f.name,max_chars=3)
    with pytest.raises(Denied):
        lib.read(g,f.name,offset=3)
    assert lib.read(g,f.name,**new["next"])["text"]=="BBB"


def test_progress_tracks_ranges_not_searches_and_resets_on_change(files, grant):
    lib, g = grant
    path = files/"paper.txt"
    path.write_text("abcdefgh")
    lib.search(g,"cd")
    assert not g.progress
    for _ in range(2):
        lib.read(g,path.name,max_chars=4)
    assert g.progress[path.name]["complete"] == 0
    assert "abcdefgh" not in str(g.progress)
    lib.read(g,path.name,offset=4)
    assert g.progress[path.name]["complete"] == 1
    path.write_text("abcdefgh2")
    lib.read(g,path.name,max_chars=2)
    assert g.progress[path.name]["complete"] == 0


def test_cutoff_has_a_specific_reason_and_no_private_names(files, grant, monkeypatch):
    import filesystem

    lib, g = grant
    for name in ("Token Budget.md", "page.txt", "more.txt"):
        (files / name).write_text("record")
    visible = lib.listing(g)
    assert visible["filtered"] and "Token Budget" not in str(visible)
    monkeypatch.setattr(filesystem, "MAX_PER_DIRECTORY", 2)
    limited = lib.listing(g, pattern="*.md")
    assert limited["scan_capped"] and "directory_limit" in limited["scan_reasons"]
    assert "Token Budget" not in str(limited)
