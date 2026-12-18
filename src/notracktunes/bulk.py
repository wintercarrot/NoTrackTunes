"""Bulk tools: rename files from their tags (preview + undo) and find missing album covers.

Renames stay inside the song's own library folder, never overwrite anything, keep the database row
(so plays, ratings and playlists stay attached) and move a matching .lrc file along. Every rename is
logged so a whole batch can be undone.

Covers come from the folder or, if the user asks for it (tagging feature: MusicBrainz is already
contacted there), from the Cover Art Archive; they are saved as cover.jpg next to the songs, the audio
files themselves are not changed.
"""

from __future__ import annotations

import os
import re
import threading
import time
import uuid
from pathlib import Path

from .db import Database

TOKENS = ("albumartist", "artist", "album", "title", "track", "disc", "year", "genre")
DEFAULT_PATTERN = "{albumartist}/{album}/{track:02} {title}"
_TOKEN = re.compile(r"\{(\w+)(?::(0\d))?\}")
_BAD = re.compile(r'[\x00-\x1f<>:"/\\|?*]')
MAX_PART = 120


class BulkError(Exception):
    pass


def _part(value) -> str:
    s = _BAD.sub("_", str(value)).strip().strip(".").strip()
    return s[:MAX_PART].strip() or "Unknown"


def render(pattern: str, t: dict) -> str:
    """Relative path (without extension) for a track, from a pattern like "{artist}/{album}/{track:02} {title}"."""
    if not pattern or len(pattern) > 300 or pattern.startswith(("/", "\\")) or ".." in pattern:
        raise BulkError("Invalid pattern")
    for name, _ in _TOKEN.findall(pattern):
        if name not in TOKENS:
            raise BulkError(f"Unknown field {{{name}}}; use {', '.join('{' + k + '}' for k in TOKENS)}")
    values = {"albumartist": t.get("albumartist") or t.get("artist"), "artist": t.get("artist"),
              "album": t.get("album"), "title": t.get("title"), "track": t.get("track_no"),
              "disc": t.get("disc_no"), "year": t.get("year"), "genre": t.get("genre")}
    parts = []
    for raw in pattern.replace("\\", "/").split("/"):
        def sub(m):
            v = values.get(m.group(1))
            if v is None or v == "":
                return "" if m.group(1) in ("track", "disc", "year") else "Unknown"
            if m.group(2) and isinstance(v, int):
                return f"{v:0{int(m.group(2))}d}"
            return str(v)
        parts.append(_part(_TOKEN.sub(sub, raw)))
    return "/".join(parts)


