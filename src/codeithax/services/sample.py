"""The sample project behind the in-app tutorial (NAV-08, ADR-99): a small shop the person can read and change.

The wheel carries it as ``codeithax/sample/tinyshop`` (hatch_build.py); a clone has it in ``examples/``."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import home

NAME = "tinyshop"
_PACKAGE = Path(__file__).resolve().parents[1]


def shipped() -> Path | None:
    """Where this install keeps the sample; None when it has none."""
    for folder in (_PACKAGE / "sample" / NAME, _PACKAGE.parents[1] / "examples" / NAME):
        if (folder / NAME / "cart.py").is_file():
            return folder
    return None


def own_copy() -> Path:
    """The person's copy, made when there is none. One that is there is theirs, edits included, and stays."""
    target = home() / "sample" / NAME
    if target.is_dir():
        return target
    source = shipped()
    if source is None:
        raise CodeIthaxError("not_found", "this install has no sample project")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Copied beside it and then renamed, so a copy cut short is never taken for the sample.
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        made = Path(tmp) / NAME
        shutil.copytree(source, made, ignore=shutil.ignore_patterns(".*", "__pycache__", "uv.lock"))
        try:
            made.rename(target)
        except OSError:
            if not target.is_dir():  # else another request made it first
                raise
    return target
