"""Regression fixtures exercise actual zipped parts without an Office installation."""
import zipfile
from io import BytesIO

import pytest
from documents import extract
from filesystem import Denied


def archive(entries):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, txt in entries.items():
            z.writestr(name, txt)
    return buf.getvalue()


def word(body, styles="", extra=None):
    entries = {
        "word/document.xml": (
            '<w:document xmlns:w="urn:w" xmlns:m="urn:m"><w:body>'
            + body + "</w:body></w:document>"
        )
    }
    if styles:
        entries["word/styles.xml"] = '<w:styles xmlns:w="urn:w">' + styles + "</w:styles>"
    entries.update(extra or {})
    return archive(entries)


def math_run(value):
    return f"<m:r><m:t>{value}</m:t></m:r>"


def excel(rows, *, cols="", styles="", props="", fields="", extra=None):
    return archive({
        "xl/workbook.xml": (
            f'<workbook xmlns:r="urn:r">{props}<sheets><sheet name="资料" r:id="s"/>'
            '<sheet name="未公开" state="veryHidden" r:id="h"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<Relationships><Relationship Id="s" Target="/xl/worksheets/sheet1.xml"/>'
            '<Relationship Id="h" Target="worksheets/sheet2.xml"/></Relationships>'
        ),
        "xl/worksheets/sheet1.xml": (
            f"<worksheet>{fields}<cols>{cols}</cols><sheetData>{rows}</sheetData></worksheet>"
        ),
        "xl/worksheets/sheet2.xml": '<worksheet><row><c r="F3"><v>987654321</v></c></row></worksheet>',
        "xl/styles.xml": f"<styleSheet>{styles}</styleSheet>",
        **(extra or {}),
    })


def read(kind, raw):
    return extract(kind, raw)["segments"][0]


def test_word_structured_math_survives_as_unambiguous_text():
    fraction = f"<m:f><m:num>{math_run(1)}</m:num><m:den>{math_run(2)}</m:den></m:f>"
    power = f"<m:sSup><m:e>{math_run('x')}</m:e><m:sup>{math_run(2)}</m:sup></m:sSup>"
    radical = (
        '<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr>'
        f"<m:deg/><m:e>{math_run(9)}</m:e></m:rad>"
    )
    part = read("docx", word("".join(
        f"<w:p><m:oMath>{eq}</m:oMath></w:p>" for eq in [fraction, power, radical]
    )))
    assert part["text"].splitlines() == [r"\frac{1}{2}", "x^{2}", r"\sqrt{9}"]


def test_word_omits_hidden_styles_deleted_runs_and_nonbody_parts(files, grant):
    raw = word(
        '<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>UNSEEN_1</w:t></w:r>'
        '<w:r><w:rPr><w:webHidden w:val="on"/></w:rPr><w:t>UNSEEN_2</w:t></w:r>'
        '<w:r><w:rPr><w:rStyle w:val="nested"/></w:rPr><w:t>UNSEEN_3</w:t></w:r>'
        '<w:r><w:rPr><w:vanish w:val="off"/></w:rPr><w:t>可见</w:t></w:r>'
        '<w:del><w:r><w:t>UNSEEN_4</w:t></w:r></w:del></w:p>'
        '<w:p><w:pPr><w:pStyle w:val="p"/></w:pPr><w:r><w:t>UNSEEN_5</w:t></w:r></w:p>',
        '<w:style w:styleId="base"><w:rPr><w:vanish/></w:rPr></w:style>'
        '<w:style w:styleId="nested"><w:basedOn w:val="base"/>'
        '<w:rPr><w:vanish w:val="false"/></w:rPr></w:style>'
        '<w:style w:styleId="p"><w:rPr><w:vanish/></w:rPr></w:style>',
        {"word/header1.xml": "<hdr><p><r><t>UNSEEN_HEADER</t></r></p></hdr>"},
    )
    part = read("docx", raw)
    assert part["text"].strip() == "可见"
    assert part.get("warnings") and "UNSEEN" not in str(part["warnings"])
    (files / "data.docx").write_bytes(raw)
    lib, g = grant
    assert not lib.search(g, "UNSEEN")["results"]


