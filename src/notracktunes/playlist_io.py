"""Playlist import/export.

Import: M3U/M3U8, XSPF, CSV (Spotify via Exportify, TuneMyMusic, Soundiiz, Apple Music/Deezer exports…),
plain text ("Artist - Title" per line), or a public YouTube / YouTube Music playlist link (via yt-dlp, only
with the downloads feature). Songs are matched against the library by file path, then artist + title,
then a unique title with a similar length. Missing songs are remembered with the playlist and can be
matched again later (e.g. after downloading them).

Export: M3U8 (paths, works in most players) and CSV (title/artist/album/length, for other services).
Everything here is local; files are parsed as untrusted input with size and count limits.
"""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

from .db import Database
from .matching import first_artist, guess_artist_title, norm

MAX_BYTES = 5 * 1024 * 1024
MAX_ITEMS = 10_000
_EXTINF = re.compile(r"^#EXTINF:\s*(-?\d+(?:\.\d+)?)?[^,]*,(.*)$")


class ImportError_(ValueError):
    pass


def _item(title, artist=None, album=None, duration=None, path=None) -> dict | None:
    def c(v, n=300):
        v = None if v is None else str(v).replace("\x00", "").strip()
        return v[:n] if v else None
    title = c(title)
    if not title and path:
        title = Path(path).stem
    if not title:
        return None
    try:
        d = float(duration) if duration not in (None, "") else None
        d = d if d is None or 0 < d < 36000 else None
    except (TypeError, ValueError):
        d = None
    return {"title": title, "artist": c(artist), "album": c(album), "duration": d, "path": c(path, 4096)}


def _split_artist_title(s: str) -> tuple[str | None, str]:
    a, t = guess_artist_title(s, None)
    return a, t


def parse(filename: str, data: bytes) -> tuple[list[dict], str | None]:
    """→ (items, suggested playlist name)."""
    if len(data) > MAX_BYTES:
        raise ImportError_("File too large (max 5 MB)")
    name = Path(filename or "Imported").stem[:200] or "Imported"
    ext = Path(filename or "").suffix.lower()
    text = None
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = data.decode(enc); break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ImportError_("Can't read this file (unknown text encoding)")
    head = text.lstrip()[:200].lower()
    if ext == ".xspf" or head.startswith("<?xml") or "<playlist" in head:
        items, title = _xspf(text)
        return items, title or name
    if ext in (".m3u", ".m3u8") or head.startswith("#extm3u"):
        return _m3u(text), name
    if ext in (".csv", ".tsv") or _looks_csv(text):
        return _csv(text), name
    return _txt(text), name


def _m3u(text: str) -> list[dict]:
    out, pending = [], None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if m := _EXTINF.match(line):
            a, t = _split_artist_title(m.group(2).strip())
            pending = (a, t, m.group(1))
            continue
        if line.startswith("#"):
            continue
        path = unquote(urlparse(line).path) if line.startswith("file://") else line
        a, t, d = pending or (None, None, None)
        if not t:
            a, t = _split_artist_title(Path(path).stem)
        if it := _item(t, a, None, d if d and float(d) > 0 else None, path):
            out.append(it)
        pending = None
        if len(out) >= MAX_ITEMS:
            break
    return out


def _xspf(text: str) -> tuple[list[dict], str | None]:
    if "<!doctype" in text[:2000].lower() or "<!entity" in text.lower():
        raise ImportError_("XSPF files with DOCTYPE/ENTITY declarations are not accepted")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ImportError_(f"Not a valid XSPF file: {e}") from e
    def local(tag): return tag.rsplit("}", 1)[-1]
    def child(el, name):
        for c in el:
            if local(c.tag) == name:
                return (c.text or "").strip() or None
        return None
    title = child(root, "title")
    out = []
    for el in root.iter():
        if local(el.tag) != "track":
            continue
        loc = child(el, "location")
        path = unquote(urlparse(loc).path) if loc and loc.startswith("file://") else None
        dur = child(el, "duration")
        if it := _item(child(el, "title"), child(el, "creator"), child(el, "album"),
                       float(dur) / 1000 if dur and dur.isdigit() else None, path):
            out.append(it)
        if len(out) >= MAX_ITEMS:
            break
    return out, title


def _looks_csv(text: str) -> bool:
    first = text.splitlines()[0].lower() if text.strip() else ""
    return ("," in first or "\t" in first or ";" in first) and any(k in first for k in ("title", "track", "song", "name"))


_COLS = {
    "title": ("track name", "title", "song", "song name", "song title", "track", "track title", "name"),
    "artist": ("artist name(s)", "artist name", "artist", "artists", "creator", "artist(s)", "performer"),
    "album": ("album name", "album", "release", "album title"),
    "duration": ("duration (ms)", "duration_ms", "track duration (ms)", "duration", "length", "time"),
}


