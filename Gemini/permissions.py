"""In-memory, time-limited read grants. Local decisions have no MCP endpoint."""

from __future__ import annotations

import secrets
from contextlib import contextmanager
import threading
import time
from dataclasses import dataclass, field

from session_access import SessionAccess
from delivery import task_number
from filesystem import Denied, Root, root_path, validate_root

MAX_GRANTS = 8
TASK_IDLE = 120
TASK_MAX = 900


@dataclass
class TaskLease:
    idle_until: float


@dataclass(frozen=True)
class Grant:
    parent = None
    visual_only = False
    root: Root
    audience: str = field(repr=False)
    key: str = field(repr=False)
    until: float
    chat: bool = False
    approval_id: str | None = field(default=None, repr=False)
    task: TaskLease | None = field(default=None, repr=False, compare=False)
    progress: dict = field(default_factory=dict, repr=False, compare=False)
    report_number: int = field(default_factory=task_number, init=False, compare=False)

    @property
    def deadline(self):
        return min(self.until, self.task.idle_until) if self.task else self.until


@dataclass
class Request:
    path: str
    audience: str = field(repr=False)
    request_id: str = field(repr=False)
    until: float
    tag: str
    status: str = "pending"
    error: Denied | None = None
    batch: tuple[str, ...] = ()
    issued: tuple[Grant, ...] = field(default=(), repr=False)


