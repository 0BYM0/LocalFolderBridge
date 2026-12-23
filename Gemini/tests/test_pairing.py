"""Offline single-owner registration, authorization, rotation and encrypted persistence."""

import base64
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import pytest
import vault
from filesystem import Denied
from pairing import ACCESS_SECONDS, REFRESH_SECONDS, Pairing, Refused, challenge
from permissions import Permissions
from selfcheck import ORIGIN, REDIRECT


@pytest.fixture
def pair(files):
    t = [45000000]
    g = Permissions(wait=0)
    g.bind(None)
    p = Pairing(ORIGIN, g, path=files / "pairing.dpapi", clock=lambda: t[0])
    p.counter = t
    return p


def flow(pair, method="client_secret_post"):
    c = pair.register({"redirect_uris": [REDIRECT], "token_endpoint_auth_method": method})
    proof = secrets.token_urlsafe(54)
    args = {
        "client_id": c["client_id"],
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "resource": ORIGIN + "/mcp",
        "state": "opaque+/%=state",
        "code_challenge": challenge(proof),
        "code_challenge_method": "S256",
        "scope": "mcp",
    }
    cred = {"client_id": c["client_id"]}
    header = ""
    if method == "client_secret_basic":
        header = "Basic " + base64.b64encode(f"{c['client_id']}:{c['client_secret']}".encode()).decode()
        cred = {}
    elif method == "client_secret_post":
        cred["client_secret"] = c["client_secret"]
    return args, proof, cred, header


def consent(pair, method="client_secret_post"):
    args, proof, cred, header = flow(pair, method)
    nonce, pin = pair.begin(args)
    assert len(pin) == 8 and pin.isdigit()
    assert pair.finish(nonce)[0] is None
    assert not pair.approve("malformed")
    assert pair.approve(pin)
    assert not pair.approve(pin)
    url, _ = pair.finish(nonce)
    assert url.startswith(REDIRECT + "?")
    q = parse_qs(urlsplit(url).query)
    assert q["state"] == [args["state"]]
    with pytest.raises(Refused):
        pair.finish(nonce)
    request = {
        "grant_type": "authorization_code",
        "code": q["code"][0],
        "code_verifier": proof,
        "redirect_uri": REDIRECT,
        "resource": ORIGIN + "/mcp",
        **cred,
    }
    return request, cred, header


@pytest.mark.parametrize(
    "cb",
    [
        "http://oauth-redirect.googleusercontent.com/r/service",
        "https://oauth-redirect.googleusercontent.com.invalid/r/x",
        "https://oauth-redirect.googleusercontent.com@invalid/r/x",
        "https://oauth-redirect.googleusercontent.com/r/.",
        "https://oauth-redirect.googleusercontent.com/r/../x",
        "https://oauth-redirect.googleusercontent.com/r/%2Fexample.com",
        "https://oauth-redirect.googleusercontent.com/link/redirect",
        REDIRECT + "?url=https://example.invalid",
        REDIRECT + "#fragment",
        REDIRECT + "\n",
        "http://127.0.0.1/test",
        "",
        None,
        {},
        [],
    ],
)
def test_reject_callback(pair, cb):
    with pytest.raises(Refused):
        pair.register({"redirect_uris": [REDIRECT, cb]})
    assert not pair.clients


@pytest.mark.parametrize(
    "change",
    [
        {"response_type": "token"},
        {"state": ""},
        {"response_mode": "fragment"},
        {"client_id": "unknown"},
        {"redirect_uri": REDIRECT + "-other"},
        {"code_challenge_method": "plain"},
        {"code_challenge": "abc"},
        {"resource": ORIGIN},
        {"scope": "files mcp"},
        {"resource": "https://example.invalid/mcp"},
    ],
)
def test_auth_check(pair, change):
    args, *_ = flow(pair)
    with pytest.raises(Refused):
        pair.begin({**args, **change})
    assert not pair.attempts


@pytest.mark.parametrize(
    "modify",
    [
        {"code": "wrong"},
        {"redirect_uri": REDIRECT + "-wrong"},
        {"client_id": "wrong"},
        {"scope": "extra mcp"},
        {"resource": ORIGIN + "/other"},
        {"client_secret": "wrong"},
        {"grant_type": "password"},
        {"code_verifier": "x" * 53},
        {"code_verifier": ""},
    ],
)
def test_token_reject(pair, modify):
    token, _, _ = consent(pair)
    with pytest.raises(Refused):
        pair.token({**token, **modify})
    assert not pair.bound and not pair.path.exists()


