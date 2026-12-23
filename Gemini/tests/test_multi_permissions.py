"""A new folder can only be added from the desktop, with explicit consent."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import permissions as access
from filesystem import Denied
from permissions import Permissions


def approve(p, root, who="owner", keep=False):
    ticket = p.request(str(root), who)["approval_id"]
    assert p.decide(ticket, True, keep_existing=keep)
    key = p.request(str(root), who, ticket)["folder_id"]
    return ticket, p.get(key, who)


def folder(files, name):
    directory = files / name
    directory.mkdir()
    return directory


def test_independent_grants_retry_and_revoke(files):
    p = Permissions(wait=0)
    a, b = folder(files, "one"), folder(files, "two")
    ticket_a, first = approve(p, a)
    ticket_b, second = approve(p, b, "other", True)
    assert p.grants() == (first, second)
    assert p.state()[0] is second
    retry = p.request(str(a), "owner", ticket_a)
    assert retry["folder_id"] == first.key and second.key not in str(retry)
    for root, actor, ticket in ((b, "owner", ticket_a), (a, "other", ticket_a), (b, "owner", ticket_b)):
        with pytest.raises(Denied):
            p.request(str(root), actor, ticket)
    with pytest.raises(Denied):
        p.close(first.key, "other")
    assert p.revoke_one(first.key)
    assert not p.revoke_one(first.key)
    with pytest.raises(Denied):
        p.check(first)
    with pytest.raises(Denied):
        p.request(str(a), "owner", ticket_a)
    assert p.get(second.key, "other") is second
    assert p.grants()[0].key not in repr(p.grants())


def test_reapproval_rotates_only_matching_root_and_does_not_extend_other(files):
    now = [100]
    p = Permissions(wait=0, clock=lambda: now[0], minutes=15)
    a, b = folder(files, "A"), folder(files, "B")
    ticket, old = approve(p, a)
    _, other = approve(p, b, keep=True)
    now[0] += 700
    _, new = approve(p, a, keep=True)
    assert new.key != old.key and p.grants() == (other, new)
    with pytest.raises(Denied):
        p.get(old.key, "owner")
    with pytest.raises(Denied):
        p.request(str(a), "owner", ticket)
    now[0] += 200
    assert p.grants() == (new,)
    assert p.get(new.key, "owner").until == 1700
    with pytest.raises(Denied):
        p.check(other)
    p.close(new.key, "owner")
    assert not p.grants()


def test_newest_expires_first_and_default_replaces_all(files):
    now = [100]
    p = Permissions(wait=0, clock=lambda: now[0], minutes=60)
    _, a = approve(p, folder(files, "a"))
    p.minutes = 15
    _, b = approve(p, folder(files, "b"), keep=True)
    now[0] += 900
    assert p.state()[0] is a
    with pytest.raises(Denied):
        p.get(b.key, "owner")
    _, c = approve(p, folder(files, "c"), keep=True)
    _, d = approve(p, folder(files, "d"))
    assert p.grants() == (d,)
    for old in (a, c):
        with pytest.raises(Denied):
            p.check(old)


def test_unrelated_close_and_stale_local_click_do_not_cancel_pending(files):
    p = Permissions(wait=0)
    _, a = approve(p, folder(files, "a"))
    _, b = approve(p, folder(files, "b"), keep=True)
    c = folder(files, "c")
    ticket = p.request(str(c), "owner")["approval_id"]
    assert p.close(b.key, "owner") == {"status": "closed"}
    assert p.state()[0] is a
    assert not p.revoke_one(b.key)
    assert p.decide(ticket, True, keep_existing=True)
    assert p.get(a.key, "owner") is a
    assert len(p.grants()) == 2


@pytest.mark.parametrize("nested_first", [True, False])
def test_overlap_rejected_before_changing_any_grant(files, nested_first):
    p = Permissions(wait=0)
    outer = folder(files, "paper")
    inner = folder(outer, "drafts")
    sibling = folder(files, "paper2")
    a, b = (inner, outer) if nested_first else (outer, inner)
    _, first = approve(p, a)
    _, second = approve(p, sibling, keep=True)
    with pytest.raises(Denied) as problem:
        p.preauthorize(str(b), keep_existing=True)
    assert problem.value.code == "overlapping_root"
    for path, who in [(b, "owner"), (a, "other")]:
        ticket = p.request(str(path), who)["approval_id"]
        with pytest.raises(Denied) as problem:
            p.decide(ticket, True, keep_existing=True)
        assert problem.value.code == "overlapping_root"
        assert str(a) not in str(problem.value)
        assert p.state()[1:3] == (None, None)
        assert p.grants() == (first, second)


def test_no_silent_eviction_at_capacity(files):
    p = Permissions(wait=0)
    roots = [folder(files, f"folder{i}") for i in range(9)]
    active = tuple(approve(p, root, keep=True)[1] for root in roots[:8])
    with pytest.raises(Denied) as full:
        p.preauthorize(str(roots[8]), keep_existing=True)
    assert full.value.code == "grant_limit"
    ticket = p.request(str(roots[8]), "owner")["approval_id"]
    with pytest.raises(Denied) as full:
        p.decide(ticket, True, keep_existing=True)
    assert full.value.code == "grant_limit"
    assert p.grants() == active and not p.state()[1]
    with pytest.raises(Denied):
        p.request(str(roots[8]), "owner", ticket)
    _, replacement = approve(p, roots[1], keep=True)
    assert len(p.grants()) == 8 and p.state()[0] is replacement
    p.revoke_one(active[-1].key)
    _, last = approve(p, roots[8], keep=True)
    assert len(p.grants()) == 8 and p.state()[0] is last


def test_preauthorization_preserves_existing_only_if_explicit(files):
    p = Permissions(wait=0)
    a, b, c = (folder(files, name) for name in "ABC")
    _, first = approve(p, a)
    p.preauthorize(str(b), keep_existing=True)
    stale = p.state()[2]
    assert p.cancel_preauthorization(stale)
    assert p.state()[2] is None
    p.preauthorize(str(b), keep_existing=True)
    assert not p.cancel_preauthorization(stale)
    with pytest.raises(Denied):
        p.preauthorize(str(c), keep_existing=True)
    assert p.get(first.key, "owner") is first
    key = p.request(str(b), "owner")["folder_id"]
    assert p.grants() == (first, p.get(key, "owner"))
    assert p.state()[2] is None
    p.preauthorize(str(c))
    assert not p.grants() and p.state()[2].path == str(c)


def test_approval_only_resumes_with_original_id_and_exact_parameters(files):
    p = Permissions(wait=0)
    a, b = folder(files, "a"), folder(files, "b")
    _, old = approve(p, a)
    pending = p.request(str(a), "owner")
    assert "folder_id" not in pending and old.key not in str(pending)
    with pytest.raises(Denied) as conflict:
        p.request(str(a), "owner")
    assert "approval_id" in str(conflict.value)
    assert pending["approval_id"] not in str(conflict.value) and old.key not in str(conflict.value)
    with pytest.raises(Denied):
        p.preauthorize(str(b), keep_existing=True)
    assert p.state()[1].request_id == pending["approval_id"]
    p.decide(pending["approval_id"], False)
    assert p.grants() == (old,)


def test_check_expiry_after_slow_preauthorization_validation(files, monkeypatch):
    now = [10.0]
    p = Permissions(wait=0, clock=lambda: now[0])
    p.preauthorize(str(files))
    validate = access.validate_root

    def slow(path):
        result = validate(path)
        now[0] += 0.1
        return result

    now[0] += 299.95
    monkeypatch.setattr(access, "validate_root", slow)
    with pytest.raises(Denied) as problem:
        p.request(str(files), "owner")
    assert problem.value.code == "preauthorization_expired"
    assert p.state()[:3] == (None, None, None)


@pytest.mark.parametrize("end", ["stop", "revoke"])
def test_revoke_all_while_waiting_clears_every_root_and_approval(files, end):
    event = threading.Event()
    p = Permissions(lambda *args: event.set(), wait=0)
    t, a = approve(p, folder(files, "a"))
    _, b = approve(p, folder(files, "b"), keep=True)
    p.wait = 5
    event.clear()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(p.request, str(folder(files, "c")), "owner")
        assert event.wait(2)
        getattr(p, end)()
        with pytest.raises(Denied):
            pending.result(timeout=2)
    assert not p.grants() and not any(p.state()[:3])
    for old in (a, b):
        with pytest.raises(Denied):
            p.check(old)
    with pytest.raises(Denied):
        p.request(a.root.path, "owner", t)


@pytest.mark.parametrize("kind", ["pending", "pre"])
def test_local_revocation_cancels_the_same_folder_renewal(files, kind, monkeypatch):
    p = Permissions(wait=0)
    a, b = folder(files, "a"), folder(files, "b")
    _, first = approve(p, a)
    _, other = approve(p, b, keep=True)
    if kind == "pending":
        ticket = p.request(str(a), "owner")["approval_id"]
    else:
        p.preauthorize(str(a), keep_existing=True)
    with monkeypatch.context() as patch:
        patch.setattr(access, "validate_root", lambda _: pytest.fail("unexpected disk lookup"))
        assert p.revoke_one(first.key)
        assert p.state()[1:3] == (None, None)
        if kind == "pending":
            assert not p.decide(ticket, True)
        assert "folder_id" not in p.request(str(a), "owner")
    assert p.grants() == (other,)


def test_local_revocation_keeps_unrelated_preauthorization(files):
    p = Permissions(wait=0)
    a, b = folder(files, "a"), folder(files, "b")
    _, first = approve(p, a)
    p.preauthorize(str(b), keep_existing=True)
    assert p.revoke_one(first.key)
    assert p.request(str(b), "owner")["folder_id"]


def test_parallel_preapproval_only_adds_one_and_keeps_the_other_root(files):
    p = Permissions(wait=0)
    a, b = folder(files, "a"), folder(files, "b")
    _, first = approve(p, a)
    p.preauthorize(str(b), keep_existing=True)

    def request(i):
        try:
            return p.request(str(b), str(i))
        except Denied:
            return {}

    with ThreadPoolExecutor(max_workers=4) as pool:
        finished = list(pool.map(request, range(12)))
    assert sum("folder_id" in reply for reply in finished) == 1
    assert len(p.grants()) == 2 and p.get(first.key, "owner") is first
    assert not p.state()[2]


def test_other_active_folder_replay_does_not_bypass_pending_approval(files):
    p = Permissions(wait=0)
    a, b, c = (folder(files, name) for name in "ABC")
    ticket, first = approve(p, a)
    approve(p, b, keep=True)
    pending = p.request(str(c), "owner")["approval_id"]
    assert p.request(str(a), "owner", ticket)["folder_id"] == first.key
    assert p.state()[1].request_id == pending
    with pytest.raises(Denied):
        p.request(str(c), "owner", ticket)
    assert p.decide(pending, True, keep_existing=True)


@pytest.mark.parametrize("reason", ["close", "revoke", "stop", "renew", "replace"])
def test_records_are_discarded_with_grants(files, reason):
    p = Permissions(wait=0)
    a = folder(files, "a")
    _, first = approve(p, a)
    _, other = approve(p, folder(files, "b"), keep=True)
    first.progress["doc.txt"] = {"summary": "read"}
    other.progress["paper.pdf"] = {"summary": "page 2"}
    if reason == "close":
        p.close(first.key, "owner")
    elif reason == "renew":
        _, new = approve(p, a, keep=True)
        assert not new.progress
    elif reason == "replace":
        p.preauthorize(str(folder(files, "c")))
    else:
        getattr(p, reason)()
    assert not first.progress
    assert bool(other.progress) == (reason in ("close", "renew"))


def test_chat_share_is_separate_from_other_ordinary_and_chat_grants(files):
    p = Permissions(wait=0)
    p.bind("owner")
    a, b, c = (folder(files, name) for name in "ABC")
    _, first = approve(p, a)
    p.share_chat(str(b), keep_existing=True)
    middle = p.chat_grant(str(b), "owner")
    p.share_chat(str(c), keep_existing=True)
    last = p.chat_grant(str(c), "owner")
    assert p.grants() == (first, middle, last)
    assert p.chat_grant(str(b), "owner") is middle
    for path, who in [(a, "owner"), (b, "other")]:
        with pytest.raises(Denied):
            p.chat_grant(str(path), who)
    _, ordinary = approve(p, b, keep=True)
    with pytest.raises(Denied):
        p.chat_grant(str(b), "owner")
    assert p.grants() == (first, last, ordinary)
    p.bind("new")
    assert not p.grants() and not any(p.state()[:3])
    with pytest.raises(Denied):
        p.chat_grant(str(c), "owner")


def test_chat_share_conflict_never_replaces_pending_or_pre_without_consent(files):
    p = Permissions(wait=0)
    p.bind("owner")
    a, b = folder(files, "a"), folder(files, "b")
    p.preauthorize(str(a))
    with pytest.raises(Denied):
        p.share_chat(str(b), keep_existing=True)
    assert p.request(str(a), "owner")["folder_id"]
    pending = p.request(str(b), "owner")["approval_id"]
    with pytest.raises(Denied):
        p.share_chat(str(b), keep_existing=True)
    assert p.decide(pending, True, keep_existing=True)
