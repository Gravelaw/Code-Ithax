"""Calls from a web client to the server code that answers them (IDX-10, ADR-90): `api.GET("/users/{id}")` in
JavaScript or TypeScript to the handler of the route `GET /users/{id}`, worked out again from the index as it
is at the end of every index pass, so an incremental index links as a full one does.

An adapter keeps the method and path of a request (``Reference.request``) with ``{}`` for what the code fills in.
A segment the client fills in, or that it writes itself, fits a parameter of the route; a segment the route spells
out must be spelled out by the client too. Of the routes that fit, the one that spells out most wins. When two
handlers are left the request has no link: a wrong step costs a reader more than a missing one. A route that takes
every path (`/{path:path}`, the page of a single-page app) answers what no other route does, which the index cannot
tell while a router's prefix may be unknown, so it has no link either.
"""

from __future__ import annotations

import re
import sqlite3

from codeithax.core.models import UNREAD

# A parameter: FastAPI `{id}`, Flask and Django `<int:id>`, Express `:id`. One of type path takes the rest.
_PARAM = re.compile(r"\{[^{}*]*\}|<[^<>]*>|(?<![\w:}>]):\w+")
_REST = re.compile(r"\{\w+:path\}|<path:\w+>")
_REGEX = set("^$()*+?\\")

Link = tuple[int, int]  # refs.id of the request, symbols.sid of the handler


def _segments(path: str) -> list[str]:
    return path.strip("/").split("/")


def _route(detail: str) -> tuple[frozenset[str], list[str]] | None:
    """An entry point's detail, `GET|POST /users/{id}` or Django's `users/<int:id>/`, as its methods (none:
    any) and segments, ``{}`` for a parameter and ``{*}`` for one that takes the rest. A prefix that was not read
    is a segment, ``UNREAD``, that no request has."""
    head, space, rest = detail.partition(" ")
    methods, path = (frozenset(head.split("|")), rest) if space else (frozenset[str](), detail)
    path = _PARAM.sub("{}", _REST.sub("{*}", path))
    if "WS" in methods or _REGEX & set(path.replace("{*}", "")):
        return None  # a WebSocket is no request, and a pattern is not read
    segments = _segments(path)
    if segments[-1] == "{*}" and not any(map(_spelled, segments)):
        return None  # takes every path
    return methods - {"ALL"}, segments


def _spelled(segment: str) -> str:
    """What a segment of a route spells out: "" for a parameter."""
    return segment.replace("{*}", "").replace("{}", "")


def _written(route: list[str]) -> tuple[int, int]:
    """How much a route spells out: its whole segments, then those it spells out in part (`r-{}.csv`)."""
    return sum("{" not in s for s in route), sum("{" in s and _spelled(s) != "" for s in route)


def _asked(path: str) -> list[list[str]]:
    """The paths a request may ask for. In `/users{}` the code adds to a word: more of it, or a query."""
    whole = _segments(path)
    end = whole[-1].removesuffix("{}")
    return [whole] if end in {"", whole[-1]} else [whole, [*whole[:-1], end]]


def _fits(route: list[str], asked: list[str]) -> bool:
    if route[-1] == "{*}" and len(asked) >= len(route):
        route, asked = route[:-1], asked[: len(route) - 1]
    return len(route) == len(asked) and all(map(_fits_segment, route, asked))


def _fits_segment(route: str, asked: str) -> bool:
    """`users` is only `users`; `{}` is anything, and `report-{}.csv` is `report-7.csv` or `report-{}.csv`."""
    return re.fullmatch(".+".join(map(re.escape, route.split("{}"))), asked) is not None


def _fits_end(routes: list[tuple[int, list[str]]], paths: list[list[str]]) -> bool:
    """Whether a route that spells out a segment fits the end of a request: its own prefix may be missing."""
    ends = [route[1:] if route[0] == UNREAD else route for _, route in routes]
    return any(
        _fits(end, p[start:])  # only one that takes the rest fits more segments than it has
        for end in ends
        if end and _written(end)[0]
        for p in paths
        for start in range(1, len(p) - len(end) + 1)
    )


def wanted_requests(c: sqlite3.Connection) -> set[Link]:
    """Every link from a request to the handler of its route that the index implies now."""
    asked = c.execute(
        "SELECT q.ref_id, q.method, q.path FROM idx.requests q JOIN idx.refs r ON r.id=q.ref_id"
    ).fetchall()
    if not asked:
        return set()
    routes = []
    for sid, detail in c.execute(  # not a test's: it answers that test's own client
        """SELECT COALESCE(ep.sid, r.dst), ep.detail FROM idx.entry_points ep
           JOIN idx.files f ON f.id=ep.file_id AND NOT f.is_test_file
           LEFT JOIN idx.refs r ON r.id=ep.ref_id WHERE ep.kind='route'"""
    ):
        if sid is not None and (route := _route(str(detail))):
            routes.append((int(sid), *route))
    out: set[Link] = set()
    best: dict[tuple[str, str], int | None] = {}
    for ref_id, method, path in asked:
        key = (str(method), str(path))
        if key not in best:
            paths = _asked(key[1])
            answers = [(sid, route) for sid, methods, route in routes if not methods or key[0] in methods or not key[0]]
            fit = [
                (_written(route), sid, route[-1] == "{*}")
                for sid, route in answers
                if any(_fits(route, p) for p in paths)
            ]
            most = max((n for n, _, _ in fit), default=(0, 0))
            handlers = {sid for n, sid, _ in fit if n == most}
            if any(rest for n, _, rest in fit if n == most) and _fits_end(answers, paths):
                handlers = set()  # `/api/{rest:path}` may stand in for a route whose prefix is not known
            best[key] = handlers.pop() if len(handlers) == 1 else None
        if (target := best[key]) is not None:
            out.add((int(ref_id), target))
    return out
