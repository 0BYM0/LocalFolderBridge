# LocalFolderBridge · Tunnel

[Home](../README.md) · [简体中文](README.zh-CN.md) · [Install and self-test](../docs/quickstart.md) · [Privacy](../PRIVACY.md)

This adapter connects a private Windows MCP server to **ChatGPT** through an outbound OpenAI Secure MCP Tunnel. Use one dedicated tunnel that only you can access. Anyone able to send requests through that tunnel could access a continuously shared root. Sharing is not restricted to the tab that started it.

## Before you install

- Check that your ChatGPT workspace lets you add a custom MCP server and select **Tunnel**. UI labels and access depend on the account and workspace.
- Open [Platform tunnel settings](https://platform.openai.com/settings/organization/tunnels). Creating a tunnel and running a client require different permissions. Check the [official Secure MCP Tunnel guide](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels).
- Each person runs a private instance. A private tunnel cannot be submitted as a public plugin or offered as a shared login service.
- Follow the [quick start](../docs/quickstart.md). Open `LocalFolderBridge-Tunnel.exe` and keep the green desktop window open. The Windows download includes the pinned tunnel client.

## First connection

1. In the correct Platform organization, create a dedicated tunnel and associate only the intended ChatGPT workspace. Creation requires the appropriate **Read** and **Manage** permissions. Do not reuse a tunnel serving another client.
2. In [API keys](https://platform.openai.com/settings/organization/api-keys), create a restricted runtime key for this organization with **Tunnels Read and Use**. Never enter an administrator key. Keep the key out of chat, screenshots, commands and issue reports.
3. Enter the tunnel identifier into **隧道 ID** and the key into **运行密钥** on the PC. Leave **使用 Windows 加密并记住连接** (Remember locally) unchecked unless you want the app to store the connection for this Windows user.
4. Click the right-hand **连接并等待 ChatGPT · 逐次确认** (Connect and approve individually). Pressing Enter opens the continuous-mode list without granting access. Wait for the ready state. No folder is shared by starting the client.
5. In the [ChatGPT plugins or apps UI](https://chatgpt.com/plugins), add a custom MCP server. Name it **LocalFolderBridge**. Choose **Tunnel** and select that exact identifier. Use **No authentication** only if the entire tunnel is private to you. If you cannot verify that boundary, stop. Do not expose the local server through a public URL. Review the platform prompts and install for your own use.
6. For continuous mode, choose **断开并停止共享** (Disconnect and stop sharing) before selecting the next mode. If necessary, re-enter your local key.

## Read a folder

1. Choose **本次连接持续只读…** (Continuous read-only), then **＋ 选择主目录** (Select root). Choose **only** the [fictional sample](../examples/greenhouse).
2. Open **高级设置** (Advanced settings). Leave **允许 PDF 文字层** (Allow embedded PDF text) off. Verify the list of roots and click **连接并授权整条隧道只读** (Connect and grant read access across the tunnel).
3. In a new chat, use the app picker or `@` to select your app. Send the [sample question](../docs/quickstart.md#launch-and-connect) with the exact Windows path. Where prompted, check what will be sent before approving.
4. Compare the answer with the note and CSV. Click **断开并清空** (Disconnect and clear) when finished. Closing a model task leaves the continuous root available.

For one-off work, stay in individual approval mode. Check each requested path at the desktop before granting access. Temporary grants can read a PDF's embedded text. A black rectangle over sensitive text is not safe redaction.

## If something goes wrong

| Symptom | Check |
|---|---|
| The tunnel is absent from the picker | Verify the selected organization, workspace association and both sets of permissions. |
| The key is rejected | Use a runtime key from the same organization. Confirm Tunnels Read and Use. Do not broaden to an administrator key. |
| The tunnel is ready but no file activity appears | Verify app selection, the exact root path, pending desktop prompts and the platform's own confirmation. Local readiness is not a tool call. |
| The connection drops | Check grants before resuming. The app can clear them after extended loss of connectivity. Re-select only the needed roots. |

**清除已保存的连接** removes the saved local credential. It does not revoke a Platform key or erase the short local connection history. See [data retention](../PRIVACY.md).
