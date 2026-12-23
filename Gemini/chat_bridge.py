"""Opt-in, local-only communication with the Gemini Chat side panel.

No OAuth or tunnel forwarding here. The client generates an independent, high
entropy session identifier in memory for each request for desktop consent.
The public extension identifier and the turn labels are not credentials.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import threading
import time
from dataclasses import replace

import chat_packets as packets
import excerpts
from filesystem import Denied, rel_path
from gateway import GUARD, only, read_limited, unique
from loopback import Loopback
from pairing import Refused
from permissions import Permissions
from starlette.responses import JSONResponse

PORT = 47843
EXTENSION = "chrome-extension://kbkdjekbgokiigbgnkkecnjgjdoljham"
SESSION = re.compile("[a-f0-9]{64}")
OPERATIONS = {
    "file": {"op", "name"},
    "browse": {"op","id"},
    "subset": {"op", "ids"},
    "snapshot": {"op"}, "refresh": {"op"}, "resume": {"op", "key"},
    "request": {"op", "path"}, "close": {"op"}, "status": {"op"}, "catalog": {"op"},
    "index": {"op"}, "direct": {"op", "ids"}, "next": {"op", "reply"},
}
LAYER_ACTIONS = {"browse", "refresh", "file", "index", "direct", "subset"}
IDLE = 90


def invalid():
    raise Denied("invalid", "请求不符合当前版本的格式，请刷新扩展后重试。")


class _Watch:
    def __init__(self, gate, grant):
        self.gate, self.grant = gate, grant

    def is_set(self):
        self.gate.check(self.grant)
        return False


class Desk:
    """One pending OR active client. Only the local Tk window can approve it."""

    def __init__(self, emit=lambda *a: None, clock=time.monotonic):
        self.gate = Permissions(emit, clock=clock, wait=0, minutes=60)
        self.work = threading.Lock()
        self.last = clock()
        self.grant = self.catalog = self.packet = None
        self.revision = ""

    def decide(self, request_id, allowed, minutes):
        """Only Tk chooses the deadline. Never trust a duration from HTTP."""
        with self.gate.lock:
            _, ticket = self.tick()
            if not ticket or ticket.request_id != request_id:
                return False
            if allowed:
                if type(minutes) is not int or not 1 <= minutes <= 1440:
                    raise Denied("duration", "请输入 1 至 1440 之间的整数分钟。")
                self.gate.minutes = minutes
            return self.gate.decide(request_id, allowed)

    def tick(self):
        with self.gate.lock:
            grant, ticket, _, _ = self.gate.state()
            if ticket and self.gate.clock() - self.last >= IDLE:
                self.gate.revoke()
                grant = ticket = None
            if grant is not self.grant:
                self.grant, self.catalog, self.packet = grant, None, None
                self.revision = ""
            return grant, ticket

    def dispatch(self, who, data):
        if not isinstance(who, str) or not SESSION.fullmatch(who):
            invalid()
        if not isinstance(data, dict) or not isinstance(data.get("op"), str):
            invalid()
        op = data["op"]
        if op not in OPERATIONS:
            invalid()
        fields = OPERATIONS[op]
        if op in LAYER_ACTIONS and "revision" in data:
            fields = fields | {"revision"}
        if set(data) != fields:
            invalid()
        with self.gate.lock:
            grant, ticket = self.tick()
            if op == "request":
                if grant or ticket:
                    raise Denied("busy", "已有请求或授权。请在电脑上先结束前一份共享。")
                # Only lexical checks here. Never wait for a desktop decision in the HTTP thread.
                self.gate.request(data["path"], who)
                grant, ticket, _, _ = self.gate.state()
            visitor = grant or ticket
            if not visitor or not secrets.compare_digest(visitor.audience, who):
                if op in ("status", "close"):
                    return {"state": "closed"}
                self.gate._gone()
            self.last = self.gate.clock()
            if op == "close":
                self.gate.revoke()
                self.tick()
                return {"state": "closed"}
            if op in ("status", "request"):
                if ticket:
                    return {"state": "waiting", "tag": ticket.tag}
                return {"state": "ready", "seconds": max(0, int(grant.until - self.last))}
            if not grant:
                self.gate._gone()
            # Legacy panels use catalog. Once a panel asks for a snapshot,
            # stale callbacks cannot reinterpret its numbers in another layer.
            if op in LAYER_ACTIONS and data.get("revision", "") != self.revision:
                raise Denied("stale", "当前清单已改变，请重新打开侧栏并核对文件。")
            if not self.work.acquire(False):
                raise Denied("busy", "上一次处理还没有结束。")
            catalog, packet = self.catalog, self.packet
        try:
            watch = _Watch(self.gate, grant)
            watch.is_set()
            if op in ("catalog", "snapshot", "browse", "refresh"):
                if op == "browse":
                    n = data["id"]
                    if (catalog is None or type(n) is not int or not 0 <= n <= len(catalog.folders)
                            or (not n and not catalog.folder)):
                        invalid()
                    folder = catalog.folders[n-1] if n else catalog.folder.rpartition("/")[0]
                    catalog = excerpts.catalog_for_root(grant.root, watch, layer=True, folder=folder)
                elif op == "refresh":
                    if catalog is None:
                        invalid()
                    catalog = excerpts.catalog_for_root(grant.root, watch, layer=True, folder=catalog.folder)
                elif catalog is None:
                    catalog = excerpts.catalog_for_root(grant.root, watch, layer=True)
                with self.gate.lock:
                    self.gate.check(grant)
                    self.catalog = catalog
                    if op != "catalog":
                        self.packet = None
                        if self.revision or op == "snapshot":
                            self.revision = secrets.token_hex(16)
                    return {"paths": list(catalog.paths), "limited": catalog.limited,
                            "folder": catalog.folder, "folders": list(catalog.folders),
                            "revision": self.revision}
            if catalog is None:
                invalid()
            if op == "subset":
                ids = data["ids"]
                if not (
                    type(ids) is list and 1 <= len(ids) <= len(catalog.paths)
                    and all(type(n) is int and 1 <= n <= len(catalog.paths) for n in ids)
                    and len(ids) == len(set(ids))
                ):
                    invalid()
                scope = tuple(catalog.paths[i - 1] for i in ids)
                subset = catalog.subset(scope)
                outcome = packets.index(subset, scope=subset)
            elif op == "index":
                outcome = packets.index(catalog, scope=catalog, whole=True)
            elif op == "file":
                # Explicit trusted-panel action only. Never parse names from replies.
                name = rel_path(data["name"], file=True)
                path = rel_path("/".join(filter(None, (catalog.folder, name))), file=True)
                outcome = packets.direct(excerpts.Catalog(grant.root, (path,), False), [1], watch)
            elif op == "direct":
                outcome = packets.direct(catalog, data["ids"], watch)
            else:
                if not packet or packet.catalog.root != catalog.root:
                    invalid()
                if op == "resume":
                    key = data["key"]
                    if (not isinstance(key, str) or not key.isascii() or not packet.resume_key
                            or not secrets.compare_digest(packet.resume_key, key)):
                        invalid()
                    outcome = packets.resume(packet, watch)
                else:
                    outcome = packets.follow(packet.catalog, packet, data["reply"], watch)
            with self.gate.lock:
                self.gate.check(grant)
                self.packet = replace(outcome, text="")  # No document text in the session state.
                self.gate.emit("本地侧栏", "生成文件清单" if op in ("index", "subset") else "返回预览")
                return {"text": outcome.text, "token": outcome.token, "step": outcome.step,
                        "listing": outcome.listing, "resume": outcome.resume_key}
        finally:
            self.work.release()


class _Endpoint:
    def __init__(self, desk, host):
        self.desk, self.host = desk, host
        self.stopped = False

    def shutdown(self):
        self.stopped = True
        self.desk.gate.stop()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        try:
            headers = scope["headers"]
            if (
                self.stopped or scope["type"] != "http" or scope["method"] != "POST"
                or scope.get("raw_path") != b"/chat" or scope["query_string"]
                or not scope.get("client") or scope["client"][0] != "127.0.0.1"
                or only(headers, b"host") != self.host
                or only(headers, b"origin") != EXTENSION
                or only(headers, b"content-type") != "application/json"
                or any(k.startswith((b"x-forwarded-", b"forwarded", b"transfer-encoding",
                                     b"cookie", b"authorization", b"content-encoding")) for k, _ in headers)
            ):
                raise ValueError
            who = only(headers, b"x-folder-session")
            length = int(only(headers, b"content-length"))
            if not SESSION.fullmatch(who) or not 0 < length <= 8192:
                raise ValueError
            raw = await read_limited(receive)
            if len(raw) != length:
                raise ValueError
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
            value = await asyncio.to_thread(self.desk.dispatch, who, data)
            response = JSONResponse(value, headers=GUARD)
        except Denied as ex:
            response = JSONResponse({"error": str(ex), "code": ex.code}, 409, headers=GUARD)
        except (KeyError, ValueError, Refused, TypeError, TimeoutError, RecursionError):
            response = JSONResponse({"error": "本机拒绝了该请求。"}, 403, headers=GUARD)
        except Exception:  # Parser and OS errors may contain private absolute paths.
            response = JSONResponse({"error": "本机处理失败，请检查共享。"}, 500, headers=GUARD)
        await response(scope, receive, send)


class ChatServer(Loopback):
    def __init__(self, emit=lambda *a: None, *, port=PORT):
        super().__init__(port)
        self.desk = Desk(emit)
        self.gate = self.desk.gate

    def make_app(self):
        return _Endpoint(self.desk, self.address[7:])