def test_sheet_omits_hidden_ranges_rows_and_explicit_blank_formats(files, grant):
    raw = excel(
        '<row r="1"><c r="A1"><v>7</v></c><c><v>8881</v></c><c r="AA1"><v>8882</v></c>'
        '<c r="AB1" s="1"><v>8883</v></c><c r="AC1"><v>9</v></c></row>'
        '<row hidden="true"><c r="A2"><v>8884</v></c></row>'
        '<row><c r="A3" s="2"><f>8885+1</f><v>8886</v></c></row>',
        cols='<col min="2" max="27" hidden="true"/>',
        styles='<numFmts><numFmt numFmtId="167" formatCode=";;;"/></numFmts>'
               '<cellXfs><xf/><xf numFmtId="167"/><xf><protection hidden="1"/></xf></cellXfs>',
    )
    (files / "data.xlsx").write_bytes(raw)
    lib, g = grant
    result = lib.read(g, "data.xlsx")
    assert result["pages"] == 1
    assert result["text"].strip() == "A1 7\tAC1 9"
    assert not lib.search(g, "888")["results"]


def test_excel_number_formats_keep_raw_value_and_label_formula_caches():
    data = excel(
        '<row><c r="A1" s="1"><v>46371</v></c><c r="B1" s="2"><v>0.45</v></c>'
        '<c r="C1" s="3"><v>7</v></c><c r="D1"><f>1+2</f><v>3</v></c></row>',
        styles='<numFmts><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/>'
               '<numFmt numFmtId="165" formatCode="000000"/></numFmts>'
               '<cellXfs><xf/><xf numFmtId="164"/><xf numFmtId="9"/><xf numFmtId="165"/></cellXfs>',
    )
    part = read("xlsx", data)
    for val in ("2026-12-15", "46371", "45%", "0.45", "000007", "原值 7", "=1+2 → 3"):
        assert val in part["text"]
    assert "缓存" in str(part.get("warnings"))


@pytest.mark.parametrize("serial,date", [(1, "1900-01-01"), (59, "1900-02-28"), (61, "1900-03-01")])
def test_excel_epoch_1900(serial, date):
    data = excel(
        f'<row><c r="A1" s="1"><v>{serial}</v></c></row>',
        styles='<cellXfs><xf/><xf numFmtId="14"/></cellXfs>',
    )
    assert date in read("xlsx", data)["text"]


def test_excel_epoch_1904_and_unknown_formats():
    data = excel(
        '<row><c r="A1" s="1"><v>0</v></c><c r="B1" s="2"><v>32</v></c></row>',
        props='<workbookPr date1904="true"/>',
        styles='<cellXfs><xf/><xf numFmtId="14"/><xf numFmtId="194"/></cellXfs>',
    )
    part = read("xlsx", data)
    assert "1904-01-01" in part["text"] and "32" in part["text"]
    assert "格式" in str(part.get("warnings"))


def test_excel_1900_phantom_leap_day_does_not_become_a_real_date():
    part = read("xlsx", excel(
        '<row><c r="A1" s="1"><v>60</v></c></row>',
        styles='<cellXfs><xf/><xf numFmtId="14"/></cellXfs>',
    ))
    assert "60" in part["text"] and "1900-02-28" not in part["text"]
    assert "1900" in str(part.get("warnings"))


def test_table_rows_and_cells_keep_order_across_word_and_slides():
    table = "<tbl>" + "".join(
        "<tr>" + "".join(f"<tc><p><r><t>{v}</t></r></p></tc>" for v in row) + "</tr>"
        for row in [("组", "人数"), ("甲", "55")]
    ) + "</tbl>"
    assert read("docx", word(table))["text"] == "组\t人数\n甲\t55"
    slide = archive({
        "ppt/slides/slide1.xml": (
            '<sld><sp><nvSpPr><cNvPr hidden="1"/></nvSpPr><p><r><t>私密</t></r></p></sp>'
            + table + '<graphicData><chart/></graphicData></sld>'
        ),
        "ppt/notesSlides/notesSlide1.xml": "<p><t>私密</t></p>",
    })
    part = read("pptx", slide)
    assert part["text"] == "组\t人数\n甲\t55"
    assert "图表" in str(part.get("warnings")) and "备注" in str(part.get("warnings"))


def test_unsupported_or_hidden_formula_is_never_flattened():
    unsupported = f"<m:m><m:mr><m:e>{math_run(21)}</m:e></m:mr></m:m>"
    private = "<m:r><w:rPr><w:vanish/></w:rPr><m:t>private</m:t></m:r>"
    part = read("docx", word(f"<w:p><m:oMath>{unsupported}</m:oMath><m:oMath>{private}</m:oMath></w:p>"))
    assert "21" not in part["text"] and "private" not in part["text"]
    assert "公式" in part["text"] and "公式" in str(part.get("warnings"))


