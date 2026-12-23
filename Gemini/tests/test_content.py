import zipfile
from io import BytesIO

import pytest
from excerpts import compose, discover
from documents import decode, extract
from filesystem import Denied
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def archive(entries):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, txt in entries.items():
            z.writestr(name, txt)
    return buf.getvalue()


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "utf-16", "utf-32", "gb18030", "gbk"])
def test_chinese_text(enc):
    assert decode("案例测试\r\n第二行".encode(enc))[0] == "案例测试\n第二行"


def test_list_order_pattern_and_paging(files, grant):
    lib, g = grant
    (files / "子目录").mkdir()
    for f in ["a.txt", "b.txt", "子目录/entry.py", "子目录/NEW.PY", "table.csv"]:
        (files / f).write_text("file", encoding="utf-8")
    first = lib.listing(g, recursive=True, limit=3)
    assert first["next_offset"] == 3
    assert [e["path"] for e in first["entries"]] == ["子目录", "a.txt", "b.txt"]
    second = lib.listing(g, recursive=True, limit=3, offset=3)
    assert second["next_offset"] is None
    assert [e["path"] for e in second["entries"]] == ["table.csv", "子目录/entry.py", "子目录/NEW.PY"]
    result = lib.listing(g, recursive=True, pattern="*.py")
    assert [e["type"] for e in result["entries"]] == ["text", "text"]
    assert len(lib.listing(g, subfolder="子目录/")["entries"]) == 2


def test_read_offsets_no_lost_text(files, grant):
    lib, g = grant
    value = ("甲乙丙丁\nLine 2\n😀\n" * 12) + "结束"
    (files / "a.md").write_text(value, encoding="utf8")
    offset = 0
    segments = []
    while offset is not None:
        part = lib.read(g, "a.md", offset=offset, max_chars=17)
        assert part["first_line"] == 1 + value[:offset].count("\n")
        assert part["text"] and len(part["text"]) <= 17
        offset = part["next_offset"]
        segments.append(part["text"])
    assert "".join(segments) == value
    with pytest.raises(Denied):
        lib.read(g, "a.md", offset=len(value) + 1)
    with pytest.raises(Denied):
        lib.read(g, "a.md", page=2)


def test_find_literal_and_resumption(files, grant):
    lib, g = grant
    (files / "a.py").write_text("正文\nApi.a(*)\nApi.a(*)\nApi.a(*)\nApi.a(*)", encoding="utf8")
    (files / "b.py").write_text("api.a(*)", encoding="utf8")
    (files / "c.txt").write_text("api.a(*)", encoding="utf8")
    a = lib.search(g, "api.a(*)", pattern="*.py", limit=1)
    assert a["next_file"] == 1
    assert len(a["results"][0]["matches"]) == 3
    assert a["results"][0]["matches"][0]["line"] == 2
    b = lib.search(g, "api.a(*)", pattern="*.py", limit=1, start_file=a["next_file"])
    assert b["results"][0]["path"] == "b.py"
    assert b["next_file"] is None
    assert len(lib.search(g, "api.a(*)", case_sensitive=True)["results"]) == 2
    with pytest.raises(Denied):
        lib.search(g, "  ")


def test_spreadsheet_cached_values_and_order(files, grant):
    lib, g = grant
    raw = archive(
        {
            "xl/workbook.xml": '<workbook xmlns="urn:tt" xmlns:r="urn:r"><sheets>'
            '<sheet name="第一张" r:id="r2"/><sheet name="另一张" r:id="r1"/>'
            '<sheet name="隐藏表" state="hidden" r:id="r3"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": "<Relationships>"
            + "".join(f'<Relationship Id="r{n}" Target="worksheets/sheet{n}.xml"/>' for n in (1, 2, 3))
            + "</Relationships>",
            "xl/sharedStrings.xml": "<sst><si><t>日期标题</t></si></sst>",
            "xl/worksheets/sheet1.xml": '<sheet><row><c r="B2" t="inlineStr"><is><t>第二张</t></is></c></row></sheet>',
            "xl/worksheets/sheet2.xml": '<sheet><row><c r="A1" t="s"><v>0</v></c><c r="F5"><f>1+2</f><v>3</v></c></row><row hidden="1"><c r="B7"><v>8888</v></c></row></sheet>',
            "xl/worksheets/sheet3.xml": '<sheet><row><c r="A1"><v>9999</v></c></row></sheet>',
        }
    )
    (files / "财务.xlsx").write_bytes(raw)
    data = lib.read(g, "财务.xlsx")
    assert data["pages"] == 2 and data["label"] == "第一张" and data["next_page"] == 2
    assert "A1 日期标题" in data["text"] and "F5 =1+2 → 3" in data["text"]
    assert "8888" not in data["text"]
    assert lib.read(g, "财务.xlsx", 2)["label"] == "另一张"
    assert lib.search(g, "第二张")["results"][0]["matches"][0]["page"] == 2
    catalog = discover(str(files))
    text = compose(catalog, catalog.paths).text
    assert "第一张" in text and "另一张" in text and "隐藏表" not in text


