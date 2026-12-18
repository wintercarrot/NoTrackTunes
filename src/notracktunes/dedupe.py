"""Duplicate detection and a restorable trash.

Nothing is ever deleted outright: "remove" moves files into a hidden trash folder
inside the same library root (<root>/.notracktunes-trash/), from where they can
be restored. Only "empty trash" deletes permanently, and only on request.
With Syncthing, a trashed file is removed on your other devices too (that's the
point of de-duplicating), and restoring brings it back everywhere.
"""

from __future__ import annotations

import hashlib
import shutil
import time
from pathlib import Path

from .db import Database
from .matching import first_artist, norm, quality_key
from .scanner import index_file

TRASH_DIR = ".notracktunes-trash"
DURATION_TOLERANCE = 3.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS trash (
    id            INTEGER PRIMARY KEY,
    original_path TEXT NOT NULL,
    trash_path    TEXT NOT NULL,
    title         TEXT,
    artist        TEXT,
    trashed_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS dupe_ignored (sig TEXT PRIMARY KEY);
"""
COLS = ("id, path, title, artist, album, albumartist, year, track_no, duration, format, size, "
        "mb_recording_id, plays")


class DedupeError(Exception):
    pass


def _sig(paths) -> str:
    return hashlib.sha256("\n".join(sorted(paths)).encode()).hexdigest()


class Dedupe:
    def __init__(self, db: Database, roots: tuple[Path, ...]):
        self.db = db
        self.roots = tuple(r.resolve() for r in roots)
        with db.transaction() as conn:
            conn.executescript(SCHEMA)

    # ---- detection ----
    def groups(self) -> list[dict]:
        tracks = [dict(r) for r in self.db.execute(f"SELECT {COLS} FROM tracks")]
        parent = {t["id"]: t["id"] for t in tracks}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            parent[find(a)] = find(b)

        by_mbid: dict[str, int] = {}
        by_name: dict[tuple, list[dict]] = {}
        for t in tracks:
            if t["mb_recording_id"]:
                if t["mb_recording_id"] in by_mbid:
                    union(t["id"], by_mbid[t["mb_recording_id"]])
                else:
                    by_mbid[t["mb_recording_id"]] = t["id"]
            key = (norm(t["title"]), first_artist(t["artist"]))
            if key[0] and key[1]:
                by_name.setdefault(key, []).append(t)
        for bucket in by_name.values():
            for i, a in enumerate(bucket):
                for b in bucket[i + 1:]:
                    # Same name but clearly different length = probably a live/remix/edit: not a dupe.
                    if a["duration"] and b["duration"] and abs(a["duration"] - b["duration"]) > DURATION_TOLERANCE:
                        continue
                    # Both have MB IDs and they differ = MusicBrainz says different recordings.
                    if a["mb_recording_id"] and b["mb_recording_id"] and a["mb_recording_id"] != b["mb_recording_id"]:
                        continue
                    union(a["id"], b["id"])

        clusters: dict[int, list[dict]] = {}
        for t in tracks:
            clusters.setdefault(find(t["id"]), []).append(t)
        ignored = {r["sig"] for r in self.db.execute("SELECT sig FROM dupe_ignored")}
        out = []
        for members in clusters.values():
            if len(members) < 2:
                continue
            sig = _sig(m["path"] for m in members)
            if sig in ignored:
                continue
            members.sort(key=quality_key, reverse=True)
            for m in members:
                m["relpath"] = self._rel(m.pop("path"))
                m["lossless"] = quality_key(m)[0] == 1
            out.append({"sig": sig, "keep": members[0]["id"], "tracks": members})
        out.sort(key=lambda g: (g["tracks"][0]["artist"] or "", g["tracks"][0]["title"] or ""))
        return out

    def ignore(self, track_ids: list[int]) -> None:
        paths = [r["path"] for r in self._rows(track_ids)]
        if len(paths) < 2:
            raise DedupeError("Need at least two tracks")
        self.db.execute("INSERT OR IGNORE INTO dupe_ignored (sig) VALUES (?)", (_sig(paths),))

    # ---- trash ----
    def _rel(self, path: str) -> str:
        p = Path(path)
        for r in self.roots:
            if p.is_relative_to(r):
                return p.relative_to(r).as_posix()
        return p.name

    def _root_of(self, path: Path) -> Path:
        for r in self.roots:
            if path.is_relative_to(r):
                return r
        raise DedupeError("File is outside the library")

    def _rows(self, ids: list[int]):
        if not ids:
            return []
        return self.db.execute(f"SELECT id, path, title, artist FROM tracks WHERE id IN ({','.join('?' * len(ids))})",
                               tuple(ids))

    def trash(self, track_ids: list[int]) -> int:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        moved = 0
        for row in self._rows(track_ids):
            src = Path(row["path"]).resolve()
            root = self._root_of(src)
            if not src.is_file() or src.is_symlink():
                continue
            dest = root / TRASH_DIR / stamp / src.relative_to(root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            with self.db.transaction() as conn:
                conn.execute("INSERT INTO trash (original_path, trash_path, title, artist, trashed_at) "
                             "VALUES (?, ?, ?, ?, ?)", (str(src), str(dest), row["title"], row["artist"], time.time()))
                conn.execute("DELETE FROM tracks WHERE id = ?", (row["id"],))
            moved += 1
        return moved

    def trash_files(self, paths: list[str], errors: list | None = None) -> int:
        """Any files inside the library (junk, broken files, old playlist files) → the same restorable trash.
        Songs among them also leave the library index."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        moved = 0
        for raw in paths:
            try:
                src = Path(raw)
                if src.is_symlink() or not src.is_file():
                    continue
                src = src.resolve()
                root = self._root_of(src)
                if (root / TRASH_DIR) in src.parents:
                    continue
                dest = root / TRASH_DIR / stamp / src.relative_to(root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
                with self.db.transaction() as conn:
                    conn.execute("INSERT INTO trash (original_path, trash_path, title, artist, trashed_at) "
                                 "VALUES (?, ?, ?, ?, ?)", (str(src), str(dest), src.name, None, time.time()))
                    conn.execute("DELETE FROM tracks WHERE path = ?", (str(src),))
                moved += 1
            except (OSError, DedupeError) as e:
                if errors is not None:
                    errors.append(f"{Path(raw).name}: {e}")
        return moved

    def list_trash(self) -> list[dict]:
        out = []
        for r in self.db.execute("SELECT * FROM trash ORDER BY trashed_at DESC"):
            d = dict(r)
            d["available"] = Path(d["trash_path"]).is_file()
            d["relpath"] = self._rel(d.pop("original_path"))
            d.pop("trash_path")
            out.append(d)
        return out

    def restore(self, trash_id: int) -> int:
        rows = self.db.execute("SELECT * FROM trash WHERE id = ?", (trash_id,))
        if not rows:
            raise DedupeError("Not in trash")
        r = rows[0]
        src, dest = Path(r["trash_path"]), Path(r["original_path"])
        self._root_of(dest.resolve())
        if not src.is_file():
            raise DedupeError("The trashed file no longer exists")
        if dest.exists():
            dest = dest.with_name(f"{dest.stem} (restored){dest.suffix}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        self.db.execute("DELETE FROM trash WHERE id = ?", (trash_id,))
        from .scanner import AUDIO_EXTENSIONS
        return index_file(self.db, dest) if dest.suffix.lower() in AUDIO_EXTENSIONS else 0

    def empty_trash(self) -> int:
        n = 0
        for r in self.db.execute("SELECT id, trash_path FROM trash"):
            p = Path(r["trash_path"])
            try:
                root = self._root_of(p.resolve())
                if p.is_file() and p.resolve().is_relative_to(root / TRASH_DIR):
                    p.unlink()
                    n += 1
            except (DedupeError, OSError):
                continue
            finally:
                self.db.execute("DELETE FROM trash WHERE id = ?", (r["id"],))
        for root in self.roots:  # remove now-empty trash folders
            t = root / TRASH_DIR
            if t.is_dir():
                for d in sorted(t.rglob("*"), key=lambda x: len(x.parts), reverse=True):
                    if d.is_dir() and not any(d.iterdir()):
                        d.rmdir()
        return n
