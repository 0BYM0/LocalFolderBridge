"""Public source preview: check lifecycle boundaries without opening a real session."""

import os
from pathlib import Path

import build
import local_status
import chat_bridge
import vault

ROOT = Path(__file__).resolve().parents[1]


def test_public_user_profile_and_diagnostics():
    profile = Path(os.environ["LOCALAPPDATA"]) / "LocalFolderBridge" / "Paired"
    assert [p.parent for p in (vault.LOGIN, vault.BINDING, vault.PUBLIC)] == [profile] * 3
    assert local_status.pipe_name().startswith(r"\\.\pipe\LocalFolderBridge.Public.Gemini.v1.")
    script = (ROOT / "status.ps1").read_text(encoding="utf-8-sig")
    assert "LocalFolderBridge.Public.$product.v1." in script
    assert build.APP_NAME == "LocalFolderBridge-Paired"
    assert build.APP_NAME + ".exe" in script
    assert r"Local\LocalFolderBridge.Public.Paired." in (ROOT / "main.py").read_text(encoding="utf8")


def test_package_data_is_explicit(tmp_path, monkeypatch):
    # A developer's untracked files in these directories must stay out of the EXE.
    monkeypatch.setattr(build, "HERE", tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "draft.txt").write_text("test-only", encoding="utf8")
    expected = {"assets/folder.ico", "assets/ThirdPartyNotices.txt"}
    args = build.bundle_args()
    assert len(args) == 2 * len(expected)
    assert set(args[::2]) == {"--add-data"}
    actual = set()
    for pair in args[1::2]:
        item, dest = pair.rsplit(";", 1)
        path = Path(item)
        assert path.parent == tmp_path / dest
        actual.add(dest + "/" + path.name)
    assert actual == expected


def test_extension_origin_matches_the_unpacked_public_key():
    import base64
    import hashlib
    import json

    chrome = ROOT / "chrome"
    manifest = json.loads((chrome / "manifest.json").read_text(encoding="utf8"))
    digest = hashlib.sha256(base64.b64decode(manifest["key"], validate=True)).hexdigest()
    ext_id = "".join(chr(97 + int(c, 16)) for c in digest[:32])
    assert chat_bridge.EXTENSION == "chrome-extension://" + ext_id
    assert chat_bridge.PORT == 47843
    base = f"http://127.0.0.1:{chat_bridge.PORT}"
    assert sorted(manifest["host_permissions"]) == [base + "/*", "https://gemini.google.com/*"]
    for script in ("worker.js", "panel.js"):
        assert base + "/chat" in (chrome / script).read_text(encoding="utf8")
