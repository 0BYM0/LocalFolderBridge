import threading
import time
from concurrent.futures import ThreadPoolExecutor

import library as logic
import permissions as access
import pytest
from filesystem import Denied
from permissions import Permissions, audience


def test_no_disk_lookup_before_confirmation(files, monkeypatch):
    path = str(files / "not_there")

    def forbidden(path):
        pytest.fail("filesystem was touched without local approval")

    monkeypatch.setattr(access, "validate_root", forbidden)
    p = Permissions(wait=0)
    pending = p.request(path, "a")
    assert pending["status"] == "waiting_for_local_approval"
    assert "folder_id" not in pending
    assert not p.decide("wrong", True)
    assert p.state()[0] is None
    p.decide(pending["approval_id"], False)
    with pytest.raises(Denied):
        p.request(path, "a", pending["approval_id"])


def test_prompt_refusal_while_waiting(files):
    p = Permissions(wait=2)
    with ThreadPoolExecutor(max_workers=1) as pool:
        promise = pool.submit(p.request, str(files), "a")
        for _ in range(100):
            if p.state()[1]:
                break
            time.sleep(0.01)
        ticket = p.state()[1]
        assert ticket and not promise.done()
        p.decide(ticket.request_id, False)
        with pytest.raises(Denied, match="拒绝"):
            promise.result(timeout=2)
    assert p.state()[0] is None


def test_prompt_approval_while_waiting(files):
    p = Permissions(wait=2)
    with ThreadPoolExecutor(max_workers=1) as pool:
        promise = pool.submit(p.request, str(files), "a")
        for _ in range(100):
            if p.state()[1]:
                break
            time.sleep(0.01)
        ticket = p.state()[1]
        assert ticket and not promise.done()
        assert p.decide(ticket.request_id, True)
        key = promise.result(timeout=2)["folder_id"]
    assert p.get(key, "a").root.path == str(files)


def test_polling_and_second_pending_denied(files):
    p = Permissions(wait=0)
    pending = p.request(str(files), "a")
    ident = pending["approval_id"]
    assert not p.state()[0]
    with pytest.raises(Denied):
        p.request(str(files), "b", ident)
    with pytest.raises(Denied):
        p.request(str(files), "b")
    assert p.request(str(files), "a", ident)["approval_id"] == ident
    assert p.decide(ident, True)
    ok = p.request(str(files), "a", ident)
    assert p.get(ok["folder_id"], "a")
    with pytest.raises(Denied):
        p.request(str(files), "b", ident)
    with pytest.raises(Denied):
        p.get(ok["folder_id"], "b")
    with pytest.raises(Denied):
        p.close(ok["folder_id"], "b")
    p.close(ok["folder_id"], "a")
    with pytest.raises(Denied):
        p.request(str(files), "a", ident)


def test_approval_expiration_and_retry(files):
    now = [50]
    p = Permissions(wait=0, clock=lambda: now[0])
    req = p.request(str(files), "caller")
    now[0] += 91
    assert not p.decide(req["approval_id"], True)
    assert p.state()[:3] == (None, None, None)
    p.preauthorize(str(files))
    now[0] += 301
    assert p.state()[2] is None
    assert "folder_id" not in p.request(str(files), "caller")


@pytest.mark.parametrize("mins", [15, 60, 240])
def test_grant_timeout_is_absolute(files, mins):
    now = [100]
    p = Permissions(wait=0, clock=lambda: now[0], minutes=mins)
    p.preauthorize(str(files))
    opened = p.request(str(files), "a")
    assert opened["expires_in_seconds"] == mins * 60
    now[0] += mins * 60 - 1
    assert p.get(opened["folder_id"], "a")
    now[0] += 1
    with pytest.raises(Denied):
        p.get(opened["folder_id"], "a")


