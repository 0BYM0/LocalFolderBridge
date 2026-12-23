import _winapi
import os

import pytest
import win32api
import win32con

import filesystem as fs


def test_lexical_rejection_precedes_io(monkeypatch):
    def unexpected_io(*args, **kwargs):
        pytest.fail("outside path touched the filesystem")

    monkeypatch.setattr(fs.win, "GetDriveType", unexpected_io)
    monkeypatch.setattr(fs.win, "CreateFile", unexpected_io)
    monkeypatch.setattr(fs.os, "scandir", unexpected_io)
    parent = fs.Root(r"D:\Work", (1, 2, 3))
    assert fs.contains_path(parent.path, '"d:/work/one/two/"')
    assert fs.contains_path(parent.path, parent.path)
    assert not fs.contains_path(r"D:\Straße", r"D:\STRASSE\child")
    for other in [
        r"D:\Work2", r"E:\Work", r"D:\Work\..\Work2", r"\\server\Work",
        r"D:\Work\a:stream", r"D:\Work\.ssh", r"D:\Work\credentials",
        r"D:\Work\NUL", r"\\?\D:\Work", r"Work\sub", r"D:\Work\\another",
    ]:
        assert not fs.contains_path(parent.path, other)
        with pytest.raises(fs.Denied):
            fs.derive_root(parent, other)


def test_child_is_its_own_relative_scope(files):
    allowed = files / "Work"
    leaf = allowed / "资料" / "2026"
    leaf.mkdir(parents=True)
    parent = fs.validate_root(str(allowed))
    assert fs.derive_root(parent, str(allowed)) == parent
    child = fs.derive_root(parent, str(files / "work" / "资料" / "2026"))
    (allowed / "outside.txt").write_bytes(b"outside")
    (leaf / "note.txt").write_bytes(b"ok")
    (leaf / "example.png").write_bytes(b"img")
    assert fs.read_bytes(child, "note.txt") == ("text", b"ok")
    assert fs.read_bytes(child, "example.png", image=True) == ("image", b"img")
    assert {x["path"] for x in fs.Tree(child, "", True, "*")} == {"note.txt", "example.png"}
    for path in ("../../outside.txt", str(allowed / "outside.txt"), str(leaf / "note.txt")):
        with pytest.raises(fs.Denied):
            fs.read_bytes(child, path)
    with pytest.raises(fs.Denied):
        fs.derive_root(child, str(allowed))


@pytest.mark.parametrize("depth", [0, 1, 2])
def test_replaced_chain_even_if_leaf_identity_survives(files, depth):
    parent = files / "A"
    leaf = parent / "middle" / "leaf"
    leaf.mkdir(parents=True)
    root = fs.validate_root(str(parent))
    child = fs.derive_root(root, str(leaf))
    changed = [parent, leaf.parent, leaf][depth]
    old = changed.rename(files / "previous")
    changed.mkdir()
    if depth < 2:
        # Put the *same* leaf back under the replacement ancestor.
        item = next(old.iterdir())
        item.rename(changed / item.name)
        assert fs.validate_root(str(leaf)).identity == child.identity
    (leaf / "note.txt").write_bytes(b"blocked")
    with pytest.raises(fs.Denied, match="已被替换"):
        fs.read_bytes(child, "note.txt")
    with pytest.raises(fs.Denied, match="已被替换"):
        list(fs.Tree(child, "", True, "*"))
    with pytest.raises(fs.Denied):
        fs.derive_root(child, str(leaf))
    if depth == 0:
        with pytest.raises(fs.Denied):
            fs.derive_root(root, str(leaf))


def test_open_chain_actually_prevents_rename(files):
    parent = files / "A"
    leaf = parent / "middle" / "leaf"
    leaf.mkdir(parents=True)
    root = fs.validate_root(str(parent))
    with fs._parents(root, "middle/leaf"):
        for directory in (leaf, leaf.parent, parent):
            with pytest.raises(PermissionError):
                directory.rename(files / "moved")
    leaf.rename(files / "moved")


def test_hidden_junction_hardlink_and_alias(files):
    allowed = files / "Work"
    leaf = allowed / "LongDirectoryName"
    leaf.mkdir(parents=True)
    hidden = allowed / "folder"
    hidden.mkdir()
    win32api.SetFileAttributes(str(hidden), win32con.FILE_ATTRIBUTE_HIDDEN)
    target = files / "outside"
    target.mkdir()
    (target / "data.txt").write_bytes(b"outside")
    os.link(target / "data.txt", leaf / "link.txt")
    root = fs.validate_root(str(allowed))
    junction = allowed / "linked"
    _winapi.CreateJunction(str(target), str(junction))
    try:
        for path in (junction, junction / "sub", hidden, allowed / "missing"):
            with pytest.raises(fs.Denied) as err:
                fs.derive_root(root, str(path))
            assert path.name not in str(err.value)
        short = win32api.GetShortPathName(str(leaf))
        if short != str(leaf):
            with pytest.raises(fs.Denied):
                fs.derive_root(root, short)
        child = fs.derive_root(root, str(leaf))
        assert not list(fs.Tree(child, "", True, "*"))
        with pytest.raises(fs.Denied):
            fs.read_bytes(child, "link.txt")
    finally:
        os.rmdir(junction)


