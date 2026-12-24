"""Response models for the REST API. They document and check the shapes the service layer returns,
so the OpenAPI schema (and the TypeScript client generated from it) names every field."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class WorkspaceOut(BaseModel):
    id: str
    root: str
    name: str
    trusted: bool
    counts: dict[str, int]
    # off: not watched (serve --no-watch); polling: the OS refused more watches, so the folder is
    # scanned every second instead; stopped: watching failed, so saved files are not re-indexed.
    watch: Literal["off", "watching", "polling", "stopped"]


class SubprojectOut(BaseModel):
    root: str  # "." or a top-level folder
    kind: str  # python | node | typescript | cmake | compile_commands | ...
    langs: list[str]


class LanguageFilesOut(BaseModel):
    lang: str
    files: int


class PreciseOut(BaseModel):
    jedi: bool  # the server upgrades Python calls with Jedi after each pass (serve --precise)
    scip_at: str | None  # when the SCIP index now in the index was applied (ADR-70)
    pyright_at: str | None  # when pyright last checked the Python files, while its answers are held (ADR-93)


class WorkspaceDetailOut(WorkspaceOut):
    """GET /ws/{ws}: the list entry plus what the workspace settings page shows (ADR-71)."""

    indexed_at: str | None
    index_bytes: int
    languages: list[LanguageFilesOut]
    subprojects: list[SubprojectOut]
    precise: PreciseOut
    git_branch: str | None


class WorkspaceSettingsOut(BaseModel):
    skip: list[str]  # gitignore-style lines, added after the root .codeithaxignore
    test_run_timeout_s: int
    build_command: list[str] | None  # read only: None = the default (CMake), [] = no build
    build_command_cli: str  # the CLI command that sets it (ADR-36)


class WorkspaceSettingsIn(BaseModel):
    """Only these two can be set over HTTP; a command can't (ADR-30, ADR-36, ADR-71)."""

    model_config = ConfigDict(extra="forbid")
    skip: list[str] | None = None
    test_run_timeout_s: int | None = None


class SymbolOut(BaseModel):
    id: str
    kind: str
    name: str
    qualname: str
    path: str
    lang: str
    start_line: int
    end_line: int
    signature: str | None
    docstring: str | None
    parent_id: str | None
    is_test: bool


class EdgeOut(BaseModel):
    other_id: str
    other_name: str
    other_path: str
    kind: str
    confidence: Literal["high", "medium", "low"]
    resolver: str
    line: int | None
    args: str | None
    other_kind: str
    other_parent: str | None
    disputed: bool  # a precise indexer checked it and did not confirm it; only with include_disputed


class SymbolSearchOut(BaseModel):
    items: list[SymbolOut]
    limit: int
    offset: int
    kind: list[str]
    lang: list[str]


class FileHitOut(BaseModel):
    path: str
    lang: str
    symbol_id: str  # the file's own (module) symbol, which opens it


class FileSearchOut(BaseModel):
    items: list[FileHitOut]


class UnfollowedOut(BaseModel):
    calls_in: int  # unbound calls whose name is this symbol's: some may call it
    calls_out: int  # unbound calls this symbol makes


class DisputedOut(BaseModel):
    calls_in: int  # symbols that call this one only by an edge a precise indexer disputed (IDX-07)
    calls_out: int  # symbols this one calls only by such an edge


class SymbolDetailOut(SymbolOut):
    getter: bool  # a property: it runs where it is read
    children: list[SymbolOut]
    callers: list[EdgeOut]
    callees: list[EdgeOut]
    unfollowed: UnfollowedOut
    disputed: DisputedOut  # counted whether or not the lists include them


class EdgesOut(BaseModel):
    items: list[EdgeOut]


class OutlineItemOut(SymbolOut):
    children: list[OutlineItemOut]


class OutlineOut(BaseModel):
    path: str
    items: list[OutlineItemOut]


class FileStatusItemOut(BaseModel):
    path: str
    lang: str
    status: Literal["fresh", "stale", "failed", "skipped"]
    state: str
    size: int
    mtime_ns: int
    parse_errors: int
    error: str | None
    indexed_at: str


class FileStatusOut(BaseModel):
    counts: dict[str, int]
    items: list[FileStatusItemOut]
    limit: int
    offset: int


class CoverSymbolOut(BaseModel):
    id: str
    name: str


class CoversOut(BaseModel):
    count: int  # indexed code symbols the test is linked to (static, naming or its own coverage)
    first: list[CoverSymbolOut]  # the strongest two links: best confidence, then most link types


class TestFields(BaseModel):
    """What every listing of tests gives about a test."""

    id: str
    symbol_id: str | None
    framework: str
    file: str | None
    line: int | None
    params: dict[str, str]
    state: Literal["discovered", "runnable", "broken"]
    collect_error: str | None
    last_status: Literal["passed", "failed", "skipped", "error"] | None
    last_duration_ms: int | None
    last_message: str | None
    last_run_at: str | None


class TestOut(TestFields):
    """A test in GET /tests, with what it covers (TEST-02) for the Tests table. GET /tests always fills
    ``covers``; it is optional in the schema so a client built before it still type-checks its data."""

    covers: CoversOut | None = None


class TestsOut(BaseModel):
    total: int
    offset: int
    items: list[TestOut]


class TestStatusOut(BaseModel):
    symbols: dict[str, Literal["failing", "passing", "not_run"]]


class LinkedTestOut(TestFields):
    link_confidence: Literal["high", "medium", "low"]
    link_types: list[Literal["static", "naming", "coverage"]]


