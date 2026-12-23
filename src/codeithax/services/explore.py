"""Explore (NAV-05, ADR-82): a question in plain words to a short reading path through the code.

One read answers "how does X work" for an agent and for a person new to the project:

1. the question's words are matched against names, signatures and docstrings, each word on its own, so a
   sentence finds code (symbol search asks for every word at once);
2. the best matches pass part of their score along call and inheritance edges, so the code that joins them
   is found too, while helpers that everything calls are damped;
3. what is left is put in reading order (callers before what they call) and written within a token
   budget: whole source for the best, an excerpt for the next, one line for the rest.

Nothing is lost by the cut: every symbol keeps its ID, and ``expand`` reads any of them whole, or says where
it had to stop. ``known`` names symbols the reader has already seen, so their code is not sent twice.
Nothing is run or stored.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.store.repo import EdgeRow, Store, SymbolRow, words

MIN_BUDGET, MAX_BUDGET, DEFAULT_BUDGET = 300, 20_000, 2_000
MAX_QUESTION = 2_000  # characters
MAX_WORDS = 16
MAX_IDS = 100  # ids in expand or known
PER_WORD = 300  # matches read per word
SEEDS = 24  # matches that pass score along edges
SHOWN = (6, 24)  # symbols on the reading path, at least and at most; one per 140 tokens of budget
FIXED = 0.7  # the most of the budget that lines, links and further names may take before any code
FILES = 6  # files about the question whose every symbol is considered
MORE = 10  # further symbols named, not shown
CHARS_PER_TOKEN = 3.5  # an estimate: code and paths take more tokens per character than prose
_EDGES = (EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.OVERRIDES, EdgeKind.READS)
_RUNS = {"function", "method"}  # what is read by name and run later; a constant that is read joins no two steps
_CONTAINERS = {"module", "namespace"}
_MINOR = {"variable", "constant", "import", "attribute", "cell", "block"}
# Words of a question that say nothing about the code it asks for.
_STOP = frozenset(
    """a an and any are as at be been but by can could did do does doing for from get gets had has have how i if
    in into is it its just like made make makes me my of on or our please should show so some tell than that
    the their them then there these they this those to us use used uses using want was we were what when
    where which while who why before after will with work works would you your code codebase project repo
    repository explain find each every decide know am don doesn didn isn won ll ve re vs ie eg ok no up
    function functions happen happens implemented implementation defined look
    """.split()  # noqa: SIM905 - a list of 130 quoted words reads worse
)
_ENDINGS = ("ations", "ation", "ingly", "ings", "ing", "ions", "ion", "ies", "ied", "ers", "ors", "er", "or",
            "ed", "es", "ly", "s", "e", "y")  # fmt: skip
_WHOLE = {"embed"}  # its "ed" is no ending
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")

Read = Callable[[str, int, int], "list[str] | None"]  # path, start, end -> its lines, None when unreadable
_Also = dict[str, list[str]]  # a word of the question -> words of the same concept
Changed = Callable[[str], bool]  # path -> whether the file changed since it was indexed


def tokens(text: str) -> int:
    """About how many tokens ``text`` takes (no tokenizer is shipped: models differ)."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def _drops_e(base: str) -> bool:
    """Whether three letters are a verb without its final e (sav, mov, typ), not a whole one (add, fix, key)."""
    return len(base) == 3 and base[1] in "aeiouy" and base[2] not in "aeiouwxy"


def stem(word: str) -> str:
    """The part of an English word its other forms start with: resolved, resolver and resolves all give
    "resolv", logs gives "log", saving gives "save". ``forms`` finds the rest."""
    if len(word) == 5 and word.endswith("xes"):  # boxes, fixes
        return word[:3]
    if len(word) in (5, 6) and word.endswith(("ied", "ies")):  # tried, copies
        return word[:-3] + "y"
    for end in _ENDINGS:
        if word.endswith(end) and len(word) - len(end) >= 4 and not (end == "s" and word[-2] == "s"):
            word = word[: -len(end)]
            if word[-1] == word[-2] and (word[-1] not in "ls" or len(word) > 5):  # runn -> run; call stays
                word = word[:-1]
            return word
    for end in ("ings", "ing", "ers", "er", "ed"):
        base = word.removesuffix(end)
        if base == word or len(base) != 3 or word in _WHOLE:
            continue
        if _drops_e(base):
            return base + "e"
        if end in ("ing", "ings", "ed") and base[-1] not in "aeiou" and set(base) & set("aeiouy"):
            return base  # adding, fixed
    return word[:-1] if len(word) == 4 and word.endswith("s") and word[-2] not in "su" else word


