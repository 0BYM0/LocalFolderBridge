"""Read-only Windows filesystem boundary for FolderBridge. No shell or file associations."""

from __future__ import annotations

import contextlib
import ctypes
import fnmatch
import hashlib
import ntpath
import os
import re
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field

import ntsecuritycon
import pywintypes
import win32con as con
import win32file as win


class Denied(Exception):
    """Only fixed, user-safe messages may cross the MCP boundary."""

    def __init__(self, code, message, *, visible_path=''):
        super().__init__(message)
        self.code = code
        self.visible_path = visible_path


IO_ERRORS = (OSError, pywintypes.error, OverflowError)
BAD_ATTR = (
    con.FILE_ATTRIBUTE_HIDDEN
    | con.FILE_ATTRIBUTE_SYSTEM
    | con.FILE_ATTRIBUTE_REPARSE_POINT
    | con.FILE_ATTRIBUTE_OFFLINE
    | con.FILE_ATTRIBUTE_DEVICE
    | 0x40000
    | 0x400000
)
SHARING = con.FILE_SHARE_READ | con.FILE_SHARE_WRITE  # keep ancestors from being moved
FILE_FLAGS = con.FILE_FLAG_BACKUP_SEMANTICS | win.FILE_FLAG_OPEN_REPARSE_POINT
FILE_ID_INFO = 18
FILE_CASE_SENSITIVE_INFO = 23
RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|clock\$|conin\$|conout\$|(?:com|lpt)[0-9¹²³])$")
BAD_PART = set('<>:"|?*/\\')
PROTECTED = {
    "appdata",
    "programdata",
    "system volume information",
    "$recycle.bin",
    "windows.old",
    "recovery",
    "boot",
    "config.msi",
    "perflogs",
    "msocache",
    "credentials",
    "credential",
    "secrets",
    "private keys",
    "keychain",
    "system32",
    "syswow64",
    "ntuser.dat",
    "ntuser.ini",
    "desktop.ini",
    "thumbs.db",
    "wallet.dat",
    "login data",
    "local state",
    "cookies",
    "id_dsa",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "authorized_keys",
    "known_hosts",
}
SECRET = re.compile(
    r"(?i)(?:^|[_.\- ])(?:env|secrets?|credentials?|passwords?|passwd|tokens?|"
    r"api[_-]?keys?|access[_-]?keys?|private[_-]?keys?|client[_-]?secrets?|"
    r"service[_-]?accounts?|id_rsa|id_dsa|id_ecdsa|id_ed25519|密钥|密码)(?:$|[_.\- ])"
)
SECRET_EXT = {
    ".pem",
    ".key",
    ".pfx",
    ".p12",
    ".p7b",
    ".p8",
    ".jks",
    ".pkcs12",
    ".crt",
    ".cer",
    ".der",
    ".asc",
    ".pgp",
    ".gpg",
    ".kdb",
    ".kdbx",
    ".ovpn",
    ".rdp",
    ".ppk",
    ".age",
    ".keystore",
    ".lnk",
    ".url",
    ".website",
    ".scf",
    ".library-ms",
}
TEXT_EXT = frozenset(
    (  # noqa: SIM905 - maintain the long extension allowlist in compact, grouped lines
        "txt text md markdown mdx rst adoc org rtf csv tsv json jsonc json5 jsonl ndjson "
        "yml yaml toml xml xsd ini cfg conf properties log sql tex bib sty cls srt vtt ass "
        "ts tsx js cjs mjs jsx vue svelte html htm css less scss sass graphql gql svg "
        "py pyi pyw pyx ipynb r rmd qmd jl java kt kts c cc cpp cxx h hpp hxx cs csproj "
        "sln fs vb php go rs swift m mm lua dart scala rb pl sh bash zsh ps1 psd1 psm1 bat "
        "cmd gradle groovy cmake make mk dockerfile mod sum lock diff patch proto f90 f95 "
        "asm v verilog vhd sol clj erl ex exs hs lisp el elm fish dts conf pyproj drawio"
    ).split()
)
TEXT_NAMES = {
    "readme",
    "license",
    "licence",
    "notice",
    "authors",
    "changelog",
    "makefile",
    "dockerfile",
    "procfile",
    "gemfile",
    "rakefile",
    "copying",
}
OFFICE = {"docx", "xlsx", "pptx"}
IMAGES = {"jpg", "jpeg", "png", "webp", "gif", "bmp"}
MAX_READ = {
    "text": 8 << 20,
    "pdf": 32 << 20,
    "docx": 16 << 20,
    "xlsx": 16 << 20,
    "pptx": 24 << 20,
    "image": 16 << 20,
}
MAX_PER_DIRECTORY = 16_000
MAX_TREE = 32_000


