"""Podcasts (feature `podcasts`, off by default).

You subscribe by pasting a feed (RSS) link or importing an OPML file from another podcast app.
The server fetches the feed (only the feed's own host is contacted, with a generic User-Agent),
downloads episodes you ask for (or the newest one automatically, if you turn that on per podcast)
into its data folder — not into your music library — and remembers where you stopped.

Feeds are untrusted XML: DOCTYPE/ENTITY declarations are refused (no entity expansion), sizes are
capped, and only public internet hosts are contacted (no requests into your LAN).
"""

from __future__ import annotations

import email.utils
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .db import Database
from .net import NetError, download_file, fetch_bytes

log = logging.getLogger(__name__)
FEED_MAX = 15 * 1024 * 1024
EPISODE_MAX = 1024 * 1024 * 1024
MAX_EPISODES = 1000
REFRESH_EVERY = 6 * 3600
AUDIO_EXT = {"audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a",
             "audio/aac": ".aac", "audio/ogg": ".ogg", "audio/opus": ".opus", "audio/flac": ".flac",
             "audio/wav": ".wav", "audio/x-wav": ".wav", "video/mp4": ".m4a"}
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
ATOM = "{http://www.w3.org/2005/Atom}"


class PodcastError(Exception):
    pass


def _safe_xml(data: bytes) -> ET.Element:
    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in data.lower():
        raise PodcastError("This feed uses XML features that aren't allowed (DOCTYPE/ENTITY)")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise PodcastError(f"Not a valid feed ({e})") from e


def _text(el, path: str, limit: int = 2000) -> str | None:
    if el is None:
        return None
    x = el.find(path)
    if x is None or x.text is None:
        return None
    s = re.sub(r"<[^>]+>", " ", x.text)  # descriptions often contain HTML: keep text only
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit] or None


def _duration(v: str | None) -> float | None:
    if not v:
        return None
    try:
        parts = [float(p) for p in v.strip().split(":")]
    except ValueError:
        return None
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return secs if 0 < secs < 100 * 3600 else None


