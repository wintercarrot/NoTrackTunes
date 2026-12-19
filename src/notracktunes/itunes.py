"""iTunes / Apple Music library folders: recognise them, and read covers from their artwork cache.

Music.app keeps its own database of where every file is (.itl / .musicdb). Moving or trashing files
behind its back makes them show up as "missing" there, so the cleanup greys those steps out while the
user still uses Music.app.

Covers: Music.app/iTunes stores downloaded and added artwork in "Album Artwork/…/<LibID>-<TrackID>.itc"
(not in the songs). An .itc file is a small container ("itch" header, then "item" blocks) holding the
plain JPEG/PNG. The track id is the song's "Persistent ID"; a Library.xml export maps it to the file.
"""

from __future__ import annotations

import plistlib
import re
import struct
from pathlib import Path

from .playlist_io import file_path

DB_FILES = {".itl", ".musicdb", ".itdb"}
DB_NAMES = {"itunes library.itl", "music library.musiclibrary", "library.musicdb", "itunes music library.xml",
            "itunes library extras.itdb", "itunes library genius.itdb", "sentinel"}
MEDIA_DIRS = {"itunes media", "music media", "media.localized", "itunes music"}
OWN_DIRS = {"album artwork", "previous itunes libraries", "itunes library.itlp", "music library.musiclibrary",
            "automatically add to itunes", "automatically add to music.localized", "automatically add to itunes.localized"}
MAX_ITC = 20 * 1024 * 1024
_ITC_NAME = re.compile(r"^([0-9A-Fa-f]{16})-([0-9A-Fa-f]{16})\.itc2?$")


def is_music_app_marker(rel_parts: tuple[str, ...], name: str) -> str | None:
    """Why this file shows the folder is (or was) used by iTunes / Music.app, or None."""
    low = name.lower()
    if Path(low).suffix in DB_FILES or low in DB_NAMES:
        return "library database"
    if low.endswith((".itc", ".itc2")):
        return "artwork cache"
    if any(p.lower() in OWN_DIRS for p in rel_parts):
        return "Music.app folder"
    return None


def is_own_file(rel_parts: tuple[str, ...], name: str) -> bool:
    """Files Music.app itself manages (database, artwork cache, its own folders): never touched."""
    return is_music_app_marker(rel_parts, name) is not None


def itc_image(data: bytes) -> bytes | None:
    """The biggest JPEG/PNG inside an .itc / .itc2 file."""
    if len(data) < 16 or len(data) > MAX_ITC:
        return None
    best = None
    # Walk the blocks if the layout is the known one; otherwise fall back to searching for image starts.
    try:
        head = struct.unpack(">I", data[:4])[0]
        if data[4:8] == b"itch" and 8 <= head < len(data):
            pos = head
            while pos + 12 <= len(data):
                size = struct.unpack(">I", data[pos:pos + 4])[0]
                if data[pos + 4:pos + 8] != b"item" or size < 12 or pos + size > len(data):
                    break
                img = _find_image(data[pos + 8:pos + size])
                if img and (best is None or len(img) > len(best)):
                    best = img
                pos += size
    except struct.error:
        best = None
    return best or _find_image(data)


def _find_image(chunk: bytes) -> bytes | None:
    for sig, kind in ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg")):
        i = chunk.find(sig)
        if i >= 0:
            img = chunk[i:]
            if kind == "png":
                end = img.find(b"IEND")
                img = img[:end + 8] if end >= 0 else img
            else:
                end = img.rfind(b"\xff\xd9")
                img = img[:end + 2] if end > 0 else img
            return img if len(img) > 100 else None
    return None


def itc_ids(path: Path) -> tuple[str, str] | None:
    """(library id, track persistent id) from the file name, upper case."""
    m = _ITC_NAME.match(path.name)
    return (m.group(1).upper(), m.group(2).upper()) if m else None


def persistent_ids(xml: bytes) -> dict[str, str]:
    """Library.xml export → {persistent id: file path}."""
    if b"<!entity" in xml[:200000].lower():
        return {}
    try:
        pl = plistlib.loads(xml, fmt=plistlib.FMT_XML)
    except Exception:
        return {}
    out = {}
    for t in (pl.get("Tracks") or {}).values():
        if isinstance(t, dict) and isinstance(t.get("Persistent ID"), str):
            p = file_path(t.get("Location"))
            if p:
                out[t["Persistent ID"].upper()] = p
    return out