def file_kind(name):
    suffix = ntpath.splitext(name)[1].lower().lstrip(".")
    if suffix in TEXT_EXT or name.lower() in TEXT_NAMES:
        return "text"
    if suffix == "pdf" or suffix in OFFICE:
        return suffix
    return "image" if suffix in IMAGES else "metadata_only"


def _invalid():
    raise Denied(
        "invalid_path",
        "路径不合规。请使用本机盘符路径，文件夹内仅使用相对路径，不含上级目录、设备名或数据流。",
    )


def check_part(part):
    if (
        not part
        or len(part) > 255
        or part.endswith((" ", "."))
        or part.startswith(" ")
        or any(c in BAD_PART or unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in part)
        or RESERVED.fullmatch(part.split(".")[0].rstrip(" "))
    ):
        _invalid()
    name = part.casefold()
    if (
        name.startswith((".", "~$", "$recycle."))
        or name in PROTECTED
        or ntpath.splitext(name)[1] in SECRET_EXT
        or SECRET.search(name)
    ):
        raise Denied("protected", "已排除隐藏项、凭据类名称或受保护路径。")
    return part


def root_path(path):
    """Purely lexical. Never touch the requested path before local consent."""
    if not isinstance(path, str) or len(path) > 1000:
        _invalid()
    if len(path) > 1 and path[0] == path[-1] == '"':
        path = path[1:-1]
    path = path.replace("/", "\\").rstrip("\\")
    if not re.fullmatch(r"[A-Za-z]:\\.+", path):
        _invalid()
    parts = path[3:].split("\\")
    for part in parts:
        check_part(part)
    path = path[0].upper() + path[1:]
    if (
        parts[0].casefold()
        in ("windows", "program files", "program files (x86)", "documents and settings")
        or (parts[0].casefold() == "users" and len(parts) <= 2)
        or path.casefold() == os.path.expanduser("~").casefold()
    ):
        raise Denied("protected", "请指定具体的工作文件夹，不能选择系统目录或整个用户主目录。")
    return path


def contains_path(parent_path: str, child_path: str) -> bool:
    """Lexical prefilter only. Never authorize an object on a name match."""
    try:
        parent = root_path(parent_path).split("\\")
        child = root_path(child_path).split("\\")
    except Denied:
        return False
    # Avoid multi-character folds (e.g. Straße/STRASSE) and ambiguous Unicode aliases.
    return len(parent) <= len(child) and all(
        a == b or (len(a) == len(b) and a.lower() == b.lower() and a.upper() == b.upper())
        for a, b in zip(parent, child)
    )


def rel_path(rel, *, file=False):
    if not isinstance(rel, str) or len(rel) > 1500:
        _invalid()
    if not file and rel in ("", ".", "./", ".\\"):
        return ""
    rel = rel.replace("\\", "/")
    rel = rel.removeprefix("./")
    if not file and rel.endswith("/"):
        rel = rel[:-1]
    return "/".join(check_part(p) for p in rel.split("/"))


@dataclass(frozen=True)
class Root:
    path: str
    identity: tuple
    chain: tuple[tuple, ...] = ()
    derived: bool = field(default=False, compare=False, repr=False)


def _id(info):
    return info[4], info[8], info[9]


def _handle_info(handle, info_class, size):
    # pywin32 does not expose FileIdInfo or FileCaseSensitiveInfo.
    buf = ctypes.create_string_buffer(size)
    if ctypes.windll.kernel32.GetFileInformationByHandleEx(
        ctypes.c_void_p(int(handle)), info_class, buf, size
    ):
        return buf.raw
    return None


def _object_id(handle, info, expected=()):
    # FILE_ID_INFO contains a 64-bit volume serial and 128-bit file ID (including ReFS).
    # Preserve legacy per-request access on volumes without this information.
    native = _handle_info(handle, FILE_ID_INFO, 24)
    if expected:
        if not native or not expected[-1]:
            raise Denied("changed_root", "磁盘不支持核验目录身份，无法持续共享。")
        if info[4] != expected[0] or native[:8] != expected[-1][:8]:
            raise Denied("changed_root", "授权的磁盘已被替换。请在本机重新选择。")
    return (*_id(info), native)


