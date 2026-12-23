"""Reproducible build inputs for offline PDF rendering and OCR, Windows x64."""
import hashlib
from importlib import metadata
from pathlib import Path
import urllib.request

REVISION = "87416418657359cb625c412a48b6e1d6d41c29bd"
BASE = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{REVISION}/"
MODELS = {
    "chi_sim.traineddata": "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730",
    "eng.traineddata": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}
LICENSE_HASH = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
PACKAGES = ("pypdfium2", "tesserocr")


def prepare(root):
    folder = root / "tessdata"
    folder.mkdir(exist_ok=True)
    for name, digest in MODELS.items():
        path = folder / name
        cached = path.is_file()
        if cached:
            data = path.read_bytes()
        else:
            with urllib.request.urlopen(BASE + name, timeout=60) as response:
                data = response.read(8 << 20)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected tessdata_fast SHA-256 for {name}")
        if not cached:
            with path.open("xb") as stream:
                stream.write(data)


def _licenses(name):
    dist = metadata.distribution(name)
    for item in sorted(dist.files or []):
        if len(item.parts) > 2 and item.parts[1] == "licenses":
            path = Path(dist.locate_file(item))
            if not path.is_file():
                raise ValueError(f"Missing {name} notice {item}")
            yield Path(*item.parts[2:]), path


def notices():
    # These wheels ship notices under names like pdfium.txt and leptonica-license.txt.
    # Their metadata, not filename prefixes, identifies the complete license trees.
    lines = [
        f"\nTesseract tessdata_fast {REVISION} (chi_sim, eng)\n{BASE}LICENSE",
        "The model license is identical to the Tesseract Apache-2.0 license below.",
    ]
    model_license = False
    for name in PACKAGES:
        lines.append(f"\n----------------\n{name} {metadata.version(name)}")
        files = list(_licenses(name))
        if not files:
            raise ValueError(f"Missing license files for {name}")
        for label, path in files:
            lines.append(f"\n{name}/{label.as_posix()}\n")
            if path.suffix.lower() == ".docx":
                lines.append("Original binary document included in the application bundle.")
                continue
            data = path.read_bytes()
            if label.as_posix().endswith("tesseract/tesseract/LICENSE"):
                model_license = hashlib.sha256(data).hexdigest() == LICENSE_HASH
            lines.append(data.decode("utf-8", errors="replace"))
    if not model_license:
        raise ValueError("No matching tessdata_fast license in the Tesseract wheel")
    return "\n".join(lines)


def freeze_args(root):
    args = [
        "--hidden-import", "tesserocr.tesserocr",
        "--hidden-import", "pypdfium2",
        "--collect-binaries", "pypdfium2_raw",
        "--collect-data", "pypdfium2_raw",
        "--collect-data", "pypdfium2",
    ]
    for name in MODELS:
        args.extend(["--add-data", str(root / "tessdata" / name) + ";tessdata"])
    # delvewheel puts hashed DLLs in a sibling directory, outside tesserocr/.
    wheel = metadata.distribution("tesserocr")
    dlls = [
        f for f in wheel.files or []
        if f.parts[0] == "tesserocr.libs" and f.suffix.lower() == ".dll"
    ]
    if not dlls:
        raise ValueError("Expected tesserocr Windows wheel with bundled libraries")
    for item in sorted(dlls):
        args.extend(["--add-binary", str(wheel.locate_file(item)) + ";tesserocr.libs"])
    for name in PACKAGES:
        for label, path in _licenses(name):
            if path.suffix.lower() == ".docx":
                args.extend(["--add-data", f"{path};licenses/{name}/{label.parent.as_posix()}"])
    return args