@pytest.mark.parametrize("method", ["none", "client_secret_post", "client_secret_basic"])
def test_persistent_single_owner(pair, files, method):
    args, cred, header = consent(pair, method)
    issued = pair.token(args, header)
    with pytest.raises(Refused):
        pair.token(args, header)
    with pytest.raises(Refused):
        flow(pair)
    access = "Bearer " + issued["access_token"]
    assert not pair.verify(issued["access_token"])
    who = pair.verify(access)
    assert who
    assert pair.status()[0] == "paired"
    assert issued["access_token"].encode() not in pair.path.read_bytes()
    assert issued["refresh_token"].encode() not in pair.path.read_bytes()
    pair.gate.preauthorize(str(files))
    old_id = pair.gate.request(str(files), who)["folder_id"]
    pair.stop()
    assert not pair.verify(access)
    with pytest.raises(Denied):
        pair.gate.get(old_id, who)
    with pytest.raises(vault.SetupError):
        Pairing("https://different.ngrok-free.dev", Permissions(), path=pair.path, clock=pair.clock)
    other = Pairing(ORIGIN, Permissions(), path=pair.path, clock=pair.clock)
    assert other.verify(access) == who
    assert not other.gate.state()[0]
    with pytest.raises(Denied):
        other.gate.get(old_id, who)
    other.gate.preauthorize(str(files))
    newkey = other.gate.request(str(files), who)["folder_id"]
    pair.counter[0] += ACCESS_SECONDS
    assert not other.verify(access)
    refresh = {**cred, "grant_type": "refresh_token", "refresh_token": issued["refresh_token"]}
    newer = other.token(refresh, header)
    with pytest.raises(Refused):
        other.token(refresh, header)
    assert other.verify("Bearer " + newer["access_token"]) == who
    assert other.gate.get(newkey, who)
    other.revoke({**cred, "token": "other"}, header)
    assert other.gate.get(newkey, who)
    other.revoke({**cred, "token": newer["refresh_token"]}, header)
    with pytest.raises(Denied):
        other.gate.get(newkey, who)
    assert not other.path.exists()
    assert not other.verify("Bearer " + newer["access_token"])


def test_deadlines_and_refresh_expiration(pair):
    args, *_ = flow(pair)
    nonce, pin = pair.begin(args)
    pair.counter[0] += 301
    assert not pair.approve(pin)
    with pytest.raises(Refused):
        pair.finish(nonce)
    pair.counter[0] += 601
    with pytest.raises(Refused):
        flow(pair)
    pair.reopen()
    args, _, _ = consent(pair)
    pair.counter[0] += 91
    with pytest.raises(Refused):
        pair.token(args)
    pair.reopen()
    args, cred, _ = consent(pair)
    issued = pair.token(args)
    pair.counter[0] += REFRESH_SECONDS
    with pytest.raises(Refused):
        pair.token({**cred, "grant_type": "refresh_token", "refresh_token": issued["refresh_token"]})
    assert not pair.path.exists()


def test_expired_binding_clears_grants_if_disk_cleanup_denied(pair, files, monkeypatch):
    args, _, _ = consent(pair)
    issued = pair.token(args)
    pair.gate.preauthorize(str(files))
    events = []
    pair.emit = lambda *args: events.append(args)
    pair.counter[0] += REFRESH_SECONDS
    def denied(path):
        raise PermissionError("locked")
    monkeypatch.setattr(vault, "forget", denied)
    assert pair.status() == ("open", 0)
    assert not pair.bound and not pair.verify("Bearer " + issued["access_token"])
    assert not any(pair.gate.state()[:3])
    assert events and "过期" in str(events)
    restarted = Pairing(ORIGIN, Permissions(), path=pair.path, clock=pair.clock)
    assert not restarted.bound and restarted.status()[0] == "open"


def test_racing_approvals(pair):
    a, b = flow(pair)[0], flow(pair)[0]
    first, one = pair.begin(a)
    second, two = pair.begin(b)
    barrier = threading.Barrier(2)

    def approve(digits):
        barrier.wait(timeout=2)
        return pair.approve(digits)

    with ThreadPoolExecutor(max_workers=2) as pool:
        ok = list(pool.map(approve, [one, two]))
    assert sum(ok) == 1
    with pytest.raises(Refused):
        pair.finish(second if ok[0] else first)
    assert pair.finish(first if ok[0] else second)[0].startswith(REDIRECT)


def test_retry_old_browser_window(pair):
    args, proof, cred, _ = flow(pair)
    nonce, digits = pair.begin(args)
    assert pair.approve(digits)
    assert pair.status()[0] == "approved"
    pair.reopen(cancel_pending=True)
    assert pair.status()[0] == "open"
    with pytest.raises(Refused):
        pair.finish(nonce)
    nonce2, digits2 = pair.begin(args)
    assert pair.approve(digits2)
    callback, _ = pair.finish(nonce2)
    assert pair.status()[0] == "exchanging"
    code = parse_qs(urlsplit(callback).query)["code"][0]
    pair.token(
        {
            **cred,
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": proof,
            "redirect_uri": REDIRECT,
        }
    )
    assert pair.status()[0] == "paired"
    pair.reopen(cancel_pending=True)
    assert pair.status()[0] == "paired"


def test_wrong_method_and_malformed_basic(pair):
    args, _, header = consent(pair, "client_secret_basic")
    for bad in ("", "Basic +===", "Basic eA==", "Bearer 123", "Basic 无效"):
        with pytest.raises(Refused):
            pair.token(args, bad)
    with pytest.raises(Refused):
        pair.token({**args, "client_secret": "fake"}, header)
    assert pair.token(args, header)["access_token"]


def test_no_plain_credentials(files):
    path = files / "key.dpapi"
    fake = secrets.token_urlsafe(40)
    vault.remember(fake, path)
    assert path.read_bytes().find(fake.encode()) == -1
    assert vault.recall(path) == fake
    copy = files / "other.dpapi"
    copy.write_bytes(path.read_bytes())
    import pywintypes

    with pytest.raises(pywintypes.error):
        vault.load(copy)
    vault.forget(path)
    assert vault.recall(path) == ""
