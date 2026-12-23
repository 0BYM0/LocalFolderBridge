"""Private tunnel supervision. Never pass an API key in argv or write it to YAML."""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import win32crypt
import win32job
from endpoint import KEY_HEADER, LocalServer

CLIENT_HASH = "c1a06b0ee0f6f5c50eef66069d97a1936188420717f20f9461e39d5f127932a4"
DEMO_ID = "tunnel_" + "2" * 32
USER_CONFIG = Path(os.environ["LOCALAPPDATA"]) / "LocalFolderBridge" / "Tunnel" / "connection.dpapi"
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
CLIENT_FILE = BASE_DIR / "vendor" / "tunnel-client.exe"
SAFE_ENV = {
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "HOMEDRIVE",
    "HOMEPATH",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "COMSPEC",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
}


class TunnelError(Exception):
    pass


def validate_tunnel_id(tid):
    if not isinstance(tid, str) or not re.fullmatch(r"tunnel_[a-zA-Z0-9_-]{10,140}", tid) or tid == DEMO_ID:
        raise TunnelError("请填入平台上完整的隧道 ID，以 tunnel_ 开头。")


def validate_login(tid, key):
    validate_tunnel_id(tid)
    if not isinstance(key, str) or not re.fullmatch(r"sk-[A-Za-z0-9._-]{15,600}", key) or key.lower().startswith(
        ("sk-admin", "sk-org-admin")
    ):
        raise TunnelError("请填入隧道运行密钥，以 sk- 开头。不要使用管理员密钥。")


def remember(tid, key, path=USER_CONFIG):
    validate_login(tid, key)
    encrypted = win32crypt.CryptProtectData(
        json.dumps([tid, key]).encode("utf-8"), "LocalFolderBridge Tunnel", None, None, None, 1
    )
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fp:
            temp = Path(fp.name)
            fp.write(encrypted)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(temp, path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def recall(path=USER_CONFIG):
    if not path.is_file() or path.stat().st_size > 16384:
        return "", ""
    _, plain = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)
    login = json.loads(plain)
    if not isinstance(login, list) or len(login) != 2:
        raise TunnelError("已保存的连接格式不正确。")
    tid, key = login
    validate_login(tid, key)
    return tid, key


def forget(path=USER_CONFIG):
    path.unlink(missing_ok=True)


def verify_client():
    if not CLIENT_FILE.is_file():
        raise TunnelError("未找到官方隧道客户端，请恢复完整程序。")
    with CLIENT_FILE.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != CLIENT_HASH:
            raise TunnelError("官方客户端校验未通过。已停止，未发送密钥。")


def windows_proxy():
    """Honor an enabled static Windows HTTPS proxy and exclusions, without modifying Windows."""
    host = "api.openai.com"
    try:
        if os.getenv("HTTPS_PROXY") or urllib.request.proxy_bypass_environment(host):
            return ""
        if urllib.request.proxy_bypass_registry(host):
            return ""
        value = urllib.request.getproxies_registry().get("https", "").strip()
        if not value or any(c.isspace() or ord(c) < 32 for c in value):
            return ""
        address = urlsplit(value)
        if (
            address.scheme not in {"http", "https"}
            or not address.hostname
            or address.port == 0
            or address.username is not None
            or address.password is not None
            or address.query
            or address.fragment
            or address.path not in ("", "/")
            or "\\" in value
        ):
            return ""
        return address.scheme + "://" + address.netloc
    except (AttributeError, OSError, ValueError, TypeError):
        return ""


def child_env(key, local_key, *, offline=False):
    env = {n: v for n, v in os.environ.items() if n.upper() in SAFE_ENV}
    if offline:
        env = {k: v for k, v in env.items() if not k.upper().endswith("_PROXY")}
    elif proxy := windows_proxy():
        # Passed by reference solely to the OpenAI control plane. Local MCP stays direct.
        env["FOLDERBRIDGE_WINDOWS_PROXY"] = proxy
    env.update(CONTROL_PLANE_API_KEY=key, FOLDERBRIDGE_HEADER=local_key)
    return env


