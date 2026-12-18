"""Library scanner. READ-ONLY: never writes to audio files.

Tags are parsed with mutagen (a widely used, well-vetted library). All file
contents are treated as untrusted: parse errors are caught per-file, string
fields are length-capped, and numeric fields are parsed defensively.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import mutagen
from mutagen.id3 import ID3

from .db import Database

log = logging.getLogger(__name__)

AUDIO_EXTENSIONS = frozenset(
    {".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".mp4", ".aac", ".wav", ".aiff", ".aif", ".wv", ".ape",
     ".wma", ".asf", ".mpc", ".tta", ".dsf", ".dff", ".m4b", ".alac", ".spx"}
)
MAX_TAG_LEN = 512
_LEADING_INT = re.compile(r"^\s*(\d{1,6})")
# Raw ID3 frames for containers where easy=True doesn't normalize (WAV, AIFF).
# Other tag kinds without an "easy" mode use other key names: APEv2 (APE, WavPack, Musepack, TTA) and
# ASF (WMA). Tried in order after the normal key.
_ALT_KEYS = {"albumartist": ("album artist", "albumartist", "WM/AlbumArtist"), "tracknumber": ("track", "WM/TrackNumber"),
             "discnumber": ("disc", "WM/PartOfSet"), "date": ("year", "WM/Year"), "album": ("WM/AlbumTitle",),
             "artist": ("Author",), "title": ("Title",), "genre": ("WM/Genre",), "musicbrainz_trackid": ("MusicBrainz/Track Id",)}
_ID3_FRAMES = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "albumartist": "TPE2",
               "genre": "TCON", "date": "TDRC", "tracknumber": "TRCK", "discnumber": "TPOS"}


@dataclass
class ScanResult:
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    errors: int = 0
    error_files: list = field(default_factory=list)


def _clean_str(value) -> str | None:
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    s = str(value).replace("\x00", "").strip()
    return s[:MAX_TAG_LEN] or None


def _clean_int(value) -> int | None:
    s = _clean_str(value)
    if not s:
        return None
    m = _LEADING_INT.match(s)  # handles "3/12" and "2004-05-01"
    return int(m.group(1)) if m else None


def read_tags(path: Path) -> dict:
    """Return normalized metadata for an audio file. Missing tags -> None.
    Falls back to the filename for the title so untagged files stay usable."""
    meta: dict = {"title": None, "artist": None, "album": None, "albumartist": None,
                  "genre": None, "year": None, "track_no": None, "disc_no": None,
                  "duration": None, "format": path.suffix.lower().lstrip("."), "mb_recording_id": None,
                  **read_replaygain(path)}
    audio = mutagen.File(path, easy=True)
    if audio is not None:
        tags = audio.tags

        def get(key: str):
            if tags is None:
                return None
            if isinstance(tags, ID3):
                frame = tags.get(_ID3_FRAMES.get(key, ""))
                return [str(t) for t in frame.text] if frame is not None and hasattr(frame, "text") else None
            for k in (key, *_ALT_KEYS.get(key, ())):
                try:
                    v = tags.get(k)
                except Exception:
                    v = None
                if v:
                    return [str(getattr(x, "value", x)) for x in v] if isinstance(v, list) else str(v)
            return None
        meta.update(
            title=_clean_str(get("title")),
            artist=_clean_str(get("artist")),
            album=_clean_str(get("album")),
            albumartist=_clean_str(get("albumartist")),
            genre=_clean_str(get("genre")),
            year=_clean_int(get("date") or get("year")),
            track_no=_clean_int(get("tracknumber")),
            disc_no=_clean_int(get("discnumber")),
            mb_recording_id=_clean_str(get("musicbrainz_trackid")),
        )
        length = getattr(audio.info, "length", None)
        if isinstance(length, (int, float)) and 0 <= length < 10**7:
            meta["duration"] = float(length)
    if not meta["title"]:
        meta["title"] = path.stem[:MAX_TAG_LEN]
    return meta


_RG_KEYS = {"replaygain_track_gain": "rg_track_gain", "replaygain_album_gain": "rg_album_gain",
            "replaygain_track_peak": "rg_track_peak", "replaygain_album_peak": "rg_album_peak"}
_NUMBER = re.compile(r"^\s*([+-]?\d{1,3}(?:\.\d+)?)")


def read_replaygain(path: Path) -> dict:
    """ReplayGain values (gain in dB, peak as linear amplitude) from ID3 TXXX, Vorbis comments or MP4
    freeform atoms. Out-of-range or malformed values are ignored."""
    out = dict.fromkeys(_RG_KEYS.values())
    try:
        audio = mutagen.File(path)
        tags = audio.tags if audio is not None else None
        items = list(tags.items()) if tags is not None else []
    except Exception:
        return out
    for key, value in items:
        k = str(key).lower()
        for prefix in ("txxx:", "----:com.apple.itunes:"):
            if k.startswith(prefix):
                k = k[len(prefix):]
        col = _RG_KEYS.get(k)
        if col is None:
            continue
        v = getattr(value, "text", value)
        if isinstance(v, list):
            v = v[0] if v else None
        if isinstance(v, bytes):  # MP4 freeform
            v = v.decode("utf-8", "replace")
        m = _NUMBER.match(str(v))
        if not m:
            continue
        num = float(m.group(1))
        ok = (-60 <= num <= 30) if col.endswith("gain") else (0 < num <= 10)
        if ok:
            out[col] = num
    return out


def iter_audio_files(root: Path):
    # followlinks=False: don't escape the library root via symlinked dirs.
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            # Skip hidden files, Syncthing conflict copies and temp files (not real tracks).
            if name.startswith((".", "~syncthing~")) or ".sync-conflict-" in name:
                continue
            p = Path(dirpath) / name
            if p.suffix.lower() in AUDIO_EXTENSIONS and p.is_file() and not p.is_symlink():
                yield p


_UPSERT_SQL = """INSERT INTO tracks (path, mtime_ns, size, title, artist, album, albumartist, genre,
                       year, track_no, disc_no, duration, format, mb_recording_id,
                       rg_track_gain, rg_album_gain, rg_track_peak, rg_album_peak, added)
   VALUES (:path, :mtime_ns, :size, :title, :artist, :album, :albumartist, :genre,
           :year, :track_no, :disc_no, :duration, :format, :mb_recording_id,
           :rg_track_gain, :rg_album_gain, :rg_track_peak, :rg_album_peak, unixepoch('subsec'))
   ON CONFLICT(path) DO UPDATE SET
     mtime_ns=excluded.mtime_ns, size=excluded.size, title=excluded.title,
     artist=excluded.artist, album=excluded.album, albumartist=excluded.albumartist,
     genre=excluded.genre, year=excluded.year, track_no=excluded.track_no,
     disc_no=excluded.disc_no, duration=excluded.duration, format=excluded.format,
     mb_recording_id=excluded.mb_recording_id, rg_track_gain=excluded.rg_track_gain,
     rg_album_gain=excluded.rg_album_gain, rg_track_peak=excluded.rg_track_peak, rg_album_peak=excluded.rg_album_peak"""


def _upsert(db: Database, key: str, st: os.stat_result, meta: dict) -> None:
    db.execute(_UPSERT_SQL, {"path": key, "mtime_ns": st.st_mtime_ns, "size": st.st_size, **meta})


def index_file(db: Database, path: Path) -> int:
    """Index (or re-index) a single file; returns its track id. Raises on unreadable input."""
    path = path.resolve()
    meta = read_tags(path)
    _upsert(db, str(path), path.stat(), meta)
    return db.execute("SELECT id FROM tracks WHERE path = ?", (str(path),))[0]["id"]


def scan_library(db: Database, roots: tuple[Path, ...]) -> ScanResult:
    """Incrementally sync the index with disk (by mtime + size)."""
    result = ScanResult()
    known = {row["path"]: (row["mtime_ns"], row["size"]) for row in db.execute("SELECT path, mtime_ns, size FROM tracks")}
    seen: set[str] = set()
    missing_roots: list[str] = []

    for root in roots:
        if not root.is_dir():
            # e.g. an unmounted drive: keep its tracks (and playlists) rather than purging them.
            log.warning("Library path does not exist or is not a directory: %s", root)
            missing_roots.append(str(root) + os.sep)
            continue
        for path in iter_audio_files(root):
            key = str(path)
            seen.add(key)
            try:
                st = path.stat()
                if known.get(key) == (st.st_mtime_ns, st.st_size):
                    result.unchanged += 1
                    continue
                meta = read_tags(path)
            except Exception as e:  # untrusted input: never let one file break the scan
                log.warning("Skipping unreadable file %s: %s", path, e)
                result.errors += 1
                if len(result.error_files) < 200:
                    result.error_files.append({"path": key, "error": str(e)[:200]})
                continue
            _upsert(db, key, st, meta)
            if key in known:
                result.updated += 1
            else:
                result.added += 1

    # Remember unreadable files for "library health" (only the ones still unreadable after this scan).
    import json
    db.execute("INSERT INTO kv (key, value) VALUES ('scan_errors', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (json.dumps(result.error_files),))
    removed = [p for p in known if p not in seen and not any(p.startswith(m) for m in missing_roots)]
    with db.transaction() as conn:
        conn.executemany("DELETE FROM tracks WHERE path = ?", [(p,) for p in removed])
    result.removed = len(removed)
    return result
