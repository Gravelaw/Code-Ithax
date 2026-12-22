"""Explore (NAV-05, ADR-82): a question in plain words to a short reading path through the code.

One read answers "how does X work" for an agent and for a person new to the project:

1. the question's words are matched against names, signatures and docstrings, each word on its own, so a
   sentence finds code (symbol search asks for every word at once);
2. the best matches pass part of their score along call and inheritance edges, so the code that joins them
   is found too, while helpers that everything calls are damped;
3. what is left is put in reading order (callers before what they call) and written within a token
   budget: whole source for the best, an excerpt for the next, one line for the rest.

Nothing is lost by the cut: every symbol keeps its ID, and ``expand`` reads any of them whole. ``known``
names symbols the reader has already seen, so their code is not sent twice. Nothing is run or stored.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.store.repo import Store, SymbolRow, words

MIN_BUDGET, MAX_BUDGET, DEFAULT_BUDGET = 300, 20_000, 2_000
MAX_QUESTION = 2_000  # characters
MAX_WORDS = 16
MAX_IDS = 100  # ids in expand or known
PER_WORD = 300  # matches read per word
SEEDS = 24  # matches that pass score along edges
SHOWN = (6, 24)  # symbols on the reading path, at least and at most; one per 140 tokens of budget
FILES = 6  # files about the question whose every symbol is considered
MORE = 10  # further symbols named, not shown
CHARS_PER_TOKEN = 3.5  # an estimate: code and paths take more tokens per character than prose
_EDGES = (EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.OVERRIDES)
_CONTAINERS = {"module", "namespace"}
_MINOR = {"variable", "constant", "import", "attribute", "cell", "block"}
# Words of a question that say nothing about the code it asks for.
_STOP = frozenset(
    """a an and any are as at be been but by can could did do does doing for from get gets had has have how i if in
    into is it its just like made make makes me my of on or our please should show so some tell than that the their
    them then there these they this those to us use used uses using want was we were what when where which while who
    why before after will with work works would you your code codebase project repo repository explain find each
    every decide know function functions happen happens implemented implementation defined look""".split()  # noqa: SIM905 - a list of 110 quoted words reads worse
)
_ENDINGS = ("ations", "ation", "ingly", "ings", "ing", "ions", "ion", "ies", "ied", "ers", "ors", "er", "or",
            "ed", "es", "ly", "s", "e", "y")  # fmt: skip
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")

Read = Callable[[str, int, int], "tuple[list[str], bool] | None"]  # path, start, end -> lines, stale


def tokens(text: str) -> int:
    """About how many tokens ``text`` takes (no tokenizer is shipped: models differ)."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def stem(word: str) -> str:
    """The part of an English word its other forms start with: resolved, resolver and resolves all give
    "resolv", logs gives "log". ``forms`` finds the rest."""
    for end in _ENDINGS:
        if word.endswith(end) and len(word) - len(end) >= 4 and not (end == "s" and word[-2] == "s"):
            word = word[: -len(end)]
            if word[-1] == word[-2] and (word[-1] not in "ls" or len(word) > 5):  # runn -> run; call stays
                word = word[:-1]
            return word
    return word[:-1] if len(word) == 4 and word.endswith("s") and word[-2] not in "su" else word


def forms(term: str) -> tuple[list[str], bool]:
    """What to search for a stem, and whether as the start of a word. A short stem starts too many other
    words (log: login, logic), so its own forms are listed instead."""
    if len(term) > 3:
        return [term], True
    return [term + end for end in ("", "s", "ed", "er", "ing")] + [
        term + term[-1] + e for e in ("ed", "er", "ing")
    ], False


def _is(word: str, wanted: tuple[list[str], bool]) -> bool:
    return any(word.startswith(f) if wanted[1] else word == f for f in wanted[0])


