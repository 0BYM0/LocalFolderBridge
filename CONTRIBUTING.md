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

Follow [Run from source](docs/quickstart.md#run-from-source) or [源码安装](docs/quickstart.zh-CN.md#源码安装) through `build.py --prepare`, then run the following in that adapter directory.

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

## Build a directory for local testing

```powershell
& $py -B -X utf8 build.py
```

The output is a folder under `build\dist`. The launcher is `LocalFolderBridge-Tunnel\LocalFolderBridge-Tunnel.exe` or `LocalFolderBridge-Paired\LocalFolderBridge-Paired.exe`. Keep `_internal` beside it. Copy `status.ps1` alongside the launcher for a read-only status check. For the optional side panel, put the `chrome` directory there too. Paired uses a [separately installed client](Gemini/README.md#install-ngrok).

Run the packaged self-test from the adapter directory. Substitute the Paired filename when appropriate.

```powershell
$exe = (Resolve-Path -LiteralPath '.\build\dist\LocalFolderBridge-Tunnel\LocalFolderBridge-Tunnel.exe').Path
$test = Start-Process -FilePath $exe -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
$test.ExitCode
```

Exit code `0` indicates local success. The raw build may include runtime DLLs or local policy files that need review. See [Windows release packaging](docs/windows-release.md) before distributing a build.

构建产物是目录。请保留启动程序旁的 `_internal`，将 `status.ps1` 复制到同级后可用 `.\status.ps1 -Json` 检查状态。使用可选侧栏时还需同级的 `chrome` 文件夹。配对版原生连接需要[另装 ngrok](Gemini/README.zh-CN.md#安装-ngrok)。本地构建产物可能含额外运行库和本机策略文件，分发前请先检查[打包步骤](docs/windows-release.md)。

## Send a change for review

Keep changes scoped. Explain any change to sharing, expiry, revocation, page handling or telemetry. Add a synthetic regression and update both languages. Changes shared across adapters require separate tests in each. Dependency upgrades require checking the upstream source, applicable advisories, wheel digests and notices. A successful build alone does not verify the web service.

The [Windows workflow](.github/workflows/windows.yml) is manual only. It runs source checks, local tests and self-tests on hosted Windows runners when explicitly dispatched in a configured repository. It has no publishing step, service credential or artifact upload. Do not run untrusted changes with privileged credentials.

改动涉及授权、到期、撤销、文档处理或诊断时，请补上虚构回归用例和双语文档。两端共用的行为要分别验证。升级依赖请核对来源、公开公告、安装包摘要和许可声明。工作流仅支持手动触发，不发布产物。反馈安全问题请遵循[安全说明](SECURITY.zh-CN.md)。
