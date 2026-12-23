"""Local selection, extraction and cancellation. No cloud credentials or real clipboard."""

import os
from threading import Event
from zipfile import ZipFile

import pytest

import excerpts
from filesystem import Denied


def test_catalogue_only_reads_selected_files_and_hides_root(files, monkeypatch):
    sub = files / "数据 明细"
    sub.mkdir()
    (files / "说明.md").write_text("秋季 NW-307", encoding="utf-8")
    (files / "未选.txt").write_text("无关内容", encoding="utf-8")
    (sub / "第七天.csv").write_text("序号,种类\n1,罗勒", encoding="gb18030")
    (files / ".env").write_text("不应出现", encoding="utf-8")
    (files / "api-key.txt").touch()
    (files / "照片.png").touch()
    (files / "其他.exe").touch()
    opened = []
    reader = excerpts.read_bytes

    def trace(root, path, **options):
        opened.append(path)
        return reader(root, path, **options)

    monkeypatch.setattr(excerpts, "read_bytes", trace)
    catalog = excerpts.discover(str(files))
    assert opened == []
    assert set(catalog.paths) == {"说明.md", "未选.txt", "数据 明细/第七天.csv"}
    selected = ("说明.md", "数据 明细/第七天.csv")
    doc = excerpts.compose(catalog, selected)
    assert opened == list(selected)
    for phrase in (*selected, "罗勒", "秋季 NW-307"):
        assert phrase in doc.text
    assert str(files) not in doc.text and files.name not in doc.text
    assert "未选" not in doc.text and "无关内容" not in doc.text
    assert not doc.cut


def test_reject_links_and_recheck_the_path_at_preview(files):
    f = files / "a.txt"
    f.write_text("原有文件", encoding="utf-8")
    catalog = excerpts.discover(str(files))
    os.link(f, files / "hardlink.txt")
    assert not excerpts.discover(str(files)).paths
    with pytest.raises(Denied):
        excerpts.compose(catalog, ("a.txt",))


@pytest.mark.parametrize("bad", [
    (), ("bad.txt",), ("../外面.txt",), (r"D:\资料\项目.md",), ("a.txt", "a.txt"),
])
def test_invalid_selection_never_reads(files, bad, monkeypatch):
    (files / "a.txt").touch()
    catalog = excerpts.discover(str(files))
    monkeypatch.setattr(excerpts, "read_bytes", lambda *a, **k: pytest.fail("unexpected read"))
    with pytest.raises(Denied):
        excerpts.compose(catalog, bad)


def test_caps_are_visible_and_short_documents_are_not_starved(files, monkeypatch):
    (files / "a.txt").write_text("甲" * 50000, encoding="utf-8")
    (files / "b.txt").write_text("注意末尾", encoding="utf-8")
    (files / "c.txt").touch()
    monkeypatch.setattr(excerpts, "MAX_LIST", 2)
    catalog = excerpts.discover(str(files))
    assert catalog.limited and len(catalog.paths) == 2
    result = excerpts.compose(catalog, catalog.paths)
    assert len(result.text) <= excerpts.MAX_TEXT and result.cut
    assert "节选" in result.text and "注意末尾" in result.text


def test_too_many_selected(files):
    for i in range(excerpts.MAX_SELECTION + 1):
        (files / f"{i}.txt").touch()
    catalog = excerpts.discover(str(files))
    with pytest.raises(Denied):
        excerpts.compose(catalog, catalog.paths)


def test_word_and_text_boundary_characters(files):
    with ZipFile(files / "课题.docx", "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="urn:test"><w:p>'
                         '<w:r><w:t>混合 文档</w:t></w:r></w:p></w:document>')
    (files / "引用.txt").write_text("可见\u202e分隔\u200b符", encoding="utf-8")
    catalog = excerpts.discover(str(files))
    result = excerpts.compose(catalog, catalog.paths)
    assert "混合 文档" in result.text and "分隔" in result.text
    assert "\u202e" not in result.text and "\u200b" not in result.text
    assert "U+202E" in result.text


def test_absent_text_and_errors_do_not_give_a_silent_partial_result(files):
    (files / "a.txt").write_text("正常文件", encoding="utf-8")
    (files / "b.txt").touch()
    catalog = excerpts.discover(str(files))
    with pytest.raises(Denied, match=r"b\.txt"):
        excerpts.compose(catalog, catalog.paths)


def test_cancel_stops_before_first_read(files, monkeypatch):
    (files / "a.txt").touch()
    catalog = excerpts.discover(str(files))
    stopped = Event()
    stopped.set()
    monkeypatch.setattr(excerpts, "read_bytes", lambda *a, **k: pytest.fail("read after cancellation"))
    with pytest.raises(Denied):
        excerpts.compose(catalog, catalog.paths, stopped)
    with pytest.raises(Denied):
        excerpts.discover(str(files), stopped)