class LinkedTestsOut(BaseModel):
    items: list[LinkedTestOut]


class CoveredSymbolOut(BaseModel):
    symbol_id: str
    lines: list[int]
    line_ratio: float
    stale: bool  # the symbol's file changed since this was measured: lines may have moved (ADR-34)


class TestCoverageOut(BaseModel):
    test_id: str
    run_id: str | None  # the last coverage run of this test, also when it covered nothing
    measured: bool  # False: never measured (no run_id)
    items: list[CoveredSymbolOut]


class HistoryChangeOut(BaseModel):
    rev: str
    time: str | None  # the commit time, ISO 8601 UTC
    author: str | None
    message: str | None  # the first line
    change: str  # added|modified|renamed|moved|deleted
    symbol_id: str  # the symbol's ID after this commit
    old_symbol_id: str | None  # renamed or moved: its ID before
    lines_added: int
    lines_removed: int


class HistoryOut(BaseModel):
    symbol_id: str
    walked: int  # commits read so far; 0 means the history was never walked
    items: list[HistoryChangeOut]


class HotspotOut(BaseModel):
    symbol_id: str
    kind: str
    path: str
    start_line: int
    lines: int  # its lines in the index now
    changes: int  # commits in the window that changed it, renames and moves included
    churn: int  # lines added and removed by those changes
    last_changed: str | None  # the newest of those commits' time
    score: int  # changes x lines


class HotspotsOut(BaseModel):
    walked: int  # commits read so far; 0 means the history was never walked
    commits: int  # the window: the newest this many walked commits
    total: int
    items: list[HotspotOut]


class GraphChangeOut(BaseModel):
    source: str  # the referring symbol's ID (as it is in to_rev)
    kind: str  # imports|calls|references|reads|writes|inherits
    target: str | None  # the target's ID: defined in the file, or the one indexed symbol of that name
    name: str  # the name the code uses (an import: module.name)
    line: int  # where, in the version that has the edge
    resolved: str | None  # file|import|name; None: the target is known only by its name


class GraphChangesOut(BaseModel):
    from_rev: str
    to_rev: str | None  # None: the working folder
    files: int  # changed files compared (a file an adapter fails on is left out)
    total: int  # edges added and removed
    outside: int  # uses of names nothing in the project has: left out unless asked for
    truncated: bool  # past the limit, or more than 500 changed files
    added: list[GraphChangeOut]
    removed: list[GraphChangeOut]


class UncommittedChangeOut(BaseModel):
    symbol_id: str  # its ID in the working folder (in HEAD, for a deletion)
    path: str
    change: str  # added|modified|renamed|moved|deleted
    old_symbol_id: str | None  # renamed or moved: its ID in HEAD
    lines_added: int
    lines_removed: int


class UncommittedOut(BaseModel):
    head: str | None  # HEAD's commit id; None before the first commit
    files: int  # files with a symbol changed
    total: int
    truncated: bool
    items: list[UncommittedChangeOut]
    elsewhere: list[str]  # changed files whose functions and classes did not: a constant, an import, module code
    elsewhere_total: int  # how many; limit cuts elsewhere as it cuts items
    unread: list[str]  # changed files that could not be parsed, so not compared
    unread_total: int


class SymbolVersionOut(BaseModel):
    rev: str | None  # None: the working folder
    symbol_id: str | None  # the ID it had there; None: not found at that version
    path: str | None
    start_line: int | None
    text: str | None


class SymbolDiffOut(BaseModel):
    symbol_id: str
    old: SymbolVersionOut  # at from_rev
    new: SymbolVersionOut  # at to_rev
    diff: str  # unified diff of the symbol's lines, 3 lines of context
    lines_added: int
    lines_removed: int


class CoverageGapsOut(BaseModel):
    path_prefix: str
    functions: int  # functions and methods of application code under the prefix
    tested: int  # of those, linked to a discovered test
    total: int  # untested: functions - tested
    offset: int
    items: list[SymbolOut]


class TestMapLinkOut(BaseModel):
    test_id: str
    symbol_id: str
    confidence: Literal["high", "medium", "low"]
    types: list[Literal["static", "naming", "coverage"]]


class TestMapOut(BaseModel):
    path_prefix: str
    functions: int  # functions and methods of application code under the prefix
    truncated: bool  # more symbols, or more tests linked to them, than the limit
    symbols: list[SymbolOut]
    tests: list[TestFields]
    links: list[TestMapLinkOut]


class TestCountsOut(BaseModel):
    passed: int
    failed: int
    skipped: int
    error: int
    none: int  # never ran
    broken: int  # files that failed to collect or load (also counted by their last result)
    flaky: int  # passed and failed (or errored) on the same code (ADR-40)
    runnable: int  # state runnable
    discovered: int  # every discovered test, whatever its state


class TestGroupOut(BaseModel):
    key: str  # a framework, a language, or a folder path one level below the prefix, as on /stats: test
    # files directly in the prefix folder are under the prefix itself ("" at the top, also for no file)
    tests: TestCountsOut


class TestRunOut(BaseModel):
    run_id: str
    status: str
    duration_ms: int | None
    message: str | None
    started_at: str
    code_rev: str | None  # the indexed code the run was on; None for runs stored before it was kept


class TestHistoryOut(BaseModel):
    test_id: str
    flaky: bool
    runs: list[TestRunOut]


