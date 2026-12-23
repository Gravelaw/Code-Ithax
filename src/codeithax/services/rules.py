"""Folder rules (STATS-10, ADR-94): which folders of the project may use which, in ``.codeithax/rules.json``, so git
shares them. The file is the only copy, and what breaks a rule is worked out from the index whenever it is asked
for: it is right after every index pass, and nothing about it is stored.

A rule names a folder (or a file) and either what it may not use or the only things it may use. An entry that is
not a rule (hand-edited, or of a later version) is left in the file and counted as skipped.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.services import repo_files
from codeithax.services.workspaces import Workspace

FOLDER = Path(".codeithax")
NAME = "rules.json"
FILE = f"{FOLDER.as_posix()}/{NAME}"
FORMAT = 1
KINDS = ("may_not_use", "may_only_use")
MAX_FILE = 200_000
MAX_RULES = 100
MAX_FOLDERS = 50  # in one rule
MAX_TEXT = 500
_SURROGATE = re.compile("[\ud800-\udfff]")  # JSON can hold half a character, which no answer can encode
# How one file depends on another. A test's link to what it tests and coverage are not that, nor is a call that only
# a run showed or a web request (``in_code``): a rule about the code must say the same on every machine.
_USES = (EdgeKind.IMPORTS, EdgeKind.CALLS, EdgeKind.REFERENCES, EdgeKind.READS, EdgeKind.WRITES, EdgeKind.INHERITS)


def _folder(value: Any) -> str | None:
    """``value`` as a path of the index (``src/app``), or None when it names nothing inside the project."""
    if not isinstance(value, str) or len(value) > MAX_TEXT or _SURROGATE.search(value) or "\n" in value:
        return None
    parts = [p for p in value.strip().replace("\\", "/").split("/") if p not in ("", ".")]
    return "/".join(parts) if parts and ".." not in parts else None


def under(path: str, folder: str) -> bool:
    return not folder or path == folder or path.startswith(folder + "/")


def _rule(doc: Any) -> dict[str, Any] | None:
    if not isinstance(doc, dict):
        return None
    folder, kind, to, why = _folder(doc.get("folder")), doc.get("kind"), doc.get("to"), doc.get("why", "")
    if folder is None or kind not in KINDS or not isinstance(to, list) or not 1 <= len(to) <= MAX_FOLDERS:
        return None
    folders = [_folder(t) for t in to]
    if kind == "may_not_use" and any(f is not None and under(f, folder) for f in folders):
        return None  # a folder may use what is inside it (_breaks), so this would say "kept" whatever the code does
    if None in folders or not isinstance(why, str) or len(why) > MAX_TEXT or _SURROGATE.search(why):
        return None
    rule = {"folder": folder, "kind": kind, "to": sorted({str(f) for f in folders})}
    # From what it says, so the same rule has the same ID on every machine; the reason is not part of it.
    rid = hashlib.sha256(json.dumps(rule, sort_keys=True).encode()).hexdigest()[:12]
    return {"id": rid, **rule, "why": " ".join(why.split())}


def _read(ws: Workspace) -> tuple[dict[str, Any], str | None]:
    """The file as it stands (``rules`` holds its entries), and why it cannot be used when it cannot."""
    empty: dict[str, Any] = {"format_version": FORMAT, "rules": []}
    folder = repo_files.safe_folder(ws.root, FOLDER)
    if folder is None:
        return empty, f"{FOLDER.as_posix()} is a link, which is not followed"
    path = folder / NAME
    if not path.exists() and not path.is_symlink():
        return empty, None
    data = repo_files.read(path, MAX_FILE)
    if data is None:
        return empty, f"{FILE} is a link, too large or not readable"
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError):
        return empty, f"{FILE} is not valid JSON"
    if not isinstance(doc, dict) or doc.get("format_version") != FORMAT or not isinstance(doc.get("rules"), list):
        return empty, f"{FILE} is not a list of rules this version can read"
    return doc, None


def _rules(entries: list[Any]) -> list[dict[str, Any]]:
    found = {r["id"]: r for r in map(_rule, entries[:MAX_RULES]) if r is not None}
    return list(found.values())


def _breaks(rule: dict[str, Any], source: str, target: str) -> bool:
    if not under(source, rule["folder"]) or under(target, rule["folder"]):
        return False  # what is inside a folder may use the rest of it
    named = any(under(target, to) for to in rule["to"])
    return named if rule["kind"] == "may_not_use" else not named


def _known(paths: set[str]) -> set[str]:
    """Every indexed file and every folder that holds one."""
    out = set(paths)
    for path in paths:
        while "/" in path and (path := path.rsplit("/", 1)[0]) not in out:
            out.add(path)
    return out


def check(ws: Workspace, prefix: str, limit: int) -> dict[str, Any]:
    """Every rule with what breaks it in the files under ``prefix``: one entry for each two files, with the first
    ``limit`` of a rule given in full. Read inside the store's snapshot."""
    doc, error = _read(ws)
    entries = doc["rules"]
    rules = _rules(entries)
    skipped = len(entries) - len(rules)
    items: list[dict[str, Any]] = []
    if rules:
        known = _known(ws.store.indexed_paths())
        pairs: dict[tuple[str, str], tuple[set[str], int]] = {}
        for source, target, kind, n, _ in ws.store.file_links(_USES, Confidence.MEDIUM, in_code=True):
            if under(source, prefix):
                kinds, count = pairs.get((source, target), (set(), 0))
                pairs[source, target] = (kinds | {kind}, count + n)
        for rule in rules:
            broken = sorted(p for p in pairs if _breaks(rule, *p))
            items.append(
                {
                    **rule,
                    "missing": [f for f in (rule["folder"], *rule["to"]) if f not in known],
                    "count": len(broken),
                    "breaks": [
                        {
                            "path": source,
                            "to": target,
                            "kinds": sorted(pairs[source, target][0]),
                            "uses": pairs[source, target][1],
                            **ws.store.first_link(source, target, _USES, Confidence.MEDIUM),
                        }
                        for source, target in broken[:limit]
                    ],
                }
            )
    return {"count": sum(r["count"] for r in items), "items": items, "skipped": skipped, "error": error}


