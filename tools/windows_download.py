"""Package an already reviewed application directory with the NSIS zlib stub."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

COMPILER = {
    "Bin/makensis.exe": "65343c225ec88393cc4453b0963caf63f763f42f48cb55736d51893ff2e29d4a",
    "Bin/zlib1.dll": "c78eab41b346598736be1196eb949660b710356ad83204f6ef5bf9585c94731e",
    # NSIS loads its default stub before reading SetCompressor /SOLID.
    "Stubs/zlib-x86-unicode": "577beebf93003432c0104641d8a7e49ca8366253eece062dd5bec8ad2ad87a09",
    "Stubs/zlib_solid-x86-unicode": "5c376c4b417d81cb17fcb576471b64abb49d6d99ef75699d4968d803ea5d5f4e",
    "Contrib/Language files/English.nlf": "1af27bb146b370531de867dc8eaabb8203504c488294b01a0980e2e6f5a84ea0",
    "Contrib/Language files/SimpChinese.nlf": "4d03518f6b472fa46d7b3719ded4eff0f1a458893feb0d0b7da2a29d65027657",
    "COPYING": "388357c1215ff403c5ebde3a5ecd273e68f8b79a579996775245d1ee65442aba",
}
BLOCKED = re.compile(
    r"(?i)^(?:ngrok|cloudflared|vcruntime|msvcp[0-9]|vcomp[0-9]|api-ms-win|ucrtbase|vc_redist|"
    r"_imagingmath|\.env|public-url\.txt|\.git(?:$|ignore)|__pycache__)"
)
REQUIRED = {
    "LICENSE", "NOTICE", "START-HERE.txt", "使用说明.txt", "status.ps1",
    "_internal/assets/ThirdPartyNotices.txt", "_internal/assets/folder.ico",
    "licenses/LocalFolderBridge-library-sources.zip", "licenses/LGPL-2.1.txt",
    "licenses/MPL-2.0.txt", "licenses/Interpreter.txt", "licenses/Python-packages.txt",
    "licenses/Native-libraries.txt", "licenses/NSIS.txt", "licenses/Rust.txt",
    "licenses/CHANGES.txt", "licenses/README.txt",
}


def check(folder, adapter):
    files = set()
    if not folder.is_dir() or folder.is_junction() or folder.is_symlink():
        raise ValueError("Expected a regular directory")
    for path in folder.rglob("*"):
        if path.is_junction() or path.is_symlink() or BLOCKED.match(path.name):
            raise ValueError("A link, private file or unapproved dependency was found")
        if path.is_dir():
            continue
        if not path.is_file() or path.suffix.lower() in {
            ".key", ".pem", ".pdb", ".dpapi", ".log", ".env", ".yml", ".yaml", ".ini", ".nsi"
        }:
            raise ValueError("Unexpected file in the payload")
        files.add(path.relative_to(folder).as_posix())
    required = REQUIRED.copy()
    launchers = {f"LocalFolderBridge-{adapter}.exe"}
    if adapter == "Tunnel":
        required.update({"_internal/vendor/LICENSE", "_internal/vendor/NOTICE", "licenses/Tunnel-Go.txt"})
        launchers.add("_internal/vendor/tunnel-client.exe")
    elif adapter == "Paired":
        required.add("chrome/manifest.json")
    else:
        raise ValueError("Unsupported adapter")
    if not required <= files or launchers != {p for p in files if p.lower().endswith(".exe")}:
        raise ValueError("Incomplete or unexpected package")
    if len(max(files, key=len)) > 95:
        raise ValueError("Check the destination length limit")
    if hashlib.sha256((folder / "licenses/NSIS.txt").read_bytes()).hexdigest() != COMPILER["COPYING"]:
        raise ValueError("Installer notice mismatch")


# No plug-ins, registry entries, uninstaller or post-install command.
SCRIPT = r'''
Unicode true
SetCompressor /SOLID zlib
SetDateSave off
CRCCheck force
RequestExecutionLevel user
ManifestDPIAware true
Name "LocalFolderBridge-@ADAPTER@"
OutFile "@OUTPUT@"
InstallDir "$EXEDIR\LocalFolderBridge-@ADAPTER@"
Icon "@INPUT@\_internal\assets\folder.ico"
VIProductVersion "0.1.1.0"
VIAddVersionKey /LANG=1033 "ProductName" "LocalFolderBridge"
VIAddVersionKey /LANG=1033 "CompanyName" "LocalFolderBridge contributors"
VIAddVersionKey /LANG=1033 "FileDescription" "LocalFolderBridge @ADAPTER@ portable files for Windows x64"
VIAddVersionKey /LANG=1033 "FileVersion" "0.1.1"
VIAddVersionKey /LANG=1033 "LegalCopyright" "Copyright 2026 LocalFolderBridge contributors"

Page directory
Page instfiles
LoadLanguageFile "@NSISDIR@\Contrib\Language files\English.nlf"
LoadLanguageFile "@NSISDIR@\Contrib\Language files\SimpChinese.nlf"
LangString DirectoryInfo 1033 "Choose a new local folder that only you can write to. Use a short path. After extraction, open LocalFolderBridge-@ADAPTER@.exe inside it. No shortcuts or services are created."
LangString DirectoryInfo 2052 "请选择尚不存在的本机文件夹，路径尽量短，并确保只有你可以写入。解压后，打开该目录里的 LocalFolderBridge-@ADAPTER@.exe。不会创建快捷方式或系统服务。"
LangString OpenInfo 1033 "Open LocalFolderBridge-@ADAPTER@.exe in the new folder."
LangString OpenInfo 2052 "请到新目录中打开 LocalFolderBridge-@ADAPTER@.exe。"
LangString ExtractButton 1033 "Extract"
LangString ExtractButton 2052 "解压"
LangString InvalidFolder 1033 "Choose a different, new folder with a short path."
LangString InvalidFolder 2052 "请改用尚不存在的短路径目录。"
DirText "$(DirectoryInfo)"
InstallButtonText "$(ExtractButton)"
CompletedText "$(OpenInfo)"
ShowInstDetails show

Function CheckFolder
    StrLen $0 "$INSTDIR"
    IntCmp $0 150 +1 +1 bad
    IfFileExists "$INSTDIR" bad
    IfFileExists "$INSTDIR\*.*" bad
    Return
    bad:
        SetErrorLevel 9
        Abort
FunctionEnd

Function .onVerifyInstDir
    Call CheckFolder
FunctionEnd

Section
    Call CheckFolder
    SetErrorLevel 0
    SetOverwrite off
    ClearErrors
    SetOutPath "$INSTDIR"
    IfErrors fail
    File /r "@INPUT@\*.*"
    IfErrors fail
    DetailPrint "$INSTDIR\LocalFolderBridge-@ADAPTER@.exe"
    Goto done
    fail:
        SetErrorLevel 10
        Abort "$(InvalidFolder)"
    done:
SectionEnd
'''


def make(folder, adapter, nsis, output):
    check(folder, adapter)
    folder = folder.resolve()
    target = output.resolve() / f"LocalFolderBridge-{adapter}-Windows-x64.exe"
    if target.exists() or target.is_relative_to(folder) or not target.parent.is_dir():
        raise ValueError("Use a new output outside the payload")
    for name, digest in COMPILER.items():
        if hashlib.sha256((nsis / name).read_bytes()).hexdigest() != digest:
            raise ValueError("Use the reviewed NSIS distribution")
    for path in (folder, target, nsis.resolve()):
        if any(c in str(path) for c in ('$', '"', '\n', '\r', '@', '!')):
            raise ValueError("Choose a simpler build path")
    script = SCRIPT.replace("@ADAPTER@", adapter).replace("@INPUT@", str(folder))
    script = script.replace("@OUTPUT@", str(target)).replace("@NSISDIR@", str(nsis.resolve()))
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "portable.nsi"
        path.write_text(script, encoding="utf-8-sig")
        subprocess.run([str((nsis / "Bin/makensis.exe").resolve()), "/NOCONFIG", "/V2", "/WX", str(path)],
                       cwd=temp, check=True)
    print(target.name, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("adapter", choices=["Tunnel", "Paired"])
    parser.add_argument("nsis", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    make(args.folder, args.adapter, args.nsis, args.output)
