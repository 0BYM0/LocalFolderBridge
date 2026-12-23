"""Read-only hygiene checks for a clean source directory or the Git index."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = ("ChatGPT", "Gemini")
ICONS = {f"{name}/assets/folder.ico" for name in ADAPTERS}
ICONS.update(f"Gemini/chrome/folder{size}.png" for size in (16, 32, 48, 128))
ROOT_FILES = {"LICENSE", "NOTICE", ".gitignore", ".gitattributes"}
FIXTURES = {f"{name}/tests/test_boundary.py" for name in ADAPTERS}
EXAMPLE_PATHS = {f'r"{drive}:\\Users\\{suffix}",' for drive, suffix in
                 (("C", "Alice"), ("D", r"xx\AppData\Local"))}
EXAMPLE_ENDPOINTS = {
    "Gemini/selfcheck.py": {"local-folders-self-test"},
    "Gemini/tests/test_pairing.py": {"different"},
    "Gemini/tests/test_transport.py": {"alt", "demo"},
}
SERVICE_HOST = re.compile(r"(?i)\b([a-z0-9-]+)\.ngrok(?:-free)?\.(?:dev|app|io)\b")
DISALLOWED = {
    ".git", ".env", ".local", ".venv", "build", "dist", "releases", "tessdata",
    "vendor", "__pycache__", ".pytest_cache", "node_modules", "logs", "log",
    "public-url.txt", "ngrok.yaml", "ngrok.yml", "bridge.yaml", "thirdpartynotices.txt",
}
# Keep findings value-free. This is a first pass, not an exhaustive secret scanner.
CHECKS = {
    "private key": re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"),
    "provider credential": re.compile(
        r"(?<![\w-])(?:gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[a-zA-Z0-9_]{40,}|"
        r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{26,}|AIza[A-Za-z0-9_-]{33,}|AKIA[A-Z0-9]{16})"
    ),
    "literal secret": re.compile(
        r"""(?i)\b(?:authtoken|access_token|refresh_token|client_secret|api_key|password|authorization)"""
        r"""["']?\s*[:=]\s*["']?(?:Bearer +)?[A-Za-z0-9._+/=-]{24,}"""
    ),
    "conversation URL": re.compile(
        r"(?i)https?://(?:gemini\.google\.com/(?:u/\d+/)?(?:app|share)/[A-Za-z0-9_-]{6,}"
        r"|chatgpt\.com/(?:c|share)/[a-f0-9-]{10,})"
    ),
    "Windows user path": re.compile(r"(?i)\b[a-z]:[\\/]+users[\\/]+[^\\/\s]+"),
    "tunnel identifier": re.compile(r"(?<!\w)tunnel_[a-zA-Z0-9]{14,}\b"),
}
PIN = re.compile(r"([A-Za-z0-9_.-]+)==[A-Za-z0-9.]+ --hash=sha256:[a-f0-9]{64}")
APACHE_2 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"


def allowed(name):
    path = Path(name)
    if any(p.lower() in DISALLOWED or p.lower().startswith((".env.", ".context-handoff"))
           for p in path.parts):
        return False
    if name in ROOT_FILES or name in ICONS:
        return True
    if len(path.parts) == 1:
        return path.suffix == ".md"
    category = path.parts[0]
    if category == ".github":
        return path.suffix in {".yml", ".yaml", ".md"}
    if category == "tools":
        return path.suffix == ".py"
    if category == "docs":
        return path.suffix == ".md"
    if category == "examples":
        return path.suffix in {".csv", ".md"}
    if category in ADAPTERS:
        if len(path.parts) == 2:
            return path.suffix in {".py", ".md"} or path.name in {"requirements-lock.txt", "status.ps1"}
        if path.parts[1] == "tests":
            return path.suffix in {".py", ".cjs"}
        if category == "Gemini" and path.parts[1] == "chrome":
            return path.suffix in {".js", ".html", ".css"} or path.name == "manifest.json"
    return False


