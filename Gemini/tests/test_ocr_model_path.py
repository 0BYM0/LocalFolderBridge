"""Exercise the installed model path, independent of the user's working directory."""
from io import BytesIO
from pathlib import Path
import shutil

import pytest


def _page():
    from PIL import Image, ImageDraw, ImageFont

    page = Image.new("RGB", (1200, 650), "white")
    draw = ImageDraw.Draw(page)
    font = ImageFont.truetype("arial.ttf", 60)
    for y in (95, 205, 315):
        draw.text((110, y), "ORCHARD SAMPLE 7328", font=font, fill="black")
    stream = BytesIO()
    page.save(stream, "PDF", resolution=144)
    return stream.getvalue()


def test_model_path_in_unicode_installation(tmp_path, monkeypatch):
    import documents

    resources = tmp_path / "安装 目录 Ω"
    models = resources / "tessdata"
    models.mkdir(parents=True)
    source = Path(documents.__file__).resolve().parent / "tessdata"
    for model in ("chi_sim.traineddata", "eng.traineddata"):
        shutil.copyfile(source / model, models / model)
    monkeypatch.setattr(documents, "__file__", str(resources / "documents.py"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TESSDATA_PREFIX", str(tmp_path / "unused"))
    before = Path.cwd()
    assert "7328" in documents._render_pdf(_page(), 0, preview=False)
    assert Path.cwd() == before


def test_ocr_failure_restores_working_directory(tmp_path, monkeypatch):
    import documents
    import tesserocr

    resources = tmp_path / "未完成 安装"
    (resources / "tessdata").mkdir(parents=True)
    monkeypatch.setattr(documents, "__file__", str(resources / "documents.py"))
    monkeypatch.chdir(tmp_path)
    before = Path.cwd()

    def fail(**kwargs):
        assert (Path.cwd() / kwargs["path"]).resolve() == resources / "tessdata"
        raise RuntimeError("model initialization failed")

    monkeypatch.setattr(tesserocr, "PyTessBaseAPI", fail)
    with pytest.raises(RuntimeError, match="model initialization failed"):
        documents._render_pdf(_page(), 0, preview=False)
    assert Path.cwd() == before