def test_volume_changed_before_reuse(files, monkeypatch):
    leaf = files / "child"
    leaf.mkdir()
    (leaf / "note.txt").write_bytes(b"ok")
    parent = fs.validate_root(str(files))
    child = fs.derive_root(parent, str(leaf))
    real = fs._handle_info

    def changed_volume(handle, info_class, size):
        value = real(handle, info_class, size)
        if info_class == 18:
            return bytes([value[0] ^ 1]) + value[1:]
        return value

    monkeypatch.setattr(fs, "_handle_info", changed_volume)
    with pytest.raises(fs.Denied):
        fs.derive_root(parent, str(leaf))
    with pytest.raises(fs.Denied):
        fs.read_bytes(child, "note.txt")
    with pytest.raises(fs.Denied):
        list(fs.Tree(child, "", True, "*"))


def test_ambiguous_case_does_not_probe_sibling(files, monkeypatch):
    allowed = files / "Work"
    allowed.mkdir()
    parent = fs.validate_root(str(allowed))
    alias = files / "work"
    real = fs.win.CreateFile

    def guard(path, *args):
        assert not path.endswith(str(alias))
        return real(path, *args)

    monkeypatch.setattr(fs, "_case_insensitive", lambda *_: False)
    monkeypatch.setattr(fs.win, "CreateFile", guard)
    with pytest.raises(fs.Denied):
        fs.derive_root(parent, str(alias))


def test_alias_must_resolve_to_same_object(files, monkeypatch):
    allowed = files / "Work"
    other = files / "Other"
    allowed.mkdir()
    other.mkdir()
    parent = fs.validate_root(str(allowed))
    alias = files / "work"
    real = fs._checked

    def distinct(path, folder, **kwargs):
        return real(str(other) if path == str(alias) else path, folder, **kwargs)

    monkeypatch.setattr(fs, "_checked", distinct)
    with pytest.raises(fs.Denied):
        fs.derive_root(parent, str(alias))


def test_hidden_and_absent_items_are_indistinguishable(files):
    parent = fs.validate_root(str(files))
    child = fs.derive_root(parent, str(files))

    def observed():
        errors = []
        for call in (
            lambda: fs.derive_root(parent, str(files / "dir")),
            lambda: list(fs.Tree(child, "dir", True, "*")),
            lambda: fs.read_bytes(child, "value.txt"),
        ):
            with pytest.raises(fs.Denied) as exc:
                call()
            errors.append((exc.value.code, str(exc.value)))
        tree = fs.Tree(child, "", True, "*")
        assert not list(tree)
        assert tree.filtered is None
        return errors

    absent = observed()
    (files / "dir").mkdir()
    (files / "value.txt").write_bytes(b"hidden")
    for name in ("dir", "value.txt"):
        win32api.SetFileAttributes(str(files / name), win32con.FILE_ATTRIBUTE_HIDDEN)
    assert observed() == absent
    legacy = fs.Tree(parent, "", True, "*")
    assert not list(legacy) and legacy.filtered is True


def test_short_alias_does_not_match_final_path(files, monkeypatch):
    alias = files / "LONGDI~1"
    alias.mkdir()
    parent = fs.validate_root(str(files))
    real = fs.win.GetFinalPathNameByHandle

    def expanded(handle, flags):
        return real(handle, flags).replace("LONGDI~1", "LongDirectoryName")

    monkeypatch.setattr(fs.win, "GetFinalPathNameByHandle", expanded)
    with pytest.raises(fs.Denied):
        fs.derive_root(parent, str(alias))


def test_legacy_access_without_full_file_id(files, monkeypatch):
    monkeypatch.setattr(fs, "_handle_info", lambda *_: None)
    (files / "note.txt").write_bytes(b"ok")
    parent = fs.validate_root(str(files))
    assert fs.read_bytes(parent, "note.txt") == ("text", b"ok")
    with pytest.raises(fs.Denied):
        fs.derive_root(parent, str(files))


def test_volume_must_stay_the_same_until_last_open(files, monkeypatch):
    leaf = files / "child"
    leaf.mkdir()
    (files / "note.txt").write_bytes(b"ok")
    parent = fs.validate_root(str(files))
    task = fs.derive_root(parent, parent.path)
    real = fs._handle_info

    def changed_volume(handle, info_class, size):
        value = real(handle, info_class, size)
        if fs.win.GetFinalPathNameByHandle(handle, 0).endswith(("child", "note.txt")):
            return bytes([value[0] ^ 1]) + value[1:]
        return value

    monkeypatch.setattr(fs, "_handle_info", changed_volume)
    with pytest.raises(fs.Denied):
        fs.derive_root(parent, str(leaf))
    with pytest.raises(fs.Denied):
        fs.read_bytes(task, "note.txt")
    with pytest.raises(fs.Denied):
        list(fs.Tree(task, "", True, "*"))
