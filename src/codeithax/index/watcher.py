"""Watch a workspace and report saved source files soon after they change (IDX-06).

Watching reads file names only and indexing only parses files, so nothing here runs project code and
an untrusted workspace is watched as well (ADR-18).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

import watchfiles

from codeithax.core.ids import normalize_path
from codeithax.core.logging import get_logger
from codeithax.index.cpp_config import is_compile_db
from codeithax.index.ignore import IGNORE_FILES, IgnoreRules
from codeithax.index.indexer import adapter_for, default_adapters
from codeithax.index.js_config import extended_configs, is_config_file
from codeithax.lang.base import LanguageAdapter

log = get_logger("watch")

# Called with the changed workspace-relative paths (files, or folders added or deleted), or None when a
# full pass is needed: an ignore file changed, or too many paths changed at once.
OnChange = Callable[[set[str] | None], None]
# Called with a new state ("polling" or "stopped") and a sentence for the person, when watching degrades.
OnState = Callable[[str, str], object]

POLLING_REASON = (
    "The operating system refused to watch more folders, so this workspace is scanned every second "
    "instead. On Linux, raising fs.inotify.max_user_watches lets it be watched again."
)


class Watcher:
    QUIET_MS = 150  # a batch is reported once no new change arrived for this long
    MAX_WAIT_MS = 800  # and at the latest this long after its first change
    BATCH_LIMIT = 500  # above this many files, one full pass is cheaper than file by file
    POLL_MS = 1000  # how often a polled workspace is scanned
    CONFIG_WAIT_S = 0.2  # how long a .json event waits for the set of extended configs (NFR-02: 1 s)
    CONFIG_RETRY_S = 30.0  # after a failed read, the soonest a .json event starts another

    def __init__(
        self,
        root: Path,
        on_change: OnChange,
        adapters: list[LanguageAdapter] | None = None,
        on_state: OnState | None = None,
    ) -> None:
        self.root = root
        self.on_change = on_change
        self.on_state = on_state
        self.state = "watching"  # watching | polling | stopped
        self.adapters = adapters or default_adapters()
        self.rules = IgnoreRules(root)
        # Base configs with other names (and configs a reference names): read on a thread of their own
        # when the watch starts and after a config or ignore file changes, never on the watcher's thread,
        # which waits at most CONFIG_WAIT_S for a read and then takes the .json for a config.
        self._extended: set[str] | None = set()  # None: the last read failed
        self._failed_at = 0.0  # monotonic time of the last failed read
        self._gave_up_gen = -1  # the read whose wait timed out once already
        self._presumed: set[str] = set()  # .json paths that changed while the set was being read
        self._extended_ready = threading.Event()
        self._extended_lock = threading.Lock()
        self._extended_gen = 0
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"watch:{root.name}", daemon=True)

    def start(self, timeout: float = 5.0) -> None:
        """Start watching; returns once the watch is in place (or after ``timeout``)."""
        self._load_extended()
        self._thread.start()
        self._ready.wait(timeout)

    def reload_rules(self) -> None:
        """Read the ignore rules again (the skip setting changed, ADR-71)."""
        self.rules = IgnoreRules(self.root)

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(5)

    def _rel(self, path: str) -> str | None:
        try:
            rel = Path(path).relative_to(self.root)
        except ValueError:
            try:
                rel = Path(os.path.realpath(path)).relative_to(self.root)
            except ValueError:
                return None
        text = rel.as_posix()
        return None if text in ("", ".") else normalize_path(text)

    def _wanted(self, change: watchfiles.Change, path: str) -> bool:
        rel = self._rel(path)
        if rel is None:
            return False
        folder, _, name = rel.rpartition("/")
        if name in IGNORE_FILES:  # tools write one into their own caches (.pytest_cache/.gitignore)
            return not folder or not self.rules.ignored(folder, is_dir=True)
        if is_compile_db(rel):
            return True  # in a build folder, which is usually ignored
        if adapter_for(name, self.adapters) is not None or is_config_file(name):
            return not self.rules.ignored(rel)
        if name.endswith(".json") and self._extended_answer(rel) is not False:
            return True  # a base config that a tsconfig extends, wherever it is (or maybe one)
        # Anything else matters only if it is a folder that appeared, or a path that went away and may
        # have been a folder of source files. Editors' temporary files are dropped here or cost a
        # lookup in the index; they never cause a full pass.
        if change == watchfiles.Change.modified or (change == watchfiles.Change.added and not Path(path).is_dir()):
            return False
        return not self.rules.ignored(rel, is_dir=True)

    def _batch(self, changes: set[tuple[watchfiles.Change, str]]) -> set[str] | None:
        paths: set[str] = set()
        full = configs = False
        for _change, path in changes:
            rel = self._rel(path)
            if rel is None:
                continue
            name = rel.rsplit("/", 1)[-1]
            if name in IGNORE_FILES:
                self.rules = IgnoreRules(self.root)
                full = configs = True  # the configs outside ignored folders may be others now
            elif is_compile_db(rel):
                full = True  # C++ include folders: a full pass reads them again
            elif is_config_file(name):
                full = configs = True  # tsconfig paths or a workspace package: a full pass reads them again
            elif name.endswith(".json") and (known := self._extended_answer(rel)) is not False:
                full = True
                configs = configs or known is True  # only maybe a config: the read in flight is not restarted
            else:
                paths.add(rel)
        if configs:
            self._load_extended()  # the configs may now extend or reference other files
        return None if full or len(paths) > self.BATCH_LIMIT else paths

    def _load_extended(self) -> None:
        """Read the set of extended and referenced configs again, on a thread of its own."""
        with self._extended_lock:
            self._extended_gen += 1
            gen, rules = self._extended_gen, self.rules
            self._extended_ready.clear()

        def work() -> None:
            found: set[str] | None
            try:
                found = extended_configs(self.root, rules)
            except Exception:
                log.exception("reading the configs of %s failed", self.root)
                found = None  # every .json counts as a config until a read succeeds
            with self._extended_lock:
                if gen != self._extended_gen:  # a later change started a newer read
                    return
                self._extended = found
                self._failed_at = time.monotonic() if found is None else 0.0
                # A config that changed while it was being read may have been read before the change.
                again = found is not None and not self._presumed.isdisjoint(found)
                self._presumed.clear()
                self._extended_ready.set()
            if again:
                self._load_extended()

        threading.Thread(target=work, name=f"configs:{self.root.name}", daemon=True).start()

    def _extended_answer(self, rel: str) -> bool | None:
        """Whether a .json path is a config that a tsconfig extends or references; None when that is
        not known, which counts as one (a needless full pass is better than a missed one): the set
        is still being read after a wait, or its last read failed. A read is waited for once, up to
        CONFIG_WAIT_S, and a failed one is tried again at most every CONFIG_RETRY_S."""
        if not self._extended_gen:  # not started (a test drives the filter directly)
            self._load_extended()
        with self._extended_lock:
            gen, failed, done = self._extended_gen, self._extended is None, self._extended_ready.is_set()
        if failed and done:  # the last read failed
            if time.monotonic() - self._failed_at >= self.CONFIG_RETRY_S:
                self._load_extended()
            return None
        if not done and (gen == self._gave_up_gen or not self._extended_ready.wait(self.CONFIG_WAIT_S)):
            if gen != self._gave_up_gen:
                log.info("%s: the config set is still being read; .json changes count as configs", self.root)
            with self._extended_lock:
                if not self._extended_ready.is_set():  # unknown: once read, a config among these is read again
                    self._gave_up_gen = gen  # later events of this read do not wait again
                    self._presumed.add(rel)
                    return None
        with self._extended_lock:
            return None if self._extended is None else rel in self._extended

    def _set_state(self, state: str, reason: str) -> None:
        # Report first, so whoever reads the new state can already find the event that explains it.
        if self.on_state is not None:
            try:
                self.on_state(state, reason)
            except Exception:
                log.exception("reporting the watch state of %s failed", self.root)
        self.state = state

    def _run(self) -> None:
        polling = False
        try:
            while True:
                try:
                    self._watch(polling)
                    return
                except OSError as e:
                    # watchfiles raises OSError("OS file watch limit reached. about [...]") for notify's
                    # MaxFilesWatch error, when inotify (or another OS facility) has no watches left.
                    # Scanning still works, at some CPU cost.
                    if polling or "limit" not in str(e).lower():
                        raise
                    log.warning("%s: %s; polling instead", self.root, e)
                    polling = True
                    self._set_state("polling", POLLING_REASON)
        except Exception as e:
            log.exception("watching %s stopped", self.root)
            self._set_state("stopped", f"Saved files are no longer re-indexed until the server restarts: {e}")
        finally:
            self._ready.set()

    def _watch(self, polling: bool) -> None:
        for changes in watchfiles.watch(
            self.root,
            watch_filter=self._wanted,
            debounce=self.MAX_WAIT_MS,
            step=self.QUIET_MS,
            stop_event=self._stop,
            yield_on_timeout=True,
            rust_timeout=200,
            raise_interrupt=False,
            force_polling=True if polling else None,
            poll_delay_ms=self.POLL_MS,
        ):
            self._ready.set()
            if not changes:
                continue
            try:
                self.on_change(self._batch(changes))
            except Exception:  # one failed pass must not end the watch
                log.exception("re-index after a change failed in %s", self.root)
