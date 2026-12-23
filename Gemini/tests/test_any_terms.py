"""Literal OR is one scan, with one ordering and one cursor across all terms."""
import re

import pytest

import library
from filesystem import Denied


def test_literals_duplicates_and_unseen_samples(files, grant, monkeypatch):
    lib, g = grant
    (files / "文档.txt").write_text("Anna ANn A.n\n修订\nAnna", encoding="utf8")
    visits = []
    extract = library.extract

    def count(*args, **kwargs):
        visits.append(kwargs["offset"])
        return extract(*args, **kwargs)

    monkeypatch.setattr(library, "extract", count)
    words = ["Anna", "A.n", "修订"]
    page = lib.search(g, "ann", also=words, snippets=False)
    assert visits == [0] and page["scope_complete"]
    row = page["results"][0]
    assert row["term_counts"] == [1, 2, 1, 1]
    assert [h["term_index"] for h in row["matches"]] == [1, 0, 2]
    assert "excerpt" not in row["matches"][0] and row["match_count"] == 5
    more = lib.search(g, "ann", also=words, **row["next_match"])
    sample = more["results"][0]["matches"][0]
    assert (sample["term_index"], sample["line"], sample["offset"]) == (3, 2, 13)
    assert "修订" in sample["excerpt"]
    assert not more["scope_complete"]
    assert lib.search(g, "ann", also=["ANN", "anna"])["results"][0]["term_counts"] == [1, 0, 2]
    assert lib.search(g, "ann", also=["Anna"], case_sensitive=True)["match_count"] == 2
    assert lib.search(g, "ann", also=[]) == lib.search(g, "ann")


@pytest.mark.parametrize("also", [["x", "y", "z", "w"], [" "], ["x"*151], [1], "abc"])
def test_bad_terms(files, grant, also):
    lib, g = grant
    with pytest.raises(Denied) as error:
        lib.search(g, "word", also=also)
    assert error.value.code == "query"


def test_all_resume_tokens_bind_ordered_terms(files, grant):
    lib, g = grant
    for name in ("a.txt", "b.txt"):
        (files / name).write_text("one two three two")
    page = lib.search(g, "one", also=["two", "three"], limit=1)
    assert page["next"] and page["results"][0]["next_match"]
    for cursor in (page["next"], page["results"][0]["next_match"]):
        for words in ([], ["three", "two"], ["two", "other"]):
            with pytest.raises(Denied) as stale:
                lib.search(g, "one", also=words, **cursor)
            assert stale.value.code == "listing_changed"
        assert lib.search(g, "one", also=["two", "three"], **cursor)["matched_files"] == 1


def tiny_windows(monkeypatch, size):
    def read(kind, raw, page, *, offset, **kwargs):
        text = raw.decode("utf8")
        part = dict(page=1, text=text[offset:offset+size], truncated=offset+size < len(text),
                    first_line=1, start=offset, warnings=[])
        return dict(segments=[part], pages=1)
    monkeypatch.setattr(library, "extract", read)


@pytest.mark.parametrize("text,words", [
    ("---annanna---anna----ann---anna", ["ann", "anna"]),
    ("---abcd---------abcd---abcd", ["bc", "abcd"]),
    ("xxxxxxxxxxxxxxxxxxxxx", ["x", "z"]),
    ("abcdabcdabcdabcdabcdabcd", ["abcd", "abc", "bcd"]),
    ("--------修订版------修订版---修订", ["修订", "修订版"]),
])
def test_or_across_windows_and_resumptions(files, grant, monkeypatch, text, words):
    lib, g = grant
    (files / "small.txt").write_text(text, encoding="utf8")
    expected = [0] * len(words)
    for m in re.finditer("|".join(sorted(words, key=len, reverse=True)), text):
        expected[words.index(m[0])] += 1
    for size in (5, 6, 7):
        tiny_windows(monkeypatch, size)
        counts = [0] * len(words)
        cursor = {}
        while True:
            page = lib.search(g, words[0], also=words[1:], **cursor)
            for row in page["results"]:
                counts = [a+b for a, b in zip(counts, row["term_counts"])]
            if not page["next"]:
                break
            assert page["next"]["start_offset"] > cursor.get("start_offset", 0)
            cursor = page["next"]
        assert counts == expected


def test_insufficient_window_does_not_loop(files, grant, monkeypatch):
    lib, g = grant
    (files / "small.txt").write_text("abcdef")
    tiny_windows(monkeypatch, 2)
    page = lib.search(g, "a", also=["abcdef"])
    assert page["partial_files"] and not page["scope_complete"]
    assert not page["next"] and not page["results"] and page["review"][0]["review_pages"]


def test_last_segment_can_have_less_room_than_longest_term(files, grant, monkeypatch):
    lib, g = grant
    (files / "pages.txt").write_text("dummy")
    visits = []

    def read(kind, raw, page, *, offset, **kwargs):
        visits.append((page, offset))

        def segment(n, value, cut=False):
            return dict(page=n, text=value, truncated=cut, first_line=1, start=0, warnings=[])

        if page == 1:
            return dict(segments=[segment(1, "abc"), segment(2, "abc", True)], pages=2)
        return dict(segments=[segment(2, "abcdef")], pages=2)

    monkeypatch.setattr(library, "extract", read)
    page = lib.search(g, "abc", also=["abcdef"])
    assert visits == [(1, 0), (2, 0)]
    assert page["scope_complete"] and page["results"][0]["term_counts"] == [1, 1]
    assert not g.progress


def test_literal_syntax_in_all_branches(files, grant):
    lib, g = grant
    (files / "input.txt").write_text("x [x] z+ .* ^$ aaaa")
    result = lib.search(g, "[x]", also=["z+", ".*", "^$"])
    assert result["results"][0]["term_counts"] == [1, 1, 1, 1]


def test_frequent_word_does_not_hide_late_term(files, grant):
    lib, g = grant
    (files / "log.txt").write_text("记录\n"*1000 + "验收 711 件。", encoding="utf8")
    data = lib.search(g, "记录", also=["验收"])
    result = data["results"][0]
    assert result["term_counts"] == [1000, 1]
    assert data["sample_count"] == 3 and data["match_count"] == 1001
    single, = result["other_terms"]
    assert single["term_index"] == 1 and single["line"] == 1001 and "711" in single["excerpt"]
    hidden = lib.search(g, "记录", also=["验收"], snippets=False)["results"][0]
    assert "excerpt" not in hidden["other_terms"][0]