def profile(folder, url, tid):
    """Only loopback addresses and env references are placed in this temporary file."""
    if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}/mcp", url):
        raise TunnelError("本机地址无效。")
    if not re.fullmatch(r"tunnel_[a-zA-Z0-9_-]{10,140}", tid):
        raise TunnelError("隧道 ID 无效。")
    health = folder / "health.url"
    (folder / "bridge.yaml").write_text(
        f'''config_version: 1
control_plane:
  base_url: "https://api.openai.com"
  tunnel_id: "{tid}"
  api_key: "env:CONTROL_PLANE_API_KEY"
health:
  listen_addr: "127.0.0.1:0"
  url_file: {json.dumps(str(health))}
admin_ui:
  enabled: false
  open_browser: false
tracing:
  enabled: false
log:
  level: warn
  format: json
mcp:
  server_urls:
    - channel: main
      url: "{url}"
  extra_headers:
    {KEY_HEADER}: "env:FOLDERBRIDGE_HEADER"
  discovery_extra_headers:
    {KEY_HEADER}: "env:FOLDERBRIDGE_HEADER"
  oauth_discovery: disabled
  max_concurrent_requests: 4
''',
        encoding="utf-8",
    )
    return ["--profile", "bridge", "--profile-dir", str(folder)]


def _job_for(proc):
    name = "Local\\FolderBridge-" + uuid.uuid4().hex
    job = win32job.CreateJobObject(None, name)
    category = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, category)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, category, limits)
    win32job.AssignProcessToJobObject(job, proc._handle)
    return job


@contextlib.contextmanager
def child(args, env, cwd, *, capture=False):
    flags = subprocess.CREATE_NO_WINDOW
    proc = subprocess.Popen(
        [str(CLIENT_FILE), *args],
        creationflags=flags,
        env=env,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
    )
    job = None
    try:
        job = _job_for(proc)
        yield proc
    finally:
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.terminate()
        if job:
            job.Close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(4)
        if proc.stdout:
            proc.stdout.close()


def _health(url, path):
    match = re.fullmatch(r"http://127\.0\.0\.1:(\d{1,5})/?", url)
    if not match or not 0 < int(match[1]) <= 65535:
        return None
    con = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=1)
    try:
        con.request("GET", path)
        result = con.getresponse()
        if result.status == 200:
            return result.read(24576)
        return None
    except (OSError, http.client.HTTPException):
        return None
    finally:
        con.close()


HTTP_MESSAGES = {
    401: "运行密钥验证失败（401）。请核对密钥是否完整、有效，且属于目标组织。",
    403: "运行密钥无权使用此隧道（403）。请核对组织和 Tunnels Read + Use 权限。",
    404: "没有找到这个隧道（404）。请核对完整 ID 和密钥所属组织。",
    407: "网络代理要求身份验证（407）。请检查本机代理设置。",
    426: "平台要求更新隧道客户端（426）。请更新本程序。",
}

RETRY_REASONS = {
    "health": "本机健康检查无响应",
    "invalid": "本机健康信息不完整",
    "network": "网络或代理连接异常",
    "waiting": "等待首次成功轮询",
    "poll": "轮询暂未成功",
    "not_ready": "本机隧道暂未就绪",
    "stale": "未收到新的成功轮询",
}


def explain_retry(reason):
    if reason == "http_429":
        return "平台暂时限流（429）"
    if re.fullmatch(r"http_[45]\d\d", reason, re.ASCII):
        return f"轮询收到 HTTP {reason[-3:]}"
    return RETRY_REASONS.get(reason, RETRY_REASONS["poll"])


def poll_status(url, *, starting=True):
    """Return (last verified successful poll, safe failure category).

    The CLI may be /readyz even on 401, or already retrying while its last
    completed poll is still marked degraded. Never expose the raw response.
    """
    raw = _health(url, "/health/control-plane")
    if not raw:
        return None, "health"
    try:
        info = json.loads(raw)
    except (ValueError, RecursionError):
        return None, "invalid"
    if not isinstance(info, dict) or info.get("component") != "control-plane":
        return None, "invalid"
    details = info.get("details")
    if not isinstance(details, dict):
        return None, "invalid"
    status = details.get("http_status")
    failures = details.get("consecutive_failures")
    success = details.get("last_success")
    if type(failures) is not int or failures < 0:
        return None, "invalid"
    if failures:
        if type(status) is int and status in HTTP_MESSAGES:
            raise TunnelError(HTTP_MESSAGES[status])
        if type(status) is int and 400 <= status <= 599:
            return None, f"http_{status}"
        if details.get("failure_category") == "network_error":
            if starting and failures >= 3 and not success:
                raise TunnelError("连接 OpenAI 超时。请确认网络和 Windows 代理可用，再重新连接。")
            return None, "network"
        return None, "poll"
    if not isinstance(success, str) or not success.strip():
        return None, "waiting"
    if info.get("status") != "ok":
        return None, "poll"
    if _health(url, "/readyz") is None:
        return None, "not_ready"
    return success, ""


