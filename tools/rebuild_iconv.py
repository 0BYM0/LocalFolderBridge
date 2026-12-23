"""Prepare or build replacement DLLs from the LocalFolderBridge library source ZIP."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import tarfile

SOURCE = "libiconv-1.18.tar.gz"
SHA256 = "3b08f5f4f9b4eb82f151a7040bfd6fe6c6fb922efe4b1659c66ea933276965e8"
PATCHES = {
    "CMakeLists.txt.patch": ("CMakeLists.txt", "ffeb70e53b079243d3ec6797ea4b0fbc21cef627b815a09205f3bc6e840a3994"),
    "config.h.patch": ("config.h.cmake", "cf5d898220e415f134d3cee39162d8f99a47031287cdc7a7e33b9b9059956d08"),
    "configure.cmake.patch": ("configure.cmake", "338bc0981d0084ccd0d87732f3f89805b8ae805ff8d2fe7ea6e489c2df111aa6"),
}
DLL_NAMES = {
    "charset": "charset-4983c202d0424ad6e271741fb9453b7a",
    "iconv": "iconv-c2d775a215adb752cf5ad8784a130aa6",
}


def prepare(bundle, work):
    archive = bundle / SOURCE
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Check the GNU source archive before preparing the tree.")
    work.mkdir(parents=True, exist_ok=False)
    with tarfile.open(archive, "r:gz") as package:
        if any(not (m.isfile() or m.isdir()) for m in package):
            raise ValueError("Unexpected non-file in the source archive.")
        package.extractall(work, filter="data")
    tree = work / "libiconv-1.18"
    for patch, (name, digest) in PATCHES.items():
        added = (bundle / "feedstock" / "recipe" / patch).read_bytes().splitlines()[3:]
        if any(not line.startswith(b"+") for line in added):
            raise ValueError("Expected an addition-only Windows build patch.")
        content = b"".join(line[1:] + b"\n" for line in added)
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("Check the Windows recipe version.")
        with (tree / name).open("xb") as out:
            out.write(content)

    # Build with the names used by the wheel, so the linker also writes the right import.
    with (tree / "CMakeLists.txt").open("a", encoding="utf-8", newline="\n") as cmake:
        cmake.write("\n# LocalFolderBridge, 2026-12-23. Match the two DLL names in the Windows wheel.\n")
        for target, output in DLL_NAMES.items():
            cmake.write(f'set_target_properties({target} PROPERTIES PREFIX "" OUTPUT_NAME "{output}")\n')
    return tree


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new directory outside the application folder")
    parser.add_argument("--bundle", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--build", action="store_true", help="compile an already prepared, optionally modified tree")
    args = parser.parse_args()
    if not args.build:
        print("Edit the library sources here before building:", prepare(args.bundle, args.work))
        return

    tree = args.work / "libiconv-1.18"
    build = args.work / "build"
    subprocess.run(["cmake", "-S", str(tree), "-B", str(build), "-G", "Ninja",
                    "-DCMAKE_BUILD_TYPE=Release"], check=True)
    subprocess.run(["cmake", "--build", str(build), "--target", "charset", "iconv"], check=True)
    for name in DLL_NAMES.values():
        path = build / (name + ".dll")
        if not path.is_file():
            raise FileNotFoundError(path)
        print(path)


if __name__ == "__main__":
    main()
