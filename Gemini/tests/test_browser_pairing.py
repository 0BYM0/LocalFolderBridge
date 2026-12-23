"""Browser-facing authorization handoff; only loopback and dummy credentials."""

import base64
import hashlib
import html
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from endpoint import LocalServer
from pairing import challenge
from selfcheck import ORIGIN, REDIRECT, request


@pytest.fixture
def pending():
    server = LocalServer().start()
    pair = server.app.activate(ORIGIN)
    try:
        client = pair.register(
            {"redirect_uris": [REDIRECT], "token_endpoint_auth_method": "client_secret_post"}
        )
        proof = secrets.token_urlsafe(48)
        data = {
            "client_id": client["client_id"],
            "redirect_uri": REDIRECT,
            "state": 'test +" /&amp;&<tag>',
            "response_type": "code",
            "code_challenge_method": "S256",
            "code_challenge": challenge(proof),
        }
        status, h, body = request(server, "GET", "/authorize?" + urlencode(data))
        assert status == 200 and h["referrer-policy"] == "strict-origin"
        assert "x-internal-pair-page" not in h
        source = re.search(b"<script>(.*?)</script>", body, re.DOTALL)[1]
        script_hash = base64.b64encode(hashlib.sha256(source).digest()).decode()
        csp = h["content-security-policy"]
        assert f"script-src 'sha256-{script_hash}'" in csp
        assert "connect-src 'self'" in csp and "form-action 'self'" in csp
        assert REDIRECT.encode() not in body
        pin = re.search(rb">([0-9]{4} [0-9]{4})<", body)[1].decode()
        flow = re.search(rb'name="flow" value="([^"]+)"', body)[1].decode()

        def submit(auto=True, origin=ORIGIN):
            headers = {"Origin": origin}
            if auto:
                headers["X-Local-Folders-Pair"] = "wait"
            return request(server, "POST", "/finish", {"flow": flow}, headers=headers, form=True)

        yield pair, submit, pin, data, client, proof
    finally:
        server.stop()


def test_automatic_after_manual_desktop_only(pending):
    pair, submit, pin, args, client, proof = pending
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(submit)
        time.sleep(0.12)
        assert not waiting.done()
        assert not pair.bound and not pair.codes
        assert pair.approve(pin)
        status, h, raw = waiting.result(timeout=3)
    assert status == 200 and "location" not in h
    assert h["cache-control"] == "no-store" and h["referrer-policy"] == "no-referrer"
    reply = json.loads(raw)
    assert reply["status"] == "continue"
    assert reply["url"].startswith(REDIRECT + "?")
    q = parse_qs(urlsplit(reply["url"]).query)
    assert q["state"] == [args["state"]]
    assert pair.status()[0] == "exchanging"
    assert not pair.bound
    for mode in (True, False):
        status, other_headers, resp = submit(mode)
        assert status == 409 and "location" not in other_headers
        assert q["code"][0].encode() not in resp
        assert "过期" not in resp.decode()
    pair.token(
        {
            "grant_type": "authorization_code",
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "code": q["code"][0],
            "redirect_uri": REDIRECT,
            "code_verifier": proof,
        }
    )
    assert pair.status()[0] == "paired"
    assert submit()[0] == 409 and not pair.gate.state()[0]


def test_callback_fallback_without_script(pending):
    pair, submit, pin, args, _, _ = pending
    assert pair.approve(pin)
    status, h, body = submit(False)
    assert status == 200 and "location" not in h
    assert h["referrer-policy"] == "no-referrer"
    assert b"<script" not in body and b"<form" not in body
    target = re.search('href="([^"]+)"', body.decode())[1]
    assert 'content="0;url=' + target + '"' in body.decode()
    assert target.startswith(REDIRECT + "?")
    assert parse_qs(urlsplit(html.unescape(target)).query)["state"] == [args["state"]]


def test_concurrent_browser_submissions_only_deliver_once(pending):
    pair, submit, pin, *_ = pending
    assert pair.approve(pin)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(submit, [True, True]))
    assert sorted(r[0] for r in responses) == [200, 409]
    assert sum(b'"url"' in r[2] for r in responses) == 1
    assert len(pair.codes) == 1


def test_untrusted_post_never_consumes(pending):
    pair, submit, pin, *_ = pending
    assert pair.approve(pin)
    for origin in ("null", "", "https://gemini.google.com", "https://foreign.invalid"):
        assert submit(True, origin)[0] == 403
    assert not pair.codes and pair.status()[0] == "approved"
    assert submit()[0] == 200


def test_cancel_an_in_progress_wait(pending):
    pair, submit, pin, *_ = pending
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(submit)
        time.sleep(0.10)
        pair.reopen(cancel_pending=True)
        status, _, body = waiting.result(timeout=2)
    assert status == 410 and json.loads(body)["status"] == "expired"
    assert not pair.approve(pin)
    assert not pair.bound and not pair.codes
