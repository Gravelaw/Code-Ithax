"""Adapter interfaces (Build Plan, Phase 0). Adapters never import from api/, mcp/ or store/."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from codeithax.core.models import FileFacts


@dataclass(frozen=True, slots=True)
class SubProject:
    root: Path
    name: str
    kind: str  # "python", "node", "cmake", ...


@runtime_checkable
class LanguageAdapter(Protocol):
    lang_id: str
    file_globs: tuple[str, ...]

    def detect_projects(self, root: Path) -> list[SubProject]: ...

    def extract(self, path: str, src: bytes) -> FileFacts:
        """Parse one file and return its facts. Must never raise on broken source."""
        ...


@dataclass(slots=True)
class TestCase:
    id: str
    framework: str
    file: str
    line: int | None = None
    name: str = ""
    params: dict[str, str] = field(default_factory=dict)
    error: str | None = None  # set when the test, or its file, failed to collect (state "broken")


@dataclass(slots=True)
class TestResult:
    test_id: str
    status: str  # passed|failed|skipped|error
    duration_ms: int = 0
    message: str | None = None
    stack: str | None = None


@dataclass(slots=True)
class RunOptions:
    timeout_s: float = 300.0
    with_coverage: bool = False
    cancelled: Callable[[], bool] | None = None
    on_test: Callable[[], None] | None = None  # called as each test of a batch coverage run finishes


CoverageData = dict[str, list[int]]


@dataclass(frozen=True, slots=True)
class ObservedCall:
    """A call that ran between two project functions during a test run (ADR-35): each side is a code
    object, named by its file (relative to ``SubProject.root``), first line (where the symbol's span
    starts, decorators included) and name; ``line`` is where the call was made."""

    caller_file: str
    caller_line: int
    caller_name: str
    line: int
    callee_file: str
    callee_line: int
    callee_name: str


@runtime_checkable
class TestAdapter(Protocol):
    framework: str

    def detect(self, project: SubProject) -> bool: ...
    def discover(self, project: SubProject) -> list[TestCase]: ...
    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]:
        """Yield each result as the test finishes (TEST-05); a test that never reported yields ``error``."""
        ...

    def run_with_coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None:
        """The lines one test runs, {file: [lines]} relative to ``project.root``, test files left out
        (TEST-03, ADR-32 amendment); None when there is no coverage that is this test's alone."""
        ...

    def batch_coverage(
        self, project: SubProject, tests: list[TestCase], opts: RunOptions
    ) -> dict[str, CoverageData] | None:
        """Every test's coverage from one run, by test id; None when the framework cannot measure tests
        apart in one run (the caller then asks ``run_with_coverage`` per test)."""
        ...

    # Optional (ADR-35): ``observed_calls(project) -> list[ObservedCall]``, the calls between project
    # functions seen by this adapter's last coverage run; an adapter that cannot see calls has none.
    # Optional (ADR-39): ``executable_lines(project) -> CoverageData``, the lines of each project file
    # that the last coverage run's tool counts as statements (what a test could reach, TEST-07); files
    # it did not measure are left out. An adapter that cannot tell has none.


@dataclass(slots=True)
class PreciseEdge:
    src: str
    dst: str
    kind: str
    line: int | None = None


@runtime_checkable
class PreciseIndexer(Protocol):
    name: str  # "jedi", "scip-python", "clangd", ...
    needs_trust: bool  # True when it runs project code (build steps, env probing)

    def available(self) -> bool: ...
    def index(self, root: Path, files: list[str]) -> list[PreciseEdge]: ...


@runtime_checkable
class EditorOpener(Protocol):
    name: str  # "vscode", "jetbrains", "custom"

    def available(self) -> bool: ...
    def open(self, path: Path, line: int, col: int = 0) -> None: ...
