"""Narrow HTTPS ingress for one paired OAuth connection and its MCP tools."""

import asyncio
import base64
import hashlib
import html
import json
import secrets
import time
from collections import deque
from contextvars import ContextVar
from urllib.parse import parse_qsl

from pairing import Pairing, Refused
from starlette.responses import HTMLResponse, JSONResponse, Response

OWNER = ContextVar("gemini_authenticated_binding", default="")
MAX_BODY = 32768
RESOURCE = "/.well-known/oauth-protected-resource"
METADATA = "/.well-known/oauth-authorization-server"
_ROUTES = {"/mcp": "mcp", "/token": "token", "/register": "pair", "/authorize": "pair",
           "/revoke": "pair", "/finish": "pair",
           **{path: "metadata" for key in (RESOURCE, METADATA)
              for path in (key, key + "/mcp", "/mcp" + key)}}
GUARD = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; style-src 'unsafe-inline'; "
        "form-action 'self'"
    ),
}

# A same-origin request waits for the desktop user; it cannot authorize itself.
# Start a new top-level navigation after approval. A form redirect chain may be
# blocked by Chromium's CSP form-action at a later Google sign-in redirect.
PAIR_SCRIPT = """
(async function () {
  const form = document.querySelector('form');
  const msg = document.querySelector('#status');
  const button = form.querySelector('button');
  const code = document.querySelector('.code');
  let sent = false;
  form.addEventListener('submit', e => {
    if (sent) { e.preventDefault(); return; }
    sent = true;
    button.disabled = true;
  });
  button.hidden = true;
  msg.textContent = '正在等待电脑确认。确认后本页会自动返回 Google，请保持此页打开。';
  try {
    for (let n = 0; n < 30; n++) {
      const res = await fetch('/finish', {
        method:'POST', mode:'same-origin', credentials:'same-origin', cache:'no-store', redirect:'error',
        headers:{'X-Local-Folders-Pair':'wait','Accept':'application/json'},
        body:new URLSearchParams(new FormData(form))
      });
      if (sent) return;
      if (res.status === 409 || res.status === 410) {
        code.hidden = true;
        msg.textContent = res.status === 409 ? '本次配对已提交，请查看桌面程序的状态，无需重复提交。' :
          '此页已失效，请从 Gemini 重新发起配对。';
        return;
      }
      if (!res.ok) throw Error();
      const reply = await res.json();
      if (reply.status === 'waiting') continue;
      if (reply.status !== 'continue' || typeof reply.url !== 'string') throw Error();
      sent = true;
      code.hidden = true;
      msg.textContent = '本机已确认，正在前往 Google。若未自动跳转，请点击下方链接。';
      const link = document.createElement('a');
      link.href = reply.url;
      link.textContent = '继续前往 Google';
      link.rel = 'noreferrer noopener';
      form.replaceWith(link);
      window.location.replace(reply.url);
      return;
    }
  } catch (_) {}
  if (!sent) {
    msg.textContent = '自动检查中断。请先在电脑上确认，再点下方按钮继续。';
    button.hidden = false;
  }
})();
"""
PAIR_HASH = base64.b64encode(hashlib.sha256(PAIR_SCRIPT.encode("utf8")).digest()).decode("ascii")
PAIR_GUARD = {
    **GUARD,
    "Referrer-Policy": "strict-origin",
    "Content-Security-Policy": GUARD["Content-Security-Policy"]
    + f"; connect-src 'self'; script-src 'sha256-{PAIR_HASH}'",
}