class TestSummaryOut(BaseModel):
    path_prefix: str
    tests: TestCountsOut
    functions: int  # functions and methods of application code under the prefix
    tested: int  # of those, linked to a discovered test
    function_share: float | None  # tested / functions; None with no functions
    measured_files: int  # application files a coverage run measured, unchanged since
    executable: int  # their statement lines
    reached: int  # of those, held by some test's fresh coverage
    line_share: float | None  # reached / executable; None with nothing measured
    groups: list[TestGroupOut] | None = None  # with group_by


class SnapshotTotalsOut(BaseModel):
    files: int
    code: int
    comment: int
    blank: int


class StatsSnapshotOut(BaseModel):
    rev: str  # the commit
    taken_at: str  # when the index first saw the commit; the commit's own time when counted from history
    app: SnapshotTotalsOut
    tests: SnapshotTotalsOut
    symbols: int
    # Null for a commit counted from the git history, whose tests were never looked at.
    test_counts: TestCountsOut | None
    functions: int | None
    tested: int | None
    function_share: float | None
    line_share: float | None


class StatsTrendOut(BaseModel):
    items: list[StatsSnapshotOut]
    uncounted: bool  # reading the git history would look for commits from before the first index


class CycleOut(BaseModel):
    files: list[str]  # files that import each other in a loop, by path


class CyclesOut(BaseModel):
    count: int  # import cycles (groups of files that reach each other through imports)
    files: int  # files in any cycle
    items: list[CycleOut]  # largest first


class UnusedOut(BaseModel):
    count: int  # functions and methods of application code that nothing in the project uses
    disputed: int  # more of them that only disputed calls reach, so not counted as unused
    items: list[SymbolOut]
    disputed_items: list[SymbolOut]


class UnreadableFileOut(BaseModel):
    path: str
    state: str  # failed (could not be indexed) or indexed (parsed with errors)
    parse_errors: int


class UnreadableOut(BaseModel):
    count: int
    failed: int
    items: list[UnreadableFileOut]


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    folder: str  # a folder or file of the project
    kind: Literal["may_not_use", "may_only_use"]
    to: list[str]  # the folders or files it is about; a folder may always use itself
    why: str = ""


class RuleOut(RuleIn):
    model_config = ConfigDict(extra="ignore")

    id: str


class RuleBreakOut(BaseModel):
    path: str
    to: str  # the file it uses
    kinds: list[str]  # imports | calls | references | reads | writes | inherits
    uses: int  # links from one to the other
    line: int | None  # the first of them in ``path``
    symbol_id: str | None  # what that line is in


class RuleResultOut(RuleOut):
    missing: list[str]  # folders it names that hold no indexed file, renamed ones say
    count: int  # pairs of files that break it
    breaks: list[RuleBreakOut]


class RulesOut(BaseModel):
    count: int  # over all rules
    items: list[RuleResultOut]
    skipped: int  # entries of the file that are no rule this version reads, said twice, or past the first 100
    error: str | None  # why `.codeithax/rules.json` cannot be used


class ProjectHealthOut(BaseModel):
    path_prefix: str
    cycles: CyclesOut
    unused: UnusedOut
    unreadable: UnreadableOut
    notes_needing_review: int
    rules: RulesOut  # which folders may use which (`.codeithax/rules.json`)


class NoteOut(BaseModel):
    id: str
    body: str  # Markdown
    tags: list[str]
    status: str  # open | resolved
    visibility: str  # shared | private
    author: str | None
    author_kind: str  # human | agent
    created_at: str
    updated_at: str
    anchor_symbol: str | None
    anchor_state: str  # attached | moved (found again after a move or rename) | needs_review
    block_path: str | None = None  # a note on an inner block of anchor_symbol, e.g. "if[2]/for[1]" (ADR-49)
    block_lines: list[int] | None = None  # that block's first and last line, as of the last index pass


class NotesSyncOut(BaseModel):
    enabled: bool
    ignored: bool | None = None  # true when git ignores .codeithax/notes, so shared notes reach nobody
    read: int | None = None  # notes updated or added from their files
    written: int | None = None  # files written from notes
    deleted: int | None = None  # notes whose file someone removed
    skipped: int | None = None  # files that are not valid notes, left alone
    missing: int | None = None  # synced notes whose file is gone, kept: only an explicit sync deletes them


class BookmarkOut(BaseModel):
    id: str
    category: str | None
    comment: str | None
    created_at: str
    updated_at: str
    anchor_symbol: str
    anchor_state: str  # attached | moved (found again after a move or rename) | needs_review


class BookmarksOut(BaseModel):
    items: list[BookmarkOut]
    total: int
    categories: list[str]  # every category in use, sorted


class BlockParamOut(BaseModel):
    name: str  # as written; a destructured one is its pattern, an unnamed C++ one "argument 2"
    kind: Literal["positional", "positional_only", "keyword", "rest", "keywords"]
    type: str | None
    default: str | None  # as written in the code
    required: bool


class BlockParamsOut(BaseModel):
    # None: they could not be read for sure, so ask for the whole list.
    params: list[BlockParamOut] | None
    init: list[BlockParamOut] | None  # for the instance a method is called on; empty when none is made


class BlockCaseOut(BaseModel):
    id: str
    symbol_id: str
    name: str
    inputs: dict[str, Any]  # args, kwargs, init_args, init_kwargs: each optional
    created_at: str


class BlockCasesOut(BaseModel):
    items: list[BlockCaseOut]


