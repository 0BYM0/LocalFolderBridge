# Windows packaging notes

[Build from source](../CONTRIBUTING.md) · [Notices](../THIRD_PARTY.md) · [Library source](library-sources.md) · [中文说明](#中文说明)

These notes describe v0.1.1. They distinguish a local PyInstaller build from the two downloads. The release includes human-reviewed license and attribution files. The scripts do not determine whether you have the right to distribute a new build.

## Build inputs

- Windows x64. The release interpreter is the [20261215 standalone build](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) of CPython 3.12.16, `x86_64-pc-windows-msvc-install_only`. Its archive SHA-256 is `b5bd28026facbca690b9bd546d98e638a1fa9351298de0896f0d31073c4e7a81`. The same build's PGO full archive supplies runtime notices.
- Use a separate environment per adapter with [Tunnel](../ChatGPT/requirements-lock.txt) or [Paired](../Gemini/requirements-lock.txt) hashes. Install only the locked wheels. Run `build.py --prepare`, the tests and `build.py` as described in the [contribution guide](../CONTRIBUTING.md). The builders verify the OCR data and the Tunnel builder checks the official client archive. The release environment contains no ngrok SDK.
- Use the ZIP build of [NSIS 3.13](https://sourceforge.net/projects/nsis/files/NSIS%203/3.13/), SHA-256 `ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8`. Extract it in a separate tool directory. The script verifies the compiler, its zlib DLL, both required stubs, language resources and license, and disables the global compiler configuration.

## Stage a clean directory

From the repository root, adapt these paths for one build. Use a fresh output path each time. The virtual environment needs the pinned `pefile` module.

```powershell
$py = '.\ChatGPT\.venv\Scripts\python.exe'
& $py -B tools\stage_windows.py .\ChatGPT\build\dist\LocalFolderBridge-Tunnel C:\lfb-work\Tunnel
```

For Paired substitute `Gemini` and `Paired`. This step omits Microsoft's runtime DLLs and updates only the private C++ runtime import and PE checksum of three known, unsigned OCR modules. The script stops on unexpected inputs. It leaves the raw build unchanged. The installed Microsoft [v14 x64 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) supplies these libraries.

Keep the two GNU DLLs in their shared, replaceable location. The pinned hashes in the staging script check build provenance. Neither the app nor the installer reapplies them when users run the program.

## Prepare the corresponding source

The [source ZIP](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/LocalFolderBridge-library-sources.zip) is included in both packages. The [assembly script](../tools/library_sources.py) expects these files in a single input directory and verifies their SHA-256 values.

| Local filename | Source |
|---|---|
| `libiconv-1.18.tar.gz` | [GNU](https://ftp.gnu.org/gnu/libiconv/libiconv-1.18.tar.gz) |
| `recipe-source.zip` | [conda-forge feedstock](https://codeload.github.com/conda-forge/libiconv-feedstock/zip/c7fdcb1b68d6579a08d0c5dc5f34cbbf38780538) for `win-64/libiconv-1.18-hc1393d2_3.conda` |
| `LuaDist-COPYRIGHT.txt` | [LuaDist MIT license](https://raw.githubusercontent.com/LuaDist/luadist/master/COPYRIGHT) |
| `delvewheel-1.13.2.tar.gz` | [Source distribution](https://pypi.org/project/delvewheel/1.13.2/#files) |
| `libpsl-0.23.1.tar.gz` | [libpsl release](https://github.com/rockdaboot/libpsl/releases/download/0.23.1/libpsl-0.23.1.tar.gz) |
| `MPL-2.0.txt` | [SPDX license text](https://raw.githubusercontent.com/spdx/license-list-data/main/text/MPL-2.0.txt) |

```powershell
& $py -B tools\library_sources.py C:\lfb-work\sources C:\lfb-work\LocalFolderBridge-library-sources.zip
```

Check the embedded list revision in libpsl against the source data. [Rebuild and replace the two GNU DLLs](library-sources.md) in an isolated copy and rerun OCR. Distribute the matching ZIP with each program and alongside the binaries.

## Review the actual distribution

1. Copy `LICENSE`, `NOTICE`, the adapter's `status.ps1`, `examples`, and, for Paired only, the unpacked `chrome` directory. Add `START-HERE.txt` and `使用说明.txt` with the launch, account and disconnect steps. Do not copy a user profile, a configured client or the entire build tree.
2. In `licenses` include the library source ZIP, LGPL and MPL texts, NSIS COPYING, the change record for the three modified modules and all supporting notices. Collect the interpreter's native dependencies and Tcl/Tk licenses, wheel license trees including PDFium and OCR, the FreeType and JPEG notices, embedded Rust crate licenses and the names and hashes of the reviewed inputs. For Tunnel add the Go runtime and module notices for the actual client, including any modules missing from its upstream list. Keep the original client inventory intact. See [THIRD_PARTY.md](../THIRD_PARTY.md).
3. Check the contents against the exact build. The v0.1.1 help and notice files are available in the extracted downloads. Reuse them only for identical inputs and behavior. Regenerate the relevant records when redistributing changes. Inspect PyInstaller archives, DLL imports, the source tree, history and all nested archives for secrets and local paths. Review public dependency advisories and any report from the vendor.
4. Run [windows_download.py](../tools/windows_download.py) only on that reviewed folder. It creates an unsigned, user-level self-extractor using zlib. It does not create shortcuts, start a service or launch the app. The destination must be new.

```powershell
& $py -B tools\windows_download.py C:\lfb-work\Tunnel Tunnel C:\tools\nsis-3.13 C:\lfb-work
```

5. Extract into a fresh short path, including a directory with non-ASCII characters. Compare every extracted file with staging. Check collision handling. Launch with a disposable profile, confirm zero shares and run `--self-test`. Check the final digests again after upload. A local self-test cannot confirm provider access.

## 中文说明

先按[构建说明](../CONTRIBUTING.md)在独立环境生成目录版。原始产物可能含不适合直接分发的运行库。用 `stage_windows.py` 在新目录整理文件，保留可替换的 LGPL 动态库。用 `library_sources.py` 按上表准备对应源码，并按[说明](library-sources.md#中文说明)验证替换。

两个 EXE 包还附有启动指南、虚构样例、许可原文、归属声明和变更记录。请按实际打包内容核对这些文件，尤其是 OCR、PDFium、Rust 和隧道客户端的间接依赖。配对版不打包 ngrok。最后用 `windows_download.py` 生成自解压文件，在含中文和空格的新目录测试。核对落盘文件、断开状态和离线识别结果，再校验发布页摘要。