def forms(term: str) -> tuple[list[str], bool]:
    """What to search for a stem, and whether as the start of a word. A short stem starts too many other
    words (log: login, logic), so its own forms are listed instead: every word ``stem`` cuts to it."""
    if len(term) > 4:
        return [term], True
    if len(term) == 4:
        return [term] + [term[:-1] + end for e, end in (("e", "ing"), ("y", "ie")) if term[-1] == e], True
    ends = ("", "s", "ed", "er", "ers", "ing", "ings", *(() if _drops_e(term) else ("e", "es")))
    odd = [term[:-1] + end for end in ("ied", "ies")] if term.endswith("y") else []
    return odd + [term + end for end in ends] + [term + term[-1] + end for end in _ENDINGS], False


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
            if p not in _STOP and len(p) > 1:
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


def said(text: str) -> list[str]:
    """The words of a term or a question that a person wrote. Those of identifiers are split as in ``words``;
    other alphabets are kept, and so are the signs that tell C, C++ and C# apart."""
    out: dict[str, None] = {}
    text = unicodedata.normalize("NFC", text)  # one form for é, however it was typed
    # An accent or a vowel sign (category M) is part of its word.
    kept = "".join(ch if ch.isalnum() or ch in "+#" or unicodedata.category(ch)[0] == "M" else " " for ch in text)
    for tok in re.findall(r"[^\s+#]+(?:[+#]+(?!\S))?", kept):  # signs at the end: C++, not Parcel#send
        out |= dict.fromkeys([tok.lower()] if tok[-1] in "+#" or not tok.isascii() else words(tok).split())
    return list(out)


def word_key(word: str) -> str:
    """A word as concepts are compared: ``stem``, with cookie and cookies as one."""
    return stem(word + "s" if word.endswith("ie") else word)


def _mentioned(question: str, concepts: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], _Also]:
    """The approved concepts (ADR-83) a question names, by their term or another word for it, and for each
    of its words the ones that mean the same in this project. Words that no question is searched for count
    here ("unit of work", "I/O path"), but one alone names nothing: "how does it work"."""
    asked = {word_key(w): stem(w) for w in said(question)}
    common = {word_key(w) for w in _STOP}
    found: list[dict[str, Any]] = []
    also: _Also = {}
    for c in concepts:
        names = [{word_key(w): stem(w) for w in said(t)} for t in (c["term"], *c["aliases"])]
        for name in names:
            if asked.keys() >= name.keys() and (len(name) > 1 or not common.issuperset(name)):
                if c not in found:
                    found.append(c)
                for t in name:
                    more = (n.items() for n in names if n != name)
                    also.setdefault(asked[t], []).extend(
                        w for n in more for k, w in n if k not in common and len(w) > 1
                    )
    return found, also


def _match(store: Store, terms: Sequence[str], tests: bool, also: _Also) -> tuple[dict[str, _Hit], list[str]]:
    """Every symbol that carries a word of the question, or sits in a file about it, scored by how many of
    the words it covers. A word only its class or file has counts for it too, for less."""
    hits: dict[str, _Hit] = {}
    files: dict[str, dict[str, float]] = {}  # path -> word -> how much the file is about it
    missing = []
    for t in terms:
        seen = False
        same = dict.fromkeys(_alike(t), 0.5) | dict.fromkeys(also.get(t, ()), 0.9)  # what a person said counts more
        for word, weight in ((t, 1.0), *same.items()):
            wanted = forms(word)
            for sym, rank, side in store.match_word(*wanted, PER_WORD, side_first=tests):
                hit = hits.setdefault(sym.id, _Hit(sym, side and not tests))
                hit.text[t] = max(hit.text.get(t, 0.0), rank * weight)
                if sym.kind in _CONTAINERS and not hit.side:  # what the file says it is about
                    about = files.setdefault(sym.path, {})
                    about[t] = max(about.get(t, 0.0), rank * weight * 0.6)
                seen = True
            paths, total = store.paths_with(wanted[0], PER_WORD)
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


