# LocalFolderBridge

**English** · [简体中文](README.zh-CN.md) · [Start here](docs/quickstart.md) · [Privacy](PRIVACY.md) · [Security](SECURITY.md)

Read and compare selected Windows files from a web chat. Choose a folder on your PC, connect your own Model Context Protocol (MCP) app, then give the chat the folder path and a question. The model can browse subfolders, search text, read a document in sections and check another source.

**Source preview · Windows x64 · Python 3.12 · Chinese desktop interface.** Both guides include translations of the controls. This independent project has no hosted file service. It is not affiliated with OpenAI, Google or ngrok.

| Choose one | Connection | Before installing |
|---|---|---|
| [Tunnel](ChatGPT/README.md) for ChatGPT | A private OpenAI Secure MCP Tunnel | Check that your workspace can add a custom MCP server through a tunnel and that only you can use it. |
| [Paired](Gemini/README.md) for Gemini · beta | A personal ngrok HTTPS endpoint and OAuth pairing | Check your eligibility for custom apps and use a dedicated ngrok account or domain. |

### Try it on fictional data

1. [Prepare a clean Python environment and run the offline check](docs/quickstart.md). No account credentials are needed for that check.
2. Complete **one** connection guide above. Select only [the sample folder](examples/greenhouse), never the entire repository.
3. Select your app in a new chat. Replace the example path with the path you approved.

> In C:\lfb\examples\greenhouse, which plant had the highest germination rate on day seven? Show the calculation, the observation ID and the two source paths.

Check the sources before relying on the answer. [Expected result and safe shutdown](docs/quickstart.md#check-the-answer).

### What access means

- **Read-only** applies to file operations. Paths, directory listings, text and images returned to the chat can leave the PC. A shared root includes eligible subfolders and files added later.
- A continuous grant spans the **whole dedicated tunnel or current pairing**. Closing a chat or releasing a single task can leave the root available. Use **断开并清空** (Disconnect and clear) in the desktop app.
- The default continuous mode uses visible PDF pages. Other modes can expose embedded text underneath visual redactions. Share sanitized copies.
- The tools handle text, code, CSV, PDF, DOCX, XLSX, PPTX and common images within [document limits](docs/quickstart.md#limits). The model decides which tools to call. A partial search, skipped file or missing chat response is not proof of absence.

### Project status

The two adapters build and run separately. Their component identifiers are 1.5.0 and 1.17.0. This source preview adds independent local profiles, updated PDF parsing and hash-locked Windows dependencies. **No prebuilt executable is distributed here.** Native chat timing, completeness, prompts for confirmation and persistence depend on the platform. Gemini in particular can stall or fail to display an answer. Check important work against the original files.

[Optional side panel](docs/side-panel.md) · [Review scope](docs/review.md) · [Contributing and local builds](CONTRIBUTING.md) · [Apache-2.0](LICENSE) · [Third-party components](THIRD_PARTY.md)
