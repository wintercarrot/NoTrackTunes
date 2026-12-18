"""Watch folders: notice new, changed or removed music without a manual rescan.

Portable polling (no extra dependency, works on network drives too): every few seconds the
modification times of the library *folders* are compared; a change triggers the normal incremental
scan, which only reads the files that changed. Files still being copied are given time to settle.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

log = logging.getLogger(__name__)
MAX_DIRS = 50000


def snapshot(roots: tuple[Path, ...]) -> dict[str, int]:
    out: dict[str, int] = {}
    for root in roots:
        stack = [str(root)]
        while stack and len(out) < MAX_DIRS:
            d = stack.pop()
            try:
                st = os.stat(d)
                out[d] = st.st_mtime_ns
                with os.scandir(d) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                            stack.append(e.path)
            except OSError:
                continue
    return out


class Watcher:
    def __init__(self, roots: tuple[Path, ...], on_change, interval: float = 15, settle: float = 5):
        self.roots = tuple(roots)
        self.on_change = on_change
        self.interval = max(2.0, interval)
        self.settle = settle
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_change: float | None = None

    def start(self) -> None:
        if self._thread is None and self.roots:
            self._thread = threading.Thread(target=self._run, name="watch", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        import time
        prev = snapshot(self.roots)
        while not self._stop.wait(self.interval):
            try:
                cur = snapshot(self.roots)
                if cur != prev:
                    # wait until copying has finished (no further changes for `settle` seconds)
                    while not self._stop.wait(self.settle):
                        again = snapshot(self.roots)
                        if again == cur:
                            break
                        cur = again
                    prev = cur
                    self.last_change = time.time()
                    self.on_change()
            except Exception:  # never let the watcher die
                log.exception("watch folders")