class Renamer:
    def __init__(self, db: Database, roots: tuple[Path, ...]):
        self.db = db
        self.roots = tuple(r.resolve() for r in roots)
        self._lock = threading.Lock()

    def _root(self, path: Path) -> Path | None:
        return next((r for r in self.roots if path.is_relative_to(r)), None)

    def plan(self, track_ids: list[int], pattern: str) -> list[dict]:
        if not track_ids:
            raise BulkError("No songs selected")
        if len(track_ids) > 10000:
            raise BulkError("Too many songs at once (max 10000)")
        rows = self.db.execute(
            f"SELECT id, path, title, artist, album, albumartist, genre, year, track_no, disc_no FROM tracks "
            f"WHERE id IN ({','.join('?' * len(track_ids))})", tuple(track_ids))
        out, taken = [], set()
        for r in rows:
            old = Path(r["path"])
            root = self._root(old)
            item = {"id": r["id"], "old": str(old), "new": None, "status": "ok"}
            if root is None:
                item["status"] = "outside the library"
            else:
                new = root / (render(pattern, dict(r)) + old.suffix.lower())
                item["new"] = str(new)
                item["old_rel"] = old.relative_to(root).as_posix()
                item["new_rel"] = new.relative_to(root).as_posix()
                if new == old:
                    item["status"] = "unchanged"
                elif str(new).lower() in taken or (new.exists() and new.resolve() != old.resolve()):
                    item["status"] = "name already taken"
                else:
                    taken.add(str(new).lower())
            out.append(item)
        out.sort(key=lambda i: i.get("new_rel") or i["old"])
        return out

    def apply(self, track_ids: list[int], pattern: str) -> dict:
        with self._lock:
            plan = self.plan(track_ids, pattern)
            ok = [it for it in plan if it["status"] == "ok"]
            r = self._move(ok)
            r["skipped"] = len(plan) - r["moved"] - len(r["errors"])
            return r

    def apply_moves(self, moves: list[dict]) -> dict:
        """Planned moves [{id (track id or None for covers etc.), old, new}] in one undoable batch."""
        with self._lock:
            for m in moves:
                if self._root(Path(m["old"])) is None or self._root(Path(m["new"])) is None:
                    raise BulkError("Moves must stay inside the library")
            return self._move(moves)

    def _move(self, items: list[dict]) -> dict:
        batch, moved, errors = uuid.uuid4().hex, 0, []
        for it in items:
            old, new = Path(it["old"]), Path(it["new"])
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                if new.exists():
                    raise BulkError("name already taken")
                os.rename(old, new)
                lrc_old, lrc_new = old.with_suffix(".lrc"), new.with_suffix(".lrc")
                if lrc_old.is_file() and not lrc_new.exists() and it["id"] is not None:
                    os.rename(lrc_old, lrc_new)
                if it["id"] is not None:
                    self.db.execute("UPDATE tracks SET path = ? WHERE id = ?", (str(new), it["id"]))
                self.db.execute("INSERT INTO renames (batch, old_path, new_path, at) VALUES (?, ?, ?, ?)",
                                (batch, str(old), str(new), time.time()))
                moved += 1
                self._prune(old.parent)
            except (OSError, BulkError) as e:
                errors.append({"id": it["id"], "error": str(e)})
        return {"batch": batch if moved else None, "moved": moved, "errors": errors[:50]}

    def undo(self, batch: str) -> dict:
        with self._lock:
            rows = self.db.execute("SELECT * FROM renames WHERE batch = ? AND undone = 0 ORDER BY id DESC", (batch,))
            if not rows:
                raise LookupError("Nothing to undo")
            done, errors = 0, []
            for r in rows:
                old, new = Path(r["old_path"]), Path(r["new_path"])
                try:
                    if old.exists():
                        raise BulkError(f"{old.name} exists again")
                    old.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(new, old)
                    if new.with_suffix(".lrc").is_file() and not old.with_suffix(".lrc").exists():
                        os.rename(new.with_suffix(".lrc"), old.with_suffix(".lrc"))
                    self.db.execute("UPDATE tracks SET path = ? WHERE path = ?", (str(old), str(new)))
                    self.db.execute("UPDATE renames SET undone = 1 WHERE id = ?", (r["id"],))
                    self._prune(new.parent)
                    done += 1
                except (OSError, BulkError) as e:
                    errors.append(str(e))
            return {"restored": done, "errors": errors[:20]}

    def clear(self) -> int:
        """Forget the rename log (files stay where they are; these renames can't be undone afterwards)."""
        n = self.db.execute("SELECT COUNT(*) AS n FROM renames")[0]["n"]
        self.db.execute("DELETE FROM renames")
        return n

    def batches(self, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT batch, COUNT(*) AS files, MIN(at) AS at, SUM(undone) AS undone FROM renames "
            "GROUP BY batch ORDER BY at DESC LIMIT ?", (limit,))]

    def _prune(self, folder: Path) -> None:
        """Remove folders left empty by a rename, up to (not including) the library root."""
        root = self._root(folder)
        while root is not None and folder != root and folder.is_relative_to(root):
            try:
                folder.rmdir()  # only succeeds when empty
            except OSError:
                return
            folder = folder.parent


# ---------------------------------------------------------------------------- covers

