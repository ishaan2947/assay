"""Refuse to publish anything that looks like a credential or a personal email address.

Scans the files about to be committed, or with ``--history`` every version of every file ever
committed, along with commit messages and author lines. Runs before each push and in CI.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Iterator

ALLOWED_ADDRESSES = re.compile(
    r"(?i)(users\.noreply\.github\.com|noreply@(anthropic|github)\.com|@(example|test)\.(com|org|test)"
    r"|@[\w.-]*\.example|@resend\.dev|opendata@sec\.gov)$"
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
CREDENTIALS = {
    "Resend key": re.compile(r"\bre_[A-Za-z0-9]{6,}_[A-Za-z0-9]{12,}\b"),
    "Alpaca key id": re.compile(r"\b[PA]K[A-Z0-9]{16,24}\b"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    "Google key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "OpenAI or Anthropic key": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    "AWS key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "assigned secret": re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token|password)\b\s*[:=]\s*['\"][A-Za-z0-9/+_-]{20,}['\"]"
    ),
}
# Font and lock files contain long hashes and binary noise, never credentials.
SKIP = re.compile(r"(\.(png|woff2|ttf|gz|parquet|ico)$)|(^|/)uv\.lock$")


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], capture_output=True, check=True)  # noqa: S603, S607
    return done.stdout.decode("utf-8", errors="replace")


def current() -> Iterator[tuple[str, str]]:
    for path in git("ls-files", "--cached").splitlines():
        if not SKIP.search(path):
            yield path, git("show", f":{path}")


def history() -> Iterator[tuple[str, str]]:
    seen = set()
    for line in git("rev-list", "--all", "--objects").splitlines():
        blob, _, path = line.partition(" ")
        if path and blob not in seen and not SKIP.search(path):
            seen.add(blob)
            if git("cat-file", "-t", blob).strip() == "blob":
                yield f"{path}@{blob[:8]}", git("cat-file", "-p", blob)
    yield "commit messages and authors", git("log", "--all", "--format=%an <%ae>%n%cn <%ce>%n%B")


def problems(name: str, text: str) -> Iterator[str]:
    for kind, pattern in CREDENTIALS.items():
        if pattern.search(text):
            yield f"{name}: looks like a {kind}"
    for match in EMAIL.finditer(text):
        if not ALLOWED_ADDRESSES.search(match.group()):
            line = text.count("\n", 0, match.start()) + 1
            yield f"{name}:{line}: contains an email address"  # Never echo the address itself.


def main() -> int:
    sources = history() if "--history" in sys.argv else current()
    found = [problem for name, text in sources for problem in problems(name, text)]
    for problem in found:
        print(problem, file=sys.stderr)
    print("scan failed" if found else "scan clean: no credentials or personal addresses")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
