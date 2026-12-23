# Optional Chrome side panel

[Home](../README.md) · [简体中文](side-panel.zh-CN.md) · [Native connection](../Gemini/README.md) · [Privacy](../PRIVACY.md)

This optional tool places a reviewed directory list or selected text into a Gemini web draft. It does not use native MCP, ngrok or an API key. It reads the active Gemini page to track the conversation. Install it only if you accept that access. Native chat does not require it.

## Set up once

1. [Start Paired](quickstart.md) and open its blue desktop window. Skip native pairing. Disconnect any existing native sharing. Enter **侧栏直连** (Side panel). Switching channels ends existing native grants.
2. In Chrome open `chrome://extensions`. Review the [manifest](../Gemini/chrome/manifest.json) before enabling Developer mode. Choose **Load unpacked** and select the `chrome` folder beside the extracted EXE (or `Gemini\chrome` in the source tree) that contains the manifest. Keep that folder in place. Do not load a different copy at the same time.
3. Confirm the extension's name is **LocalFolderBridge Side Panel**. Its site permissions cover the Gemini web origin and the local loopback connection. Its background worker and side panel communicate with the desktop on `127.0.0.1:47843`. The identifier is public and is not a secret.
4. Reload the Gemini tab if necessary. Start a normal chat without selecting a native file app. Open the side panel for this tab.

## Review each transfer

1. Enter only the fictional sample's full path and select **申请只读访问** (Request read-only access). Match the short code and directory against the PC prompt, select a duration and click **允许只读** (Allow read-only).
2. Type the question in the Gemini input box and **do not send it yet**. You can keep the local absolute path out of this draft. Click **让模型选文件** (Let the model choose) or select files and click **直接带上所选** (Include selected files) to generate a preview. Review every name and excerpt. This channel uses embedded text for PDFs. Image-only scans do not receive automatic OCR.
3. Leave **允许本题自动补充并发送** (Allow automatic follow-ups) off. Click **填入 Chat** (Insert into Chat) only when you accept sending that content to the web page. Check the draft. Send the first message yourself.
4. If you deliberately opt in to automatic follow-ups, the extension can send up to **two additional messages** for this question. Use **停止自动补充** to stop. These messages may count toward account limits. Recheck every new folder and file selection.
5. Click **结束共享** (End sharing) or revoke on the desktop. Confirm the desktop no longer lists the grant. Switching tabs, closing the panel or pausing automatic sending can leave the grant active.

Changing the conversation or model may require a fresh request. After a page refresh, verify the account and conversation before resuming. A browser crash can leave a grant until the desktop revokes it or it expires. Remove the extension in Chrome when finished if you no longer need it. This integration depends on the web interface and may break when it changes.
