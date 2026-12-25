"""Tagging subsystem (optional; only constructed when features.tagging is on).

Guarantees:
- Nothing is written without an explicit apply request for specific fields.
- Before every write, the file's previous values are read from the file itself
  and stored in tag_history, so every change can be reverted.
- A revert refuses to run if the tags were changed again since (unless forced).
- MusicBrainz is only contacted when the user asks for a lookup.
"""

from __future__ import annotations

import json
import uuid
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import mutagen
from mutagen.id3 import ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK

from .db import Database
from .net import NetError, request_json
from .scanner import index_file

# Fields the app is allowed to write. Everything else in a file is left alone.
WRITABLE_FIELDS = (
    "title", "artist", "album", "albumartist", "date", "tracknumber", "discnumber", "genre",
    "musicbrainz_trackid", "musicbrainz_albumid", "musicbrainz_artistid",
)
MAX_VALUE_LEN = 500
# For containers with raw ID3 (WAV/AIFF) where mutagen has no "easy" interface.
_ID3_FRAMES = {"title": TIT2, "artist": TPE1, "album": TALB, "albumartist": TPE2,
               "date": TDRC, "tracknumber": TRCK, "discnumber": TPOS, "genre": TCON}

SCHEMA = """
CREATE TABLE IF NOT EXISTS tag_history (
    id         INTEGER PRIMARY KEY,
    track_id   INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    source     TEXT NOT NULL,
    old_values TEXT NOT NULL,   -- {field: value | null}
    new_values TEXT NOT NULL,
    applied_at REAL NOT NULL,
    reverted_at REAL
);
"""


class TaggingError(Exception):
    pass


class ConflictError(TaggingError):
    pass


# ---------------------------------------------------------------------------
# File tag access
# ---------------------------------------------------------------------------

class TagFile:
    """Uniform read/write over the WRITABLE_FIELDS of one audio file."""

    def __init__(self, path: Path):
        self.path = path
        audio = mutagen.File(path, easy=True)
        if audio is None:
            raise TaggingError("Unsupported or unreadable audio file")
        if audio.tags is None:
            audio.add_tags()
        self.audio = audio
        self.raw_id3 = isinstance(audio.tags, ID3)

    def supported(self, field: str) -> bool:
        return field in _ID3_FRAMES if self.raw_id3 else field in WRITABLE_FIELDS

    def get(self, field: str) -> str | None:
        tags = self.audio.tags
        try:
            if self.raw_id3:
                frame = tags.get(_ID3_FRAMES[field].__name__) if field in _ID3_FRAMES else None
                values = [str(t) for t in frame.text] if frame is not None else None
            else:
                values = tags.get(field)
        except (KeyError, ValueError):
            values = None
        if not values:
            return None
        return str(values[0])[:MAX_VALUE_LEN] or None

    def set(self, field: str, value: str | None) -> None:
        if not self.supported(field):
            raise TaggingError(f"Field {field!r} can't be written to {self.path.suffix} files")
        tags = self.audio.tags
        if self.raw_id3:
            frame = _ID3_FRAMES[field]
            tags.delall(frame.__name__)
            if value is not None:
                tags.add(frame(encoding=3, text=[value]))
        elif value is None:
            if field in tags:
                del tags[field]
        else:
            tags[field] = [value]

    def save(self) -> None:
        self.audio.save()

    def snapshot(self) -> dict[str, str | None]:
        return {f: self.get(f) for f in WRITABLE_FIELDS if self.supported(f)}


# ---------------------------------------------------------------------------
# MusicBrainz client
# ---------------------------------------------------------------------------

