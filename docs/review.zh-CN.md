# Windows v0.1.1 发布核对记录

[首页](../README.zh-CN.md) · [English](review.md) · [安全说明](../SECURITY.zh-CN.md) · [数据流向](../PRIVACY.zh-CN.md)

2026-12-23 在 Windows x64 上用虚构文件和本机测试服务核对。Tunnel 的程序版本为 1.5.1，Paired 为 1.17.0，两个下载包共用发布编号 v0.1.1。

## 发布内容

- Git 仓库保留代码、测试、项目图标、指南和虚构样例。Windows 包另带运行环境、OCR 数据和[第三方许可及对应源码](../THIRD_PARTY.md)。不附带已连接的账号、隧道配置、目录授权或配对。
- 两版使用独立的 Windows 数据目录、单实例标识和状态管道。可选侧栏使用公开的扩展标识和本机端口 47843。不要复用其他实例的隧道、域名或令牌。
- 配对版改为校验并启动用户自行下载的 ngrok。不附带 ngrok SDK、客户端或微软运行库。专用隧道版保留官方客户端原文件，去掉原始 ZIP 中的 cloudflared。
- 源码和安装包检查了个人路径、聊天链接、凭据、二进制依赖和内嵌 Python 代码。扩展清单的公钥用于稳定扩展 ID。Go 模块清单中的摘要用于核对依赖。

## 防护措施和剩余风险

| 范围 | 核对依据 | 限制 |
|---|---|---|
| 目录 | [Windows 路径与句柄校验](../ChatGPT/filesystem.py)、[配对版边界测试](../Gemini/tests/test_boundary.py) | 正常文件仍可能包含敏感内容。请只选必要目录。 |
| 授权 | [隧道授权](../ChatGPT/permissions.py)、[OAuth 配对](../Gemini/pairing.py)、[请求校验](../Gemini/gateway.py) | 共用账号、错误关联隧道、误批准都可能放大授权范围。单个对话无法隔离访问。 |
| 进行中的请求 | [专用隧道版](../ChatGPT/tests/test_session_boundary.py)、[配对版](../Gemini/tests/test_session_boundary.py) | 已发送的内容无法通过撤销追回。 |
| 文档 | [PDF 读取模式](../Gemini/tests/test_visual_policy.py)、[解析进程与超时](../Gemini/tests/test_parser_lifecycle.py) | 仍可能超时、漏查或误判版面。避免处理来源不明的可疑文件，不依赖画面遮挡脱敏。 |
| 可选扩展 | [清单](../Gemini/chrome/manifest.json)、[协议测试](../Gemini/tests/chat_protocol.test.cjs) | 扩展读取网页，主动勾选后可追加发送。浏览器或页面变化可能影响行为。 |
| 本地保留 | [隧道事件](../ChatGPT/connection_history.py)、[配对版存储](../Gemini/vault.py) | 同一用户下的其他软件、剪贴板历史、崩溃和平台留存不受本项目完全控制。 |

## 本次变化

Tunnel 验证请求后，只把协议需要的 HTTP 和 MCP 请求头交给 SDK。本机密钥、Cookie 和追踪请求头到此为止。[隧道配置](../ChatGPT/tunnel.py)现在显式关闭追踪。上一版依赖上游默认关闭的行为。本次未发现密钥泄露或未经授权读取文件的证据。

Paired 主程序与 v0.1.0 逐字节一致。新增测试确认，匿名请求在读取正文前就会被拒绝。读取请求时如果配对被撤销，程序不会把请求交给 MCP。下载包内的使用说明已更新。

## 依赖核对

截至 2026-12-23，按当前 Windows 包和启动配置核对，以下公告均未发现可绕过目录授权的调用路径。修改配置或更换客户端后需要重新评估。