def page(nonce="", code="", *, invalid=False, retry=False, origin_error=False, jump="", submitted=False):
    refresh = ""
    if jump:
        # Script-free fallback for a normal HTML form submit. The authorization
        # server constructed this URL from its exact, registered Google callback.
        dest = html.escape(jump, quote=True)
        refresh = f'<meta http-equiv="refresh" content="0;url={dest}">'
        section = f"""<h1>正在返回 Google</h1><p>电脑已确认配对。若未自动跳转，请使用下方链接，不要刷新或重复配对。</p><a rel="noreferrer noopener" href="{dest}">继续前往 Google</a>"""
    elif submitted:
        section = """<h1>本次配对已提交</h1><p>无需重复提交。请查看本机窗口，显示「已配对」才代表 Google 已完成关联。如果等待超时，请从 Gemini 重新发起。</p>"""
    elif origin_error:
        section = """<h1>未能核实配对页来源</h1><p>这次提交没有完成关联。请关闭此页，回到桌面程序点「重新配对」，再从 Gemini 打开新的配对页面。请勿从其他网站或转发链接进入。</p>"""
    elif invalid:
        section = """<h1>这次连接已失效</h1><p>请在 Windows 的「LocalFolderBridge」内检查配对状态，点击「开放配对」后回 Gemini 重新连接。已配对的连接请先在桌面端解除。</p>"""
    else:
        alert = (
            "<p class='alert'>还没有在电脑上确认，请先在桌面程序中输入下方数字。</p>" if retry else ""
        )
        section = f"""<h1>与这台电脑配对</h1><p>在 Windows 的「LocalFolderBridge」中输入下方数字，点击「确认配对」。</p>
        {alert}<div class="code" dir="ltr">{code[:4]} {code[4:]}</div>
        <p class="fine">有效期 5 分钟。只在自己的电脑上输入，请勿发到聊天中。此页不需要密码或 ngrok 令牌。</p>
        <p id="status" role="status">请先在电脑上确认，再点击下方按钮。</p>
        <form method="post" action="/finish" autocomplete="off"><input type="hidden" name="flow" value="{html.escape(nonce, quote=True)}">
        <button>已在电脑上确认，返回 Gemini →</button></form><script>{PAIR_SCRIPT}</script>"""
    result = HTMLResponse(
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8">"""
        + refresh
        + """
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>连接本地文件夹</title>
    <style>*{box-sizing:border-box}body{margin:0;background:#f4f6fb;color:#1b2340;font:16px/1.7 system-ui,'Microsoft YaHei',sans-serif}
    main{max-width:480px;margin:8vh auto;padding:36px;background:white;border:1px solid #dce2f1;border-radius:20px;box-shadow:0 10px 55px #24366b0a}
    b{color:#4056bd;font-size:14px}h1{font-size:26px;line-height:1.35;margin:14px 0}
    p{color:#48516d;font-size:15px}.code{font:bold clamp(24px,7vw,38px) Consolas,monospace;text-align:center;letter-spacing:4px;background:#eef2ff;padding:20px 8px;border-radius:10px;color:#293f99}
    [hidden]{display:none!important}button,a{display:block;width:100%;background:#344db7;color:white;border:none;padding:14px;font:inherit;cursor:pointer;border-radius:10px;text-align:center;text-decoration:none}
    button:hover{background:#223a9b}.fine{font-size:13px;color:#53617c}.alert{color:#9c3b0e}footer{margin-top:26px;padding-top:18px;border-top:1px solid #e0e5ef;font-size:13px;color:#53617c}
    @media(max-width:520px){main{margin:16px;padding:24px}}</style><main><b>Local Folders　/　Gemini</b>"""
        + section
        + """<footer>配对不会直接共享文件夹。之后由你在本机允许只读访问。路径和返回的内容会经过 ngrok 并发送给 Gemini。</footer></main></html>""",
        status_code=403 if origin_error else 400 if invalid else 409 if submitted else 200,
    )
    if nonce and code:
        result.headers["X-Internal-Pair-Page"] = "1"
    return result


def unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj or len(k) > 128:
            raise Refused("invalid_request")
        obj[k] = v
    return obj


def fields(body):
    return unique(
        parse_qsl(
            body.decode("utf-8"),
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=32,
            errors="strict",
        )
    )


async def read_limited(receive):
    data = bytearray()
    async with asyncio.timeout(10):
        while True:
            msg = await receive()
            if msg["type"] != "http.request":
                raise Refused("invalid_request")
            data.extend(msg.get("body", b""))
            if len(data) > MAX_BODY:
                raise Refused("invalid_request", 413)
            if not msg.get("more_body"):
                return bytes(data)


def only(h, name):
    values = [v for k, v in h if k == name]
    if len(values) > 1:
        raise Refused("invalid_request")
    return values[0].decode("ascii") if values else ""