def _conceal(error):
    # A guessed hidden name, hard link or short alias must look like a missing item.
    return error.code in ("unsafe_item", "path_changed")


def _case_insensitive(handle, directory):
    if handle is not None:
        return _handle_info(handle, FILE_CASE_SENSITIVE_INFO, 4) == bytes(4)
    # For a spelling change at the very first segment, check the drive directory.
    drive = win.CreateFile(
        "\\\\?\\" + directory, 0, SHARING, None, con.OPEN_EXISTING, FILE_FLAGS, None
    )
    try:
        return _handle_info(drive, FILE_CASE_SENSITIVE_INFO, 4) == bytes(4)
    finally:
        drive.Close()


@contextlib.contextmanager
def _checked(path, folder, *, read=False):
    # A zero-access handle does not enforce the deny-delete share mode on rename.
    access = ntsecuritycon.FILE_TRAVERSE if folder else (con.GENERIC_READ if read else 0)
    handle = win.CreateFile(
        "\\\\?\\" + path,
        access,
        SHARING,
        None,
        con.OPEN_EXISTING,
        FILE_FLAGS,
        None,
    )
    try:
        info = win.GetFileInformationByHandle(handle)
        attr = info[0]
        if (
            attr & BAD_ATTR
            or bool(attr & con.FILE_ATTRIBUTE_DIRECTORY) != folder
            or win.GetFileType(handle) != win.FILE_TYPE_DISK
            or (not folder and info[7] != 1)
        ):
            raise Denied("unsafe_item", "该项不在可读范围内，或为链接、隐藏项、脱机文件。")
        resolved = win.GetFinalPathNameByHandle(handle, 0)
        if not resolved.startswith("\\\\?\\") or resolved[4:].lower() != path.lower():
            raise Denied("path_changed", "目标路径与实际文件路径不一致。请使用文件夹的完整原始路径。")
        yield handle, info
    finally:
        handle.Close()


@contextlib.contextmanager
def _parents(root, rel="", *, requested=None):
    """Pin the complete directory chain while enumerating or opening from it."""
    path = root.path
    if win.GetDriveType(path[:3]) not in (win.DRIVE_FIXED, win.DRIVE_REMOVABLE):
        raise Denied("local_only", "仅允许本机固定磁盘或本机可移动磁盘。")
    with contextlib.ExitStack() as stack:
        current = path[:3]
        chain = []
        expected = root.identity if root.derived or requested else ()
        previous = None
        for index, name in enumerate(path[3:].split("\\")):
            container = current
            current = ntpath.join(current, name)
            try:
                handle, info = stack.enter_context(_checked(current, True))
            except (Denied, *IO_ERRORS):
                if root.derived:
                    raise Denied("changed_root", "无法核验已授权的文件夹。") from None
                raise
            ident = _object_id(handle, info, expected)
            if root.chain and root.chain[index] != ident:
                raise Denied("changed_root", "授权的文件夹已被替换。请在本机撤销后重新授权。")
            if requested and requested[index] != name:
                if not _case_insensitive(previous, container):
                    raise Denied("path_changed", "无法确认目录名大小写，请使用原始路径。")
                alias = ntpath.join(container, requested[index])
                with _checked(alias, True) as (other, details):
                    if _object_id(other, details) != ident:
                        raise Denied("path_changed", "目录名对应的实际对象不一致。")
            chain.append(ident)
            previous = handle
        if root.identity and root.identity != chain[-1]:
            raise Denied("changed_root", "授权的文件夹已被替换。请在本机撤销后重新授权。")
        if rel:
            for name in rel_path(rel).split("/"):
                current = ntpath.join(current, name)
                handle, info = stack.enter_context(_checked(current, True))
                chain.append(_object_id(handle, info, expected))
        yield current, tuple(chain)


def validate_root(path):
    path = root_path(path)
    try:
        with _parents(Root(path, ())) as (_, chain):
            return Root(path, chain[-1], chain)
    except IO_ERRORS:
        raise Denied(
            "folder_unavailable", "文件夹不存在、被占用或 Windows 不允许读取。请检查路径和权限。"
        ) from None