def _date(v: str | None) -> float | None:
    if not v:
        return None
    try:
        return email.utils.parsedate_to_datetime(v.strip()).timestamp()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        import datetime as dt
        return dt.datetime.fromisoformat(v.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse_feed(data: bytes) -> tuple[dict, list[dict]]:
    root = _safe_xml(data)
    eps: list[dict] = []
    if root.tag == "rss" or root.find("channel") is not None:
        ch = root.find("channel")
        if ch is None:
            raise PodcastError("Not a podcast feed")
        img = ch.find(f"{ITUNES}image")
        meta = {"title": _text(ch, "title", 300), "author": _text(ch, f"{ITUNES}author", 300),
                "description": _text(ch, "description"),
                "image_url": (img.get("href") if img is not None else None) or _text(ch, "image/url", 1000)}
        for it in ch.findall("item")[:MAX_EPISODES]:
            enc = it.find("enclosure")
            url = enc.get("url") if enc is not None else None
            if not url:
                continue
            eps.append({"guid": (_text(it, "guid", 500) or url)[:500], "title": _text(it, "title", 500),
                        "published": _date(_text(it, "pubDate", 100)),
                        "duration": _duration(_text(it, f"{ITUNES}duration", 50)),
                        "audio_url": url.strip()[:2000], "mime": (enc.get("type") or "")[:100],
                        "description": _text(it, "description") or _text(it, f"{ITUNES}summary")})
    elif root.tag == f"{ATOM}feed":
        meta = {"title": _text(root, f"{ATOM}title", 300), "author": _text(root, f"{ATOM}author/{ATOM}name", 300),
                "description": _text(root, f"{ATOM}subtitle"), "image_url": _text(root, f"{ATOM}logo", 1000)}
        for e in root.findall(f"{ATOM}entry")[:MAX_EPISODES]:
            link = next((ln for ln in e.findall(f"{ATOM}link") if ln.get("rel") == "enclosure"), None)
            if link is None or not link.get("href"):
                continue
            eps.append({"guid": (_text(e, f"{ATOM}id", 500) or link.get("href"))[:500],
                        "title": _text(e, f"{ATOM}title", 500),
                        "published": _date(_text(e, f"{ATOM}published", 100) or _text(e, f"{ATOM}updated", 100)),
                        "duration": None, "audio_url": link.get("href").strip()[:2000],
                        "mime": (link.get("type") or "")[:100], "description": _text(e, f"{ATOM}summary")})
    else:
        raise PodcastError("Not a podcast feed (RSS or Atom)")
    if meta.get("image_url") and not str(meta["image_url"]).startswith("https://"):
        meta["image_url"] = None
    return meta, eps


def parse_opml(data: bytes) -> list[str]:
    root = _safe_xml(data)
    urls = [o.get("xmlUrl") for o in root.iter("outline") if o.get("xmlUrl")]
    return list(dict.fromkeys(u.strip() for u in urls if u.strip().startswith(("https://", "http://"))))[:500]


def _fetch_feed(url: str) -> bytes:
    if not url.startswith(("https://", "http://")):
        raise PodcastError("Feed links start with https://")
    try:
        # Prefer https even for http:// links; fall back to http only for feeds that have no https.
        if url.startswith("http://"):
            try:
                return fetch_bytes("https://" + url[7:], service="the podcast feed", max_bytes=FEED_MAX)[0]
            except NetError:
                pass
        return fetch_bytes(url, service="the podcast feed", max_bytes=FEED_MAX, allow_http=True)[0]
    except NetError as e:
        raise PodcastError(str(e)) from e


class Podcasts:
    def __init__(self, db: Database, data_dir: Path, fetch=_fetch_feed, download=download_file):
        self.db = db
        self.dir = data_dir / "podcasts"
        self.fetch = fetch
        self.download_fn = download
        self._jobs: dict[int, threading.Event] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- subscriptions ----
    def list(self) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT p.id, p.url, p.title, p.author, p.image_url, p.description, p.auto_download, p.last_checked, "
            "p.error, (SELECT COUNT(*) FROM episodes e WHERE e.podcast_id = p.id) AS episodes, "
            "(SELECT COUNT(*) FROM episodes e WHERE e.podcast_id = p.id AND e.played = 0) AS unplayed, "
            "(SELECT MAX(published) FROM episodes e WHERE e.podcast_id = p.id) AS latest "
            "FROM podcasts p ORDER BY latest DESC")]

    def subscribe(self, url: str) -> dict:
        url = url.strip()
        rows = self.db.execute("SELECT id FROM podcasts WHERE url = ?", (url,))
        if rows:
            return self.refresh(rows[0]["id"])
        meta, eps = parse_feed(self.fetch(url))
        with self.db.transaction() as conn:
            pid = conn.execute("INSERT INTO podcasts (url, title, author, image_url, description, last_checked) "
                               "VALUES (?, ?, ?, ?, ?, ?)", (url, meta["title"] or url, meta["author"],
                                                             meta["image_url"], meta["description"], time.time())).lastrowid
            self._store(conn, pid, eps)
        return self.get(pid)

    def import_opml(self, data: bytes) -> dict:
        added, failed = 0, []
        for url in parse_opml(data):
            try:
                self.subscribe(url)
                added += 1
            except PodcastError as e:
                failed.append({"url": url, "error": str(e)})
        return {"added": added, "failed": failed[:50]}

    def get(self, pid: int) -> dict:
        p = next((x for x in self.list() if x["id"] == pid), None)
        if p is None:
            raise LookupError("Podcast not found")
        return p

    def unsubscribe(self, pid: int) -> None:
        for r in self.db.execute("SELECT file FROM episodes WHERE podcast_id = ? AND file IS NOT NULL", (pid,)):
            self._unlink(r["file"])
        self.db.execute("DELETE FROM podcasts WHERE id = ?", (pid,))

    def set_auto(self, pid: int, on: bool) -> None:
        self.db.execute("UPDATE podcasts SET auto_download = ? WHERE id = ?", (int(on), pid))

    def refresh(self, pid: int) -> dict:
        rows = self.db.execute("SELECT url FROM podcasts WHERE id = ?", (pid,))
        if not rows:
            raise LookupError("Podcast not found")
        try:
            meta, eps = parse_feed(self.fetch(rows[0]["url"]))
        except PodcastError as e:
            self.db.execute("UPDATE podcasts SET error = ?, last_checked = ? WHERE id = ?", (str(e)[:300], time.time(), pid))
            raise
        with self.db.transaction() as conn:
            conn.execute("UPDATE podcasts SET title = COALESCE(?, title), author = ?, image_url = ?, description = ?, "
                         "last_checked = ?, error = NULL WHERE id = ?",
                         (meta["title"], meta["author"], meta["image_url"], meta["description"], time.time(), pid))
            new = self._store(conn, pid, eps)
        auto = self.db.execute("SELECT auto_download FROM podcasts WHERE id = ?", (pid,))[0]["auto_download"]
        if auto and new:
            newest = self.db.execute("SELECT id FROM episodes WHERE podcast_id = ? AND file IS NULL "
                                     "ORDER BY published DESC LIMIT 1", (pid,))
            if newest:
                self.download(newest[0]["id"])
        return self.get(pid)

    def _store(self, conn, pid: int, eps: list[dict]) -> int:
        known = {r["guid"] for r in conn.execute("SELECT guid FROM episodes WHERE podcast_id = ?", (pid,))}
        new = 0
        for e in eps:
            new += e["guid"] not in known
            conn.execute(
                "INSERT INTO episodes (podcast_id, guid, title, published, duration, audio_url, mime, description) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(podcast_id, guid) DO UPDATE SET title = excluded.title, "
                "audio_url = excluded.audio_url, duration = COALESCE(excluded.duration, episodes.duration), "
                "description = excluded.description",
                (pid, e["guid"], e["title"], e["published"], e["duration"], e["audio_url"], e["mime"], e["description"]))
        return new

    # ---- episodes ----
    def episodes(self, pid: int | None = None, limit: int = 100, offset: int = 0, only: str | None = None) -> list[dict]:
        where, params = [], []
        if pid is not None:
            where.append("e.podcast_id = ?"); params.append(pid)
        if only == "downloaded":
            where.append("e.file IS NOT NULL")
        elif only == "unplayed":
            where.append("e.played = 0")
        elif only == "in_progress":
            where.append("e.position > 0 AND e.played = 0")
        sql = ("SELECT e.id, e.podcast_id, p.title AS podcast, p.image_url, e.title, e.published, e.duration, "
               "e.description, e.position, e.played, e.status, e.file IS NOT NULL AS downloaded FROM episodes e "
               "JOIN podcasts p ON p.id = e.podcast_id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY e.published DESC LIMIT ? OFFSET ?"
        return [dict(r) for r in self.db.execute(sql, (*params, max(1, min(limit, 500)), max(0, offset)))]

    def episode(self, eid: int) -> dict:
        rows = self.db.execute("SELECT * FROM episodes WHERE id = ?", (eid,))
        if not rows:
            raise LookupError("Episode not found")
        return dict(rows[0])

    def file(self, eid: int) -> Path | None:
        e = self.episode(eid)
        if not e["file"]:
            return None
        p = (self.dir / e["file"]).resolve()
        return p if p.is_relative_to(self.dir.resolve()) and p.is_file() else None

    def set_position(self, eid: int, position: float, played: bool | None = None) -> None:
        e = self.episode(eid)
        done = played if played is not None else bool(e["duration"] and position >= e["duration"] - 30)
        self.db.execute("UPDATE episodes SET position = ?, played = ? WHERE id = ?",
                        (0 if done else max(0.0, position), int(done), eid))

    def download(self, eid: int) -> dict:
        e = self.episode(eid)
        with self._lock:
            if e["file"] or eid in self._jobs:
                return {"status": e["status"] or "done"}
            stop = threading.Event()
            self._jobs[eid] = stop
        self.db.execute("UPDATE episodes SET status = 'downloading' WHERE id = ?", (eid,))
        threading.Thread(target=self._download, args=(e, stop), name="podcast-dl", daemon=True).start()
        return {"status": "downloading"}

    def _download(self, e: dict, stop: threading.Event) -> None:
        ext = AUDIO_EXT.get((e["mime"] or "").split(";")[0].strip().lower())
        if not ext:
            m = re.search(r"\.(mp3|m4a|aac|ogg|opus|flac|wav)(?:\?|$)", e["audio_url"].lower())
            ext = "." + m.group(1) if m else ".mp3"
        folder = self.dir / str(e["podcast_id"])
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"{e['id']}{ext}"
        part = dest.with_suffix(ext + ".part")
        try:
            url = e["audio_url"]
            if url.startswith("http://"):
                try:
                    self.download_fn("https://" + url[7:], part, service="the podcast host", max_bytes=EPISODE_MAX, stop=stop)
                    url = None
                except NetError:
                    pass
            if url:
                self.download_fn(url, part, service="the podcast host", max_bytes=EPISODE_MAX, allow_http=True, stop=stop)
            import mutagen
            try:
                ok = mutagen.File(part) is not None
            except Exception:
                ok = False
            if not ok:
                raise PodcastError("The download isn't an audio file")
            part.replace(dest)
            dur = None
            try:
                dur = float(mutagen.File(dest).info.length)
            except Exception:
                pass
            self.db.execute("UPDATE episodes SET file = ?, status = 'done', duration = COALESCE(?, duration) WHERE id = ?",
                            (dest.relative_to(self.dir).as_posix(), dur, e["id"]))
        except (NetError, PodcastError, OSError) as ex:
            part.unlink(missing_ok=True)
            self.db.execute("UPDATE episodes SET status = ? WHERE id = ?", (f"failed: {str(ex)[:150]}", e["id"]))
        finally:
            with self._lock:
                self._jobs.pop(e["id"], None)

    def delete_file(self, eid: int) -> None:
        e = self.episode(eid)
        if e["file"]:
            self._unlink(e["file"])
        self.db.execute("UPDATE episodes SET file = NULL, status = NULL WHERE id = ?", (eid,))

    def _unlink(self, rel: str) -> None:
        p = (self.dir / rel).resolve()
        if p.is_relative_to(self.dir.resolve()):
            p.unlink(missing_ok=True)

    # ---- background refresh ----
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="podcasts", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        for ev in list(self._jobs.values()):
            ev.set()

    def _loop(self) -> None:
        while not self._stop.wait(60):
            for p in self.db.execute("SELECT id, last_checked FROM podcasts"):
                if self._stop.is_set():
                    return
                if (p["last_checked"] or 0) < time.time() - REFRESH_EVERY:
                    try:
                        self.refresh(p["id"])
                    except (PodcastError, LookupError) as e:
                        log.info("podcast refresh failed: %s", e)
