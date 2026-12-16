"""The README as PyPI shows it: relative links and images made absolute, pinned to the release tag.

PyPI renders the project description without the repository around it, so `docs/guides/first-run.md` or
`docs/media/explorer.png` would be dead links there. ``hatch_build.py`` calls :func:`for_pypi` when the
wheel and sdist are built; ``scripts/check_wheel.py`` refuses a wheel whose description still has a
relative link.
"""

from __future__ import annotations

import re

REPO = "https://github.com/Gravelaw/Code-Ithax"
RAW = "https://raw.githubusercontent.com/Gravelaw/Code-Ithax"

# [text](target) and ![alt](target), and reference definitions `[name]: target`.
_INLINE = re.compile(r"(?P<bang>!?)\[(?P<text>[^\]]*)\]\((?P<target>[^)\s]+)(?P<title>\s+\"[^\"]*\")?\)")
_REFDEF = re.compile(r"^(?P<lead> {0,3}\[[^\]]+\]:\s*)(?P<target>\S+)", re.MULTILINE)
_ABSOLUTE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|#|//)")  # a scheme (https:, mailto:), an anchor, //host


def is_relative(target: str) -> bool:
    return not _ABSOLUTE.match(target)


def relative_links(markdown: str) -> list[str]:
    """The link and image targets in ``markdown`` that only work inside the repository."""
    found = [m["target"] for m in _INLINE.finditer(markdown)] + [m["target"] for m in _REFDEF.finditer(markdown)]
    return [t for t in found if is_relative(t)]


def for_pypi(markdown: str, version: str) -> str:
    """``markdown`` with each relative target pointing at the tag ``v<version>`` on GitHub: images to
    the raw file, links to the file's page."""
    ref = f"v{version}"

    def absolute(target: str, image: bool) -> str:
        if not is_relative(target):
            return target
        path = target.removeprefix("./").lstrip("/")
        return f"{RAW}/{ref}/{path}" if image else f"{REPO}/blob/{ref}/{path}"

    def inline(m: re.Match[str]) -> str:
        target = absolute(m["target"], image=m["bang"] == "!")
        return f"{m['bang']}[{m['text']}]({target}{m['title'] or ''})"

    out = _INLINE.sub(inline, markdown)
    return _REFDEF.sub(lambda m: m["lead"] + absolute(m["target"], image=False), out)
