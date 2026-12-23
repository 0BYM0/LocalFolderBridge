"""Synthetic PDF layout checks on text and rendered-only paths."""
import io
import re

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import documents


def paper(*pages):
    writer = PdfWriter()
    for items in pages:
        page = writer.add_blank_page(width=580, height=700)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data("".join(
            f"BT /F1 {size} Tf 1 0 0 1 {x} {y} Tm ({value}) Tj ET\n"
            for x, y, size, value in items).encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


TABLE = [["Site", "Dry", "Wet"], ["Bay", "1.21", "8.93"], ["Hill", "9.63", "2.14"]]


def grid(table, columns):
    return [(70 + 100 * col, 625 - 34 * row, 12, cells[col])
            for col in columns for row, cells in enumerate(table)]


@pytest.mark.parametrize("ocr", [False, True])
@pytest.mark.parametrize("interleaved", [True, False])
def test_same_drawing_independent_of_content_order(ocr, interleaved):
    columns = [(x, 640 - 26 * i, 14, f"{name}-{i + j}   sample {904 + i + j}")
               for x, name, j in [(35, "LEFT", 1), (325, "RIGHT", 4)] for i in range(3)]
    if interleaved:
        columns.sort(key=lambda item: -item[1])
    raw = paper(columns, grid(TABLE, [2, 0, 1] if interleaved else [1, 2, 0]))
    first, second = documents.extract("pdf", raw, page_count=2, ocr=ocr)["segments"]
    assert first["source"] == second["source"] == ("ocr" if ocr else "text")
    assert re.findall(r"-(\d)", first["text"]) == list("123456")
    assert [line.split() for line in second["text"].splitlines() if line.strip()] == TABLE
    assert "双栏" in str(first["warnings"]) and "表格" in str(second["warnings"])


def test_render_only_geometry_never_reads_native_text(monkeypatch):
    from pypdf import PageObject

    def forbidden(*args, **kwargs):
        pytest.fail("Only rendered pixels may supply text and layout")

    monkeypatch.setattr(PageObject, "extract_text", forbidden)
    raw = paper(grid(TABLE, [2, 1, 0]))
    result = documents._pages("pdf", raw, 1, 1, 0, True, False)
    assert "1.21" in result["segments"][0]["text"]


def test_missing_header_continuation_and_formula_get_local_review():
    # Separate report, no repeated header. Never borrow a column name from another page.
    rows = [["Ice", "38.7", "2.91"], ["Clay", "17.1", "0.02"]]
    formula = [(32, 650, 18, "F = x"), (79, 658, 10, "2"), (89, 650, 18, " + 9.2")]
    raw = paper(grid([["Layer", "Mass", "Ratio"], *rows], [1, 2, 0]),
                grid(rows, [2, 0, 1]), formula)
    _, continued, math = documents.extract("pdf", raw, page_count=3)["segments"]
    assert "Mass" not in continued["text"] and "2.91" in continued["text"]
    for page, reason, part in [(2, "表头", continued), (3, "公式", math)]:
        notices = str(part["warnings"])
        assert f"第 {page} 页" in notices and reason in notices and "read_image" in notices


def test_do_not_treat_a_two_column_price_table_as_prose():
    rows = [["Name", "Price"], ["Brick", "4.95"], ["Stone", "7.62"]]
    raw = paper(grid(rows, [1, 0]))
    page = documents.extract("pdf", raw)["segments"][0]
    assert [line.split() for line in page["text"].splitlines()] == rows


@pytest.mark.parametrize("angle", [0, 7])
def test_measurements_include_line_specific_review_even_on_confident_ocr(angle):
    image = Image.new("RGB", (1050, 410), "white")
    font = ImageFont.truetype("msyh.ttc", 46)
    for i, line in enumerate(["北湖站 6187", "pH 6.08 ± 0.02", "42.35 mg/L"]):
        ImageDraw.Draw(image).text((60, 50 + i * 100), line, font=font, fill="black")
    image = image.rotate(angle, expand=True, fillcolor="white", resample=Image.Resampling.BICUBIC)
    raw = io.BytesIO()
    image.save(raw, "PDF", resolution=144)
    page = documents.extract("pdf", raw.getvalue(), ocr=True)["segments"][0]
    assert "6187" in page["text"] and "42.35" in page["text"] and "mg/L" in page["text"]
    assert re.search(r"pH\s*6\.08.*0\.02", page["text"])
    notes = " ".join(page["warnings"])
    assert "第 1 页" in notes and "第 2 行" in notes and "±" in notes and "read_image" in notes
    if angle:
        assert "纠偏" in notes


def test_real_pdf_window_stops_on_page_five_before_any_later_text(files, grant):
    lines = [f"Station {n:02d} rainfall observations with a long description {8100 + n}"
             for n in range(1, 13)]
    (files / "window.pdf").write_bytes(paper(*[[(30, 600, 12, line)] for line in lines]))
    lib, g = grant
    first = lib.read(g, "window.pdf", page=5, page_count=3, max_chars=40)
    assert first["pages"] == 12 and first["text"] == lines[4][:40]
    assert [(r["page"], r["unit_end"]) for r in first["ranges"]] == [(5, False)]
    assert (first["next"]["page"], first["next"]["offset"]) == (5, 40)
    rest = lib.read(g, "window.pdf", page_count=3, **first["next"])
    assert first["text"] + rest["text"] == "\n".join(lines[4:7])


def test_reordered_table_continues_from_rendered_offset_not_stream_order():
    raw = paper(grid(TABLE, [2, 1, 0]))
    original = documents.extract("pdf", raw)["segments"][0]
    offset = original["text"].index("Hill")
    page = documents.extract("pdf", raw, offset=offset)["segments"][0]
    assert page["text"].split() == TABLE[2]
    assert page["first_line"] == 3 and page["start"] == offset
    assert page["warnings"] == original["warnings"]