def _csv(text: str) -> list[dict]:
    sample = text[:5000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = csv.reader(io.StringIO(text), dialect)
    header = [h.strip().lower() for h in next(rows, [])]
    idx = {}
    for key, names in _COLS.items():
        for n in names:
            if n in header:
                idx[key] = header.index(n); break
    if "title" not in idx:
        raise ImportError_("CSV needs a title column (e.g. “Track Name” or “Title”)")
    ms = "duration" in idx and "ms" in header[idx["duration"]]
    out = []
    for r in rows:
        get = lambda k: r[idx[k]] if k in idx and idx[k] < len(r) else None
        dur = get("duration")
        if dur and ":" in dur:
            parts = [p for p in dur.split(":") if p.strip().isdigit()]
            dur = sum(int(p) * 60 ** i for i, p in enumerate(reversed(parts))) if parts else None
        elif dur and ms:
            try: dur = float(dur) / 1000
            except ValueError: dur = None
        artist = get("artist")
        if artist and ";" in artist and "," not in artist:   # Exportify joins artists with ","; others with ";"
            artist = artist.replace(";", ",")
        if it := _item(get("title"), artist, get("album"), dur):
            out.append(it)
        if len(out) >= MAX_ITEMS:
            break
    return out


def _txt(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*\d+[.)]\s+", "", line).strip()   # "1. Artist - Title"
        if not line or line.startswith("#"):
            continue
        a, t = _split_artist_title(line)
        if it := _item(t, a):
            out.append(it)
        if len(out) >= MAX_ITEMS:
            break
    return out


# ---------------------------------------------------------------- matching

class Matcher:
    def __init__(self, db: Database, roots: tuple[Path, ...] = ()):
        self.by_path, self.by_key, self.by_title = {}, {}, {}
        for r in db.execute("SELECT id, path, title, artist, albumartist, duration FROM tracks"):
            self.by_path[r["path"]] = r["id"]
            nt = norm(r["title"])
            if not nt:
                continue
            for a in {first_artist(r["artist"]), first_artist(r["albumartist"])} - {""}:
                self.by_key.setdefault((a, nt), r["id"])
            self.by_title.setdefault(nt, []).append((r["id"], r["duration"]))
        self.roots = roots

    def match(self, it: dict) -> int | None:
        if it.get("path"):
            p = it["path"]
            if p in self.by_path:
                return self.by_path[p]
            try:
                rp = str(Path(p).expanduser().resolve())
                if rp in self.by_path:
                    return self.by_path[rp]
            except (OSError, ValueError):
                pass
        nt = norm(it.get("title"))
        if not nt:
            return None
        artist = it.get("artist")
        title = it.get("title")
        if artist:
            a = first_artist(artist)
            if (a, nt) in self.by_key:
                return self.by_key[(a, nt)]
            # YouTube-style "Artist - Title" in the title, channel as artist
            ga, gt = guess_artist_title(title, artist)
            k = (first_artist(ga), norm(gt))
            if k in self.by_key:
                return self.by_key[k]
        cands = self.by_title.get(nt, [])
        d = it.get("duration")
        if len(cands) == 1 and (d is None or cands[0][1] is None or abs(cands[0][1] - d) <= 4) and not artist:
            return cands[0][0]
        if d is not None:
            close = [c for c in cands if c[1] is not None and abs(c[1] - d) <= 2]
            if len(close) == 1:
                return close[0][0]
        return None


def preview(db: Database, items: list[dict], roots=()) -> dict:
    m = Matcher(db, roots)
    out, found = [], 0
    for it in items:
        tid = m.match(it)
        found += tid is not None
        out.append({**{k: it.get(k) for k in ("title", "artist", "album", "duration")}, "track_id": tid})
    return {"items": out, "found": found, "missing": len(out) - found}


# ---------------------------------------------------------------- export

def export_m3u(name: str, tracks: list[dict]) -> str:
    lines = ["#EXTM3U", f"#PLAYLIST:{_one_line(name)}"]
    for t in tracks:
        lines.append(f"#EXTINF:{round(t.get('duration') or -1)},{_one_line(t.get('artist') or '')} - {_one_line(t.get('title') or '')}")
        lines.append(t["path"])
    return "\n".join(lines) + "\n"


def export_csv(tracks: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Title", "Artist", "Album", "Duration"])
    for t in tracks:
        w.writerow([_safe_cell(t.get("title")), _safe_cell(t.get("artist")), _safe_cell(t.get("album")),
                    round(t["duration"]) if t.get("duration") else ""])
    return buf.getvalue()


def _one_line(s: str) -> str:
    return re.sub(r"[\r\n]+", " ", s)


def _safe_cell(v) -> str:
    """Tags are untrusted: stop spreadsheet formula injection."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s
