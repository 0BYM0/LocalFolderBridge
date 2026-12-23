"""Small local connection log. Folder activity and raw messages never go to disk."""

import os
import re
import tempfile
import time
from collections import deque

from tunnel import CHECK_MESSAGES, HTTP_MESSAGES, RETRY_REASONS, USER_CONFIG, explain_retry

CONNECTION_LOG = USER_CONFIG.with_name("connections.log")
LABELS = {
    "ready": "隧道就绪",
    "recovered": "新轮询成功，连接已恢复",
    "paused": "90 秒未确认连接，已清空授权",
    "stopped": "已手动断开",
    "client_exit": "隧道客户端已退出",
    "worker_exit": "本机服务已退出",
    "startup_timeout": "首次连接超时",
    "failed": "连接失败或已停止，请查看窗口提示",
}
TRANSITIONS = {"_connected": "ready", "_access_paused": "paused", "_recovered": "recovered"}
TERMINAL = {message: f"end_{status}" for status, message in HTTP_MESSAGES.items()}
LABELS.update({TERMINAL[message]: message for message in HTTP_MESSAGES.values()})
TERMINAL.update({message: code for code, message in CHECK_MESSAGES.items()})
LABELS.update({code: "首次预检 · " + message for code, message in CHECK_MESSAGES.items()})


def _label(code):
    if code in LABELS:
        return LABELS[code]
    if code in RETRY_REASONS or re.fullmatch(r"http_[45][0-9]{2}", code):
        return "正在恢复 · " + explain_retry(code)
    return ""


def _category(kind, detail):
    if kind == "_recovering":
        return detail if detail in RETRY_REASONS or re.fullmatch(r"http_[45][0-9]{2}", detail) else "poll"
    if kind == "_ended":
        if not detail:
            return "stopped"
        if detail.startswith("隧道客户端已退出"):
            return "client_exit"
        if detail.startswith("本机服务已退出"):
            return "worker_exit"
        if detail.startswith("首次连接超时"):
            return "startup_timeout"
        return TERMINAL.get(detail, "failed")
    return TRANSITIONS.get(kind)


class ConnectionHistory:
    """Only fixed event codes and local timestamps, at most 100 lines."""

    def __init__(self, path):
        self.path = path
        self.entries = deque(maxlen=100)
        self.unavailable = False
        try:
            with path.open("rb") as f:
                for line in f.read(16384).decode("ascii", "replace").splitlines():
                    stamp, _, code = line.rpartition(" ")
                    if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", stamp) and _label(code):
                        self.entries.append((stamp, code))
        except FileNotFoundError:
            pass
        except OSError:
            self.unavailable = True

    def record(self, kind, detail=""):
        code = _category(kind, detail)
        if not code:
            return
        self.entries.append((time.strftime("%Y-%m-%d %H:%M:%S"), code))
        tmp = None
        try:
            self.path.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
                tmp = f.name
                for stamp, key in self.entries:
                    f.write(f"{stamp} {key}\n".encode("ascii"))
            os.replace(tmp, self.path)
            self.unavailable = False
        except OSError:
            self.unavailable = True
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def lines(self):
        return [stamp + "    " + _label(code) for stamp, code in reversed(self.entries)]
