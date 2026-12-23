"""Prepare a Windows x64 onedir build. Keep notices, source offers and tests separate."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import shutil
import stat
import struct


# Only these three unsigned, redistributable modules from the locked OCR wheel
# import its private copy of the Visual C++ runtime. Never modify Microsoft's code.
CLIENTS = {
    "tesserocr.cp312-win_amd64.pyd": "5d21cd3cf583fab964534e7b8a1aa93e7c778e53ed583d7d2abbc8a8524fe1a8",
    "Lerc-6327da11690eb9d3a15269759221b0b7.dll": "ec58419b0969396ac398836e14d9fc78440b640befac9d1480afa077f6d7ba74",
    "tesseract55-a353c6df28c139558755a8cce82db953.dll": "a55863277f34a0e062b438b1db10b6a9148e3ee9ccabdb8ca55be2210c9a2f73",
}
PRIVATE = b"msvcp140-7c26614e1d733892c2deac7e245ce115.dll"
SYSTEM = b"MSVCP140.dll"
SHARED = {
    "charset-4983c202d0424ad6e271741fb9453b7a.dll": "4983c202d0424ad6e271741fb9453b7a833bb1697854bc37046db39618234f14",
    "iconv-c2d775a215adb752cf5ad8784a130aa6.dll": "2005b066f9281f1be2914faf44fac2d1c96ed6946cc4a42f3bcca00b23c5be06",
}
RUNTIME = re.compile(
    r"(?i)(?:api-ms-win-|ext-ms-win-|ucrtbase|msvcp\d|msvcr\d|vcruntime\d|vccorlib\d|"
    r"vcomp\d|vcamp\d|concrt\d|msdia\d|vc_redist|vcredist)"
)
OMIT = {"vcruntime140.dll", "vcruntime140_1.dll", PRIVATE.decode()}
BOILERPLATE = ("ucrt", "vc", "vc14_runtime", "vcomp14")


def verified(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Unreviewed native library. Recheck the release inputs.")


def use_installed_runtime(name, data):
    """Use the supported system DLL name while keeping the module code unchanged."""
    import pefile

    verified(data, CLIENTS[name])
    with pefile.PE(data=data, fast_load=True) as pe:
        if pe.FILE_HEADER.Machine != 0x8664 or pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size:
            raise ValueError("Unexpected machine type or signed image")
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        modules = [e.dll for e in pe.DIRECTORY_ENTRY_IMPORT]
        matches = [e for e in pe.DIRECTORY_ENTRY_IMPORT if e.dll.lower() == PRIVATE]
        if len(matches) != 1:
            raise ValueError("Import table does not match the approved wheel")
        pos = pe.get_offset_from_rva(matches[0].struct.Name)
        checksum = pe.OPTIONAL_HEADER.get_field_absolute_offset("CheckSum")
        if data[pos:pos + len(PRIVATE) + 1].lower() != PRIVATE + b"\0":
            raise ValueError("Unexpected import name")
    result = bytearray(data)
    result[pos:pos + len(PRIVATE)] = SYSTEM.ljust(len(PRIVATE), b"\0")
    with pefile.PE(data=bytes(result), fast_load=True) as pe:
        struct.pack_into("<I", result, checksum, pe.generate_checksum())
    with pefile.PE(data=bytes(result), fast_load=True) as pe:
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        if not pe.verify_checksum() or [e.dll for e in pe.DIRECTORY_ENTRY_IMPORT] != [
            SYSTEM if x.lower() == PRIVATE else x for x in modules
        ]:
            raise ValueError("Could not verify the system runtime dependency")
    return bytes(result)


def portable_notices(data):
    # The wheel also carries EULAs for runtimes which this distribution omits.
    text = data.decode("utf-8").replace("\r\n", "\n")
    for entry in BOILERPLATE:
        text = re.sub(
            rf"(?ms)^tesserocr/\.wheel-licenses/{entry}/[^\n]+\n.*?(?=^tesserocr/\.wheel-licenses/|^----------------\n|\Z)",
            "", text,
        )
    return text.encode("utf-8")


def stage(source, target):
    source = source.resolve(strict=True)
    target = target.resolve()
    if source.name not in ("LocalFolderBridge-Tunnel", "LocalFolderBridge-Paired"):
        raise ValueError("Use the application's onedir output directory")
    if target.exists() or target.is_relative_to(source) or not (source / "_internal").is_dir():
        raise ValueError("Use a new directory outside the raw build")
    if not (source / (source.name + ".exe")).is_file():
        raise ValueError("No application executable")
    native, shared, omitted = set(), set(), set()
    for item in sorted(source.rglob("*")):
        if item.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Reparse point in build")
        if not item.is_file():
            continue
        rel = item.relative_to(source)
        name = item.name
        lower = name.lower()
        if RUNTIME.match(name):
            if lower not in OMIT:
                raise ValueError(f"Review extra native runtime {name}")
            omitted.add(lower)
            continue
        if rel.as_posix().startswith("_internal/licenses/tesserocr/.wheel-licenses/"):
            if rel.parts[4] in BOILERPLATE:
                continue
        if lower.startswith(("ngrok", "_imagingmath", "codex-rejected-cas")) or lower.endswith(
            (".pdb", ".docx", ".dpapi", ".log", ".key", ".pem", ".ini", ".yml", ".yaml", ".env")
        ):
            raise ValueError(f"Unexpected build input {name}")
        data = item.read_bytes()
        if name in CLIENTS:
            if name in native:
                raise ValueError("Duplicate native module")
            data = use_installed_runtime(name, data)
            native.add(name)
        if name in SHARED:
            if rel.parent.as_posix() != "_internal/tesserocr.libs" or name in shared:
                raise ValueError("A library must have one replaceable location")
            verified(data, SHARED[name])
            shared.add(name)
        if name == "ThirdPartyNotices.txt":
            data = portable_notices(data)
        dest = target / rel
        dest.parent.mkdir(exist_ok=True, parents=True)
        with dest.open("xb") as out:
            out.write(data)
    if native != set(CLIENTS) or shared != set(SHARED) or PRIVATE.decode() not in omitted:
        raise ValueError("Incomplete set of native dependencies")
    print("Prepared", source.name, "with external Microsoft Visual C++ runtime")
    print("Add the release licenses, corresponding source and documentation before distribution.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    stage(args.source, args.target)