def ready(url):
    return poll_status(url)[0] is not None


CHECK_MESSAGES = {
    "check_401": "运行密钥无效或已撤销（401）。请在平台重新创建并粘贴。",
    "check_403": "权限不足（403）。检查组织、工作区和密钥的 Tunnels Read + Use 权限。",
    "check_404": "未找到隧道（404）。核对完整 ID 和密钥所属组织。",
    "check_429": "平台限制了请求频率（429），请稍后重试。",
    "check_tls": "连接官方平台时证书验证失败。请检查电脑时间、网络或代理。",
    "check_network": "无法连接服务，请检查网络、代理及 api.openai.com 的 HTTPS 访问。",
    "check_version": "官方客户端需要升级。请更新本程序。",
    "check_timeout": "连接检查超时。请检查到 api.openai.com 的网络。",
}


def diagnosis(output):
    t = output.decode("utf-8", "ignore").lower()
    try:
        checks = json.loads(t).get("checks", [])
        if checks:
            # A 404 on a successful anonymous reachability probe is expected.
            t = " ".join(str(ch) for ch in checks if ch.get("status") not in ("pass", "skip"))
    except (ValueError, AttributeError, TypeError):
        pass
    for clues, code in [
        (
            ("401", "invalid_api_key", "unauthorized", "authentication failed"),
            "check_401",
        ),
        (
            ("403", "forbidden", "permission denied", "insufficient_permission"),
            "check_403",
        ),
        (("404", "not found", "unknown tunnel"), "check_404"),
        (("429", "too many requests"), "check_429"),
        (
            ("certificate", "x509", "tls handshake"),
            "check_tls",
        ),
        (("timeout", "timed out"), "check_timeout"),
        (("no such host", "connection refused", "dial tcp", "connectex"), "check_network"),
        (("upgrade required", "unsupported version"), "check_version"),
    ]:
        if any(c in t for c in clues):
            return CHECK_MESSAGES[code]
    return "隧道检查未通过。请核对隧道、运行密钥、网络和平台权限。"


@contextlib.contextmanager
def offline_proxy(server, temp_root=None):
    """OpenAI's in-memory control plane. No user configuration or API keys."""
    verify_client()
    with tempfile.TemporaryDirectory(prefix="fb-test-", dir=temp_root) as d:
        folder = Path(d)
        info = folder / "test.json"
        args = [
            "dev",
            "proxy",
            *profile(folder, server.url, DEMO_ID),
            "--listen",
            "127.0.0.1:0",
            "--url-file",
            str(info),
            "--duration",
            "75s",
            "--health-listen-addr",
            "127.0.0.1:0",
            "--health-url-file",
            str(folder / "health.url"),
        ]
        with child(args, child_env("offline-placeholder", server.key, offline=True), d) as proc:
            for _ in range(160):
                if proc.poll() is not None:
                    break
                if info.exists() and (folder / "health.url").exists():
                    try:
                        url = json.loads(info.read_text(encoding="utf-8"))["mcp_url"]
                        health = (folder / "health.url").read_text(encoding="utf-8").strip()
                    except (OSError, ValueError, KeyError):
                        time.sleep(0.1)
                        continue
                    if re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}/v1/mcp/" + DEMO_ID, url) and ready(
                        health
                    ):
                        yield url
                        return
                time.sleep(0.1)
            raise TunnelError("本机模拟隧道未就绪，请确认安全软件允许本机回环连接。")


