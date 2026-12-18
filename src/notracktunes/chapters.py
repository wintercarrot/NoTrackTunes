"""Chapters of audiobooks / long files: MP4/M4B chapters, ID3 CHAP frames, Vorbis CHAPTERxxx comments."""

from __future__ import annotations

import re
from pathlib import Path

MAX = 1000


def _clean(s, n: int = 200) -> str:
    return str(s or "").replace("\x00", "").strip()[:n]


def read_chapters(path: Path) -> list[dict]:
    try:
        import mutagen
        f = mutagen.File(path)
    except Exception:
        return []
    if f is None:
        return []
    out: list[dict] = []
    try:
        chs = getattr(f, "chapters", None)  # MP4 (mutagen >= 1.46)
        if chs:
            for c in list(chs)[:MAX]:
                out.append({"start": float(c.start), "title": _clean(c.title)})
        tags = f.tags
        if not out and tags is not None and hasattr(tags, "getall"):  # ID3
            for c in tags.getall("CHAP")[:MAX]:
                title = ""
                sub = getattr(c, "sub_frames", None)
                if sub and "TIT2" in sub:
                    title = _clean(sub["TIT2"].text[0] if sub["TIT2"].text else "")
                out.append({"start": c.start_time / 1000.0, "title": title})
        if not out and tags is not None and hasattr(tags, "keys"):  # Vorbis: CHAPTER001=00:00:00.000, CHAPTER001NAME=...
            for k in sorted(k for k in tags.keys() if re.fullmatch(r"(?i)chapter\d{3}", k))[:MAX]:
                v = tags[k][0] if isinstance(tags[k], list) else tags[k]
                m = re.fullmatch(r"(\d+):(\d\d):(\d\d(?:\.\d+)?)", str(v).strip())
                if not m:
                    continue
                name = tags.get(k + "NAME") or tags.get(k.lower() + "name") or [""]
                out.append({"start": int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)),
                            "title": _clean(name[0] if isinstance(name, list) else name)})
    except Exception:
        return []
    out.sort(key=lambda c: c["start"])
    for i, c in enumerate(out):
        c["title"] = c["title"] or f"Chapter {i + 1}"
    return out
