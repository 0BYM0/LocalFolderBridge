"""Assemble the two shared libraries' source and the source data used by libpsl.

Inputs are the original archives and license texts listed in docs/windows-release.md.
This command never downloads or executes upstream build scripts.
"""

import argparse
import hashlib
from pathlib import Path
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FEEDSTOCK = "libiconv-feedstock-c7fdcb1b68d6579a08d0c5dc5f34cbbf38780538/"
INPUTS = {
    "libiconv-1.18.tar.gz": "3b08f5f4f9b4eb82f151a7040bfd6fe6c6fb922efe4b1659c66ea933276965e8",
    "recipe-source.zip": "dbe5b2842470ded22eba91e0cd19f63f06dfa6b25becf416b382ab7e2aa93b99",
    "LuaDist-COPYRIGHT.txt": "d3e4572c1e45112c2cfb45f62edf88850a82223c4928ae849f907c0491977a7e",
    "delvewheel-1.13.2.tar.gz": "e04b40d8186d80d3ef74dc8571b5d15026b7a8858e89312692a2b09fbcc67b0e",
    "libpsl-0.23.1.tar.gz": "8fbb03054556498ba9c4cc48fcaa36a4483748c6504a65bdb9ba348f555b0e56",
    "MPL-2.0.txt": "66a3107d5ad6a058aab753eaac2047ccb2ed0e39465dd0fe5844da3e300d5172",
}


def bundle(inputs, output):
    for name, expected in INPUTS.items():
        if hashlib.sha256((inputs / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Unexpected input {name}")
    files = {name: (inputs / name).read_bytes() for name in INPUTS
             if name not in ("recipe-source.zip", "libpsl-0.23.1.tar.gz")}
    files["README.md"] = (ROOT / "docs/library-sources.md").read_bytes()
    files["rebuild_iconv.py"] = (ROOT / "tools/rebuild_iconv.py").read_bytes()
    for name in ("LICENSE", "NOTICE"):
        files["LocalFolderBridge-" + name + ".txt"] = (ROOT / name).read_bytes()

    with tarfile.open(inputs / "libiconv-1.18.tar.gz") as gnu:
        files["COPYING.LIB"] = gnu.extractfile("libiconv-1.18/COPYING.LIB").read()
    with zipfile.ZipFile(inputs / "recipe-source.zip") as recipe:
        for path in recipe.namelist():
            rel = path.removeprefix(FEEDSTOCK)
            if rel == "LICENSE.txt" or (rel.startswith("recipe/") and not rel.endswith("/")):
                files["feedstock/" + rel] = recipe.read(path)
    with tarfile.open(inputs / "libpsl-0.23.1.tar.gz") as psl:
        files["public_suffix_list.dat"] = psl.extractfile("libpsl-0.23.1/list/public_suffix_list.dat").read()
        files["libpsl-LICENSE.txt"] = psl.extractfile("libpsl-0.23.1/LICENSE").read()
        files["libpsl-Chromium.txt"] = psl.extractfile("libpsl-0.23.1/src/LICENSE.chromium").read()
    if hashlib.sha256(files["public_suffix_list.dat"]).hexdigest() != (
        "fe6adc7fb8014f57d28d69b18d0aa3e581efb432544922e12131a5d4a87bd954"
    ):
        raise ValueError("Unexpected Public Suffix List revision")

    files["SHA256SUMS.txt"] = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in sorted(files.items())
    ).encode("ascii")
    with zipfile.ZipFile(output, "x") as z:
        for name, data in sorted(files.items()):
            item = zipfile.ZipInfo(name, (2026, 12, 23, 0, 0, 0))
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            z.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    bundle(args.inputs, args.output)
