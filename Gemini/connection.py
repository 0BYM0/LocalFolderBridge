"""Run one HTTPS-only ngrok SDK endpoint. No CLI, config file, incoming port or remote desktop."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import ngrok
import vault
from endpoint import LocalServer
from vault import SetupError

BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def health_client():
    try:
        ctx = ssl.create_default_context()
        if not ctx.check_hostname or ctx.verify_mode != ssl.CERT_REQUIRED:
            raise SetupError("HTTPS 证书验证不可用，已停止连接。")
        return urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=ctx))
    except (OSError, ValueError):
        raise SetupError("本机 HTTPS 组件不完整。请更换完整程序并运行离线自检。") from None


def public_check(origin, instance):
    """No auth or files in these two requests. Only a response from this process counts."""
    origin = vault.check_origin(origin)
    opener = health_client()
    common = {"Accept": "application/json", "User-Agent": "LocalFolders-Health/1"}
    meta = origin + "/.well-known/oauth-protected-resource/mcp"
    try:
        with opener.open(urllib.request.Request(meta, headers=common), timeout=6) as r:
            if r.status != 200 or r.headers.get("X-Local-Folders-Instance") != instance:
                return "unknown"
            if json.loads(r.read(8192))["resource"] != origin + "/mcp":
                return "mismatch"
        try:
            with opener.open(
                urllib.request.Request(
                    origin + "/mcp", data=b"{}", headers={**common, "Content-Type": "application/json"}
                ),
                timeout=6,
            ) as r:
                return "mismatch"
        except urllib.error.HTTPError as exc:
            with exc:
                if exc.code == 401 and meta in exc.headers.get("WWW-Authenticate", ""):
                    return "ok"
                if exc.code in (421, 403, 404):
                    return "mismatch"
    except (OSError, ValueError, KeyError, TypeError, TimeoutError):
        pass
    return "unknown"


def explain(exc):
    # SDK errors can include plaintext credentials, URLs and other sensitive information.
    # Never display an exception from it, even when the connection fails immediately.
    if isinstance(exc, SetupError):
        return str(exc)
    detail = str(exc)
    match = re.search(r"\bERR_NGROK_(\d{2,6})\b", detail)
    if match:
        number = match.group(1)
        prefix = "ERR_NGROK_" + number + "　"
        if number in {"105", "106", "107", "4018", "1080"}:
            return prefix + "请确认 ngrok 邮箱已验证，并重新复制 Your Authtoken。"
        if number in {"108", "334", "3200"}:
            return prefix + "请检查这个账号是否已有其他隧道或端点占用额度或域名。"
        if number in {"9040", "9080", "9003", "9042"}:
            return prefix + "ngrok 拒绝了当前网络或账号的连接。请查看官方错误说明。"
        return prefix + "ngrok 未允许连接，请在 ngrok 控制台核对账号状态和可用额度。"
    if isinstance(exc, TimeoutError) or re.search(
        r"tls|dns|timeout|timed out|connect|socket|certificate", detail, re.IGNORECASE
    ):
        return "未能连通 ngrok 服务。请检查网络能否访问 connect.ngrok-agent.com 的 443 端口，再重试。"
    return "无法启动连接（" + type(exc).__name__ + "）。请先运行离线自检，并检查 ngrok 账号和网络。"


class Connection:
    def __init__(self, emit, *, path=vault.BINDING, public_path=vault.PUBLIC, builder=None, probe=None):
        self.emit = emit
        self.server = LocalServer(emit)
        self.connected = threading.Event()
        self.stop_event = threading.Event()
        self.lost = threading.Event()
        self.pair = None
        self.url = ""
        self.checked = False
        self.path, self.public_path = path, public_path
        self.builder = builder or ngrok.SessionBuilder
        self.probe = probe or public_check
        self.thread = None
        self.last_beat = None
        self.first_beat_deadline = None

    @property
    def heartbeat_unconfirmed(self):
        """Missing a first callback is inconclusive. Warn without assuming a failed link."""
        return (
            self.connected.is_set() and self.last_beat is None
            and self.first_beat_deadline is not None and time.monotonic() >= self.first_beat_deadline
        )

    def start(self, key):
        vault.check_token(key)
        self.thread = threading.Thread(target=self._run, args=(key,), daemon=True)
        self.thread.start()

    def _run(self, key):
        err = ""
        try:
            logging.getLogger("ngrok").disabled = True
            self.emit("_phase", "正在启动本机只读服务")
            health_client()  # Check the TLS runtime before opening a public listener.
            self.server.start()
            if self.stop_event.is_set():
                return
            asyncio.run(self._open(key))
        except Exception as exc:  # noqa: BLE001 - scrub all tunnel errors
            err = explain(exc)
        finally:
            self.connected.clear()
            self.server.gate.stop()
            try:
                self.server.stop()
            except (OSError, RuntimeError):
                err = "本机服务退出时遇到错误。已撤销授权，请关闭并重新打开程序。"
            with contextlib.suppress(Exception):
                import documents
                documents.shutdown_workers()
            if self.public_path:
                with contextlib.suppress(OSError, UnicodeError):
                    if (
                        self.url and self.public_path.is_file()
                        and self.public_path.stat().st_size <= 512
                        and self.public_path.read_text("ascii").strip() == self.url
                    ):
                        vault.forget(self.public_path)
            if self.lost.is_set() and not self.stop_event.is_set():
                err = "ngrok 连接中断，已撤销临时授权。请重新连接。"
            self.emit("_ended", "" if self.stop_event.is_set() else err)

    def _drop(self, *unused):
        # Called on the SDK's worker thread. Do not log the SDK's diagnostic payload.
        if not self.stop_event.is_set():
            self.lost.set()
            self.connected.clear()
            self.server.gate.stop()

    def _beat(self, *unused):
        self.last_beat = time.monotonic()
        gate = self.server.gate
        if gate.continuous and self.connected.is_set():
            gate.confirm_heartbeat()

    def _check_local_server(self):
        if not self.server.thread or not self.server.thread.is_alive():
            self.connected.clear()
            self.server.gate.stop()
            raise SetupError("本机文件服务已退出，已撤销临时授权。请重新连接。")

    async def _pending(self, func, timeout):
        task = asyncio.ensure_future(func)
        end = time.monotonic() + timeout
        try:
            while not task.done():
                if self.stop_event.is_set() or self.lost.is_set():
                    return None
                self._check_local_server()
                if time.monotonic() > end:
                    raise TimeoutError()
                await asyncio.wait({task}, timeout=0.18)
            return task.result()
        finally:
            if not task.done():
                task.cancel()

    async def _open(self, key):
        session = listener = None
        try:
            self.emit("_phase", "正在通过 ngrok 建立 HTTPS 连接")
            builder = self.builder().authtoken(key)
            builder = builder.handle_disconnection(self._drop).handle_heartbeat(self._beat)
            session = await self._pending(builder.connect(), 28)
            if not session or self.stop_event.is_set() or self.lost.is_set():
                return
            self.emit("_phase", "正在获取账号的固定地址")
            endpoint = session.http_endpoint().scheme("https")
            listener = await self._pending(endpoint.listen_and_forward(self.server.address), 24)
            if not listener or self.stop_event.is_set() or self.lost.is_set():
                return
            origin = vault.check_origin(listener.url().rstrip("/"))
            self.url = origin + "/mcp"
            self.pair = self.server.app.activate(origin, self.path)
            if self.server.gate.continuous and not self.pair.bound:
                raise SetupError("持续只读需要已有的有效配对，请先在逐次确认模式完成配对。")
            self.emit("_phase", "正在从公网核实地址与匿名访问限制")
            result = await self._pending(
                asyncio.to_thread(self.probe, origin, self.server.app.probe), 16
            )
            if self.stop_event.is_set() or self.lost.is_set():
                return
            self._check_local_server()
            if result == "mismatch":
                raise SetupError("外部地址的认证检查未通过。连接已停止，请检查域名是否指向本程序。")
            self.checked = result == "ok"
            if self.server.gate.continuous and not self.checked:
                raise SetupError("公网地址和认证状态尚未核实，未共享。请检查网络后再连接。")
            if self.public_path:
                vault.publish(origin, self.public_path)
            if self.stop_event.is_set() or self.lost.is_set():
                return
            self.first_beat_deadline = time.monotonic() + 120
            if self.server.gate.continuous:
                from filesystem import Denied
                try:
                    self.server.gate.activate_session()
                    self.server.gate.confirm_heartbeat()
                except Denied:
                    raise SetupError("原配对或共享目录已变化，请重新核实并选择。") from None
            self.connected.set()
            self.emit("_connected")
            while not self.stop_event.is_set() and not self.lost.is_set():
                await asyncio.sleep(0.18)
                self._check_local_server()
                if self.server.gate.continuous and self.heartbeat_unconfirmed:
                    self._drop()
                if self.last_beat is not None and time.monotonic() - self.last_beat > 120:
                    self._drop()
        finally:
            self.connected.clear()
            self.server.app.shutdown()
            for resource in (listener, session):
                if resource is not None:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(resource.close(), timeout=3)

    def stop(self):
        self.stop_event.set()
        self.connected.clear()
        self.server.gate.stop()
        if self.server.app:
            self.server.app.shutdown()
