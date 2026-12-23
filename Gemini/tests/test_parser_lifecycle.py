"""Regressions for bounded document parsing and versioned search resumption."""
import multiprocessing as mp
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import documents
import library
from filesystem import Denied
from test_document_windows import pages
from test_chat_access import live
from test_request_reads import site


@pytest.fixture
def pdf_bytes(files):
    documents.shutdown_workers()
    p = files / "tiny.pdf"
    pages(p, ["Visible content"])
    try:
        yield p.read_bytes()
    finally:
        documents.shutdown_workers()


def wait_until(predicate, timeout=3):
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        time.sleep(.02)
    assert predicate()


def in_pool():
    with documents._POOL_LOCK:
        return [h.proc.pid for h in documents._POOL]


def gone(pid):
    return pid not in {c.pid for c in mp.active_children()}


def test_idle_expires_without_next_acquire(pdf_bytes, monkeypatch):
    documents.extract("pdf", pdf_bytes)
    pid, = in_pool()
    monkeypatch.setattr(documents, "WORKER_IDLE_SECONDS", .35)
    # Start a new generation with the shortened deadline.
    documents.shutdown_workers()
    assert gone(pid)
    documents.extract("pdf", pdf_bytes)
    pid, = in_pool()
    wait_until(lambda: not in_pool() and gone(pid))


