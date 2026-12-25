"""Folder suggestions for the Settings page: complete a path as you type it, or find a folder by name.

Only names of folders are read, never files or their contents, and nothing is changed. The API offers
this to the owner only (see api.py), who can already set any folder as a music folder.
"""

from __future__ import annotations

import os
import time
from collections import deque
from pathlib import Path

LIMIT = 40
SEARCH_SECONDS = 1.5
SEARCH_DEPTH = 6
# Never worth searching: caches, app data, and "files" that are really folders.
_SKIP = frozenset({"node_modules", "__pycache__", "$recycle.bin", "appdata", "system volume information"})
_PACKAGES = (".app", ".photoslibrary", ".musiclibrary", ".bundle", ".framework", ".xcodeproj", ".sparsebundle")


def _subfolders(folder: Path, links: bool = True) -> list[Path]:
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=links):
                        out.append(folder / e.name)
                except OSError:
                    continue
    except (OSError, ValueError):  # not there, not allowed, or not a valid path
        return []
    return sorted(out, key=lambda p: p.name.casefold())


def _drives() -> list[Path]:
    """External drives, where they usually show up."""
    if hasattr(os, "listdrives"):  # Windows
        return [Path(d) for d in os.listdrives()]
    out = []
    for base in (Path("/Volumes"), Path("/media") / Path.home().name, Path("/run/media") / Path.home().name, Path("/mnt")):
        out += [p for p in _subfolders(base, links=False) if not p.name.startswith(".")]
    return out


def is_path(text: str) -> bool:
    return text.startswith(("~", "/")) or Path(text).is_absolute() or (os.name == "nt" and text[1:2] == ":")


def suggest(text: str, roots: list[str] | None = None) -> dict:
    """{"text": the input with ~ expanded, "items": folders, "common": what Tab can safely complete to,
    "mode": "start" | "path" | "search"}. With roots, only folders in (or on the way to) them."""
    text = text.strip()
    bases = [Path(os.path.expanduser(r.strip())) for r in roots or [] if r.strip()]
    if not text:
        items = bases or [p for p in (Path.home() / "Music", Path.home()) if p.is_dir()] + _drives()
        return _result("", items, "start")
    if not is_path(text):
        return _result(text, _search(text, bases or [Path.home(), *_drives()]), "search")

    full = os.path.expanduser(text)
    if text == "~":
        full += os.sep
    parent, prefix = os.path.split(full)
    want = prefix.casefold()
    items = [p for p in _subfolders(Path(os.path.normpath(parent)))
             if p.name.casefold().startswith(want) and (prefix.startswith(".") or not p.name.startswith("."))]
    if bases:
        items = [p for p in items if any(p.is_relative_to(b) or b.is_relative_to(p) for b in bases)]
    return _result(full, items, "path")


def _result(text: str, items: list[Path], mode: str) -> dict:
    names = [str(p) for p in items]
    common = ""
    if mode == "path" and names:
        first = names[0]
        n = len(first)
        for other in names[1:]:
            i = 0
            while i < min(n, len(other)) and first[i].casefold() == other[i].casefold():
                i += 1
            n = i
        common = first[:n]
    return {"text": text, "items": names[:LIMIT], "common": common, "mode": mode, "sep": os.sep}


def _search(query: str, bases: list[Path]) -> list[Path]:
    """Folders whose name contains the query (or whose path does, for "Rock/Queen"), closest first."""
    want = query.replace("\\", "/").strip("/").casefold()
    if len(want) < 2:
        return []
    end = time.monotonic() + SEARCH_SECONDS
    home_library = Path.home() / "Library"  # macOS: app data
    todo = deque((b, b, 0) for b in dict.fromkeys(bases))
    seen, hits = set(), []
    while todo and time.monotonic() < end and len(hits) < 500:
        base, folder, depth = todo.popleft()  # breadth first: nearby folders are found before the time is up
        if folder in seen:
            continue
        seen.add(folder)
        for p in _subfolders(folder, links=False):
            low = p.name.casefold()
            if low.startswith(".") or low in _SKIP or low.endswith(_PACKAGES) or p == home_library:
                continue
            if want in (p.relative_to(base).as_posix().casefold() if "/" in want else low):
                hits.append((low != want, not low.startswith(want), depth, str(p).casefold(), p))
            if depth + 1 < SEARCH_DEPTH:
                todo.append((base, p, depth + 1))
    return list(dict.fromkeys(h[-1] for h in sorted(hits, key=lambda h: h[:4])))