def test_malformed_column_range_does_not_unlock_hidden_data():
    data = excel('<row><c r="A1"><v>777</v></c></row>', cols='<col min="9" max="2" hidden="1"/>')
    with pytest.raises(Denied):
        read("xlsx", data)


def render(kind, data):
    from documents import Package
    from office_reader import OfficeReader

    warnings = []
    with zipfile.ZipFile(BytesIO(data)) as zip_file:
        reader = OfficeReader(Package(zip_file), kind)
        _, lines = reader.render(0, warnings.append)
        return "\n".join(lines), warnings


def test_word_hidden_style_gallery_and_paragraph_marks_are_not_hidden_runs():
    raw = word(
        '<w:p><w:pPr><w:pStyle w:val="legible"/></w:pPr><w:r><w:t>甲</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:rPr><w:specVanish/></w:rPr></w:pPr><w:r><w:t>乙</w:t></w:r></w:p>',
        '<w:style w:styleId="legible"><w:hidden/></w:style>',
    )
    text, _ = render("docx", raw)
    assert text.split() == ["甲", "乙"]


def test_word_nonstandard_styles_cannot_expose_style_hidden_runs():
    raw = word(
        '<w:p><w:r><w:rPr><w:rStyle w:val="conceal"/></w:rPr><w:t>私人</w:t></w:r></w:p>',
        extra={
            "word/_rels/document.xml.rels": (
                '<Relationships><Relationship Id="S" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/styles" Target="styles2.xml"/></Relationships>'
            ),
            "word/styles2.xml": (
                '<styles><style styleId="conceal"><rPr><vanish/></rPr></style></styles>'
            ),
        },
    )
    text, notes = render("docx", raw)
    assert "私人" not in text and notes


def test_excel_empty_sections_can_hide_values_selectively():
    data = excel(
        '<row><c r="A1" s="1"><v>201</v></c><c r="B1" s="1"><v>-202</v></c>'
        '<c r="C1" s="2"><v>0</v></c><c r="D1" s="2"><v>204</v></c>'
        '<c r="E1" s="3" t="inlineStr"><is><t>被隐藏</t></is></c></row>',
        styles='<numFmts><numFmt numFmtId="164" formatCode=";0;0;@"/>'
               '<numFmt numFmtId="165" formatCode="0;0;;@"/>'
               '<numFmt numFmtId="166" formatCode="0;0;0;"/></numFmts>'
               '<cellXfs><xf/><xf numFmtId="164"/><xf numFmtId="165"/><xf numFmtId="166"/></cellXfs>',
    )
    text, warnings = render("xlsx", data)
    assert "201" not in text and "C1" not in text and "被隐藏" not in text
    assert "-202" in text and "204" in text and "隐藏" in str(warnings)


def test_unrecoverable_orphan_slide_does_not_appear_as_normal_slide():
    data = archive({
        "ppt/presentation.xml": "<presentation/>",
        "ppt/slides/slide1.xml": "<sld><p><t>未引用</t></p></sld>",
    })
    with pytest.raises(ValueError):
        render("pptx", data)


def test_unknown_math_wrapper_marks_entire_formula_instead_of_falsifying_operators():
    expr = (
        '<m:f><m:fPr><m:type m:val="noBar"/></m:fPr><m:num>' + math_run(7)
        + '</m:num><m:den>' + math_run(5) + '</m:den></m:f>'
    )
    text, notes = render("docx", word(f"<w:p><m:oMath>{expr}</m:oMath></w:p>"))
    assert "公式" in text and "公式" in str(notes) and "frac" not in text and "75" not in text


def test_hidden_row_by_default_and_missing_cell_ref_dont_shift_columns():
    raw = excel(
        '<row><c r="B1"><v>900</v></c></row>'
        '<row r="2" hidden="false"><c r="C2"><v>10</v></c><c><v>901</v></c>'
        '<c r="E2" t="b"><v>1</v></c></row>',
        cols='<col min="4" max="4" width="0"/>',
        fields='<sheetFormatPr zeroHeight="1"/>',
    )
    text, _ = render("xlsx", raw)
    assert "900" not in text and "901" not in text
    assert "C2 10" in text and "E2 TRUE" in text