def test_document_paragraphs_and_xml_safety():
    doc = archive(
        {
            "word/document.xml": "<document><p><r><t>你好</t><tab/><t>表格</t></r></p><p><t>次行</t></p></document>"
        }
    )
    assert extract("docx", doc)["segments"][0]["text"] == "你好\t表格\n次行"
    unexpected = archive({"word/document.xml": "<!DOCTYPE word><word><p><t>blocked</t></p></word>"})
    with pytest.raises(Denied):
        extract("docx", unexpected)


def test_slides(files):
    deck = archive(
        {f"ppt/slides/slide{n}.xml": f"<sld><p><r><t>内容 {n}</t></r></p></sld>" for n in (1, 10, 2)}
    )
    assert [p["text"] for p in extract("pptx", deck, many=True)["segments"]] == [
        "内容 1",
        "内容 2",
        "内容 10",
    ]
    (files / "展示.pptx").write_bytes(deck)
    result = compose(discover(str(files)), ("展示.pptx",))
    assert not result.cut
    assert result.text.index("内容 1") < result.text.index("内容 2") < result.text.index("内容 10")


def test_powerpoint_follows_presentation_order():
    entries = {f"ppt/slides/slide{n}.xml": f"<sld><p><r><t>第 {n} 张</t></r></p></sld>" for n in (1, 2)}
    entries["ppt/_rels/presentation.xml.rels"] = (
        '<Relationships><Relationship Id="a" Target="slides/slide1.xml"/><Relationship Id="b" Target="slides/slide2.xml"/></Relationships>'
    )
    entries["ppt/presentation.xml"] = (
        '<presentation xmlns:r="urn:r"><sldIdLst><sldId r:id="b"/><sldId r:id="a"/></sldIdLst></presentation>'
    )
    assert [p["text"] for p in extract("pptx", archive(entries), many=True)["segments"]] == [
        "第 2 张",
        "第 1 张",
    ]


def sample_pdf(password=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 100 Td (local test) Tj ET")
    page[NameObject("/Contents")] = stream
    writer.add_blank_page(width=300, height=300)
    if password:
        writer.encrypt("offline-fixture")
    data = BytesIO()
    writer.write(data)
    return data.getvalue()


def test_pdf_text_blank_and_encrypted(files, grant):
    lib, g = grant
    (files / "阅读.pdf").write_bytes(sample_pdf())
    preview = compose(discover(str(files)), ("阅读.pdf",))
    assert preview.cut and "local test" in preview.text and "节选" in preview.text
    page = lib.read(g, "阅读.pdf")
    assert "local test" in page["text"] and page["next_page"] == 2
    assert "OCR" in lib.read(g, "阅读.pdf", page=2)["note"]
    with pytest.raises(Denied, match="超出范围"):
        lib.read(g, "阅读.pdf", page=3)
    with pytest.raises(Denied, match="加密"):
        extract("pdf", sample_pdf(password=True))


def test_picture_resized_and_metadata_removed(files, grant):
    import base64

    lib, g = grant
    exif = Image.Exif()
    exif[315] = "test author"
    Image.new("RGB", (3000, 1500), "#556677").save(files / "图片.jpg", exif=exif)
    data = lib.image(g, "图片.jpg")
    assert data["preview"] == [1440, 720]
    with Image.open(BytesIO(base64.b64decode(data["image"]))) as preview:
        assert not preview.getexif() and preview.size == (1440, 720)
    with pytest.raises(Denied):
        lib.read(g, "图片.jpg")
