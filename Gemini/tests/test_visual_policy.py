"""A11: identical rendered pages, with or without white and covered PDF text."""
import asyncio

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import library
from filesystem import Denied
from permissions import Permissions
from session_access import Selection


def rainfall_pdf(path, *, hidden=True, pages=1):
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=420, height=260)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        body = b"BT /F1 18 Tf 45 190 Td (Rainfall 48 mm) Tj ET\n"
        if hidden:
            body += (b"1 g BT /F1 12 Tf 45 120 Td (VEILEDWHITE) Tj ET\n"
                     b"0 g BT /F1 12 Tf 45 55 Td (VEILEDBOX) Tj ET\n")
        stream.set_data(body + b"0 g 35 40 220 45 re f\n")
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)


def session(files, **options):
    selected = Selection()
    selected.add(str(files))
    gate = Permissions(wait=0)
    gate.prepare_session(selected.roots, verified=True, **options)
    gate.bind("owner")
    gate.activate_session()
    key = gate.request(str(files), "owner")["folder_id"]
    return library.Library(gate), gate.get(key, "owner")


@pytest.fixture
def visual(files):
    return session(files)


@pytest.mark.parametrize("ordinary", [True, False])
def test_ordinary_grant_and_explicit_opt_in_retain_text_layer(files, grant, ordinary):
    lib, g = grant if ordinary else session(files, visual_only=False)
    rainfall_pdf(files / "report.pdf")
    doc = lib.read(g, "report.pdf")
    assert "VEILEDWHITE" in doc["text"] and "VEILEDBOX" in doc["text"]
    assert lib.search(g, "VEILED", snippets=False)["results"][0]["match_count"] == 2


def test_visual_read_and_preview_share_only_the_rendered_page(files, visual):
    lib, g = visual
    rainfall_pdf(files / "control.pdf", hidden=False)
    rainfall_pdf(files / "report.PDF")
    control = lib.image(g, "control.pdf")
    preview = lib.image(g, "report.PDF")
    assert preview["image"] == control["image"]
    assert not g.progress
    doc = lib.read(g, "report.PDF", version=preview["version"], ocr=False)
    assert "VEILED" not in str(doc) and "48" in doc["text"]
    assert doc["ranges"][0]["source"] == "ocr" and doc["warnings"]
    assert lib.image(g, "report.PDF", version=doc["version"])["version"] == doc["version"]
    assert "VEILED" not in str((g.progress, lib.recent))


def test_visual_search_hides_counts_and_snippets_and_keeps_plain_text(files, visual):
    lib, g = visual
    rainfall_pdf(files / "control.pdf", hidden=False)
    rainfall_pdf(files / "report.pdf")
    (files / "data.txt").write_text("Rainfall 48 mm")
    assert lib.read(g, "data.txt")["text"] == "Rainfall 48 mm"
    absent = lib.search(g, "VEILED", snippets=False)
    assert not absent["results"] and absent["checked_files"] == 3
    found = lib.search(g, "48", ocr=False)
    assert "VEILED" not in str((found, lib.recent))
    assert [(r["path"], r["match_count"], r["source"]) for r in found["results"]] == [
        ("control.pdf", 1, "ocr"), ("data.txt", 1, "text"), ("report.pdf", 1, "ocr")]


def test_visual_policy_allows_code_describing_pdf_markers(files, visual):
    lib, g = visual
    code = 'is_pdf = raw.startswith(b"%PDF-") and b"%%EOF" in raw'
    (files / "example.py").write_text(code)
    assert lib.read(g, "example.py")["text"] == code
    assert lib.search(g, "is_pdf")["results"][0]["source"] == "text"


def test_visual_cursors_cannot_downgrade_to_text(files, visual):
    lib, g = visual
    rainfall_pdf(files / "report.pdf", pages=3)
    doc = lib.read(g, "report.pdf", page_count=8)
    assert [r["page"] for r in doc["ranges"]] == [1, 2]
    assert doc["next"]["ocr"] and doc["next"]["page"] == 3
    rest = lib.read(g, "report.pdf", **{**doc["next"], "ocr": False})
    assert "48" in rest["text"] and "VEILED" not in str(rest) and not rest["next"]
    first = lib.search(g, "48")
    assert first["next"]["ocr"] and first["results"][0]["match_count"] == 2
    last = lib.search(g, "48", **{**first["next"], "ocr": False})
    assert last["results"][0]["matches"][0]["page"] == 3
    assert last["next"] is None and "VEILED" not in str((first, last))


def fail_ocr(monkeypatch, reason):
    extract = library.extract

    def unavailable(*args, **kwargs):
        if kwargs.get("ocr"):
            raise Denied(reason, "OCR unavailable")
        return extract(*args, **kwargs)

    monkeypatch.setattr(library, "extract", unavailable)


