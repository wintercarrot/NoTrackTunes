"""ListenBrainz integration: scrobbling and recommendations, as two independent parts.

- Scrobbler (features.scrobbling): listens are queued in the local DB first and
  sent by a background thread, so offline listening is submitted later. Nothing
  is sent unless scrobbling is enabled AND a token is configured.
- Recommender (features.recommendations): reads your public "Created for you"
  playlists. Sends only your username; never sends listening data.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request

from . import __version__
from .db import Database
from .matching import first_artist, norm
from .net import NetError, request_json

log = logging.getLogger(__name__)

API = "https://api.listenbrainz.org/1"
SERVICE = "ListenBrainz"
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_RECORDING_URL = re.compile(r"musicbrainz\.org/recording/([0-9a-f-]{36})")

SCHEMA = """
CREATE TABLE IF NOT EXISTS scrobble_queue (
    id          INTEGER PRIMARY KEY,
    listened_at INTEGER NOT NULL,
    payload     TEXT NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT
);
"""


class ListenBrainzError(Exception):
    pass


def _s(v, limit=500):
    if v is None:
        return None
    s = str(v).replace("\x00", "").strip()
    return s[:limit] or None


def should_scrobble(played_seconds: float, duration: float | None) -> bool:
    """ListenBrainz guideline: half the track or 4 minutes, whichever is lower."""
    if played_seconds <= 0:
        return False
    threshold = min(240.0, duration / 2) if duration and duration > 0 else 240.0
    return played_seconds >= threshold


def track_metadata(track: dict) -> dict | None:
    if not track.get("artist") or not track.get("title"):
        return None  # ListenBrainz requires both
    info = {"media_player": "NoTrackTunes", "submission_client": "NoTrackTunes",
            "submission_client_version": __version__}
    if track.get("duration"):
        info["duration_ms"] = int(track["duration"] * 1000)
    if track.get("mb_recording_id") and _UUID.match(track["mb_recording_id"]):
        info["recording_mbid"] = track["mb_recording_id"]
    if track.get("track_no"):
        info["tracknumber"] = track["track_no"]
    md = {"artist_name": track["artist"], "track_name": track["title"], "additional_info": info}
    if track.get("album"):
        md["release_name"] = track["album"]
    return md


class Client:
    def __init__(self, token: str | None = None, opener=urllib.request.urlopen):
        self._token = token
        self._open = opener

    def _req(self, path: str, method: str = "GET", body=None, auth: bool = False) -> dict:
        headers = {"Authorization": f"Token {self._token}"} if auth and self._token else {}
        try:
            return request_json(f"{API}{path}", service=SERVICE, method=method, body=body,
                                headers=headers, opener=self._open)
        except NetError as e:
            raise ListenBrainzError(str(e)) from e

    def validate_token(self) -> str:
        r = self._req("/validate-token", auth=True)
        if not r.get("valid"):
            raise ListenBrainzError("ListenBrainz token is invalid. Check it at https://listenbrainz.org/settings/")
        return str(r.get("user_name"))

    def submit(self, listen_type: str, listens: list[dict]) -> None:
        self._req("/submit-listens", method="POST", auth=True,
                  body={"listen_type": listen_type, "payload": listens})

    def created_for(self, user: str) -> dict:
        return self._req(f"/user/{urllib.parse.quote(user, safe='')}/playlists/createdfor")

    def playlist(self, mbid: str) -> dict:
        return self._req(f"/playlist/{mbid}")


class Scrobbler:
    def __init__(self, db: Database, client: Client, flush_interval: float = 60):
        self.db = db
        self.client = client
        self.flush_interval = flush_interval
        self.user: str | None = None
        self.last_error: str | None = None
        self.last_sent: float | None = None
        self.auth_failed = False
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        with db.transaction() as conn:
            conn.executescript(SCHEMA)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, name="scrobbler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)

    def record(self, track: dict, played_seconds: float, started_at: float | None = None) -> bool:
        """Queue a listen if it meets the threshold. Returns whether it was accepted."""
        if not should_scrobble(played_seconds, track.get("duration")):
            return False
        md = track_metadata(track)
        if md is None:
            return False
        now = time.time()
        listened_at = int(started_at) if started_at and now - 14 * 86400 < started_at <= now + 60 else int(now)
        self.db.execute("INSERT INTO scrobble_queue (listened_at, payload) VALUES (?, ?)",
                        (listened_at, json.dumps(md)))
        self._wake.set()
        return True

    def now_playing(self, track: dict) -> None:
        md = track_metadata(track)
        if md is None or self.auth_failed:
            return
        threading.Thread(target=self._send_now_playing, args=(md,), daemon=True).start()

    def _send_now_playing(self, md: dict) -> None:
        try:
            self.client.submit("playing_now", [{"track_metadata": md}])
        except ListenBrainzError as e:
            log.info("now-playing not sent: %s", e)

    def pending(self) -> int:
        return self.db.execute("SELECT COUNT(*) AS n FROM scrobble_queue")[0]["n"]

    def status(self) -> dict:
        return {"user": self.user, "pending": self.pending(), "last_error": self.last_error,
                "last_sent": self.last_sent, "auth_failed": self.auth_failed}

    def flush(self) -> int:
        """Send queued listens. Returns the number sent."""
        if self.auth_failed:
            return 0
        if self.user is None:
            try:
                self.user = self.client.validate_token()
            except ListenBrainzError as e:
                self.last_error = str(e)
                self.auth_failed = "invalid" in str(e).lower() or "401" in str(e)
                return 0
        sent = 0
        while True:
            rows = self.db.execute("SELECT * FROM scrobble_queue ORDER BY listened_at LIMIT 100")
            if not rows:
                break
            listens = [{"listened_at": r["listened_at"], "track_metadata": json.loads(r["payload"])} for r in rows]
            try:
                self.client.submit("single" if len(listens) == 1 else "import", listens)
            except ListenBrainzError as e:
                self.last_error = str(e)
                if "HTTP 401" in str(e):
                    self.auth_failed = True
                elif "HTTP 400" in str(e) and len(rows) == 1:
                    # A malformed listen would block the queue forever: drop it.
                    self.db.execute("DELETE FROM scrobble_queue WHERE id = ?", (rows[0]["id"],))
                    continue
                elif "HTTP 400" in str(e):
                    if self._send_individually(rows):
                        continue
                    break
                self.db.execute(f"UPDATE scrobble_queue SET attempts = attempts + 1 WHERE id IN "
                                f"({','.join('?' * len(rows))})", tuple(r["id"] for r in rows))
                break
            with self.db.transaction() as conn:
                conn.executemany("DELETE FROM scrobble_queue WHERE id = ?", [(r["id"],) for r in rows])
            sent += len(rows)
            self.last_sent, self.last_error = time.time(), None
        return sent

    def _send_individually(self, rows) -> bool:
        """Isolate bad listens in a rejected batch. False if a transient error stopped it."""
        for r in rows:
            try:
                self.client.submit("single", [{"listened_at": r["listened_at"],
                                               "track_metadata": json.loads(r["payload"])}])
            except ListenBrainzError as e:
                if "HTTP 400" not in str(e):
                    return False  # transient; retry the rest later
            self.db.execute("DELETE FROM scrobble_queue WHERE id = ?", (r["id"],))
        return True

    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                self.flush()
            except Exception:
                log.exception("scrobble flush crashed")
            self._wake.wait(self.flush_interval)
            self._wake.clear()


# ---------------------------------------------------------------------------
# Recommendations
# ---------------------------------------------------------------------------

_norm = norm
_first_artist = first_artist


class Recommender:
    CACHE_TTL = 600

    def __init__(self, db: Database, client: Client, user: str | None, scrobbler: Scrobbler | None = None):
        self.db = db
        self.client = client
        self._user = user
        self._scrobbler = scrobbler
        self._cache: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()

    @property
    def user(self) -> str:
        if self._user:
            return self._user
        if self._scrobbler and self._scrobbler.user:
            return self._scrobbler.user
        self._user = self.client.validate_token()
        return self._user

    def _cached(self, key: str, fn):
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < self.CACHE_TTL:
                return hit[1]
        val = fn()
        with self._lock:
            self._cache[key] = (time.time(), val)
        return val

    def playlists(self) -> list[dict]:
        def fetch():
            data = self.client.created_for(self.user)
            out = []
            for item in data.get("playlists") or []:
                pl = item.get("playlist", {}) if isinstance(item, dict) else {}
                mbid = str(pl.get("identifier", "")).rstrip("/").rsplit("/", 1)[-1]
                if not _UUID.match(mbid):
                    continue
                ext = (pl.get("extension") or {}).get("https://musicbrainz.org/doc/jspf#playlist", {})
                out.append({"id": mbid, "title": _s(pl.get("title")) or "Playlist",
                            "date": _s(pl.get("date")), "description": _s(pl.get("annotation"), 2000),
                            "source_patch": _s((ext.get("additional_metadata") or {}).get("algorithm_metadata", {})
                                               .get("source_patch"))})
            return out
        return self._cached("playlists", fetch)

    def playlist(self, mbid: str) -> dict:
        if not _UUID.match(mbid):
            raise ListenBrainzError("Invalid playlist id")
        data = self._cached(f"pl:{mbid}", lambda: self.client.playlist(mbid))
        pl = data.get("playlist", {}) if isinstance(data, dict) else {}
        tracks = []
        for t in pl.get("track") or []:
            if not isinstance(t, dict):
                continue
            ids = t.get("identifier")
            ids = ids if isinstance(ids, list) else [ids]
            mbid_rec = next((m.group(1) for i in ids if isinstance(i, str) and (m := _RECORDING_URL.search(i))), None)
            tracks.append({"title": _s(t.get("title")), "artist": _s(t.get("creator")),
                           "album": _s(t.get("album")), "mbid": mbid_rec})
        self.match(tracks)
        return {"id": mbid, "title": _s(pl.get("title")) or "Playlist",
                "description": _s(pl.get("annotation"), 2000), "tracks": tracks}

    def match(self, recs: list[dict]) -> None:
        """Attach the best local library match (or None) to each recommended track."""
        cols = "id, title, artist, album, albumartist, genre, year, track_no, disc_no, duration, format, plays"
        mbids = [r["mbid"] for r in recs if r.get("mbid")]
        by_mbid = {}
        for i in range(0, len(mbids), 900):
            chunk = mbids[i:i + 900]
            for row in self.db.execute(f"SELECT {cols}, mb_recording_id FROM tracks WHERE mb_recording_id IN "
                                       f"({','.join('?' * len(chunk))})", tuple(chunk)):
                by_mbid.setdefault(row["mb_recording_id"], dict(row))
        by_name: dict[tuple[str, str], dict] = {}
        for row in self.db.execute(f"SELECT {cols} FROM tracks"):
            d = dict(row)
            by_name.setdefault((_norm(d["title"]), _first_artist(d["artist"])), d)
        for r in recs:
            key = (_norm(r.get("title")), _first_artist(r.get("artist")))
            local = by_mbid.get(r.get("mbid")) or (by_name.get(key) if key[0] and key[1] else None)
            if local:
                local.pop("mb_recording_id", None)
            r["local"] = local
