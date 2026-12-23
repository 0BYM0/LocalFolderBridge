# Windows v0.1.1 release checks

[Home](../README.md) · [简体中文](review.zh-CN.md) · [Security policy](../SECURITY.md) · [Data flow](../PRIVACY.md)

Checked on Windows x64 on 2026-12-23 with fictional documents and local endpoints. Package v0.1.1 contains Tunnel 1.5.1 or Paired 1.17.0.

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

## What changed since v0.1.0

Tunnel now discards the local access key, cookies and tracing headers after checking the request. Only HTTP and MCP fields needed by the SDK are forwarded. The [tunnel profile](../ChatGPT/tunnel.py) explicitly disables tracing. Previously it relied on the client's default. No credential disclosure or unauthorized file read was observed.

Paired uses the same application binary as v0.1.0. Its tests now check that an anonymous request stops before body parsing and that revocation during a read prevents dispatch. The download includes updated instructions.

## Dependency review

As of 2026-12-23, the checks below found no path from these advisories to reading a folder without permission. Changes to the build or configuration require a new review.

- The two packages include [pypdf 7.4.2](https://pypdf.readthedocs.io/en/stable/meta/CHANGELOG.html). The [Pillow advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) concerns a crash during ImageMath operations. Neither Windows package contains `PIL.ImageMath` or `PIL._imagingmath`. A full Pillow wheel still contains both modules.
- Both packages contain pydantic-core 2.50.5, built with serde_json 1.0.151 and url 2.5.8. [JSON validation uses jiter](https://github.com/pydantic/pydantic/blob/v2.14.4/pydantic-core/src/validators/mod.rs#L484). We found no use of the affected [RawValue conversion](https://rustsec.org/advisories/RUSTSEC-2026-0649.html), [nested RawValue parsing](https://rustsec.org/advisories/RUSTSEC-2026-0650.html), [boolean map keys](https://rustsec.org/advisories/RUSTSEC-2026-0659.html) or [URL origin calculation](https://rustsec.org/advisories/RUSTSEC-2026-0592.html). These versions still need upstream updates.
- [OpenAI tunnel-client v0.0.23](https://github.com/openai/tunnel-client/releases/tag/v0.0.23) includes OpenTelemetry 1.43.0. The advisories cover [baggage parsing](https://pkg.go.dev/vuln/GO-2026-5158), [memory use](https://pkg.go.dev/vuln/GO-2026-6975), [attribute length limits](https://pkg.go.dev/vuln/GO-2026-6974) and [exporter URLs in logs](https://pkg.go.dev/vuln/GO-2026-6505). The client clears baggage and we do not configure a trace exporter. Some affected code is linked. The dependency itself has not been updated.
- The same client uses Go 1.27.5, which includes fixes for [domain name processing](https://pkg.go.dev/vuln/GO-2026-7051) and [HTTP trailers](https://pkg.go.dev/vuln/GO-2026-7052). The separate x/net module is still at 0.62.0. The Windows binary showed public suffix functions from that module, with no matching IDNA or HTTP/2 functions from the affected module copy.
- Paired starts a separately installed ngrok 3.39.17. Its Go 1.27.3 build has resource-use advisories and an [HTTPS proxy issue](https://pkg.go.dev/vuln/GO-2026-7049). The [launcher](../Gemini/external_agent.py) supplies a private configuration with no proxy and omits inherited proxy variables. The upstream client is not part of either download. Recheck these assumptions if you use another configuration.

## Local verification

The Windows runs passed 407 Python tests for Tunnel, 701 for Paired and 14 side panel protocol tests. Both source entry points and both extracted launchers passed their offline self-tests.

- Both downloads were extracted into paths with Chinese characters and spaces. All file hashes matched staging. Extraction stopped without overwriting an existing directory. The desktop status from each fresh profile showed disconnected, zero roots and zero tasks. Exiting did not save credentials.

- Both builds previously failed OCR under non-ASCII installation paths. Each isolated, serial document worker now loads models relative to the application resources. [Tests](../Gemini/tests/test_ocr_model_path.py) check working directory restoration on success and failure. Packaged OCR passed.
- The libiconv and libcharset DLLs and their corresponding source match the versions exercised in the [v0.1.0 replacement test](https://github.com/0BYM0/LocalFolderBridge/blob/v0.1.0/docs/review.md). See [build instructions](library-sources.md).
- [External client tests](../Gemini/tests/test_external_agent.py) cover wrong executables, cancellation, refusal, loss and changed endpoints. We also started the official ngrok client against a local stub and checked process and temporary directory cleanup.

## Limits

No live accounts or public tunnels were used to validate these downloads. The tests did not cover a matrix of clean Windows installations, antivirus products or networks. The files are unsigned. Local results cannot predict web tool selection, answer time or whether a chat will reopen.
