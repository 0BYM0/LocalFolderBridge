# Security policy

[简体中文](SECURITY.zh-CN.md) · [Data flow](PRIVACY.md) · [Review scope](docs/review.md)

## Report a problem privately

Use **Security → Report a vulnerability** on the project's GitHub repository if available. If the button is missing, request a private reporting channel from the maintainer without describing the problem publicly. Do not assume this feature is enabled for a copy or fork.

Include the affected adapter, component version, Windows and Python versions, expected access boundary and the observed behavior. Use only fictional data. Never include a token, tunnel ID, active endpoint, pairing code, OAuth payload, profile folder, real path or private document. Do not post security reports in Issues or pull requests.

Report issues against the latest source or [Windows release](https://github.com/0BYM0/LocalFolderBridge/releases/tag/v0.1.0). Include the adapter name and package version. Distribute only builds you have inspected. Published downloads are unsigned. Use a user-owned directory and keep the launcher, its libraries and the external client out of shared folders. Review [known dependency advisories](docs/review.md) before connecting.

## Intended operating boundary

- One trusted user on a Windows PC. Do not offer this service to the public, share a tunnel with other people, expose a loopback port or operate it as an organization-wide file server.
- Tunnel has no independent multi-user login. When identity metadata is unavailable, the dedicated tunnel and grants are the practical boundary. Paired approves a single OAuth client. A pairing is not tied to one web conversation.
- Native file access requires desktop approval or a matching existing grant. A service connection, a listing of tools or a successful pairing alone grants no files. The optional Chrome side panel is a separate mode.
- A connected folder includes eligible descendants and future additions. A tool may read any eligible content within the approved scope, including material you did not name. Treat every file as untrusted input to both the parser and the model.
- Read-only applies to **the shared files**. The app still writes its own state, logs, build products and temporary files. It does not promise confidentiality from software running as the same Windows user.
- A rendered PDF, filename or document preview can still contain secrets. A visual mask is insufficient for redaction. Restrict access to a new folder of sanitized copies.

## If access looks wrong

1. Disconnect and clear in the desktop app. End a side panel share separately. If necessary, exit the app.
2. Revoke exposed keys or tokens at the issuer, remove the connected app and clear the stored pairing. Changing a local file cannot revoke remote credentials.
3. Check the provider's activity and conversation history. Treat results already sent as disclosed. Preserve only sanitized timing and action summaries for reporting.
4. Reconnect only after confirming the intended account, domain or tunnel, authorized roots and default PDF mode. Start with a fictional example.

## Maintainers

Keep [private vulnerability reporting](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository) enabled. Recheck the exact artifacts and dependencies for every release. Use fictional data when reproducing a report.