def question_words(question: str) -> list[str]:
    """What to look for: names written as code (``open_workspace``, ``FileWatcher``) whole and in parts, the
    other words by their stem, without the words that every question has."""
    out: dict[str, None] = {}
    for tok in _TOKEN.findall(question):
        parts = words(tok).split()
        if len(parts) > 1:
            out[tok.lower()] = None
        for p in parts:
            if p not in _STOP and len(p) > 2:
                out[stem(p)] = None
    return list(out)[:MAX_WORDS]


# Words that mean much the same in code. A question seldom uses the word the author chose, so each word also
# looks for the others of its row, for less. Our own short list: common verbs and nouns of programs.
_ALIKE = tuple(
    tuple(row.split())
    for row in (
        "remove delete drop clear strip discard purge",
        "hide redact mask remove",
        "secret token password credential key",
        "login auth authenticate signin session",
        "save store persist write record",
        "load read fetch open",
        "show render display draw view",
        "start launch spawn run begin",
        "stop cancel close shutdown abort kill",
        "check verify validate ensure require",
        "error exception failure fault",
        "find search lookup match locate",
        "change edit modify update patch",
        "create make build new add",
        "convert transform parse decode format",
        "compress encode zip",
        "decompress decode unzip",
        "choose pick select decide",
        "rank score sort order",
        "send emit publish dispatch",
        "receive handle listen consume",
        "config setting option preference",
        "rename move",
        "notice detect watch",
        "permission approval policy allow",
    )
)


def _alike(term: str) -> list[str]:
    return list(
        dict.fromkeys(s for row in _ALIKE if term in (row_ := [stem(w) for w in row]) for s in row_ if s != term)
    )


@dataclass
class _Hit:
    sym: SymbolRow
    side: bool = False
    text: dict[str, float] = field(default_factory=dict)  # question word -> how well its own text matches
    near: float = 0.0  # score passed along edges
    via: str = ""  # the match it was reached from
    score: float = 0.0


def _match(store: Store, terms: Sequence[str], tests: bool) -> tuple[dict[str, _Hit], list[str]]:
    """Every symbol that carries a word of the question, or sits in a file about it, scored by how many of
    the words it covers. A word only its class or file has counts for it too, for less."""
    hits: dict[str, _Hit] = {}
    files: dict[str, dict[str, float]] = {}  # path -> word -> how much the file is about it
    missing = []
    for t in terms:
        seen = False
        for word, weight in ((t, 1.0), *((a, 0.5) for a in _alike(t))):
            wanted = forms(word)
            for sym, rank, side in store.match_word(*wanted, PER_WORD):
                hit = hits.setdefault(sym.id, _Hit(sym, side and not tests))
                hit.text[t] = max(hit.text.get(t, 0.0), rank * weight)
                if sym.kind in _CONTAINERS and not hit.side:  # what the file says it is about
                    about = files.setdefault(sym.path, {})
                    about[t] = max(about.get(t, 0.0), rank * weight * 0.6)
                seen = True
            paths, total = store.paths_with(word, PER_WORD)
            paths = [p for p in paths if any(_is(w, wanted) for w in words(p).split())]
            rare = math.log(1 + total / max(1, len(paths))) / math.log(2 + total)
            for p in paths:
                about = files.setdefault(p, {})
                about[t] = max(about.get(t, 0.0), 6.0 * weight * rare)
                seen = True
        if not seen:
            missing.append(t)
    count = max(1, len(terms))
    best = sorted(files, key=lambda p: (-sum(files[p].values()) * len(files[p]), p))[:FILES]
    for p in best:  # a file about the question: its symbols count even when none carries a word of it
        for sym in store.symbols_in_file(p):
            if sym.kind not in _MINOR and not (sym.is_test and not tests):
                hits.setdefault(sym.id, _Hit(sym))
    for hit in hits.values():
        around = dict(files.get(hit.sym.path, {}))
        up, share = hit.sym.parent_id, 0.5
        while up and up in hits:
            for t, rank in hits[up].text.items():
                around[t] = max(around.get(t, 0.0), rank * share)
            up, share = hits[up].sym.parent_id, share * 0.7
        every = {t: max(hit.text.get(t, 0.0), around.get(t, 0.0)) for t in {*around, *hit.text}}
        hit.score = sum(every.values()) * len(every) / count
        if not hit.text:
            hit.score *= 0.5
        if hit.side:
            hit.score *= 0.25
        if hit.sym.kind in _MINOR:
            hit.score *= 0.4
    return hits, missing


