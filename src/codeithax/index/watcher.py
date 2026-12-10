"""Watch a workspace and report saved source files soon after they change (IDX-06).

Watching reads file names only and indexing only parses files, so nothing here runs project code and
an untrusted workspace is watched as well (ADR-18).
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

import watchfiles

from codeithax.core.ids import normalize_path
from codeithax.core.logging import get_logger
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
        self._extended: set[str] | None = None  # base configs with other names, read when first needed
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"watch:{root.name}", daemon=True)

    def start(self, timeout: float = 5.0) -> None:
        """Start watching; returns once the watch is in place (or after ``timeout``)."""
        self._thread.start()
        self._ready.wait(timeout)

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
        if adapter_for(name, self.adapters) is not None or is_config_file(name):
            return not self.rules.ignored(rel)
        if name.endswith(".json") and rel in self._extended_configs():
            return True  # a base config that a tsconfig extends, wherever it is
        # Anything else matters only if it is a folder that appeared, or a path that went away and may
        # have been a folder of source files. Editors' temporary files are dropped here or cost a
        # lookup in the index; they never cause a full pass.
        if change == watchfiles.Change.modified or (change == watchfiles.Change.added and not Path(path).is_dir()):
            return False
        return not self.rules.ignored(rel, is_dir=True)

    def _batch(self, changes: set[tuple[watchfiles.Change, str]]) -> set[str] | None:
        paths: set[str] = set()
        full = False
        for _change, path in changes:
            rel = self._rel(path)
            if rel is None:
                continue
            name = rel.rsplit("/", 1)[-1]
            if name in IGNORE_FILES:
                self.rules = IgnoreRules(self.root)
                full = True
            elif is_config_file(name) or (name.endswith(".json") and rel in self._extended_configs()):
                full = True  # tsconfig paths or a workspace package: a full pass reads them again
                self._extended = None  # the configs may now extend other files
            else:
                paths.add(rel)
        return None if full or len(paths) > self.BATCH_LIMIT else paths

    def _extended_configs(self) -> set[str]:
        if self._extended is None:
            self._extended = extended_configs(self.root, self.rules)
        return self._extended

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
