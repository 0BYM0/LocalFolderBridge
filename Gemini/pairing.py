"""Single-device OAuth authorization server. A local GUI action is the only approval path."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import unquote_plus, urlencode

import vault

CALLBACK = re.compile(
    r"https://oauth-redirect(?:-sandbox|-test)?\.googleusercontent\.com/(?:r|a)/[A-Za-z0-9_.:@-]{1,320}"
)
S256 = re.compile(r"[a-zA-Z0-9_-]{43}")
VERIFIER = re.compile(r"[a-zA-Z0-9_.~-]{43,128}")
METHODS = ("client_secret_post", "client_secret_basic", "none")
ACCESS_SECONDS = 3600
REFRESH_SECONDS = 90 * 86400


def digest(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def same(value, expected):
    return bool(value and expected) and hmac.compare_digest(digest(value), expected)


def challenge(verifier):
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
    )


class Refused(Exception):
    def __init__(self, reason, status=400, tag="请求格式"):
        self.reason = reason
        self.status = status
        self.tag = tag
        super().__init__(reason)


@dataclass(repr=False)
class Attempt:
    client_id: str
    redirect: str
    state: str
    s256: str
    code: str
    until: float
    approved: bool = False


class Pairing:
    """No GUI, file, key or account details are exposed via the public discovery endpoints."""

    def __init__(self, origin, gate, emit=lambda *a: None, *, path=None, clock=time.time):
        self.origin = vault.check_origin(origin)
        self.resource = self.origin + "/mcp"
        self.gate, self.emit, self.path, self.clock = gate, emit, path, clock
        self.lock = threading.RLock()
        self.clients = {}
        self.attempts = {}
        self.codes = {}
        self.submitted = {}
        self.bound = None
        self.stopped = False
        self.window = self.clock() + 900
        if self.path:
            try:
                item = vault.load(self.path)
                if item is not None:
                    if item["origin"] != self.origin:
                        raise vault.SetupError(
                            "ngrok 域名与之前配对时不同。请改用原账号，或清除原配对后重新添加插件。"
                        )
                    if item["refresh_until"] > self.clock():
                        self.bound = item
                        self.window = 0
                        self.gate.bind(item["owner"])
                    else:
                        self.clients[item["client_id"]] = item["client"]
                        self.clients[item["client_id"]]["until"] = self.window
                        self._remove_expired_record()
            except vault.SetupError:
                raise
            except Exception:  # noqa: BLE001 - private DPAPI failures
                raise vault.SetupError(
                    "无法解密保存在此 Windows 用户下的配对信息，请清除旧配对再试。"
                ) from None

    def discovery(self, resource=False):
        if resource:
            return {
                "resource": self.resource,
                "resource_name": "Local Folders",
                "authorization_servers": [self.origin],
                "scopes_supported": ["mcp"],
                "bearer_methods_supported": ["header"],
            }
        return {
            "issuer": self.origin,
            "authorization_endpoint": self.origin + "/authorize",
            "token_endpoint": self.origin + "/token",
            "registration_endpoint": self.origin + "/register",
            "revocation_endpoint": self.origin + "/revoke",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": list(METHODS),
            "revocation_endpoint_auth_methods_supported": list(METHODS),
            "scopes_supported": ["mcp"],
        }

    def _remove_expired_record(self):
        try:
            vault.forget(self.path)
        except OSError:
            # The expiry timestamp is checked again on startup. Never reuse this record.
            self.emit("配对已过期", "本机记录暂时无法清理。请检查文件权限后重新配对。")

    def _prune(self):
        t = self.clock()
        self.clients = {k: v for k, v in self.clients.items() if v["until"] > t}
        self.attempts = {k: v for k, v in self.attempts.items() if v.until > t}
        self.codes = {k: v for k, v in self.codes.items() if v.until > t}
        self.submitted = {k: v for k, v in self.submitted.items() if v > t}
        if self.bound and self.bound["refresh_until"] <= t:
            self.unlink(expired=True)
        if self.stopped:
            raise Refused("temporarily_unavailable", 503)

    def status(self):
        with self.lock:
            if self.stopped:
                return "stopped", 0
            self._prune()
            if self.bound:
                return "paired", 0
            if self.codes:
                return "exchanging", max(0, int(next(iter(self.codes.values())).until - self.clock()))
            for a in self.attempts.values():
                if a.approved:
                    return "approved", max(0, int(a.until - self.clock()))
            if self.attempts:
                earliest = min(a.until for a in self.attempts.values())
                return "waiting", max(0, int(earliest - self.clock()))
            return "open", max(0, int(self.window - self.clock()))

    def reopen(self, *, cancel_pending=False):
        with self.lock:
            self._prune()
            if not self.bound:
                if cancel_pending:
                    self.attempts.clear()
                    self.codes.clear()
                    self.submitted.clear()
                self.window = self.clock() + 900

    def register(self, obj):
        with self.lock:
            self._prune()
            if self.bound or self.clock() >= self.window:
                raise Refused("access_denied", 403, "配对时段已关闭")
            if len(self.clients) >= 40:
                raise Refused("temporarily_unavailable", 429, "注册次数受限")
            redirects = obj.get("redirect_uris")
            if (
                not isinstance(redirects, list)
                or not 1 <= len(redirects) <= 12
                or not all(
                    isinstance(x, str)
                    and CALLBACK.fullmatch(x)
                    and x.rsplit("/", 1)[-1] not in (".", "..")
                    for x in redirects
                )
            ):
                raise Refused("invalid_redirect_uri", 400, "回调地址不在 Google 白名单")
            method = obj.get("token_endpoint_auth_method", "client_secret_basic")
            grant_types = obj.get("grant_types", ["authorization_code", "refresh_token"])
            if (
                method not in METHODS
                or not isinstance(grant_types, list)
                or "authorization_code" not in grant_types
                or any(g not in ("authorization_code", "refresh_token") for g in grant_types)
                or obj.get("response_types", ["code"]) != ["code"]
                or obj.get("scope", "mcp") not in ("mcp", "")
            ):
                raise Refused("invalid_client_metadata", 400, "客户端认证方式或范围")
            cid, secret = secrets.token_urlsafe(24), secrets.token_urlsafe(36)
            self.clients[cid] = {
                "secret": digest(secret) if method != "none" else "",
                "redirects": redirects,
                "method": method,
                "until": self.clock() + 1800,
            }
            reply = {
                "client_id": cid,
                "client_id_issued_at": int(self.clock()),
                "redirect_uris": redirects,
                "grant_types": grant_types,
                "scope": "mcp",
                "response_types": ["code"],
                "token_endpoint_auth_method": method,
            }
            if method != "none":
                reply.update(client_secret=secret, client_secret_expires_at=0)
            self.emit("Gemini 已注册连接", "等待网页配对")
            return reply

    def _resource(self, data):
        if data.get("resource", self.resource) != self.resource:
            raise Refused("invalid_target", 400, "目标地址不匹配")
        if data.get("scope", "mcp") not in ("mcp", ""):
            raise Refused("invalid_scope", 400, "请求了其他权限")

    def begin(self, data):
        with self.lock:
            self._prune()
            if self.bound or self.clock() >= self.window:
                raise Refused("access_denied", 403, "请在电脑上重新开放配对")
            client = self.clients.get(data.get("client_id"))
            if not client or data.get("redirect_uri") not in client["redirects"]:
                raise Refused("invalid_request", 400, "未注册的 Google 回调")
            self._resource(data)
            if data.get("response_type") != "code" or data.get("response_mode", "query") != "query":
                raise Refused("unsupported_response_type", 400, "响应方式")
            if data.get("code_challenge_method") != "S256" or not S256.fullmatch(
                data.get("code_challenge", "")
            ):
                raise Refused("invalid_request", 400, "缺少 PKCE S256")
            state = data.get("state", "")
            if not 1 <= len(state) <= 4096 or not state.isascii() or not state.isprintable():
                raise Refused("invalid_request", 400, "缺少有效 state")
            if len(self.attempts) >= 24 or self.codes or any(a.approved for a in self.attempts.values()):
                raise Refused("temporarily_unavailable", 429, "请完成当前配对")
            nonce = secrets.token_urlsafe(32)
            code = f"{secrets.randbelow(100_000_000):08d}"
            while any(code == a.code for a in self.attempts.values()):
                code = f"{secrets.randbelow(100_000_000):08d}"
            self.attempts[digest(nonce)] = Attempt(
                data["client_id"],
                data["redirect_uri"],
                state,
                data["code_challenge"],
                code,
                self.clock() + 300,
            )
            self.emit("配对页已打开", "只输入刚刚由你的 Gemini 打开的网页所显示的 8 位数字")
            return nonce, code

    def approve(self, digits):
        # Never reachable from HTTP or tools. All other pending links are invalidated.
        with self.lock:
            self._prune()
            value = digits.strip().replace(" ", "")
            if self.bound or not re.fullmatch("[0-9]{8}", value):
                return False
            for key, item in self.attempts.items():
                if (
                    not item.approved
                    and item.client_id in self.clients
                    and hmac.compare_digest(value, item.code)
                ):
                    item.approved, item.code, item.until = True, "", self.clock() + 180
                    self.attempts = {key: item}
                    self.window = 0
                    self.emit("本机已确认配对", "浏览器将自动返回 Google")
                    return True
            return False

    def finish(self, nonce):
        with self.lock:
            self._prune()
            reference = digest(nonce)
            item = self.attempts.get(reference)
            if not item:
                if reference in self.submitted:
                    raise Refused("already_submitted", 409, "本次配对已经提交")
                raise Refused("access_denied", 403, "配对页已过期")
            if not item.approved:
                return None, item.code
            self.attempts.clear()
            self.submitted[reference] = self.clock() + 300
            authcode = secrets.token_urlsafe(36)
            item.until = self.clock() + 90
            self.codes[digest(authcode)] = item
            self.emit("已生成一次性授权码", "等待 Google 请求访问凭据")
            return item.redirect + "?" + urlencode({"code": authcode, "state": item.state}), ""

    def _authenticate(self, data, authorization):
        cid, secret = data.get("client_id", ""), data.get("client_secret", "")
        if authorization:
            try:
                kind, raw = authorization.split(" ", 1)
                if kind.lower() != "basic" or "client_secret" in data:
                    raise ValueError
                name, key = base64.b64decode(raw, validate=True).decode("ascii").split(":", 1)
                name, secret = unquote_plus(name), unquote_plus(key)
                if cid and cid != name:
                    raise ValueError
                cid = name
            except (ValueError, UnicodeError):
                raise Refused("invalid_client", 401, "Basic 客户端认证") from None
        client = (
            self.bound["client"]
            if self.bound and cid == self.bound["client_id"]
            else self.clients.get(cid)
        )
        if not client:
            raise Refused("invalid_client", 401, "客户端未注册")
        if client["method"] == "none":
            if secret or authorization:
                raise Refused("invalid_client", 401, "客户端认证类型不匹配")
        elif not same(secret, client["secret"]) or bool(authorization) != (
            client["method"] == "client_secret_basic"
        ):
            raise Refused("invalid_client", 401, "客户端认证不匹配")
        return cid, client

    def token(self, data, authorization=""):
        with self.lock:
            self._prune()
            self._resource(data)
            cid, client = self._authenticate(data, authorization)
            grant_type = data.get("grant_type")
            if grant_type == "authorization_code":
                item = self.codes.get(digest(data.get("code", "")))
                verifier = data.get("code_verifier", "")
                if (
                    self.bound
                    or not item
                    or item.client_id != cid
                    or item.redirect != data.get("redirect_uri")
                    or not VERIFIER.fullmatch(verifier)
                    or not hmac.compare_digest(challenge(verifier), item.s256)
                ):
                    raise Refused("invalid_grant", 400, "授权码或 PKCE 校验失败")
                owner = secrets.token_hex(24)
            elif grant_type == "refresh_token":
                if (
                    not self.bound
                    or cid != self.bound["client_id"]
                    or not same(data.get("refresh_token", ""), self.bound["refresh"])
                ):
                    raise Refused("invalid_grant", 400, "刷新凭据失效")
                owner = self.bound["owner"]
            else:
                raise Refused("unsupported_grant_type")
            access, refresh = secrets.token_urlsafe(40), secrets.token_urlsafe(48)
            account = {
                "origin": self.origin,
                "owner": owner,
                "client_id": cid,
                "client": client,
                "access": digest(access),
                "refresh": digest(refresh),
                "access_until": self.clock() + ACCESS_SECONDS,
                "refresh_until": self.clock() + REFRESH_SECONDS,
            }
            if self.path:
                vault.save(self.path, account)
            self.clients.clear()
            self.codes.clear()
            self.attempts.clear()
            self.bound = account
            self.window = 0
            if grant_type == "authorization_code":
                self.gate.bind(owner)
                self.emit("Gemini 配对成功", "还没有共享文件夹")
            return {
                "access_token": access,
                "token_type": "Bearer",
                "expires_in": ACCESS_SECONDS,
                "refresh_token": refresh,
                "scope": "mcp",
            }

    def verify(self, authorization):
        with self.lock:
            if self.stopped or not self.bound or self.clock() >= self.bound["access_until"]:
                return ""
            scheme, _, raw = authorization.partition(" ")
            if scheme.lower() == "bearer" and same(raw, self.bound["access"]):
                return self.bound["owner"]
            return ""

    def revoke(self, data, authorization=""):
        with self.lock:
            self._prune()
            cid, _ = self._authenticate(data, authorization)
            raw = data.get("token", "")
            if (
                self.bound
                and self.bound["client_id"] == cid
                and (same(raw, self.bound["refresh"]) or same(raw, self.bound["access"]))
            ):
                self.unlink()

    def unlink(self, *, expired=False):
        with self.lock:
            self.gate.bind(None)
            self.bound = None
            self.window = 0
            self.clients.clear()
            self.attempts.clear()
            self.codes.clear()
            self.submitted.clear()
            if self.path:
                if expired:
                    self._remove_expired_record()
                else:
                    vault.forget(self.path)
            self.emit("已解除配对", "所有文件夹授权已撤销")

    def stop(self):
        with self.lock:
            self.stopped = True
            self.gate.stop()
            self.bound = None
            self.clients.clear()
            self.attempts.clear()
            self.codes.clear()
            self.submitted.clear()
