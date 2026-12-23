<!-- Written by scripts/gen_reference.py from the code; do not edit by hand. -->

# MCP tools

The tools an agent sees over `codeithax mcp` (stdio) or the server's MCP endpoint. A `workspace` is a
workspace id or a project folder; with one workspace open it can be left out. Tools that run project
code or write follow the folder's agent policy (`codeithax policy`).

## `add_note`

Add a note (Markdown body, optional tags) on a symbol, or on one of its inner blocks (symbol ID then a block path such as /if[2]/for[1]). Notes are the user's data, so this follows the workspace's agent policy: by default the user must allow each note in Code-Ithax. Then the answer is state 'pending' with an approval_id: tell the user, and once they allow it call add_note again with the same arguments and that approval_id. 'added' gives the note.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `body` | yes |  |
| `tags` |  |  |
| `approval_id` |  |  |

## `concepts`

The project's own words: what each means here and where its code is. With no term, the list, one line each: meanings the user approved first, then drafts taken from docstrings (marked draft; treat them as a hint). With a term, its code by symbol ID and the concepts it works with.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `term` |  |  |
| `query` |  |  |

## `coverage_gaps`

Coverage gaps: functions and methods of application code under path_prefix (a folder or file; empty for all) that no discovered test is linked to, by path and line, with how many functions there are and how many are tested. Page with offset.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path_prefix` |  |  |
| `limit` |  |  |
| `offset` |  |  |

## `diff_symbol`

A symbol's code at two versions and the line diff between them: from_rev and to_rev are HEAD, HEAD~N or a commit id; leave to_rev out for the working folder (uncommitted edits). The symbol is found by its ID, then by the IDs its history says it had (renames, moves); a version where it is not found has symbol_id null. old_ids adds IDs to look for too, such as uncommitted_changes' old_symbol_id for a rename or move not yet committed. Reads git and the files only.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `from_rev` |  |  |
| `to_rev` |  |  |
| `old_ids` |  |  |

## `error_graph`

The path of a traced error (its id from trace_error) on the code graph: 'path' lists its symbols from where the trace enters the project to the one that raised it. Path edges have on_path true; indexed false marks a call only the trace shows. 'gaps' lists the positions in path whose step follows left-out frames (library, unmapped, or no longer indexed): no edge joins it to the step before, and one symbol may appear twice in a row. Beside each path symbol come up to 'around' (0 to 20) nodes of each role: caller (calls it, off the path), data (variables it reads or writes) and test (tests or covers it).

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `error_id` | yes |  |
| `around` |  |  |
| `min_confidence` |  |  |
| `include_disputed` |  |  |

## `error_suspects`

The suspects of a traced error (its id from trace_error): the symbols likeliest to have caused it, highest score first. Each has reasons: 'coverage' (Ochiai score of the failing and passing tests that ran it), 'distance' (how near the raising frame), 'changed' (changed since its tests last ran or passed), 'writes' (writes a variable read at the raising line), 'untested'. Suggestions to check, not certain answers.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `error_id` | yes |  |
| `limit` |  |  |

## `explore`

Start here. Ask how something works, or where it is, in plain words ('how are redirects followed?'); names from the code help. One answer in about `budget` tokens (300 to 20000): the symbols that matter in reading order, callers first, the best with source, the rest as an excerpt or one line, and the links between them by step number (? marks a low-confidence one; passes = hands the function on by name). An ID is the `##` heading joined to the name under it. expand=[ids] reads symbols whole; known=[ids] names code you already have, so it is not sent again.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `question` |  |  |
| `budget` |  |  |
| `expand` |  |  |
| `known` |  |  |

## `export_graph`

The focus graph of a symbol (view 'focus', symbol_id, hops, kinds) or the module graph (view 'modules', path_prefix, level, cluster) as a file's text: format 'mermaid' (to show in Markdown), 'dot' (Graphviz), 'graphml' (Gephi, yEd) or 'json'. Returns text, a suggested filename and media_type, node and edge counts, and truncated when the limit cut the graph short.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `view` |  |  |
| `format` |  |  |
| `symbol_id` |  |  |
| `hops` |  |  |
| `kinds` |  |  |
| `path_prefix` |  |  |
| `level` |  |  |
| `cluster` |  |  |
| `min_confidence` |  |  |
| `limit` |  |  |
| `include_disputed` |  |  |

## `file_outline`

Outline of one file: its top-level symbols and their members.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path` | yes |  |

## `file_source`

Lines of an indexed file, e.g. a symbol's start_line to end_line from get_symbol. start and end are 1-based and inclusive; at most 5000 lines per call. stale means the file changed since it was indexed, so line numbers may be off.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path` | yes |  |
| `start` |  |  |
| `end` |  |  |

