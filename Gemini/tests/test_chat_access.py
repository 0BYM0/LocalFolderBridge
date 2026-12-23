"""Chat tools must never turn a probe, path or old approval into new consent."""

import contextlib
import re

import pytest

import permissions
from endpoint import VERSION, LocalServer
from filesystem import Denied
from permissions import Permissions
from selfcheck import ORIGIN, pair_test, rpc


@pytest.fixture
def live():
    events = []
    with contextlib.ExitStack() as stack:
        server = LocalServer(emit=lambda *args: events.append(args)).start()
        stack.callback(server.stop)
        server.app.activate(ORIGIN)
        token = pair_test(server)[0]["access_token"]

        def call(name, **args):
            return rpc(server, token, "tools/call", {"name": name, "arguments": args})[
                "structuredContent"
            ]

        yield server, token, call, events


def test_schema_and_wire_attempts(live):
    s, token, call, log = live
    defs = {t["name"]: t for t in rpc(s, token, "tools/list", {})["tools"]}
    assert set(defs) == {
        "check_connection", "read_shared_folder", "read_batch", "open_folder", "close_folder",
        "list_files", "read_file", "read_image", "search_text",
    }
    assert not defs["check_connection"]["inputSchema"]["properties"]
    for name, schema in defs.items():
        assert schema["annotations"]["readOnlyHint"] is (name not in {"open_folder", "close_folder", "read_batch"})
        assert schema["inputSchema"]["additionalProperties"] is False
    assert (s.lists, s.attempts, s.calls) == (1, 0, 0)
    assert call("check_connection", unwanted=True)["code"] == "invalid_input"
    assert (s.lists, s.attempts, s.calls) == (1, 1, 0)
    receipts = []
    for _ in range(2):
        answer = call("check_connection")
        assert set(answer) == {"version", "receipt"}
        assert answer["version"] == VERSION
        assert re.fullmatch(r"LF-[0-9A-F]{12}", answer["receipt"])
        assert any(answer["receipt"] in e for e in log)
        receipts.append(answer["receipt"])
    assert receipts[0] != receipts[1]
    assert (s.requests, s.lists, s.attempts, s.calls) == (4, 1, 3, 2)
    assert not any(s.gate.state()[:3])


def test_probe_has_no_side_effects_or_paths(live, files, monkeypatch):
    s, _, call, _ = live
    s.gate.preauthorize(str(files))
    before = s.gate.state()
    monkeypatch.setattr(permissions, "validate_root", lambda _: pytest.fail("unexpected disk lookup"))
    value = call("check_connection")
    assert "receipt" in value and str(files) not in str(value)
    rejected = call("read_shared_folder", path=str(files))
    assert rejected["code"] == "not_shared" and str(files) not in str(rejected)
    assert s.gate.state() == before


def test_desktop_chat_scope_is_not_an_existing_or_pending_grant(files):
    gate = Permissions(wait=0)
    path = str(files)
    gate.bind("owner")
    gate.preauthorize(path)
    with pytest.raises(Denied):
        gate.chat_grant(path, "owner")
    ordinary = gate.request(path, "owner")
    with pytest.raises(Denied):
        gate.chat_grant(path, "owner")
    assert gate.get(ordinary["folder_id"], "owner")
    gate.revoke()
    pending = gate.request(path, "owner")
    with pytest.raises(Denied):
        gate.chat_grant(path, "owner")
    assert gate.state()[1].request_id == pending["approval_id"]


@pytest.mark.parametrize("action", ["expire", "rebind", "stop", "revoke", "close", "switch"])
def test_short_lived_chat_grant_cannot_be_extended_or_reused(files, action):
    path = str(files)
    now = [100]
    gate = Permissions(wait=0, clock=lambda: now[0])
    gate.bind(None)
    with pytest.raises(Denied):
        gate.share_chat(path)
    gate.bind("owner")
    gate.share_chat(path)
    with pytest.raises(Denied):
        gate.chat_grant(path, "other")
    with pytest.raises(Denied):
        gate.chat_grant(str(files / "no"), "owner")
    grant = gate.chat_grant(files.as_posix(), "owner")
    assert grant.until == 100 + 900 and gate.minutes == 60
    now[0] += 899
    assert gate.chat_grant(path, "owner") is grant
    if action == "expire":
        now[0] += 1
    elif action == "rebind":
        gate.bind("other")
    elif action == "close":
        gate.close(grant.key, "owner")
    elif action == "switch":
        gate.preauthorize(path)
    else:
        getattr(gate, action)()
    with pytest.raises(Denied):
        gate.chat_grant(path, "owner")
    with pytest.raises(Denied):
        gate.get(grant.key, "owner")


def test_single_read_uses_approved_root_and_existing_limits(files, live):
    s, _, call, events = live
    (files / "数据").mkdir()
    (files / "数据" / "表.csv").write_text("代号,值\nA,36", encoding="utf-8")
    (files / "说明.md").write_text("开头" * 5000, encoding="utf-8")
    (files / ".env").write_text("blocked", encoding="utf-8")
    path = str(files)
    s.gate.share_chat(path)
    before = s.gate.state()
    listing = call("read_shared_folder", path=path)
    assert {e["path"] for e in listing["entries"]} == {"数据", "数据/表.csv", "说明.md"}
    assert "text" not in listing and "documents" not in listing
    docs = call("read_shared_folder", path=path, files=["说明.md", "数据/表.csv"])
    assert "entries" not in docs and "blocked" not in str(docs)
    assert docs["documents"][0]["next_offset"] and "36" in docs["documents"][1]["text"]
    assert docs["folder_id"] == listing["folder_id"] == before[0].key
    assert call("read_file", folder_id=docs["folder_id"], path="说明.md", offset=9500)["text"]
    assert s.gate.state() == before
    assert call("read_shared_folder", path=path, files=["说明.md", ".env"]).get("error")
    assert call("read_shared_folder", path=path, files=["../data.csv"]).get("error")
    assert call("read_shared_folder", path=path, files=["说明.md"] * 5)["code"] == "invalid_input"
    assert call("read_shared_folder", path=path, files="说明.md")["code"] == "invalid_input"
    assert call("read_shared_folder", path=path + "/数据")["code"] == "not_shared"
    assert s.gate.state() == before
    s.gate.revoke()
    assert call("read_shared_folder", path=path)["code"] == "not_shared"
    assert call("read_file", folder_id=docs["folder_id"], path="说明.md")["code"] == "expired"
    assert all(before[0].key not in str(event) for event in events)