def test_one_use_and_manual_switch(files):
    p = Permissions(wait=0)
    a, b = files / "甲", files / "乙"
    a.mkdir()
    b.mkdir()
    p.preauthorize(str(a))
    with pytest.raises(Denied):
        p.request(str(b), "a")
    key = p.request(str(a), "a")["folder_id"]
    ticket = p.request(str(b), "b")["approval_id"]
    assert p.get(key, "a").root.path == str(a)
    p.decide(ticket, True)
    new = p.request(str(b), "b", ticket)["folder_id"]
    assert key != new
    with pytest.raises(Denied):
        p.get(key, "a")
    assert p.get(new, "b").root.path == str(b)
    assert "folder_id" not in p.request(str(b), "a")
    p.revoke()
    assert p.state()[:3] == (None, None, None)
    with pytest.raises(Denied):
        p.get(new, "b")


def test_preauthorization_identity(files):
    f = files / "replace"
    f.mkdir()
    p = Permissions(wait=0)
    p.preauthorize(str(f))
    f.rename(files / "first")
    f.mkdir()
    with pytest.raises(Denied, match="变化"):
        p.request(str(f), "a")
    assert p.state()[0] is None


def test_preauthorization_conflict_is_not_a_pending_prompt(files, monkeypatch):
    gate = Permissions(wait=0)
    gate.preauthorize(str(files))
    other = str(files / "private")
    with monkeypatch.context() as patch:
        patch.setattr(access, "validate_root", lambda _: pytest.fail("unexpected filesystem access"))
        with pytest.raises(Denied) as mismatch:
            gate.request(other, "b")
    assert mismatch.value.code == "preauthorization_mismatch"
    assert str(files) not in str(mismatch.value) and not gate.state()[1]
    assert gate.request(str(files), "a")["status"] == "ready"
    gate.revoke()
    pending = gate.request(str(files), "a")
    with pytest.raises(Denied) as conflict:
        gate.request(other, "b")
    assert conflict.value.code == "approval_pending"
    assert str(files) not in str(conflict.value) and pending["display_code"] not in str(conflict.value)
    continued = gate.request(str(files), "a", pending["approval_id"])
    assert continued["display_code"] == pending["display_code"] and "folder_id" not in continued
    assert gate.state()[1].request_id == pending["approval_id"]


def test_preapproved_path_consumed_once_in_parallel(files):
    p = Permissions(wait=0)
    p.preauthorize(str(files))

    def attempt(i):
        try:
            return p.request(str(files), str(i))
        except Denied:
            return {}

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(attempt, range(16)))
    assert sum("folder_id" in x for x in outcomes) == 1
    p.stop()
    with pytest.raises(Denied):
        p.request(str(files), "a")
    with pytest.raises(Denied):
        p.preauthorize(str(files))


def test_revocation_discards_read_in_flight(files, grant, monkeypatch):
    lib, g = grant
    (files / "sample.txt").write_text("test")
    blocked = threading.Event()
    resume = threading.Event()
    original = logic.extract

    def delay(*a, **kw):
        val = original(*a, **kw)
        blocked.set()
        assert resume.wait(timeout=4)
        return val

    monkeypatch.setattr(logic, "extract", delay)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(lib.read, g, "sample.txt")
        assert blocked.wait(timeout=2)
        lib.gate.revoke()
        resume.set()
        with pytest.raises(Denied, match="授权已结束"):
            pending.result(timeout=2)


def test_hints_are_additional_not_authority(files):
    meta = {"openai/session": "s", "openai/subject": "a", "openai/organization": "org"}
    assert audience(None) == audience({}) == ""
    who = audience(meta)
    assert audience(dict(meta, extra=True)) == who
    p = Permissions(wait=0)
    p.preauthorize(str(files))
    key = p.request(str(files), who)["folder_id"]
    with pytest.raises(Denied):
        p.get("a made-up key", who)
    for name in meta:
        altered = {**meta, name: "changed"}
        with pytest.raises(Denied):
            p.get(key, audience(altered))
    with pytest.raises(Denied):
        p.get(key, "")
    assert p.get(key, who)
