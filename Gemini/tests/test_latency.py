"""Synthetic clocks and loopback HTTP only. No credentials or desktop required."""
import asyncio
import json
import time

import pytest

import endpoint
from filesystem import validate_root
from latency import Durations
from local_status import sample
import selfcheck
from test_local_status import running


def test_overlap_idle_and_snapshot_purity():
    us = 0
    meter = Durations(lambda: us * 1000)
    assert meter.sample()["idle_ms"] is None
    us += 500_000  # No traffic yet. Startup is not an interval between requests.
    first = meter.begin()
    us += 100
    second = meter.begin()
    us += 500
    meter.end(second)
    assert meter.sample()["busy_us"] == 600
    assert meter.sample()["idle_ms"] is None
    us += 10
    meter.end(first)
    us += 4_100
    assert meter.sample()["idle_ms"] == 4
    assert meter.sample()["between_us"] == 0
    last = meter.begin()
    us += 50
    meter.end(last)
    expected = dict(active=0, finished=3, total_us=610 + 500 + 50, last_us=50, max_us=610,
                    busy_us=660, between_us=4100, idle_ms=0)
    assert meter.sample() == meter.sample() == expected


def test_cancel_propagates_and_lifespan_does_not_count():
    meter = Durations()

    @meter.measure_mcp
    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            return 42
        assert meter.sample()["active"] == 1
        raise asyncio.CancelledError("not-for-status")

    assert asyncio.run(app({"type": "lifespan"}, None, None)) == 42
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app({"type": "http"}, None, None))
    snap = meter.sample()
    assert snap["finished"] == 1 and snap["active"] == 0
    assert "not-for-status" not in str(snap)


def test_request_tool_gap_and_reset(files, monkeypatch):
    # The fake clock advances only while listing files and between two MCP calls.
    now = [0]
    server = endpoint.LocalServer()
    server.request_times = Durations(lambda: now[0])
    server.tool_times = Durations(lambda: now[0])
    ui = running(server)
    original = endpoint.Library.listing

    def listing(*args, **kwargs):
        now[0] += 4_000_000
        return original(*args, **kwargs)

    monkeypatch.setattr(endpoint.Library, "listing", listing)
    server.gate.prepare_session((validate_root(str(files)),), verified=True, per_request=True)
    server.start()
    try:
        server.app.activate(selfcheck.ORIGIN)
        token = selfcheck.pair_test(server)[0]["access_token"]
        server.gate.activate_session()
        assert selfcheck.request(server, "POST", "/mcp", {})[0] == 401
        assert not server.request_times.sample()["finished"]

        def call(name, **args):
            result = selfcheck.rpc(server, token, "tools/call", dict(name=name, arguments=args))
            # HTTP body receipt can narrowly precede ASGI cleanup.
            deadline = time.monotonic() + 2
            while server.request_times.sample()["active"] and time.monotonic() < deadline:
                time.sleep(.002)
            assert not server.request_times.sample()["active"]
            assert "structuredContent" not in result
            assert "timing" not in json.loads(result["content"][0]["text"])
            return result

        assert call("read_shared_folder", unknown="not-for-status")["isError"]
        now[0] += 5_000_000_000
        result = json.loads(call("read_shared_folder", path=str(files))["content"][0]["text"])
        stats = sample(ui, endpoint.VERSION)
        requests, tools = (stats["timing"][k] for k in ("requests", "tools"))
        assert requests["finished"] == stats["requests"] == 2
        assert requests["between_us"] == 5_000_000
        assert tools["finished"] == stats["executions"] == 1
        assert tools["between_us"] == 0
        assert requests["total_us"] == tools["total_us"] == 4000
        assert all(v not in json.dumps(stats) for v in [token, result["folder_id"], "not-for-status"])
        ui.connection = None
        assert "timing" not in sample(ui, endpoint.VERSION)
        assert not sample(running(endpoint.LocalServer()), endpoint.VERSION)["timing"]["tools"]["finished"]
    finally:
        server.stop()
