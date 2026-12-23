"""Goal 2, B02. Only generated OOXML and isolated test grants are used."""
from io import BytesIO
from zipfile import ZipFile

import pytest

from documents import Package, extract
from office_reader import OfficeReader
from test_office_reader import archive, excel, math_run, word


def rendered(kind, data):
    units = []
    with ZipFile(BytesIO(data)) as z:
        reader = OfficeReader(Package(z), kind)
        for page in range(reader.count):
            notes = []
            label, lines = reader.render(page, notes.append)
            units.append((label, "\n".join(lines), " ".join(notes), reader.metadata))
    return units


def deck():
    return archive({
        "ppt/presentation.xml": (
            '<presentation xmlns:r="urn:r"><sldIdLst><sldId r:id="c"/><sldId r:id="b"/>'
            '<sldId r:id="a"/></sldIdLst></presentation>'
        ),
        "ppt/_rels/presentation.xml.rels": "<Relationships>" + "".join(
            f'<Relationship Id="{ident}" Target="slides/slide{i}.xml"/>'
            for i, ident in enumerate("abc", 1)
        ) + "</Relationships>",
        "ppt/slides/slide3.xml": "<sld><p><r><t>开头</t></r></p></sld>",
        "ppt/slides/slide2.xml": '<sld show="false"><p><r><t>PRIVATE_SLIDE</t></r></p></sld>',
        "ppt/slides/slide1.xml": '<sld show="true"><p><r><t>收尾</t></r></p></sld>',
    })


def test_b02_returned_text_and_search_exclude_all_private_markers(files, grant):
    lib, g = grant
    (files / "报告.docx").write_bytes(word(
        "<w:p><w:r><w:t>" + "字" * 8013 + "</w:t></w:r>"
        "<w:r><w:rPr><w:vanish/></w:rPr><w:t>PRIVATE_WORD</w:t></w:r></w:p>",
        extra={"word/footer1.xml": "<ftr><p><t>PRIVATE_FOOTER</t></p></ftr>"},
    ))
    (files / "数据.xlsx").write_bytes(excel(
        '<row><c r="A1"><v>8</v></c></row>'
        '<row hidden="1"><c r="A2" t="str"><v>PRIVATE_ROW</v></c></row>',
        extra={"xl/worksheets/sheet2.xml":
               '<worksheet><row><c t="str"><v>PRIVATE_TAB</v></c></row></worksheet>'},
    ))
    (files / "演示.pptx").write_bytes(deck())
    first = lib.read(g, "报告.docx", max_chars=7000)
    assert first["page_chars"] == 8013 and len(first["text"]) == 7000
    assert "页脚" in str(first["warnings"])
    tail = lib.read(g, "报告.docx", **first["next"])
    assert first["text"] + tail["text"] == "字" * 8013
    sheet = lib.read(g, "数据.xlsx", page_count=3)
    assert sheet["pages"] == 1 and sheet["text"] == "A1 8"
    slides = lib.read(g, "演示.pptx", page_count=3)
    assert slides["text"].split() == ["开头", "收尾"]
    assert [r["page"] for r in slides["ranges"] if r["end"] > r["start"]] == [1, 3]
    assert "PRIVATE_" not in str([first, tail, sheet, slides])
    assert not lib.search(g, "PRIVATE_")["results"]


def test_math_review_locations_do_not_flatten_or_disclose_ambiguous_equations():
    fraction = f"<m:f><m:num>{math_run(1)}</m:num><m:den>{math_run(2)}</m:den></m:f>"
    ambiguous = f"<m:phant><m:e>{math_run('PRIVATE_PHANTOM')}</m:e></m:phant>"
    data = word(
        f"<w:p><m:oMath>{fraction}</m:oMath></w:p>"
        f"<w:tbl><w:tr><w:tc><w:p><m:oMath>{ambiguous}</m:oMath></w:p></w:tc></w:tr></w:tbl>"
    )
    _, text, notes, meta = rendered("docx", data)[0]
    assert text == r"\frac{1}{2}" + "\n〔公式未提取〕"
    assert "第 2 段" in notes and "PRIVATE" not in str((text, notes, meta))
    assert (meta["paragraph_count"], meta["table_count"]) == (2, 1)
    assert (meta["math_count"], meta["omitted_math_count"]) == (2, 1)