def _joins(store: Store, kinds: Mapping[str, str], way: str, least: Confidence) -> list[tuple[str, EdgeRow]]:
    """The edges a reader follows from the symbols of ``kinds`` (their kinds by ID): calls, classes built on,
    and functions handed on by name (ADR-87). Of a function both called and handed on, only the call."""
    rows = [
        (sid, e)
        for sid, e in store.edges_of(list(kinds), way, _EDGES, least)
        if e.other_id != sid and (e.kind != "reads" or (e.other_kind if way == "out" else kinds[sid]) in _RUNS)
    ]
    called = {(sid, e.other_id) for sid, e in rows if e.kind == "calls"}
    return [(sid, e) for sid, e in rows if e.kind != "reads" or (sid, e.other_id) not in called]


def _spread(store: Store, hits: dict[str, _Hit], tests: bool) -> None:
    """Pass part of each strong match's score to what it calls, what calls it and what it extends."""
    seeds = sorted((h for h in hits.values() if h.sym.kind not in _CONTAINERS), key=lambda h: (-h.score, h.sym.id))
    seeds = [h for h in seeds[:SEEDS] if h.score > 0]
    kinds = {h.sym.id: h.sym.kind for h in seeds}
    gains: dict[str, dict[str, float]] = {}
    for direction in ("out", "in"):
        rows = _joins(store, kinds, direction, Confidence.MEDIUM)
        fan: dict[str, int] = {}
        for sid, _e in rows:
            fan[sid] = fan.get(sid, 0) + 1
        for sid, e in rows:
            sure = 1.0 if e.confidence == "high" else 0.7
            gain = hits[sid].score * 0.6 * sure / math.sqrt(fan[sid])
            to = gains.setdefault(e.other_id, {})
            to[sid] = max(to.get(sid, 0.0), gain)
    new = {s.id: s for s in store.symbols_by_id([i for i in gains if i not in hits])}
    run = {i for i in gains if (new[i].kind if i in new else hits[i].sym.kind if i in hits else "") in _RUNS}
    used_by = store.used_by_counts(run, reads=True) | store.used_by_counts(gains.keys() - run)
    side = set() if tests else store.side_files({s.path for s in new.values()})
    for sid, by in gains.items():
        if sid not in hits:
            if sid not in new or new[sid].kind in _CONTAINERS or (new[sid].is_test and not tests):
                continue
            hits[sid] = _Hit(new[sid], new[sid].path in side)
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


def first_sentence(docstring: str | None, cap: int = 160) -> str:
    first = " ".join((docstring or "").strip().split("\n\n")[0].split())
    end = re.search(r"[.!?](?=\s|$)", first)
    first = first[: end.end()] if end else first
    return first if len(first) <= cap else first[: cap - 1].rstrip() + "…"


def _signature(sym: SymbolRow, cap: int = 200) -> str:
    text = " ".join((sym.signature or sym.name).split()).replace("( ", "(").replace(", )", ")")
    return text if len(text) <= cap else text[: cap - 1] + "…"


def _excerpt(
    lines: list[str], start: int, terms: Sequence[str], names: set[str], have: Collection[int], cap: int
) -> dict[int, str]:
    """The lines that carry the question's words or use another symbol on the path, by number, in at most
    ``cap`` tokens: those that say most first, then in the file's order. Not those another step has."""
    wanted = [forms(t) for t in terms]
    worth: list[tuple[int, int, str]] = []
    for i, line in enumerate(lines, start):
        found = set(_TOKEN.findall(line))
        said = words(*found).split()
        n = 2 * len(found & names) + sum(any(_is(w, f) for w in said) for f in wanted)
        if n and i not in have:
            worth.append((-n, i, f"{i}: {line.rstrip()}"))
    kept = {}
    for _n, i, text in sorted(worth):
        cost = tokens(text + "\n")
        if cost > cap:
            continue  # one very long line must not keep the others out
        cap -= cost
        kept[i] = text
    return dict(sorted(kept.items()))


