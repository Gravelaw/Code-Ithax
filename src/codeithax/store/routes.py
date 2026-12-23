"""Calls from a web client to the server code that answers them (IDX-08, ADR-90): `api.GET("/users/{id}")` in
JavaScript or TypeScript to the handler of the route `GET /users/{id}`, worked out again from the index as it
is at the end of every index pass, so an incremental index links as a full one does.

An adapter keeps the method and path of a request (``Reference.request``) with ``{}`` for what the code fills in.
A segment the client fills in, or that it writes itself, fits a parameter of the route; a segment the route spells
out must be spelled out by the client too. Of the routes that fit, the one that spells out most wins. When two
handlers are left the request has no link: a wrong step costs a reader more than a missing one.
"""

from __future__ import annotations

import re
import sqlite3

# A parameter: FastAPI `{id}`, Flask and Django `<int:id>`, Express `:id`. One of type path takes the rest.
_PARAM = re.compile(r"\{[^{}*]*\}|<[^<>]*>|(?<![\w:]):\w+")
_REST = re.compile(r"\{\w+:path\}|<path:\w+>")
_REGEX = set("^$()*+?\\")

Link = tuple[int, int]  # refs.id of the request, symbols.sid of the handler


def _segments(path: str) -> list[str]:
    return path.strip("/").split("/")


def _route(detail: str) -> tuple[frozenset[str], list[str]] | None:
    """An entry point's detail, `GET|POST /users/{id}` or Django's `users/<int:id>/`, as its methods (none:
    any) and segments, ``{}`` for a parameter and ``{*}`` for one that takes the rest."""
    head, space, rest = detail.partition(" ")
    methods, path = (frozenset(head.split("|")), rest) if space else (frozenset[str](), detail)
    path = _PARAM.sub("{}", _REST.sub("{*}", path))
    if "WS" in methods or _REGEX & set(path.replace("{*}", "")):
        return None  # a WebSocket is no request, and a pattern is not read
    return methods - {"ALL"}, _segments(path)


def _fits(route: list[str], asked: list[str]) -> bool:
    if route[-1] == "{*}" and len(asked) >= len(route):
        route, asked = route[:-1], asked[: len(route) - 1]
    return len(route) == len(asked) and all(map(_fits_segment, route, asked))


def _fits_segment(route: str, asked: str) -> bool:
    """`users` is only `users`; `{}` is anything, and `report-{}.csv` is `report-7.csv` or `report-{}.csv`."""
    return re.fullmatch(".+".join(map(re.escape, route.split("{}"))), asked) is not None


def wanted_requests(c: sqlite3.Connection) -> set[Link]:
    """Every link from a request to the handler of its route that the index implies now."""
    asked = c.execute(
        """SELECT q.ref_id, q.method, q.path, f.is_test_file FROM idx.requests q
           JOIN idx.refs r ON r.id=q.ref_id JOIN idx.files f ON f.id=r.file_id"""
    ).fetchall()
    if not asked:
        return set()
    routes = []
    for sid, detail, test in c.execute(
        """SELECT COALESCE(ep.sid, r.dst), ep.detail, f.is_test_file FROM idx.entry_points ep
           JOIN idx.files f ON f.id=ep.file_id LEFT JOIN idx.refs r ON r.id=ep.ref_id WHERE ep.kind='route'"""
    ):
        if sid is not None and (route := _route(str(detail))):
            routes.append((int(sid), *route, bool(test)))
    out: set[Link] = set()
    best: dict[tuple[str, str, bool], int | None] = {}
    for ref_id, method, path, test in asked:
        key = (str(method), str(path), bool(test))
        if key not in best:
            segments = _segments(key[1])
            # A route that a test declares answers that test, never the application.
            fit = [
                (sum("{" not in s for s in route), sid)
                for sid, methods, route, of_test in routes
                if (not methods or key[0] in methods or not key[0]) and (test or not of_test) and _fits(route, segments)
            ]
            most = max((n for n, _ in fit), default=0)
            handlers = {sid for n, sid in fit if n == most}
            best[key] = handlers.pop() if len(handlers) == 1 else None
        if (target := best[key]) is not None:
            out.add((int(ref_id), target))
    return out
