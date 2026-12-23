"""The MCP responses, and diagnostics after delivery, not model decisions."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import endpoint
from local_status import sample
from test_linked_evidence import HEADER, KEY, OUTCOME, ROW, place, record, setup_search
from test_local_status import running
from test_request_reads import site


@pytest.mark.parametrize("numbered", [False, True])
@pytest.mark.parametrize("fields", [False, True])
def test_citable_rows_and_scope_for_default_and_requested_fields(site, numbered, fields):
    server, call, docs, _ = site
    section = docs / "shipping"
    section.mkdir()
    place(section, record(numbered, "\r\n") + "\r\n")
    place(docs, "Different receipt " + KEY)
    args = setup_search(call, docs)
    extra = dict(context_terms=["Received", "receipt"]) if fields else {}
    reply = call("search_text", **args, subfolder="shipping", pattern="*.txt", **extra)
    hit, = reply["results"]
    assert reply["scope"] == {"subfolder": "shipping", "pattern": "*.txt", "recursive": True}
    assert reply["scope_complete"] and reply["matched_files"] == reply["match_count"] == 1
    ctx = hit["context"]
    assert ctx["kind"] == ("fields" if fields else "folded")
    if fields:
        assert ctx["counts"] == [1, 1]
    assert ctx["line_coverage"] == {
        "lines": 460, "sample_line": 2, "omitted_lines": 457,
        "variation": "line_position_digits" if numbered else "identical",
    }
    match, = hit["matches"]
    assert match["excerpt"].splitlines() == [HEADER, "Check 0002 all normal" if numbered else ROW]
    row, = ctx["items"]
    assert row["text"] == OUTCOME and row["line"] == (390 if numbered else 460)
    assert "short_file" not in hit and "Verify the link" not in reply["task_hint"]
    assert "context.items" in reply["task_hint"] and "省略" in reply["note"]
    empty = call("search_text", **args, subfolder="shipping", pattern="*.md")
    assert empty["scope"]["pattern"] == "*.md" and empty["checked_files"] == 0 and not empty["results"]
    assert not server.gate.grants() and server.calls == server.gate.released


def test_no_structural_claim_when_an_amendment_is_outside_the_excerpt(site):
    _, call, docs, _ = site
    args = setup_search(call, docs)
    for changed in ("REVOKED: see ticket RW-9218.", "Check 0220 all normal", "Updated 403.0"):
        place(docs, record(True).replace("Check 0219 all normal", changed))
        for opts in ({}, {"context_terms": ["Received"]}):
            r = call("search_text", **args, **opts)
            h, = r["results"]
            assert "line_coverage" not in h.get("context", {})
            if opts:
                assert h["context"]["items"][0]["text"] == OUTCOME
            else:
                assert "context" not in h
    place(docs, record(True))
    for fields in (["0003", "receipt"], ["missing", "receipt"], ["0003", "missing", "Received"],
                   ["Check", "receipt"], ["0003"], ["missing"]):
        hit, = call("search_text", **args, context_terms=fields)["results"]
        assert "line_coverage" not in hit["context"]
        assert "0003" in hit["matches"][0]["excerpt"]
    place(docs, "blocked", "extra.bin")
    limited = call("search_text", **args)
    assert not limited["scope_complete"] and "context" not in limited["results"][0]
    assert limited["skipped_files"] == 1
    assert "scope" in limited and "coverage" in limited["task_hint"].lower()


@pytest.mark.parametrize("numbered", [False, True])
def test_absent_optional_labels_do_not_hide_verified_rows_or_mean_the_answer_is_complete(site, numbered):
    server, call, docs, _ = site
    place(docs, record(numbered))
    args = setup_search(call, docs)
    for terms, counts in [(["missing", "Received"], [0, 1]),
                          (["Received", "elsewhere", "missing"], [1, 0, 0]),
                          (["Received", "missing", KEY], [1, 0, 1])]:
        data = call("search_text", **args, context_terms=terms)
        hit, = data["results"]
        ctx = hit["context"]
        assert ctx["kind"] == "fields" and ctx["counts"] == counts
        assert ctx["line_coverage"]["omitted_lines"] == 457
        assert hit["matches"][0]["excerpt"].splitlines()[0] == HEADER
        assert [x["text"] for x in ctx["items"]] == [OUTCOME]
        assert "counts" in data["task_hint"] and "No reread" not in data["task_hint"]
        assert "0" in data["note"] and "本文件" in data["note"]
        item = latest(server)
        assert item["missing_fields"] == counts.count(0) and item["repeated_fields"] == 0
        assert "missing_fields" not in str(data) and "repeated_fields" not in str(data)
    repeated = "Check" if numbered else "Routine"
    data = call("search_text", **args, context_terms=["Received", repeated, "missing"])
    assert "line_coverage" not in data["results"][0]["context"]
    assert latest(server)["repeated_fields"] == 1 and latest(server)["missing_fields"] == 1
    place(docs, record(numbered) + "\nCANCELLED")
    data = call("search_text", **args, context_terms=["Received", "missing"])
    assert "line_coverage" not in data["results"][0]["context"]
    assert not latest(server).get("omitted_lines")


def test_in_a_wide_search_only_the_downstream_record_has_line_coverage(site):
    _, call, docs, _ = site
    place(docs, "Index for " + KEY + "\n" + "other material\n" * 80, "00-index.md")
    place(docs, record(True), "99-log.txt")
    r = call("search_text", **setup_search(call, docs))
    assert r["matched_files"] == 2
    index, log = r["results"]
    assert "context" not in index and index["path"] == "00-index.md"
    assert log["context"]["line_coverage"]["lines"] == 460
    assert "该文件" not in r["note"] and "line_coverage" in r["note"]
    assert r["scope"] == {"subfolder": ".", "pattern": "*", "recursive": True}
    assert not log["next_match"] and not r["next"]


def test_no_file_level_guarantee_on_clipped_field_or_arbitrary_document(site):
    _, call, docs, _ = site
    args = setup_search(call, docs)
    place(docs, record().replace(OUTCOME, OUTCOME + "!" * 110))
    clipped, = call("search_text", **args, context_terms=["Received"])["results"]
    assert clipped["context"]["items"][0]["clipped_end"]
    assert "line_coverage" not in clipped["context"]
    assert call("search_text", **args, snippets=False)["results"][0].get("context") is None
    place(docs, record().replace(HEADER, "Here is some text on " + KEY))
    plain, = call("search_text", **args, context_terms=["Received"])["results"]
    assert "line_coverage" not in plain["context"]
    assert "line_coverage" not in str(call("search_text", **args, also=["notfound"]))


def test_a_multiline_literal_must_not_be_hidden_by_its_own_fold(site):
    _, call, docs, _ = site
    place(docs, record())
    ref = setup_search(call, docs)["folder_id"]
    phrase = KEY + "\n" + ROW + "\nRoutine"
    for extra in ({}, {"context_terms": ["Received"]}):
        h, = call("search_text", folder_id=ref, query=phrase, **extra)["results"]
        assert phrase in h["matches"][0]["excerpt"]
        assert "line_coverage" not in h.get("context", {})


def latest(server):
    status = sample(running(server), endpoint.VERSION)
    assert status["tasks"] == 0 and status["released"] == status["executions"]
    return status["recent"][0]


def test_same_tool_can_follow_a_new_reference_or_repeat_work(site):
    server, call, docs, _ = site
    place(docs, record(True))
    place(docs, "Index " + KEY, "overview.md")
    ref = setup_search(call, docs)["folder_id"]
    call("read_file", folder_id=ref, path="overview.md")
    args = dict(folder_id=ref, query=KEY, pattern="*.txt", context_terms=["Received"])
    first = call("search_text", **args)
    a = latest(server)
    assert a["request_match"] == "new" and a["from_read"] and not a["from_context"]
    assert a["context_kind"] == "fields" and a["omitted_lines"] == 457 and a["narrowed"]
    second = call("search_text", folder_id=ref, query="FQ-9814")
    b = latest(server)
    assert b["from_context"] and not b["from_read"] and not b["narrowed"]
    assert b["request_match"] == "new" and second["matched_files"] == 1
    assert call("search_text", **args, case_sensitive=False) == first
    assert latest(server)["request_match"] == "same"
    place(docs, record(True).replace("9814", "8913"))
    changed = call("search_text", **args)
    assert "FQ-8913" in str(changed) and latest(server)["request_match"] == "changed"
    assert call("search_text", **args) == changed
    assert latest(server)["request_match"] == "same"
    call("search_text", **args, snippets=False)
    assert latest(server)["request_match"] == "new"
    state = json.dumps(sample(running(server), endpoint.VERSION), ensure_ascii=False)
    for raw in (KEY, "FQ-9814", "FQ-8913", "Received", "candidate.txt", "overview.md",
                "*.txt", ref, first["results"][0]["version"], str(docs)):
        assert raw not in state, raw
    reports = str(server.gate.reports())
    assert "overview.md" in reports
    assert all(x not in reports for x in (KEY, "FQ-9814", "FQ-8913", "Received", ref, "_progress"))
    assert "request_match" not in str(first) and "from_context" not in str(second)
    assert server.gate.revoke_root(server.gate.session_roots()[0])
    assert not server.gate.reports() and not sample(running(server), endpoint.VERSION)["recent"]


def test_read_overlap_tracks_only_identical_source_and_version_and_actual_union(site):
    server, call, docs, _ = site
    body = record(True)
    place(docs, body)
    place(docs, body, "twin.txt")
    ref = setup_search(call, docs)["folder_id"]
    opts = dict(folder_id=ref, path="candidate.txt")
    r = call("search_text", folder_id=ref, query=KEY, pattern="candidate.txt")
    assert latest(server)["context_kind"] == "folded"
    v = r["results"][0]["version"]
    start = body.index(OUTCOME)
    cut = call("read_file", **opts, version=v, offset=start, max_chars=8)
    assert cut["text"] == "Received"
    assert latest(server)["context_overlap"] == 8 and latest(server)["read_overlap"] == 0
    assert call("read_file", **opts, version=v, offset=start, max_chars=8) == cut
    assert latest(server)["read_overlap"] == 8 and latest(server)["request_match"] == "same"
    call("read_file", **opts, version=v, offset=start + 5, max_chars=10)
    assert latest(server)["read_overlap"] == 3
    call("read_file", **opts, version=v, offset=start, max_chars=len(OUTCOME))
    assert latest(server)["context_overlap"] == len(OUTCOME) and latest(server)["read_overlap"] == 15
    call("read_file", folder_id=ref, path="twin.txt", max_chars=24000)
    assert latest(server)["context_overlap"] == latest(server)["read_overlap"] == 0
    other = setup_search(call, docs)["folder_id"]
    call("read_file", folder_id=other, path="candidate.txt", max_chars=24000)
    assert latest(server)["context_overlap"] == latest(server)["read_overlap"] == 0
    place(docs, body.replace("9814", "9012"))
    assert call("read_file", **opts, version=v, offset=start)["code"] == "file_changed"
    assert "request_match" not in latest(server)
    call("read_file", **opts, max_chars=24000)
    assert latest(server)["context_overlap"] == latest(server)["read_overlap"] == 0


def test_head_and_tail_cannot_make_a_gap_look_read(site):
    server, call, docs, _ = site
    place(docs, "a" * 5000)
    ref = setup_search(call, docs)["folder_id"]
    args = dict(folder_id=ref, path="candidate.txt")
    item = call("read_file", **args, bookends=True, max_chars=800)
    # The three-character separator is part of the 800-character budget.
    assert item["omitted"] == {"start": 400, "end": 4603}
    call("read_file", **args, **item["next"])
    assert latest(server)["read_overlap"] == 0
    call("read_file", **args)
    assert latest(server)["read_overlap"] == 5000


def test_an_earlier_started_call_does_not_use_results_from_a_parallel_call(site, monkeypatch):
    server, call, docs, _ = site
    ref = setup_search(call, docs)["folder_id"]
    args = dict(folder_id=ref, path="0.txt")
    blocked = threading.Event()
    finish = threading.Event()
    real = endpoint.seal

    def interleave(text, error, **format_options):
        real(text, error, **format_options)
        if not blocked.is_set():
            blocked.set()
            assert finish.wait(8)

    monkeypatch.setattr(endpoint, "seal", interleave)
    with ThreadPoolExecutor(max_workers=1) as pool:
        later = pool.submit(call, "read_file", **args)
        try:
            assert blocked.wait(8)
            earlier = call("read_file", **args)
        finally:
            finish.set()
        assert earlier == later.result(timeout=8)
    row = latest(server)
    assert row["request_match"] == "new" and row["read_overlap"] == 0
    call("read_file", **args)
    assert latest(server)["request_match"] == "same"


def test_substituted_response_does_not_become_prior_evidence(site, monkeypatch):
    server, call, docs, _ = site
    place(docs, record())
    ref = setup_search(call, docs)["folder_id"]
    args = dict(folder_id=ref, query=KEY)
    with monkeypatch.context() as m:
        original = endpoint.response
        def replace(payload, **kw):
            answer = original(payload, **kw)
            answer.content[0].text = "{}"
            assert answer.structured_content is None
            return answer
        m.setattr(endpoint, "response", replace)
        assert call("search_text", **args) == {}
        assert latest(server)["delivery"] == "not_sent"
    call("search_text", folder_id=ref, query="FQ-9814")
    assert not latest(server)["from_context"]
    call("search_text", **args)
    assert latest(server)["request_match"] == "new"


@pytest.mark.parametrize("point", ["stage", "delivery"])
def test_diagnostics_failure_must_not_change_the_result_or_leave_a_comparison(site, monkeypatch, point):
    import delivery
    from evidence_progress import Trace
    server, call, docs, _ = site
    ref = setup_search(call, docs)["folder_id"]
    args = dict(folder_id=ref, path="0.txt")

    def broken(*a, **kw):
        raise ValueError("private diagnostic failure")

    with monkeypatch.context() as m:
        if point == "stage":
            m.setattr(delivery, "observe_call", broken)
        else:
            m.setattr(Trace, "delivered", broken)
        result = call("read_file", **args)
        assert result["text"] == "cobalt sample 0"
        row = latest(server)
        assert row["delivery"] == "sent_to_transport" and row["request_match"] == "unknown"
        assert "private diagnostic failure" not in str(row)
    assert call("read_file", **args) == result
    assert latest(server)["request_match"] == "new" and latest(server)["read_overlap"] == 0


def test_many_observations_stay_bounded_and_out_of_transport(site):
    import local_status
    server, call, docs, _ = site
    place(docs, record())
    args = setup_search(call, docs)
    assert call("search_text", **args)["matched_files"] == 1
    for n in range(101):
        result = call("search_text", folder_id=args["folder_id"], query="ABSENT-%.6d" % n)
        assert not result["results"] and "from_read" not in result
    assert len(server.gate.reports()) == 100
    call("search_text", **args)
    assert latest(server)["request_match"] == "new"
    status = sample(running(server), endpoint.VERSION)
    assert len(status["recent"]) == local_status.HISTORY
    assert len(json.dumps(status, separators=(",", ":")).encode()) + 1 < local_status.LIMIT
