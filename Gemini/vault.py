"""Private, per-Windows-user storage. No plaintext settings or command-line credentials."""

import json
import os
import re
import tempfile
from pathlib import Path

import win32crypt

DATA = Path(os.environ["LOCALAPPDATA"]) / "LocalFolderBridge" / "Paired"
LOGIN = DATA / "ngrok.dpapi"
BINDING = DATA / "pairing.dpapi"
PUBLIC = DATA / "public-url.txt"
DOMAIN = re.compile(r"https://[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.ngrok(?:-free)?\.(?:dev|app|io)")
PURPOSE = b"LocalFolderBridge/Paired/v1/"


class SetupError(Exception):
    pass


def check_origin(value):
    if not isinstance(value, str) or not DOMAIN.fullmatch(value):
        raise SetupError("未取得 ngrok 提供的 HTTPS 域名，连接已关闭。")
    return value


def check_token(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[A-Za-z0-9._-]{18,300}", value)
        or value.lower().startswith(("sk-", "aiza", "tunnel_", "ak_", "ya29.", "ghp_"))
    ):
        raise SetupError("请只粘贴 ngrok 的 Authtoken。不要粘贴命令、API Key 或其他服务的密钥。")
    return value


def atomic(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def save(path, obj):
    data = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    encrypted = win32crypt.CryptProtectData(
        data, "LocalFolderBridge Paired", PURPOSE + path.name.encode(), None, None, 1
    )
    atomic(path, encrypted)


def load(path):
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 32768:
        raise SetupError("保存的连接信息不完整。请清除后重新连接。")
    _, raw = win32crypt.CryptUnprotectData(
        path.read_bytes(), PURPOSE + path.name.encode(), None, None, 1
    )
    return json.loads(raw)


def remember(key, path=LOGIN):
    save(path, check_token(key))


def recall(path=LOGIN):
    value = load(path)
    return "" if value is None else check_token(value)


def forget(path=LOGIN):
    path.unlink(missing_ok=True)


def publish(origin, path=PUBLIC):
    # Only the public connector address. No tokens, query strings or pairing codes.
    atomic(path, (check_origin(origin) + "/mcp\n").encode("ascii"))