def test_shutdown_during_checkout_cannot_resurrect_worker(pdf_bytes, monkeypatch):
    entered, proceed = threading.Event(), threading.Event()
    old_pids = []
    release = documents._release_worker

    def paused(worker, *, reusable):
        if not entered.is_set():
            old_pids.append(worker.proc.pid)
            entered.set()
            assert proceed.wait(8)
        release(worker, reusable=reusable)

    monkeypatch.setattr(documents, "_release_worker", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(documents.extract, "pdf", pdf_bytes)
        try:
            assert entered.wait(10)
            documents.shutdown_workers()
            assert not in_pool()
            documents.extract("pdf", pdf_bytes)
            new_pid, = in_pool()
        finally:
            proceed.set()
        assert pending.result(timeout=8)["pages"] == 1
    assert in_pool() == [new_pid]
    assert gone(old_pids[0])


def test_immediately_ready_response_still_checks_permission(pdf_bytes, monkeypatch):
    documents.extract("pdf", pdf_bytes)
    handle = documents._POOL[0]
    pid = handle.proc.pid
    revoked = threading.Event()
    poll = handle.res_rx.poll

    def ready(timeout):
        result = poll(timeout)
        if result:
            revoked.set()
        return result

    def alive():
        if revoked.is_set():
            raise Denied("expired", "simulated revoke on completion")

    monkeypatch.setattr(handle.res_rx, "poll", ready)
    with pytest.raises(Denied) as exc:
        documents.extract("pdf", pdf_bytes, alive=alive)
    assert exc.value.code == "expired" and not in_pool() and gone(pid)


def test_expired_parse_budget_does_not_return_or_reuse(pdf_bytes):
    documents.extract("pdf", pdf_bytes)
    pid, = in_pool()
    with pytest.raises(Denied) as exc:
        documents.extract("pdf", pdf_bytes, seconds=0)
    assert exc.value.code == "parse_timeout"
    assert not in_pool() and gone(pid)


def synthetic_delay(monkeypatch, *, permanent=False):
    original = library.extract
    attempts = []

    def extract(kind, raw, page, **kw):
        attempts.append(raw)
        if raw.endswith(b" 1") and (permanent or attempts.count(raw) == 1):
            raise Denied("parse_timeout", "synthetic timeout")
        return original(kind, raw, page, **kw)

    monkeypatch.setattr(library, "extract", extract)
    return attempts


@pytest.mark.parametrize("permanent", [False, True])
def test_timeout_returns_versioned_next_and_progresses_over_http(site, monkeypatch, permanent):
    server, call, docs, other = site
    folder = call("read_shared_folder", path=str(docs))["folder_id"]
    attempts = synthetic_delay(monkeypatch, permanent=permanent)
    first = call("search_text", folder_id=folder, query="cobalt")
    assert [r["path"] for r in first["results"]] == ["0.txt"]
    assert (first["checked_files"], first["skipped_files"], first["partial_files"]) == (1, 0, 0)
    assert not first["scope_complete"]
    nxt = first["next"]
    assert nxt["version"] and nxt["snapshot"] and nxt["start_file"] == 1
    assert nxt["start_page"] == 1 and nxt["start_offset"] == 0 and not nxt["only_file"]
    assert call("search_text", folder_id=folder, query="changed", **nxt)["code"] == "listing_changed"
    second = call("search_text", folder_id=folder, query="cobalt", **nxt)
    expected = ["2.txt", "3.txt"] if permanent else ["1.txt", "2.txt", "3.txt"]
    assert [r["path"] for r in second["results"]] == expected
    assert second["next"] is None and not second["scope_complete"]
    assert second["checked_files"] == len(expected)
    assert second["skipped"] == ([{"path": "1.txt", "reason": "parse_timeout"}] if permanent else [])
    assert [a[-1:] for a in attempts] == [b"0", b"1", b"1", b"2", b"3"]


def test_deferred_file_change_invalidates_next(site, monkeypatch):
    _, call, docs, _ = site
    folder = call("read_shared_folder", path=str(docs))["folder_id"]
    synthetic_delay(monkeypatch)
    nxt = call("search_text", folder_id=folder, query="cobalt")["next"]
    assert nxt and nxt["version"]
    (docs / "1.txt").write_text("cobalt replacement", encoding="utf8")
    reply = call("search_text", folder_id=folder, query="cobalt", **nxt)
    assert reply["code"] in {"listing_changed", "file_changed"}


def test_only_file_timeout_never_moves_to_neighbor(files, grant, monkeypatch):
    lib, g = grant
    (files / "a.txt").write_text("cobalt " * 8 + " 1")
    (files / "b.txt").write_text("cobalt neighbor")
    cursor = lib.search(g, "cobalt")["results"][0]["next_match"]
    assert cursor["only_file"]
    attempts = synthetic_delay(monkeypatch, permanent=True)
    reply = lib.search(g, "cobalt", **cursor)
    assert len(attempts) == 1 and not reply["results"] and not reply["next"]
    assert reply["skipped"] == [{"path": "a.txt", "reason": "parse_timeout"}]


def test_single_idle_deadline_does_not_retire_borrowed_worker(pdf_bytes, monkeypatch):
    monkeypatch.setattr(documents, "WORKER_IDLE_SECONDS", .8)
    latch = threading.Barrier(2, timeout=6)
    release = documents._release_worker

    def synchronize(worker, *, reusable):
        latch.wait()
        release(worker, reusable=reusable)

    with monkeypatch.context() as m:
        m.setattr(documents, "_release_worker", synchronize)
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(documents.extract, "pdf", pdf_bytes) for _ in range(2)]
            assert all(task.result(timeout=12)["pages"] == 1 for task in tasks)
    both = in_pool()
    assert len(set(both)) == 2
    # Hold one borrowed worker across the original deadline of both.
    active = []
    def after_deadline(worker, *, reusable):
        active.append(worker.proc.pid)
        wait_until(lambda: not in_pool() and gone(both[0]))
        release(worker, reusable=reusable)
    monkeypatch.setattr(documents, "_release_worker", after_deadline)
    documents.extract("pdf", pdf_bytes)
    assert in_pool() == active == [both[1]]
    wait_until(lambda: not in_pool() and gone(active[0]))


def test_revoked_after_checkout_kills_borrowed_worker(pdf_bytes, monkeypatch):
    documents.extract("pdf", pdf_bytes)
    pid, = in_pool()
    borrowed = threading.Event()
    acquire = documents._acquire_worker

    def capture(*args):
        worker = acquire(*args)
        borrowed.set()
        return worker

    def alive():
        if borrowed.is_set():
            raise Denied("expired", "test revoke")

    monkeypatch.setattr(documents, "_acquire_worker", capture)
    with pytest.raises(Denied) as exc:
        documents.extract("pdf", pdf_bytes, alive=alive)
    assert exc.value.code == "expired" and not in_pool() and gone(pid)