def files(tracked):
    if tracked:
        if not (ROOT / ".git").exists():
            raise ValueError("--tracked requires a checkout at the project root")
        data = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=ROOT)
        for entry in data.split(b"\0"):
            if not entry:
                continue
            info, name = entry.split(b"\t", 1)
            mode, oid, stage = info.split()
            if mode not in {b"100644", b"100755"} or stage != b"0":
                raise ValueError("unsupported Git entry, link or conflict")
            decoded = name.decode("utf8")
            if not allowed(decoded):
                raise ValueError("unexpected tracked file type or location")
            yield decoded, subprocess.check_output(["git", "cat-file", "blob", oid.decode()], cwd=ROOT)
        return
    for directory, folders, names in ROOT.walk():
        for sub in folders + names:
            p = directory / sub
            if p.is_symlink() or p.is_junction() or p.resolve() != p:
                raise ValueError("symbolic link or junction in clean snapshot")
        if any(d.lower() in DISALLOWED for d in folders):
            raise ValueError("generated or private directory in snapshot, use --tracked in a checkout")
        for name in names:
            p = directory / name
            rel = p.relative_to(ROOT).as_posix()
            if not allowed(rel) or not p.is_file():
                raise ValueError("unexpected file type or location in snapshot")
            yield rel, p.read_bytes()


def issues(entries):
    for required in sorted(ROOT_FILES | ICONS | {"README.md", "README.zh-CN.md", "SECURITY.md",
                                                "PRIVACY.md", "THIRD_PARTY.md"}):
        if required not in entries:
            yield f"missing {required}"
    if hashlib.sha256(entries.get("LICENSE", b"")).hexdigest() != APACHE_2:
        yield "verify Apache-2.0 text and line endings"
    for name, data in entries.items():
        if name in ICONS:
            signature = b"\x00\x00\x01\x00" if name.endswith(".ico") else b"\x89PNG\r\n\x1a\n"
            if not data.startswith(signature) or len(data) > 256 * 1024:
                yield f"{name}: unexpected image"
            continue
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            yield f"{name}: non-UTF8 file"
            continue
        if "\x00" in text:
            yield f"{name}: binary content"
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if set(SERVICE_HOST.findall(line)) - EXAMPLE_ENDPOINTS.get(name, set()):
                yield f"{name}:{number}: endpoint hostname"
            for reason, check in CHECKS.items():
                if reason == "Windows user path" and name in FIXTURES and line.strip() in EXAMPLE_PATHS:
                    continue
                if check.search(line):
                    yield f"{name}:{number}: {reason}"
        if name.endswith("/requirements-lock.txt"):
            pins = [line for line in text.splitlines() if line and not line.startswith("#")]
            if not pins or not all(PIN.fullmatch(pin) for pin in pins):
                yield f"{name}: all dependencies must have exact versions and SHA-256 hashes"
        if name.endswith(".md"):
            for link in re.findall(r"\[[^\]\n]*\]\(([^)\n]+)\)", text):
                target = unquote(link.partition("#")[0])
                if not target or target.startswith("https://"):
                    continue
                destination = Path(name).parent / target
                if destination.is_absolute() or ":" in target or "\\" in target:
                    yield f"{name}: nonportable link"
                    continue
                # Resolve lexical '..' segments without accessing a linked directory.
                parts = []
                for component in destination.parts:
                    if component != "..":
                        parts.append(component)
                    elif parts:
                        parts.pop()
                    else:
                        yield f"{name}: link outside repository"
                        break
                else:
                    normalized = "/".join(parts)
                    if normalized not in entries and not any(k.startswith(normalized + "/") for k in entries):
                        yield f"{name}: missing local link target"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tracked", action="store_true", help="inspect staged blobs, not personal build outputs")
    args = parser.parse_args()
    try:
        entries = dict(files(args.tracked))
        findings = list(issues(entries))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print("Inventory check failed:", error, file=sys.stderr)
        return 1
    if findings:
        print("\n".join(findings), file=sys.stderr)
        return 1
    print(f"Checked {len(entries)} source files. Manual review still required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
