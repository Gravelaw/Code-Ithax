"""Fail when a file git would carry, or a commit not on main yet, holds what looks like an API key, a token, a
private key or a password file. scripts/check.sh runs it before every push: a key that was pushed once stays
readable in the history, so it must be caught before.

It prints where a finding is and never the value. An example value has "example" or a run of the alphabet or of
the digits in it (`sk-abcdefghijkl...`): no real key does, so tests and docs use those.
"""

from __future__ import annotations

import math
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

KINDS = {
    "Anthropic or OpenAI key": r"(?<![\w-])sk-[\w-]{20,}",
    "GitHub token": r"(?<!\w)(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,})",
    "GitLab token": r"(?<![\w-])glpat-[\w-]{20,}",
    "Stripe key": r"(?<!\w)[sr]k_live_[A-Za-z0-9]{16,}",
    "AWS key": r"(?<!\w)(?:AKIA|ASIA)[0-9A-Z]{16}(?!\w)",
    "Google key": r"(?<!\w)AIza[\w-]{35}",
    "Slack token": r"(?<!\w)xox[abeprs]-[A-Za-z0-9-]{10,}",
    "Hugging Face token": r"(?<!\w)hf_[A-Za-z0-9]{30,}",
    "PyPI token": r"(?<!\w)pypi-[\w-]{40,}",
    "npm token": r"(?<!\w)npm_[A-Za-z0-9]{36}",
    "Azure DevOps or Marketplace token": r"(?<!\w)[A-Za-z0-9]{76}AZDO[A-Za-z0-9]{4}(?!\w)",
    "JSON web token": r"(?<!\w)eyJ[\w-]{15,}\.eyJ[\w-]{15,}\.[\w-]{15,}",
    # A PGP block and a key with a passphrase have a few "Name: value" lines before the key itself.
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----(?:\s|\\n)*(?:[A-Za-z-]+: [^\n\\]*(?:\s|\\n)+){0,5}"
    r"[A-Za-z0-9+/=]{40,}",
}
KNOWN = re.compile("|".join(f"(?P<k{i}>{p})" for i, p in enumerate(KINDS.values())))
# Any other service's: a long random value, in quotes or up to the next space, under a name that says what it is.
NAMED = re.compile(
    r"(?i)(?:(?:api|access|private)_?-?key|secret|token|passw(?:or)?d|credential)\w{0,40}[\"']?"
    r"\s*(?::\s*[A-Za-z_][\w.\[\]| ]{0,40}=|[:=])\s*"  # `token: str = ...` too
    r"(?:[\"']([\w+/=.-]{20,})[\"']|([\w+/=.-]{20,})(?=[\s\"',;)}]|\Z))"
    r"|\bbearer ([\w+/=.-]{20,})"
)
FILES = re.compile(
    r"(?:^|/)(?:\.env(?:\.(?!example$|sample$)[^/]*)?|\.pypirc|\.netrc|id_(?:rsa|dsa|ecdsa|ed25519)|credentials?\.json"
    r"|[^/]*\.(?:pem|key|p12|pfx|keystore))$"
)
RUNS = ("abcdefghijklmnopqrstuvwxyz", "0123456789", "1234567890")
MAX_FILE = 5_000_000


def _example(value: str) -> bool:
    low = value.lower()
    return "example" in low or any(run[i : i + 8] in low for run in RUNS for i in range(len(run) - 7))


def _random(value: str) -> bool:
    """Letters and digits mixed with no pattern, as a key is and a name or a path is not."""
    if not (re.search(r"\d", value) and re.search(r"[A-Za-z]", value)):
        return False
    mixed = -sum(n / len(value) * math.log2(n / len(value)) for n in Counter(value).values())
    # Sixteen different digits give 4 bits at most, and 32 random ones about 3.6 (3.0 in one of a million).
    return mixed > (3.0 if len(value) >= 32 and re.fullmatch(r"[0-9a-fA-F-]+", value) else 3.7)


def secrets(text: str) -> list[tuple[int, str]]:
    """The line and kind of everything in ``text`` that looks like a credential."""
    if "\0" in text:  # in UTF-16 every other byte of a key is one; in a binary file they stand between two values
        return sorted({*secrets(text.replace("\0", "")), *secrets(text.replace("\0", " "))})
    found = [
        (m.start(), list(KINDS)[int((m.lastgroup or "k0")[1:])])
        for m in KNOWN.finditer(text)
        if not _example(m.group())
    ]
    found += [
        (m.start(), "random value under a secret's name")
        for m in NAMED.finditer(text)
        if not _example(value := m.group(1) or m.group(2) or m.group(3)) and _random(value)
    ]
    return sorted({(text.count("\n", 0, at) + 1, kind) for at, kind in found})


def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True).stdout


def _added(root: Path, base: str) -> Iterator[tuple[str, str]]:
    """What each commit after ``base`` says and added, by commit and file: a key that a later commit took out is
    pushed too. The person's own git settings must not hide a file here."""
    plain = ("-c", "core.quotePath=false", "-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false")
    options = ("-m", "--text", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/")
    for sha in _git(root, "rev-list", "--abbrev-commit", f"{base}..HEAD").decode().split():
        shown = _git(root, *plain, "show", *options, "--format=%B", sha).decode("utf-8", errors="replace")
        message, *parts = re.split(r"(?m)^diff --git ", shown)
        yield f"{sha} its message", message
        for part in parts:
            head, _, body = part.partition("\n@@ ")
            if "\ndeleted file mode" in head:
                continue
            # The first line, as an empty file has no other with its name; quoted when it has odd characters.
            name = re.match(r'.* "?b/(.*?)"?\n', head + "\n")
            lines = [line[1:] for line in body.split("\n") if line.startswith("+")]
            yield f"{sha} {name[1] if name else head.splitlines()[0]}", "\n".join(lines)


def check(root: Path, base: str = "origin/main") -> list[str]:
    bad: list[str] = []
    # Tracked files and new ones git does not ignore: what the next commit can hold.
    for path in _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").decode().split("\0"):
        file = root / path
        if not path or file.is_symlink() or not file.is_file():
            continue
        if FILES.search(path):
            bad.append(f"{path}: a file that holds credentials")
        elif file.stat().st_size > MAX_FILE:
            bad.append(f"{path}: too large to search ({MAX_FILE:,} bytes at most)")
        else:
            text = file.read_bytes().decode("utf-8", errors="replace")
            bad += [f"{path}:{line}: {kind}" for line, kind in secrets(text)]
    known = subprocess.run(["git", "-C", str(root), "rev-parse", "-q", "--verify", base], capture_output=True)
    if known.returncode == 0:  # CI has the one commit it tests
        for where, text in _added(root, base):
            if FILES.search(where.split(" ", 1)[1]):
                bad.append(f"commit {where}: a file that holds credentials")
            bad += [f"commit {where}: {kind}" for _, kind in secrets(text)]
    return list(dict.fromkeys(bad))


def main() -> int:
    bad = check(ROOT)
    for b in bad:
        print(b, file=sys.stderr)
    if bad:
        print("Do not push. Take it out of the files and of the commits, and revoke a real key.", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
