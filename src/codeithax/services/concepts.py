"""Concepts (NAV-06, ADR-83): the project's own words, each with a meaning and the code behind it.

A word many names share ("job", "call tree") is a thing the project is about. ``_best`` picks those words in
the names of its functions, classes, files and folders, and takes the first sentence of the docstring where
the thing itself is defined as its meaning. Nothing of that is stored: it follows the code.

A person decides: they approve a word, correct its meaning, add other words for it, or hide it. Only those
decisions are kept (state.db). ``explore`` uses the approved ones: a question's word finds the code that
uses another word for the same thing, and the answer says what the word means here. Agents read concepts and
cannot approve them.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.services.explore import first_sentence, said, stem, word_key
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import Store, now, words

STATUSES = ("approved", "hidden")
MAX_TERM, MAX_MEANING, MAX_ALIASES = 60, 1_000, 20
DRAFTS = 60  # words drafted, best first
SYMBOLS = 20  # symbols listed for one concept, best first
RELATED = 12  # other concepts listed for one, most links first
CARRIERS = 400  # symbols of one concept whose links are read
_TYPES = {"class", "struct", "interface", "enum", "type_alias"}
# Words of names that say what is done, or how it is written, and not what the project is about.
_COMMON = frozenset(
    stem(w)
    for w in """
    get set add put make build create new init main run start stop open close read write load save find search list
    all any one two first last next prev is has have can do does done did to of in on at by for from with without and
    or not no none true false if else then when as an the a it its this that these those self cls super str int float
    bool bytes dict tuple obj object value values item items key keys name names data info arg args kwarg kwargs param
    params opt opts option options default defaults type types kind kinds id ids idx index num count counts total size
    len length max min sum avg part parts text line lines string char chars path paths file files dir dirs folder base
    root util utils helper helpers common core misc lib src test tests check checks is ok error errors exception fail
    failed out input output result results ret return in up down left right top bottom old current cur tmp temp
    update delete remove drop clear reset apply handle handler process parse format convert encode decode call calls
    use used using show hide print log debug iter each map filter sort sorted merge split join copy clone equal
    eq ne lt gt le ge hash repr enter exit aenter aexit async await sync wrap wrapper inner outer pre post on off
    begin end before after per via raw full empty only same other more most less many few single multi simple fast
    version python js ts json html xml csv url http api app module package class function method func fn var const
    """.split()  # noqa: SIM905 - a list of 270 quoted words reads worse
)


@dataclass
class _Word:
    surface: Counter[str] = field(default_factory=Counter)
    symbols: list[str] = field(default_factory=list)  # ids of what carries it
    files: set[str] = field(default_factory=set)
    home: tuple[int, bool, int, str] = (
        99,
        True,
        0,
        "",
    )  # how well a definition is the thing itself (less is better), its ID
    named: bool = False  # a file or folder has exactly this name


def term_key(term: str) -> str:
    """A term as it is compared: its words' stems, so "Jobs" and "job" are one."""
    return " ".join(word_key(w) for w in said(term))


def _terms(name: str) -> Iterable[tuple[str, str]]:
    """The words of a name and its pairs of neighbours, as (key, as written)."""
    parts = [w for w in words(name).split() if w.isalpha()]
    keys = [word_key(w) for w in parts]
    fine = [len(w) > 2 and k not in _COMMON for w, k in zip(parts, keys, strict=True)]
    for i, ok in enumerate(fine):
        if ok:
            yield keys[i], parts[i]
        if i and len(parts[i - 1]) > 2 and len(parts[i]) > 2 and (ok or fine[i - 1]):
            yield f"{keys[i - 1]} {keys[i]}", f"{parts[i - 1]} {parts[i]}"


def _collect(store: Store) -> dict[str, _Word]:
    found: dict[str, _Word] = {}
    for sid, name, kind, path, documented in store.concept_names():
        if name.startswith("__") and kind == "method":
            continue
        if kind == "module":
            for part in path.rsplit(".", 1)[0].split("/"):
                for key, surface in _terms(part):
                    if key == term_key(part):
                        w = found.setdefault(key, _Word())
                        w.named = True
                        w.surface[surface] += 1
                        w.files.add(path)
            name = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        whole = term_key(name)
        for key, surface in _terms(name):
            w = found.setdefault(key, _Word())
            if kind != "module":
                w.symbols.append(sid)
                w.surface[surface] += 1
            w.files.add(path)
            rank = (0 if kind in _TYPES else 1 if kind == "module" else 2) + (0 if whole == key else 5)
            w.home = min(w.home, (rank + (0 if documented else 3), not documented, len(name), sid))
    return found


def _score(w: _Word) -> float:
    exact = w.home[0] <= 4  # a type or a file is called that
    return math.log2(1 + len(w.symbols)) * math.log2(1 + len(w.files)) * (1 + 0.7 * w.named + 0.9 * exact)