class BlockExportOut(BaseModel):
    path: str  # relative to the workspace root
    text: str  # the test file: pytest, or the project's Vitest or Jest
    written: bool
    runner: str | None = None  # "vitest" or "jest" for a JavaScript or TypeScript case; None for Python


class ErrorFrameOut(BaseModel):
    idx: int  # 0 is the outermost call; the last frame raised the error
    file: str  # as the trace names it
    line: int
    name: str  # the function the trace names; '' when it does not say
    path: str | None  # the indexed file, relative to the workspace root
    symbol_id: str | None  # the innermost symbol whose lines hold the frame's line
    is_library: bool
    state: str  # mapped | unmapped (a project frame the index cannot place) | library
    edge_from_caller: bool | None  # the frame before calls this symbol in the index; None unless both mapped


class ErrorSummaryOut(BaseModel):
    id: str
    source: str  # paste | mcp | test | block
    lang: str | None
    error_type: str | None
    message: str | None  # secrets redacted (TRACE-11)
    causes: list[str]  # earlier exceptions of a chain, "Type: message"
    path_fingerprint: str | None
    first_seen: str
    last_seen: str
    count: int  # times this path was traced (TRACE-10)
    test_id: str | None = None  # the failing test it was captured from, last time (TRACE-01); None: pasted
    run_id: str | None = None  # that test run's job ID
    test_status: str | None = None  # how that test ended the last time it ran; None: pasted, or test unknown


class ErrorOut(ErrorSummaryOut):
    raw_trace: str  # secrets redacted
    frames: list[ErrorFrameOut]


class SuspectReasonOut(BaseModel):
    signal: str  # coverage | distance | changed | writes | untested
    value: float  # 0 to 1
    weight: float  # what the signal counts for in the score
    detail: str
    tests: list[str] = []  # coverage: failing tests that ran the symbol (at most 10)


class SuspectOut(BaseModel):
    symbol_id: str
    name: str
    kind: str
    path: str
    line: int
    on_path: bool  # a frame of the error maps to it; False for a symbol that writes data read there
    score: float  # the weighted sum of its reasons' values
    reasons: list[SuspectReasonOut]


class SuspectsOut(BaseModel):
    error_id: str
    failing_tests: int  # tests whose last result is failed or error
    weights: dict[str, float]
    items: list[SuspectOut]


class ErrorGraphNodeOut(BaseModel):
    id: str
    name: str
    kind: str
    path: str
    parent: str | None
    role: str  # path | caller | data | test
    step: int | None  # place on the path, 0 where the trace enters the project; None off the path
    line: int | None  # on the path: the frame's line (the call it makes, or where it raised)


class ErrorGraphEdgeOut(BaseModel):
    src: str
    dst: str
    kind: str
    confidence: str | None  # None for a path step the index has no edge for
    resolver: str  # "trace" when only the trace shows the call
    line: int | None
    disputed: bool
    on_path: bool
    indexed: bool  # False: the trace shows this call and the index has no edge for it


class ErrorGraphOut(BaseModel):
    error_id: str
    path: list[str]  # symbol IDs, outermost first; the last raised the error
    gaps: list[int]  # positions in path whose step follows left-out frames (library, unmapped, gone): no edge to it
    nodes: list[ErrorGraphNodeOut]
    edges: list[ErrorGraphEdgeOut]
    truncated: bool  # some path symbol had more than ``around`` callers, data or tests


class TracedErrorOut(ErrorOut):
    repeated: bool  # counted as a repeat of an earlier error with the same path
    suspects: list[SuspectOut]  # the first 5; GET /errors/{id}/suspects for more (TRACE-05)


class ErrorsOut(BaseModel):
    items: list[ErrorSummaryOut]
    total: int


class NodeStyleOut(BaseModel):
    symbol_id: str
    label: str | None
    color: str | None  # #rrggbb
    tooltip: str | None


class NodeStylesOut(BaseModel):
    items: list[NodeStyleOut]
    total: int


class ExplorerView(BaseModel):
    """What the Explorer shows: the open symbol, its zoom and layout, and the filter bar."""

    symbol: str
    zoom: Literal["project", "file", "function"]
    mode: Literal["graph", "code", "split"]
    kinds: list[str]
    min_confidence: Literal["high", "medium", "low"]
    symbols: list[str]
    hide_langs: list[str]
    disputed: bool
    tests: list[str]


class OverviewView(BaseModel):
    """What the Overview shows: the folder, the level, what it marks and the boxes hidden from it."""

    prefix: str
    level: Literal["folder", "file", "cluster"]
    direct: bool  # the folder's own files only, as after opening its box
    min_confidence: Literal["high", "medium", "low"]
    table: bool
    hidden: list[str]
    overlay: Literal["none", "cycles", "unused", "untested"] = "none"  # what the boxes mark (VIEW-07)


class ExplorerViewIn(ExplorerView):
    """As sent: a mistyped field is refused. A stored file is read leniently (``ExplorerView``)."""

    model_config = ConfigDict(extra="forbid")


class OverviewViewIn(OverviewView):
    model_config = ConfigDict(extra="forbid")


class ViewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str  # 1 to 80 characters
    screen: Literal["explorer", "overview"]
    state: ExplorerViewIn | OverviewViewIn
    replace: bool = False  # save over a view of this name


class ViewOut(BaseModel):
    id: str  # the file's name without .json
    name: str
    screen: Literal["explorer", "overview"]
    state: ExplorerView | OverviewView


