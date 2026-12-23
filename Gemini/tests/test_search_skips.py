"""Account for every visible file in a search without touching unsupported content."""
import pytest

import library
from filesystem import Denied


def test_search_accounts_for_metadata_and_images_without_opening(files, grant, monkeypatch):
    lib, g = grant
    folder = files / "folder.bin"
    folder.mkdir()
    (files / "note.txt").write_text("needle")
    for path in (files / "note.bin", folder / "scan.png", files / "private-key.bin"):
        path.write_bytes(b"needle invisible_body")
    original = library.read_bytes

    def read_text_only(root, path, **kwargs):
        assert path == "note.txt"
        return original(root, path, **kwargs)

    monkeypatch.setattr(library, "read_bytes", read_text_only)
    result = lib.search(g, "needle", ocr=True)
    assert result["checked_files"] == 1
    assert [hit["path"] for hit in result["results"]] == ["note.txt"]
    assert result["skipped_files"] == 2
    assert result["skipped"] == result["examples_skipped"] == [
        {"path": "note.bin", "reason": "unsupported"},
        {"path": "folder.bin/scan.png", "reason": "image_not_searched"},
    ]
    assert result["filtered"] and "private-key.bin" not in str(result)
    assert "invisible_body" not in str(result)
    assert result["next"] is None
    filtered = lib.search(g, "needle", pattern="*.bin")
    assert filtered["skipped_files"] == 1 and not filtered["checked_files"]
    assert filtered["skipped"] == result["skipped"][:1]


def test_search_skip_only_batch_advances_to_text_and_last_skip(files, grant):
    lib, g = grant
    names = [f"part{i:03}.bin" for i in range(101)]
    for name in names:
        (files / name).touch()
    (files / "summary.txt").write_text("needle")
    (files / "z.jpg").touch()
    first = lib.search(g, "needle")
    assert first["checked_files"] == 0 and first["results"] == []
    assert first["skipped_files"] == first["next_file"] == 100
    assert [x["path"] for x in first["skipped"]] == names[:100]
    assert first["examples_skipped"] == first["skipped"][:4]
    second = lib.search(g, "needle", limit=1, **first["next"])
    assert second["results"][0]["path"] == "summary.txt"
    assert second["skipped"] == [{"path": names[-1], "reason": "unsupported"}]
    assert second["next_file"] == 102
    last = lib.search(g, "needle", start_file=second["next_file"])
    assert last["skipped"] == [{"path": "z.jpg", "reason": "image_not_searched"}]
    assert last["next"] is None and last["checked_files"] == 0
    (files / names[0]).unlink()
    with pytest.raises(Denied) as changed:
        lib.search(g, "needle", **first["next"])
    assert changed.value.code == "listing_changed"


def test_single_file_match_cursor_does_not_count_neighbouring_skips(files, grant):
    lib, g = grant
    for name in ("a.bin", "z.jpg"):
        (files / name).touch()
    (files / "data.txt").write_text("needle " * 5)
    page = lib.search(g, "needle")
    assert page["skipped_files"] == 2
    more = lib.search(g, "needle", **page["results"][0]["next_match"])
    assert more["results"][0]["match_count"] == 2
    assert more["skipped_files"] == 0 and more["next"] is None
