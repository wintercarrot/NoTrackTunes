"""Lyrics from your own files: a .lrc file next to the song, or lyrics embedded in its tags.
Synced (LRC / ID3 SYLT) lyrics come with timestamps.

Optional (feature `lyrics_online`, off by default): missing lyrics are fetched from LRCLIB
(lrclib.net, free and open, no account). Only artist, title, album and length are sent. The result is
saved as a .lrc next to the song (or in the app's data folder if that isn't writable), so it's
fetched once and works offline afterwards."""

from __future__ import annotations

import os
import re
import threading
import time
import urllib.parse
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


# ---------------------------------------------------------------- online (LRCLIB)

LRCLIB = "https://lrclib.net/api/get"
RETRY_MISSING = 14 * 86400
_net_lock = threading.Lock()
_last = [0.0]


def _cache_dir(data_dir: Path) -> Path:
    d = data_dir / "lyrics"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cached(data_dir: Path, track_id: int) -> dict | None:
    f = data_dir / "lyrics" / f"{int(track_id)}.lrc"
    try:
        if f.is_file() and f.stat().st_size <= MAX_BYTES:
            return _from_text(f.read_text("utf-8", "replace"), "lrclib")
    except OSError:
        pass
    return None


def _from_text(text: str, source: str) -> dict | None:
    if not text.strip():
        return None
    if synced := parse_lrc(text):
        return {"source": source, "synced": synced, "plain": None}
    return {"source": source, "synced": None, "plain": _CTRL.sub("", text).strip()}


def fetch_online(path: Path, data_dir: Path, track_id: int, meta: dict, request=None, force: bool = False) -> dict | None:
    """Ask LRCLIB once; remember misses for two weeks. Returns parsed lyrics or None."""
    from .net import NetError, request_json
    request = request or request_json
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()
    if not title or not artist:
        return None
    miss = _cache_dir(data_dir) / f"{int(track_id)}.none"
    try:
        if not force and time.time() - miss.stat().st_mtime < RETRY_MISSING:
            return None
    except OSError:
        pass
    q = {"track_name": title[:300], "artist_name": artist[:300]}
    if meta.get("album"):
        q["album_name"] = str(meta["album"])[:300]
    if meta.get("duration"):
        q["duration"] = str(round(float(meta["duration"])))
    with _net_lock:  # be gentle: at most ~2 requests per second
        wait = 0.5 - (time.monotonic() - _last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            data = request(f"{LRCLIB}?{urllib.parse.urlencode(q)}", service="LRCLIB", attempts=2, timeout=10)
        except NetError as e:
            if e.status == 404:
                miss.touch()
            return None
        finally:
            _last[0] = time.monotonic()
    text = data.get("syncedLyrics") or data.get("plainLyrics") if isinstance(data, dict) else None
    if not isinstance(text, str) or not text.strip():
        miss.touch()
        return None
    text = _CTRL.sub("", text.replace("\r\n", "\n"))[:MAX_BYTES]
    for target in (path.with_suffix(".lrc"), _cache_dir(data_dir) / f"{int(track_id)}.lrc"):
        try:
            if target.exists():
                continue
            tmp = target.with_name(f".{target.name}.tmp")
            tmp.write_text(text, "utf-8")
            os.replace(tmp, target)
            break
        except OSError:
            continue
    return _from_text(text, "lrclib")
