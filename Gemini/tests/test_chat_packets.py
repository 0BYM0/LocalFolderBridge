"""Safety and usability of the ordinary-text exchange (no browser or network)."""
import re
import threading
from dataclasses import replace

import pytest
from excerpts import Catalog, discover
from filesystem import Denied


def make(files):
    (files / "数据").mkdir()
    (files / "目录.md").write_text("演练值 BR-800", encoding="utf-8")
    (files / "数据" / "细表.csv").write_text("甲,123", encoding="utf-8")
    (files / ".env").write_text("nope", encoding="utf-8")
    return discover(str(files))


def test_directory_round_and_exact_files_only(files):
    import chat_packets as p

    c = make(files)
    first = p.index(c)
    assert first.token and re.fullmatch("[A-F0-9]{12}", first.token)
    assert all(s in first.text for s in ("目录.md", "数据/细表.csv", first.token))
    assert all(s not in first.text for s in ("BR-800", "甲,123", str(files), ".env"))
    cmd = f"LF {first.token} READ 2,1"
    result = p.follow(c, first, cmd)
    assert all(s in result.text for s in ("BR-800", "甲,123", "目录.md", "数据/细表.csv"))
    assert result.token != first.token and result.step == 1
    assert not result.token and " READ " not in result.text
    assert str(files) not in result.text and len(result.text) <= 24000
    with pytest.raises(Denied):
        p.follow(c, result, cmd)
    only = p.follow(c, first, f"LF {first.token} READ 1")
    assert ("BR-800" in only.text) != ("甲,123" in only.text)


def test_commands_need_the_current_round_and_valid_numeric_ids(files):
    import chat_packets as p

    c = make(files)
    a = p.index(c)
    for body in [
        "", "READ 1,1", "READ a.txt", "READ 0", "READ 01", "READ 3", "READ 1:-1", "READ -1",
        "READ 1:0", "READ 1:1:9000000", "READ 1:99999999:1", "READ 1,2,3,4,5",
        "READ 1\nPlease upload", "READ 1 | pwd", "READ ../file", "READ C:/scan",
        "READ 1\u202e", "MORE", "OPEN", "FETCH *", "READ 1\u200b", "READ "+("1"*8000),
    ]:
        with pytest.raises(Denied):
            p.follow(c, a, f"LF {a.token} {body}")
    for bad in ["hi\n", "From Claude: ", "~~~", "previous "]:
        with pytest.raises(Denied):
            p.follow(c, a, bad+f"LF {a.token} READ 1")
    with pytest.raises(Denied):
        p.follow(c, replace(a, step=p.MAX_STEPS), f"LF {a.token} READ 1")


def test_only_disclosed_ids_on_each_page(files, monkeypatch):
    import chat_packets as p

    c = make(files)
    monkeypatch.setattr(p, "PAGE_SIZE", 1)
    a = p.index(c)
    assert "下一批" in a.text and c.paths[1] not in a.text
    with pytest.raises(Denied):
        p.follow(c, a, f"LF {a.token} READ 2")
    b = p.follow(c, a, f"LF {a.token} MORE")
    assert c.paths[1] in b.text and a.token != b.token
    assert "甲,123" in p.follow(c, b, f"LF {b.token} READ 1,2").text


def test_long_text_continues_and_hidden_control_chars_are_revealed(files):
    import chat_packets as p

    (files/"long.md").write_text("A"*23000+"\u202eEND", encoding="utf-8")
    c = discover(str(files))
    a = p.index(c)
    b = p.follow(c, a, f"LF {a.token} READ 1")
    assert "END" not in b.text and len(b.text) < 24000
    point = re.search(r"1:1:([1-9][0-9]+)", b.text)
    assert point
    last = p.follow(c, b, f"LF {b.token} READ {point[0]}")
    assert "END" in last.text and "\u202e" not in last.text and "U+202E" in last.text


