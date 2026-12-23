# LocalFolderBridge

**English** · [简体中文](README.zh-CN.md) · [Quick start](docs/quickstart.md) · [Privacy](PRIVACY.md) · [Security](SECURITY.md)

Choose a folder on your Windows PC. Select your custom MCP app in a web chat and ask a question about that folder.

> In C:\lfb\examples\greenhouse, which plant had the highest germination rate on day seven? Show the calculation, the observation ID and both source paths.

The model can browse subfolders, search text, read documents in sections and check one file against another. Check your account for the required connection option before downloading.

## Windows x64 downloads

| Web app | Download v0.1.0 | What you need |
|---|---|---|
| ChatGPT | [Tunnel · green window](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.0/LocalFolderBridge-Tunnel-Windows-x64.exe) | A workspace with Secure MCP Tunnel. [Set up a tunnel that only you can use](ChatGPT/README.md). |
| Gemini | [Paired · blue window, beta](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.0/LocalFolderBridge-Paired-Windows-x64.exe) | Custom apps access and your own ngrok account. [Install ngrok separately and pair](Gemini/README.md). |

Both downloads are **unsigned self-extracting EXEs**. The desktop UI is in Chinese. The English guides translate the buttons. [Verify the download](docs/quickstart.md) against [SHA256SUMS.txt](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.0/SHA256SUMS.txt), extract to a new folder and start the program inside it. Keep `_internal` next to the program. You don't need Python or a browser extension. If the Visual C++ runtime is missing, use [Microsoft’s latest v14 x64 package](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist).

For a first run, share only the included [fictional greenhouse folder](examples/greenhouse). Substitute its full path in the question above, then [check the answer against the files](docs/quickstart.md#check-the-answer).

## What you share

- **Read-only protects your files from edits.** Paths, directory listings, text and images can travel through the connection provider to the chat platform. Share only material you are willing to send.
- Continuous access applies to the entire private tunnel or current pairing, including eligible subfolders and new files. Closing a tab may leave the folder shared. Click **断开并清空** (Disconnect and clear) in the desktop app when done.
- Text, code, CSV, PDF, DOCX, XLSX, PPTX and common images have [read limits](docs/quickstart.md#limits). Continuous mode reads rendered PDF pages by default. Enabling the text layer can expose covered text.

Gemini can ask for confirmation again, stall or leave no recoverable answer. Verify important claims against the files and reopen the chat to check that it was saved.

This independent project provides local software. Each person runs a private instance with their own accounts. No affiliation with OpenAI, Google or ngrok.

[Release notes](https://github.com/0BYM0/LocalFolderBridge/releases/tag/v0.1.0) · [Optional side panel](docs/side-panel.md) · [Build and test](CONTRIBUTING.md) · [Release checks](docs/review.md) · [Apache-2.0](LICENSE) · [Third-party licenses](THIRD_PARTY.md)
