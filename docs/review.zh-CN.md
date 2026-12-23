# 源码预览版审查记录 · 2026-12-23

[首页](../README.zh-CN.md) · [English](review.md) · [安全说明](../SECURITY.zh-CN.md) · [数据流向](../PRIVACY.zh-CN.md)

本记录针对 Windows 源码预览版，结论限于检查过的文件及本地测试环境。未进行独立安全认证、渗透测试或法律鉴定，也没有验证线上服务的稳定性。

## 本次公开准备

- 仅保留经过核对的源码、自绘图标、测试、指南和虚构样例。排除历史 Git 记录、用户配置、内部交接材料、原始实测日志、自动生成的声明、构建产物和下载的客户端或模型。
- 两版预览程序有各自的 Windows 数据目录、单实例标识、状态管道和程序名。可选扩展使用独立公开标识和 47843 端口。标识本身不能当作认证口令。不要复用其他部署正在使用的隧道或域名。
- Python 依赖按 Windows x64、CPython 3.12 锁定版本和摘要。两版构建只选指定项目资源。专用隧道版额外选取 5 个明确列出的文件。Python 组件声明按锁定依赖生成。
- 保留只读和桌面授权流程。新增[专用隧道版测试](../ChatGPT/tests/test_public_profile.py)及[配对版测试](../Gemini/tests/test_public_profile.py)，核对独立配置、打包范围和扩展参数。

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

原先固定的 pypdf 6.19.0 有公开安全公告，预览版改用 [pypdf 7.4.2](https://pypdf.readthedocs.io/en/stable/meta/CHANGELOG.html)，复测了解析及分页行为。已将实际使用的依赖安装包摘要与 PyPI 发布元数据逐一核对。未见公告不能推导出组件没有风险，正式公开前仍应复查。

**持续跟踪项。** [Pillow 公告 GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)覆盖 13.0.0，核对时尚未列出修复版本。两端代码未发现直接使用受影响的 ImageMath 运算，图像解码也明确限定了格式。这些检查无法排除间接调用。处理不可信图片前请先核实后续修复情况。

## 源码及工作流检查

[离线源码检查](../tools/check_source.py)和 5 项检查器回归测试通过。临时 Git 仓库完整纳入了源码文件。手动运行的 Windows 工作流通过了 actionlint 1.7.12 静态检查。Gitleaks 8.30.1 脱敏扫描仅标出[扩展清单](../Gemini/chrome/manifest.json)中的 `key`。解析结果为 SubjectPublicKeyInfo 格式的 2048 位 RSA **公钥**，用于固定 Chrome 扩展标识。清单无需签名私钥或账号凭据。以后若更改公钥，请重新复核。本次未关闭任何检测规则。

## 验证覆盖范围

本机测试只用虚构资料与本地端点。专用隧道版 **403 项**、配对版 **688 项**及 Node 协议 **14 项**回归通过。源码入口和私下构建的程序均通过离线自检，两个预览程序启动时都为断开、0 个主目录、0 个任务。验证用程序与交付的源码分开存放。可选侧栏另外通过了 **30 个场景**，使用独立 Chromium 配置、模拟网页和 contenteditable 输入框，未覆盖真实网页及所有编辑器变体。

本机完成不代表云端收到结果。此次未使用真实账号、真实隧道、GitHub 托管运行器或线上发行包，未核实第三方平台留存策略的实际执行情况。公布源码和提供公用在线服务需要分别评估。公开 Windows 包前仍要完成[二进制分发检查](../THIRD_PARTY.md)。