class MusicBrainzClient:
    BASE = "https://musicbrainz.org/ws/2"
    # Generic, non-identifying User-Agent (MusicBrainz asks for an app name/version).

    def __init__(self, min_interval: float = 1.1, opener=urllib.request.urlopen):
        self._lock = threading.Lock()
        self._last = 0.0
        self._min_interval = min_interval
        self._open = opener

    @staticmethod
    def _phrase(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def search_recordings(self, title: str, artist: str | None = None,
                          album: str | None = None, limit: int = 25) -> list[dict]:
        parts = [f"recording:{self._phrase(title[:200])}"]
        if artist:
            parts.append(f"artist:{self._phrase(artist[:200])}")
        if album:
            parts.append(f"release:{self._phrase(album[:200])}")
        params = urllib.parse.urlencode({"query": " AND ".join(parts), "fmt": "json", "limit": limit})
        return self._get(f"{self.BASE}/recording?{params}").get("recordings", [])

    def search_song(self, title: str, artist: str, duration: float | None, live: bool = False) -> list[dict]:
        """For automatic tagging: only official releases of about this length. A plain search for a famous
        song returns dozens of concert recordings before the one everybody knows."""
        q = f"recording:{self._phrase(title[:200])} AND artist:{self._phrase(artist[:200])} AND status:official"
        if duration:
            q += f" AND dur:[{max(0, int((duration - 10) * 1000))} TO {int((duration + 10) * 1000)}]"
        if not live:
            q += " AND NOT secondarytype:live"
        params = urllib.parse.urlencode({"query": q, "fmt": "json", "limit": 100})
        return self._get(f"{self.BASE}/recording?{params}").get("recordings", [])

    def genre(self, recording_id: str | None, artist_id: str | None) -> str | None:
        """Best MusicBrainz genre for a recording (falls back to the artist's genres)."""
        for kind, mbid in (("recording", recording_id), ("artist", artist_id)):
            if not mbid or not re.fullmatch(r"[0-9a-f-]{36}", mbid):
                continue
            data = self._get(f"{self.BASE}/{kind}/{mbid}?inc=genres&fmt=json")
            gs = [g for g in data.get("genres") or [] if isinstance(g, dict) and _s(g.get("name"))]
            if gs:
                best = max(gs, key=lambda g: g.get("count") or 0)["name"]
                return " ".join(w[:1].upper() + w[1:] for w in str(best).split(" "))[:100]
        return None

    def _get(self, url: str) -> dict:
        with self._lock:  # MusicBrainz rate limit: ~1 request/second
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                return request_json(url, service="MusicBrainz", opener=self._open)
            except NetError as e:
                raise TaggingError(str(e)) from e
            finally:
                self._last = time.monotonic()


def _s(value) -> str | None:
    if value is None:
        return None
    s = str(value).replace("\x00", "").strip()
    return s[:MAX_VALUE_LEN] or None


def _credit(credits) -> tuple[str | None, str | None]:
    if not isinstance(credits, list) or not credits:
        return None, None
    name = "".join(f"{c.get('name', '')}{c.get('joinphrase', '')}" for c in credits if isinstance(c, dict))
    first = credits[0].get("artist", {}) if isinstance(credits[0], dict) else {}
    return _s(name), _s(first.get("id"))


def rank_candidates(cands: list[dict], current: dict) -> list[dict]:
    """MusicBrainz scores many releases equally; prefer the likely-correct one."""
    want_album = (current.get("album") or "").casefold()

    def key(c):
        t = c["tags"]
        album = (t.get("album") or "").casefold()
        compilation = (t.get("albumartist") or "").casefold() in ("various artists", "")
        return (
            -(c.get("score") or 0),
            0 if want_album and album == want_album else 1,
            1 if compilation else 0,
            0 if t.get("date") else 1,
            t.get("date") or "9999",
        )
    return sorted(cands, key=key)


def candidates_from_recordings(recordings: list[dict], max_candidates: int = 30) -> list[dict]:
    """Flatten MusicBrainz recordings x releases into tag proposals."""
    out = []
    for rec in recordings:
        if not isinstance(rec, dict):
            continue
        artist, artist_id = _credit(rec.get("artist-credit"))
        base = {"title": _s(rec.get("title")), "artist": artist,
                "musicbrainz_trackid": _s(rec.get("id")), "musicbrainz_artistid": artist_id}
        length = rec.get("length")
        extra = {"length": length / 1000 if isinstance(length, (int, float)) else None,
                 "note": _s(rec.get("disambiguation"))}
        releases = [r for r in rec.get("releases") or [] if isinstance(r, dict)] or [None]
        for rel in releases[:6]:
            tags = dict(base)
            label = None
            ids = {"release": None, "release_group": None}
            if rel:
                ids = {"release": _s(rel.get("id")), "release_group": _s((rel.get("release-group") or {}).get("id"))}
                rel_artist, _ = _credit(rel.get("artist-credit"))
                media = (rel.get("media") or [{}])[0] or {}
                track = (media.get("track") or [{}])[0] or {}
                tags.update(album=_s(rel.get("title")), albumartist=rel_artist or artist,
                            date=_s(rel.get("date")), musicbrainz_albumid=_s(rel.get("id")),
                            tracknumber=_s(track.get("number")),
                            discnumber=_s(media.get("position")))
                label = " · ".join(filter(None, [tags["album"], tags["date"], _s(rel.get("country"))]))
            out.append({"score": rec.get("score"), "label": label,
                        **{k: v for k, v in {**extra, **ids}.items() if v is not None},
                        "tags": {k: v for k, v in tags.items() if v is not None}})
            if len(out) >= max_candidates:
                return out
    return out


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class TaggingService:
    def __init__(self, db: Database, roots: tuple[Path, ...], client: MusicBrainzClient | None = None):
        self.db = db
        self.roots = roots
        self.client = client or MusicBrainzClient()
        with db.transaction() as conn:
            conn.executescript(SCHEMA)
            if "batch" not in {r["name"] for r in conn.execute("PRAGMA table_info(tag_history)")}:
                conn.execute("ALTER TABLE tag_history ADD COLUMN batch TEXT")

    def _path(self, track_id: int) -> Path:
        rows = self.db.execute("SELECT path FROM tracks WHERE id = ?", (track_id,))
        if not rows:
            raise LookupError("Track not found")
        path = Path(rows[0]["path"]).resolve()
        if not any(path.is_relative_to(r) for r in self.roots) or not path.is_file():
            raise LookupError("Track file not available")
        return path

    def current(self, track_id: int) -> dict:
        tf = TagFile(self._path(track_id))
        return {"tags": tf.snapshot(), "writable": [f for f in WRITABLE_FIELDS if tf.supported(f)]}

    def lookup(self, track_id: int, title: str | None = None, artist: str | None = None,
               album: str | None = None) -> dict:
        cur = self.current(track_id)
        tags = cur["tags"]
        row = self.db.execute("SELECT title FROM tracks WHERE id = ?", (track_id,))[0]
        title = title or tags.get("title") or row["title"]
        artist = artist if artist is not None else tags.get("artist")
        album = album if album is not None else tags.get("album")
        if not title:
            raise TaggingError("Need at least a title to search")
        recs = self.client.search_recordings(title, artist or None, album or None)
        if not recs and album:  # retry without the album, which is often what mismatches
            recs = self.client.search_recordings(title, artist or None)
        cands = rank_candidates(candidates_from_recordings(recs), tags)[:12]
        # Genre: one extra lookup for the best match (search results carry no genres).
        if cands and "genre" in cur["writable"]:
            top = cands[0]["tags"]
            try:
                g = self.client.genre(top.get("musicbrainz_trackid"), top.get("musicbrainz_artistid"))
            except TaggingError:
                g = None
            if g:
                for c in cands:
                    if c["tags"].get("musicbrainz_trackid") == top.get("musicbrainz_trackid") or \
                       c["tags"].get("musicbrainz_artistid") == top.get("musicbrainz_artistid"):
                        c["tags"]["genre"] = g
        for c in cands:
            c["tags"] = {k: v for k, v in c["tags"].items() if k in cur["writable"]}
            c["changes"] = {k: [tags.get(k), v] for k, v in c["tags"].items() if tags.get(k) != v}
        return {**cur, "query": {"title": title, "artist": artist, "album": album}, "candidates": cands}

    def apply(self, track_id: int, values: dict[str, str | None], source: str = "musicbrainz",
              batch: str | None = None) -> dict:
        unknown = set(values) - set(WRITABLE_FIELDS)
        if unknown:
            raise TaggingError(f"Not writable: {sorted(unknown)}")
        if not values:
            raise TaggingError("No fields selected")
        clean = {k: (_s(v) if v is not None else None) for k, v in values.items()}
        path = self._path(track_id)
        tf = TagFile(path)
        for f in clean:
            if not tf.supported(f):
                raise TaggingError(f"Field {f!r} can't be written to {path.suffix} files")
        old = {f: tf.get(f) for f in clean}
        changed = {f: v for f, v in clean.items() if old[f] != v}
        if not changed:
            return {"changed": {}, "history_id": None}
        # Record the old values BEFORE touching the file.
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO tag_history (track_id, source, old_values, new_values, applied_at, batch) VALUES (?, ?, ?, ?, ?, ?)",
                (track_id, source, json.dumps({f: old[f] for f in changed}), json.dumps(changed), time.time(), batch))
            hid = cur.lastrowid
        try:
            for f, v in changed.items():
                tf.set(f, v)
            tf.save()
        except Exception as e:
            self.db.execute("DELETE FROM tag_history WHERE id = ?", (hid,))
            raise TaggingError(f"Could not write tags: {e}") from e
        index_file(self.db, path)
        return {"changed": changed, "history_id": hid}

    def apply_bulk(self, track_ids: list[int], values: dict[str, str | None]) -> dict:
        """Same values for many songs (e.g. fix the artist of a whole album). Undo with revert_batch()."""
        if not track_ids:
            raise TaggingError("No songs selected")
        if len(track_ids) > 5000:
            raise TaggingError("Too many songs at once (max 5000)")
        unknown = set(values) - set(WRITABLE_FIELDS)
        if unknown or not values:
            raise TaggingError(f"Not writable: {sorted(unknown)}" if unknown else "No fields selected")
        batch = uuid.uuid4().hex
        changed, errors = 0, []
        for tid in dict.fromkeys(track_ids):
            try:
                if self.apply(tid, values, source="bulk", batch=batch)["changed"]:
                    changed += 1
            except (TaggingError, LookupError) as e:
                errors.append({"track_id": tid, "error": str(e)})
        return {"batch": batch if changed else None, "changed": changed, "errors": errors[:50],
                "failed": len(errors)}

    def revert_batch(self, batch: str, force: bool = False) -> dict:
        rows = self.db.execute("SELECT id FROM tag_history WHERE batch = ? AND reverted_at IS NULL ORDER BY id DESC", (batch,))
        if not rows:
            raise LookupError("Nothing to undo")
        done, errors = 0, []
        for r in rows:
            try:
                self.revert(r["id"], force=force)
                done += 1
            except (TaggingError, LookupError) as e:
                errors.append(str(e))
        return {"reverted": done, "errors": errors[:20]}

    def clear_history(self, batches_only: bool = False) -> int:
        """Forget tag changes (the files keep their current tags; the changes can't be reverted afterwards)."""
        where = " WHERE batch IS NOT NULL" if batches_only else ""
        n = self.db.execute("SELECT COUNT(*) AS n FROM tag_history" + where)[0]["n"]
        self.db.execute("DELETE FROM tag_history" + where)
        return n

    def batches(self, limit: int = 50) -> list[dict]:
        rows = self.db.execute(
            "SELECT batch, COUNT(*) AS songs, MIN(applied_at) AS at, MAX(new_values) AS sample, "
            "SUM(reverted_at IS NOT NULL) AS reverted FROM tag_history WHERE batch IS NOT NULL "
            "GROUP BY batch ORDER BY at DESC LIMIT ?", (limit,))
        return [{**dict(r), "sample": json.loads(r["sample"])} for r in rows]

    def history(self, track_id: int | None = None, limit: int = 200) -> list[dict]:
        sql = ("SELECT h.*, t.title AS track_title, t.artist AS track_artist FROM tag_history h "
               "JOIN tracks t ON t.id = h.track_id")
        params: tuple = ()
        if track_id is not None:
            sql += " WHERE h.track_id = ?"
            params = (track_id,)
        rows = self.db.execute(sql + " ORDER BY h.id DESC LIMIT ?", (*params, limit))
        out = []
        for r in rows:
            d = dict(r)
            d["old_values"] = json.loads(d["old_values"])
            d["new_values"] = json.loads(d["new_values"])
            out.append(d)
        return out

    def revert(self, history_id: int, force: bool = False) -> dict:
        rows = self.db.execute("SELECT * FROM tag_history WHERE id = ?", (history_id,))
        if not rows:
            raise LookupError("History entry not found")
        h = dict(rows[0])
        if h["reverted_at"]:
            raise ConflictError("Already reverted")
        old, new = json.loads(h["old_values"]), json.loads(h["new_values"])
        path = self._path(h["track_id"])
        tf = TagFile(path)
        drift = {f: tf.get(f) for f in new if tf.get(f) != new[f]}
        if drift and not force:
            raise ConflictError(f"Tags changed since this edit: {sorted(drift)}. Use force to revert anyway.")
        for f, v in old.items():
            tf.set(f, v)
        tf.save()
        self.db.execute("UPDATE tag_history SET reverted_at = ? WHERE id = ?", (time.time(), history_id))
        index_file(self.db, path)
        return {"reverted": old}
