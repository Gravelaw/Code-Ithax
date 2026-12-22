"""Jedi in a worker process (IDX-07, ADR-81): same answers as in the server, a filtered environment, and
the server's own process as the fallback."""

from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from codeithax.precise import jedi_worker
from codeithax.precise.jedi_upgrade import CallSite, JediResolver
from codeithax.precise.jedi_worker import JediProcess, serve

CODE = b"from lib import helper\n\n\ndef go():\n    return helper()\n"
SITES = [CallSite(1, 5, 11, "helper")]
ANSWER = {"targets": [[1, "lib.py", 1, "helper"]], "checked": [1], "elsewhere": [], "logs": []}


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "p"
    root.mkdir()
    (root / "lib.py").write_text("def helper():\n    return 1\n")
    (root / "m.py").write_bytes(CODE)
    return root


def test_the_worker_answers_as_the_server_would_from_its_own_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    started: list[dict[str, Any]] = []
    real = subprocess.Popen

    def spy(args: list[str], **kw: Any) -> subprocess.Popen[str]:
        if "codeithax.precise.jedi_worker" in args:  # not Jedi's own helper, started for the comparison
            started.append({"args": args, **kw})
        return real(args, **kw)

    monkeypatch.setattr(jedi_worker.subprocess, "Popen", spy)
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("PYTHONPATH", str(root))
    worker = JediProcess(root)
    try:
        found, checked, elsewhere = worker.resolve("m.py", CODE, SITES)
        assert (found, checked, elsewhere) == JediResolver(root).resolve("m.py", CODE, SITES)
        assert [(t.path, t.line, t.name) for t in found] == [("lib.py", 1, "helper")] and checked == {1}
        proc = worker._proc
        assert proc is not None and proc.pid != os.getpid() and proc.poll() is None
        assert worker.resolve("m.py", CODE, SITES)[0] == found  # the same worker answers again
        assert len(started) == 1
    finally:
        worker.close()
    assert proc.poll() is not None  # closing ends the worker
    [run] = started
    assert run["args"][:2] == [sys.executable, "-P"] and run["args"][-2:] == ["-m", "codeithax.precise.jedi_worker"]
    assert "GH_TOKEN" not in run["env"] and "PYTHONPATH" not in run["env"]
    assert not Path(run["cwd"]).resolve().is_relative_to(root.resolve())


def test_a_worker_that_cannot_start_leaves_the_check_to_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    missing = str(tmp_path / "no-such-python")  # launching it raises OSError: no worker ever starts
    monkeypatch.setattr(jedi_worker, "command", lambda: [missing, "-m", "codeithax.precise.jedi_worker"])
    worker = JediProcess(root)
    try:
        found, checked, elsewhere = worker.resolve("m.py", CODE, SITES)
        assert [(t.path, t.name) for t in found] == [("lib.py", "helper")] and checked == {1}
        assert worker._proc is None and worker._local is not None
    finally:
        worker.close()


def test_the_worker_loop_reads_and_writes_one_line_each(tmp_path: Path) -> None:
    root = _project(tmp_path)
    import base64

    req = {
        "root": str(root),
        "path": "m.py",
        "data": base64.b64encode(CODE).decode(),
        "sites": [[1, 5, 11, "helper", False]],
    }
    out = io.StringIO()
    serve(io.StringIO(json.dumps(req) + "\n" + json.dumps(req) + "\n"), out)
    lines = out.getvalue().splitlines()
    assert len(lines) == 2 and json.loads(lines[0]) == ANSWER


def test_the_worker_loop_leaves_the_callers_logging_alone(tmp_path: Path) -> None:
    from codeithax.precise.jedi_worker import _Kept

    top = logging.getLogger("codeithax")
    handlers, propagate = list(top.handlers), top.propagate
    req = {"root": str(_project(tmp_path)), "path": "m.py", "data": "", "sites": []}
    serve(io.StringIO(json.dumps(req) + "\n"), io.StringIO())
    assert top.handlers == handlers and top.propagate == propagate  # only the worker's main() takes it over
    kept = _Kept()
    top.addHandler(kept)
    try:
        logging.getLogger("codeithax.precise").warning("kept for the answer")
        out = io.StringIO()
        serve(io.StringIO(json.dumps(req) + "\n"), out, kept)
    finally:
        top.removeHandler(kept)
    assert json.loads(out.getvalue())["logs"] == [[logging.WARNING, "kept for the answer"]] and kept.lines == []


