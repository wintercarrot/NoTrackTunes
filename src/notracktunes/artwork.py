"""Album art: embedded covers (ID3 APIC, FLAC/Ogg pictures, MP4 covr) or a cover file in the folder.

Everything is local; nothing is looked up online. Image bytes come from untrusted files, so only
JPEG/PNG/WebP/GIF are served (checked by magic bytes, not by what the tag claims), with a size cap.
"""

from __future__ import annotations

import base64
import threading
from collections import OrderedDict
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024
FOLDER_NAMES = ("cover", "folder", "front", "album", "albumart")
FOLDER_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def sniff(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def embedded(path: Path) -> bytes | None:
    try:
        import mutagen
        f = mutagen.File(path)
    except Exception:
        return None
    if f is None:
        return None
    pics = []
    try:
        tags = f.tags
        if tags is not None and hasattr(tags, "getall"):  # ID3
            pics = [(p.type, p.data) for p in tags.getall("APIC")]
        elif tags is not None and "covr" in tags:  # MP4
            pics = [(3, bytes(c)) for c in tags["covr"]]
        if not pics and getattr(f, "pictures", None):  # FLAC
            pics = [(p.type, p.data) for p in f.pictures]
        if not pics and tags is not None:  # Ogg/Opus
            from mutagen.flac import Picture
            for b64 in (tags.get("metadata_block_picture") or []):
                try:
                    p = Picture(base64.b64decode(b64))
                    pics.append((p.type, p.data))
                except Exception:
                    continue
    except Exception:
        return None
    pics = [(t, d) for t, d in pics if d and len(d) <= MAX_BYTES]
    if not pics:
        return None
    pics.sort(key=lambda p: 0 if p[0] == 3 else 1)  # 3 = front cover
    return pics[0][1]


def embed(path: Path, data: bytes) -> bool:
    """Write a front cover into the song itself (JPEG/PNG). False if the file type can't hold one."""
    import mutagen
    from mutagen.flac import Picture
    from mutagen.id3 import APIC, ID3
    from mutagen.mp4 import MP4Cover
    mime = sniff(data)
    if mime not in ("image/jpeg", "image/png") or len(data) > MAX_BYTES:
        return False
    try:
        f = mutagen.File(path)
        if f is None:
            return False
        if f.tags is None:
            f.add_tags()
        if isinstance(f.tags, ID3):
            f.tags.delall("APIC")
            f.tags.add(APIC(encoding=0, mime=mime, type=3, desc="", data=data))
        elif isinstance(f, mutagen.mp4.MP4):
            f.tags["covr"] = [MP4Cover(data, MP4Cover.FORMAT_JPEG if mime == "image/jpeg" else MP4Cover.FORMAT_PNG)]
        else:
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, mime, data
            if hasattr(f, "add_picture"):  # FLAC
                f.clear_pictures()
                f.add_picture(pic)
            elif path.suffix.lower() in (".ogg", ".oga", ".opus", ".spx"):
                f.tags["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
            else:
                return False
        f.save()
        return True
    except (mutagen.MutagenError, OSError, ValueError):
        return False


def _folder(path: Path) -> bytes | None:
    try:
        entries = {p.name.lower(): p for p in path.parent.iterdir() if p.is_file() and not p.is_symlink()}
    except OSError:
        return None
    for stem in FOLDER_NAMES:
        for ext in FOLDER_EXTS:
            p = entries.get(stem + ext)
            if p is not None and p.stat().st_size <= MAX_BYTES:
                try:
                    return p.read_bytes()
                except OSError:
                    return None
    return None


class ArtworkCache:
    """Small in-memory LRU keyed by (path, mtime)."""

    def __init__(self, max_items: int = 200):
        self._items: OrderedDict[tuple[str, int], tuple[bytes, str] | None] = OrderedDict()
        self._max = max_items
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def get(self, path: Path) -> tuple[bytes, str] | None:
        try:
            key = (str(path), path.stat().st_mtime_ns)
        except OSError:
            return None
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        result = None
        for data in (embedded(path), _folder(path)):
            if data and (mime := sniff(data)):
                result = (data, mime)
                break
        with self._lock:
            self._items[key] = result
            while len(self._items) > self._max:
                self._items.popitem(last=False)
        return result


_shared = ArtworkCache(max_items=500)


def get(path: Path) -> tuple[bytes, str] | None:
    """Cover for a track, from the shared cache (used by the API, insights and the cover finder)."""
    return _shared.get(path)


def clear() -> None:
    _shared.clear()
