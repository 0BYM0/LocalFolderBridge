"""Offline build recipe checks. Never fetch a language pack in the test suite."""
import hashlib
from io import BytesIO
from pathlib import Path

import pytest


def test_missing_language_pack_checked_and_cached_before_reuse(files, monkeypatch):
    import build_ocr

    payload = b"synthetic-model"
    expected = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(build_ocr, "MODELS", {"eng.traineddata": expected})
    monkeypatch.setattr(build_ocr.urllib.request, "urlopen", lambda *a, **k: BytesIO(payload))
    build_ocr.prepare(files)
    cached = files / "tessdata" / "eng.traineddata"
    assert cached.read_bytes() == payload
    monkeypatch.setattr(build_ocr.urllib.request, "urlopen", lambda *a, **k: pytest.fail("online"))
    build_ocr.prepare(files)
    cached.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256"):
        build_ocr.prepare(files)
    assert cached.read_bytes() == b"tampered"


def test_rejected_download_is_never_published(files, monkeypatch):
    import build_ocr

    monkeypatch.setattr(build_ocr.urllib.request, "urlopen", lambda *a, **k: BytesIO(b"invalid"))
    with pytest.raises(ValueError, match="SHA-256"):
        build_ocr.prepare(files)
    assert not list(files.rglob("*.traineddata"))


def test_bundle_contains_only_pinned_languages_and_wheel_binaries(files):
    import build_ocr

    (files / "tessdata").mkdir()
    (files / "tessdata" / "other.traineddata").write_bytes(b"ignored")
    argv = build_ocr.freeze_args(files)
    options = list(zip(argv[::2], argv[1::2], strict=True))
    languages = [Path(v.split(";")[0]).name for k, v in options
                 if k == "--add-data" and v.endswith(";tessdata")]
    assert sorted(languages) == ["chi_sim.traineddata", "eng.traineddata"]
    bins = [Path(v.split(";")[0]) for k, v in options if k == "--add-binary" and v.endswith(";tesserocr.libs")]
    assert any(p.name.startswith("tesseract") for p in bins)
    assert any(p.name.startswith("leptonica") for p in bins)
    assert all(p.is_file() for p in bins)
    assert ("--collect-binaries", "pypdfium2_raw") in options
    assert ("--collect-data", "pypdfium2_raw") in options
    assert ("--collect-data", "pypdfium2") in options


def test_notices_include_nonstandard_license_names_and_avoid_binary_text():
    import build_ocr

    notices = build_ocr.notices()
    for name in ("tessdata_fast", "Apache License", "leptonica-license.txt",
                 "pdfium.txt", "BSD-3-Clause.txt", "icu.txt"):
        assert name in notices
    assert "\0" not in notices