class CoverFinder:
    """Background job: for albums without a cover, look up the release on MusicBrainz and save the
    Cover Art Archive front image as cover.jpg in the album folder."""

    def __init__(self, db: Database, mb_client, on_saved=None):
        self.db = db
        self.mb = mb_client
        self.on_saved = on_saved
        self.status: dict = {"running": False, "done": 0, "total": 0, "saved": 0, "results": []}
        self._lock = threading.Lock()

    def missing(self, limit: int = 2000) -> list[dict]:
        from . import artwork
        albums: dict = {}
        for r in self.db.execute("SELECT album, COALESCE(albumartist, artist) AS artist, path FROM tracks "
                                 "WHERE album IS NOT NULL"):
            albums.setdefault((r["album"], r["artist"]), []).append(r["path"])
        out = []
        for (album, artist), paths in albums.items():
            folders = {str(Path(p).parent) for p in paths}
            if len(folders) != 1 or artwork.get(Path(paths[0])) is not None:
                continue
            out.append({"album": album, "artist": artist, "folder": folders.pop()})
            if len(out) >= limit:
                break
        return out

    def start(self, albums: list[dict] | None = None) -> dict:
        with self._lock:
            if self.status["running"]:
                return self.status
            self.status = {"running": True, "done": 0, "total": 0, "saved": 0, "results": []}
        # Finding the albums without a cover reads every album's files: do that in the background too,
        # so the request (and the browser's few connections, needed for playback) isn't held up.
        threading.Thread(target=self._run, args=(albums,), name="covers", daemon=True).start()
        return self.status

    def _run(self, albums: list[dict] | None) -> None:
        from .net import NetError, fetch_bytes
        from . import artwork
        try:
            todo = self.missing()
        except Exception:
            todo = []
        if albums:
            want = {(a.get("album"), a.get("artist")) for a in albums}
            todo = [a for a in todo if (a["album"], a["artist"]) in want]
        self.status["total"] = len(todo)
        for a in todo:
            result = {"album": a["album"], "artist": a["artist"], "status": "not found"}
            try:
                q = f'release:"{_q(a["album"])}"' + (f' AND artist:"{_q(a["artist"])}"' if a["artist"] else "")
                import urllib.parse
                data = self.mb._get("https://musicbrainz.org/ws/2/release/?fmt=json&limit=5&query="
                                    + urllib.parse.quote(q))
                for rel in (data.get("releases") or [])[:5]:
                    rid = rel.get("id")
                    if not isinstance(rid, str) or not re.fullmatch(r"[0-9a-f-]{36}", rid) or int(rel.get("score") or 0) < 85:
                        continue
                    try:
                        img, _ = fetch_bytes(f"https://coverartarchive.org/release/{rid}/front-500",
                                             service="Cover Art Archive", max_bytes=artwork.MAX_BYTES)
                    except NetError:
                        continue
                    if artwork.sniff(img) not in ("image/jpeg", "image/png"):
                        continue
                    folder = Path(a["folder"])
                    dest = folder / ("cover.jpg" if artwork.sniff(img) == "image/jpeg" else "cover.png")
                    if not any((folder / f"{n}{e}").exists() for n in artwork.FOLDER_NAMES for e in artwork.FOLDER_EXTS):
                        tmp = dest.with_suffix(".part")
                        tmp.write_bytes(img)
                        os.replace(tmp, dest)
                        result["status"] = "saved"
                        self.status["saved"] += 1
                    else:
                        result["status"] = "already had a cover file"
                    break
            except Exception as e:  # network/MusicBrainz errors: report and go on
                result["status"] = f"error: {str(e)[:120]}"
            self.status["results"] = (self.status["results"] + [result])[-200:]
            self.status["done"] += 1
        artwork.clear()
        self.status["running"] = False
        if self.on_saved:
            self.on_saved()


def _q(s: str) -> str:
    return re.sub(r'([+\-&|!(){}\[\]^"~*?:\\/])', r"\\\1", s or "")[:200]
