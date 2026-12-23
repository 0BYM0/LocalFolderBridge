# LocalFolderBridge

[English](README.md) · **简体中文** · [快速入门](docs/quickstart.zh-CN.md) · [隐私](PRIVACY.zh-CN.md) · [安全](SECURITY.zh-CN.md)

在 Windows 上选一个文件夹，在网页聊天中选中你的应用，然后直接提问。

> 请阅读 C:\lfb\examples\示例文件夹。哪种植物在第七天的发芽率最高？写出计算过程、观察编号和两处资料的相对路径。

模型可以自己浏览子目录、检索文本、分段阅读文档并交叉核对。两个程序都使用平台的自定义 MCP 入口。下载前先确认你的账号有相应权限。

## 下载 Windows x64 版

| 使用场景 | 下载 v0.1.0 | 首次配置 |
|---|---|---|
| ChatGPT 网页版 | [Tunnel · 绿色窗口](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.0/LocalFolderBridge-Tunnel-Windows-x64.exe) | [配置个人专用隧道](ChatGPT/README.zh-CN.md)。需要工作区支持 Secure MCP Tunnel，且只有你能通过这条隧道发起请求。 |
| Gemini 网页版 | [Paired · 蓝色窗口，测试版](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.0/LocalFolderBridge-Paired-Windows-x64.exe) | [安装 ngrok 并配对](Gemini/README.zh-CN.md)。需要 Custom apps 权限和自己的 ngrok 账号。 |

两个下载都是**未签名的自解压 EXE**，程序界面为中文。按[快速入门](docs/quickstart.zh-CN.md)核对 [SHA-256](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.0/SHA256SUMS.txt)，解压到新目录，再打开里面的程序。保留 `_internal` 文件夹。无需安装 Python 或浏览器扩展。缺少运行库时请从[微软官网](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)安装最新的 Visual C++ v14 x64 运行库。

第一次建议只共享随包附带的[虚构样例](examples/示例文件夹)，把上面的问题换成实际路径。[查看答案和原始数据](docs/quickstart.zh-CN.md#核对答案)。

## 共享范围

- **只读保护的是原文件。** 路径、目录清单、返回的文字和图片可能经过连接服务发送给聊天平台。只共享你愿意交给平台处理的资料。
- 持续授权覆盖整条专用隧道或当前配对，可读取所选目录中允许访问的子目录和新增文件。关闭聊天页后，授权可能仍然有效。结束时回到桌面程序点击「断开并清空」。
- 支持文本、代码、CSV、PDF、DOCX、XLSX、PPTX 和常见图片。[文件大小和读取限制](docs/quickstart.zh-CN.md#读取限制)会影响结果。持续模式默认按 PDF 页面识别，开启文字层可能读到遮挡内容。

Gemini 有时会重复确认、长时间等待或没有可恢复的回答。请核对原件，重要对话请重新打开检查。两版均由使用者自行部署。项目不提供共享服务器、账号或平台权限，与 OpenAI、Google 和 ngrok 无隶属关系。

[完整发布说明](https://github.com/0BYM0/LocalFolderBridge/releases/tag/v0.1.0) · [可选侧栏](docs/side-panel.zh-CN.md) · [构建与测试](CONTRIBUTING.md) · [发布核对](docs/review.zh-CN.md) · [Apache-2.0](LICENSE) · [第三方许可](THIRD_PARTY.md)
