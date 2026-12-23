"""JavaScript and TypeScript tests of projects below the workspace folder (``web/``, ``packages/*``; TEST-01,
ADR-88): one framework run in several folders as if it were one, with its test ids and files named from the
workspace folder.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from codeithax.core.trust import is_trusted
from codeithax.index.ignore import IgnoreRules
from codeithax.lang.base import CoverageData, RunOptions, SubProject, TestCase, TestResult
from codeithax.tests_sub.js.adapters import JsAdapter

MAX_FOLDERS = 200  # projects looked at below the workspace folder
MAX_DEPTH = 6  # folders down from the workspace folder
MANIFEST = "package.json"


def node_folders(root: Path) -> list[str]:
    """The folders below the workspace folder with a ``package.json``, outer ones first: not in a folder the
    index leaves out, in sample projects under ``fixtures`` (as Flows ranks them), or in a folder that is
    not trusted itself (ADR-18)."""
    rules, found = IgnoreRules(root), list[str]()
    level = [""]  # one level of folders at a time, so the limit keeps the outer ones
    for _ in range(MAX_DEPTH):
        below: list[str] = []
        for base in level:
            try:
                inside = sorted(e.name for e in os.scandir(root / base) if e.is_dir(follow_symlinks=False))
            except OSError:  # a folder that cannot be read has no project to run
                continue
            below += [base + d + "/" for d in inside if d != "fixtures" and not rules.match(base + d, is_dir=True)]
        level = []
        for base in below:
            if (root / base / MANIFEST).is_file():
                if not is_trusted(root / base):
                    continue
                found.append(base.rstrip("/"))
                if len(found) >= MAX_FOLDERS:
                    return found
            level.append(base)
    return found


@dataclass(slots=True)
class _Place:
    prefix: str  # "" for the workspace folder, else "web/packages/app/"
    adapter: JsAdapter
    project: SubProject


class NodeProjects:
    """One JavaScript framework in every project of the workspace that uses it.

    The workspace folder is asked first; when it uses the framework, its own configuration says which tests the
    project has, so nothing below it is asked. The same goes for each folder below. A folder whose packages are
    not installed is not run: ``not_installed`` names it."""

    def __init__(self, make: Callable[[Path], JsAdapter], root: Path, folders: Iterable[str]) -> None:
        first = _Place("", make(root), SubProject(root, ".", "node"))
        self.framework = first.adapter.framework
        self.not_installed: list[str] = []
        self._unmeasured: dict[str, str] = {}  # folder -> why its tests' coverage cannot be measured
        self._places: list[_Place] = [first] if first.adapter.detect(first.project) else []
        for folder in folders:
            if any(f"{folder}/".startswith(p.prefix) for p in self._places):
                continue
            place = _Place(f"{folder}/", make(root), SubProject(root / folder, folder, "node"))
            if not place.adapter.detect(place.project):
                continue
            if place.adapter.installed(place.project):
                self._places.append(place)
            else:
                self.not_installed.append(folder)

    def detect(self, project: SubProject) -> bool:
        return bool(self._places)

    def _mine(self, place: _Place, cases: Iterable[TestCase]) -> list[TestCase]:
        """The cases of one place, named as its own runner names them. The stand-in for a project whose tests
        could not be listed is none of its tests."""
        n = len(place.prefix)
        return [
            replace(c, id=c.id[n:], file=c.file[n:])
            for c in cases
            if c.id.startswith(place.prefix) and c.id != place.prefix + MANIFEST
        ]

    def _each(self, opts: RunOptions | None) -> Iterator[_Place]:
        for place in self._places:
            if opts is not None and opts.cancelled is not None and opts.cancelled():
                return
            yield place

    def left_out(self, test_id: str) -> str | None:
        """The folder a test is in, when its packages are not installed (any more). A project inside that
        folder whose own packages are installed has its own tests."""
        if any(test_id.startswith(p.prefix) for p in self._places):
            return None
        if test_id in {f"{f}/{MANIFEST}" for f in self.not_installed}:
            return None  # says that the project could not list its tests: it is none of them
        return next((f for f in self.not_installed if test_id.startswith(f + "/")), None)

    def _failed(self, errors: dict[str, str]) -> RuntimeError:
        return RuntimeError("; ".join(f"{p}: {why}" if p else why for p, why in errors.items()))

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[TestCase]:
        """Every place's tests. One place that cannot list its tests is a broken test at its package.json, so
        the others are still found; when none can, the discovery fails, and the earlier tests are kept."""
        found: list[TestCase] = []
        errors: dict[str, str] = {}
        for place in self._each(opts):
            try:
                cases = place.adapter.discover(place.project, opts)
            except (RuntimeError, OSError) as e:
                errors[place.prefix.rstrip("/")] = str(e)
                continue
            found += [replace(c, id=place.prefix + c.id, file=place.prefix + c.file) for c in cases]
        if errors and len(errors) == len(self._places):
            raise self._failed(errors)
        for folder, why in errors.items():
            at = f"{folder}/{MANIFEST}" if folder else MANIFEST
            found.append(TestCase(at, self.framework, at, name=at, error=why[-2000:]))
        return found

    def remember(self, project: SubProject, cases: list[TestCase]) -> None:
        for place in self._places:
            place.adapter.remember(place.project, self._mine(place, cases))

    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]:
        """The given tests, or all: each place runs its own, one after the other. A place that cannot run fails
        the run once the others have run."""
        errors: dict[str, str] = {}
        for t in tests:
            if not any(self._mine(p, [t]) for p in self._places):
                folder = self.left_out(t.id)
                gone = f"the packages of {folder} are not installed"
                why = gone if folder else f"no project runs {self.framework} for this test now"
                yield TestResult(t.id, "error", 0, f"No result: {why}.")
        for place in self._each(opts):
            mine = self._mine(place, tests)
            if tests and not mine:
                continue
            try:
                for r in place.adapter.run(place.project, mine, opts):
                    yield replace(r, test_id=place.prefix + r.test_id)
            except (RuntimeError, OSError) as e:
                errors[place.prefix.rstrip("/")] = str(e)
        if errors:
            raise self._failed(errors)

    def run_with_coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None:
        """One test's coverage from its own project. A project that cannot measure is not asked again, and
        the others go on: ``coverage_failure`` says why once they are done."""
        for place in self._places:
            folder = place.prefix.rstrip("/")
            for mine in self._mine(place, [test]) if folder not in self._unmeasured else ():
                try:
                    got = place.adapter.run_with_coverage(place.project, mine, opts)
                except (RuntimeError, OSError) as e:
                    self._unmeasured[folder] = str(e)
                    return None
                return None if got is None else {place.prefix + f: lines for f, lines in got.items()}
        return None

    def coverage_failure(self, chosen: Iterable[TestCase]) -> str | None:
        """Why some projects' coverage is missing: those that could not measure, and those of the chosen tests
        whose packages are not installed (measuring every test leaves such a project out, as a run does)."""
        absent = {f: "its packages are not installed" for t in chosen if (f := self.left_out(t.id))}
        errors = self._unmeasured | absent
        return str(self._failed(errors)) if errors else None

    def batch_coverage(
        self, project: SubProject, tests: list[TestCase], opts: RunOptions
    ) -> dict[str, CoverageData] | None:
        return None  # one process per test, as each place's adapter

    def executable_lines(self, project: SubProject) -> CoverageData:
        return {
            place.prefix + f: lines
            for place in self._places
            for f, lines in place.adapter.executable_lines(place.project).items()
        }