## `find_references`

Every place that uses a symbol (calls, reads, writes, imports, subclasses), by file and line, with confidence and resolver. min_confidence (low, medium or high) drops less certain uses; kinds (comma-separated edge kinds other than contains, e.g. 'calls,imports') keeps only those; symbol_kinds (e.g. 'function,method') keeps uses from those kinds of symbol; langs (e.g. 'py,ts') keeps uses in files of those languages; test_states (failing, passing, not_run, untested) keeps uses from symbols with that test status. total counts what is kept; page with offset. include_disputed also returns uses a precise indexer checked and did not confirm, marked disputed.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `limit` |  |  |
| `offset` |  |  |
| `min_confidence` |  |  |
| `kinds` |  |  |
| `symbol_kinds` |  |  |
| `langs` |  |  |
| `include_disputed` |  |  |
| `test_states` |  |  |

## `focus_graph`

The neighbourhood of a symbol: every symbol within hops (1 to 3) edges of it, both ways (callers and callees, references, reads and writes, subclassing, imports, tests), each with the hop it was reached at, and the edges with kind, confidence and resolver. Narrow with min_confidence or kinds (comma-separated, e.g. 'calls,inherits'); truncated means limit nodes cut the walk short. include_disputed also follows edges a precise indexer checked and did not confirm, marked disputed.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `hops` |  |  |
| `min_confidence` |  |  |
| `limit` |  |  |
| `kinds` |  |  |
| `include_disputed` |  |  |

## `get_callees`