def test_an_upgrade_closes_its_worker_when_cancelled_or_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.index import upgrade
    from codeithax.index.indexer import index_workspace
    from codeithax.store.repo import Store

    root = _project(tmp_path)
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    made: list[JediProcess] = []
    closed: list[JediProcess] = []

    class Spy(JediProcess):
        def __init__(self, r: Path, trusted: bool = False) -> None:
            super().__init__(r, trusted)
            made.append(self)

        def close(self) -> None:
            closed.append(self)
            super().close()

    monkeypatch.setattr(upgrade, "JediProcess", Spy)
    import threading

    lock = threading.Lock()
    assert upgrade.upgrade_calls(root, store, lock, cancelled=lambda: True).cancelled
    monkeypatch.setattr(store, "apply_precise", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk")))
    with pytest.raises(RuntimeError, match="disk"):
        upgrade.upgrade_calls(root, store, lock)
    assert len(made) == 2 and closed == made
    assert all(w._proc is None for w in made)  # each worker was stopped
    store.close()


def test_a_print_in_the_worker_goes_to_stderr_not_into_the_answers(tmp_path: Path) -> None:
    root = _project(tmp_path)
    import base64

    req = {
        "root": str(root),
        "path": "m.py",
        "data": base64.b64encode(CODE).decode(),
        "sites": [[1, 5, 11, "helper", False]],
    }
    script = (
        "import builtins, codeithax.precise.jedi_worker as w\n"
        "real = w.serve\n"
        "def noisy(*args):\n    print('stray')\n    real(*args)\n"
        "w.serve = noisy\nw.main()\n"
    )
    out = subprocess.run(
        [sys.executable, "-P", "-c", script], input=json.dumps(req) + "\n", capture_output=True, text=True, timeout=120
    )
    assert out.stdout.splitlines() == [json.dumps(ANSWER)]
    assert "stray" in out.stderr


def _script_worker(monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    monkeypatch.setattr(jedi_worker, "command", lambda: [sys.executable, "-P", "-c", body])


def test_a_worker_that_stops_on_a_file_is_started_again_and_that_file_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    _script_worker(
        monkeypatch,
        "import io, json, os, sys\nimport codeithax.precise.jedi_worker as w\n"
        "for line in sys.stdin:\n"
        "    if json.loads(line)['path'] == 'bad.py':\n        os._exit(3)\n"
        "    out = io.StringIO()\n    w.serve(io.StringIO(line), out)\n"
        "    sys.stdout.write(out.getvalue())\n    sys.stdout.flush()\n",
    )

    def never(_root: Path) -> None:
        raise AssertionError("the file that stopped the worker must not run in the server")

    monkeypatch.setattr(jedi_worker, "JediResolver", never)
    worker = JediProcess(root)
    try:
        assert worker.resolve("m.py", CODE, SITES)[1] == {1}
        first = worker._proc
        assert worker.resolve("bad.py", CODE, SITES) is None  # skipped
        assert worker.resolve("m.py", CODE, SITES)[1] == {1}  # a new worker answers
        assert worker._proc is not None and worker._proc is not first and worker._local is None
        for _ in range(jedi_worker.MAX_RESTARTS):
            worker.resolve("bad.py", CODE, SITES)
        assert worker.resolve("m.py", CODE, SITES) is None  # stopped too often: the rest is skipped
    finally:
        worker.close()


def test_a_worker_that_stops_on_its_first_file_skips_it_rather_than_checking_it_in_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root = _project(tmp_path)
    _script_worker(monkeypatch, "import os, sys\nsys.stdin.readline()\nos._exit(3)\n")

    def never(_root: Path) -> None:
        raise AssertionError("a worker that started must never hand a file to the server")

    monkeypatch.setattr(jedi_worker, "JediResolver", never)
    worker = JediProcess(root)
    try:
        with caplog.at_level(logging.WARNING, logger=jedi_worker.log.name):
            for _ in range(jedi_worker.MAX_RESTARTS + 1):
                assert worker.resolve("bad.py", CODE, SITES) is None
            assert worker._local is None
            assert "the rest of this check is skipped" in caplog.records[-1].getMessage()
            assert worker.resolve("m.py", CODE, SITES) is None
        assert len(caplog.records) == jedi_worker.MAX_RESTARTS + 1  # one line each, none after the limit
    finally:
        worker.close()


def test_an_untrusted_workspace_on_the_workers_own_path_is_refused_and_logs_reach_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root = _project(tmp_path)
    # A worker whose import path holds the workspace, as after an editable install made while the server ran.
    _script_worker(
        monkeypatch,
        f"import sys\nsys.path.append({str(root)!r})\nimport codeithax.precise.jedi_worker as w\n"
        "real = w.safe_for\n"
        "def noisy(r):\n    w.get_logger('precise').info('hello from the worker')\n    return real(r)\n"
        "w.safe_for = noisy\nw.main()\n",
    )
    caplog.set_level("INFO", logger="codeithax")
    worker = JediProcess(root)
    try:
        assert worker.resolve("m.py", CODE, SITES) is None and worker.refused
        assert worker.resolve("m.py", CODE, SITES) is None  # not asked again
    finally:
        worker.close()
    assert caplog.text.count("hello from the worker") == 1  # the worker answered one request only
    assert "overlaps the workspace" in caplog.text
    trusted = JediProcess(root, trusted=True)
    try:
        assert trusted.resolve("m.py", CODE, SITES)[1] == {1}
    finally:
        trusted.close()