def test_cancelled_timer_cannot_touch_new_generation(pdf_bytes):
    documents.extract("pdf", pdf_bytes)
    old = documents._IDLE_TIMER
    documents.shutdown_workers()
    documents.extract("pdf", pdf_bytes)
    new = documents._IDLE_TIMER
    pid, = in_pool()
    assert new is not old and new is not None
    # A callback can already be scheduled at the instant cancel() runs.
    old.function()
    assert documents._IDLE_TIMER is new and in_pool() == [pid]


@pytest.mark.parametrize("batch", [False, True])
def test_worker_start_denied_keeps_other_results_and_recovers(site, monkeypatch, batch):
    _, call, docs, _ = site
    name = "0z.pdf"
    pages(docs / name, ["cobalt recovered"])
    documents.shutdown_workers()

    def blocked(_proc):
        raise OSError("Windows denied process creation")

    try:
        with monkeypatch.context() as denied:
            denied.setattr(mp.get_context("spawn").Process, "start", blocked)
            if batch:
                result = call("read_shared_folder", path=str(docs), files=["0.txt", name, "1.txt"])
                assert [r["path"] for r in result.get("documents", [])] == ["0.txt", "1.txt"], result
                assert result["failed"] == [{"path": name, "reason": "unreadable"}]
            else:
                folder = call("read_shared_folder", path=str(docs))["folder_id"]
                result = call("search_text", folder_id=folder, query="cobalt")
                assert [r["path"] for r in result.get("results", [])] == [
                    "0.txt", "1.txt", "2.txt", "3.txt"
                ], result
                assert result["checked_files"] == 4 and not result["scope_complete"]
                assert [(f["path"], f["reason"]) for f in result["skipped"]] == [(name, "unreadable")]
        assert not in_pool()
        recovered = documents.extract("pdf", (docs / name).read_bytes())
        assert "cobalt recovered" in recovered["segments"][0]["text"]
    finally:
        documents.shutdown_workers()


def test_four_selected_long_texts_respect_budget_and_revocation(site):
    server, call, docs, _ = site
    names = ["0.txt", "1.txt", "2.txt", "3.txt"]
    for i, name in enumerate(names):
        (docs / name).write_text(str(i) * 9500, encoding="utf8")
    reply = call("read_shared_folder", path=str(docs), files=names)
    selected, ref = reply["documents"], reply["folder_id"]
    assert [d["path"] for d in selected] == names and not reply["failed"]
    assert [d["returned_chars"] for d in selected] == [8000, 8000, 8000, 8000]
    assert [d["text"] for d in selected] == [str(i) * 8000 for i in range(4)]
    assert call("read_file", folder_id=ref, path="0.txt", **selected[0]["next"])["text"] == "0" * 1500
    assert server.gate.revoke_root(server.gate.session_roots()[0])
    for doc in selected:
        response = call("read_file", folder_id=ref, path=doc["path"], **doc["next"])
        assert response["code"] == "stale_reference" and "text" not in response


def test_broken_idle_pipe_failing_replacement_closes_owner_once(pdf_bytes, monkeypatch):
    documents.extract("pdf", pdf_bytes)
    handle = documents._POOL[0]
    pid = handle.proc.pid
    closed = []
    close = handle.close

    def counted(**kw):
        closed.append(True)
        close(**kw)

    def broken(*args):
        raise BrokenPipeError("simulated")

    monkeypatch.setattr(handle, "close", counted)
    monkeypatch.setattr(handle.req_tx, "send_bytes", broken)
    monkeypatch.setattr(documents, "_WorkerHandle", broken)
    with pytest.raises(Denied) as exc:
        documents.extract("pdf", pdf_bytes)
    assert exc.value.code == "unreadable"
    assert closed == [True] and not in_pool() and gone(pid)


def test_nonzero_batch_start_defers_later_file_once(site, monkeypatch):
    _, call, docs, _ = site
    folder = call("read_shared_folder", path=str(docs))["folder_id"]
    cursor = call("search_text", folder_id=folder, query="cobalt", limit=1)["next"]
    assert cursor["start_file"] == 1
    original = library.extract
    def delayed(kind, raw, page, **kw):
        if raw.endswith(b" 2"):
            raise Denied("parse_timeout", "test")
        return original(kind, raw, page, **kw)
    monkeypatch.setattr(library, "extract", delayed)
    later = call("search_text", folder_id=folder, query="cobalt", **cursor)
    assert later["next"]["start_file"] == 2 and later["checked_files"] == 1
    last = call("search_text", folder_id=folder, query="cobalt", **later["next"])
    assert last["skipped_files"] == 1 and last["next"] is None
    assert [x["path"] for x in last["results"]] == ["3.txt"]


