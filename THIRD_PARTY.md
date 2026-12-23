# Third-party components · 第三方组件

[License](LICENSE) · [Notice](NOTICE) · [Build instructions](CONTRIBUTING.md)

The project code, documentation, sample folders and artwork use the [Apache License 2.0](LICENSE). Third-party libraries, product names, cloud access and account features have separate terms. This page covers the two [Windows downloads](https://github.com/0BYM0/LocalFolderBridge/releases/tag/v0.1.1). The source checkout has no client binaries, credentials or trained data.

原创代码、文档、虚构样例和图标采用 Apache-2.0。第三方组件保留各自许可。平台名称只说明兼容性，项目不授予商标权、云服务或账号权限。下文列出 Windows 下载包的依赖。源码仓库不附带第三方可执行程序、用户凭据或识别数据。

## Distribution inventory · 分发清单

| Component | Origin and license | Use |
|---|---|---|
| CPython 3.12.16, Tcl/Tk and native runtime libraries | [Python terms](https://docs.python.org/3.12/license.html) · [Standalone build](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) | Interpreter, Tk, OpenSSL, libffi, zlib and related notices in `licenses/Interpreter.txt`. |
| MCP and Python dependencies | [Tunnel lock](ChatGPT/requirements-lock.txt) · [Paired lock](Gemini/requirements-lock.txt) | Exact Windows x64 wheels and SHA-256 values. The two environments are independent. |
| OpenAI tunnel-client v0.0.23 | [Release](https://github.com/openai/tunnel-client/releases/tag/v0.0.23) · [Apache-2.0](https://github.com/openai/tunnel-client/blob/v0.0.23/LICENSE) · [NOTICE](https://github.com/openai/tunnel-client/blob/v0.0.23/NOTICE) | Tunnel only. The builder verifies the ZIP and client, retains the unmodified client, notices, license inventory and SPDX file, and excludes cloudflared. |
| ngrok CLI 3.39.17 | [Service terms](https://ngrok.com/tos) · [Install from ngrok](Gemini/README.md#install-ngrok) | **External.** Paired launches a separately installed client. No ngrok agent, Python SDK or account is distributed. |
| pypdf 7.4.2 | [Project and license](https://pypi.org/project/pypdf/7.4.2/) | PDF reading and text extraction. |
| pypdfium2 5.15.2 and PDFium | [Licensing notes](https://github.com/pypdfium2-team/pypdfium2/blob/5.15.2/README.md#licensing) | Rendering. Bindings and PDFium dependencies have separate notices. |
| Pillow 13.0.0 | [License](https://github.com/python-pillow/Pillow/blob/13.0.0/LICENSE) | Image decoding, conversion and original project artwork generated in each adapter's build script. |
| tesserocr 2.13.0 and native dependencies | [MIT for the wrapper](https://github.com/sirfz/tesserocr/blob/v2.13.0/LICENSE) · [Tesseract](https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE) | OCR. The Windows wheel also contains native libraries under other licenses, including libiconv. |
| tessdata_fast | [Apache-2.0 at the pinned commit](https://github.com/tesseract-ocr/tessdata_fast/blob/87416418657359cb625c412a48b6e1d6d41c29bd/LICENSE) | English and Simplified Chinese trained data. Both files are hash-checked by `build_ocr.py`. |
| tzdata 2026.6 | [Python package](https://pypi.org/project/tzdata/2026.6/) | Time zone database for the Windows runtime. |
| PyInstaller 6.22.3 | [Bootloader exception](https://pyinstaller.org/en/stable/license.html) | The exception permits distribution of generated applications. It does not change the terms on bundled dependencies. |
| NSIS 3.13 | [NSIS license](https://nsis.sourceforge.io/License) | Unicode stub with zlib compression. No optional plug-ins or LZMA module. |
| GNU libiconv 1.18, including libcharset | [LGPL 2.1](https://opensource.org/license/lgpl-2-1) or later · [Source ZIP](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/LocalFolderBridge-library-sources.zip) | Two separately replaceable shared libraries. No GNU iconv command-line program. |
| Public Suffix List in libpsl | [MPL 2.0](https://www.mozilla.org/en-US/MPL/2.0/) | The source ZIP contains the matching `public_suffix_list.dat` and license. |
| Visual C++ v14 x64 runtime | [Microsoft redistribution terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) | **External.** Use the system runtime or install it from Microsoft. |

## Notices and source · 许可和对应源码

Each application contains `LICENSE`, `NOTICE`, a `licenses` directory and `_internal/assets/ThirdPartyNotices.txt`. Some upstream notices cover optional components or build tools. The Tunnel package also retains the client’s LICENSE, NOTICE, license inventory and SPDX file. The upstream inventory includes components from the original ZIP, including cloudflared, that are absent from this download.

The two LGPL libraries remain separate DLLs. Modification for personal use and reverse engineering for debugging such modifications are permitted. Each package contains the [library source ZIP](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/LocalFolderBridge-library-sources.zip) including build recipes and patches. See [rebuild and replacement instructions](docs/library-sources.md). The same ZIP supplies the MPL source data.

Both packages use three modified files from the Windows OCR wheel. In tesserocr, Tesseract and Lerc, the [staging script](tools/stage_windows.py) changes a private runtime import to `MSVCP140.dll` and updates the PE checksum. See `licenses/CHANGES.txt` for names and digests. Microsoft DLLs are neither modified nor included.

两版的 `licenses` 目录都附有第三方许可、变更记录、LGPL 库的源码与 Windows 构建补丁、MPL 2.0 对应的公共后缀列表源数据。你可以为自己使用而修改程序，也可为调试修改而逆向工程，详见[替换步骤](docs/library-sources.md#中文说明)。tesserocr、Tesseract 和 Lerc 三个模块已改用系统安装的微软运行库。没有改动或随包分发微软 DLL。

OpenAI 的隧道客户端保持原样，连同上游许可和声明一起分发。原始清单提到的 cloudflared 没有随包发布。Paired 不含 ngrok 客户端或 SDK。请从官方渠道另行获取。每个使用者自行开通并管理账号、隧道、凭据及授权。重新分发前，请按[Windows 打包说明](docs/windows-release.md)复核实际文件及其许可。

## Acknowledgements

- This software is based in part on the work of the Independent JPEG Group.
- Portions of this software are copyright © 1996–2026 The FreeType Project ([www.freetype.org](https://freetype.org/)). All rights reserved.
- This product includes software developed by the University of California, Berkeley and its contributors.
- This product includes software developed by the NetBSD Foundation, Inc. and its contributors.
