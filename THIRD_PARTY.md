# Third-party components · 第三方组件

[License](LICENSE) · [Notice](NOTICE) · [Build instructions](CONTRIBUTING.md)

The original source, hand-written documentation, project icons and fictional samples are licensed under Apache-2.0. Third-party components remain under their own terms. The root license does not grant rights to vendor names, logos, cloud services or model access. This source tree does not ship an EXE, dependency wheels, model data, private credentials, a signed browser package or an operating service.

本项目原创代码、文档、图标和虚构样例采用 Apache-2.0。下列第三方组件保留各自许可。项目许可不包含厂商商标、云服务或模型访问权。源码树不附带可执行程序、依赖安装包、识别模型、凭据、签名浏览器包或在线服务。

## Inputs for local builds · 本机构建输入

| Component | Origin and license | Use |
|---|---|---|
| CPython, Tcl/Tk | [Python licensing](https://docs.python.org/3.12/license.html) and the selected runtime's notices | Windows interpreter and UI. The builder reads the distribution notices. |
| MCP and Python dependencies | [Tunnel lock](ChatGPT/requirements-lock.txt) · [Paired lock](Gemini/requirements-lock.txt) | Exact Windows x64 wheels and SHA-256 values. The two environments are independent. |
| OpenAI tunnel-client v0.0.23 | [Release](https://github.com/openai/tunnel-client/releases/tag/v0.0.23) · [Apache-2.0](https://github.com/openai/tunnel-client/blob/v0.0.23/LICENSE) · [NOTICE](https://github.com/openai/tunnel-client/blob/v0.0.23/NOTICE) | Tunnel only. The builder verifies the ZIP and client, retains the unmodified client, notices, license inventory and SPDX file, and excludes cloudflared. |
| ngrok Python Agent SDK 1.8.0 | [MIT OR Apache-2.0](https://github.com/ngrok/ngrok-python/blob/v1.8.0/pyproject.toml) · [Service terms](https://ngrok.com/tos) | Paired native connection. Service terms and network use are distinct from the SDK license. |
| pypdf 7.4.2 | [Project and license](https://pypi.org/project/pypdf/7.4.2/) | PDF reading and text extraction. |
| pypdfium2 5.15.2 and PDFium | [Licensing notes](https://github.com/pypdfium2-team/pypdfium2/blob/5.15.2/README.md#licensing) | Rendering. Bindings and PDFium dependencies have separate notices. |
| Pillow 13.0.0 | [License](https://github.com/python-pillow/Pillow/blob/13.0.0/LICENSE) | Image decoding, conversion and original project artwork generated in each adapter's build script. |
| tesserocr 2.13.0 and native dependencies | [MIT for the wrapper](https://github.com/sirfz/tesserocr/blob/v2.13.0/LICENSE) · [Tesseract](https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE) | OCR. The Windows wheel also contains native libraries under other licenses, including libiconv. |
| tessdata_fast | [Apache-2.0 at the pinned commit](https://github.com/tesseract-ocr/tessdata_fast/blob/87416418657359cb625c412a48b6e1d6d41c29bd/LICENSE) | English and Simplified Chinese trained data. Both files are hash-checked by `build_ocr.py`. |
| tzdata 2026.6 | [Python package](https://pypi.org/project/tzdata/2026.6/) | Time zone database for the Windows runtime. |
| PyInstaller 6.22.3 | [Bootloader exception and terms](https://pyinstaller.org/en/stable/license.html) | Local bundling. The exception does not relicense bundled components. |

Run `build.py --prepare` in a dedicated environment to produce `assets/ThirdPartyNotices.txt` locally. The generator collects notices for pinned build inputs, including nonstandard license filenames in the OCR and PDF packages. It can include build-only dependencies. It is not a definitive inventory of every native component inside an executable.

使用专用环境运行 `build.py --prepare` 后，会在各自的 `assets/ThirdPartyNotices.txt` 生成本机声明。它包含部分只在构建时使用的组件，也可能无法穷尽可执行程序内的所有原生依赖。请勿把个人环境生成的声明直接当作二进制分发合规结论。

## Before distributing any binary · 分发二进制前

**Source preview only. Keep binaries local until reviewed.** In particular, the Windows OCR wheel includes an iconv DLL with a libiconv LGPL 2.1 notice. Inventory the actual artifacts and their versions, identify source archives, patches and build scripts, and provide the corresponding source and a verified modification or relinking route under the applicable terms. Test the chosen approach for the actual packaging format. Bundling a DLL or a license text alone does not establish compliance. Review [LGPL 2.1 sections 4 and 6](https://opensource.org/license/lgpl-2-1).

Retain applicable notices and complete license texts alongside downloadable artifacts. Review the embedded native libraries in the SDK, PDFium and OCR distributions, the interpreter's optional runtime policy data, and [Microsoft runtime redistribution rights](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170). Verify artifacts on a clean machine, document build provenance and publish checksums before considering binary releases.

**本次只交付源码。** 本地 OCR 构建包含带 LGPL 2.1 声明的 libiconv 动态库。公开 Windows 包前，需确认实际版本、对应源码、补丁和构建脚本，按适用条款提供并验证替换或重新链接方式。还要核对 SDK、PDFium、OCR 原生组件、解释器附加数据及微软运行库的分发权限，随包提供适用声明和完整许可文本，并在干净系统复测。
