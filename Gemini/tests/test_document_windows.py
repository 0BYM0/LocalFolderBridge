"""Observable document coverage, not a single-page character threshold."""
import base64
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED

import pytest
from filesystem import Denied
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter, PdfReader
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def pages(path, bodies):
    w = PdfWriter()
    for text in bodies:
        page = w.add_blank_page(width=300, height=300)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = w._add_object(stream)
    w.write(path)


def test_large_chinese_scan_keeps_units_and_searchable_phrase(files, grant):
    try:
        font = ImageFont.truetype("msyh.ttc", 68)
    except OSError:
        pytest.skip("Chinese fixture needs Microsoft YaHei")
    im = Image.new("RGB", (1500, 760), "white")
    draw = ImageDraw.Draw(im)
    for i, row in enumerate(("蓝湾观测报告", "本月降雨量为 128 毫米", "海洋环境研究中心", "样本编号 7321")):
        draw.text((95, 70 + 145 * i), row, font=font, fill="black")
    im.save(files / "report.pdf", "PDF", resolution=144)
    lib, g = grant
    text = lib.read(g, "report.pdf", ocr=True)["text"]
    assert "蓝湾观测报告" in text and "128毫米" in text.replace(" ", "")
    assert lib.search(g, "海洋环境研究中心", ocr=True)["results"]


def make_scan(path, with_number=True):
    im = Image.new("RGB", (1200, 650), "white")
    font = ImageFont.truetype("arial.ttf", 60)
    draw = ImageDraw.Draw(im)
    for y in (95, 205, 315):
        draw.text((110, y), "ORCHARD SAMPLE 7328", font=font, fill="black")
    raw = BytesIO()
    im.save(raw, "PDF", resolution=144, quality=95)
    writer = PdfWriter()
    page = writer.add_page(PdfReader(BytesIO(raw.getvalue())).pages[0])
    if with_number:
        resources = page["/Resources"]
        resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"):DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica")})})
        stream = DecodedStreamObject()
        stream.set_data(page["/Contents"].get_data() + b"\nBT /F1 10 Tf 10 12 Td (Page 1) Tj ET\n")
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)


def test_contiguous_pages_keep_sources_and_single_page_compatibility(files, grant):
    lib, g = grant
    pages(files / "short.pdf", [f"paper {i}" for i in range(1,53)])
    one = lib.read(g, "short.pdf")
    assert one["text"].strip()=="paper 1" and one["next_page"]==2
    batch = lib.read(g, "short.pdf", page_count=64)
    assert batch["next_page"] is None and batch["next_offset"] is None
    assert [item["page"] for item in batch["ranges"]]==list(range(1,53))
    for n,r in enumerate(batch["ranges"],1):
        assert batch["text"][r["start"]:r["end"]].strip()==f"paper {n}"


def test_multi_page_budget_lands_midpage_without_dropping_characters(files, grant):
    lib,g=grant
    pages(files / "several.pdf", ["ABC","DEFGHIJK","LMNOPQR","STUV","WXYZ"])
    pos={}
    result=[]
    total=0
    while True:
        obj=lib.read(g,"several.pdf",page_count=4,max_chars=7,**pos)
        total+=1
        assert len(obj["text"])<=7 and total<15
        for r in obj["ranges"]:
            result.append(obj["text"][r["start"]:r["end"]].strip())
        pos=obj["next"]
        if not pos:break
    assert "".join(result)=="ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def test_big_word_tail_can_be_read_and_found(files, grant):
    lib,g=grant
    with ZipFile(files / "long.docx","w",ZIP_DEFLATED) as z:
        z.writestr("word/document.xml","<doc><p><r><t>"+"甲"*1199995+"ArcBoundaryFooter"+"</t></r></p></doc>")
    obj=lib.read(g,"long.docx",offset=1199990,max_chars=100)
    assert obj["text"]=="甲"*5+"ArcBoundaryFooter"
    assert obj["next_offset"] is None and not obj["extraction_capped"]
    found=lib.search(g,"ArcBoundaryFooter")
    assert found["results"][0]["matches"][0]["offset"]==1199995


