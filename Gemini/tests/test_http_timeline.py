"""Only local test credentials. No machine paths or request text in telemetry."""
import asyncio
import json
import time

import pytest

import endpoint
import selfcheck
import latency
import local_status
from test_local_status import running
from test_request_reads import site


def test_entry_order_overlap_and_copy():
    us = 0
    log = latency.HttpTimeline(clock=lambda: us * 1000, wall=lambda: 1712345678999123456)
    us = 100
    first = log.begin("mcp")
    us = 200
    second = log.begin("mcp")
    log.enter(second, "tools/call", "read_file")
    us = 203
    log.sent(second, 200, 0, False)
    us = 210
    log.sent(second, None, 50, True)
    us = 215
    log.end(second)
    us = 224
    during = log.sample()
    assert during["active"] == 1 and during["total"] == 2
    a, b = during["events"]
    assert a["seq"] == 1 and a["at_ms"] == 1712345678999 and a["offset_us"] == 100
    assert not a["done"] and a["elapsed_us"] == 124 and a["enter_us"] is None
    assert b["seq"] == 2 and b["tool"] == "read_file" and b["enter_us"] == 0
    assert b["status"] == 200 and b["headers_us"] == 3 and b["sent_us"] == 10
    assert b["elapsed_us"] == 15 and b["out_bytes"] == 50 and b["done"]
    b["tool"] = "forged"
    us = 305
    log.enter(first, "tools/call", ["secret"])
    log.sent(first, None, 1, False)
    log.end(first)
    snap = log.sample()
    assert snap["active"] == 0 and a["elapsed_us"] == 124
    assert snap["events"][0]["tool"] == "other" and snap["events"][0]["sent_us"] is None
    assert snap["events"][1]["tool"] == "read_file"
    assert snap["events"][0]["enter_us"] == 205
    assert "secret" not in str(snap)


def test_ring_does_not_let_health_checks_erase_calls_or_break_pipe():
    server = endpoint.LocalServer()
    log = server.http
    for _ in range(200):
        one = log.begin("mcp")
        log.enter(one, "tools/call", "read_shared_folder")
        log.sent(one, 200, 0, False)
        log.sent(one, None, 1234567, True)
        log.end(one)
    for _ in range(200):
        one = log.begin("metadata")
        log.end(one)
    hidden = log.begin("secret-not-an-endpoint")
    log.enter(hidden, {"secret": 1}, "other-private-string")
    log.end(hidden)
    s = local_status.sample(running(server), endpoint.VERSION)
    log_data = s["http"]
    assert log_data["total"] == 401 and log_data["active"] == 0
    assert 16 <= len(log_data["events"]) <= 52
    assert any(r["seq"] == 200 for r in log_data["events"])
    assert log_data["events"][-1]["method"] == "other"
    assert "secret" not in str(s) and "private" not in str(s)
    assert len(json.dumps(s, ensure_ascii=True).encode()) + 10000 < local_status.LIMIT
    assert not endpoint.LocalServer().http.sample()["events"]


def test_rejection_success_delivery_and_reset(site):
    server, call, docs, _ = site
    ui = running(server)
    before = local_status.sample(ui, endpoint.VERSION)["http"]["total"]
    assert selfcheck.request(server, "POST", "/mcp", {})[0] == 401
    assert selfcheck.request(server, "GET", "/mcp")[0] == 405
    assert selfcheck.request(server, "GET", "/private-unknown")[0] == 404
    call("tools/list")
    listing = call("read_shared_folder", path=str(docs))
    assert "http" not in listing
    call("search_text", folder_id=listing["folder_id"], query="this-must-not-appear")
    deadline = time.monotonic() + 2
    while server.http.sample()["active"] and time.monotonic() < deadline:
        time.sleep(.002)
    stat = local_status.sample(ui, endpoint.VERSION)
    assert stat["http"]["active"] == 0
    events = [e for e in stat["http"]["events"] if e["seq"] > before]
    assert [e["status"] for e in events] == [401, 405, 404, 200, 200, 200]
    assert all(e["enter_us"] is None and e["tool"] is None for e in events[:3])
    assert [e["method"] for e in events[3:]] == ["tools/list", "tools/call", "tools/call"]
    assert [e["tool"] for e in events[4:]] == ["read_shared_folder", "search_text"]
    assert all(0 <= e["enter_us"] <= e["headers_us"] <= e["sent_us"] <= e["elapsed_us"]
               and e["out_bytes"] > 0 for e in events[3:])
    assert stat["requests"] == 3 and stat["executions"] == 2
    for v in [listing["folder_id"], str(docs), "this-must-not-appear", "private-unknown"]:
        assert v not in str(stat)
    ui.connection = None
    assert "http" not in local_status.sample(ui, endpoint.VERSION)