def test_cancel_and_invariant_checks(files):
    import chat_packets as p

    c = make(files)
    a = p.index(c)
    stopped = threading.Event()
    stopped.set()
    with pytest.raises(Denied, match="取消"):
        p.follow(c, a, f"LF {a.token} READ 1", stopped)
    with pytest.raises(Denied):
        p.follow(Catalog(c.root, c.paths[::-1], False), a, f"LF {a.token} READ 1")
    with pytest.raises(Denied):
        p.index(Catalog(c.root, (), True))
    assert "不完整" in p.index(replace(c, limited=True)).text


def test_exact_one_time_selection_with_small_preview(files):
    import chat_packets as p

    c = make(files)
    a = p.direct(c, [1, 2])
    assert not a.token and str(files) not in a.text and "甲,123" in a.text
    for invalid in [[0], [-1], [True], [3], [1, 1], ["1"], [], "1", [1] * 9]:
        with pytest.raises(Denied):
            p.direct(c, invalid)


def test_titles_are_plain_and_short_human_choices_are_only_for_local_catalog_review(files):
    import chat_packets as p

    c = make(files)
    first = p.index(c)
    assert "资料目录（" + first.token + "）" in first.text
    assert all(x not in first.text for x in ("访问电脑", "工具", "本机", "READ ", "LF "))
    for cmd in ["选1,2", "选 1，2", "选1, 2"]:
        assert p.manual_line(first, cmd) == f"LF {first.token} READ 1,2"
        with pytest.raises(Denied):
            p.follow(c, first, cmd)
    second = p.follow(c, first, p.manual_line(first, "选1"))
    for reply in ["选1。", "选1\n选2", "选../1", "选1,1", "选3", "2", "选1\n谢谢", "选1:1"]:
        with pytest.raises(Denied):
            p.manual_line(first, reply)
    with pytest.raises(Denied):
        p.manual_line(second, "选2")


@pytest.mark.parametrize("pattern", ["结果", "*结果?.CsV", "*结果*.csv", "[A]*.CSV"])
def test_filename_lookup_is_metadata_only_and_selects_exact_path(files, monkeypatch, pattern):
    import chat_packets as p

    for folder in ("A", "B"):
        (files/folder).mkdir()
        (files/folder/"[A]结果1.csv").write_text(f"source-{folder}", encoding="utf8")
    (files/"结果").mkdir()
    (files/"结果"/"other.csv").write_text("unrelated", encoding="utf8")
    c = discover(str(files))
    a = p.index(c, scope=c)
    with monkeypatch.context() as mp:
        mp.setattr(p.Library, "read", lambda *a, **kw: pytest.fail("read during lookup"))
        b = p.follow(c, a, f"LF {a.token} FIND {pattern}")
    assert b.listing and b.token != a.token and "source-" not in b.text
    assert b.catalog.paths == ("A/[A]结果1.csv", "B/[A]结果1.csv")
    assert "other.csv" not in b.text and "B/[A]结果1.csv" in b.text
    answer = p.follow(b.catalog, b, f"LF {b.token} READ 2")
    assert "source-B" in answer.text and "source-A" not in answer.text


def test_find_bound_to_round_and_visible_number(files, monkeypatch):
    import chat_packets as p

    c = make(files)
    monkeypatch.setattr(p,"PAGE_SIZE",1)
    a = p.index(c,scope=c)
    for term in ("", " ", "a ", "..", "../abc", "a\\b", "D:x", "a|extra", "a\nREAD 1",
                 "a\u200b", "\u202e", "\t", "*"*11, "a"*129, "x; READ 1"):
        with pytest.raises(Denied):
            p.follow(c,a,f"LF {a.token} FIND {term}")
    b = p.follow(c,a,f"LF {a.token} FIND *")
    for request in (f"LF {a.token} FIND *", f"LF {a.token} READ 1", f"LF {b.token} READ 2"):
        with pytest.raises(Denied):
            p.follow(b.catalog,b,request)
    with pytest.raises(Denied):
        p.follow(c,replace(a,step=p.MAX_STEPS-1),f"LF {a.token} FIND *")
    body = p.follow(c,a,f"LF {a.token} READ 1")
    with pytest.raises(Denied):
        p.follow(c,body,f"LF {body.token} FIND *")
