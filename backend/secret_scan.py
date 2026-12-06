"""Reject key-shaped tokens in tracked files.

Prints the rule, path, and line only. The matched text is never printed.
No third-party scanner: the gitleaks GitHub Action is free for a personal
GitHub account and needs a license key for an organization, and its license
is a proprietary EULA. This script is the check CI runs.

    python backend/secret_scan.py
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Exact fake tokens that tests use to prove scrubbing. Not credentials.
ALLOWED_TOKENS = frozenset({
    # Fake fixtures. test_error_alerts proves scrubbing; the example env file
    # shows the URL shape with USER:PASS, not an account.
    "sk_live_abc123456789",
    "mongodb+srv://user:secret@",
    "mongodb+srv://USER:PASS@",
})

RULES = (
    ("stripe_live", re.compile(r"\b(?:sk|rk|pk)_live_[A-Za-z0-9]{8,}\b")),
    ("stripe_secret", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{24,}\b")),
    ("stripe_webhook", re.compile(r"\bwhsec_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("resend_key", re.compile(r"\bre_[A-Za-z0-9]{24,}\b")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----")),
    ("mongo_credentials", re.compile(r"mongodb(?:\+srv)?://[^/\s:]+:[^@\s]+@")),
)

SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf",
    ".woff", ".woff2", ".ttf", ".eot", ".zip", ".gz",
}


class Finding:
    def __init__(self, rule: str, path: str, line: int):
        self.rule = rule
        self.path = path
        self.line = line

    def public(self) -> str:
        return f"secret_scan: {self.rule} {self.path}:{self.line} (redacted)"


def tracked_files(root: Path = ROOT) -> list[Path]:
    raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    found = []
    for rel in raw.split(b"\0"):
        if not rel:
            continue
        path = root / rel.decode()
        if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
            continue
        found.append(path)
    return found


def scan_text(rel: str, text: str) -> list[Finding]:
    found = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for name, pattern in RULES:
            for match in pattern.finditer(line):
                if match.group(0) in ALLOWED_TOKENS:
                    continue
                found.append(Finding(name, rel, lineno))
                break
    return found


def scan_repo(root: Path = ROOT) -> list[Finding]:
    found = []
    for path in tracked_files(root):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(root).as_posix()
        found.extend(scan_text(rel, text))
    return found


def main() -> int:
    found = scan_repo()
    for item in found:
        print(item.public())
    if found:
        print(f"secret_scan: {len(found)} finding(s)")
        return 1
    print("secret_scan: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
