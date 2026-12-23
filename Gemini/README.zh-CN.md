# LocalFolderBridge 配对版

[首页](../README.zh-CN.md) · [English](README.md) · [安装和离线自检](../docs/quickstart.zh-CN.md) · [隐私说明](../PRIVACY.zh-CN.md)

本版通过 ngrok 提供个人 HTTPS 地址，在 Windows 上确认 OAuth 配对后，供 Gemini 原生自定义应用访问。无需 Gemini API Key，无需安装侧栏扩展。

**测试阶段。** 模型可能没有发起调用、再次要求确认、在本机读取完成后继续等待，或未能生成和保存完整回答。重要结论请对照原件，并重开对话核实。

## 安装前确认

[Google 官方说明](https://support.google.com/gemini/answer/17209137?hl=en)在本次核对时列出的条件包括位于美国、年满 18 周岁、使用个人 Google 账号、开启 History，当前仅提供英文支持。官方说明排除了工作和学校账号。请查看最新要求及自己账号里的 **Connected Apps → Custom apps**。本机程序无法开通缺失的入口。是否接受开启 History 的隐私影响，请自行判断。

按[快速入门](../docs/quickstart.zh-CN.md)解压 Paired，打开蓝色窗口。请使用自己的 ngrok 账号及独享的[开发域名](https://ngrok.com/docs/universal-gateway/domains)，先核对套餐、流量限制和[服务条款](https://ngrok.com/tos)。同一域名只运行一个客户端。

## 安装 ngrok

1. 点窗口里的「下载 ngrok」，或访问 [ngrok 官方下载地址，3.39.17 Windows x64](https://bin.ngrok.com/a/bUMDy4i8irm/ngrok-v3-3.39.17-windows-amd64.zip)。这是 ngrok 提供的独立 ZIP。项目不分发客户端或 SDK。
2. 将 ZIP 里的 `ngrok.exe` 解压到 `LocalFolderBridge-Paired.exe` 旁边，保持文件名不变。源码启动时放在 `Gemini\external_agent.py` 旁。无需把令牌写入命令行或配置文件。
3. 程序启动连接前会核对客户端的文件大小及 SHA-256。可在该目录执行 `Get-FileHash -LiteralPath '.\ngrok.exe' -Algorithm SHA256`，预期值如下。

   ```text
   4b1a4bdc018073281a6980de25fd0cd60b4fb203330ac7a5b5bb99d2310acedc
   ```

程序也会检查 `%LOCALAPPDATA%\Programs\ngrok` 和 `%ProgramFiles%\ngrok`。其他版本不会启动。若官方文件有更新，请核查项目新版，不要跳过校验。

## 首次配对

1. 到 [ngrok 控制台](https://dashboard.ngrok.com/get-started/your-authtoken)复制 Authtoken 本身，只把它填到桌面程序的「ngrok Authtoken」。不要复制整条命令，也不要把令牌发到聊天里。记住令牌是可选项，配对信息会单独保存。
2. 用鼠标点右侧「连接 ngrok · 逐次确认」，不要按回车。回车会打开持续只读清单，不会立即授权。等到「等待配对」。点「复制 MCP 地址」，核对开头是 `https://`，结尾是 `/mcp`。
3. 在 Gemini 网页端打开 [Connected Apps](https://gemini.google.com/apps)，选择 **Custom apps → Add a custom app**。部分账号需先进入 Personal Intelligence。只把 MCP 地址粘贴到 **MCP Server URL**，保留动态注册，不需要手填客户端 ID 或密钥。点 **Next**，阅读 Google 的授权提示。如果需要命名，建议填 **Local Folders**。
4. 核对配对网页的 HTTPS 域名与桌面程序显示的一致。仅确认自己刚刚发起的连接。将浏览器显示的 8 位数字填到桌面程序的「网页配对码」，点「确认配对」。保留页面，等它返回 Google。不要转发配对码。
5. 本机显示「已配对」后仍未共享目录。点「断开并停止共享」返回初始界面，保留原配对及同一域名。必要时重新在本机输入令牌。

## 使用原生普通 Chat

1. 点「本次连接持续只读…」和「＋ 选择主目录」，只选择[虚构样例](../examples/示例文件夹)。展开「高级设置」，保留「逐请求只读」勾选，保持「允许 PDF 文字层」未勾选。
2. 点击「连接并授权当前配对只读」，核对已选路径和连接状态。
3. 新建普通 Chat，输入 `@` 选择 **Local Folders** 或你起的应用名。确认页面出现应用标记，发送[示例问题](../docs/quickstart.zh-CN.md#启动和连接)，记得改成已授权的完整路径。无需提供文件名、工具名或阅读顺序。
4. 核对证据，需要保存时重开对话确认。用完在电脑上点击「断开并清空」。逐请求模式释放的是临时任务，主目录仍会保持共享。

首次只给路径时，工具先列出目录。模型明确选定文档后，每次可在同一共享范围内读取最多 4 份片段，合计最多 32,000 字符。PDF 画面识别每份每次最多 2 页。资料未读完时需要续读，跳过的文件不能算作没有命中。

## 常见问题

| 现象 | 处理 |
|---|---|
| ngrok 连接失败 | 检查网络、域名、令牌和是否有其他客户端占用。不要公开在线地址。 |
| 配对窗口过期 | 点「开放配对」，从 Gemini 重新发起连接，不要复用旧配对码。 |
| 长时间显示 Connecting | 分别看桌面上的工具发现、调用尝试和实际执行。本机已返回不能证明模型已收到结果。 |
| 多次要求确认 | 本机授权和 Google 的确认相互独立。请核对每次请求，保留本机限制。 |

「解除配对」「清除令牌和配对」与断开本次连接作用不同。彻底停用时，还需在 Google 移除连接、在 ngrok 撤销令牌。[可选侧栏](../docs/side-panel.zh-CN.md)是独立通道，原生 Chat 不需要它。