class Permissions(SessionAccess):
    def __init__(self, emit=lambda *a: None, *, clock=time.monotonic, wait=20, minutes=60):
        self.lock = threading.Condition(threading.RLock())
        self.clock, self.emit, self.wait = clock, emit, wait
        self._grants: tuple[Grant, ...] = ()
        self._pending = self._pre = None
        self._pre_until = self._retry_after = 0
        self.minutes = minutes
        self._stopped = False
        self._paired_only = False
        self._owner = None
        self._recent = {}
        self._batch = None

    def confirm_heartbeat(self):
        with self.lock:
            self._expire()
            if self._roots and not self._stopped:
                self._uncertain = False
                self._health_limit = self.clock() + 120

    def bind(self, owner):
        with self.lock:
            # Loading the existing pairing is the first bind after the local draft.
            if self.continuous and self._draft and owner and not self._session_bound:
                self._session_bound = True
            else:
                self._revoke()
            self._paired_only = True
            self._owner = owner

    def _allow_request(self):
        self._expire()
        if self._stopped or (self._paired_only and not self._owner):
            self._gone()

    def _expire(self):
        now = self.clock()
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
        expired = [g for g in self._grants if now >= g.deadline]
        if expired:
            self._replace(tuple(g for g in self._grants if now < g.deadline))
            self._ended("idle" if all(g.task and now < g.until for g in expired) else "expired")
            for grant in expired:
                if grant.task:
                    self.emit("任务空闲自动关闭" if now < grant.until else "任务到期自动关闭", grant.root.path)
            if any(not g.task for g in expired):
                self.emit("部分目录授权已到期" if self._grants else "授权到期，已停止共享")

    def completed(self, grant):
        """Only a successful operation can refresh inactivity. The hard deadline never moves."""
        with self.lock:
            self.check(grant)
            if self.continuous:
                return
            if grant.task:
                now = self.clock()
                if now >= grant.deadline:
                    self._expire()
                    self._gone()
                grant.task.idle_until = now + TASK_IDLE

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

    def _grant(self, root, who, request_id, *, keep_existing, chat=False, task=False):
        retained = self._retained(root, who) if keep_existing else ()
        now = self.clock()
        lifetime = TASK_MAX if task else (900 if chat else 60 * self.minutes)
        grant = Grant(root, who, secrets.token_urlsafe(20), now + lifetime,
                      chat=chat, approval_id=request_id, task=TaskLease(now + TASK_IDLE) if task else None)
        self._replace((*retained, grant))
        self._pre = None
        self._pre_until = 0
        self.emit("任务只读已授权" if task else ("本机已开启 Chat 只读共享" if chat else "本机已授权"), root.path)
        return grant

    def share_chat(self, path, *, keep_existing=False):
        """Desktop consent only. Never install this grant on an unpaired connection."""
        with self.lock:
            self._expire()
            if self.continuous or self._stopped or not self._owner:
                self._gone()
            root = validate_root(path)
            self._expire()
            if keep_existing:
                self._local_add()
            else:
                self._revoke()
            self._grant(root, self._owner, None, keep_existing=keep_existing, chat=True)

    def chat_grant(self, path, who):
        """Match the explicit desktop grant without creating or extending access."""
        path = root_path(path)
        if self.continuous:
            return self._issue((path,), who)[0]
        with self.lock:
            self._expire()
            if self.continuous:
                self._gone()
            for grant in self._grants:
                if (grant.chat and who == grant.audience == self._owner
                        and grant.root.path == path):
                    return grant
            raise Denied(
                "not_shared",
                "No matching Chat share. Ask the user to select Chat 只读共享 on the PC. "
                "Do not try other paths or request a different permission.",
            )

    def _response(self, grant):
        return {
            "status": "ready",
            "folder_id": grant.key,
            "name": grant.root.path.rsplit("\\", 1)[-1],
            "mode": "read_only",
            "expires_in_seconds": max(0, round(grant.deadline - self.clock())),
            **({"task": True, "idle_seconds": TASK_IDLE} if grant.task else {}),
            "next": ("First call list_files with this folder_id. Inspect names before searching. Continue with "
                     "separate reads as needed. Never open again. Call close_folder before answering.")
                    if grant.task else "后续调用使用 folder_id 和相对路径。仅处理用户要求的文件。不要在答复中展示标识。",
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

    @contextmanager
    def batch(self, paths, who, request_id):
        """A single local decision for an explicitly enumerated set, no remote handles."""
        paths = tuple(root_path(p) for p in paths)
        if not 1 <= len(paths) <= 2 or len(set(p.casefold() for p in paths)) != len(paths):
            raise Denied("invalid_input", "Supply one or two distinct folders.")
        if self.continuous:
            from contextlib import ExitStack
            with self.lock:
                now = self.clock()
                self._recent = {k:v for k,v in self._recent.items() if now < v}
                key = (who, request_id)
                if key in self._recent:
                    raise Denied("duplicate", "Batch already attempted. Do not replay.")
                if len(self._recent) >= 64:
                    raise Denied("busy", "Too many recent tasks.")
                self._recent[key] = now + 300
            grants = self._issue(paths, who)
            try:
                with ExitStack() as stack:
                    for g in grants:
                        stack.enter_context(self.reading(g, temporary=True))
                    yield grants
            finally:
                with self.lock:
                    for g in grants:
                        self._remove(g)
                    self._ended("batch")
                    self.emit("批次已自动关闭", "仅释放本批任务")
            return
        with self.lock:
            self._allow_request()
            if not who or who != self._owner:
                self._gone()
            now = self.clock()
            self._recent = {k:v for k,v in self._recent.items() if now < v}
            key = (who, request_id)
            if key in self._recent:
                raise Denied("duplicate", "Already attempted. Do not retry or request access again.")
            if self._batch or self._grants or self._pending or self._pre or now < self._retry_after:
                raise Denied("busy", "Existing access or request. Do not re-open. Finish it locally first.")
            if len(self._recent) >= 64:
                raise Denied("busy", "Too many recent tasks.")
            self._recent[key] = now + 300
            ticket = Request(paths[0], who, secrets.token_urlsafe(16), now + self.wait,
                             secrets.token_hex(2).upper(), batch=paths)
            self._batch = self._pending = ticket
        try:
            with self.lock:
                self.emit("一次读取申请", " · ".join(paths))
                deadline = time.monotonic() + self.wait
                while self._pending is ticket:
                    remaining = min(deadline - time.monotonic(), ticket.until - self.clock())
                    if remaining <= 0:
                        self._end_request(Denied("approval_timeout", "Batch expired. No automatic retry."))
                        break
                    self.lock.wait(remaining)
                if ticket.error:
                    raise ticket.error
                if not ticket.issued:
                    self._gone()
                for g in ticket.issued:
                    self.check(g)
            yield ticket.issued
            with self.lock:
                for g in ticket.issued:
                    self.check(g)
        finally:
            with self.lock:
                if self._pending is ticket:
                    self._end_request(Denied("cancelled", "Batch cancelled."))
                for g in ticket.issued:
                    self._remove(g)
                self._batch = None
                if ticket.issued:
                    self._ended("batch")
                    self.emit("批次已自动关闭", str(len(ticket.issued)) + " 个目录")

    def request(self, path, who, approval_id="", *, remote=False):
        path = root_path(path)
        if self.continuous:
            return self._open_task(path, who, approval_id)
        with self.lock:
            self._expire()
            if self._stopped or (self._paired_only and (not self._owner or self._owner != who)):
                self._gone()
            if self.continuous:
                self._gone()
            if self._batch:
                raise Denied("busy", "One-time batch in progress. Do not request access again.")
            if remote and not approval_id and not self._pre and any(
                g.audience == who and g.root.path.casefold() == path.casefold() for g in self._grants
            ):
                raise Denied("reuse_required", "Do not open again. Use the original folder_id or resume "
                             "with the original approval_id. If unavailable ask the user to revoke locally.")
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
                        "busy",
                        "申请路径与预授权目录不一致，未生成提示码。请用户在电脑点「复制英文提问」"
                        "提供原目录的完整路径（含大小写），子目录待打开后用相对路径访问。不要猜测路径。",
                    )
                if self._pending:
                    raise Denied(
                        "busy",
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

    def decide(self, request_id, approved, *, keep_existing=False, task=False):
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
                if ticket.batch:
                    roots = tuple(validate_root(p) for p in ticket.batch)
                    self._expire()
                    if self._pending is not ticket or self._batch is not ticket:
                        return False
                    if self._grants or self._pre or self._owner != ticket.audience:
                        self._gone()
                    if len(roots) == 2:
                        a, b = roots
                        x, y = a.path.casefold() + "\\", b.path.casefold() + "\\"
                        if a.identity == b.identity or x.startswith(y) or y.startswith(x):
                            raise Denied("overlapping_root", "批次目录不能重复或相互包含。")
                    end = self.clock() + 90
                    ticket.issued = tuple(Grant(r, ticket.audience, secrets.token_urlsafe(20), end)
                                          for r in roots)
                    self._replace(ticket.issued)
                    self._pending = None
                    ticket.status = "ready"
                    self.lock.notify_all()
                    self.emit("一次读取已批准", str(len(roots)) + " 个目录")
                    return True
                chosen = validate_root(ticket.path)
                self._expire()
                if ticket is not self._pending:
                    return False
                self._grant(chosen, ticket.audience, ticket.request_id, keep_existing=keep_existing, task=task)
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
            "授权已结束、目录已切换或标识不属于当前连接。请停止读取，在用户明确要求时重新打开。",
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