def derive_root(parent: Root, path: str) -> Root:
    """Bind a task to a verified descendant while the selected chain is pinned."""
    if not contains_path(parent.path, path):
        raise Denied("outside_scope", "该目录不在本次共享范围内。")
    requested = root_path(path)[3:].split("\\")
    depth = len(parent.chain)
    if not parent.identity or depth != len(parent.path[3:].split("\\")):
        raise Denied("changed_root", "无法验证本次共享目录。")
    rel = "/".join(requested[depth:])
    try:
        with _parents(parent, rel, requested=requested) as (current, chain):
            return Root(current, chain[-1], chain, derived=True)
    except (Denied, *IO_ERRORS) as exc:
        if isinstance(exc, Denied) and not _conceal(exc):
            raise
        raise Denied("folder_unavailable", "无法访问本次共享目录。") from None


@contextlib.contextmanager
def pin_batch_file(root, path, *, expected_stamp=""):
    """Pin a verified target for a batch or revalidate a single search result."""
    folder, _, name = rel_path(path, file=True).rpartition("/")
    with contextlib.ExitStack() as stack:
        try:
            parent, _ = stack.enter_context(_parents(root, folder))
            handle, info = stack.enter_context(_checked(ntpath.join(parent, name), False, read=True))
            _object_id(handle, info, root.identity)
        except (Denied, *IO_ERRORS):
            raise Denied("file_unavailable", "无法核实全部文件，未读取本批内容。") from None
        if expected_stamp and expected_stamp != _stamp(info, handle):
            raise Denied("file_changed", "文件与清单中的版本不一致，请刷新清单再核对。")
        yield


def _stamp(info, handle):
    # File identity, last write time and size on the *opened* handle. Never expose
    # drive serials / timestamps. For subsequent text reads also compare the bytes.
    # FILE_BASIC_INFO has four consecutive LARGE_INTEGER timestamps. ChangeTime
    # also advances when LastWriteTime is restored. This is not an atomic snapshot.
    basic = _handle_info(handle, 0, 40)
    value = (_id(info), str(info[3]), info[5], info[6], basic[24:32] if basic else None)
    return hashlib.blake2s(repr(value).encode(), digest_size=16).hexdigest()


def _binary_notice(handle, size):
    # Never decode, unpickle, decompress or return bytes. Only on explicit read.
    prefix = win.ReadFile(handle, min(16, size))[1] if size else b""
    hints = ((b"\x93NUMPY", "NPY"), (b"\x89HDF\r\n\x1a\n", "HDF5"),
             (b"PK\x03\x04", "ZIP 容器"), (b"%PDF-", "PDF"),
             (b"\x89PNG\r\n\x1a\n", "PNG"), (b"\xff\xd8\xff", "JPEG"))
    kind = next((label for signature, label in hints if prefix.startswith(signature)), None)
    hint = f"文件头疑似 {kind}，未验证结构" if kind else "格式未识别"
    return f"{size:,} 字节，{hint}，未读正文。请提供格式说明或导出为受支持格式。裸数据需布局、字节序和单位。"