class ViewsOut(BaseModel):
    items: list[ViewOut]
    skipped: int  # files in the folder that are not shown: no view this version reads, or past the 500 it lists


class SymbolBlockOut(BaseModel):
    path: str  # e.g. "if[2]/for[1]"; the note's symbol_id is the symbol's ID, "/", then this
    kind: str  # if | for | while | do | try | with | match | switch
    start_line: int
    end_line: int


class SymbolBlocksOut(BaseModel):
    symbol_id: str
    items: list[SymbolBlockOut]


class NotesOut(BaseModel):
    items: list[NoteOut]
    total: int


class UnreachedSymbolOut(BaseModel):
    id: str
    name: str
    start_line: int
    end_line: int
    missing: list[int]  # its statement lines no test reached


class UnreachedFileOut(BaseModel):
    path: str
    executable: int  # statement lines, as the coverage tool counts them
    reached: int
    missing: list[int]
    symbols: list[UnreachedSymbolOut]  # the missing lines under the innermost function or method


class UntestedLinesOut(BaseModel):
    path_prefix: str
    files: int  # measured application files under the prefix, unchanged since
    executable: int
    reached: int
    total: int  # files with lines no test reaches
    offset: int
    items: list[UnreachedFileOut]


class ApprovalOut(BaseModel):
    id: str
    client: str  # who asked: "mcp" for an agent over MCP
    tool: str
    arguments: dict[str, Any]
    state: Literal["pending", "allowed", "denied", "expired"]  # allowed and used once: expired
    created_at: str
    decided_at: str | None
    decided_by: str | None  # "user", or "timeout" when it expired unanswered


class ApprovalsOut(BaseModel):
    items: list[ApprovalOut]


class AgentNoteOut(BaseModel):
    state: Literal["added", "pending"]
    note: NoteOut | None = None  # when added
    approval_id: str | None = None  # when pending: call again with it once the user allows it
    detail: str | None = None


class SummaryOutlineSymbolOut(BaseModel):
    id: str
    name: str
    kind: str
    line: int
    signature: str | None
    parent: str | None  # the class it is in, else None
    doc: str | None  # the docstring's first line


class SummaryFileOut(BaseModel):
    path: str
    lang: str
    code_lines: int
    symbols: list[SummaryOutlineSymbolOut]


class SummaryKeySymbolOut(BaseModel):
    id: str
    name: str
    kind: str
    path: str
    line: int
    signature: str | None
    docstring: str | None
    uses: int  # uses from application code in other files
    tests: Literal["failing", "passing", "not_run", "untested"]


class SummaryPairOut(BaseModel):
    source: str  # a sub-folder or file one level below the summary's folder
    target: str
    links: int


class SummaryFolderLinkOut(BaseModel):
    folder: str
    links: int


class SummaryRelationsOut(BaseModel):
    inside: list[SummaryPairOut]  # between the folder's own parts
    uses: list[SummaryFolderLinkOut]  # folders outside it that its code uses
    used_by: list[SummaryFolderLinkOut]  # folders outside it whose code uses it


class SummaryStatsOut(BaseModel):
    app: LineTotalsOut
    tests: LineTotalsOut
    languages: list[LanguageShareOut]
    groups: list[StatsGroupOut]
    symbol_kinds: dict[str, int]


class StartHereWhy(BaseModel):
    kind: Literal["main", "cli", "route", "imported"]  # a program starts here, or other files import it
    name: str | None  # its first entry point: the command, the route or the function; None for imported
    count: int  # its entry points of that kind, or the files that import it


class StartHereStep(BaseModel):
    label: str  # the link's words in the README
    path: str  # relative to the workspace root
    kind: Literal["file", "folder"]
    symbol_id: str | None  # a file's module symbol, to open it; None for a folder
    why: StartHereWhy | None  # for a step found in the code; None for the README's


class DocPassage(BaseModel):
    path: str  # the document
    line: int  # where it names the symbol
    heading: str  # the section, '' before the first
    text: str  # the paragraph, list item or table row, cut to about 400 characters around the name


class SymbolDocsOut(BaseModel):
    items: list[DocPassage]  # one per section, those whose heading has the name first
    total: int


class StartHereOut(BaseModel):
    path: str  # the folder, '' for the project
    doc_path: str  # its README
    found: bool  # whether that README exists (never read through a link)
    about: str = ""  # its first paragraph of prose without Markdown marks, cut to about 300 characters
    source: Literal["readme", "code"]  # code: the README of the project gives no step (ADR-89)
    steps: list[StartHereStep]  # the indexed files and folders it links to, in the order they first appear
    truncated: bool  # more than 100 such links


class ExploreStepOut(BaseModel):
    step: int  # its place in the reading order, from 1
    id: str
    name: str
    qualname: str
    kind: str
    path: str
    lang: str
    start_line: int
    end_line: int
    signature: str
    doc: str  # its docstring's first sentence, '' when it has none
    matched: list[str]  # the question's words its own name, signature or docstring has
    via: str | None  # the match whose call or subclassing led here, when one did
    known: bool  # named in `known`, or inside one that is: its code is not sent again
    stale: bool  # the file changed since it was indexed, so lines may be off
    # how much of its code `code` holds; "start" is the first lines of one named in `expand` that did not fit
    detail: Literal["whole", "start", "excerpt", "line"]
    code: str | None  # an excerpt's lines start with their line number
    inside: int | None  # the step whose code already has this one's lines
    cut: int | None  # with detail "start", the first line that was not sent


