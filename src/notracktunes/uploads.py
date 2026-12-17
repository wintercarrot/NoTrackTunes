"""Songs uploaded from the phone: staged, checked like downloads, de-duplicated, then filed into the library."""

from __future__ import annotations

import re
import secrets
import shutil
from pathlib import Path

from .db import Database
from .downloads import _unique_path, validate_staged_file
from .matching import norm
from .scanner import AUDIO_EXTENSIONS, index_file, read_tags


class UploadError(Exception):
    def __init__(self, msg: str, status: int = 422):
        super().__init__(msg)
        self.status = status


_UNSAFE = re.compile(r'[\x00-\x1f/\\:*?"<>|]+')


def _safe(part: str | None, fallback: str) -> str:
    s = _UNSAFE.sub("_", (part or "").strip()).strip(" .")[:100]
    return s or fallback


def stage_name(filename: str) -> str:
    name = Path(filename.replace("\\", "/")).name
    ext = Path(name).suffix.lower()
    if ext not in AUDIO_EXTENSIONS:
        raise UploadError("Not a supported audio file type.")
    return f"{secrets.token_hex(8)}{ext}"


def accept_upload(db: Database, staged: Path, staging: Path, dest: Path) -> dict:
    if not validate_staged_file(staged, staging):
        raise UploadError("That file isn't playable audio.")
    meta = read_tags(staged)
    artist, title, dur = meta.get("artist"), meta.get("title"), meta.get("duration")
    if title:
        for r in db.execute("SELECT id, artist, duration FROM tracks WHERE title = ? COLLATE NOCASE", (title,)):
            same_artist = norm(r["artist"]) == norm(artist)
            close = dur is None or r["duration"] is None or abs(r["duration"] - dur) <= 3
            if same_artist and close:
                return {"track_id": r["id"], "duplicate": True}
    folder = dest / _safe(meta.get("albumartist") or artist, "Unknown artist") / _safe(meta.get("album"), "Unknown album")
    stem = _safe(title, "Untitled")
    if meta.get("track_no"):
        stem = f"{int(meta['track_no']):02d} {stem}"
    target = _unique_path(folder / f"{stem}{staged.suffix.lower()}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(staged), str(target))
    return {"track_id": index_file(db, target), "duplicate": False}