def test_per_sheet_date_formula_and_visible_cell_locations():
    raw = excel(
        '<row r="7"><c r="Z7" s="1"><v>0.5</v></c><c><f>1+2</f><v>3</v></c>'
        '<c><f>4+5</f></c><c><f t="shared" si="0"/><v>1</v></c></row>'
        '<row hidden="true"><c><f>6+7</f><v>13</v></c></row>',
        props='<workbookPr date1904="1"/>',
        styles='<cellXfs><xf/><xf numFmtId="22"/></cellXfs>',
        fields='<autoFilter ref="A1:AC8"/>',
    )
    label, text, notes, meta = rendered("xlsx", raw)[0]
    assert label == "资料" and "Z7 1904-01-01 12:00:00〔原值 0.5〕" in text
    assert "AA7 =1+2 → 3" in text and "AB7 =4+5" in text and "AC7 〔公式未展开〕" in text
    assert "筛选" in notes and "缓存" in notes and "AB7" in notes and "AC7" in notes
    assert meta["date_system"] == "1904"
    assert (meta["first_cell"], meta["last_cell"]) == ("Z7", "AC7")
    assert (meta["formula_count"], meta["cached_count"]) == (3, 2)
    assert (meta["hidden_sheets"], meta["unsupported_sheets"]) == (1, 0)
    assert "未公开" not in str((label, text, notes, meta))


def test_hidden_sheet_reference_and_merged_followers_are_not_visible_values():
    raw = excel(
        '<row><c r="A1"><v>43</v></c><c r="B1" t="str"><v>PRIVATE_MERGE</v></c>'
        '<c r="C1" t="str"><f>未公开!A1</f><v>PRIVATE_CACHE</v></c></row>'
        '<row><c r="A2" t="str"><v>PRIVATE_MERGE</v></c><c r="C2"><v>62</v></c></row>',
        fields='<mergeCells><mergeCell ref="A1:B2"/></mergeCells>',
    )
    label, text, notes, meta = rendered("xlsx", raw)[0]
    assert "A1 43" in text and "C2 62" in text
    assert "PRIVATE" not in str((text, notes, meta)) and "未公开" not in str((text, notes, meta))
    assert "合并" in notes and "跨表" in notes and meta["merged_count"] == 1


def test_original_slide_order_hidden_and_blank_are_distinct():
    units = rendered("pptx", deck())
    assert [u[0] for u in units] == ["幻灯片 1", "幻灯片 2", "幻灯片 3"]
    assert [u[3]["hidden"] for u in units] == [False, True, False]
    assert [u[1] for u in units] == ["开头", "", "收尾"]
    assert "隐藏" in units[1][2] and "PRIVATE" not in str(units)
    blank = rendered("pptx", archive({"ppt/slides/slide1.xml": "<sld/>"}))[0]
    assert not blank[3]["hidden"] and not blank[1]
    segments = extract("pptx", deck(), many=True)["segments"]
    assert [p["office"]["hidden"] for p in segments] == [False, True, False]


@pytest.mark.parametrize("marker", ["unknown", ""])
def test_unknown_slide_visibility_fails_closed(marker):
    data = archive({"ppt/slides/slide1.xml":
                    f'<sld show="{marker}"><p><r><t>PRIVATE</t></r></p></sld>'})
    with pytest.raises(ValueError):
        rendered("pptx", data)


def test_missing_and_phantom_dates_keep_the_original_cell_and_serial():
    data = excel(
        '<row r="20"><c s="1"><v>60</v></c><c s="1"><v>61</v></c>'
        '<c t="d"><v>2026-12-18</v></c><c s="1"><v>2958466</v></c></row>',
        styles='<cellXfs><xf/><xf numFmtId="14"/></cellXfs>',
    )
    _, text, notes, meta = rendered("xlsx", data)[0]
    assert "A20 60\tB20 1900-03-01〔原值 61〕" in text
    assert "C20 2026-12-18\tD20 2958466" in text
    assert meta["date_system"] == "1900" and "A20" in notes and "D20" in notes


def test_shared_followers_of_omitted_formula_do_not_release_its_cached_values():
    raw = excel(
        '<row><c r="A1" t="str"><f t="shared" si="2" ref="A1:A2">未公开!A1</f>'
        '<v>PRIVATE_MASTER</v></c></row>'
        '<row><c r="A2" t="str"><f t="shared" si="2"/><v>PRIVATE_FOLLOWER</v></c>'
        '<c r="B2"><f>1+3</f><v>4</v></c></row>',
    )
    _, text, notes, meta = rendered("xlsx", raw)[0]
    assert text == "B2 =1+3 → 4"
    assert "PRIVATE" not in str((text, notes, meta))
    assert meta["formula_count"] == meta["cached_count"] == 1


def test_invalid_epoch_cannot_shift_dates_silently():
    raw = excel(
        '<row><c s="1"><v>61</v></c></row>',
        styles='<cellXfs><xf/><xf numFmtId="14"/></cellXfs>',
        props='<workbookPr date1904="unknown"/>',
    )
    with pytest.raises(ValueError):
        rendered("xlsx", raw)


def test_hidden_anchor_does_not_expose_a_large_vertical_merge():
    raw = excel(
        '<row r="1" hidden="1"><c r="A1"><v>882</v></c></row>'
        '<row r="1048576"><c><v>883</v></c><c><v>884</v></c><c><v>17</v></c></row>',
        fields='<mergeCells><mergeCell ref="A1:B1048576"/></mergeCells>',
    )
    assert rendered("xlsx", raw)[0][1] == "C1048576 17"
