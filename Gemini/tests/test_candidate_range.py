"""Literal field requests never silently substitute a different answer or its text."""

import pytest

from test_evidence_progress import latest
from test_linked_evidence import KEY, OUTCOME, ROW, place, record, setup_search
from test_request_reads import site


def test_search_hints_do_not_encourage_translating_field_names(site):
    _, call, docs, _ = site
    tool, = (v for v in call("tools/list") if v["name"] == "search_text")
    assert "ID alone" in tool["description"] and "project name" in tool["description"]
    field = tool["inputSchema"]["properties"]["context_terms"]
    assert "source" in field["description"] and "translate" in field["description"]
    path = setup_search(call, docs)["folder_id"]
    hint = call("read_file", folder_id=path, path="1.txt")["task_hint"]
    assert "ID alone" in hint and "include_short_file" in hint and "context_terms" in hint


@pytest.mark.parametrize("numbered", [False, True])
@pytest.mark.parametrize("localized", [False, True])
def test_zero_label_counts_return_a_location_only_then_exact_versioned_text(site, numbered, localized):
    server, call, docs, _ = site
    source = record(numbered)
    line = OUTCOME
    labels = ["签收件数", "确认单", "代码"]
    if localized:
        line = "本次完成 23 件，签收号 RZ-7045。"
        source = source.replace(OUTCOME, line).replace("Shipment:", "交接号")
        source = source.replace(ROW, "🟩 例行检查记录。").replace("all normal", "记录良好 ✅")
        labels = ["received", "receipt", "quantity"]
    place(docs, source.replace("\n", "\r\n") + "\r\n")
    args = setup_search(call, docs)
    reply = call("search_text", **args, context_terms=labels)
    hit, = reply["results"]
    ctx = hit["context"]
    assert reply["match_count"] == reply["matched_files"] == hit["match_count"] == 1
    assert ctx["kind"] == "fields" and ctx["counts"] == [0, 0, 0] and not ctx["items"]
    assert "line_coverage" not in ctx and line not in str(reply)
    assert source.startswith(hit["matches"][0]["excerpt"])
    assert "candidate_range" in reply["task_hint"] and "version" in reply["task_hint"]
    assert "未返回" in reply["note"] and "命中" in reply["note"]
    pos = ctx["candidate_range"]
    assert pos == dict(line=390 if numbered else 460, offset=source.index(line), max_chars=len(line))
    state = latest(server)
    assert state["missing_fields"] == 3 and not state.get("context_parts") and not state.get("omitted_lines")
    assert "candidate_range" not in state and hit["path"] not in str(state)
    read = dict(folder_id=args["folder_id"], path=hit["path"], offset=pos["offset"], max_chars=pos["max_chars"])
    assert call("read_file", **read)["code"] == "file_changed"
    assert call("read_file", **read, version=hit["version"])["text"] == line
    place(docs, source.replace(line, "Do not mix versions"))
    assert call("read_file", **read, version=hit["version"])["code"] == "file_changed"
    assert not server.gate.grants() and server.calls == server.gate.released


def test_range_is_not_access_after_revocation(site):
    server, call, docs, _ = site
    place(docs, record())
    args = setup_search(call, docs)
    hit, = call("search_text", **args, context_terms=["unknown"])["results"]
    pos = hit["context"]["candidate_range"]
    gate = server.gate
    assert gate.revoke_root(gate.session_roots()[0])
    result = call("read_file", folder_id=args["folder_id"], path=hit["path"], version=hit["version"],
                  offset=pos["offset"], max_chars=pos["max_chars"])
    assert result.get("code") and OUTCOME not in str(result) and not gate.grants()


def test_unselected_or_ambiguous_text_never_becomes_a_candidate(site):
    _, call, docs, _ = site
    args = setup_search(call, docs)

    def no_range(**kwargs):
        result = call("search_text", **args, **kwargs)
        assert "code" not in result and "candidate_range" not in str(result)
        return result

    absent = dict(context_terms=["missing"])
    for source in (record() + "\nCorrected", record().replace("Shipment:", "memo about"),
                   record().replace(OUTCOME, "Token: AB-0928."), record().replace(ROW, "two", 1),
                   record().replace(OUTCOME, ROW), record().replace(OUTCOME, KEY)):
        place(docs, source)
        assert OUTCOME not in str(no_range(**absent))
    place(docs, record())
    for options in (dict(snippets=False), dict(also=["alternative"])):
        assert OUTCOME not in str(no_range(**absent, **options))
    for labels in ([KEY, "missing"], ["Received"], ["Routine", "missing"]):
        no_range(context_terms=labels)
    place(docs, record(True), "other.txt")
    assert no_range(**absent)["matched_files"] == 2
    assert no_range(**absent, limit=1)["next"]
    place(docs, "unrelated", "other.txt")
    place(docs, "opaque", "ignored.bin")
    assert not no_range(**absent)["scope_complete"]
