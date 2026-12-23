# Windows v0.1.0 release checks

[Home](../README.md) · [简体中文](review.zh-CN.md) · [Security policy](../SECURITY.md) · [Data flow](../PRIVACY.md)

Checked on Windows x64 on 2026-12-23 with fictional documents and local endpoints. Package v0.1.0 contains Tunnel 1.5.0 or Paired 1.17.0.

## What ships

- The repository contains source, tests, original icons, guides and samples. The downloads add the runtime, OCR models, [third-party notices and corresponding source](../THIRD_PARTY.md). They contain no active account, tunnel configuration, folder grants or pairing state.
- The adapters have separate data directories, single-instance identifiers and status pipes. The optional extension uses a public ID and local port 47843. Use a separate, private tunnel or domain for each instance.
- Paired verifies a separately installed ngrok client. The downloads omit the ngrok SDK, ngrok client and Microsoft runtime binaries. Tunnel carries the original OpenAI client without the separate cloudflared executable from the upstream ZIP.
- Checks covered user paths, chat links, credentials, native dependencies and Python archives. The extension manifest has a public key to keep its ID stable. The Go dependency list contains module checksums.

## Controls and residual risk

| Area | Evidence inspected | Remaining limit |
|---|---|---|
| Folder scope | [Windows path and handle validation](../ChatGPT/filesystem.py), [Paired boundary tests](../Gemini/tests/test_boundary.py) | Ordinary files inside the approved scope can contain sensitive material. Select a minimal root. |
| Authorization | [Tunnel grants](../ChatGPT/permissions.py), [Paired OAuth](../Gemini/pairing.py), [Paired gateway](../Gemini/gateway.py) | Account sharing, an unsafe tunnel association or an unnecessary approval can expand access. A conversation is not an access boundary. |
| In-flight work | [Tunnel session tests](../ChatGPT/tests/test_session_boundary.py), [Paired session tests](../Gemini/tests/test_session_boundary.py) | Revoking a grant cannot recall bytes already sent. |
| Documents | [PDF mode tests](../Gemini/tests/test_visual_policy.py), [parser lifetime tests](../Gemini/tests/test_parser_lifecycle.py) | Timeouts, skipped files and layout errors remain possible. Do not parse arbitrary hostile inputs or trust visual redactions. |
| Browser helper | [Manifest](../Gemini/chrome/manifest.json), [protocol tests](../Gemini/tests/chat_protocol.test.cjs) | The optional extension reads a web page and may send additional messages when enabled. Browser or layout changes can invalidate assumptions. |
| Local retention | [Tunnel connection events](../ChatGPT/connection_history.py), [Paired storage](../Gemini/vault.py) | Same-user software, clipboard history, crashes and provider retention are outside this project's control. |

## Dependency review

- Both downloads use [pypdf 7.4.2](https://pypdf.readthedocs.io/en/stable/meta/CHANGELOG.html). [The Pillow 13.0.0 advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) concerns ImageMath. The application does not use it. The Windows builds exclude `PIL.ImageMath` and `PIL._imagingmath`. The full wheel installed for source builds still contains them.
- We compared the [vendor report](https://github.com/openai/tunnel-client/releases/download/v0.0.23/tunnel-client-v0.0.23-vulnerability-report.json) for [tunnel-client v0.0.23](https://github.com/openai/tunnel-client/releases/tag/v0.0.23) against module names and versions in the selected executable. High-severity entries did not match the selected binary. [OpenTelemetry](https://osv.dev/vulnerability/GO-2026-6975) and [x/net](https://osv.dev/vulnerability/GO-2026-7051) versions still match advisories. The client uses fixed upstream and local destinations, with its admin UI off and no trace export configured. These constraints do not rule out every advisory.

- [RustSec](https://rustsec.org/advisories/) also lists issues in serde_json and url versions from the pydantic-core source lock. The reviewed source showed no direct use of the affected deserialization or `Url::origin` calls. A source lock can include build and non-Windows targets. Follow updates and keep each instance private.

## Local verification

The Windows runs passed 405 Python tests for Tunnel, 698 for Paired and 14 side panel protocol tests. Both source entry points and both extracted launchers passed their offline self-tests.

- Both downloads were extracted into paths with Chinese characters and spaces. All file hashes matched staging. Extraction stopped without overwriting an existing directory. The desktop status from each fresh profile showed disconnected, zero roots and zero tasks. Exiting did not save credentials.

- Both builds previously failed OCR under non-ASCII installation paths. Each isolated, serial document worker now loads models relative to the application resources. [Tests](../Gemini/tests/test_ocr_model_path.py) check working directory restoration on success and failure. Packaged OCR passed.
- After [rebuilding and replacing libiconv and libcharset](library-sources.md) from the included source, both applications passed their offline OCR checks. A GB18030 to UTF-8 conversion also passed.
- [External client tests](../Gemini/tests/test_external_agent.py) cover wrong executables, cancellation, refusal, loss and changed endpoints. We also started the official ngrok client against a local stub and checked process and temporary directory cleanup.

## Limits

No live accounts or public tunnels were used to validate these downloads. The tests did not cover a matrix of clean Windows installations, antivirus products or networks. The files are unsigned. Local results cannot predict web tool selection, answer time or whether a chat will reopen.
