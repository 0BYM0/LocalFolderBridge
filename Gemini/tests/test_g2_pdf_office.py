"""Office extraction boundaries in the shared PDF/Office worker."""
from io import BytesIO
from zipfile import ZipFile

import pytest

from documents import extract
from filesystem import Denied


def workbook(state):
    raw = BytesIO()
    with ZipFile(raw, "w") as archive:
        archive.writestr("xl/workbook.xml",
                         f'<workbook xmlns:r="urn:r"><sheets><sheet name="PRIVATE_SHEET" '
                         f'state="{state}" r:id="s"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships><Relationship Id="s" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr("xl/worksheets/sheet1.xml",
                         '<worksheet><sheetData><row><c r="A1"><v>1738</v></c></row></sheetData></worksheet>')
    return raw.getvalue()


@pytest.mark.parametrize("state, reason", [
    ("hidden", "隐藏"), ("veryHidden", "隐藏"), ("invalid", "不支持"),
])
def test_zero_readable_sheets_is_a_document_skip(state, reason):
    with pytest.raises(Denied) as exc:
        extract("xlsx", workbook(state))
    assert exc.value.code == "unreadable"
    assert reason in str(exc.value) and "PRIVATE" not in str(exc.value) and "1738" not in str(exc.value)


def test_zero_slides_and_invalid_page_have_distinct_reasons():
    raw = BytesIO()
    with ZipFile(raw, "w") as archive:
        archive.writestr("ppt/presentation.xml", "<presentation><sldIdLst/></presentation>")
        archive.writestr("ppt/_rels/presentation.xml.rels", "<Relationships/>")
    with pytest.raises(Denied) as exc:
        extract("pptx", raw.getvalue())
    assert exc.value.code == "unreadable" and "幻灯片" in str(exc.value)
    with pytest.raises(Denied) as exc:
        extract("xlsx", workbook("visible"), page=2)
    assert exc.value.code == "page"


def test_worker_transmits_each_segments_own_office_metadata():
    raw = BytesIO()
    with ZipFile(raw, "w") as archive:
        archive.writestr("ppt/slides/slide1.xml", '<sld show="0"><p><t>PRIVATE</t></p></sld>')
        archive.writestr("ppt/slides/slide2.xml", "<sld><p><t>Visible</t></p></sld>")
    pages = extract("pptx", raw.getvalue(), page_count=2)["segments"]
    assert [part["office"]["hidden"] for part in pages] == [True, False]
    assert "PRIVATE" not in str(pages) and "Visible" in pages[1]["text"]
