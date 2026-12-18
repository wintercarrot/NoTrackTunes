"""Playlist import/export.

Import: M3U/M3U8, PLS, WPL/ZPL (Windows Media / Zune), ASX, XSPF, iTunes "Library.xml" (all its playlists), CSV (Spotify via Exportify, TuneMyMusic, Soundiiz, Apple Music/Deezer exports…),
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
import plistlib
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
    head = text.lstrip()[:400].lower()
    if ext == ".pls" or head.startswith("[playlist]"):
        return _pls(text), name
    if ext in (".wpl", ".zpl") or "<smil" in head:
        return _wpl(text), _xml_title(text) or name
    if ext in (".asx", ".wax", ".wvx") or head.startswith("<asx"):
        return _asx(text), _xml_title(text) or name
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


PLAYLIST_EXTENSIONS = frozenset({".m3u", ".m3u8", ".pls", ".wpl", ".zpl", ".asx", ".wax", ".wvx", ".xspf"})


def file_path(loc: str | None) -> str | None:
    """A playlist entry → a path string: file:// URLs (also file://localhost/, file:///C:/…) decoded,
    Windows backslashes kept for the matcher (it compares path endings). Web URLs → None."""
    if not loc:
        return None
    loc = loc.strip()
    if loc.lower().startswith("file:"):
        p = unquote(urlparse(loc).path)
        if re.match(r"^/[A-Za-z]:[/\\]", p):  # /C:/Music/… → C:/Music/…
            p = p[1:]
        return p
    if re.match(r"^[a-z][a-z0-9+.-]*://", loc, re.I):
        return None  # http(s)/rtsp streams aren't library songs
    return loc


def _pls(text: str) -> list[dict]:
    files, titles, lengths = {}, {}, {}
    for line in text.splitlines():
        m = re.match(r"^\s*(File|Title|Length)(\d+)\s*=\s*(.*)$", line, re.I)
        if m:
            {"file": files, "title": titles, "length": lengths}[m.group(1).lower()][int(m.group(2))] = m.group(3).strip()
    out = []
    for n in sorted(files):
        path = file_path(files[n])
        if path is None:
            continue
        a, t = _split_artist_title(titles[n]) if titles.get(n) else _split_artist_title(Path(path.replace("\\", "/")).stem)
        try:
            d = float(lengths.get(n) or 0)
        except ValueError:
            d = 0
        if it := _item(t, a, None, d if d > 0 else None, path):
            out.append(it)
        if len(out) >= MAX_ITEMS:
            break
    return out


def _no_entities(text: str) -> None:
    low = text[:200000].lower()
    if "<!doctype" in low or "<!entity" in low:
        raise ImportError_("Playlist files with DOCTYPE/ENTITY declarations are not accepted")


def _xml_title(text: str) -> str | None:
    m = re.search(r"<title>\s*([^<]{1,200}?)\s*</title>", text, re.I)
    return m.group(1) if m else None


def _paths_items(paths: list[str]) -> list[dict]:
    out = []
    for raw in paths:
        path = file_path(raw.replace("&amp;", "&").replace("&apos;", "'").replace("&quot;", '"'))
        if path is None:
            continue
        a, t = _split_artist_title(Path(path.replace("\\", "/")).stem)
        if it := _item(t, a, None, None, path):
            out.append(it)
        if len(out) >= MAX_ITEMS:
            break
    return out


def _wpl(text: str) -> list[dict]:
    """Windows Media Player / Zune: <media src="..\\Music\\song.mp3"/>. Regex, because these files are often not
    strictly valid XML."""
    _no_entities(text)
    return _paths_items(re.findall(r"<media\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", text, re.I))


def _asx(text: str) -> list[dict]:
    _no_entities(text)
    return _paths_items(re.findall(r"<ref\b[^>]*?\bhref\s*=\s*[\"']([^\"']+)[\"']", text, re.I))


# iTunes / Music.app "Library.xml": playlists that are only views of the library itself.
_ITUNES_SKIP = ("Master", "Distinguished Kind", "Folder", "Smart Info", "Visible")
ITUNES_MAX_BYTES = 200 * 1024 * 1024


def parse_itunes(data: bytes) -> list[tuple[str, list[dict]]]:
    """All user playlists of an iTunes library export → [(name, items)]."""
    if len(data) > ITUNES_MAX_BYTES:
        raise ImportError_("iTunes library file too large")
    if b"<!entity" in data[:200000].lower():   # the standard plist DOCTYPE is fine; entity tricks aren't
        raise ImportError_("iTunes library files with ENTITY declarations are not accepted")
    try:
        pl = plistlib.loads(data, fmt=plistlib.FMT_XML)
    except Exception as e:
        raise ImportError_(f"Not a valid iTunes library file: {e}") from e
    tracks = pl.get("Tracks") or {}
    out = []
    for p in (pl.get("Playlists") or [])[:2000]:
        if not isinstance(p, dict) or any(p.get(k) for k in _ITUNES_SKIP if k != "Visible") or p.get("Visible") is False:
            continue
        items = []
        for ref in (p.get("Playlist Items") or [])[:MAX_ITEMS]:
            t = tracks.get(str(ref.get("Track ID"))) if isinstance(ref, dict) else None
            if not isinstance(t, dict):
                continue
            ms = t.get("Total Time")
            if it := _item(t.get("Name"), t.get("Artist"), t.get("Album"),
                           ms / 1000 if isinstance(ms, (int, float)) and ms > 0 else None, file_path(t.get("Location"))):
                items.append(it)
        name = str(p.get("Name") or "").strip()[:200]
        if name and items:
            out.append((name, items))
    return out


def is_itunes(filename: str, data: bytes) -> bool:
    head = data[:3000].decode("utf-8", "replace")
    return filename.lower().endswith(".xml") and "<plist" in head and ("Tracks" in head or "Major Version" in head)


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

def _tail(p: str, n: int) -> str:
    parts = [x for x in re.split(r"[/\\]+", p) if x and x not in (".", "..")]
    return "/".join(parts[-n:]).lower() if len(parts) >= n else ""


class Matcher:
    def __init__(self, db: Database, roots: tuple[Path, ...] = ()):
        self.by_path, self.by_key, self.by_title = {}, {}, {}
        self.by_tail: dict[tuple[int, str], int | None] = {}   # last 1–3 path parts → id (None = ambiguous)
        for r in db.execute("SELECT id, path, title, artist, albumartist, duration FROM tracks"):
            self.by_path[r["path"]] = r["id"]
            for n in (1, 2, 3):
                k = (n, _tail(r["path"], n))
                if k[1]:
                    self.by_tail[k] = None if k in self.by_tail and self.by_tail[k] != r["id"] else r["id"]
            nt = norm(r["title"])
            if not nt:
                continue
            for a in {first_artist(r["artist"]), first_artist(r["albumartist"])} - {""}:
                self.by_key.setdefault((a, nt), r["id"])
            self.by_title.setdefault(nt, []).append((r["id"], r["duration"]))
        self.roots = roots

    def match(self, it: dict, base: Path | None = None) -> int | None:
        """base: the folder of the playlist file, for relative paths in it."""
        if it.get("path"):
            p = it["path"]
            if p in self.by_path:
                return self.by_path[p]
            try:
                cand = Path(p.replace("\\", "/")) if "\\" in p and not re.match(r"^[A-Za-z]:", p) else Path(p)
                for c in ([base / cand] if base is not None and not cand.is_absolute() else []) + [cand.expanduser()]:
                    rp = str(c.resolve())
                    if rp in self.by_path:
                        return self.by_path[rp]
            except (OSError, ValueError):
                pass
            # Moved library / other computer / Windows paths: same file name in the same album folder(s).
            for n in (3, 2):
                tid = self.by_tail.get((n, _tail(p, n)))
                if tid:
                    return tid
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