class Connection:
    """One supervised tunnel. The UI owns the lifetime of the worker and the grant."""

    def __init__(self, emit):
        self.emit = emit
        self.server = LocalServer(emit)
        self.stop_event = threading.Event()
        self.connected = threading.Event()
        self.thread = None

    def start(self, tid, key):
        validate_login(tid, key)
        self.thread = threading.Thread(target=self._run, args=(tid, key), daemon=True)
        self.thread.start()

    def _check_cancelled(self):
        if self.stop_event.is_set():
            raise InterruptedError()

    def _doctor(self, env, cwd, settings):
        with child(["doctor", "--json", "--explain", *settings], env, cwd, capture=True) as proc:
            deadline = time.monotonic() + 35
            while True:
                self._check_cancelled()
                try:
                    output = proc.communicate(timeout=0.4)[0]
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise TunnelError(CHECK_MESSAGES["check_timeout"]) from None
            if proc.returncode:
                raise TunnelError(diagnosis(output))

    def _monitor(self, proc, health):
        """One client owns retry/backoff. Only the initial connection has a startup deadline."""
        startup_deadline = time.monotonic() + 70
        previous = None
        reason = ""
        while not self.stop_event.is_set():
            if proc.poll() is not None:
                raise TunnelError("隧道客户端已退出。已撤销全部授权，请重新连接。")
            if not self.server.thread.is_alive():
                raise TunnelError("本机服务已退出。已撤销全部授权，请重新连接。")
            try:
                url = health.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError):
                url = ""
            stamp, problem = poll_status(url, starting=previous is None)
            self._check_cancelled()
            fresh = stamp is not None and stamp != previous
            paused = self.server.gate.observe_link(fresh, uncertain=bool(problem))
            if fresh:
                previous = stamp
                if not self.connected.is_set():
                    if self.server.gate.continuous:
                        from filesystem import Denied
                        try:
                            self.server.gate.activate_session()
                        except Denied:
                            raise TunnelError("无法核实本次共享的目录，请重新选择。") from None
                    self.connected.set()
                    self.emit("_connected")
                elif reason or paused:
                    self.emit("_recovered")
                reason = ""
            elif not self.connected.is_set():
                if time.monotonic() >= startup_deadline:
                    raise TunnelError(f"首次连接超时。{explain_retry(problem)}，请检查连接后重试。")
            else:
                if paused and not problem and not reason:
                    problem = "stale"
                if problem and problem != reason:
                    reason = problem
                    self.emit("_recovering", reason)
            self.stop_event.wait(2 if self.connected.is_set() else 0.35)

    def _run(self, tid, key):
        err = ""
        try:
            self.emit("_phase", "启动本机服务")
            verify_client()
            self._check_cancelled()
            self.server.start()
            self._check_cancelled()
            env = child_env(key, self.server.key)
            with tempfile.TemporaryDirectory(prefix="folderbridge-") as d:
                folder = Path(d)
                settings = profile(folder, self.server.url, tid)
                via_windows = bool(env.get("FOLDERBRIDGE_WINDOWS_PROXY"))
                if via_windows:
                    settings.extend(["--control-plane.http-proxy", "env:FOLDERBRIDGE_WINDOWS_PROXY"])
                self.emit("_phase", "检查隧道配置和本机端口")
                self._doctor(env, d, settings)
                self._check_cancelled()
                self.emit(
                    "_phase",
                    "通过 Windows 系统代理验证运行密钥，等待首次轮询"
                    if via_windows
                    else "验证运行密钥并等待首次轮询成功",
                )
                health = folder / "health.url"
                health.unlink(missing_ok=True)
                with child(
                    ["run", "--control-plane.initial-poll-timeout", "3s", *settings], env, d
                ) as proc:
                    try:
                        self._monitor(proc, health)
                    finally:
                        self.server.gate.stop()
                        self.connected.clear()
        except InterruptedError:
            pass
        except TunnelError as exc:
            err = str(exc)
        except Exception as exc:  # noqa: BLE001 - never forward raw third-party process diagnostics
            err = f"连接失败（{type(exc).__name__}）。请检查安装文件与本机网络。"
        finally:
            self.connected.clear()
            self.server.gate.stop()
            try:
                self.server.stop()
            except (OSError, RuntimeError):
                err = "本机服务退出时遇到错误。已撤销授权，请关闭并重新打开程序。"
            self.emit("_ended", err if not self.stop_event.is_set() else "")

    def stop(self):
        self.stop_event.set()
        self.server.gate.stop()
        self.connected.clear()