What a symbol calls, and what those call, as a graph of nodes and edges. depth is 1 to 5 levels; min_confidence (low, medium or high) drops less certain edges. Each node is listed once with the level it was first reached at; truncated means limit nodes cut the walk. include_disputed also follows calls a precise indexer checked and did not confirm, marked disputed. unfollowed counts calls the index could not bind that may belong to this walk (callers: unbound calls with a node's name; callees: unbound calls the nodes make), and disputed the disputed calls left out: when either is over 0, an empty or short list is not the whole answer.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `depth` |  |  |
| `min_confidence` |  |  |
| `limit` |  |  |
| `include_disputed` |  |  |

## `get_callers`

Who calls a symbol, and who calls those, as a graph of nodes and edges. depth is 1 to 5 levels; min_confidence (low, medium or high) drops less certain edges. Each node is listed once with the level it was first reached at; truncated means limit nodes cut the walk. include_disputed also follows calls a precise indexer checked and did not confirm, marked disputed. unfollowed counts calls the index could not bind that may belong to this walk (callers: unbound calls with a node's name; callees: unbound calls the nodes make), and disputed the disputed calls left out: when either is over 0, an empty or short list is not the whole answer.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `depth` |  |  |
| `min_confidence` |  |  |
| `limit` |  |  |
| `include_disputed` |  |  |

## `get_code_for_test`

The code one test is linked to: links (symbols, with link confidence and types) and coverage (the lines it ran in each symbol in its last coverage run; measured is false when it never was, and stale marks a symbol whose file changed since).

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `test_id` | yes |  |

## `get_error_context`

What an explanation of a traced error is written from: the error, its path, and the top five suspects with their reasons, code and latest change. 'how_to_answer' says what to give save_explanation.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `error_id` | yes |  |

## `get_history`

A symbol's change history from git, newest first: each commit that added, modified, renamed, moved or deleted it, with author, time, message and lines added and removed, followed back past renames and moves (symbol_id is the ID the symbol had after each change). walked is how many commits were read; 0 means run walk_history first.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `limit` |  |  |

## `get_project_health`

Health counts under a folder or file (path_prefix; empty for the whole workspace): import cycles between files, functions and methods nothing in the project calls or references (special methods and main left out; a function only a framework calls is listed too; one that only disputed calls reach is in disputed_items, since it is not known to be unused), files that failed to index or parsed with errors, notes waiting for review, and rules: which folders may use which (the project's .codeithax/rules.json), each with the files that break it. Each list gives its first `limit` items.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path_prefix` |  |  |
| `limit` |  |  |

## `get_project_stats`

Size of a project: code, comment and blank lines, application and test code apart; share per language; symbols by kind; the largest files and functions. group_by is language, subproject, folder (one level below path_prefix) or file. Generated files are left out unless include_generated.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `group_by` |  |  |
| `path_prefix` |  |  |
| `include_tests` |  |  |
| `include_generated` |  |  |
| `limit` |  |  |

## `get_stats_trend`

How the project's stats changed over commits: one snapshot per commit, oldest first, with application and test files and lines, symbols, test counts and coverage shares. A snapshot is taken when indexing first sees a commit and again after each test or coverage run; reading the git history adds earlier commits, without anything about tests.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `limit` |  |  |

## `get_summary_context`

What a README for a folder (path relative to the root) or the project (path '') is written from, read from the index: its files with their top-level symbols and signatures, the symbols other code uses most with docstrings and test status, links inside it and to other folders, test and line stats, and the README it would replace (doc, doc_path). Write the summary from these facts, then store it with save_summary.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path` |  |  |

## `get_symbol`

One symbol: location, signature, docstring, children, callers and callees. callers and callees hold its incoming and outgoing relations of every kind but contains (calls, reads, writes, inherits, overrides, imports, references, tests, covers), each with its kind. disputed counts the calls left out because a precise indexer checked them and did not confirm them; include_disputed lists those too, marked disputed.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `include_disputed` |  |  |

## `get_symbol_docs`

Why a symbol is as it is, in the project's own words: the passages of its documents (decision records, guides, READMEs) that name it, with document, line and section. Give a module's ID for its file. Cheaper than searching the documents, and only where the name can mean nothing else.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `limit` |  |  |

## `get_test_history`

One test's runs, newest first: status, duration, message, when it started and the code it ran on (code_rev), and whether the test is flaky (passed and failed on the same code_rev).

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `test_id` | yes |  |
| `limit` |  |  |

## `get_test_stats`

Test stats for the workspace or a folder or file (path_prefix): tests by state (discovered, runnable, broken), by last result (passed, failed, skipped, error, none for never run) and flaky (passed and failed on the same code); group_by 'framework', 'language' or 'folder' adds the same counts per group. Also the share of functions a test is linked to and, where coverage was measured, the share of statement lines some test reaches.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path_prefix` |  |  |
| `group_by` |  |  |

## `get_tests_for`

The discovered tests linked to a symbol, each with its last result, the best confidence of its links and their types: static (calls it reaches), naming (test_foo for foo) or coverage (it ran the symbol in its last coverage run).

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |

## `go_to_definition`

What the name at a line and column of a file refers to: its definition, with how sure the index is (confidence) and how it was found. line and column are 1-based. match is 'reference', 'definition' (you are on the symbol's own name), 'enclosing' (no name there: the symbol around the line) or 'none'. A reference with no symbol is unresolved, or a library when how is 'external'.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path` | yes |  |
| `line` | yes |  |
| `column` | yes |  |

## `graph_changes`

Graph changes: the edges (calls, imports, inherits, reads, writes, references) added and removed between two versions, from_rev and to_rev each HEAD, HEAD~N or a commit id, or to_rev 'working' for the working folder; only files under path_prefix that differ are read. A target is an ID when the file defines it or one indexed symbol has that name, else just the name used. A renamed symbol keeps its edges. Uses of names outside the project (libraries, builtins) are counted in `outside` and listed only with include_outside. Reads git and the files only.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `from_rev` |  |  |
| `to_rev` |  |  |
| `path_prefix` |  |  |
| `limit` |  |  |
| `include_outside` |  |  |

## `hotspots`

Hotspots: symbols that change often and are large. Over the newest `commits` walked commits, each symbol under path_prefix scores its number of changes (renames and moves included) times its lines now, highest first. Needs a history walk (walk_history) first; walked 0 means none ran.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `commits` |  |  |
| `path_prefix` |  |  |
| `limit` |  |  |

## `impact`

What a change affects. Give one of symbol_id, uncommitted=true (the working folder's changes since the last commit: no diff to send) or diff (a unified diff of the working tree, e.g. `git diff --relative` run in the workspace folder; its new-side lines are read against the index). Returns changed symbols, their callers and the code that reads them within depth steps (affected, each with the changed symbol it reaches as via), the entry points among them (flows) and the tests to run, best first: changed (the test itself), coverage (ran a changed symbol; stale when measured before the file last changed), static and naming (linked to a changed symbol), reachable (linked to an affected caller). unindexed lists diff paths the index does not hold. unfollowed counts unbound calls named like a changed or affected symbol: callers the answer may be missing. hidden counts callers left out: disputed (a precise indexer did not confirm them; include_disputed follows them, with min_confidence low) and low_confidence (below min_confidence).

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` |  |  |
| `diff` |  |  |
| `depth` |  |  |
| `min_confidence` |  |  |
| `limit` |  |  |
| `include_disputed` |  |  |
| `uncommitted` |  |  |

## `index_status`

Index status of files: fresh, stale (changed since indexed), failed or skipped, with the parser error. Pass status to list only one kind, e.g. 'failed'; page with offset.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `status` |  |  |
| `limit` |  |  |
| `offset` |  |  |

## `index_workspace`

Start (re)indexing a workspace. Returns a job id; poll job_status.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |

## `job_status`

State and progress of a background job.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `job_id` | yes |  |

## `list_clusters`

Module clusters (communities of files that call, import or extend each other, per sub-project) with a file under path_prefix, largest first: id, name (the user's name when they renamed it; auto_name is the computed one), pinned, folder, files, symbols and members (file paths).

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path_prefix` |  |  |

## `list_entry_points`

Where execution starts (entry points of execution flows): mains (C++ main, Python `if __name__ == '__main__'`, Node `require.main === module`), CLI commands (click, typer), HTTP routes (FastAPI, Flask, Django, Express) and tests, each with its symbol, framework and detail (e.g. 'GET /users/{id}') and where it is declared. kind narrows to main, cli, route or test. Page with offset.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `kind` |  |  |
| `path_prefix` |  |  |
| `limit` |  |  |
| `offset` |  |  |

## `list_notes`

Notes people and agents left on symbols, newest first. Filter by symbol_id, status (open, resolved), state (attached; moved: found again after a move or rename; needs_review: its symbol is gone), author, tag and path_prefix (a folder or file). Each note has its Markdown body, tags and symbol.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` |  |  |
| `status` |  |  |
| `state` |  |  |
| `author` |  |  |
| `tag` |  |  |
| `path_prefix` |  |  |

## `list_tests`

Discovered tests with their last result (passed, failed, skipped, error, or none for never run); last filters on it, e.g. 'failed', and last='flaky' keeps tests that passed and failed on the same code. Page with offset. Test ids look like 'pytest:tests/t.py::test_a'.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `last` |  |  |
| `limit` |  |  |
| `offset` |  |  |

## `list_workspaces`

List open workspaces with their ids, roots and index counts.

## `module_graph`

The project's structure as a dependency graph: folders (level 'folder') or files (level 'file') under path_prefix, with links counting the calls, imports and subclassing between them. external_out/external_in count links that leave the prefix. Start at the top, then narrow path_prefix to the folder you care about. include_disputed also counts edges a precise indexer checked and did not confirm; each link's disputed says how many of its count those are. A node with aside holds only tests, generated files or fixtures.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path_prefix` |  |  |
| `level` |  |  |
| `min_confidence` |  |  |
| `limit` |  |  |
| `include_disputed` |  |  |

## `more`

The next part of a list that was cut: `handle` is the `more` value of its `cut` entry.

| Parameter | Required | Description |
|---|---|---|
| `handle` | yes |  |

## `query_graph`

One read-only SQL SELECT over the index's views, for questions the other tools do not answer (e.g. functions with the most callers). Views: v_symbols(id, kind, name, qualname, parent_id, path, lang, start_line, end_line, signature, is_test); v_edges(src, dst, kind, confidence, resolver, state (active\|disputed), site_count); v_files(path, lang, subproject, size, loc_code, loc_comment, loc_blank, is_test_file, is_generated, state); v_entry_points(id, kind (main\|cli\|route\|test), framework, detail, declared_path, declared_line). Recursive CTEs and common functions work; tables, PRAGMA and writes are refused. At most limit rows (1,000) and 2 seconds; truncated says more rows were left.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `sql` | yes |  |
| `limit` |  |  |

## `run_block`

Run one Python, JavaScript, TypeScript or C++ function or method with JSON inputs (args, kwargs, and init_args, init_kwargs to build a method's instance; only Python takes kwargs), or a saved case's (case_id), in the project's own Python, in Node, or built as a C++ stub, under a time and memory limit (timeout_s, default 10; max_rss_mb, default 512). It runs any project code, so it is off unless the user turns it on for the folder; when off the answer is policy_denied. By default once on, the user must allow each call in Code-Ithax: the answer is state 'pending' with an approval_id; tell the user, and once they allow it call run_block again with the same arguments and that approval_id. 'started' gives a job_id: poll job_status for the value returned, stdout, stderr and any traceback.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `inputs` |  |  |
| `case_id` |  |  |
| `timeout_s` |  |  |
| `max_rss_mb` |  |  |
| `approval_id` |  |  |

## `run_tests`

Run tests: by id (test_ids), the tests linked to a symbol (symbol_id), or every test (neither); with_coverage also measures per-test coverage. Runs project code, so it follows the workspace's agent policy: by default the user must allow each run in Code-Ithax. Then the answer is state 'pending' with an approval_id: tell the user, and once they allow it call run_tests again with the same arguments and that approval_id. 'started' gives a job_id: poll job_status, then read results with list_tests.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `test_ids` |  |  |
| `symbol_id` |  |  |
| `with_coverage` |  |  |
| `approval_id` |  |  |

## `save_explanation`

Save your explanation of a traced error, for the user to see beside it in Code-Ithax and check: 1 to 8 hypotheses about its cause, likeliest first, each with title, why, symbol_id (a suspect from get_error_context, or null), check and optionally case. They are kept as suggestions. By default the user must allow each save: on state 'pending', tell the user, and once they allow it call again with the same arguments and the approval_id.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `error_id` | yes |  |
| `hypotheses` | yes |  |
| `approval_id` |  |  |

## `save_summary`

Save a Markdown summary of a folder (path relative to the root) or the project (path '') as a draft for the user to review; nothing is written to the repository until the user accepts it in Code-Ithax, which writes the folder's README.md. Drafts are the user's data, so this follows the workspace's agent policy: by default the user must allow each save. Then the answer is state 'pending' with an approval_id: tell the user, and once they allow it call save_summary again with the same arguments and that approval_id. 'saved' gives the draft's id.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path` |  |  |
| `markdown` | yes |  |
| `approval_id` |  |  |

## `search_symbols`

Find functions, classes, methods and variables by name or words in their docstring. Narrow with kind (e.g. ['function', 'method'], from: module, class, struct, function, method, variable, constant, import, test, block, cell, attribute, interface, enum, type_alias, namespace) and lang (py, js, ts). Page with offset.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `query` | yes |  |
| `kind` |  |  |
| `lang` |  |  |
| `limit` |  |  |
| `offset` |  |  |

## `symbol_edges`

Edges of a symbol. direction 'in' (who uses it) or 'out' (what it uses); kinds from calls, reads, writes, inherits, imports, contains. min_confidence (low, medium or high) drops less certain edges; include_disputed also returns edges a precise indexer checked and did not confirm, marked disputed.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `symbol_id` | yes |  |
| `direction` |  |  |
| `kinds` |  |  |
| `min_confidence` |  |  |
| `include_disputed` |  |  |

## `trace_error`

Trace an error: give a Python traceback, a pytest failure report, a Node/V8 stack, a C or C++ sanitizer report or a gdb or lldb backtrace as text. Each frame is mapped to the innermost symbol holding its line (state 'mapped'), or marked 'library' (installed packages, the standard library, C and C++ system files) or 'unmapped' (a project file the index does not hold); edge_from_caller says whether the index has a call edge from the frame before. Secrets are redacted before the error is stored. The same exception through the same project frames is counted as a repeat ('repeated', 'count'). 'suspects' gives the first 5 suspects (see error_suspects).

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `trace` | yes |  |

## `trace_flow`

Execution flows over the call graph, with coverage confirmation. entry_id (an entry point from list_entry_points): one flow, every function its calls reach within depth (1 to 5) calls. symbol_id: the flows that reach the symbol, the shortest call path from each entry point among its callers (kinds narrows them: main,cli,route,test). Each step is covered when a test's coverage ran it, each call observed when a test run saw it; confirmed means every step is covered. An edge with passed hands the function on by name (a callback), to be called later. Calls below min_confidence (default medium) are not followed.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `entry_id` |  |  |
| `symbol_id` |  |  |
| `depth` |  |  |
| `min_confidence` |  |  |
| `limit` |  |  |
| `kinds` |  |  |
| `include_disputed` |  |  |

## `uncommitted_changes`

What the working folder changed against HEAD, per symbol: added, modified, renamed, moved or deleted functions, methods and classes, with lines added and removed, under path_prefix; elsewhere lists changed files where none of those changed (a constant, an import, module code), unread those that could not be parsed. Reads git and the files only.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path_prefix` |  |  |
| `limit` |  |  |

## `untested_lines`

Lines no test reaches: for each application file under path_prefix (a folder or file; empty for all) that a coverage run measured and that has not changed since, the statement lines no test ran, grouped under the function or method around them, with counts of statement and reached lines. Files never measured are not listed: measure coverage first. Page with offset.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `path_prefix` |  |  |
| `limit` |  |  |
| `offset` |  |  |

## `walk_history`

Read the workspace's git history into per-symbol changes: up to limit commits (default 1000) not read before, newest first. Reads git only and runs no project code. Returns a job id; poll job_status, then call get_history.

| Parameter | Required | Description |
|---|---|---|
| `workspace` |  |  |
| `limit` |  |  |
