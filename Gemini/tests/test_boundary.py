import _winapi
import os

import pytest
import win32api
import win32con
from filesystem import Denied, Tree, read_bytes, rel_path, root_path, validate_root


@pytest.mark.parametrize(
    "path",
    [
        "C:",
        "C:\\",
        "C:/",
        "D:relative",
        "%USERPROFILE%/notes",
        "~/notes",
        r"\\server\x\y",
        r"\\?\C:\temp",
        r"\\.\pipe\foo",
        "//host/data/docs",
        r"c:\windows\Temp",
        r"C:\Users",
        r"C:\Users\Alice",
        r"D:\Users\xx\AppData\Local",
        r"D:\a\..\b",
        r"D:\a\\b",
        "D:\\b\\ ",
        "D:\\abc\u202e.txt",
        "D:\\notes\nother",
        "D:\\docs\\a.",
        r"C:\folder:ads",
        r"D:\Work\CON.txt",
        r"D:\work\NUL .txt",
        r"D:\work\LPT².txt",
        r"D:\work\.ssh",
        r"D:\work\ssh.key",
    ],
)
def test_bad_roots(path):
    with pytest.raises(Denied):
        root_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "..",
        "../readme.txt",
        "..\\other.txt",
        "x/../../file.txt",
        "x/./file.txt",
        ".../x",
        "/etc/hosts",
        r"\\host\foo",
        "C:/notes.txt",
        "D:notes.txt",
        r"\\?\C:\folder",
        r"\tmp",
        "a.txt::$DATA",
        "file.txt:stream",
        "name\0abc",
        ".secret.txt",
        ".git/index",
        ".env.local",
        "passwords.csv",
        "auth-token.json",
        "client_secret.json",
        "id_rsa.pub",
        "id_ed25519",
        "Private Keys/readme.md",
        "p.pfx",
        "shortcut.lnk",
        "test.url",
        "COM1.log",
        "CONIN$.txt",
        "LPT8.docx",
        "NUL",
        "AUX.X",
        "./",
        "a/",
        "a//b",
        "q?x",
        "file*.doc",
        "*.txt",
    ],
)
def test_bad_relative_paths(path):
    with pytest.raises(Denied):
        rel_path(path, file=True)


def test_quoting_and_normalization():
    assert root_path('"d:/项目 A/材料/"') == "D:\\项目 A\\材料"
    assert rel_path(r".\子目录\文件 1.txt", file=True) == "子目录/文件 1.txt"
    assert rel_path(".") == ""


def test_sibling_escape_and_junction(files):
    allowed, other = files / "allowed", files / "allowed-long"
    allowed.mkdir()
    other.mkdir()
    (other / "private.txt").write_text("synthetic", encoding="utf-8")
    junction = allowed / "link"
    _winapi.CreateJunction(str(other), str(junction))
    try:
        root = validate_root(str(allowed))
        assert list(Tree(root, "", True, "*")) == []
        for rel in ["../allowed-long/private.txt", "link/private.txt", str(other / "private.txt")]:
            with pytest.raises(Denied):
                read_bytes(root, rel)
        with pytest.raises(Denied):
            validate_root(str(junction))
        with pytest.raises(Denied):
            list(Tree(root, "link", True, "*"))
    finally:
        os.rmdir(junction)
    assert (other / "private.txt").read_text() == "synthetic"


def test_hardlink_and_hidden_excluded(files):
    victim = files / "fixture.txt"
    victim.write_text("fixture")
    root_dir = files / "one"
    root_dir.mkdir()
    os.link(victim, root_dir / "copy.txt")
    hidden = root_dir / "normal.txt"
    hidden.write_text("hidden")
    win32api.SetFileAttributes(str(hidden), win32con.FILE_ATTRIBUTE_HIDDEN)
    root = validate_root(str(root_dir))
    assert list(Tree(root, "", True, "*")) == []
    for name in ["copy.txt", "normal.txt"]:
        with pytest.raises(Denied):
            read_bytes(root, name)


def test_root_replaced(files):
    folder = files / "approved"
    folder.mkdir()
    root = validate_root(str(folder))
    folder.rename(files / "old")
    folder.mkdir()
    (folder / "different.txt").write_text("different")
    with pytest.raises(Denied, match="已被替换"):
        read_bytes(root, "different.txt")
    with pytest.raises(Denied, match="已被替换"):
        list(Tree(root, "", False, "*"))


def test_binary_or_size_not_returned(files, grant):
    lib, g = grant
    (files / "raw.txt").write_bytes(b"\x00\x00abc123")
    (files / "program.exe").write_bytes(b"just a test")
    with (files / "long.txt").open("wb") as fp:
        fp.truncate(8 * 1024 * 1024 + 1)
    for path in ("raw.txt", "program.exe", "long.txt"):
        with pytest.raises(Denied):
            lib.read(g, path)
    result = lib.listing(g)
    assert next(r["type"] for r in result["entries"] if r["path"] == "program.exe") == "metadata_only"
    assert lib.search(g, "test")["skipped_files"] == 3


def test_folder_and_file_named_like_mistakes_fail(files, grant):
    lib, g = grant
    (files / "directory.txt").mkdir()
    (files / "data.txt").write_text("abc")
    for f in [
        lambda: lib.read(g, "directory.txt"),
        lambda: lib.read(g, "data.txt/info.md"),
        lambda: lib.listing(g, "data.txt"),
        lambda: lib.listing(g, pattern="../*"),
    ]:
        with pytest.raises(Denied):
            f()


def test_does_not_change_user_files(files, grant):
    lib, g = grant
    name = files / "项目.md"
    name.write_text("条目一\n条目二\n条目三", encoding="utf8")
    then = name.stat().st_mtime_ns
    assert lib.read(g, name.name)["text"].endswith("条目三")
    assert lib.search(g, "条目二")["results"][0]["matches"][0]["line"] == 2
    assert name.stat().st_mtime_ns == then
    assert list(files.iterdir()) == [name]
