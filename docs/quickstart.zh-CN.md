# 从源码启动并核对第一次回答

[首页](../README.zh-CN.md) · [English](quickstart.md) · [隐私说明](../PRIVACY.zh-CN.md)

## 先看账号是否支持

先读[专用隧道版](../ChatGPT/README.zh-CN.md)或[配对版](../Gemini/README.zh-CN.md)开头的使用条件。确认账号和工作区有对应入口之后，再申请凭据。本机程序不能开通平台权限。使用原生应用无需安装浏览器扩展。

准备 Windows x64、本机 NTFS 目录，以及带 Tcl/Tk 和 pip 的 **64 位 CPython 3.12**。可在 [Python 官网](https://www.python.org/downloads/windows/)获取。依赖锁定文件只针对标准版 CPython 3.12 和 Windows x64。

## 安装其中一版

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

## 离线自检

```powershell
& $py -B -X utf8 main.py --self-test
$LASTEXITCODE
```

程序应逐项报告结果，最后一行退出码为 `0`。此步骤只用临时虚构资料和本机测试服务，无需令牌、外网隧道或网页对话。通过后仍需核对真实平台能否接入。

## 启动和连接

```powershell
& $py -B -X utf8 main.py
```

使用期间保持窗口打开。下次在同一版本目录运行 `& .\.venv\Scripts\python.exe -B -X utf8 main.py` 即可。启动时不会自动恢复旧目录授权。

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