def _best(every: dict[str, _Word], limit: int) -> dict[str, _Word]:
    """The words that say most about the project, best first."""
    found = {k: w for k, w in every.items() if len(w.symbols) >= 3 and len(w.files) >= 2}
    for key in [k for k in found if " " in k]:  # a pair is a thing of its own when its words mostly go together
        a, b = key.split(" ")
        n = len(found[key].symbols)
        rarer = min(len(found[p].symbols) if p in found else 10**9 for p in (a, b))
        if n < 0.4 * rarer:
            del found[key]
        elif n >= 0.8 * rarer:
            for p in (a, b):
                if p in found and n >= 0.8 * len(found[p].symbols):
                    del found[p]
    return dict(sorted(found.items(), key=lambda kv: (-_score(kv[1]), kv[0]))[:limit])


def _decided(store: Store) -> dict[str, dict[str, Any]]:
    """The user's decisions by the key their term has now. ``key`` in one is the key it is stored under, which
    is another one when the rule for keys has changed since."""
    rows = store.concepts()
    out = {c["key"]: c for c in rows if c["key"] == term_key(c["term"])}
    for c in rows:
        out.setdefault(term_key(c["term"]), c)
    return out


def _settle(store: Store) -> dict[str, dict[str, Any]]:
    """``_decided``, with each decision stored under its key of now, so that saving one replaces no other."""
    decided = _decided(store)
    moved = {key: c for key, c in decided.items() if c["key"] != key}
    stay = {c["key"] for c in store.concepts()} - {c["key"] for c in moved.values()}
    moved = {key: c for key, c in moved.items() if key not in stay}
    if moved:
        store.move_concepts({c["key"]: key for key, c in moved.items()})
    return decided | {key: {**c, "key": key} for key, c in moved.items()}


def _stands_for(decided: dict[str, dict[str, Any]]) -> dict[str, str]:
    """The keys of other words for an approved concept, each with that concept's key: it stands for them. A
    word decided on by itself is its own."""
    out: dict[str, str] = {}
    for key, c in decided.items():
        for other in map(term_key, c["aliases"] if c["status"] == "approved" else []):
            if other not in decided:
                out.setdefault(other, key)
    return out


def _joined(a: _Word, b: _Word) -> _Word:
    """Two words for one thing as one word. ``a``'s own home stays, unless ``b``'s is more the thing itself."""
    return _Word(
        surface=a.surface + b.surface,
        symbols=list(dict.fromkeys([*a.symbols, *b.symbols])),
        files=a.files | b.files,
        home=min(a.home, b.home, key=lambda h: h[0]),
        named=a.named or b.named,
    )


@dataclass
class _Glossary:
    entries: dict[str, dict[str, Any]]  # every concept by key
    found: dict[str, _Word]  # the words of the code, those of an approved concept's other words with its own
    stands: dict[str, str]  # see ``_stands_for``
    own: set[str]  # the words the code itself has: a draft again once nothing is decided about them


def _entries(store: Store, asked: str = "") -> _Glossary:
    """Every concept: the user's decisions over the drafts, best drafts first, and the word ``asked`` also
    when it is too rare for a draft. A word an approved concept stands for is that concept, with its code."""
    found, decided = _collect(store), _decided(store)
    drafts, stands, own = _best(found, DRAFTS), _stands_for(decided), set(found)
    for other, key in stands.items():
        if other in found:
            found[key] = _joined(found.get(key, _Word()), found.pop(other))
    keys = [k for k in dict.fromkeys([*drafts, *decided, asked]) if k in found or k in decided]
    homes = {s.id: s for s in store.symbols_by_id([found[k].home[3] for k in keys if k in found and found[k].home[3]])}
    out = {}
    for key in keys:
        w, mine = found.get(key, _Word()), decided.get(key)
        home = homes.get(w.home[3])
        drafted = first_sentence(home.docstring, 300) if home else ""
        out[key] = {
            "term": mine["term"] if mine else w.surface.most_common(1)[0][0],
            "status": mine["status"] if mine else "draft",
            "meaning": mine["meaning"] if mine else drafted,
            "drafted_meaning": drafted,
            "aliases": mine["aliases"] if mine else [],
            "home": {"id": home.id, "name": home.name, "kind": home.kind, "path": home.path} if home else None,
            "symbols": len(w.symbols),
            "files": len(w.files),
        }
    return _Glossary(out, found, stands, own)


def listing(ws: Workspace, query: str = "", status: str = "") -> dict[str, Any]:
    """The concepts: approved ones first, then drafts, each group with those that say most first. Hidden ones
    only when asked for."""
    if status and status not in (*STATUSES, "draft"):
        raise CodeIthaxError("bad_request", f"status must be one of {', '.join((*STATUSES, 'draft'))}")
    items = list(_entries(ws.store).entries.values())
    counts = Counter(c["status"] for c in items)
    find = query.strip().lower()
    items = [
        c
        for c in items
        if (c["status"] == status if status else c["status"] != "hidden")
        and (not find or any(find in t.lower() for t in (c["term"], c["meaning"], *c["aliases"])))
    ]
    items.sort(key=lambda c: c["status"] != "approved")
    return {"items": items, "counts": {s: counts[s] for s in (*STATUSES, "draft")}}


