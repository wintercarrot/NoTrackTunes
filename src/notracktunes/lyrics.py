"""Lyrics from your own files only: a .lrc file next to the song, or lyrics embedded in its tags.
Nothing is looked up online. Synced (LRC / ID3 SYLT) lyrics come with timestamps."""

from __future__ import annotations

import re
from pathlib import Path

import mutagen

MAX_BYTES = 512 * 1024
_TIME = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_META = re.compile(r"^\[(ar|ti|al|by|offset|length|re|ve|au|#):", re.I)
_OFFSET = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]", re.I | re.M)
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean(s: str) -> str:
    return _CTRL.sub("", s).strip()


def parse_lrc(text: str) -> list[dict] | None:
    """[mm:ss.xx]line → [{"t": seconds, "line": str}], or None if the text has no timestamps."""
    offset = 0.0
    if m := _OFFSET.search(text):
        offset = int(m.group(1)) / 1000.0
    out = []
    for raw in text.splitlines()[:5000]:
        raw = raw.strip()
        if not raw or _META.match(raw):
            continue
        stamps = list(_TIME.finditer(raw))
        if not stamps or stamps[0].start() != 0:
            continue
        line = _clean(raw[stamps[-1].end():])
        # Enhanced LRC word timings <mm:ss.xx> → drop
        line = re.sub(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>", "", line).strip()
        for s in stamps:
            frac = s.group(3) or "0"
            t = int(s.group(1)) * 60 + int(s.group(2)) + int(frac) / (10 ** len(frac)) - offset
            out.append({"t": round(max(0.0, t), 3), "line": line[:500]})
    if not out:
        return None
    out.sort(key=lambda x: x["t"])
    return out


def _sidecar(path: Path) -> str | None:
    for cand in (path.with_suffix(".lrc"), path.with_suffix(".LRC"), path.with_name(path.name + ".lrc")):
        try:
            if cand.is_file() and not cand.is_symlink() and cand.stat().st_size <= MAX_BYTES:
                data = cand.read_bytes()
                for enc in ("utf-8-sig", "utf-16", "cp1252"):
                    try:
                        return data.decode(enc)
                    except UnicodeDecodeError:
                        continue
        except OSError:
            continue
    return None


def _embedded(path: Path) -> tuple[str | None, list[dict] | None]:
    try:
        f = mutagen.File(path)
    except Exception:
        return None, None
    tags = getattr(f, "tags", None)
    if not tags:
        return None, None
    text, synced = None, None
    # ID3 (MP3, WAV, AIFF)
    if hasattr(tags, "getall"):
        try:
            for fr in tags.getall("SYLT"):
                lines = [{"t": round(ms / 1000.0, 3), "line": _clean(str(txt))[:500]} for txt, ms in fr.text
                         if isinstance(ms, int)] if fr.format == 2 else []
                if lines:
                    synced = sorted(lines, key=lambda x: x["t"]); break
            for fr in tags.getall("USLT"):
                if str(fr.text).strip():
                    text = str(fr.text); break
        except Exception:
            pass
    else:
        try:
            keys = {k.lower(): k for k in tags.keys()}
            for k in ("lyrics", "unsyncedlyrics", "\xa9lyr", "syncedlyrics"):
                if k in keys:
                    v = tags[keys[k]]
                    v = v[0] if isinstance(v, list) and v else v
                    if isinstance(v, bytes):
                        v = v.decode("utf-8", "replace")
                    if isinstance(v, str) and v.strip():
                        text = v; break
        except Exception:
            pass
    if text is not None:
        text = text[:MAX_BYTES]
    return text, synced


def lyrics_for(path: Path) -> dict | None:
    side = _sidecar(path)
    if side and (synced := parse_lrc(side)):
        return {"source": "lrc", "synced": synced, "plain": None}
    text, synced = _embedded(path)
    if synced:
        return {"source": "embedded", "synced": synced, "plain": None}
    if text:
        if lrc := parse_lrc(text):
            return {"source": "embedded", "synced": lrc, "plain": None}
        return {"source": "embedded", "synced": None, "plain": _CTRL.sub("", text).strip()}
    if side and side.strip():
        return {"source": "lrc", "synced": None, "plain": _CTRL.sub("", side).strip()}
    return None
