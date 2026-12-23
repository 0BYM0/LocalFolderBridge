# 安装和第一次提问

[首页](../README.zh-CN.md) · [English](quickstart.md) · [隐私说明](../PRIVACY.zh-CN.md)

## 先看账号是否支持

先读[专用隧道版](../ChatGPT/README.zh-CN.md)或[配对版](../Gemini/README.zh-CN.md)开头的使用条件。确认账号和工作区有对应入口之后，再申请凭据。本机程序不能开通平台权限。使用原生应用无需安装浏览器扩展。

## 从 EXE 启动

用 Windows 10 或 11 的 x64 电脑和本机 NTFS 文件夹。已有 [Tunnel](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/LocalFolderBridge-Tunnel-Windows-x64.exe) 或 [Paired](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/LocalFolderBridge-Paired-Windows-x64.exe) 下载包时，无需安装 Python。想自己构建可直接看文末的[源码安装](#源码安装)。

1. 从[项目发布页](https://github.com/0BYM0/LocalFolderBridge/releases/tag/v0.1.1)下载对应的 EXE 和 [SHA256SUMS.txt](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/SHA256SUMS.txt)。在下载目录打开 PowerShell，执行下方命令，将所选文件的完整哈希与清单中同名一行核对。

   ```powershell
   Get-FileHash -Algorithm SHA256 -Path '.\LocalFolderBridge-*-Windows-x64.exe' | Format-List Path, Hash
   ```

   这两个 EXE 没有数字签名。哈希能核对下载内容，无法证明发布者身份。来源存疑、校验不符或系统报告威胁时请停止，不要关闭安全防护。

2. 双击下载包，选一个**还不存在、只有你能写入**的本机目录，点击「解压」。默认在下载包旁新建目录。不要放在同步盘、共享目录或过深的路径中。若目标已存在，请换个名字。
3. 打开新目录，双击 `LocalFolderBridge-Tunnel.exe` 或 `LocalFolderBridge-Paired.exe`。以后都从这里启动，保留旁边的 `_internal` 和其他文件。若提示缺少 `VCRUNTIME140` 或 `MSVCP140`，从[微软官方页面](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)安装[最新 v14 x64 运行库](https://aka.ms/vc14/vc_redist.x64.exe)。不要单独下载 DLL。
4. 配对版请按[安装 ngrok](../Gemini/README.zh-CN.md#安装-ngrok)的步骤，另行下载指定版本。专用隧道版已带所需客户端。启动程序本身不会共享目录。

### 可选的离线自检

在解压后的文件夹中打开 PowerShell。程序只会在本机读虚构资料，不连接真实账号。

```powershell
$app = Get-ChildItem -File -Filter 'LocalFolderBridge-*.exe'
if (@($app).Count -ne 1) { throw '请进入解压后的单个程序目录' }
$check = Start-Process -FilePath $app.FullName -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
$check.ExitCode
```

退出码 `0` 表示本机自检通过。配对版自检只检查启动参数，不要求 ngrok 已安装。账号权限、真实隧道和网页回答需要另行验证。

## 启动和连接

保持程序窗口打开。压缩包内的样例在解压目录的 `examples` 下。下面用 `C:\lfb` 代表你的解压目录，请按实际位置替换。

1. 完成[专用隧道版接入](../ChatGPT/README.zh-CN.md)或[配对版接入](../Gemini/README.zh-CN.md)。
2. 点击「本次连接持续只读…」和「＋ 选择主目录」，**只选** `C:\lfb\examples\示例文件夹`。两版使用同一目录。保留默认的 PDF 仅画面识别，核对范围后点击「连接并授权…」。
3. 在网页新建对话，选中已连接的应用。把问题中的路径改成自己授权的完整路径再发送。

> 请阅读 C:\lfb\examples\示例文件夹，哪一种植物第七天的发芽率最高？给出计算过程、观察编号和两处原文的相对路径。

## 核对答案

[观察说明](../examples/示例文件夹/观察说明.md)里的编号为 **NW-4729**。[第七天数据](../examples/示例文件夹/数据/第七天.csv)显示，**罗勒最高，36 ÷ 40 = 90%**。薄荷为 70%，紫苏为 77.5%。路径不符时请改正提问里的路径，不要为了匹配问题而扩大授权范围。核对两处相对路径和原文。需要保存时，重开同一对话确认正文还在。

用完点击「撤销此项」或「断开并清空」，在桌面窗口确认共享已结束。只关掉聊天页面可能继续保留共享。已经交给平台的结果无法通过断开收回。

## 读取限制

| 格式 | 文件大小上限 | 复核重点 |
|---|---:|---|
| 文本、CSV、Markdown、代码 | 8 MiB | 长文可能需要多次续读。 |
| PDF | 32 MiB | 扫描件、分栏和图表可能误读，需回看原页。 |
| DOCX、XLSX | 16 MiB | 排版、公式或隐藏内容可能未提取。 |
| PPTX | 24 MiB | 提取的文字可能与实际幻灯片不同。 |
| JPEG、PNG、GIF、BMP、WebP | 16 MiB | 另有像素、页数、时间和输出限制。 |

这些数字只是文件大小上限。列出文件不等于读完文件，也可能仅有元数据、文件加密、已变化、被跳过或只处理了一部分。请查看续读、未完成和跳过提示，再判断有没有足够证据。

## 常见问题

- **网页找不到应用。** 核对平台要求、账号和工作区。不要把凭据发给聊天模型做测试。
- **目录被拒绝。** 改选范围明确的本地普通目录。盘符根目录、整个用户目录、受保护路径、链接和云端占位文件可能被拒绝。建议只把脱敏副本放入新目录。
- **网页没有回答或回答不完整。** 对照本机活动和网页，查看漏查或跳过项，核对来源。排查前先断开。切勿把原始日志或实际路径发到公开 Issue。
- **安装或准备失败。** 核对 Python 版本、目录写入权限、依赖源访问和文件摘要。测试和本机构建见[贡献指南](../CONTRIBUTING.md)。

## 源码安装

准备 Windows x64、本机 NTFS 目录，以及带 Tcl/Tk 和 pip 的 **64 位 CPython 3.12**。可在 [Python 官网](https://www.python.org/downloads/windows/)获取。依赖锁定文件只针对标准版 CPython 3.12 和 Windows x64。

### 配置 Python 环境

把整个项目解压到可写的短路径，例如 `C:\lfb`。不要放在网络盘、同步目录或过深的路径。项目根目录是直接包含 `README.md`、`ChatGPT`、`Gemini` 和 `examples` 的那一层。如果解压时多了一层目录，请按实际位置替换下文所有路径。打开 PowerShell，先进入要用的版本目录。

```powershell
Set-Location -LiteralPath 'C:\lfb\ChatGPT'
# 如果使用配对版，把上一行路径换成 C:\lfb\Gemini
```

先检查 Python。如果 `python` 指向其他版本，请在 PowerShell 的 `&` 后填写经过核实的 Python 3.12 程序完整路径。

```powershell
python -c "import sys, struct, tkinter; assert sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8; print(sys.version, tkinter.TkVersion)"
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install --only-binary=:all: --require-hashes -r requirements-lock.txt
& $py -m pip check
& $py -B -X utf8 build.py --prepare
```

逐行运行，任何一步报错都先停下。两版分别建立自己的 `.venv`。运行这些 Python 命令无需激活环境、管理员权限或更改 PowerShell 执行策略。

首次安装访问 PyPI。准备步骤从 GitHub 下载固定版本的简体中文和英文 OCR 数据，专用隧道版还会获取官方 Windows 隧道客户端。脚本会核对摘要。如有不符，请停止安装，保留摘要和证书校验。详见[构建依赖](../THIRD_PARTY.md)。

### 源码自检

```powershell
& $py -B -X utf8 main.py --self-test
$LASTEXITCODE
```

程序应逐项报告结果，最后一行退出码为 `0`。此步骤只用临时虚构资料和本机测试服务，无需令牌、外网隧道或网页对话。通过后仍需核对真实平台能否接入。

### 启动源码版

```powershell
& $py -B -X utf8 main.py
```

使用期间保持窗口打开。下次在同一版本目录运行 `& .\.venv\Scripts\python.exe -B -X utf8 main.py` 即可。启动时不会自动恢复旧目录授权。

启动后继续上面的[接入步骤](#启动和连接)。