@pytest.mark.parametrize("with_number",[True,False])
def test_scanned_page_is_incomplete_until_explicit_local_ocr(files, grant, with_number):
    lib,g=grant
    make_scan(files/"scan.pdf",with_number)
    text=lib.read(g,"scan.pdf")
    assert "OCR" in text.get("note","") and "7328" not in text["text"]
    result=lib.search(g,"7328")
    assert result["partial_files"]==1 and result["results"]==[]
    recognized=lib.read(g,"scan.pdf",ocr=True)
    assert "7328" in recognized["text"] and "OCR" in recognized["note"]
    assert recognized["ranges"][0]["source"]=="ocr"
    found=lib.search(g,"7328",ocr=True)
    assert found["results"][0]["matches"][0]["page"]==1
    preview=lib.image(g,"scan.pdf",page=1)
    image=Image.open(BytesIO(base64.b64decode(preview["image"])))
    assert image.format=="JPEG" and max(image.size)<=1440
    with pytest.raises(Denied):
        lib.image(g,"scan.pdf",page=2)


def test_search_reports_all_hit_count_while_samples_stay_bounded(files, grant):
    lib,g=grant
    (files/"repeated.txt").write_text("alpha "*9)
    first=lib.search(g,"alpha")
    row=first["results"][0]
    assert len(row["matches"])==3 and row["match_count"]==9
    assert row["matches_truncated"] and row["next_match"]["start_offset"]==17
    second=lib.search(g,"alpha",**row["next_match"])
    assert second["results"][0]["matches"][0]["offset"]==18


def test_timeout_second_slice_keeps_verified_prefix(files,grant,monkeypatch):
    import library
    lib,g=grant
    with ZipFile(files/"large.docx","w",ZIP_DEFLATED) as z:
        z.writestr("word/document.xml","<doc><p><r><t>needle"+"x"*1210000+"needle</t></r></p></doc>")
    real = library.extract
    def slow(*args, **kwargs):
        if kwargs["offset"]:
            raise Denied("parse_timeout","test")
        return real(*args,**kwargs)
    monkeypatch.setattr(library,"extract",slow)
    r=lib.search(g,"needle")
    assert r["partial_files"] == 1 and r["results"][0]["match_count"]==1
    monkeypatch.setattr(library,"extract",real)
    assert lib.search(g,"needle",**r["next"])["results"][0]["match_count"]==1


def test_exhausted_unit_does_not_hide_later_sheets(files,grant):
    lib,g=grant
    with ZipFile(files/"large.xlsx","w",ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml",'<workbook xmlns:r="urn:r"><sheets><sheet name="large" r:id="a"/><sheet name="target" r:id="b"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",'<Relationships><Relationship Id="a" Target="worksheets/sheet1.xml"/><Relationship Id="b" Target="worksheets/sheet2.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml","<sst><si><t>"+"x"*32000+"</t></si></sst>")
        z.writestr("xl/worksheets/sheet1.xml",'<sheet>'+'<row><c r="A1" t="s"><v>0</v></c></row>'*1060+'</sheet>')
        z.writestr("xl/worksheets/sheet2.xml",'<sheet><row><c r="A1" t="inlineStr"><is><t>tailtext</t></is></c></row></sheet>')
    first=lib.search(g,"tailtext",start_offset=33554430)
    assert first["partial_files"]==1 and first["next"]["start_page"]==2
    assert lib.search(g,"tailtext",**first["next"])["results"][0]["matches"][0]["page"]==2


def test_search_cursor_replaces_all_old_positions(files,grant):
    lib,g=grant
    pages(files/"a.pdf",["cover"]*128+["marker"])
    (files/"b.txt").write_text("marker")
    params={"limit":1}
    for _ in range(2):
        params.update(lib.search(g,"marker",**params)["next"])
    assert lib.search(g,"marker",**params)["results"][0]["path"]=="b.txt"


def test_search_beyond_fifty_pages_and_against_changed_query(files, grant):
    lib,g=grant
    pages(files/"long.pdf", ["cover"]*50+["marker"]+["tail"])
    response=lib.search(g,"marker")
    assert response["results"][0]["matches"][0]["page"]==51
    assert response["partial_files"]==0 and not response["next"]


def test_task_scan_auto_ocr_with_pinned_continuation(files):
    from library import Library
    from permissions import Permissions

    make_scan(files/"scan.pdf", False)
    gate = Permissions(wait=0)
    token = gate.request(str(files), "caller")["approval_id"]
    assert gate.decide(token, True, task=True)
    grant = gate.get(gate.request(str(files), "caller", token)["folder_id"], "caller")
    lib = Library(gate)
    result = lib.read(grant, "scan.pdf", max_chars=2)
    assert result["ranges"][0]["source"] == "ocr"
    assert result["next"]["ocr"]
    tail = lib.read(grant, "scan.pdf", **result["next"])
    assert "7328" in result["text"] + tail["text"]
    assert tail["version_checked"]
    with pytest.raises(Denied):
        lib.read(grant, "scan.pdf", version="stale")