class ExploreLinkOut(BaseModel):
    src: str
    dst: str
    kind: str
    confidence: str


class ExploreMoreOut(BaseModel):
    id: str
    name: str
    kind: str
    path: str


class ExploreConceptOut(BaseModel):
    term: str
    meaning: str


class ConceptHomeOut(BaseModel):
    id: str
    name: str
    kind: str
    path: str


class ConceptOut(BaseModel):
    term: str
    status: Literal["draft", "approved", "hidden"]  # draft: found in the code, not yet decided on
    meaning: str
    drafted_meaning: str  # from the docstring of `home`, '' when it has none
    aliases: list[str]  # other words the user gave for it
    home: ConceptHomeOut | None  # where the thing itself is defined, as far as names tell
    symbols: int  # functions and classes whose name has the word
    files: int


class ConceptsOut(BaseModel):
    items: list[ConceptOut]
    counts: dict[str, int]  # by status, whatever the filters


class ConceptCodeOut(BaseModel):
    id: str
    name: str
    kind: str
    path: str
    doc: str


class ConceptLinkOut(BaseModel):
    term: str
    uses: int  # calls and base classes from this concept's code to that one's
    used_by: int


class ConceptDetailOut(ConceptOut):
    key: str  # the same for every written form of the word: parcel, Parcels
    in_code: bool  # the code has the word itself, so without a decision it is a draft; else it is gone
    code: list[ConceptCodeOut]  # at most 20: its home, then types, then the most used
    related: list[ConceptLinkOut]  # at most 12, most links first


class ExploreOut(BaseModel):
    question: str
    words: list[str]  # what was looked for: names from the question, and the stems of its other words
    concepts: list[ExploreConceptOut]  # approved concepts the question names
    missing: list[str]  # those nothing in the index matches
    budget: int
    tokens: int  # about how many `text` takes
    steps: list[ExploreStepOut]  # in reading order: callers before what they call
    links: list[
        ExploreLinkOut
    ]  # between the steps: calls, inherits, overrides, passes (hands on by name), reads (a property)
    more: list[ExploreMoreOut]  # the next best matches, by name only
    text: str  # the same answer as one text, as agents get it


class SummaryContextOut(BaseModel):
    path: str  # the folder, '' for the project
    kind: Literal["module", "readme"]
    doc_path: str  # where an accepted summary is written
    doc: str | None  # that file as it is now; None when there is none
    doc_is_link: bool  # the doc, or a folder on the way to it, is a link: not read, and accepting is refused
    doc_hash: str | None  # sha256 of the doc as read, for a draft written from this context
    files: list[SummaryFileOut]
    files_total: int
    outline_truncated: bool
    key_symbols: list[SummaryKeySymbolOut]
    relationships: SummaryRelationsOut
    tests: TestSummaryOut
    stats: SummaryStatsOut
    source_hash: str


class SummaryOut(BaseModel):
    id: str
    path: str
    kind: Literal["module", "readme"]
    status: Literal["draft", "accepted", "discarded"]
    author: str | None
    route: str | None  # agent (MCP save_summary); the generation routes come with DOC-07
    doc_path: str
    created_at: str
    decided_at: str | None
    stale: bool  # the code it describes changed since it was saved (DOC-05)
    markdown: str | None = None  # on GET /summaries/{id}
    doc: str | None = None  # on GET /summaries/{id}: the doc as it is now, for the diff
    doc_changed: bool | None = None  # on GET /summaries/{id}: a draft's doc changed since it was saved


class SummaryJobOut(BaseModel):
    job_id: str  # a `summary` job; its result's summary_id names the draft


class ExplainJobOut(BaseModel):
    job_id: str  # an `explain` job; its result's batch names the stored hypotheses


class HypothesisOut(BaseModel):
    id: str
    batch: str | None  # one explanation: the hypotheses one answer gave
    title: str
    text: str
    check: str | None  # how to confirm or rule it out
    symbol_id: str | None  # the suspect it blames, one of those the model was shown
    status: Literal["pending", "confirmed", "ruled_out"]
    author: str | None  # provider:model
    route: str | None
    created_at: str | None
    suggestion: bool  # always true: LLM output, to be labelled as a suggestion (TRACE-06)
    case: dict[str, Any] | None = None  # {symbol_id, inputs}: a block run that tests it (ADR-77)
    check_status: str | None = None  # how the check run that decided `status` ended (returned, raised...)
    check_job_id: str | None = None  # that run's `hypothesis.check` job
    checked_at: str | None = None  # when that check was asked for; an inconclusive run changes none of these


class PromptOut(BaseModel):
    """What to send to the editor's own model, word for word (ADR-97)."""

    system: str
    user: str


class ExplanationPromptOut(PromptOut):
    suspects: list[str]  # the symbols the answer may blame, which it brings back


class SummaryPromptOut(PromptOut):
    path: str
    source_hash: str  # of what the prompt was made from: the answer brings both back
    doc_hash: str | None


class ExplanationOut(BaseModel):
    batch: str
    hypotheses: int


class ErrorContextOut(BaseModel):
    """What an explanation is written from, as the model set by `codeithax llm` gets it (ADR-76)."""

    error_id: str
    type: str | None
    message: str
    causes: list[str]
    lang: str | None
    path: list[dict[str, Any]]  # the frames, outermost first: name, file, line, symbol_id, library
    suspects: list[dict[str, Any]]  # the top five: symbol_id, score, reasons, code, latest_change
    how_to_answer: str