def explore(
    store: Store,
    read: Read,
    changed: Changed,
    question: str = "",
    budget: int = DEFAULT_BUDGET,
    expand: Sequence[str] = (),
    known: Sequence[str] = (),
    concepts: Sequence[dict[str, Any]] = (),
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

    glossary, also = _mentioned(question, concepts)
    # Words of a concept that no search for a name finds (Müller, C++) are looked for by its other words.
    terms += [w for w in also if w not in terms and not (w.isascii() and w.isalnum())]
    hits, missing = _match(store, terms, tests, also)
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
    joins = _joins(store, {h.sym.id: h.sym.kind for h in shown}, "out", Confidence.LOW)
    getters = store.getters({e.other_id for _sid, e in joins if e.kind == "reads"})  # they run where they are read
    edges = [
        {
            "src": sid,
            "dst": e.other_id,
            "kind": "passes" if e.kind == "reads" and e.other_id not in getters else e.kind,
            "confidence": e.confidence,
        }
        for sid, e in joins
    ]
    seen = store.symbols_by_id(known)  # a known class: its methods were read with it
    read_already = {
        h.sym.id
        for h in shown
        for k in seen
        if k.path == h.sym.path and k.start_line <= h.sym.start_line and h.sym.end_line <= k.end_line
    }
    old = {(k.path, i) for k in seen for i in range(k.start_line, k.end_line + 1)}
    stale = {path: changed(path) for path in {h.sym.path for h in shown}}
    while True:  # what is always sent must leave room for code: name fewer others, then keep fewer steps
        chosen = {h.sym.id: h for h in shown}
        links = [e for e in edges if e["src"] in chosen and e["dst"] in chosen]
        # Tests, generated files and stubs say how the code is used, so they come after it.
        main = [i for i, h in chosen.items() if not h.side]
        order = _reading_order(main, links) + _reading_order([i for i in chosen if i not in main], links)
        steps = [_step(n, chosen[i], i in read_already, stale[chosen[i].sym.path]) for n, i in enumerate(order, 1)]
        fixed = tokens(_text(steps, links, more, missing, asked, glossary)) if steps else 0
        if fixed <= budget * FIXED:
            break
        if more:
            more.pop()
        elif len(shown) > max(1, len(asked)):
            shown.pop()
        elif len(asked) > 1 and fixed > budget:
            raise CodeIthaxError("bad_request", f"{len(asked)} symbols need a budget over {fixed}: expand fewer")
        else:
            break
    _write(chosen, {s["id"]: s for s in steps}, read, terms, budget - fixed, budget, asked, old)
    text = _text(steps, links, more, missing, asked, glossary)
    return {
        "question": question,
        "words": terms,
        "missing": missing,
        "concepts": [{"term": c["term"], "meaning": c["meaning"]} for c in glossary],
        "budget": budget,
        "tokens": tokens(text),
        "steps": steps,
        "links": links,
        "more": [{"id": h.sym.id, "name": h.sym.name, "kind": h.sym.kind, "path": h.sym.path} for h in more],
        "text": text,
    }


def _step(n: int, h: _Hit, known: bool, stale: bool) -> dict[str, Any]:
    return {
        "step": n, "id": h.sym.id, "name": h.sym.name, "qualname": h.sym.qualname, "kind": h.sym.kind,
        "path": h.sym.path, "lang": h.sym.lang, "start_line": h.sym.start_line, "end_line": h.sym.end_line,
        "signature": _signature(h.sym), "doc": first_sentence(h.sym.docstring),
        "matched": sorted(h.text), "via": h.via or None,
        "known": known, "stale": stale, "detail": "line", "code": None, "inside": None, "cut": None,
    }  # fmt: skip


def _write(
    chosen: dict[str, _Hit], steps: dict[str, dict[str, Any]], read: Read, terms: Sequence[str],
    left: int, budget: int, asked: Collection[str], old: Collection[tuple[str, int]],
) -> None:  # fmt: skip
    """Give each step as much of its code as the budget leaves: those asked for by name first, sharing what
    is left (the shortest first, so the longest gets what they spare), then the best match first. No line is
    sent twice: ``held`` is the step that has each line, by path and line number, and ``old`` are the lines
    the reader has already (sent only when asked for)."""
    names = {h.sym.name for h in chosen.values()}
    wanted = sorted((i for i in chosen if i in asked), key=lambda i: chosen[i].sym.end_line - chosen[i].sym.start_line)
    held: dict[tuple[str, int], dict[str, Any]] = {}
    for n, sid in enumerate([*wanted, *(i for i in chosen if i not in asked)]):
        sym, step = chosen[sid].sym, steps[sid]
        span = range(sym.start_line, sym.end_line + 1)
        have = {i: held[sym.path, i] for i in span if (sym.path, i) in held}
        if step["known"] and sid not in asked:
            continue
        had = {i for i in span if (sym.path, i) in old and i not in have} if sid not in asked else set()
        if have and len(have) + len(had) == len(span):
            step["inside"] = have[min(have)]["step"]
            continue
        if sid not in asked and left <= 20:
            continue
        lines = read(sym.path, sym.start_line, sym.end_line)
        part = lines is None
        if part and sid in asked:  # more than is read at a time: its start then
            lines = read(sym.path, sym.start_line, min(sym.end_line, sym.start_line + 500))
        if lines is None or (step["stale"] and not _still_there(sym, lines)):
            continue  # gone, or the file moved on since it was indexed: these are some other symbol's lines
        lines = [s.rstrip() for s in lines]
        whole = "\n".join(_without(lines, sym.start_line, had))
        others = {s["id"]: s for s in have.values()}.values()
        parts = [s for s in others if _holds(step, s)]
        cost = tokens(whole) + 1
        spare = sum(tokens(s["code"]) + 1 for s in parts)  # what its parts took comes back when it is whole
        cap = left // (len(wanted) - n) if sid in asked else min(left, budget * 2 // 5)  # not all for one function
        if not part and cost <= cap + spare and not any(s["detail"] == "start" for s in others if s not in parts):
            step["detail"], step["code"] = "whole", whole
            left += spare
            for s in parts:
                s["detail"], s["code"], s["cut"], s["inside"] = "line", None, None, step["step"]
            for s in others:
                if s["detail"] == "excerpt":  # of what is around it: without the lines sent here
                    left += tokens(s["code"])
                    kept = [t for t in s["code"].split("\n") if int(t.split(":", 1)[0]) not in span]
                    s["code"] = "\n".join(kept) or None
                    s["detail"] = "excerpt" if kept else "line"
                    left -= tokens(s["code"] or "")
            sent = [i for i in span if i not in had]
        elif sid in asked:
            step["detail"] = "start"
            step["code"], sent = _start(lines, sym.start_line, have, cap - 30)
            step["cut"] = sent[-1] + 1 if sent else sym.start_line
            left -= 29
        else:
            some = min(left, budget * 3 // 20)
            excerpt = _excerpt(lines[1:], sym.start_line + 1, terms, names - {sym.name}, {*have, *had}, some)
            if not excerpt:
                continue
            step["detail"], step["code"], sent = "excerpt", "\n".join(excerpt.values()), list(excerpt)
        left -= tokens(step["code"]) + 1
        for i in sent:
            if step["detail"] == "whole" or i not in have:
                held[sym.path, i] = step
    for step in steps.values():
        if step["inside"]:  # the step that has it in the end: a later one may have taken it over
            places = ((step["path"], i) for i in range(step["start_line"], step["end_line"] + 1))
            step["inside"] = next(held[at]["step"] for at in places if at in held)


def _without(lines: list[str], start: int, had: Collection[int]) -> list[str]:
    """The lines, with one mark in place of each run of those the reader has."""
    out = []
    for i, line in enumerate(lines, start):
        if i not in had:
            out.append(line)
        elif i - 1 not in had:
            out.append(f"[from L{i}: known]")
    return out


def _still_there(sym: SymbolRow, lines: list[str]) -> bool:
    """Whether a changed file still has the symbol at its lines: its name is in the first ones, or where the
    decorators end. A module is its whole file."""
    if sym.kind == "module":
        return True
    if any(sym.name in line for line in lines[:5]):
        return True
    named = re.compile(rf"\b(def|class)\s+{re.escape(sym.name)}\b")
    return bool(lines) and lines[0].lstrip().startswith("@") and any(named.search(line) for line in lines[5:60])


def _holds(outer: dict[str, Any], inner: dict[str, Any]) -> bool:
    return bool(outer["start_line"] <= inner["start_line"] and inner["end_line"] <= outer["end_line"])


def _start(lines: list[str], start: int, have: dict[int, dict[str, Any]], cap: int) -> tuple[str, list[int]]:
    """As many of the first lines as fit in ``cap`` tokens, and their numbers. Lines another step has are
    named, not sent again."""
    kept: list[str] = []
    room = cap * CHARS_PER_TOKEN
    done = []
    for i, line in enumerate(lines, start):
        if i in have:
            line = f"[from L{i}: in step {have[i]['step']}]" if have.get(i - 1) is not have[i] else ""
        if line or i not in have:
            room -= len(line) + 1
            if room < 0:
                break
            kept.append(line)
        done.append(i)
    return "\n".join(kept), done


def _text(
    steps: list[dict[str, Any]], links: list[dict[str, Any]], more: list[_Hit], missing: list[str],
    asked: Collection[str], glossary: list[dict[str, Any]],
) -> str:  # fmt: skip
    """The answer as text for an agent. An ID is ``<lang>:<path>:<name>[#overload]`` (core/ids.py): each
    file's part is written once, as the heading of its steps, and the rest starts the step; links use step
    numbers."""
    number = {s["id"]: s["step"] for s in steps}
    out = [f"{c['term']}: {first_sentence(c['meaning'])}" for c in glossary if c["meaning"]]
    if not steps:
        out.append("Nothing in the index matches. Try other words, or a name from the code.")
    heading = ""
    for s in steps:
        name = s["id"].split(":", 2)[2]  # colons in a path are escaped
        prefix = s["id"].removesuffix(name)
        if prefix != heading:
            heading = prefix
            out.append(f"\n## {prefix}{' (changed since indexed: lines may be off)' if s['stale'] else ''}")
        note = " (known)" if s["known"] else ""
        note += f" (in step {s['inside']})" if s["inside"] else ""
        out.append(f"{s['step']}. {name} {s['kind']} L{s['start_line']}-{s['end_line']}{note}")
        if s["detail"] in ("line", "excerpt") and not s["known"] and not s["inside"]:
            out.append(s["signature"] + (f"  # {s['doc']}" if s["doc"] else ""))
        if s["code"]:
            out.append(s["code"])
        if s["detail"] == "start":
            out.append(f"[cut: L{s['cut']}-{s['end_line']} not sent. Raise budget, or read those lines in the file]")
        elif s["detail"] == "line" and s["id"] in asked and not s["inside"]:
            out.append("[source not read: the file changed, is gone or is too large]")
    if links:
        by: dict[tuple[int, str], list[str]] = {}
        for e in links:
            mark = "?" if e["confidence"] == "low" else ""
            by.setdefault((number[e["src"]], e["kind"]), []).append(f"{number[e['dst']]}{mark}")
        out.append("\nLinks: " + "; ".join(f"{src} {kind} {', '.join(to)}" for (src, kind), to in sorted(by.items())))
    if more:
        out.append("More: " + ", ".join(h.sym.id for h in more))
    if missing:
        out.append("No match for: " + ", ".join(w if len(w) <= 24 else w[:23] + "…" for w in missing))
    return "\n".join(out).strip()
