"""The README as PyPI shows it: relative links and images made absolute, pinned to the release tag.

PyPI renders the project description without the repository around it, so `docs/guides/first-run.md` or
`docs/media/explorer.png` would be dead links there. ``hatch_build.py`` calls :func:`for_pypi` when the
wheel and sdist are built; ``scripts/check_wheel.py`` refuses a wheel whose description still has a
relative link.
"""

from __future__ import annotations

import re
from collections.abc import Callable

REPO = "https://github.com/Gravelaw/Code-Ithax"
RAW = "https://raw.githubusercontent.com/Gravelaw/Code-Ithax"

# ![alt](target), then [text](target) whose text may hold such an image (a badge that is a link).
_TARGET = r"(?P<target><[^>\n]*>|[^)\s]+)(?P<title>\s+(?:\"[^\"]*\"|'[^']*'))?\)"
_IMAGE = re.compile(r"(?P<lead>!\[[^\]]*\]\()" + _TARGET)
_LINK = re.compile(r"(?P<lead>(?<!!)\[(?:!\[[^\]]*\](?:\([^)]*\)|\[[^\]]*\])?+|[^\[\]])*+\]\()" + _TARGET)
# Reference definitions `[name]: target`; `[^1]: text` is a footnote, not one.
_REFDEF = re.compile(r"^(?P<lead> {0,3}\[(?P<name>(?!\^)[^\]]+)\]:\s*)(?P<target><[^>\n]*>|\S+)", re.MULTILINE)
# ![alt][name], ![name][] and ![name]: images that name a definition.
_IMAGE_REF = re.compile(r"!\[(?P<alt>[^\]]*)\](?!\()(?:\[(?P<name>[^\]]*)\])?")
# <img src="target"> and <a href="target">, which PyPI keeps.
_HTML_IMAGE = re.compile(r"(?P<lead><img\b[^>]*?\ssrc\s*=\s*(?P<q>[\"']))(?P<target>[^\"']+)", re.IGNORECASE)
_HTML_LINK = re.compile(r"(?P<lead><a\b[^>]*?\shref\s*=\s*(?P<q>[\"']))(?P<target>[^\"']+)", re.IGNORECASE)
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


def _label(name: str) -> str:
    """A reference name as Markdown compares them: case and runs of spaces do not matter."""
    return " ".join(name.split()).casefold()


def _rewrite(markdown: str, change: Callable[[str, bool], str]) -> str:
    """``markdown`` with ``change(target, is_image)`` in place of each target outside code."""
    parts = _prose(markdown)
    images = {_label(m["name"] or m["alt"]) for text in parts[::2] for m in _IMAGE_REF.finditer(text)}

    def swap(m: re.Match[str], image: bool) -> str:
        rest = m.string[m.end("target") : m.end()]
        target = change(_unbracket(m["target"]), image)
        # Markdown reads a target with a space only between angle brackets.
        return m["lead"] + (f"<{target}>" if m["target"].startswith("<") and " " in target else target) + rest

    for i in range(0, len(parts), 2):
        text = parts[i]
        for pattern, image in ((_IMAGE, True), (_LINK, False), (_HTML_IMAGE, True), (_HTML_LINK, False)):
            text = pattern.sub(lambda m, image=image: swap(m, image), text)  # type: ignore[misc]
        parts[i] = _REFDEF.sub(lambda m: swap(m, _label(m["name"]) in images), text)
    return "".join(parts)


def relative_links(markdown: str) -> list[str]:
    """The link and image targets in ``markdown``, outside code, that only work inside the repository."""
    found: list[str] = []

    def keep(target: str, _image: bool) -> str:
        if is_relative(target):
            found.append(target)
        return target

    _rewrite(markdown, keep)
    return found


def for_pypi(markdown: str, version: str) -> str:
    """``markdown`` with each relative target pointing at the tag ``v<version>`` on GitHub: images to
    the raw file, links to the file's page."""
    ref = f"v{version}"

    def absolute(target: str, image: bool) -> str:
        if not is_relative(target):
            return target
        path = target.removeprefix("./").lstrip("/")
        return f"{RAW}/{ref}/{path}" if image else f"{REPO}/blob/{ref}/{path}"

    return _rewrite(markdown, absolute)