def _write(ws: Workspace, doc: dict[str, Any]) -> None:
    folder = repo_files.safe_folder(ws.root, FOLDER)
    if folder is None:
        raise CodeIthaxError("bad_request", f"{FOLDER.as_posix()} is a link: rules are not saved through it")
    data = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    if _SURROGATE.search(data):  # in an entry that is no rule: kept, written as it was
        data = json.dumps(doc, indent=2) + "\n"
    if len(data.encode()) > MAX_FILE:
        raise CodeIthaxError("bad_request", f"{FILE} would be too large")
    try:
        repo_files.write(folder, NAME, data.encode())
    except OSError as e:
        raise CodeIthaxError("bad_request", f"could not write {FILE}: {e.strerror}") from e


def _editable(ws: Workspace) -> dict[str, Any]:
    doc, error = _read(ws)
    if error is not None:  # never written over: the person may be in the middle of an edit
        raise CodeIthaxError("conflict", f"{error}: correct it first")
    return doc


def add(ws: Workspace, folder: str, kind: str, to: list[str], why: str = "") -> dict[str, Any]:
    rule = _rule({"folder": folder, "kind": kind, "to": to, "why": why})
    if rule is None:
        raise CodeIthaxError(
            "bad_request",
            f"a rule names a folder of the project, and 1 to {MAX_FOLDERS} others it is about: not ones inside the"
            " folder itself, which may always use them",
        )
    known = _known(ws.store.indexed_paths())
    if unknown := [f for f in (rule["folder"], *rule["to"]) if f not in known]:
        raise CodeIthaxError("bad_request", f"no indexed file is in {unknown[0]}")
    doc = _editable(ws)
    entries = doc["rules"]
    if len(entries) >= MAX_RULES:
        raise CodeIthaxError("bad_request", f"{FILE} has {MAX_RULES} rules: delete one first")
    if any(r["id"] == rule["id"] for r in _rules(entries)):
        raise CodeIthaxError("conflict", "there is such a rule already")
    entry = {k: v for k, v in rule.items() if k != "id" and v != ""}
    _write(ws, {**doc, "rules": [*entries, entry]})  # what else the file says stays
    return rule


def delete(ws: Workspace, rid: str) -> None:
    doc = _editable(ws)
    entries = doc["rules"]
    left = [e for e in entries if (_rule(e) or {}).get("id") != rid]
    if len(left) == len(entries):
        raise CodeIthaxError("not_found", f"no rule {rid}")
    _write(ws, {**doc, "rules": left})