class AgentExplanationOut(BaseModel):
    state: Literal["saved", "pending"]
    batch: str | None = None  # when saved: this explanation's hypotheses
    hypotheses: int | None = None
    approval_id: str | None = None  # when pending: call again with it once the user allows it
    detail: str | None = None


class CheckJobOut(BaseModel):
    job_id: str  # a `hypothesis.check` job; its result's verdict is confirmed, ruled_out or inconclusive


class HypothesesOut(BaseModel):
    error_id: str
    items: list[HypothesisOut]


class SuggestCallsJobOut(BaseModel):
    job_id: str  # a `suggest_calls` job; its result's batch names the stored suggestions


class CallSuggestionOut(BaseModel):
    id: str
    batch: str  # one answer of the model
    name: str  # the call as written
    line: int | None
    target: str  # the symbol ID the model picked from the candidates it was shown
    why: str
    author: str | None  # provider:model
    route: str | None
    created_at: str
    suggestion: bool  # always true: LLM output, never an edge (TRACE-09, ADR-78)
    target_exists: bool  # false once the index no longer has the target


class CallSuggestionsOut(BaseModel):
    symbol_id: str
    items: list[CallSuggestionOut]


class LlmOut(BaseModel):
    route: Literal["api_key", "local"] | None  # None: no LLM set up
    model: str | None = None
    provider: Literal["anthropic", "openai"] | None = None
    base_url: str | None = None
    max_tokens: int | None = None
    key_stored: bool | None = None  # api_key: whether the keychain holds the provider's key
    cli: str  # the command that sets it


class SummariesOut(BaseModel):
    items: list[SummaryOut]


class AgentSummaryOut(BaseModel):
    state: Literal["saved", "pending"]
    summary: SummaryOut | None = None  # when saved
    approval_id: str | None = None  # when pending: call again with it once the user allows it
    detail: str | None = None


class AgentRunOut(BaseModel):
    state: Literal["started", "pending"]
    job_id: str | None = None  # when started
    approval_id: str | None = None  # when pending: call again with it once the user allows it
    detail: str | None = None


class JobRetryOut(BaseModel):
    job_id: str  # the new job (or the one of its type already running, which keeps its own attempt)
    retry_of: str  # the failed or cancelled job it starts again


class LinkedSymbolOut(SymbolOut):
    link_confidence: Literal["high", "medium", "low"]
    link_types: list[Literal["static", "naming", "coverage"]]


class TestLinksOut(BaseModel):
    test_id: str
    items: list[LinkedSymbolOut]


class DefinitionOut(BaseModel):
    path: str
    line: int
    column: int
    name: str | None
    match: Literal["reference", "definition", "enclosing", "none"]
    symbol: SymbolOut | None
    kind: str | None = None
    confidence: Literal["high", "medium", "low"] | None = None
    how: str | None = None


class SiteOut(BaseModel):
    user_id: str
    user_name: str
    path: str
    line: int | None
    kind: str
    confidence: Literal["high", "medium", "low"]
    resolver: str
    user_kind: str
    lang: str
    disputed: bool


class ReferencesOut(BaseModel):
    symbol_id: str
    total: int
    limit: int
    offset: int
    items: list[SiteOut]


class CallNodeOut(BaseModel):
    id: str
    name: str
    path: str
    kind: str
    depth: int


class CallEdgeOut(BaseModel):
    src: str
    dst: str
    confidence: Literal["high", "medium", "low"]
    resolver: str
    line: int | None
    disputed: bool


class CallHierarchyOut(BaseModel):
    root: str
    direction: Literal["in", "out"]
    depth: int
    nodes: list[CallNodeOut]
    edges: list[CallEdgeOut]
    truncated: bool
    unfollowed: int  # calls the index could not follow that may belong to this walk
    disputed: int = 0  # disputed calls left out of this walk (IDX-07); 0 once they are followed


class FocusNodeOut(BaseModel):
    id: str
    name: str
    kind: str
    path: str
    parent: str | None  # the symbol it is a member of (class, namespace, function); None at top level
    hop: int


class FocusEdgeOut(BaseModel):
    src: str
    dst: str
    kind: str
    confidence: Literal["high", "medium", "low"]
    resolver: str
    line: int | None
    disputed: bool


class FocusGraphOut(BaseModel):
    root: str
    hops: int
    nodes: list[FocusNodeOut]
    edges: list[FocusEdgeOut]
    truncated: bool


class ModuleNodeOut(BaseModel):
    id: str
    files: int
    symbols: int
    external_out: int
    external_in: int
    aside: bool | None = None  # true, or null: only tests, generated files and files under a fixtures folder
    cluster: str | None = None  # file and folder nodes: the module cluster they are in (ADPT-01)
    name: str | None = None  # cluster nodes: the cluster's name
    folder: str | None = None  # cluster nodes: the deepest folder holding all its files


class ModuleEdgeOut(BaseModel):
    src: str
    dst: str
    kind: str
    count: int
    disputed: int  # how many of count are disputed edges (0 unless include_disputed)


class OverlayMarkOut(BaseModel):
    id: str  # the node
    marked: int  # its files in an import cycle, or its functions and methods with no use or no test
    total: int  # of how many


class OverlayLinkOut(BaseModel):
    src: str
    dst: str


class OverlayCycleOut(BaseModel):
    files: list[str]  # they import each other, directly or through others
    nodes: list[str]  # the graph's nodes that hold one of them