def _spread(store: Store, hits: dict[str, _Hit], tests: bool) -> None:
    """Pass part of each strong match's score to what it calls, what calls it and what it extends."""
    seeds = sorted((h for h in hits.values() if h.sym.kind not in _CONTAINERS), key=lambda h: (-h.score, h.sym.id))
    seeds = [h for h in seeds[:SEEDS] if h.score > 0]
    ids = [h.sym.id for h in seeds]
    gains: dict[str, dict[str, float]] = {}
    for direction in ("out", "in"):
        rows = store.edges_of(ids, direction, _EDGES, Confidence.MEDIUM)
        fan: dict[str, int] = {}
        for sid, _e in rows:
            fan[sid] = fan.get(sid, 0) + 1
        for sid, e in rows:
            sure = 1.0 if e.confidence == "high" else 0.7
            gain = hits[sid].score * 0.6 * sure / math.sqrt(fan[sid])
            to = gains.setdefault(e.other_id, {})
            to[sid] = max(to.get(sid, 0.0), gain)
    used_by = store.used_by_counts(gains)
    new = {s.id: s for s in store.symbols_by_id([i for i in gains if i not in hits])}
    for sid, by in gains.items():
        if sid not in hits:
            if sid not in new or new[sid].kind in _CONTAINERS or (new[sid].is_test and not tests):
                continue
            hits[sid] = _Hit(new[sid])
        hit = hits[sid]
        best = max(by.values())
        hit.near = (best + 0.25 * (sum(by.values()) - best)) / math.sqrt(1 + used_by.get(sid, 0) / 4)
        hit.via = max(by, key=lambda k: (by[k], k))
        if hit.side:
            hit.near *= 0.25
        hit.score += hit.near


def _file(symbol_id: str) -> str:
    return symbol_id.split(":", 2)[1]


def _reading_order(ids: list[str], links: list[dict[str, Any]]) -> list[str]:
    """Callers before what they call; else the next one in the same file, so the reader jumps less; else the
    better match (also to break a cycle)."""
    left = list(ids)
    out: list[str] = []
    into = {i: {e["src"] for e in links if e["dst"] == i and e["src"] != i} for i in ids}
    while left:
        free = [i for i in left if not into[i] & set(left)]
        here = [i for i in free if out and _file(i) == _file(out[-1])]
        nxt = (here or free or left)[0]
        left.remove(nxt)
        out.append(nxt)
    return out


def _doc(sym: SymbolRow, cap: int = 160) -> str:
    first = " ".join((sym.docstring or "").strip().split("\n\n")[0].split())
    end = re.search(r"[.!?](?=\s|$)", first)
    first = first[: end.end()] if end else first
    return first if len(first) <= cap else first[: cap - 1].rstrip() + "…"


def _signature(sym: SymbolRow, cap: int = 200) -> str:
    text = " ".join((sym.signature or sym.name).split()).replace("( ", "(").replace(", )", ")")
    return text if len(text) <= cap else text[: cap - 1] + "…"


