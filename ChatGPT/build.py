"""Rebuild from a clean Windows x64 CPython 3.12 environment; see README.md."""

import argparse
import hashlib
import os
import ssl
import subprocess
import sys
import urllib.request
import zipfile
from importlib import metadata
from pathlib import Path

import build_ocr

HERE = Path(__file__).resolve().parent
APP_NAME = "LocalFolderBridge-Tunnel"
VENDOR = HERE / "vendor"
ZIP_NAME = "tunnel-client-v0.0.23-windows-amd64.zip"
ZIP_SHA256 = "9a6916c05318ec1eca4caeb2b1706e6f888560476633784aa93b887519bc5e36"
URL = "https://github.com/openai/tunnel-client/releases/download/v0.0.23/" + ZIP_NAME


VENDOR_FILES = (
    "tunnel-client.exe",
    "LICENSE",
    "NOTICE",
    ZIP_NAME.replace(".zip", "-licenses.txt"),
    ZIP_NAME.replace(".zip", ".spdx.json"),
)


def client(cache):
    zip_path = cache / ZIP_NAME
    if not zip_path.exists():
        urllib.request.urlretrieve(URL, zip_path)
    if hashlib.sha256(zip_path.read_bytes()).hexdigest() != ZIP_SHA256:
        raise ValueError("Unexpected OpenAI release SHA-256")
    VENDOR.mkdir(exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        for name in VENDOR_FILES:
            (VENDOR / name).write_bytes(archive.read(name))
    from tunnel import verify_client

    verify_client()


def icon():
    from PIL import Image, ImageDraw

    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([9, 15, 247, 243], radius=54, fill="#07634f")
    d.rounded_rectangle([48, 64, 119, 120], radius=13, fill="#88d3ae")
    d.polygon([(107, 64), (128, 86), (107, 95)], fill="#88d3ae")
    d.rounded_rectangle([48, 84, 208, 190], radius=13, fill="#88d3ae")
    d.rounded_rectangle([48, 103, 208, 190], radius=13, fill="#f5faf7")
    d.line([(100, 145), (120, 163), (159, 126)], width=12, fill="#07634f", joint="curve")
    for x, y in [(100, 145), (159, 126)]:
        d.ellipse([x - 5, y - 5, x + 5, y + 5], fill="#07634f")
    dest = HERE / "assets" / "folder.ico"
    dest.parent.mkdir(exist_ok=True)
    im.save(dest, sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])


def bundle_args():
    """Do not recursively collect an operator's vendor or assets directory."""
    args = []
    for name in ("folder.ico", "ThirdPartyNotices.txt"):
        args.extend(["--add-data", str(HERE / "assets" / name) + ";assets"])
    for member in VENDOR_FILES:
        args.extend(["--add-data", str(VENDOR / member) + ";vendor"])
    return args


def tls_policy_args():
    # A managed Python distribution may require a supplemental public CA
    # distrust list next to ssl.py. Stock CPython has no such file.
    policy = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
    if not policy.is_file():
        return []
    import re
    if not re.fullmatch(
        rb"-----BEGIN TRUSTED CERTIFICATE-----[A-Za-z0-9+/=\r\n]+"
        rb"-----END TRUSTED CERTIFICATE-----\s*", policy.read_bytes()
    ):
        raise ValueError("Unexpected TLS policy bundle")
    return ["--add-data", str(policy) + ";."]


def notices():
    from endpoint import VERSION

    data = [
        f"LocalFolderBridge Tunnel {VERSION} / Third-party notices and copyright information\n",
        "This local build includes the OpenAI tunnel-client v0.0.23 (Windows x64).",
        "https://github.com/openai/tunnel-client/releases/tag/v0.0.23",
        "The tunnel-client binary is unmodified. The optional cloudflared binary is not included.",
    ]
    for member in VENDOR_FILES:
        f = VENDOR / member
        if f.suffix not in (".json", ".exe"):
            data.extend(["\n" + f.name + "\n", f.read_text(encoding="utf-8", errors="replace")])
    for path in [
        Path(sys.base_prefix) / "LICENSE.txt",
        *(Path(sys.base_prefix) / "tcl").glob("*/license.terms"),
    ]:
        if path.exists():
            data.extend(["\nPython / Tcl / Tk\n", path.read_text(encoding="utf-8", errors="replace")])
    data.append(build_ocr.notices())
    # Include locked build inputs only. Unrelated packages in a developer's
    # environment do not belong in the dependency notices.
    pins = (HERE / "requirements-lock.txt").read_text(encoding="utf-8").splitlines()
    for pin in pins:
        if not pin.strip() or pin.startswith("#"):
            continue
        package, version = pin.split()[0].split("==")
        dist = metadata.distribution(package)
        if dist.version != version:
            raise ValueError(f"Version mismatch for {package}. Install the locked dependencies.")
        name = dist.metadata["Name"]
        if name.lower() in build_ocr.PACKAGES:
            continue
        data.append("\n----------------\n" + name + " " + dist.version)
        for file in dist.files or []:
            if any(
                file.name.lower().startswith(n) for n in ("license", "copying", "notice", "licence")
            ) and file.suffix not in (".pyc", ".py", ".c", ".pyd"):
                f = Path(dist.locate_file(file))
                if f.is_file():
                    data.append(f.read_text(encoding="utf-8", errors="replace"))
    (HERE / "assets" / "ThirdPartyNotices.txt").write_text("\n".join(data), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, default=HERE / "build")
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(exist_ok=True, parents=True)
    os.chdir(HERE)
    build_ocr.prepare(HERE)
    icon()
    client(work)
    notices()
    if args.prepare:
        return
    env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work / "pyinstaller-cache"))
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--exclude-module", "PIL.ImageMath",
            "--exclude-module", "PIL._imagingmath",
            "--windowed",
            "--noupx",
            *build_ocr.freeze_args(HERE),
            *tls_policy_args(),
            "--name",
            APP_NAME,
            "--icon",
            str(HERE / "assets" / "folder.ico"),
            *bundle_args(),
            "--hidden-import",
            "win32timezone",
            "--collect-data",
            "jsonschema_specifications",
            "--copy-metadata",
            "mcp",
            "--copy-metadata",
            "mcp-types",
            "--exclude-module",
            "pytest",
            "--exclude-module",
            "_pytest",
            "--exclude-module",
            "IPython",
            "--exclude-module",
            "numpy",
            "--exclude-module",
            "matplotlib",
            "--distpath",
            str(work / "dist"),
            "--workpath",
            str(work / "freeze"),
            "--specpath",
            str(work),
            str(HERE / "main.py"),
        ],
        check=True,
        env=env,
    )


if __name__ == "__main__":
    main()
