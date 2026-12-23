# Privacy and data flow

[Home](README.md) · [简体中文](PRIVACY.zh-CN.md) · [Security](SECURITY.md)

**A read-only tool can disclose confidential material.** Make a separate folder with only the files you intend to share. Start with a fictional sample. Do not select a home directory, a credential store, an unredacted research collection or the source repository.

## Where the data goes

| Route | What can leave your computer |
|---|---|
| Tunnel, native MCP | Your prompt and the path you type go to ChatGPT. The private tunnel client uses an outbound connection to OpenAI. Tool replies can include names, relative paths, metadata, matches, document excerpts, rendered pages or images. |
| Paired, native MCP | Your prompt and the path you type go to Gemini. Google reaches a public HTTPS endpoint through ngrok. Traffic passes through ngrok infrastructure. Pairing and authorization limit file access. The endpoint's existence and network metadata can still be observable. |
| Paired, optional Chrome side panel | The extension reads the current Gemini page to follow the conversation. The root is supplied to the desktop over loopback. Inserting a preview into a draft exposes it to the page even before you press Send. Optional automatic follow-ups may send up to two extra messages per question. |
| Local excerpt or preview | Viewing material locally does not by itself attach it to a chat. Choosing to copy, paste or insert it can expose names and text to the clipboard, another application or the provider. |

The project operates no relay or analytics service. The EXE extracts files locally. Building from source contacts the [listed suppliers](THIRD_PARTY.md). The self-test uses local fixtures. When connected, the app performs network checks.

Paired starts the separately installed ngrok client in its own temporary directory. The token goes into that child process’s environment. The app disables HTTP inspection, the local ngrok dashboard and remote management for this process. It checks the endpoint over HTTPS at startup, then periodically while connected. ngrok still handles traffic. The optional side panel has separate permissions.

## What a grant covers

- **Continuous read-only** covers eligible files in the selected roots and their subfolders, including new files. A Tunnel grant covers the dedicated tunnel. A Paired grant is tied to the currently paired client. Multiple conversations may share that access.
- **Per-request cleanup** in Paired releases a temporary task. The selected roots remain accessible until revoked or disconnected. Neither closing a web tab nor the model finishing a task proves access has ended.
- **Individual approval** requires checking the request on the PC. A pre-approval can satisfy a matching request without another prompt. Inspect the full path, duration, mode and the account on screen before approving.
- The default for **continuous** sharing is PDF page rendering and OCR. You can opt into embedded text. Temporary grants, pre-approvals, the optional panel and local excerpt workflows can use the embedded text layer. Visual masks may hide extractable text. Use permanently redacted copies and inspect images, filenames, metadata and hidden sheets independently.
- The adapters reject several sensitive names, hidden/system entries, links and unsupported paths. These filters cannot classify the contents of an ordinary document. File contents can also contain instructions intended to mislead a model.

## Local storage

The preview uses separate per-user profiles. Files are created as needed. Windows DPAPI protects the indicated saved values for the Windows user. It does not isolate them from all software running as that user.

| Location | Stored data and cleanup |
|---|---|
| `%LOCALAPPDATA%\LocalFolderBridge\Tunnel\connection.dpapi` | Optional tunnel ID and runtime key. **清除已保存的连接** removes the saved copy. |
| `%LOCALAPPDATA%\LocalFolderBridge\Tunnel\connections.log` | Up to 100 plaintext connection events with times and fixed event codes. No document bodies are intended here. Clearing the saved credential does not erase this file. Close the app before removing the log. |
| `%LOCALAPPDATA%\LocalFolderBridge\Paired\ngrok.dpapi` | Optional saved ngrok token. |
| `%LOCALAPPDATA%\LocalFolderBridge\Paired\pairing.dpapi` | Encrypted pairing state, persisted after successful OAuth pairing even when remembering the ngrok token is off. Use **解除配对** to unpair or **清除令牌和配对** to clear both. |
| `%LOCALAPPDATA%\LocalFolderBridge\Paired\public-url.txt` | Plaintext connection URL. The app attempts removal on normal shutdown. A crash can leave it behind. Do not publish it. |
| Temporary files and memory | Runtime activity can include paths, searches, snippets, page positions and temporary authorization state. The tunnel client receives a temporary configuration containing identifiers, routing values and references to environment variables. Abnormal termination can leave temporary files. |
| Optional extension | Chrome session storage can contain tab and window IDs, folder path, conversation context and a local session key. End the grant in the desktop app. Remove the extension if no longer needed. |

The UI can copy text and links on request. Clipboard history, cloud clipboard sync, local crash reports and browser history may outlive the app. Empty the clipboard history if needed. Do not send raw diagnostics, browser exports or profile folders to maintainers.

## End access and remove data

1. On the desktop click **断开并清空** (continuous) or **断开并停止共享** (individual). End any side panel share too. Confirm there are no active roots or tasks.
2. Clear local credentials or pairing if retiring the setup. Removing the extracted application or source folder alone does not remove the profile. After closing the program, inspect only the applicable profile above before deleting any remaining state.
3. Revoke unwanted keys and tokens at their issuers and remove the custom app in the provider's account settings. Removing local state does not invalidate a copied key.
4. Manage saved conversations and activity at the provider. Revocation prevents future reads through the grant. It cannot retract a sent result, a screenshot or a recipient's copy.

Review [OpenAI data controls](https://help.openai.com/en/articles/7730893-data-controls-faq), [Gemini Apps Privacy Hub](https://support.google.com/gemini/answer/13594961?hl=en) and [ngrok privacy information](https://ngrok.com/privacy) for provider-specific details. Your plan, region and organization can change the applicable terms.