class Gateway:
    def __init__(self, app, gate, host, hit, emit, timeline):
        self.app, self.gate, self.host, self.hit, self.emit = app, gate, host, hit, emit
        self.timeline = timeline
        self.pair = None
        self.probe = secrets.token_urlsafe(20)
        self.limits = {}
        self.stopped = False
        self.last_notice = 0.0

    def activate(self, origin, path=None):
        if self.stopped or self.pair is not None:
            raise RuntimeError("This endpoint is already active or stopped")
        self.pair = Pairing(origin, self.gate, self.emit, path=path)
        return self.pair

    def shutdown(self):
        self.stopped = True
        if self.pair:
            self.pair.stop()

    def budget(self, bucket, count):
        q = self.limits.setdefault(bucket, deque())
        t = time.monotonic()
        while q and q[0] + 60 <= t:
            q.popleft()
        if len(q) >= count:
            raise Refused("temporarily_unavailable", 429, "每分钟请求过多")
        q.append(t)

    def notice(self, action, label):
        now = time.monotonic()
        if now - self.last_notice >= 1.5:
            self.last_notice = now
            self.emit(action, label)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        span = self.timeline.begin(_ROUTES.get(scope.get("path")))
        try:
            return await self._http(scope, receive, send, span)
        finally:
            self.timeline.end(span)

    async def _http(self, scope, receive, send, span):
        sent = False

        async def guarded(message):
            nonlocal sent
            if message["type"] == "http.response.start":
                sent = True
                message = dict(message)
                original = message.get("headers", [])
                challenge_page = (b"x-internal-pair-page", b"1") in original
                headers = [
                    (k, v)
                    for k, v in original
                    if k not in (b"cache-control", b"pragma", b"x-internal-pair-page")
                ]
                # Chrome sends Origin: null on a non-CORS form POST under no-referrer.
                # Limit the form document to scheme/host/port, never its OAuth query.
                # Callback handoff, errors, token responses and MCP stay no-referrer.
                guard = PAIR_GUARD if challenge_page else GUARD
                headers.extend((k.lower().encode("ascii"), v.encode("ascii")) for k, v in guard.items())
                message["headers"] = headers
            with self.timeline.io(span, sending=True):
                await send(message)
            if message["type"] == "http.response.start":
                self.timeline.sent(span, message["status"], 0, False)
            elif message["type"] == "http.response.body":
                self.timeline.sent(span, None, len(message.get("body", b"")), not message.get("more_body"))

        try:
            result = await self.route(scope, receive, guarded, span)
        except Refused as exc:
            if sent:
                return
            if scope["path"] in ("/authorize", "/finish", "/token", "/register", "/revoke"):
                self.notice("连接请求未完成", exc.tag)
            result = (
                page(invalid=True)
                if scope["path"] in ("/authorize", "/finish")
                else JSONResponse({"error": exc.reason}, status_code=exc.status)
            )
        except (ValueError, TypeError, RecursionError, TimeoutError):
            if sent:
                return
            result = JSONResponse({"error": "invalid_request"}, status_code=400)
        except Exception as exc:  # noqa: BLE001 - sanitized public boundary
            self.notice("服务异常", type(exc).__name__)
            if sent:
                return
            result = JSONResponse({"error": "server_error"}, status_code=500)
        if result is not None:
            await result(scope, receive, guarded)

    async def route(self, scope, receive, send, span):
        pair = self.pair
        if self.stopped or pair is None or scope["client"][0] != "127.0.0.1":
            return Response(status_code=404)
        headers = scope["headers"]
        method, path, query = scope["method"], scope["path"], scope["query_string"]
        if len(query) > 8192 or (query and path != "/authorize"):
            return Response(status_code=400)
        public_host = pair.origin[8:]
        if only(headers, b"host").lower() not in (public_host, public_host + ":443"):
            return Response(status_code=421)
        # ngrok appends its own X-Forwarded-Proto. The listener only accepts HTTPS.
        proto = [v for k, v in headers if k == b"x-forwarded-proto"]
        if not proto or proto[-1].split(b",")[-1].strip().lower() != b"https":
            return Response(status_code=403)
        web_origin = only(headers, b"origin")
        if method == "POST" and path == "/finish" and web_origin != pair.origin:
            self.notice("配对页来源校验失败", "请在本机重新配对，并从 Gemini 打开新的页面")
            return page(origin_error=True)
        if web_origin and web_origin not in ("https://gemini.google.com", pair.origin):
            return Response(status_code=403)
        if only(headers, b"content-encoding"):
            return Response(status_code=415)
        if method in ("GET", "HEAD"):
            if path in (RESOURCE, RESOURCE + "/mcp", "/mcp" + RESOURCE):
                return JSONResponse(
                    pair.discovery(True), headers={"X-Local-Folders-Instance": self.probe}
                )
            if path in (METADATA, METADATA + "/mcp", "/mcp" + METADATA):
                return JSONResponse(pair.discovery())
            if method == "GET" and path == "/authorize":
                self.budget("begin", 24)
                return page(*pair.begin(fields(query)))
        if path not in ("/register", "/token", "/revoke", "/finish", "/mcp"):
            return Response(status_code=404)
        if method != "POST":
            return Response(status_code=405, headers={"Allow": "POST"})
        auth = only(headers, b"authorization")
        ctype = only(headers, b"content-type").split(";", 1)[0].strip().lower()
        if path == "/mcp":
            owner = pair.verify(auth)
            if not owner:
                self.budget("anonymous", 120)
                challenge = f'Bearer resource_metadata="{pair.origin}{RESOURCE}/mcp", scope="mcp"'
                if auth:
                    challenge += ', error="invalid_token"'
                return JSONResponse(
                    {"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": challenge}
                )
            if ctype != "application/json":
                return Response(status_code=415)
            self.budget("mcp", 300)
            with self.timeline.io(span):
                body = await read_limited(receive)
            if owner != pair.verify(auth):
                return Response(status_code=401)
            # The timeline retains only allowlisted operation names, never arbitrary inputs.
            tool = None
            try:
                obj = json.loads(body)
                method = obj.get("method") if isinstance(obj, dict) else None
                if method == "tools/call" and isinstance(obj.get("params"), dict):
                    tool = obj["params"].get("name")
            except (ValueError, RecursionError):
                method = None
            self.timeline.enter(span, method, tool)
            self.hit(method)
            incoming = dict(scope)
            incoming["headers"] = [
                (k, v)
                for k, v in headers
                if k in (b"content-type", b"accept", b"mcp-protocol-version", b"mcp-session-id")
            ]
            incoming["headers"].extend(
                [(b"host", self.host.encode()), (b"content-length", str(len(body)).encode())]
            )
            delivered = False

            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            cookie = OWNER.set(owner)
            try:
                await self.app(incoming, replay, send)
            finally:
                OWNER.reset(cookie)
            return None
        self.budget(path, 24 if path == "/register" else 60)
        if path == "/register":
            if ctype != "application/json":
                return Response(status_code=415)
            obj = json.loads((await read_limited(receive)).decode("utf-8"), object_pairs_hook=unique)
            if not isinstance(obj, dict):
                raise Refused("invalid_client_metadata")
            return JSONResponse(pair.register(obj), status_code=201)
        if ctype != "application/x-www-form-urlencoded":
            return Response(status_code=415)
        data = fields(await read_limited(receive))
        if path == "/finish":
            nonce = data.get("flow", "")
            automatic = only(headers, b"x-local-folders-pair") == "wait"
            deadline = time.monotonic() + 14
            disconnect = asyncio.create_task(receive()) if automatic else None
            try:
                while True:
                    redirect, code = pair.finish(nonce)
                    if redirect or not automatic:
                        break
                    if time.monotonic() >= deadline:
                        return JSONResponse({"status": "waiting"})
                    # A closed page must not consume the browser's authorization code.
                    done, _ = await asyncio.wait({disconnect}, timeout=0.35)
                    if done:
                        return Response(status_code=204)
                    if self.stopped:
                        raise Refused("temporarily_unavailable", 503)
            except Refused as exc:
                if exc.reason == "already_submitted":
                    return (
                        JSONResponse({"status": "submitted"}, status_code=409)
                        if automatic
                        else page(submitted=True)
                    )
                if automatic:
                    return JSONResponse({"status": "expired"}, status_code=410)
                raise
            finally:
                if disconnect is not None:
                    disconnect.cancel()
            if not redirect:
                return page(nonce, code, retry=True)
            if automatic:
                return JSONResponse({"status": "continue", "url": redirect})
            return page(jump=redirect)
        if path == "/revoke":
            pair.revoke(data, auth)
            return Response(status_code=200)
        if data.get("grant_type") == "authorization_code" and pair.status()[0] == "exchanging":
            self.emit("收到授权码交换请求", "正在验证客户端与授权码")
        return JSONResponse(pair.token(data, auth))
