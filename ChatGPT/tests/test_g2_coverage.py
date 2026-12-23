"""A final slice does not prove that the middle was delivered."""
import pytest

from filesystem import Denied


def test_aliases_merge_only_by_identity_and_ranges(files, grant):
    lib, g = grant
    path = files / "Journal.txt"
    path.write_bytes(b"a" * 6997 + b"\n" + b"b" * 31530)
    first = lib.read(g, path.name)
    assert len(first["text"]) == 6998
    tail = lib.read(g, "JOURNAL.txt", offset=36000)
    assert tail["next"] is None and len(tail["text"]) == 2528
    lib.read(g, "journal.txt")
    assert len(g.progress) == 1
    row = next(iter(g.progress.values()))
    assert row["covered"] == 9526 and row["missing"] == 29002
    assert row["first_gap"] == (1, 6998) and "9,526" in row["summary"]
    lib.read(g, "journal.txt", max_chars=30000, **first["next"])
    row, = g.progress.values()
    assert row["complete"] == 1 and row["covered"] == 38528 and row["first_gap"] is None


def test_equal_content_different_file_is_not_a_continuation(files, grant):
    lib, g = grant
    for name in ("f.txt", "other.txt"):
        (files / name).write_bytes(b"same")
    part = lib.read(g, "f.txt", max_chars=2)
    with pytest.raises(Denied) as err:
        lib.read(g, "other.txt", **part["next"])
    assert err.value.code == "file_changed"
    (files / "other.txt").replace(files / "f.txt")
    with pytest.raises(Denied):
        lib.read(g, "f.txt", **part["next"])


def test_unicode_empty_and_quoted_newline(files, grant):
    lib, g = grant
    (files / "t.txt").write_bytes("😀a\r\n汉字\nxy".encode("utf-16"))
    (files / "z.txt").touch()
    (files / "t.csv").write_bytes(b'name,n\n"QZ\nbb",2\nc,3\n')
    lib.read(g, "t.txt")
    assert g.progress["t.txt"]["covered"] == 8
    lib.read(g, "z.txt")
    assert "空文件" in g.progress["z.txt"]["summary"]
    r = lib.read(g, "t.csv", max_chars=13)
    assert r["records"]["complete"] == 1 and r["records"]["partial"]
    assert "记录" in g.progress["t.csv"]["summary"]
    assert "QZ" not in str(g.progress)
    lib.read(g, "t.csv", **r["next"])
    assert g.progress["t.csv"]["complete"] == 1


def test_switch_ocr_relocates_without_mixing_offsets(files, grant):
    from test_document_windows import pages
    lib, g = grant
    pages(files / "test.pdf", ["ALPHA BETA GAMMA"] * 7)
    first = lib.read(g, "test.pdf", page=5, page_count=3, max_chars=4)
    assert [r["page"] for r in first["ranges"]] == [5]
    row = g.progress["test.pdf"]
    assert row["covered"] == 4 and row["complete"] == 0
    assert "6" in row["detail"] and "7" in row["detail"]
    with pytest.raises(Denied) as err:
        lib.read(g, "test.pdf", **{**first["next"], "ocr": True})
    assert err.value.code == "method_changed"
    switched = lib.read(g, "test.pdf", page=5, ocr=True, version=first["version"])
    assert switched["ranges"][0]["source"] == "ocr" and switched["method_changed"]
    assert "文件已更新" not in str(switched)
    before = g.progress["test.pdf"]["covered"]
    lib.image(g, "test.pdf", page=5, version=switched["version"])
    assert g.progress["test.pdf"]["covered"] == before


def test_history_limits_never_infer_completion(files, grant):
    lib, g = grant
    (files / "p.txt").write_bytes(b"x"*100)
    for i in range(33):
        lib.read(g, "p.txt", offset=i*2, max_chars=1)
    lib.read(g, "p.txt")
    row = g.progress["p.txt"]
    assert row["limited"] and "取齐" not in row["summary"] and not row["complete"]
    for n in range(101):
        f = files / f"a{n}.txt"
        f.write_bytes(b"v")
        lib.read(g, f.name)
    assert len(g.progress) == 100 and "p.txt" not in g.progress
    lib.read(g, "p.txt", offset=80)
    assert "取齐" not in g.progress["p.txt"]["summary"]

def test_unit_limit_cannot_turn_into_complete(grant):
    from reading_progress import record_read
    _, g = grant
    for start in range(1, 514, 64):
        spans = [dict(page=i, source="text", start=0, end=1, offset=0, unit_end=True)
                 for i in range(start, min(start+64,514))]
        row = record_read(g, dict(type="pdf", path="book.pdf", page=start, pages=513,
                          version="Tv", requested_units=len(spans), ranges=spans))
    assert len(row["units"]) == 512 and row["limited"]
    assert "记录受限" in row["summary"] and "取齐" not in row["summary"]
    assert row["first_gap"] == (513, 0)

def test_readable_sheet_location_only_for_delivered_cells(grant):
    from reading_progress import record_read
    _, g = grant
    unit = dict(page=1, source="text", start=0, end=20, offset=0, unit_end=True,
                label="测量", office=dict(first_cell="Z7",last_cell="AC7"))
    row = record_read(g, dict(type="xlsx", path="station.xlsx", page=1, pages=1, version="Tv",
                              requested_units=1, ranges=[unit]))
    assert all(x in row["detail"] for x in ("测量","Z7","AC7"))
