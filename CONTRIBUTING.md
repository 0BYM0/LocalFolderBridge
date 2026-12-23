# Contributing · 参与贡献

[Home](README.md) · [中文首页](README.zh-CN.md) · [Security](SECURITY.md)

## Work in a clean checkout

The `ChatGPT` and `Gemini` folders contain independent applications. They use same-named Python modules. Run the commands **inside one adapter at a time**, with separate virtual environments. Use a short Windows x64 path such as `C:\lfb`. Never store real credentials, documents, logs or screenshots under the checkout. Use the supplied fictional folders.

两版有同名模块。请在各自目录建立独立环境，并在对应目录内测试。建议使用较短的 Windows x64 路径。只用虚构资料，不要将个人配置、日志、截图或真实文档放入仓库。

## Check the source

Run at the project root in a clean, extracted source snapshot **before installing anything**. Python 3.12 is required.

```powershell
python -B -X utf8 tools/check_source.py
python -B -X utf8 -m unittest discover -s tools -p 'test_*.py'
```

In a Git checkout use `python -B -X utf8 tools/check_source.py --tracked` to inspect the staged blobs. It does not inspect old commits or unstaged files. Review the full file inventory, exact staged diff, author email and history separately. Never make an existing working repository public without reviewing its history and external settings.

在解压的干净源码目录中，安装依赖前执行上面的检查。已有 Git 仓库时加 `--tracked` 检查索引内容。脚本只覆盖常见模式，不能替代对历史提交、待提交差异和作者邮箱的人工核查。

## Test an adapter

Complete [the setup steps](docs/quickstart.md) or [中文安装步骤](docs/quickstart.zh-CN.md) through `build.py --prepare`, then run the following from the same adapter directory.

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -m pip check
& $py -B -X utf8 -m pytest tests -q -p no:cacheprovider
& $py -B -X utf8 main.py --self-test
```

These tests create local temporary folders, loopback listeners, parser processes and Tk windows. Use a dedicated Windows test session. Do not attach to a live tunnel or grant access to any real folder. For the Paired adapter also run the following with Node.js 24.

```powershell
node --test tests/chat_protocol.test.cjs
```

The optional `Gemini/tests/extension_offline.py` harness requires a separate test environment with Playwright and its Chromium build. It launches a temporary profile with a simulated chat page. It is separate from the Node checks and does not validate the live service.

测试会用到临时目录、回环服务、解析进程和 Tk 窗口，建议使用独立 Windows 测试环境。配对版请另跑 Node.js 协议测试。扩展端到端脚本需要单独准备 Playwright 和 Chromium，使用模拟网页，不能作为真实账号验收。

## Build for local inspection only

```powershell
& $py -B -X utf8 build.py
```

The local output is `build\dist\LocalFolderBridge-Tunnel.exe` or `build\dist\LocalFolderBridge-Paired.exe`. To obtain the desktop status of a packaged app, copy only the applicable `status.ps1` next to that EXE and run it with `-Json` while the app is open. It validates the path of the local peer. The optional side panel uses a matching `chrome` directory beside the Paired EXE. Use the original source folder when running from Python.

Run the packaged self-test from the adapter directory. Substitute the Paired filename when appropriate.

```powershell
$exe = (Resolve-Path -LiteralPath '.\build\dist\LocalFolderBridge-Tunnel.exe').Path
$test = Start-Process -FilePath $exe -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
$test.ExitCode
```

Exit code `0` indicates local success. The runtime can require an additional public CA distrust list supplied alongside its Python SSL module. The builders preserve a recognized public certificate file locally, reject unexpected contents and do not change system trust. No certificate is in this source preview.

本机构建结果仅用于验证。要检查已打包程序的状态，请把对应的 `status.ps1` 放到 EXE 同级，打开程序后执行 `.\status.ps1 -Json`。配对版可选侧栏需要同级的 `chrome` 文件夹。源码模式请直接用桌面程序看状态。部分 Python 发行版有额外的公开证书策略文件，打包时会校验其格式并保留本机运行时的信任限制。请勿上传生成的本机依赖文件。分发 Windows 程序前请完成[第三方组件检查](THIRD_PARTY.md)。

## Send a change for review

Keep changes scoped. Explain any change to sharing, expiry, revocation, page handling or telemetry. Add a synthetic regression and update both languages. Changes shared across adapters require separate tests in each. Dependency upgrades require checking the upstream source, applicable advisories, wheel digests and notices. A successful build alone does not verify the web service.

The [Windows workflow](.github/workflows/windows.yml) is manual only. It runs source checks, local tests and self-tests on hosted Windows runners when explicitly dispatched in a configured repository. It has no publishing step, service credential or artifact upload. Do not run untrusted changes with privileged credentials.

改动涉及授权、到期、撤销、文档处理或诊断时，请补上虚构回归用例和双语文档。两端共用的行为要分别验证。升级依赖请核对来源、公开公告、安装包摘要和许可声明。工作流仅支持手动触发，不发布产物。反馈安全问题请遵循[安全说明](SECURITY.zh-CN.md)。