def _excerpt(lines: list[str], start: int, terms: Sequence[str], names: set[str], cap: int) -> str:
    """The lines that carry the question's words or use another symbol on the path, each with its number, in
    at most ``cap`` tokens: those that say most first, then put back in the file's order."""
    wanted = [forms(t) for t in terms]
    worth: list[tuple[int, int, str]] = []
    for i, line in enumerate(lines):
        found = set(_TOKEN.findall(line))
        have = words(*found).split()
        n = 2 * len(found & names) + sum(any(_is(w, f) for w in have) for f in wanted)
        if n:
            worth.append((-n, i, f"{start + i}: {line.rstrip()}"))
    kept = []
    for _n, i, text in sorted(worth):
        cap -= tokens(text + "\n")
        if cap < 0:
            break
        kept.append((i, text))
    return "\n".join(text for _i, text in sorted(kept))


def explore(
    store: Store,
    read: Read,
    question: str = "",
    budget: int = DEFAULT_BUDGET,
    expand: Sequence[str] = (),
    known: Sequence[str] = (),
) -> dict[str, Any]:
    """The reading path for ``question``, and ``expand``'s symbols whole, in about ``budget`` tokens."""
    if not question.strip() and not expand:
        raise CodeIthaxError("bad_request", "give a question, or symbol ids to expand")
    if len(question) > MAX_QUESTION:
        raise CodeIthaxError("bad_request", f"question over {MAX_QUESTION} characters")
    if len(expand) > MAX_IDS or len(known) > MAX_IDS:
        raise CodeIthaxError("bad_request", f"at most {MAX_IDS} ids in expand or known")
    budget = max(MIN_BUDGET, min(budget, MAX_BUDGET))
    terms = question_words(question)
    tests = any(t in ("test", "tests") for t in terms)
    asked = {s.id: s for s in store.symbols_by_id(expand)}
    if lost := [i for i in expand if i not in asked]:
        raise CodeIthaxError("not_found", f"no symbol {lost[0]}")

    hits, missing = _match(store, terms, tests)
    top = max((h.score for h in hits.values()), default=1.0) or 1.0
    for sid, sym in asked.items():  # asked for by name: always first
        hits.setdefault(sid, _Hit(sym)).score = 2 * top
    _spread(store, hits, tests)
    ranked = sorted(
        (h for h in hits.values() if h.sym.id in asked or (h.score > 0 and h.sym.kind not in _CONTAINERS)),
        key=lambda h: (h.sym.id not in asked, -h.score, h.sym.id),
    )
    names: dict[str, int] = {}
    for h in ranked:  # the same name again is mostly a wrapper of the first (a route, a tool): one is enough
        if h.sym.id not in asked:
            h.score *= 0.6 ** names.get(h.sym.name, 0)
            names[h.sym.name] = names.get(h.sym.name, 0) + 1
    ranked.sort(key=lambda h: (h.sym.id not in asked, -h.score, h.sym.id))
    size = min(max(budget // 140, SHOWN[0]), SHOWN[1])
    shown = ranked[: max(size, len(asked))]
    more = ranked[len(shown) : len(shown) + MORE]
    chosen = {h.sym.id: h for h in shown}
    links = [
        {"src": sid, "dst": e.other_id, "kind": e.kind, "confidence": e.confidence}
        for sid, e in store.edges_of(list(chosen), "out", _EDGES, Confidence.LOW)
        if e.other_id in chosen and e.other_id != sid
    ]
    # Tests, generated files and stubs say how the code is used, so they come after it.
    main = [i for i, h in chosen.items() if not h.side]
    order = _reading_order(main, links) + _reading_order([i for i in chosen if i not in main], links)
    path = _write(chosen, order, links, read, terms, budget, set(asked), set(known))
    text = _text(question, path, links, [h.sym for h in more], missing)
    return {
        "question": question,
        "words": terms,
        "missing": missing,
        "budget": budget,
        "tokens": tokens(text),
        "steps": path,
        "links": links,
        "more": [{"id": h.sym.id, "name": h.sym.name, "kind": h.sym.kind, "path": h.sym.path} for h in more],
        "text": text,
    }


def _write(
    chosen: dict[str, _Hit], order: list[str], links: list[dict[str, Any]], read: Read, terms: Sequence[str],
    budget: int, asked: set[str], known: set[str],
) -> list[dict[str, Any]]:  # fmt: skip
    """The steps in reading order, each with as much of its code as the budget leaves, best match first."""
    steps: dict[str, dict[str, Any]] = {}
    for n, sid in enumerate(order, 1):
        h = chosen[sid]
        steps[sid] = {
            "step": n, "id": sid, "name": h.sym.name, "qualname": h.sym.qualname, "kind": h.sym.kind,
            "path": h.sym.path, "lang": h.sym.lang, "start_line": h.sym.start_line, "end_line": h.sym.end_line,
            "signature": _signature(h.sym), "doc": _doc(h.sym), "matched": sorted(h.text), "via": h.via or None,
            "known": sid in known, "stale": False, "detail": "line", "code": None,
        }  # fmt: skip
    # What is always sent: the header, one line per step, links and the names of further symbols.
    left = budget - tokens(_text("", list(steps.values()), links, [], [])) - 25 * MORE
    names = {h.sym.name for h in chosen.values()}
    for sid, h in chosen.items():
        step = steps[sid]
        if left <= 20 or (sid in known and sid not in asked):
            continue
        got = read(h.sym.path, h.sym.start_line, h.sym.end_line)
        if got is None:
            continue
        lines, step["stale"] = got
        if step["stale"] and not any(h.sym.name in line for line in lines[:5]):
            continue  # the file moved on since it was indexed: these are some other symbol's lines
        whole = "\n".join(s.rstrip() for s in lines)
        # One long function must not take the whole answer, unless it was asked for by name.
        cap = left if sid in asked else min(left, budget * 2 // 5)
        detail, code = "whole", whole
        if tokens(whole) > cap:
            some = cap if sid in asked else min(cap, budget * 3 // 20)
            detail, code = "excerpt", _excerpt(lines[1:], h.sym.start_line + 1, terms, names - {h.sym.name}, some)
        if code:
            step["detail"], step["code"] = detail, code
            left -= tokens(code)
    return list(steps.values())


def _text(
    question: str, steps: list[dict[str, Any]], links: list[dict[str, Any]], more: list[SymbolRow], missing: list[str]
) -> str:
    """The answer as text for an agent: IDs are ``<lang>:<path>:<qualname>``, so each file's part is
    written once, as the heading of its steps, and links use step numbers."""
    number = {s["id"]: s["step"] for s in steps}
    out = [f"# {' '.join(question.split())}"] if question.strip() else []
    if not steps:
        out.append("Nothing in the index matches. Try other words, or a name from the code.")
    heading = ""
    for s in steps:
        prefix = s["id"].removesuffix(s["qualname"])
        if prefix != heading:
            heading = prefix
            out.append(f"\n## {prefix}{' (changed since indexed: lines may be off)' if s['stale'] else ''}")
        note = " (known)" if s["known"] else ""
        out.append(f"{s['step']}. {s['qualname']} {s['kind']} L{s['start_line']}-{s['end_line']}{note}")
        if s["detail"] == "whole":
            out.append(s["code"])
            continue
        if not s["known"]:
            out.append(s["signature"] + (f"  # {s['doc']}" if s["doc"] else ""))
        if s["detail"] == "excerpt":
            out.append(s["code"])
    if links:
        by: dict[tuple[int, str], list[str]] = {}
        for e in links:
            mark = "?" if e["confidence"] == "low" else ""
            by.setdefault((number[e["src"]], e["kind"]), []).append(f"{number[e['dst']]}{mark}")
        out.append("\nLinks: " + "; ".join(f"{src} {kind} {', '.join(to)}" for (src, kind), to in sorted(by.items())))
    if more:
        out.append("More: " + ", ".join(m.id for m in more))
    if missing:
        out.append("No match for: " + ", ".join(missing))
    return "\n".join(out).strip()