def test_timer_start_failure_returns_result_without_leaking(pdf_bytes, monkeypatch):
    def fail(timer):
        raise RuntimeError("no threads available")
    monkeypatch.setattr(threading.Timer, "start", fail)
    assert documents.extract("pdf", pdf_bytes)["pages"] == 1
    assert not in_pool() and documents._IDLE_TIMER is None


def test_timer_rearm_failure_disposes_stale_and_remaining(monkeypatch):
    documents.shutdown_workers()
    closed = []

    class Item:
        def __init__(self, due):
            self.last_used = time.monotonic() - (90 if due else 0)
            self.due = due

        def healthy(self, now):
            return not self.due

        def close(self):
            closed.append(self.due)

    def fail(timer):
        raise RuntimeError("simulated thread quota")

    monkeypatch.setattr(threading.Timer, "start", fail)
    monkeypatch.setattr(documents, "_POOL", [Item(True), Item(False)])
    monkeypatch.setattr(documents, "_IDLE_TIMER", threading.current_thread())
    documents._expire_idle()
    assert not documents._POOL and documents._IDLE_TIMER is None
    assert sorted(closed) == [False, True]


def test_second_timeout_exhausts_budget_next_is_next_file(files, grant, monkeypatch):
    from types import SimpleNamespace
    lib, g = grant
    for name in ("a", "b", "c"):
        (files / (name + ".txt")).write_text("match " + name)
    original = library.extract
    clock = [10.]
    monkeypatch.setattr(library, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    attempts = []

    def slow(kind, raw, page, **kw):
        attempts.append(raw[-1:])
        if raw.endswith(b"b"):
            clock[0] += 10
            raise Denied("parse_timeout", "test")
        return original(kind, raw, page, **kw)

    monkeypatch.setattr(library, "extract", slow)
    first = lib.search(g, "match")
    assert first["next"]["start_file"] == 1 and first["next"]["version"]
    middle = lib.search(g, "match", **first["next"])
    assert middle["skipped"] == [{"path": "b.txt", "reason": "parse_timeout"}]
    assert middle["checked_files"] == 0 and not middle["scope_complete"]
    assert middle["next"]["start_file"] == 2 and not middle["next"]["version"]
    last = lib.search(g, "match", **middle["next"])
    assert not last["next"] and [r["path"] for r in last["results"]] == ["c.txt"]
    assert attempts == [b"a", b"b", b"b", b"c"]


def test_one_shot_batch_keeps_skips_and_later_hits(live, files, monkeypatch):
    server, _, call, events = live
    for i in range(3):
        (files / f"{i}.txt").write_text(f"cobalt sample {i}")
    synthetic_delay(monkeypatch, permanent=True)
    arrived = threading.Event()
    server.gate.emit = lambda *a: (events.append(a), arrived.set())
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(call, "read_batch", request_id="timeout-001",
                              folders=[str(files)], steps=[dict(folder=1, query="cobalt")])
        assert arrived.wait(3)
        ticket = server.gate.state()[1]
        assert server.gate.decide(ticket.request_id, True)
        result = pending.result(timeout=8)
    assert result["closed"] and not server.gate.grants()
    row, = result["results"]
    assert row["skipped"] == [{"path": "1.txt", "reason": "parse_timeout"}]
    assert [x["path"] for x in row["results"]] == ["0.txt", "2.txt"]
    assert row["next"] is None and not row["scope_complete"]


def test_changed_prefix_invalidates_deferred_file(site, monkeypatch):
    _, call, docs, _ = site
    folder = call("read_shared_folder", path=str(docs))["folder_id"]
    synthetic_delay(monkeypatch)
    nxt = call("search_text", folder_id=folder, query="cobalt")["next"]
    (docs / "0.txt").write_text("altered prefix")
    reply = call("search_text", folder_id=folder, query="cobalt", **nxt)
    assert reply["code"] == "listing_changed"