@pytest.mark.parametrize("reason", ["ocr_failed", "parse_timeout"])
def test_failed_visual_ocr_reports_unprocessed_page_without_fallback(files, visual, monkeypatch, reason):
    lib, g = visual
    rainfall_pdf(files / "report.pdf", pages=2)
    fail_ocr(monkeypatch, reason)
    with pytest.raises(Denied) as failed:
        lib.read(g, "report.pdf", page=2)
    assert failed.value.code == reason and "2" in str(failed.value)
    assert not g.progress
    result = lib.search(g, "VEILED", start_page=2)
    assert not result["results"] and not result["checked_files"]
    assert result["skipped"] == [{"path": "report.pdf", "reason": reason, "start_page": 2}]
    assert "VEILED" not in str((result, lib.recent))


@pytest.mark.parametrize("prefix", [b"", b"wrapper\n"])
def test_visual_policy_rejects_pdf_disguised_as_text(files, visual, prefix):
    lib, g = visual
    # An ASCII-only PDF can otherwise pass the plain text decoder.
    path = files / "report.txt"
    rainfall_pdf(path)
    path.write_bytes(prefix + path.read_bytes().replace(b"%\xe2\xe3\xcf\xd3", b"%abcd"))
    with pytest.raises(Denied) as failed:
        lib.read(g, path.name)
    assert failed.value.code == "unsupported"
    result = lib.search(g, "VEILED")
    assert not result["results"] and result["skipped"][0]["reason"] == "unsupported"


def test_visual_version_is_scoped_to_the_grant(files, visual):
    lib, g = visual
    rainfall_pdf(files / "report.pdf")
    key = lib.gate.request(str(files), "owner")["folder_id"]
    previous = lib.read(lib.gate.get(key, "owner"), "report.pdf", ocr=True)
    with pytest.raises(Denied) as changed:
        lib.read(g, "report.pdf", version=previous["version"], ocr=True)
    assert changed.value.code == "file_changed"
    with pytest.raises(Denied):
        lib.image(g, "report.pdf", version=previous["version"])


def test_visual_mcp_results_and_events(files, visual, monkeypatch):
    import endpoint

    lib, _ = visual
    rainfall_pdf(files / "report.pdf")
    events = []
    lib.gate.emit = lambda *event: events.append(event)
    api = endpoint.service(lib.gate)

    def call(name, *, error=False, **args):
        result = asyncio.run(api.call_tool(name, args))
        assert result.is_error == error, result.structured_content
        assert "VEILEDWHITE" not in str(result) and "VEILEDBOX" not in str(result)
        return result.structured_content

    owner = endpoint.OWNER.set("owner")
    try:
        key = call("open_folder", path=str(files))["folder_id"]
        doc = call("read_file", folder_id=key, path="report.pdf", ocr=False)
        assert "48" in doc["text"] and doc["ranges"][0]["source"] == "ocr"
        assert not call("search_text", folder_id=key, query="VEILED", snippets=False)["results"]
        assert call("search_text", folder_id=key, query="48")["results"][0]["match_count"] == 1
        assert call("read_image", folder_id=key, path="report.pdf")["version"] == doc["version"]
        docs = call("read_shared_folder", path=str(files), files=["report.pdf"])["documents"]
        assert "48" in docs[0]["text"] and docs[0]["ranges"][0]["source"] == "ocr"
        batch = call("read_batch", request_id="visual-1", folders=[str(files)], steps=[
            {"folder": 1, "path": "report.pdf"}, {"folder": 1, "query": "VEILED"},
            {"folder": 1, "query": "48"}])["results"]
        assert "48" in batch[0]["text"] and batch[0]["ranges"][0]["source"] == "ocr"
        assert not batch[1]["results"] and batch[2]["results"][0]["match_count"] == 1
        fail_ocr(monkeypatch, "ocr_failed")
        assert call("read_file", folder_id=key, path="report.pdf", error=True)["code"] == "ocr_failed"
        failed = call("search_text", folder_id=key, query="VEILED")
        assert not failed["results"] and failed["skipped"][0]["reason"] == "ocr_failed"
        err = call("read_shared_folder", path=str(files), files=["report.pdf"], error=True)
        assert err["code"] == "ocr_failed"
        failed_batch = call("read_batch", request_id="visual-2", folders=[str(files)], steps=[
            {"folder": 1, "path": "report.pdf"}, {"folder": 1, "query": "VEILED"}])["results"]
        assert failed_batch[0]["error"] == "ocr_failed"
        assert not failed_batch[1]["results"] and failed_batch[1]["skipped"][0]["reason"] == "ocr_failed"
    finally:
        endpoint.OWNER.reset(owner)
    assert events and "VEILED" not in str(events)
