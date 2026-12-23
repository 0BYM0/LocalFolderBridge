"""Public source preview: check lifecycle boundaries without opening a real session."""

import os
from pathlib import Path

import build
import local_status
import tunnel

ROOT = Path(__file__).resolve().parents[1]


def test_public_user_profile_and_diagnostics():
    profile = Path(os.environ["LOCALAPPDATA"]) / "LocalFolderBridge" / "Tunnel"
    assert tunnel.USER_CONFIG == profile / "connection.dpapi"
    assert local_status.pipe_name().startswith(r"\\.\pipe\LocalFolderBridge.Public.ChatGPT.v1.")
    script = (ROOT / "status.ps1").read_text(encoding="utf-8-sig")
    assert "LocalFolderBridge.Public.$product.v1." in script
    assert build.APP_NAME == "LocalFolderBridge-Tunnel"
    assert build.APP_NAME + ".exe" in script
    assert r"Local\LocalFolderBridge.Public.Tunnel." in (ROOT / "main.py").read_text(encoding="utf8")


def test_package_data_is_explicit(tmp_path, monkeypatch):
    # A developer's untracked files in these directories must stay out of the EXE.
    monkeypatch.setattr(build, "HERE", tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "draft.txt").write_text("test-only", encoding="utf8")
    monkeypatch.setattr(build, "VENDOR", tmp_path / "vendor")
    build.VENDOR.mkdir()
    (build.VENDOR / "extra.dat").write_bytes(b"test-only")
    expected = {"assets/folder.ico", "assets/ThirdPartyNotices.txt"}
    expected.update({"vendor/tunnel-client.exe", "vendor/LICENSE", "vendor/NOTICE",
                     "vendor/tunnel-client-v0.0.23-windows-amd64-licenses.txt",
                     "vendor/tunnel-client-v0.0.23-windows-amd64.spdx.json"})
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