class OverlayOut(BaseModel):
    kind: Literal["cycles", "unused", "untested"]
    marks: list[OverlayMarkOut]  # the nodes that have any file (cycles) or function
    links: list[OverlayLinkOut]  # cycles: the nodes joined by an import that is part of a cycle
    cycles: list[OverlayCycleOut]  # cycles: the groups of files with one in the graph, largest first


class ModuleGraphOut(BaseModel):
    path_prefix: str
    level: Literal["file", "folder", "cluster"]
    nodes: list[ModuleNodeOut]
    edges: list[ModuleEdgeOut]
    truncated: bool
    overlay: OverlayOut | None = None  # what `overlay` marks on the nodes (VIEW-07)


class GraphExportOut(BaseModel):
    format: Literal["json", "graphml", "dot", "mermaid"]
    media_type: str
    filename: str  # a suggested name: the symbol's or folder's, made safe, with the format's extension
    nodes: int
    edges: int
    truncated: bool
    text: str


class ClusterOut(BaseModel):
    id: str
    name: str  # the user's name when renamed, else the computed one
    auto_name: str  # the computed name (ADR-43)
    renamed: bool
    pinned: bool  # pinned clusters keep their files when the clusters are computed again (ADR-47)
    subproject: str  # "" for files in no sub-project
    folder: str
    files: int
    symbols: int
    members: list[str]  # file paths


class EntryDeclOut(BaseModel):
    path: str
    line: int


class EntryOut(BaseModel):
    id: str
    name: str
    path: str
    symbol_kind: str
    line: int
    kind: str  # main|cli|route|test
    framework: str
    detail: str
    declared_at: EntryDeclOut  # where the entry point is declared (a Django urls.py, an Express router)


class EntriesOut(BaseModel):
    entries: list[EntryOut]
    total: int
    by_kind: dict[str, int] = {}  # entry kind -> how many match, for the whole query (not this page)
    limit: int
    offset: int


class FlowStepOut(BaseModel):
    id: str
    name: str
    path: str
    kind: str
    depth: int
    covered: bool


class FlowEdgeOut(BaseModel):
    src: str
    dst: str
    confidence: str
    resolver: str
    line: int | None
    disputed: bool
    observed: bool
    passed: bool  # not a call: src hands dst on by name, to be called later (ADR-87)


class FlowOut(BaseModel):
    entry: EntryOut
    steps: list[FlowStepOut]
    edges: list[FlowEdgeOut]
    confirmed_steps: int
    confirmed: bool


class FlowsOut(BaseModel):
    root: str
    depth: int
    flows: list[FlowOut]
    truncated: bool


class ChangedOut(BaseModel):
    id: str
    name: str
    path: str
    kind: str
    lines: list[int]


class AffectedOut(BaseModel):
    id: str
    name: str
    path: str
    kind: str
    depth: int
    via: str  # the changed symbol it reaches


class ImpactFlowOut(BaseModel):
    entry: EntryOut
    via: str
    depth: int


class ImpactTestOut(BaseModel):
    id: str
    symbol_id: str | None
    framework: str
    file: str | None
    line: int | None
    last_status: str | None
    reason: str  # changed|coverage|static|naming|reachable
    via: str
    stale: bool


class HiddenCallersOut(BaseModel):
    disputed: int  # callers a precise indexer looked at and did not confirm (IDX-07)
    low_confidence: int  # callers below the min_confidence asked for


class ImpactOut(BaseModel):
    changed: list[ChangedOut]
    unindexed: list[str]
    unread: list[str]  # files of a combined (merge) diff, or changed ones that could not be read
    removed: list[str]  # symbols the change removed that a test's coverage ran
    affected: list[AffectedOut]
    flows: list[ImpactFlowOut]
    tests: list[ImpactTestOut]
    truncated: bool
    unfollowed: int  # unbound calls named like a changed or affected symbol: callers this may miss
    hidden: HiddenCallersOut  # callers the index has within depth that this answer left out


class QueryOut(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool


class ClustersOut(BaseModel):
    path_prefix: str
    clusters: list[ClusterOut]


class SourceOut(BaseModel):
    path: str
    lang: str
    start_line: int
    end_line: int
    total_lines: int
    lines: list[str]
    stale: bool


class LineTotalsOut(BaseModel):
    files: int
    code: int
    comment: int
    blank: int


class LanguageShareOut(BaseModel):
    lang: str
    files: int
    code: int
    file_share: float
    code_share: float


class StatsGroupOut(LineTotalsOut):
    key: str
    symbols: int
    languages: dict[str, int]


class LargestFileOut(BaseModel):
    path: str
    lang: str
    code: int


class LargestFunctionOut(BaseModel):
    id: str
    name: str
    qualname: str
    kind: str
    path: str
    start_line: int
    end_line: int
    lines: int


class ProjectStatsOut(BaseModel):
    path_prefix: str
    group_by: Literal["language", "subproject", "folder", "file"]
    include_tests: bool
    include_generated: bool
    app: LineTotalsOut
    tests: LineTotalsOut
    generated_files: int
    languages: list[LanguageShareOut]
    groups: list[StatsGroupOut]
    truncated: bool
    symbol_kinds: dict[str, int]
    largest_files: list[LargestFileOut]
    largest_functions: list[LargestFunctionOut]


class EditorLinksOut(BaseModel):
    path: str
    line: int
    column: int
    links: dict[str, str]
    command: bool


class EditorOpenOut(BaseModel):
    launched: bool
    path: str
    line: int


class EditorCommand(BaseModel):
    command: list[str]
