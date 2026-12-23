# Source preview review · 2026-12-23

[Home](../README.md) · [简体中文](review.zh-CN.md) · [Security policy](../SECURITY.md) · [Data flow](../PRIVACY.md)

This page records an engineering review of the Windows source preview. It is limited to the inspected files and local test environments. It is not an independent security certification, a penetration test, a legal opinion or a live service guarantee.

## What changed for the preview

- The tree contains reviewed sources, original icons, tests, guides and fictional samples. It excludes prior Git history, working profiles, private handover material, original field logs, generated notices, build output and downloaded clients or models.
- Separate Windows data directories, single-instance identifiers, local status pipes and executable names distinguish the two preview adapters. The optional extension has its own public identifier and uses port 47843. A public identifier is not an authentication secret. Do not reuse another deployment's tunnel or domain.
- Python dependencies are version- and hash-pinned for CPython 3.12 on Windows x64. Both builders select named project assets. The Tunnel builder selects five specific vendor files. The build environment's dependency inventory is limited to the lock file for Python distribution notices.
- Existing read-only behavior and desktop approvals are retained. New tests protect the separate profiles, packaging boundaries and extension agreement. See the [Tunnel tests](../ChatGPT/tests/test_public_profile.py) and [Paired tests](../Gemini/tests/test_public_profile.py).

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

The earlier PDF reader pin, pypdf 6.19.0, carried published advisories. The preview uses [pypdf 7.4.2](https://pypdf.readthedocs.io/en/stable/meta/CHANGELOG.html) and retests extraction and page handling. The selected wheel hashes were compared with PyPI release metadata. The absence of a listed advisory cannot guarantee safety. Recheck before publishing.

**Open item.** [Pillow GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) covers 13.0.0. No patched release was listed at review time. No direct use of the affected ImageMath operation was found in the adapter sources. Both use an explicit image-format list. That check does not prove the absence of indirect exposure. Review updates before accepting untrusted images.

## Source and workflow checks

The offline [source check](../tools/check_source.py) and all five of its regression tests passed. A clean local Git import included every source file. The manual Windows workflow passed actionlint 1.7.12. A redacted Gitleaks 8.30.1 directory scan flagged one value, `key` in [the extension manifest](../Gemini/chrome/manifest.json). It decoded to a 2048-bit RSA **public** key in SubjectPublicKeyInfo format. Chrome uses it for a stable extension ID. No signing key or account credential is needed in the manifest. Review any change to the key separately. No scanner rule was disabled.

## Verification scope

The review used fictional data and local endpoints. The main regression runs passed **403 tests for Tunnel**, **688 for Paired** and **14 Node protocol tests**. Both Python entry points and local test executables passed their offline checks. Both test windows started disconnected with zero granted roots and zero tasks. Local builds were inspected separately from the deliverable source. The optional side panel passed **30 scenarios** in an isolated Chromium profile using a simulated page and a contenteditable input. This does not verify the live website or every editor variant.

A desktop operation completing does not confirm cloud delivery. Neither live ChatGPT nor Gemini accounts, real tunnels, third-party retention, GitHub-hosted runners nor published binaries were tested for this preview. A public source release and distribution of a hosted app are different decisions. [Binary redistribution checks](../THIRD_PARTY.md) remain open.