def read_bytes(root, rel, *, image=False, budget=None, expected_stamp="", with_identity=False):
    rel = rel_path(rel, file=True)
    folder, _, name = rel.rpartition("/")
    kind = file_kind(name)
    probe = not image and kind == "metadata_only" and name.lower().endswith((".bin", ".npy", ".h5", ".hdf5"))
    if not probe and (kind not in MAX_READ or image != (kind == "image")):
        raise Denied(
            "unsupported",
            "请使用 read_image 读取支持的图片，read_file 读取文本、PDF、DOCX、XLSX 或 PPTX。未知格式不读取正文，请提供格式说明或转换为受支持格式。",
        )
    try:
        with (
            _parents(root, folder) as (parent, _),
            _checked(ntpath.join(parent, name), False, read=True) as (h, info),
        ):
            identity = _object_id(h, info, root.identity if root.derived else ())
            if expected_stamp and expected_stamp != _stamp(info, h):
                raise Denied("file_changed", "文件与清单中的版本不一致，请刷新清单再核对。")
            size = (info[5] << 32) | info[6]
            if probe:
                raise Denied("unsupported", _binary_notice(h, size), visible_path=rel)
            if size > MAX_READ[kind] or (budget is not None and size > budget):
                raise Denied(
                    "size_limit",
                    f"该文件超过本次读取上限，{kind} 单文件最多 {MAX_READ[kind] >> 20} MiB。", visible_path=rel,
                )
            buf = bytearray()
            while len(buf) < size:
                _, chunk = win.ReadFile(h, min(256 * 1024, size - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
            again = win.GetFileInformationByHandle(h)
            if len(buf) != size or again[7] != 1 or again[3:7] != info[3:7] or again[0] & BAD_ATTR:
                raise Denied("file_changed", "读取期间文件已变化。请稍后重试。")
            if with_identity:
                # Bind progress and continuation to the opened object, never the spelling.
                return kind, bytes(buf), (identity, str(info[1]))
            return kind, bytes(buf)
    except (Denied, *IO_ERRORS) as exc:
        if isinstance(exc, Denied) and not (root.derived and _conceal(exc)):
            raise
        raise Denied("file_unavailable", "文件不可读。请用 list_files 确认相对路径和权限。") from None


class Tree:
    """Bounded breadth-first traversal. Every visited directory is revalidated."""

    def __init__(self, root, folder, recursive, pattern, alive=lambda: None, *, seconds=8, with_stamp=False):
        self.root, self.initial = root, rel_path(folder)
        self.recursive, self.alive = recursive, alive
        if (
            not pattern
            or len(pattern) > 128
            or "/" in pattern
            or "\\" in pattern
            or pattern.count("*") > 10
        ):
            raise Denied(
                "invalid_pattern", "pattern 请使用文件名通配符，例如 *.py。限定目录请使用 subfolder。"
            )
        self.pattern = pattern.casefold()
        self.deadline = time.monotonic() + seconds
        self.capped = False
        self.skipped = 0
        self.with_stamp = with_stamp
        self._filtered = False
        self.reasons = set()

    @property
    def filtered(self):
        # Do not disclose whether a session task encountered any protected entries.
        return None if self.root.derived else self._filtered

    def _cut(self, reason):
        self.capped = True
        self.reasons.add(reason)

    def __iter__(self):
        pending = deque([(self.initial, 0)])
        count = 0
        while pending:
            self.alive()
            folder, level = pending.popleft()
            entries = []
            try:
                with (
                    _parents(self.root, folder) as (parent, _),
                    os.scandir("\\\\?\\" + parent) as scan,
                ):
                    for n, entry in enumerate(scan):
                        if (
                            n >= MAX_PER_DIRECTORY
                            or count >= MAX_TREE
                            or time.monotonic() > self.deadline
                        ):
                            self._cut("directory_limit" if n >= MAX_PER_DIRECTORY else
                                      "tree_limit" if count >= MAX_TREE else "time_limit")
                            break
                        if n % 64 == 0:
                            self.alive()
                        count += 1
                        try:
                            name = check_part(entry.name)
                            attr = entry.stat(follow_symlinks=False).st_file_attributes
                            if attr & BAD_ATTR:
                                self._filtered = True
                                continue
                            folder_item = bool(attr & con.FILE_ATTRIBUTE_DIRECTORY)
                            with _checked(ntpath.join(parent, name), folder_item) as (handle, info):
                                if self.root.derived:
                                    _object_id(handle, info, self.root.identity)
                                size = (info[5] << 32) | info[6]
                                stamp = _stamp(info, handle) if self.with_stamp else ""
                        except (Denied, *IO_ERRORS) as exc:
                            if isinstance(exc, Denied) and exc.code == "changed_root":
                                raise
                            self._filtered = True
                            continue
                        path = folder + "/" + name if folder else name
                        if len(path) > 1500:
                            self._cut("path_limit")
                            continue
                        entries.append((not folder_item, name, path, size, stamp))
            except (Denied, *IO_ERRORS) as exc:
                if isinstance(exc, Denied) and not (self.root.derived and _conceal(exc)):
                    if level == 0 or exc.code in ("changed_root", "expired"):
                        raise
                if level == 0:
                    raise Denied("folder_unavailable", "无法列出该目录，可能不存在或无权限。") from None
                self.skipped += 1
                continue
            entries.sort(key=lambda x: (x[0], x[1].casefold(), x[1]))
            for is_file, name, path, size, stamp in entries:
                if not is_file and self.recursive:
                    if level < 25 and len(path) < 1450:
                        pending.append((path, level + 1))
                    else:
                        self._cut("depth_limit" if level >= 25 else "path_limit")
                if fnmatch.fnmatchcase(name.casefold(), self.pattern):
                    item = (
                        {"path": path, "type": file_kind(name), "bytes": size}
                        if is_file
                        else {"path": path, "type": "folder"}
                    )
                    if self.with_stamp:
                        item["stamp"] = stamp
                    yield item
            if count >= MAX_TREE or time.monotonic() > self.deadline:
                self._cut("tree_limit" if count >= MAX_TREE else "time_limit")
                return
