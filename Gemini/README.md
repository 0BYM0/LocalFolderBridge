# LocalFolderBridge · Paired

[Home](../README.md) · [简体中文](README.zh-CN.md) · [Install and self-test](../docs/quickstart.md) · [Privacy](../PRIVACY.md)

This adapter connects **Gemini** to a personal HTTPS MCP endpoint on Windows through ngrok. You approve an OAuth pairing on your PC. The native route needs neither a Gemini API key nor a browser extension.

**Beta.** The model may skip calls, request another confirmation, stall after a local read, return an incomplete answer or leave no recoverable response. Verify sources and reopen important chats.

## Check eligibility first

[Google's guide](https://support.google.com/gemini/answer/17209137?hl=en) currently lists users aged 18 or over in the US, a personal Google Account, History on, and English availability. It excludes work and school accounts. Check your account's **Connected Apps → Custom apps** controls and the latest terms. Local installation cannot enable a missing feature. Review the privacy implications before deciding whether to use History.

Use the [quick start](../docs/quickstart.md) to extract Paired and open the blue window. Use your own ngrok account and an exclusive [development domain](https://ngrok.com/docs/universal-gateway/domains). Check the plan, traffic limits and [terms](https://ngrok.com/tos). Never run two agents on the same domain.

## Install ngrok

1. Click **下载 ngrok** (Download ngrok) or use [ngrok’s official 3.39.17 ZIP for Windows x64](https://bin.ngrok.com/a/bUMDy4i8irm/ngrok-v3-3.39.17-windows-amd64.zip). Neither the client nor the SDK is included in Paired.
2. Extract `ngrok.exe` next to `LocalFolderBridge-Paired.exe`. When running from source, put it next to `Gemini\external_agent.py`. Leave the filename unchanged. You don't need to put your token in a command or a configuration file.
3. Before connecting, Paired checks the file size and SHA-256. To verify it yourself, run `Get-FileHash -LiteralPath '.\ngrok.exe' -Algorithm SHA256` in that folder. The extracted EXE should have this hash.

   ```text
   4b1a4bdc018073281a6980de25fd0cd60b4fb203330ac7a5b5bb99d2310acedc
   ```

Paired also checks `%LOCALAPPDATA%\Programs\ngrok` and `%ProgramFiles%\ngrok`. It will refuse other versions. If the upstream client changes, check for a new project release and keep verification in place.

## Pair once

1. Copy only the Authtoken from [your ngrok dashboard](https://dashboard.ngrok.com/get-started/your-authtoken). Paste it into **ngrok Authtoken** in the desktop app. Keep secrets out of chat. Remembering the token is optional. Pairing state is saved separately.
2. Click the right-hand **连接 ngrok · 逐次确认** (Connect and approve individually). Pressing Enter opens the continuous-mode list without granting access. Wait for **等待配对** (Waiting for pairing). Click **复制 MCP 地址** (Copy MCP address). Check that it starts with `https://` and ends in `/mcp`.
3. Open [Connected Apps](https://gemini.google.com/apps) in the Gemini web app, then **Custom apps → Add a custom app**. Some accounts place this under Personal Intelligence. Paste only your address into **MCP Server URL**. Keep dynamic registration enabled. Leave manually supplied client credentials blank. Click **Next** and review Google's prompts. If asked, name the app **Local Folders**.
4. Check that the pairing page's HTTPS hostname matches the one in the desktop app. Only continue for a connection you just initiated. Enter the eight-digit code shown in the browser into **网页配对码** (Web pairing code) on the desktop. Select **确认配对** (Confirm pairing). Leave the page open for the return to Google. Never forward the code.
5. Wait for **已配对** (Paired). No folder is shared yet. Choose **断开并停止共享** (Disconnect and stop sharing) before entering continuous mode. Keep the same domain and pairing. Re-enter the token locally if needed.

## Use a native chat

1. Click **本次连接持续只读…** (Continuous read-only) and **＋ 选择主目录** (Select root). Choose only the [fictional sample](../examples/greenhouse). Expand **高级设置** (Advanced settings). Keep **逐请求只读** (Per-request read-only) on and **允许 PDF 文字层** (Allow embedded PDF text) off.
2. Click **连接并授权当前配对只读** (Connect and grant read access to the current pairing). Verify the selected path and connection.
3. Start a regular chat. Type `@` and select **Local Folders**, or the name you assigned. Check that the app is selected. Ask the [sample question](../docs/quickstart.md#launch-and-connect) with the approved path. No filenames, tools or reading order are required.
4. Check the evidence and reopen the chat if persistence matters. Click **断开并清空** (Disconnect and clear) on the PC. Per-request cleanup releases the temporary task while the root remains shared.

A folder-only request lists entries first. The model can choose up to four documents in the same share per request, with up to 32,000 characters in total. Visual PDF reads are limited to two pages per window. Partial results require continuation. A skipped file is not a negative match.

## Troubleshooting

| Symptom | Check |
|---|---|
| Endpoint unavailable | Check connectivity, the dedicated domain, token and other active agents. Keep live addresses out of reports. |
| Pairing window has closed | Use **开放配对** (Open pairing) and initiate a fresh connection from Gemini. Discard old codes. |
| The page says Connecting | Check desktop activity. Discovery, attempted calls and file reads are separate. Local completion does not prove delivery to the model. |
| Repeated permission prompts | Desktop access and Google's confirmations are separate. Inspect each request. Keep local restrictions in place. |

**解除配对** (Unpair) and **清除令牌和配对** (Clear token and pairing) are distinct from disconnecting. Remove the connected app at Google and revoke the ngrok token with its issuer if no longer needed. The [optional side panel](../docs/side-panel.md) uses a separate data path.