def get(ws: Workspace, term: str) -> dict[str, Any]:
    """One concept with the code behind it, the most used first, and the concepts it works with: how many
    calls and base classes link its code to theirs, each way."""
    return _get(ws.store, term_key(term), term)


def _get(store: Store, key: str, term: str) -> dict[str, Any]:
    words = _entries(store, key)  # a word of the code too rare to be listed is a draft too
    entries, found = words.entries, words.found
    key = words.stands.get(key, key)
    if key not in entries:  # another word for a hidden one
        key = next((k for k, c in entries.items() if key and key in map(term_key, c["aliases"])), key)
    if key not in entries:
        raise CodeIthaxError("not_found", f"no concept {term}")
    entry, w = entries[key], found.get(key, _Word())
    carriers = {s.id: s for s in store.symbols_by_id(w.symbols)}
    used = store.used_by_counts(carriers)
    home = entry["home"]["id"] if entry["home"] else ""
    best = sorted(carriers, key=lambda i: (i != home, carriers[i].kind not in _TYPES, -used.get(i, 0), i))
    others = {k for k, c in entries.items() if k != key and c["status"] != "hidden"}
    links: dict[str, dict[str, int]] = {"out": Counter(), "in": Counter()}
    for way, count in links.items():
        for _sid, e in store.edges_of(best[:CARRIERS], way, (EdgeKind.CALLS, EdgeKind.INHERITS), Confidence.MEDIUM):
            if e.other_id not in carriers:
                for k in {words.stands.get(k, k) for k, _surface in _terms(e.other_name)} & others:
                    count[k] += 1
    related = sorted({*links["out"], *links["in"]}, key=lambda k: (-links["out"][k] - links["in"][k], k))
    return {
        **entry,
        "key": key,
        "in_code": key in words.own,
        "code": [
            {"id": s.id, "name": s.name, "kind": s.kind, "path": s.path, "doc": first_sentence(s.docstring)}
            for s in (carriers[i] for i in best[:SYMBOLS])
        ],
        "related": [
            {"term": entries[k]["term"], "uses": links["out"][k], "used_by": links["in"][k]} for k in related[:RELATED]
        ],
    }


def _drafted(store: Store, keys: Sequence[str]) -> str:
    """The meaning the code gives a word, the first of ``keys``, with the other words it will stand for."""
    found, decided = _collect(store), _decided(store)
    homes = [found[k].home for n, k in enumerate(keys) if k in found and (n == 0 or k not in decided)]
    best = min(homes, key=lambda h: h[0], default=_Word().home)[3]  # as in ``_joined``
    home = store.symbols_by_id([best]) if best else []
    return first_sentence(home[0].docstring, 300) if home else ""


def _short(value: str, name: str, cap: int) -> str:
    text = " ".join(value.split())
    if len(text) > cap:
        raise CodeIthaxError("bad_request", f"{name} has at most {cap} characters")
    return text


def put(
    ws: Workspace,
    term: str,
    status: str = "approved",
    meaning: str | None = None,
    aliases: Collection[str] | None = None,
) -> dict[str, Any]:
    """Keep the user's decision on a word: approve it with this meaning and these other
    words for it, or hide it. None keeps what was written before, or else the drafted meaning. A word the code
    does not have can be added too."""
    if status not in STATUSES:
        raise CodeIthaxError("bad_request", f"status must be one of {', '.join(STATUSES)}")
    shown, key = _short(term, "a term", MAX_TERM), term_key(term)
    if not key:
        raise CodeIthaxError("bad_request", "a term needs a word")
    before = _settle(ws.store).get(key)
    if aliases is None:
        aliases = before["aliases"] if before else []
    if len(aliases) > MAX_ALIASES:
        raise CodeIthaxError("bad_request", f"at most {MAX_ALIASES} other words")
    other = list(dict.fromkeys(a for a in (_short(a, "another word", MAX_TERM) for a in aliases) if term_key(a)))
    if meaning is None and before:
        meaning = before["meaning"]
    elif meaning is None:
        meaning = _drafted(ws.store, [key, *(map(term_key, other) if status == "approved" else [])])
    ws.store.save_concept(
        {
            "key": key,
            "term": shown,
            "status": status,
            "meaning": _short(meaning, "a meaning", MAX_MEANING),
            "aliases": [a for a in other if term_key(a) != key],
            "updated_at": now(),
        }
    )
    return _get(ws.store, key, shown)  # by its key: a stem taken again is another word's (histor, hist)


def forget(ws: Workspace, term: str) -> None:
    """Drop the user's decision: a word of the code is a draft again, an added one is gone."""
    _settle(ws.store)
    if not ws.store.delete_concept(term_key(term)):
        raise CodeIthaxError("not_found", f"nothing was decided about {term}")