- 两版均使用 [pypdf 7.4.2](https://pypdf.readthedocs.io/en/stable/meta/CHANGELOG.html)。[Pillow 公告](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)涉及特定图像运算崩溃。两个 Windows 包里都没有 `PIL.ImageMath` 和 `PIL._imagingmath`。从源码安装的完整 wheel 仍包含这两个模块。
- 两版的 pydantic-core 2.50.5 都包含 serde_json 1.0.151 和 url 2.5.8。[JSON 验证使用 jiter](https://github.com/pydantic/pydantic/blob/v2.14.4/pydantic-core/src/validators/mod.rs#L484)。未找到受影响的 [RawValue 转换](https://rustsec.org/advisories/RUSTSEC-2026-0649.html)、[嵌套解析](https://rustsec.org/advisories/RUSTSEC-2026-0650.html)、[布尔键映射](https://rustsec.org/advisories/RUSTSEC-2026-0659.html)或 [URL 来源计算](https://rustsec.org/advisories/RUSTSEC-2026-0592.html)调用。这些库仍需等待上游更新。
- [OpenAI 隧道客户端 v0.0.23](https://github.com/openai/tunnel-client/releases/tag/v0.0.23) 使用 OpenTelemetry 1.43.0。公告涉及[请求头解析](https://pkg.go.dev/vuln/GO-2026-5158)、[内存占用](https://pkg.go.dev/vuln/GO-2026-6975)、[追踪属性长度](https://pkg.go.dev/vuln/GO-2026-6974)和[日志中的遥测地址](https://pkg.go.dev/vuln/GO-2026-6505)。客户端会清除 baggage 上下文，程序没有配置追踪导出器。部分相关代码仍在客户端中，依赖版本尚未升级。
- 同一客户端使用的 Go 1.27.5 标准库已修复[域名处理](https://pkg.go.dev/vuln/GO-2026-7051)和 [HTTP 尾部字段](https://pkg.go.dev/vuln/GO-2026-7052)引起的 CPU 占用问题。独立的 x/net 仍为 0.62.0。在该模块的函数名中能看到公共后缀处理，未见受影响的 IDNA 或 HTTP/2 函数。
- Paired 调用另行安装的 ngrok 3.39.17。其 Go 1.27.3 仍有资源耗用和 [HTTPS 代理](https://pkg.go.dev/vuln/GO-2026-7049)相关公告。[启动程序](../Gemini/external_agent.py)提供独立配置，不设置代理，也不继承代理环境变量。两个下载包都没有附带 ngrok。

## 本机实测

在 Windows x64 上分别跑完 Tunnel 407 项、Paired 701 项 Python 测试，以及 14 项侧栏协议测试。源码入口和解压后的 EXE 都通过离线自检。

- 两个安装包都在含中文和空格的目录中解压，逐文件 SHA-256 与打包目录一致。目标已存在时程序停止，没有覆盖文件。新配置启动时均为断开、0 个共享目录、0 个任务。退出后未生成用户凭据。

- 两版曾在非英文安装路径下出现 OCR 失败。独立解析进程现在从程序资源目录以相对路径加载识别数据，成功和失败后均恢复工作目录。[回归测试](../Gemini/tests/test_ocr_model_path.py)及打包后 PDF 识别均通过。
- 用于 [v0.1.0 库替换测试](https://github.com/0BYM0/LocalFolderBridge/blob/v0.1.0/docs/review.zh-CN.md)的 libiconv、libcharset 及对应源码与本次一致。[构建和替换步骤](library-sources.md#中文说明)。
- [外部客户端测试](../Gemini/tests/test_external_agent.py)覆盖校验不符、取消、拒绝、连接丢失和地址变化。另用官方 ngrok 客户端连接本机模拟端点，核实取消后子进程与临时配置已清理。

## 未覆盖范围

没有在真实平台账号或公网隧道下验收这些发行包。未在全新 Windows 系统矩阵、不同安全软件或所有网络环境复测。包未签名，测试不构成安全认证。网页是否发起调用、何时回答和能否保存对话仍需按实际页面确认。