def test_shared_retains_readable_files_after_unsupported_type(files, live):
    s, _, call, _ = live
    (files / "data.txt").write_text("useful")
    (files / "old.doc").write_text("unreadable")
    s.gate.share_chat(str(files))
    r = call("read_shared_folder", path=str(files), files=["data.txt", "old.doc"])
    assert r["documents"][0]["text"] == "useful"
    assert r["failed"] == [{"path": "old.doc", "reason": "unsupported"}]


def test_revoke_before_a_result_suppresses_the_whole_batch(live, files, monkeypatch):
    import library

    s, _, call, _ = live
    s.gate.share_chat(str(files))

    def cancel(*args, **kwargs):
        s.gate.revoke()
        return {"text": "provisional"}

    monkeypatch.setattr(library.Library, "read", cancel)
    result = call("read_shared_folder", path=str(files), files=["a.md", "b.md"])
    assert result["code"] == "expired"
    assert "provisional" not in str(result)


def test_batch_wire(live, files):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    s, _, call, events = live
    a, b = files/"A", files/"B"
    a.mkdir()
    b.mkdir()
    (a/"journal.txt").write_text("x"*36000 + "WAVE")
    (b/"raw.bin").write_text("BAYFIELD")
    (b/"control.csv").write_text("BAYFIELD")
    args = dict(request_id="unique-001", folders=[str(a),str(b)],
                steps=[dict(folder=2,query="BAYFIELD"),dict(folder=2,path="control.csv"),
                       dict(folder=1,path="journal.txt",offset=36000),dict(folder=1,path="missing.txt")])
    arrived = threading.Event()
    s.gate.emit = lambda *a: (events.append(a), arrived.set())
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(call, "read_batch", **args)
        assert arrived.wait(3), future.result() if future.done() else "no ticket"
        ticket = s.gate.state()[1]
        assert ticket.batch == (str(a),str(b))
        assert s.gate.decide(ticket.request_id, True)
        reply = future.result()
    assert reply["closed"] and reply["closed_count"] == 2
    search, csv, journal, missing = reply["results"]
    assert search["skipped_files"] == 1 and "unsupported" in str(search["skipped"])
    assert "BAYFIELD" in csv["text"] and journal["text"] == "WAVE"
    assert missing["error"] and "folder_id" not in str(reply)
    assert call("read_batch", **args)["code"] == "duplicate"
    assert not s.gate.grants() and not s.gate.state()[1]


def test_duplicate_open_reuses_no_secret(live, files):
    s, _, call, _ = live
    s.gate.preauthorize(str(files))
    key = call("open_folder",path=str(files))["folder_id"]
    old = s.gate.grants()[0]
    reply = call("open_folder",path=str(files))
    assert reply["code"] == "reuse_required" and key not in str(reply)
    assert s.gate.grants()[0] is old and not s.gate.state()[1]


def test_invalid_batch_does_not_prompt(live, files):
    s, _, call, _ = live
    s.gate.wait = 0
    for step in [dict(folder=1,path="bad",extra=True), dict(folder=2,path="a"),
                 dict(folder=1,query="x",path="a"), dict(folder=1,path="../bad"),
                 dict(folder=1,path="a",ocr="false")]:
        reply = call("read_batch", request_id="attempt", folders=[str(files)],steps=[step])
        assert reply.get("code") not in (None,"approval_timeout","internal_error")
    assert not s.gate.state()[1] and not s.gate._recent


def test_directory_discovery_wire(live, files):
    server, _, call, events = live
    gate = server.gate
    gate.wait = 0
    now = [10.]
    gate.clock = lambda: now[0]
    (files/"key.txt").write_text("delta")
    pending = call("open_folder", path=str(files))
    token = pending["approval_id"]
    assert gate.decide(token, True, task=True)
    ready = call("open_folder", path=str(files), approval_id=token)
    key = ready["folder_id"]
    assert ready["task"] and "list_files" in ready["next"]
    assert ready["expires_in_seconds"] == 120
    now[0] += 100
    ls = call("list_files", folder_id=key)
    assert ls["entries"][0]["path"] == "key.txt"
    assert "close_folder" in ls["task_hint"] and "Skip unrelated" in ls["task_hint"]
    now[0] += 100
    assert call("read_file", folder_id=key, path="key.txt")["text"] == "delta"
    assert gate.grants()[0].deadline == 330
    now[0] += 50
    assert call("read_file", folder_id=key, path="absent.txt").get("code")
    assert gate.grants()[0].deadline == 330
    assert call("close_folder", folder_id=key)["status"] == "closed"
    assert not gate.grants()
    assert call("open_folder", path=str(files), approval_id=token)["code"] == "approval_ended"
    assert call("list_files", folder_id=key)["code"] == "expired"
    assert sum(e[0] == "请求本机确认" for e in events) == 1
