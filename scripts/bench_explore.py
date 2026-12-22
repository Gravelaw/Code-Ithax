"""How well `explore` answers questions in plain words, and what an answer costs in tokens (NAV-05, ADR-82).

    uv run python scripts/bench_explore.py                    # this repository's questions
    uv run python scripts/bench_explore.py --set httpx DIR    # httpx 0.27.2's, from an unpacked source release
    uv run python scripts/bench_explore.py --budget 1000 -v

Each question has the symbols a person who knows the code would point at, picked by reading the code, not
from the tool's answers. Reported per question: how many of them the answer holds, how many with code, and
its tokens. For comparison, the same question as one symbol search, and a stand-in for an agent without an
index: search the source files for the question's words and read the best files whole until each expected
symbol's file was read (at most 5 files). That is a model of grep and read, not a measured agent.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from codeithax.services.core import Services
from codeithax.services.explore import _is, forms, question_words, tokens
from codeithax.store.repo import words

ROOT = Path(__file__).resolve().parents[1]
MAX_FILES = 5
S = "py:src/codeithax/"

QUESTIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "codeithax": {
        "How does the file watcher notice a saved file and re-index it?": (
            S + "index/watcher.py:Watcher._watch", S + "services/core.py:Services._on_files_changed",
            S + "index/indexer.py:index_workspace",
        ),
        "How do we decide if a workspace is trusted before running its tests?": (
            S + "core/trust.py:is_trusted", S + "services/testing.py:_check_trust",
        ),
        "Where are imports resolved to the symbol they name?": (
            S + "index/resolver.py:resolve_imports", S + "index/resolver.py:_target", S + "index/resolver.py:_decide",
        ),
        "How is a background job cancelled?": (
            S + "runner/jobs.py:JobManager.cancel", S + "services/core.py:Services.cancel_job",
        ),
        "What happens to notes when code moves?": (
            S + "services/notes.py:reanchor", S + "services/core.py:Services._reanchor",
        ),
        "How are secrets removed from logs?": (S + "core/logging.py:redact", S + "core/logging.py:_mask"),
        "How does an agent get approval to run tests?": (
            S + "services/approvals.py:gate", S + "services/core.py:Services.agent_run_tests",
            S + "services/approvals.py:decide",
        ),
        "How are suspects for an error ranked?": (S + "services/suspects.py:suspects",),
        "How does the history walker detect a renamed function?": (
            S + "history/walker.py:compare", S + "history/walker.py:_pairs", S + "history/walker.py:walk",
        ),
        "how is the token checked on each API request": (
            S + "api/app.py:create_app.checked", S + "api/app.py:create_app.token_ok",
        ),
    },
    "httpx": {
        "How are redirects followed?": (
            "py:httpx/_client.py:Client._send_handling_redirects",
            "py:httpx/_client.py:BaseClient._build_redirect_request",
        ),
        "How does digest authentication answer a challenge?": (
            "py:httpx/_auth.py:DigestAuth.auth_flow", "py:httpx/_auth.py:DigestAuth._parse_challenge",
            "py:httpx/_auth.py:DigestAuth._build_auth_header",
        ),
        "How is a gzip response decompressed?": (
            "py:httpx/_decoders.py:GZipDecoder", "py:httpx/_models.py:Response._get_content_decoder",
        ),
        "Where do timeouts get set on a request?": (
            "py:httpx/_config.py:Timeout", "py:httpx/_client.py:BaseClient._set_timeout",
        ),
        "How are cookies stored and sent back to the server?": (
            "py:httpx/_models.py:Cookies.extract_cookies", "py:httpx/_models.py:Cookies.set_cookie_header",
        ),
        "How does it pick which proxy to use for a URL?": (
            "py:httpx/_client.py:Client._transport_for_url", "py:httpx/_client.py:BaseClient._get_proxy_map",
        ),
        "What raises an error for a 404 response?": ("py:httpx/_models.py:Response.raise_for_status",),
        "How are SSL certificates verified?": (
            "py:httpx/_config.py:SSLConfig.load_ssl_context_verify", "py:httpx/_config.py:create_ssl_context",
        ),
    },
}  # fmt: skip


def grep_and_read(root: Path, paths: list[str], question: str, files: set[str]) -> tuple[int, int]:
    """Tokens read and expected files found, reading files whole, those with most of the words first."""
    terms = question_words(question)
    ranked = []
    for p in paths:
        text = (root / p).read_text(errors="replace")
        have = words(*set(text.split())).split()
        n = sum(any(_is(w, forms(t)) for w in have) for t in terms)
        ranked.append((-n, len(text), p, text))
    read, found = 0, set()
    for _n, _size, p, text in sorted(ranked)[:MAX_FILES]:
        read += tokens(text)
        found |= {p} & files
        if found == files:
            break
    return read, len(found)


def measure(root: Path, name: str, budget: int) -> list[dict[str, Any]]:
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=600)
        store = services.workspaces.get(wid).store
        paths = [f.path for f in store.file_rows() if "test" not in f.path]
        rows = []
        for question, gold in QUESTIONS[name].items():
            if gone := [g for g in gold if store.get_symbol(g) is None]:
                raise SystemExit(f"not in the index any more, fix the question set: {', '.join(gone)}")
            out = services.explore(wid, question, budget)
            steps = {s["id"]: s for s in out["steps"]}
            hits = services.search_symbols(wid, question, limit=20)["items"]
            read, seen = grep_and_read(root, paths, question, {g.split(":")[1] for g in gold})
            rows.append(
                {"question": question, "gold": len(gold), "found": sum(g in steps for g in gold),
                 "code": sum(g in steps and steps[g]["code"] is not None for g in gold), "tokens": out["tokens"],
                 "search": sum(h["id"] in gold for h in hits), "read": read,
                 "files": len({g.split(":")[1] for g in gold}), "files_seen": seen,
                 "missed": [g for g in gold if g not in steps]}
            )  # fmt: skip
        return rows
    finally:
        services.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("root", nargs="?", type=Path, default=ROOT)
    ap.add_argument("--set", choices=sorted(QUESTIONS), default="codeithax")
    ap.add_argument("--budget", type=int, default=2000)
    ap.add_argument("--min-recall", type=float, default=0.0, help="fail below this share of expected symbols")
    ap.add_argument("-v", action="store_true", help="name the symbols missed")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["CODEITHAX_HOME"] = tmp  # never the user's own data folder
        rows = measure(args.root.resolve(), args.set, args.budget)
    for r in rows:
        print(
            f"{r['found']}/{r['gold']} found, {r['code']} with code, {r['tokens']:>5} tokens | "
            f"search {r['search']}/{r['gold']} | read {r['read']:>6} tokens, {r['files_seen']}/{r['files']} files | "
            f"{r['question']}"
        )
        if args.v:
            for m in r["missed"]:
                print(f"      missed {m}")
    gold = sum(r["gold"] for r in rows)
    recall = sum(r["found"] for r in rows) / gold
    print(
        f"explore: {recall:.0%} of {gold} expected symbols ({sum(r['code'] for r in rows) / gold:.0%} with code), "
        f"{sum(r['tokens'] for r in rows) // len(rows)} tokens a question; symbol search: "
        f"{sum(r['search'] for r in rows) / gold:.0%}; grep and read: "
        f"{sum(r['read'] for r in rows) // len(rows)} tokens a question"
    )
    return 0 if recall >= args.min_recall else 1


if __name__ == "__main__":
    sys.exit(main())
