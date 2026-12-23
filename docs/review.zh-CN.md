# Windows v0.1.0 发布核对记录

[首页](../README.zh-CN.md) · [English](review.md) · [安全说明](../SECURITY.zh-CN.md) · [数据流向](../PRIVACY.zh-CN.md)

2026-12-23 在 Windows x64 上用虚构文件和本机测试服务核对。Tunnel 的程序版本为 1.5.0，Paired 为 1.17.0，两个下载包共用发布编号 v0.1.0。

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

## 依赖核对

- 两版使用 [pypdf 7.4.2](https://pypdf.readthedocs.io/en/stable/meta/CHANGELOG.html)。[Pillow 13.0.0 的已知公告](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)涉及 ImageMath。应用没有调用它，Windows 包已排除 `PIL.ImageMath` 和 `PIL._imagingmath`。从源码安装的完整 wheel 仍包含这些模块。
- 将 [OpenAI v0.0.23](https://github.com/openai/tunnel-client/releases/tag/v0.0.23) 的[扫描报告](https://github.com/openai/tunnel-client/releases/download/v0.0.23/tunnel-client-v0.0.23-vulnerability-report.json)与实际客户端中的 Go 模块及版本比对。报告的高危项没有匹配选用的 EXE。仍有 [OpenTelemetry](https://osv.dev/vulnerability/GO-2026-6975) 和 [x/net](https://osv.dev/vulnerability/GO-2026-7051) 的版本告警。当前配置固定上游和本机转发目标、关闭管理界面，不开启链路跟踪。未证明所有告警在该配置下都无法触发。

- [RustSec](https://rustsec.org/advisories/) 对 pydantic-core 源码锁中的 serde_json 和 url 也有公告。检查的源码未发现直接使用公告涉及的反序列化或 `Url::origin` 调用。锁文件可能包含构建期和其他平台依赖，仍需跟踪修复。请只连接自己的私有实例，避免处理来源不明的资料。

## 本机实测

在 Windows x64 上分别跑完 Tunnel 405 项、Paired 698 项 Python 测试，以及 14 项侧栏协议测试。源码入口和解压后的 EXE 都通过离线自检。

- 两个安装包都在含中文和空格的目录中解压，逐文件 SHA-256 与打包目录一致。目标已存在时程序停止，没有覆盖文件。新配置启动时均为断开、0 个共享目录、0 个任务。退出后未生成用户凭据。

- 两版曾在非英文安装路径下出现 OCR 失败。独立解析进程现在从程序资源目录以相对路径加载识别数据，成功和失败后均恢复工作目录。[回归测试](../Gemini/tests/test_ocr_model_path.py)及打包后 PDF 识别均通过。
- 两个程序都用随附源码重新编译的 libiconv 和 libcharset 进行了替换测试，离线 OCR 和中文编码转换通过。[操作步骤](library-sources.md#中文说明)。
- [外部客户端测试](../Gemini/tests/test_external_agent.py)覆盖校验不符、取消、拒绝、连接丢失和地址变化。另用官方 ngrok 客户端连接本机模拟端点，核实取消后子进程与临时配置已清理。

## 未覆盖范围

没有在真实平台账号或公网隧道下验收这些发行包。未在全新 Windows 系统矩阵、不同安全软件或所有网络环境复测。包未签名，测试不构成安全认证。网页是否发起调用、何时回答和能否保存对话仍需按实际页面确认。
