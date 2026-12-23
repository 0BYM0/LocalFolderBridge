"""In-memory, time-limited read grants. Local decisions have no MCP endpoint."""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass, field

from session_access import SessionAccess
from delivery import task_number
from filesystem import Denied, Root, root_path, validate_root

MAX_GRANTS = 8

# Two full 30 s polls plus their 5 s guardrails, with room for retry/backoff.
LINK_GRACE_SECONDS = 90


def audience(meta):
    # Client hints are an extra restriction, never a substitute for the capability.
    values = []
    for key in ("openai/subject", "openai/session", "openai/organization"):
        val = (meta or {}).get(key)
        values.append(val if isinstance(val, str) and 0 < len(val) < 512 else "")
    if not any(values):
        return ""
    return hashlib.sha256(json.dumps(values).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Grant:
    parent = None
    visual_only = False
    root: Root
    audience: str = field(repr=False)
    key: str = field(repr=False)
    until: float
    approval_id: str | None = field(default=None, repr=False)
    progress: dict = field(default_factory=dict, repr=False, compare=False)
    report_number: int = field(default_factory=task_number, init=False, compare=False)


@dataclass
class Request:
    path: str
    audience: str = field(repr=False)
    request_id: str = field(repr=False)
    until: float
    tag: str
    status: str = "pending"
    error: Denied | None = None


class Permissions(SessionAccess):
    def __init__(self, emit=lambda *a: None, *, clock=time.monotonic, wait=20, minutes=60):
        self.lock = threading.Condition(threading.RLock())
        self.clock, self.emit, self.wait = clock, emit, wait
        self._grants: tuple[Grant, ...] = ()
        self._pending = self._pre = None
        self._pre_until = self._retry_after = 0
        self.minutes = minutes
        self._stopped = False
        self._link_deadline = None
        self._paused = False

    def observe_link(self, fresh, *, uncertain=False):
        """Expire first, including after sleep. A new poll never revives a grant."""
        with self.lock:
            self._expire()
            was_paused = self._paused
            if self.continuous:
                if fresh:
                    self._uncertain = False
                elif uncertain:
                    self._uncertain = True
            if fresh and not self._stopped:
                self._paused = False
                self._link_deadline = self.clock() + LINK_GRACE_SECONDS
            return was_paused

    def _allow_request(self):
        self._expire()
        if self._stopped:
            self._gone()
        if self._paused:
            raise Denied("reconnecting", "隧道正在恢复，旧授权已清空。请在显示就绪后重新申请。")

    def _expire(self):
        now = self.clock()
        if self._link_deadline is not None and now >= self._link_deadline:
            self._link_deadline = None
            self._paused = True
            self._revoke()
            self.emit("_access_paused")
        if self.continuous:
            self._expire_tasks(now)
            return
        if self._pre and now >= self._pre_until:
            self._pre = None
            self._pre_until = 0
            self.emit("预授权已过期")
        if self._pending and now >= self._pending.until:
            self._end_request(Denied("approval_timeout", "本机确认已超时。需要时请用户重新发起。"))
            self.emit("请求已超时")
        if any(now >= grant.until for grant in self._grants):
            self._replace(tuple(grant for grant in self._grants if now < grant.until))
            self._ended("expired")
            self.emit("部分目录授权已到期" if self._grants else "授权到期，已停止共享")

    def _end_request(self, error):
        if self._pending:
            self._pending.error = error
            self._pending.status = "denied"
            self._pending = None
            self.lock.notify_all()

    def _replace(self, grants):
        # Only called under the gate lock. In-flight readers can still hold an
        # expired Grant, so clear its private delivery summaries immediately.
        for old in self._grants:
            if not any(old is current for current in grants):
                self._forget(old)
                old.progress.clear()
        self._grants = grants

    def _retained(self, root, who):
        """Validate before changing anything. Only an explicit local add reaches here."""
        others = []
        path = root.path.casefold()
        for old in self._grants:
            # A matching folder can be reissued, never kept under a second key.
            # The applicant for a preauthorization is not known until first use.
            if old.root.identity == root.identity or old.root.path == root.path:
                if who is None or old.audience == who:
                    continue
                raise Denied("overlapping_root", "此目录已有其他来源的授权。请在电脑上先撤销对应授权。")
            previous = old.root.path.casefold()
            if path == previous or path.startswith(previous + "\\") or previous.startswith(path + "\\"):
                raise Denied("overlapping_root", "不能同时保留相同或互为上级、下级的目录，请在电脑上核对。")
            others.append(old)
        if len(others) >= MAX_GRANTS:
            raise Denied("grant_limit", f"已达到 {MAX_GRANTS} 个授权上限。请在电脑上先撤销不再使用的目录。")
        return tuple(others)

    def _local_add(self):
        if self._pre or self._pending:
            raise Denied("approval_pending", "请先在电脑上完成或取消正在等待的申请或预授权。")

    def _resume(self, path, who, approval_id):
        for grant in self._grants:
            if (grant.approval_id == approval_id and grant.audience == who
                    and grant.root.path == path):
                return grant
        return None

    def _grant(self, root, who, request_id, *, keep_existing):
        retained = self._retained(root, who) if keep_existing else ()
        lifetime = 60 * self.minutes
        grant = Grant(root, who, secrets.token_urlsafe(20), self.clock() + lifetime,
                      approval_id=request_id)
        self._replace((*retained, grant))
        self._pre = None
        self._pre_until = 0
        self.emit("本机已授权", root.path)
        return grant

    def _response(self, grant):
        return {
            "status": "ready",
            "folder_id": grant.key,
            "name": grant.root.path.rsplit("\\", 1)[-1],
            "mode": "read_only",
            "expires_in_seconds": max(0, round(grant.until - self.clock())),
            "next": "后续调用使用 folder_id 和相对路径。仅处理用户要求的文件。不要在答复中展示标识。",
        }

    def state(self):
        """Only for the local desktop UI."""
        with self.lock:
            self._expire()
            latest = self._grants[-1] if self._grants else None
            return latest, self._pending, self._pre, self._pre_until

    def grants(self):
        """Local snapshot in issue order. No remote listing of grants."""
        with self.lock:
            self._expire()
            return self._grants

    def cancel_preauthorization(self, root):
        """Ignore stale UI actions even if the user picked the same folder again."""
        with self.lock:
            self._expire()
            if root is None or self._pre is not root:
                return False
            self._pre = None
            self._pre_until = 0
            self.emit("已取消预授权")
            return True

    def preauthorize(self, path, *, keep_existing=False):
        if self.continuous:
            self._gone()
        with self.lock:
            self._allow_request()
            root = validate_root(path)
            self._allow_request()
            if keep_existing:
                self._local_add()
                self._retained(root, None)
            else:
                self._revoke()
            self._pre, self._pre_until = root, self.clock() + 300
            self.emit("等待同一路径的首次请求", root.path)

    def request(self, path, who, approval_id=""):
        path = root_path(path)
        if self.continuous:
            return self._open_task(path, who, approval_id)
        with self.lock:
            self._allow_request()
            if self.continuous:
                self._gone()
            # Only the request's own short-lived identifier can recover a lost response.
            if approval_id:
                approved = self._resume(path, who, approval_id)
                if approved:
                    return self._response(approved)
                if (
                    not self._pending
                    or self._pending.request_id != approval_id
                    or self._pending.audience != who
                    or self._pending.path != path
                ):
                    raise Denied("approval_ended", "这次请求已拒绝、超时或失效。请勿自动重复申请。")
                ticket = self._pending
            elif self._pre and self._pre.path == path:
                chosen = validate_root(path)
                self._allow_request()
                if not self._pre:
                    raise Denied("preauthorization_expired", "预授权已在核对目录时过期，请在电脑上重新选择。")
                if chosen != self._pre:
                    self._pre = None
                    self._pre_until = 0
                    raise Denied("changed_root", "预授权目标已经变化，请在本机重新选择。")
                # A replacing preauthorization already cleared old grants on the desktop.
                grant = self._grant(self._pre, who, None, keep_existing=True)
                return self._response(grant)
            else:
                if self._pre:
                    raise Denied(
                        "preauthorization_mismatch",
                        "申请路径与预授权目录不一致，未生成提示码。请用户在电脑点「复制提问示例」"
                        "提供原目录的完整路径（含大小写），子目录待打开后用相对路径访问。不要猜测路径。",
                    )
                if self._pending:
                    raise Denied(
                        "approval_pending",
                        "已有申请等待本机确认，未生成新提示码。请用户核对窗口。"
                        "若是原申请，确认后用原路径和原 approval_id 继续，否则先取消原申请。",
                    )
                if self.clock() < self._retry_after:
                    raise Denied("cooldown", "刚有请求被拒绝，请等待用户主动重试。")
                ticket = self._pending = Request(
                    path, who, secrets.token_urlsafe(16), self.clock() + 90, secrets.token_hex(2).upper()
                )
                self.emit("请求本机确认", path)
            deadline = time.monotonic() + self.wait
            while ticket.status == "pending":
                self._expire()
                remaining = min(deadline - time.monotonic(), ticket.until - self.clock())
                if ticket.status != "pending" or remaining <= 0:
                    break
                self.lock.wait(remaining)
            self._expire()
            if ticket.error:
                raise ticket.error
            approved = self._resume(path, who, ticket.request_id)
            if approved:
                return self._response(approved)
            if self._pending is ticket:
                return {
                    "status": "waiting_for_local_approval",
                    "approval_id": ticket.request_id,
                    "display_code": ticket.tag,
                    "seconds_left": max(0, int(ticket.until - self.clock())),
                    "next": "让用户核对电脑窗口的路径和四位提示码并点击允许。确认后用相同路径和 approval_id 再次调用 open_folder。此时尚未获得文件权限。",
                }
            self._gone()

    def decide(self, request_id, approved, *, keep_existing=False):
        """Local button callback only. Check first, then commit under the same lock."""
        with self.lock:
            self._expire()
            ticket = self._pending
            if not ticket or ticket.request_id != request_id or self._stopped:
                return False
            if not approved:
                self._end_request(Denied("declined", "用户已在本机拒绝。请停止访问。"))
                self._retry_after = self.clock() + 3
                self.emit("本机已拒绝")
                return False
            try:
                chosen = validate_root(ticket.path)
                self._expire()
                if ticket is not self._pending:
                    return False
                self._grant(chosen, ticket.audience, ticket.request_id, keep_existing=keep_existing)
            except Denied as err:
                self._end_request(err)
                self.emit("未授权", str(err))
                raise
            ticket.status = "ready"
            self._pending = None
            self.lock.notify_all()
            return True

    @staticmethod
    def _gone():
        raise Denied(
            "expired",
            "授权已结束、目录已切换或标识不属于本次对话。请停止读取，在用户明确要求时重新打开。",
        )

    def _find(self, key):
        if isinstance(key, str) and key.isascii():
            for grant in self._grants:
                if secrets.compare_digest(grant.key, key):
                    return grant
        return None

    def get(self, key, who):
        with self.lock:
            self._expire()
            if self.continuous and self.session_paused:
                self._gone()
            granted = self._find(key)
            if granted is None or granted.audience != who:
                self._gone()
            return granted

    def check(self, grant):
        with self.lock:
            self._expire()
            if self.session_paused or not any(current is grant for current in self._grants):
                self._gone()

    def _remove(self, grant):
        self._replace(tuple(g for g in self._grants if g is not grant))

    def revoke_one(self, key):
        """Revoke only the selected local grant, never any unrelated pending request."""
        with self.lock:
            self._expire()
            grant = self._find(key)
            if grant is None:
                return False
            self._remove(grant)
            # Pending paths are unapproved. Do not query the filesystem to match them.
            path = grant.root.path.casefold()
            if self._pending and (self._pending.path.casefold() == path or
                                  self._pending.path.casefold().startswith(path + "\\")):
                self._end_request(Denied("cancelled", "本机已撤销此目录，原申请同时失效。"))
            if self._pre and (
                self._pre.identity == grant.root.identity or self._pre.path.casefold() == path
            ):
                self.cancel_preauthorization(self._pre)
            self._ended("revoked")
            self.emit("本机已撤销此目录授权", grant.root.path)
            return True

    def _revoke(self):
        self._clear_session()
        self._end_request(Denied("cancelled", "本机已取消此次授权。"))
        self._replace(())
        self._pre = None
        self._pre_until = 0

    def revoke(self):
        with self.lock:
            self._revoke()
            self._ended("revoked")
            self.emit("已撤销所有文件夹授权")

    def stop(self):
        with self.lock:
            self._stopped = True
            self._link_deadline = None
            self._revoke()

    def close(self, key, who):
        with self.lock:
            self._remove(self.get(key, who))
            self._ended("model")
            if self.continuous:
                self.emit("任务已关闭", "主目录仍共享")
                return {"status": "closed", "scope": "task_only", "note": "PC sharing remains active."}
            self.emit("对话已关闭文件夹")
            return {"status": "closed"}
