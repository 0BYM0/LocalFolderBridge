"""Run one independently installed ngrok CLI. Do not read or modify global config."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading

import win32file
import win32job

import vault
from vault import SetupError

VERSION = "3.39.17"
DOWNLOAD = "https://bin.ngrok.com/a/bUMDy4i8irm/ngrok-v3-3.39.17-windows-amd64.zip"
# SHA-256 of the extracted, Authenticode-verified Windows x64 executable.
DIGEST = "4b1a4bdc018073281a6980de25fd0cd60b4fb203330ac7a5b5bb99d2310acedc"
LENGTH = 32714056
CONFIG = """version: "3"
agent:
  web_addr: false
  remote_management: false
  update_check: false
  console_ui: false
"""


def locations():
    root = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    yield root / "ngrok.exe"
    yield Path(os.environ["LOCALAPPDATA"]) / "Programs" / "ngrok" / "ngrok.exe"
    if "ProgramFiles" in os.environ:
        yield Path(os.environ["ProgramFiles"]) / "ngrok" / "ngrok.exe"


@contextlib.contextmanager
def verified_executable(candidates=None):
    """Keep the checked file open without write or delete sharing through CreateProcess."""
    for candidate in locations() if candidates is None else candidates:
        handle = None
        try:
            if not candidate.is_absolute() or not re.fullmatch(r"[a-zA-Z]:", candidate.drive):
                continue
            if win32file.GetDriveType(candidate.anchor) != 3:  # local fixed disk
                continue
            if any(p.is_symlink() or p.is_junction() for p in (candidate, *candidate.parents)):
                continue
            handle = win32file.CreateFile(
                str(candidate), win32file.GENERIC_READ, win32file.FILE_SHARE_READ, None,
                win32file.OPEN_EXISTING, win32file.FILE_ATTRIBUTE_NORMAL, None,
            )
            if win32file.GetFileSize(handle) != LENGTH:
                handle.Close()
                continue
            sha = hashlib.sha256()
            size = 0
            while size < LENGTH:
                _, chunk = win32file.ReadFile(handle, min(1 << 20, LENGTH - size))
                if not chunk:
                    break
                sha.update(chunk)
                size += len(chunk)
            if size != LENGTH or sha.hexdigest() != DIGEST:
                handle.Close()
                continue
        except (OSError, win32file.error):
            if handle is not None:
                handle.Close()
            continue
        try:
            yield candidate
        finally:
            handle.Close()
        return
    raise SetupError(
        f"未找到校验通过的 ngrok {VERSION}。请点「下载 ngrok」，将 ZIP 中的 ngrok.exe 解压到本程序旁边。"
    )


def environment(folder, token):
    system = os.environ["SystemRoot"]
    child = {"SystemRoot": system, "WINDIR": system, "PATH": str(Path(system) / "System32")}
    for name in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "TEMP", "TMP"):
        child[name] = str(folder)
    child["NGROK_AUTHTOKEN"] = vault.check_token(token)
    return child


def arguments(exe, address, config):
    if not re.fullmatch(r"http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}", address) or int(address.rsplit(":", 1)[1]) > 65535:
        raise SetupError("本机服务地址异常，已停止连接。")
    return [
        str(exe), "http", address, "--config", str(config), "--inspect=false",
        "--log=stdout", "--log-format=json", "--log-level=info",
    ]


def endpoint(entry, address):
    if entry.get("msg") not in {"started tunnel", "started endpoint"}:
        return None
    addr = entry.get("addr")
    if addr and addr not in (address, address.removeprefix("http://")):
        raise SetupError("隧道指向其他地址，未共享。")
    public = entry.get("url")
    return vault.check_origin(public.removesuffix("/") if isinstance(public, str) else None)


class Agent:
    def __init__(self):
        self.process = self.directory = self.job = self.reader = None
        self.ready = threading.Event()
        self.closing = threading.Event()
        self.origin = self.error = None

    def _read(self, address, dropped):
        """Consume the child's private pipe. Never store or forward the raw records."""
        try:
            stream = self.process.stdout
            while not self.closing.is_set():
                line = stream.readline(32769)
                if not line or len(line) > 32768:
                    return
                match = re.search(rb"\bERR_NGROK_[0-9]{2,6}\b", line)
                if match:
                    self.error = RuntimeError(match[0].decode("ascii"))
                    return
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(record, dict):
                    continue
                if record.get("lvl") in ("crit", "eror", "error", "fatal"):
                    return
                if record.get("msg") in ("session closed", "tunnel session closed", "stopped tunnel"):
                    return
                url = endpoint(record, address)
                if url:
                    if self.origin and url != self.origin:
                        return
                    self.origin = url
                    self.ready.set()
        except SetupError as exc:
            self.error = exc
        except (OSError, ValueError, TypeError, RecursionError):
            pass
        finally:
            self.ready.set()
            if self.origin and not self.closing.is_set():
                dropped()

    async def start(self, key, address, on_drop):
        with verified_executable() as exe:
            self.directory = tempfile.TemporaryDirectory(prefix="lfb-agent-", ignore_cleanup_errors=True)
            folder = Path(self.directory.name)
            path = folder / "agent.yml"
            path.write_text(CONFIG, encoding="ascii", newline="\n")
            self.job = win32job.CreateJobObject(None, "Local\\LFB.Agent." + secrets.token_hex(16))
            category = win32job.JobObjectExtendedLimitInformation
            info = win32job.QueryInformationJobObject(self.job, category)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, category, info)
            self.process = subprocess.Popen(
                arguments(exe, address, path), cwd=folder, env=environment(folder, key),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True,
            )
            win32job.AssignProcessToJobObject(self.job, self.process._handle)
        self.reader = threading.Thread(target=self._read, args=(address, on_drop), daemon=True)
        self.reader.start()
        while not self.ready.is_set():
            await asyncio.sleep(0.06)
        if self.error:
            raise self.error
        if not self.origin or self.process.poll() is not None:
            raise SetupError("ngrok 未能建立连接。请核对客户端、网络和账号状态。")
        return self.origin

    async def close(self):
        self.closing.set()
        if self.job is not None:
            self.job.Close()
            self.job = None
        if self.process is not None:
            if self.process.poll() is None:
                with contextlib.suppress(OSError):
                    self.process.terminate()
            await asyncio.to_thread(self.process.wait, 1.5)
            if self.reader is not None:
                await asyncio.to_thread(self.reader.join, 0.6)
            self.process.stdout.close()
        if self.directory is not None:
            self.directory.cleanup()
