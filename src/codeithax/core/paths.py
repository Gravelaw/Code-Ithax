"""Where Code-Ithax keeps its files. Indexes live outside the repo by default, so network
and WSL ``/mnt/c`` folders never hold a WAL database (principal-engineer review, gap 4)."""

from __future__ import annotations

import hashlib
import hmac
import os
import stat
from pathlib import Path


def home() -> Path:
    env = os.environ.get("CODEITHAX_HOME")
    return Path(env).expanduser() if env else Path.home() / ".codeithax"


def keep_out_of_git(folder: Path, *names: str) -> None:
    """List files that hold credentials in the ``.gitignore`` beside them, so that git leaves them out also when
    ``folder`` is inside a repository, such as a home folder kept in git. Lines already there stay."""
    path = folder / ".gitignore"
    text = path.read_text("utf-8") if path.exists() else ""
    if missing := [n for n in names if n not in text.splitlines()]:
        gap = "" if not text or text.endswith("\n") else "\n"
        path.write_text(text + gap + "".join(f"{n}\n" for n in missing), "utf-8")


def workspace_key(root: Path) -> str:
    real = os.path.normcase(str(root.resolve()))
    return hashlib.sha256(real.encode("utf-8")).hexdigest()[:16]


def workspace_data_dir(root: Path) -> Path:
    return home() / "workspaces" / workspace_key(root)


def logs_dir() -> Path:
    return home() / "logs"


class RuntimeFolderError(RuntimeError):
    """The runtime folder is not the user's own: the discovery file is not written or read there."""


def runtime_dir() -> Path:
    """User-only folder for the discovery file (port and token). On POSIX it must be ours and closed to
    others: a folder another user made first, or a link, is refused rather than trusted with the token
    (security review, 2026-12)."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    d = Path(base) / "codeithax" if base else home() / "run"
    try:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    except FileExistsError:  # a dangling link or a plain file in its place (PR 308 review)
        raise RuntimeFolderError(f"{d} is not a folder of this user; remove it and try again") from None
    if os.name == "posix":
        st = os.lstat(d)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise RuntimeFolderError(f"{d} is not a folder of this user; remove it and try again")
        if st.st_mode & 0o077:
            os.chmod(d, 0o700)
    return d


def prove_token(token: str, challenge: str) -> str:
    """The server's answer to a discovery challenge: only a holder of the token can give it."""
    return hmac.new(token.encode(), b"codeithax-prove:" + challenge.encode(), hashlib.sha256).hexdigest()
