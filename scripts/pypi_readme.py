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
_REFDEF = re.compile(r"^(?P<lead> {0,3}\[[^\]]+\]:\s*)(?P<target><[^>\n]*>|\S+)", re.MULTILINE)
# Fenced blocks and inline code spans: examples, never rewritten or reported.
_CODE = re.compile(r"(^ {0,3}(?:```|~~~).*?^ {0,3}(?:```|~~~)[^\n]*$|`[^`\n]+`)", re.MULTILINE | re.DOTALL)
_ABSOLUTE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|#|//)")  # a scheme (https:, mailto:), an anchor, //host


def is_relative(target: str) -> bool:
    return not _ABSOLUTE.match(target)


def _prose(markdown: str) -> list[str]:
    """``markdown`` split around code: the even items are prose, the odd ones code."""
    return _CODE.split(markdown)


def _unbracket(target: str) -> str:
    return target[1:-1] if target.startswith("<") and target.endswith(">") else target


def relative_links(markdown: str) -> list[str]:
    """The link and image targets in ``markdown``, outside code, that only work inside the repository."""
    found: list[str] = []
    for text in _prose(markdown)[::2]:
        found += [m["target"] for m in _INLINE.finditer(text)]
        found += [_unbracket(m["target"]) for m in _REFDEF.finditer(text)]
    return [t for t in found if is_relative(t)]


def for_pypi(markdown: str, version: str) -> str:
    """``markdown`` with each relative target pointing at the tag ``v<version>`` on GitHub: images to
    the raw file, links to the file's page."""
    ref = f"v{version}"

    def absolute(target: str, image: bool) -> str:
        target = _unbracket(target)
        if not is_relative(target):
            return target
        path = target.removeprefix("./").lstrip("/")
        return f"{RAW}/{ref}/{path}" if image else f"{REPO}/blob/{ref}/{path}"

    def inline(m: re.Match[str]) -> str:
        target = absolute(m["target"], image=m["bang"] == "!")
        return f"{m['bang']}[{m['text']}]({target}{m['title'] or ''})"

    def rewrite(text: str) -> str:
        text = _INLINE.sub(inline, text)
        return _REFDEF.sub(lambda m: m["lead"] + absolute(m["target"], image=False), text)

    parts = _prose(markdown)
    return "".join(rewrite(part) if i % 2 == 0 else part for i, part in enumerate(parts))