def test_interrupted_receive_does_not_look_like_a_delivery(monkeypatch):
    server = endpoint.LocalServer()
    server.address = "http://127.0.0.1:1234"
    gateway = server.make_app()
    async def stop(*args, **kwargs):
        assert server.http.sample()["active"] == 1
        raise asyncio.CancelledError("private-message")
    monkeypatch.setattr(gateway, "route", stop)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gateway({"type": "http", "path": "/mcp", "method": "POST"}, None, None))
    s = server.http.sample()
    assert s["active"] == 0 and s["total"] == 1 and s["events"][0]["done"]
    assert s["events"][0]["sent_us"] is None and "private-message" not in str(s)


@pytest.mark.parametrize("state", ["anonymous", "revoked", "valid"])
def test_mcp_authentication_precedes_dispatch_and_strips_private_headers(state):
    from types import SimpleNamespace

    server = endpoint.LocalServer()
    server.address = "http://127.0.0.1:1234"
    gateway = server.make_app()
    reads, forwarded, replies = [], [], []
    body = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'

    def verify(auth):
        if auth != "Bearer temporary" or (reads and state == "revoked"):
            return ""
        return "mock-owner"

    async def receive():
        reads.append(1)
        return {"type": "http.request", "body": body}

    async def app(scope, receive, send):
        forwarded.append(dict(scope["headers"]))
        assert (await receive())["body"] == body
        await send({"type": "http.response.start", "status": 200})
        await send({"type": "http.response.body", "body": b"OK"})

    async def send(event):
        if "status" in event:
            replies.append(event["status"])

    gateway.pair = SimpleNamespace(origin=selfcheck.ORIGIN, verify=verify)
    gateway.app = app
    headers = [
        (b"host", selfcheck.ORIGIN[8:].encode("ascii")), (b"x-forwarded-proto", b"https"),
        (b"content-type", b"application/json"), (b"mcp-session-id", b"mock"),
        (b"traceparent", b"private"), (b"baggage", b"private"), (b"cookie", b"private"),
    ]
    if state != "anonymous":
        headers.append((b"authorization", b"Bearer temporary"))
    scope = dict(type="http", method="POST", path="/mcp", client=("127.0.0.1", 1),
                 query_string=b"", headers=headers)
    asyncio.run(gateway(scope, receive, send))
    assert len(reads) == int(state != "anonymous")
    assert replies == [200 if state == "valid" else 401]
    assert len(forwarded) == int(state == "valid")
    if forwarded:
        assert forwarded[0][b"mcp-session-id"] == b"mock"
        assert not {b"authorization", b"cookie", b"baggage", b"traceparent"}.intersection(forwarded[0])


def test_delayed_request_body_and_delayed_send_are_distinct():
    # Consume fake time inside each I/O operation. No wall-clock timing thresholds.
    from types import SimpleNamespace

    server = endpoint.LocalServer()
    server.address = "http://127.0.0.1:1234"
    us = 0
    server.http = latency.HttpTimeline(clock=lambda: us * 1000)
    gateway = server.make_app()

    def verify(value):
        nonlocal us
        us += 10
        return "owner-test"

    gateway.pair = SimpleNamespace(origin=selfcheck.ORIGIN, verify=verify)
    scope = dict(type="http", method="POST", path="/mcp", client=("127.0.0.1", 1),
                 query_string=b"", headers=[(b"host", selfcheck.ORIGIN[8:].encode("ascii")),
                                            (b"x-forwarded-proto", b"https"),
                                            (b"content-type", b"application/json")])

    async def receive():
        nonlocal us
        us += 50_000
        return {"type": "http.request", "body": b'{"method":"ping"}'}

    async def app(scope, receive, send):
        nonlocal us
        us += 125
        await send({"type": "http.response.start", "status": 200})
        await send({"type": "http.response.body", "body": b"OK"})

    async def send(message):
        nonlocal us
        us += 1 if message["type"] == "http.response.start" else 2_000

    gateway.app = app
    asyncio.run(gateway(scope, receive, send))
    row, = server.http.sample()["events"]
    assert row["body_us"] == 50_000 and row["enter_us"] == 50_020
    assert row["headers_us"] == 50_146 and row["sent_us"] == 52_146
    assert row["send_us"] == 2_001 and row["elapsed_us"] == 52_146
    assert row["method"] == "ping" and row["tool"] is None
    assert "owner-test" not in str(row)


def test_cancelled_send_never_marks_final_body_as_delivered(monkeypatch):
    server = endpoint.LocalServer()
    server.address = "http://127.0.0.1:1234"
    gateway = server.make_app()

    async def respond(scope, receive, send, span):
        await send({"type": "http.response.start", "status": 200})
        await send({"type": "http.response.body", "body": b"test-only"})

    async def cancel(message):
        if message["type"] == "http.response.body":
            raise asyncio.CancelledError()

    monkeypatch.setattr(gateway, "route", respond)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gateway({"type": "http", "path": "/mcp", "method": "POST"}, None, cancel))
    row, = server.http.sample()["events"]
    assert row["status"] == 200 and row["sent_us"] is None and row["done"]
    assert row["out_bytes"] == 0 and "test-only" not in str(row)
