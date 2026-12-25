"""HTTP API. All UIs are clients of this API; none touch the database directly.

Security posture:
- Binds to 127.0.0.1 by default; non-loopback requires an API token (see config).
- Host-header allowlist on loopback to block DNS-rebinding attacks.
- Strict CSP; no third-party scripts, fonts or CDNs. Zero outbound requests.
- Audio is served by track id only. Paths from the client are never used, and
  every served path is re-checked to be inside a configured library root.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import secrets
import re
import hmac
import ipaddress
import threading
import time
import uuid

from .providers.base import ProviderError
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .config import Config
from .db import Database
from .scanner import scan_library
from .smart import Rules, SmartIn, evaluate

SESSION_COOKIE = "ntt_session"
TRACK_COLUMNS = ("id, title, artist, album, albumartist, genre, year, track_no, disc_no, duration, format, plays, "
                 "rg_track_gain, rg_album_gain, rg_track_peak, rg_album_peak, rating, loved, start_time, stop_time")
# Fixed ORDER BY clauses (never built from user input).
TRACK_SORTS = {
    "": "COALESCE(albumartist, artist) COLLATE NOCASE, album COLLATE NOCASE, disc_no, track_no, title COLLATE NOCASE",
    "title": "title COLLATE NOCASE", "artist": "artist COLLATE NOCASE, album COLLATE NOCASE, disc_no, track_no",
    "album": "album COLLATE NOCASE, disc_no, track_no", "year": "year DESC, album COLLATE NOCASE, disc_no, track_no",
    "duration": "duration DESC", "plays": "plays DESC, title COLLATE NOCASE", "rating": "loved DESC, rating DESC, title COLLATE NOCASE",
    "recent": "id DESC",
}
SEARCH_FIELDS = ("title", "artist", "album", "albumartist", "genre")
MIME = {
    "mp3": "audio/mpeg", "flac": "audio/flac", "ogg": "audio/ogg", "oga": "audio/ogg",
    "opus": "audio/ogg", "m4a": "audio/mp4", "mp4": "audio/mp4", "aac": "audio/aac",
    "wav": "audio/wav", "aiff": "audio/aiff", "aif": "audio/aiff", "m4b": "audio/mp4",
}

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "media-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), interest-cohort=()",
}


class ClearHistoryIn(BaseModel):
    batches_only: bool = False


class CleanupScanIn(BaseModel):
    pattern: str | None = Field(default=None, max_length=300)


class CleanupApplyIn(BaseModel):
    steps: dict[str, bool] = {}
    skip: list[str] = Field(default=[], max_length=200000)
    write_playlists: bool = False
    trash_playlist_files: bool = False
    keep_music_app: bool = False


class PlaylistIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ImportIn(BaseModel):
    filename: str | None = Field(default=None, max_length=300)
    content: str | None = Field(default=None, max_length=6_000_000)
    url: str | None = Field(default=None, max_length=2000)


class ImportItem(BaseModel):
    title: str = Field(max_length=300)
    artist: str | None = Field(default=None, max_length=300)
    album: str | None = Field(default=None, max_length=300)
    duration: float | None = None
    track_id: int | None = None


class ImportCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    items: list[ImportItem] = Field(max_length=10_000)
    download_missing: bool = False
    provider: str | None = Field(default=None, max_length=50)


class TrackIds(BaseModel):
    track_ids: list[int] = Field(max_length=100_000)


class QueueIn(TrackIds):
    current: int = Field(default=0, ge=0)


class DownloadIn(BaseModel):
    provider: str = Field(max_length=50)
    ref: str = Field(max_length=500)
    title: str = Field(max_length=500)
    artist: str | None = Field(default=None, max_length=500)
    album: str | None = Field(default=None, max_length=500)
    duration: float | None = None
    force: bool = False
    format: str | None = Field(default=None, max_length=20)  # None: the format from Settings


class TagLookupIn(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    artist: str | None = Field(default=None, max_length=300)
    album: str | None = Field(default=None, max_length=300)


class TagApplyIn(BaseModel):
    values: dict[str, str | None] = Field(max_length=20)
    source: str = Field(default="musicbrainz", pattern="^(musicbrainz|manual)$")


class RevertIn(BaseModel):
    force: bool = False


class ListenIn(BaseModel):
    track_id: int
    played_seconds: float = Field(ge=0, le=86400)
    started_at: float | None = None


class NowPlayingIn(BaseModel):
    track_id: int


class PlayIn(BaseModel):
    track_id: int
    # When it was played (unix time). Set by the phone for plays made offline and sent later.
    at: float | None = None


class IdsIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=10_000)


class PositionIn(BaseModel):
    queue_index: int = Field(ge=0)
    position: float = Field(ge=0, le=10**7)
    track_id: int


class SettingsIn(BaseModel):
    values: dict = Field(default_factory=dict, max_length=50)
    features: dict[str, bool] = Field(default_factory=dict, max_length=20)


class TokenIn(BaseModel):
    token: str = Field(max_length=1024)


class MergeIn(BaseModel):
    base: list[int] = Field(max_length=20000)  # the playlist as the phone last saw it
    new: list[int] = Field(max_length=20000)   # the phone's edited version


def merge_lists(base: list[int], new: list[int], current: list[int]) -> list[int]:
    """Three-way merge of an offline edit: keep the server's changes, apply the phone's.
    Removed-by-phone songs go, added-by-phone songs are inserted after their predecessor in `new`;
    if the phone only reordered (same songs), its order wins."""
    removed = [t for t in base if t not in new]
    added = [t for t in new if t not in base]
    out = list(current)
    for t in removed:
        if t in out:
            out.remove(t)
    if not added and not removed and sorted(base) == sorted(new) and sorted(out) == sorted(new):
        return list(new)
    front = 0
    for t in added:
        i = new.index(t)
        prev = next((new[j] for j in range(i - 1, -1, -1) if new[j] in out), None)
        if prev is None:
            out.insert(front, t); front += 1
        else:
            out.insert(out.index(prev) + 1, t)
    return out


class LinkIn(BaseModel):
    name: str = Field("My other computer", min_length=1, max_length=60)
    link: str = Field(min_length=10, max_length=2000)


class CopyIn(BaseModel):
    track_ids: list[int] | None = Field(None, max_length=100000)  # None = everything I don't have


class BackupIn(BaseModel):
    passphrase: str = Field(min_length=8, max_length=1024)


class PairIn(BaseModel):
    name: str = Field("Phone", min_length=1, max_length=60)
    address: str | None = Field(None, max_length=255)
    https_port: int = Field(8412, ge=1, le=65535)


class RatingIn(BaseModel):
    rating: int | None = Field(None, ge=0, le=5)
    loved: bool | None = None


class RatingsIn(BaseModel):
    track_ids: list[int] = Field(..., min_length=1, max_length=5000)
    rating: int | None = Field(None, ge=0, le=5)
    loved: bool | None = None


class TrimIn(BaseModel):
    start_time: float | None = Field(None, ge=0, le=100 * 3600)   # None = from the beginning
    stop_time: float | None = Field(None, gt=0, le=100 * 3600)    # None = to the end


class ResumeIn(BaseModel):
    position: float = Field(..., ge=0, le=100 * 3600)


class BulkTagIn(BaseModel):
    track_ids: list[int] = Field(..., min_length=1, max_length=5000)
    values: dict[str, str | None]


class RenameIn(BaseModel):
    track_ids: list[int] = Field(..., min_length=1, max_length=10000)
    pattern: str = Field(..., min_length=1, max_length=300)


class SpellingIn(BaseModel):
    names: list[str] = Field(..., min_length=1, max_length=20)
    use: str = Field(..., min_length=1, max_length=300)


class CoversIn(BaseModel):
    albums: list[dict] | None = None


class PodcastIn(BaseModel):
    url: str | None = Field(None, max_length=2000)
    opml: str | None = Field(None, max_length=5_000_000)


class PodcastAutoIn(BaseModel):
    auto_download: bool


class EpisodePosIn(BaseModel):
    position: float = Field(0, ge=0, le=100 * 3600)
    played: bool | None = None


def create_app(config: Config, db: Database | None = None, providers: dict | None = None,
               mb_client=None, lb_client=None, syncthing=None,
               settings_path: Path | None = None, request_restart=None) -> FastAPI:
    db = db or Database(config.db_path)
    scan_lock = threading.Lock()
    roots = tuple(config.library_paths)

    downloads = None
    if config.features.downloads and config.effective_download_path is not None:
        from .downloads import DownloadManager
        from .providers import builtin_providers
        downloads = DownloadManager(db, providers if providers is not None else builtin_providers(config),
                                    staging_root=config.data_dir / "staging",
                                    dest=config.effective_download_path,
                                    default_format=config.download_format)

    tagging = None
    if config.features.tagging:
        from .tagging import TaggingService
        tagging = TaggingService(db, roots, mb_client)
    if downloads and config.features.auto_tag:
        from .autotag import AutoTagger
        from .tagging import TaggingService
        downloads.tagger = AutoTagger(tagging or TaggingService(db, roots, mb_client))

    scrobbler = recommender = None
    if config.features.scrobbling or config.features.recommendations:
        from . import listenbrainz as lb
        client = lb_client or lb.Client(config.listenbrainz_token)
        if config.features.scrobbling:
            scrobbler = lb.Scrobbler(db, client)
        if config.features.recommendations:
            recommender = lb.Recommender(db, client, config.listenbrainz_user, scrobbler)

    sync = None
    if config.features.sync:
        from .sync import StateSync, Syncthing
        st = syncthing or Syncthing(config.syncthing_url, config.syncthing_api_key)
        sync = StateSync(db, roots, config.effective_sync_dir, config.data_dir,
                         config.device_name, st)

    def state_guard():
        """Serialize local edits with background merges (no-op without sync)."""
        return sync._lock if sync else contextlib.nullcontext()

    def after_change(kind: str, pid: int | None = None, uid: str | None = None) -> None:
        if sync is None:
            # Remember there are edits the sync doc hasn't seen, for when sync is turned on.
            db.execute("INSERT INTO kv (key, value) VALUES ('sync_local_dirty', '1') "
                       "ON CONFLICT(key) DO UPDATE SET value = '1'")
            return
        if kind == "playlist":
            sync.export_playlist(pid)
        elif kind == "playlist_deleted":
            sync.delete_playlist(uid)
        elif kind == "queue":
            sync.export_queue()
        sync.local_changed()

    def _rescan():
        if not scan_lock.acquire(blocking=False):
            return None
        try:
            result = scan_library(db, roots)
            if sync:
                sync.materialize()  # newly arrived files may resolve synced playlist entries
            return result
        finally:
            scan_lock.release()

    if sync:
        sync.on_library_changed = _rescan
        if downloads:
            downloads.claims = sync

    from .dedupe import Dedupe, DedupeError
    dedupe = Dedupe(db, roots)

    from .live import Hub, SnapcastPlayer
    hub = Hub()

    @asynccontextmanager
    async def lifespan(_app):
        _app.state.start_background()
        if sync:
            sync.start()
        if downloads:
            downloads.start()
        if scrobbler:
            scrobbler.start()
        yield
        _app.state.stop_background()
        for player in list(hub._local.values()):  # stop multi-room / Sonos output with the engine
            try:
                player.handle({"action": "pause"})
            except Exception:
                pass
        if sync:
            sync.stop()
        if scrobbler:
            scrobbler.stop()
        if downloads:
            downloads.stop()
        db.close()

    app = FastAPI(title="NoTrackTunes", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")

    app.state.sync = sync
    app.state.hub = hub

    if not config.exposed:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        # Block cross-site requests to the API (CSRF / drive-by access from other
        # websites to a localhost server). Browsers send Sec-Fetch-Site and Origin.
        if request.url.path.startswith("/api/"):
            site = request.headers.get("sec-fetch-site")
            origin = request.headers.get("origin")
            host = request.headers.get("host", "")
            cross = site == "cross-site" or (
                origin is not None and origin.split("://", 1)[-1] != host
            )
            if cross:
                return Response("Cross-site request blocked", status_code=403)
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        # Older Safari doesn't treat same-host ws:// as 'self'; allow exactly this host's WebSocket.
        host = request.headers.get("host", "")
        if re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{1,255}", host):
            response.headers["Content-Security-Policy"] = SECURITY_HEADERS["Content-Security-Policy"].replace(
                "connect-src 'self'", f"connect-src 'self' ws://{host} wss://{host}")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        else:
            # UI files: always revalidate (cheap 304 via ETag), so updates show up on reload.
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    # ---- auth ---------------------------------------------------------------
    # The cookie holds a value derived from the token, never the token itself.
    session_value = (hmac.new(config.api_token.encode(), b"ntt-session-v1", hashlib.sha256).hexdigest()
                     if config.api_token else None)

    def _token_ok(candidate: str | None) -> bool:
        return bool(candidate) and hmac.compare_digest(candidate.encode(), config.api_token.encode())

    def _session_ok(candidate: str | None) -> bool:
        return bool(candidate) and hmac.compare_digest(candidate.encode(), session_value.encode())

    from .pairing import DeviceTokens
    devices = DeviceTokens(db)

    def _bearer(headers) -> str | None:
        header = headers.get("authorization", "")
        return header[7:] if header.lower().startswith("bearer ") else None

    def _owner(request) -> bool:
        """The main token / web session (not a paired device's own token)."""
        return _token_ok(_bearer(request.headers)) or _session_ok(request.cookies.get(SESSION_COOKIE))

    def require_auth(request: Request) -> None:
        if not config.api_token:
            return
        if _owner(request) or devices.verify(_bearer(request.headers)) \
                or devices.verify_session(request.cookies.get(SESSION_COOKIE)):
            return
        raise HTTPException(401, "Authentication required")

    @app.get("/api/status")
    def status():
        # Unauthenticated, reveals only what the UI needs to show a login prompt.
        return {"version": __version__, "auth_required": bool(config.api_token)}

    @app.post("/api/session")
    def login(body: TokenIn, request: Request, response: Response):
        if not config.api_token:
            return {"ok": True}
        if not _token_ok(body.token):
            raise HTTPException(401, "Invalid token")
        response.set_cookie(SESSION_COOKIE, session_value, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", max_age=60 * 60 * 24 * 30)
        return {"ok": True}

    @app.delete("/api/session")
    def logout(response: Response):
        response.delete_cookie(SESSION_COOKIE)
        return {"ok": True}

    auth = [Depends(require_auth)]

    # ---- features -----------------------------------------------------------
    @app.get("/api/features", dependencies=auth)
    def features():
        f = dict(vars(config.features))
        f["downloads"] = downloads is not None  # off if enabled but no library to download into
        return f

    # ---- library ------------------------------------------------------------
    @app.post("/api/library/scan", dependencies=auth)
    def scan():
        result = _rescan()
        if result is None:
            raise HTTPException(409, "A scan is already running")
        return vars(result)

    @app.post("/api/plays", dependencies=auth)
    def record_play(body: PlayIn):
        """Local play count (stays on this device unless sync is on)."""
        now = time.time()
        at = now if body.at is None or body.at < 946684800 else min(body.at, now)  # no future / pre-2000 times
        with state_guard():
            if body.at is not None and db.execute(
                    "SELECT 1 FROM play_history WHERE track_id = ? AND ABS(at - ?) < 0.001", (body.track_id, at)):
                return {"ok": True, "duplicate": True}  # the phone re-sent a play we already have
            db.execute("UPDATE tracks SET plays = plays + 1 WHERE id = ?", (body.track_id,))
            db.execute("INSERT INTO play_history (track_id, at) SELECT id, ? FROM tracks WHERE id = ?",
                       (at, body.track_id))
            if sync:
                sync.record_play(body.track_id)
                sync.local_changed()
        return {"ok": True}

    @app.get("/api/library/stats", dependencies=auth)
    def stats():
        row = db.execute("SELECT COUNT(*) AS tracks, COUNT(DISTINCT artist) AS artists, "
                         "COUNT(DISTINCT album) AS albums FROM tracks")[0]
        return {**dict(row), "library_paths": [str(p) for p in roots]}

    @app.get("/api/tracks", dependencies=auth)
    def tracks(q: str | None = None, artist: str | None = None, album: str | None = None,
               genre: str | None = None, folder: str | None = None, limit: int = 500, offset: int = 0,
               sort: str | None = None):
        limit = max(1, min(limit, 5000))
        offset = max(0, offset)
        where, params = [], []
        if q:
            # Every whitespace-separated term must match some field.
            for term in q.split()[:10]:
                like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                where.append("(" + " OR ".join(f"{f} LIKE ? ESCAPE '\\'" for f in SEARCH_FIELDS) + ")")
                params += [like] * len(SEARCH_FIELDS)
        for col, val in (("artist", artist), ("album", album), ("genre", genre)):
            if val is not None:
                where.append(f"{col} = ?")
                params.append(val)
        if folder is not None:
            # songs directly in this folder (an absolute folder inside a library root)
            d = folder.rstrip("/\\")
            where.append("path LIKE ? ESCAPE '\\' AND instr(substr(path, ?), '/') = 0 AND instr(substr(path, ?), '\\') = 0")
            esc = d.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params += [esc + os.sep.replace("\\", "\\\\") + "%", len(d) + 2, len(d) + 2]
        sql = f"SELECT {TRACK_COLUMNS} FROM tracks"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY " + TRACK_SORTS.get(sort or "", TRACK_SORTS[""]) + " LIMIT ? OFFSET ?"
        return [dict(r) for r in db.execute(sql, (*params, limit, offset))]

    @app.get("/api/stats", dependencies=auth)
    def stats_listening(period: str = "month"):
        from .stats import listening
        return listening(db, period)

    @app.get("/api/stats/library", dependencies=auth)
    def stats_library():
        from .stats import library
        return library(db, roots)

    @app.get("/api/search", dependencies=auth)
    def smart_search(q: str, tracks: int = 50):
        from .search import search
        return search(db, q[:200], TRACK_COLUMNS, track_limit=max(1, min(tracks, 500)))

    @app.get("/api/folders", dependencies=auth)
    def folders():
        """Every folder that directly contains songs, relative to its library folder."""
        counts: dict[str, int] = {}
        for r in db.execute("SELECT path FROM tracks"):
            d = os.path.dirname(r["path"])
            counts[d] = counts.get(d, 0) + 1
        out = []
        for d, n in counts.items():
            root = next((r for r in roots if Path(d) == r or Path(d).is_relative_to(r)), None)
            if root is None:
                continue
            rel = str(Path(d).relative_to(root))
            out.append({"path": d, "root": root.name or str(root), "name": rel if rel != "." else root.name or str(root),
                        "tracks": n})
        out.sort(key=lambda f: (f["root"].lower(), f["name"].lower()))
        return out

    @app.get("/api/artists", dependencies=auth)
    def artists():
        return [r["artist"] for r in db.execute(
            "SELECT DISTINCT artist FROM tracks WHERE artist IS NOT NULL ORDER BY artist COLLATE NOCASE")]

    @app.get("/api/albums", dependencies=auth)
    def albums(artist: str | None = None, sort: str | None = None, limit: int = 5000):
        sql = ("SELECT album, COALESCE(albumartist, artist) AS artist, MIN(year) AS year, COUNT(*) AS tracks, "
               "SUM(duration) AS duration, MIN(genre) AS genre, MIN(id) AS first_id, MAX(id) AS last_id "
               "FROM tracks WHERE album IS NOT NULL")
        params: tuple = ()
        if artist is not None:
            sql += " AND (artist = ? OR albumartist = ?)"
            params = (artist, artist)
        order = {"recent": "MAX(id) DESC", "year": "year DESC, album COLLATE NOCASE",
                 "title": "album COLLATE NOCASE"}.get(sort or "", "artist COLLATE NOCASE, year, album")
        sql += f" GROUP BY album, COALESCE(albumartist, artist) ORDER BY {order} LIMIT ?"
        return [dict(r) for r in db.execute(sql, (*params, max(1, min(limit, 5000))))]

    @app.get("/api/genres", dependencies=auth)
    def genres():
        return [r["genre"] for r in db.execute(
            "SELECT DISTINCT genre FROM tracks WHERE genre IS NOT NULL ORDER BY genre COLLATE NOCASE")]

    def _track_path(track_id: int) -> Path:
        rows = db.execute("SELECT path FROM tracks WHERE id = ?", (track_id,))
        if not rows:
            raise HTTPException(404, "Track not found")
        path = Path(rows[0]["path"]).resolve()
        if not any(path.is_relative_to(r) for r in roots) or not path.is_file():
            raise HTTPException(404, "Track not available")
        return path

    from . import artwork

    @app.get("/api/tracks/{track_id}/stream", dependencies=auth)
    def stream(track_id: int):
        path = _track_path(track_id)
        from .transcode import TranscodeError, flac_for, needs
        if needs(path):   # WMA, APE, DSD, …: a lossless FLAC copy every browser and phone can play
            try:
                path = flac_for(path, config.data_dir / "transcoded", track_id)
            except TranscodeError as e:
                raise HTTPException(415, str(e))
        mime = MIME.get(path.suffix.lower().lstrip("."), "application/octet-stream")
        # Range requests for seeking; short private caching lets clients preload the next song (gapless-ish).
        return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/tracks/{track_id}/lyrics", dependencies=auth)
    def lyrics(track_id: int, online: bool = False):
        """online=true: the user asked to search LRCLIB again (ignores the "not found" memory)."""
        from .lyrics import cached, fetch_online, lyrics_for
        path = _track_path(track_id)
        found = lyrics_for(path) or cached(config.data_dir, track_id)
        if found is None and config.features.lyrics_online:
            row = db.execute("SELECT title, artist, album, duration FROM tracks WHERE id = ?", (track_id,))[0]
            found = fetch_online(path, config.data_dir, track_id, dict(row), force=online)
        if found is None:
            raise HTTPException(404, "No lyrics in this file")
        return found

    @app.get("/api/tracks/{track_id}/cover", dependencies=auth)
    def cover(track_id: int):
        art = artwork.get(_track_path(track_id))
        if art is None:
            raise HTTPException(404, "No cover", headers={"Cache-Control": "private, max-age=300"})
        data, mime = art
        return Response(data, media_type=mime, headers={
            "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})

    @app.get("/api/albums/cover", dependencies=auth)
    def album_cover(album: str, artist: str | None = None):
        sql = "SELECT id FROM tracks WHERE album = ?" + (" AND (albumartist = ? OR artist = ?)" if artist else "")
        rows = db.execute(sql + " ORDER BY disc_no, track_no LIMIT 5", (album, artist, artist) if artist else (album,))
        for r in rows:
            try:
                return cover(r["id"])
            except HTTPException:
                continue
        # Let the browser remember "no cover" for a while: album grids otherwise ask again on every view,
        # and those requests can take the browser's few connections that playback needs.
        raise HTTPException(404, "No cover", headers={"Cache-Control": "private, max-age=300"})

    @app.put("/api/albums/cover", dependencies=auth)
    async def set_album_cover(request: Request, album: str, artist: str | None = None):
        """Use your own image as the album's cover: saved as cover.jpg/png in the album's folder."""
        from collections import Counter
        from .bulk import save_cover
        data = await request.body()
        if not data or len(data) > artwork.MAX_BYTES:
            raise HTTPException(413, "Image too large (or empty)")
        sql = "SELECT path FROM tracks WHERE album = ?" + (" AND (albumartist = ? OR artist = ?)" if artist else "")
        rows = db.execute(sql, (album, artist, artist) if artist else (album,))
        if not rows:
            raise HTTPException(404, "Unknown album")
        folder = Path(Counter(str(Path(r["path"]).parent) for r in rows).most_common(1)[0][0])
        rf = folder.resolve()
        if not any(rf == Path(r).resolve() or Path(r).resolve() in rf.parents for r in roots):
            raise HTTPException(403, "The album isn't inside a library folder")
        try:
            dest = await asyncio.to_thread(save_cover, folder, data)
        except ValueError as e:
            raise HTTPException(415, str(e)) from e
        except OSError as e:
            raise HTTPException(500, f"Could not save the cover: {e}") from e
        return {"saved": dest.name}

    # ---- playlists ----------------------------------------------------------
    def _check_tracks(ids: list[int]) -> None:
        if not ids:
            return
        found = set()
        for i in range(0, len(ids), 900):
            chunk = ids[i:i + 900]
            found |= {r["id"] for r in db.execute(
                f"SELECT id FROM tracks WHERE id IN ({','.join('?' * len(chunk))})", tuple(chunk))}
        missing = set(ids) - found
        if missing:
            raise HTTPException(422, f"Unknown track ids: {sorted(missing)[:10]}")

    def _get_playlist(pid: int):
        rows = db.execute("SELECT id, name FROM playlists WHERE id = ?", (pid,))
        if not rows:
            raise HTTPException(404, "Playlist not found")
        return dict(rows[0])

    @app.get("/api/playlists", dependencies=auth)
    def list_playlists():
        return [dict(r) for r in db.execute(
            "SELECT p.id, p.name, COUNT(i.track_id) AS tracks FROM playlists p "
            "LEFT JOIN playlist_items i ON i.playlist_id = p.id GROUP BY p.id ORDER BY p.name COLLATE NOCASE")]

    @app.post("/api/playlists", dependencies=auth, status_code=201)
    def create_playlist(body: PlaylistIn):
        with state_guard():
            with db.transaction() as conn:
                cur = conn.execute("INSERT INTO playlists (name, uuid) VALUES (?, ?)",
                                   (body.name.strip(), str(uuid.uuid4())))
            after_change("playlist", cur.lastrowid)
        return _get_playlist(cur.lastrowid)

    @app.get("/api/playlists/{pid}", dependencies=auth)
    def get_playlist(pid: int):
        p = _get_playlist(pid)
        p["tracks"] = [dict(r) for r in db.execute(
            f"SELECT {', '.join('t.' + c.strip() for c in TRACK_COLUMNS.split(','))} FROM playlist_items i "
            "JOIN tracks t ON t.id = i.track_id WHERE i.playlist_id = ? ORDER BY i.position", (pid,))]
        p["missing"] = [dict(r) for r in db.execute(
            "SELECT id, artist, title, album, duration FROM playlist_missing WHERE playlist_id = ? ORDER BY id", (pid,))]
        return p

    # ---- import / export ----------------------------------------------------
    @app.post("/api/playlists/import/preview", dependencies=auth)
    def import_preview(body: ImportIn):
        from .playlist_io import ImportError_, parse, preview
        if body.url:
            if downloads is None or "ytdlp" not in downloads.providers:
                raise HTTPException(422, "Playlist links need the Downloads feature (yt-dlp). "
                                         "For Spotify, Apple Music or Deezer, export the playlist as a CSV file and import that.")
            try:
                items, name = downloads.providers["ytdlp"].playlist(body.url)
            except ProviderError as e:
                raise HTTPException(422, str(e))
            items = [{**i, "album": None, "path": None} for i in items]
        elif body.content is not None:
            try:
                items, name = parse(body.filename or "", body.content.encode("utf-8"))
            except ImportError_ as e:
                raise HTTPException(422, str(e))
        else:
            raise HTTPException(422, "Send a file or a link")
        if not items:
            raise HTTPException(422, "No songs found in that playlist")
        return {"name": name or "Imported", **preview(db, items, roots)}

    @app.post("/api/playlists/import", dependencies=auth, status_code=201)
    def import_create(body: ImportCreate):
        known = {r["id"] for r in db.execute("SELECT id FROM tracks")}
        ids, missing, last = [], [], None
        for it in body.items:
            if it.track_id is not None and it.track_id in known:
                ids.append(it.track_id); last = it.track_id
            else:
                missing.append((last, it.artist, it.title, it.album, it.duration))
        p = create_playlist(PlaylistIn(name=body.name))
        set_playlist_tracks(p["id"], TrackIds(track_ids=ids))
        with db.transaction() as conn:
            conn.executemany("INSERT INTO playlist_missing (playlist_id, after_track, artist, title, album, duration) "
                             "VALUES (?, ?, ?, ?, ?, ?)", [(p["id"], *m) for m in missing])
        started = False
        if body.download_missing and missing:
            if downloads is None:
                raise HTTPException(422, "Downloads feature is off")
            prov = body.provider or next(iter(downloads.providers))
            threading.Thread(target=_download_missing, args=(p["id"], prov), daemon=True).start()
            started = True
        return {**get_playlist(p["id"]), "downloading": started}

    def _rematch(pid: int) -> dict:
        from .playlist_io import Matcher
        rows = [dict(r) for r in db.execute("SELECT * FROM playlist_missing WHERE playlist_id = ? ORDER BY id", (pid,))]
        if not rows:
            return {"found": 0, "missing": 0}
        m = Matcher(db, roots)
        current = [t["id"] for t in get_playlist(pid)["tracks"]]
        found_ids = []
        for r in rows:
            tid = m.match(r)
            if tid is None or tid in current:
                if tid is not None:
                    found_ids.append(r["id"])
                continue
            pos = current.index(r["after_track"]) + 1 if r["after_track"] in current else len(current)
            current.insert(pos, tid)
            # following missing songs that came after this one go after it
            db.execute("UPDATE playlist_missing SET after_track = ? WHERE playlist_id = ? AND after_track IS ? AND id > ?",
                       (tid, pid, r["after_track"], r["id"]))
            for later in rows:
                if later["id"] > r["id"] and later["after_track"] == r["after_track"]:
                    later["after_track"] = tid
            found_ids.append(r["id"])
        if found_ids:
            set_playlist_tracks(pid, TrackIds(track_ids=current))
            with db.transaction() as conn:
                conn.executemany("DELETE FROM playlist_missing WHERE id = ?", [(i,) for i in found_ids])
        return {"found": len(found_ids), "missing": len(rows) - len(found_ids)}

    @app.post("/api/playlists/{pid}/rematch", dependencies=auth)
    def rematch(pid: int):
        _get_playlist(pid)
        return _rematch(pid)

    @app.delete("/api/playlists/{pid}/missing", dependencies=auth, status_code=204)
    def forget_missing(pid: int):
        db.execute("DELETE FROM playlist_missing WHERE playlist_id = ?", (pid,))

    @app.post("/api/playlists/{pid}/download-missing", dependencies=auth, status_code=202)
    def download_missing(pid: int, provider: str | None = None):
        _get_playlist(pid)
        if downloads is None:
            raise HTTPException(422, "Downloads feature is off")
        threading.Thread(target=_download_missing, args=(pid, provider or next(iter(downloads.providers))), daemon=True).start()
        return {"ok": True}

    def _download_missing(pid: int, provider: str) -> None:
        """Search + queue each missing song, wait for the downloads, then match them into the playlist."""
        from .downloads import DuplicateDownload
        from .matching import first_artist, guess_artist_title, norm
        jobs = []
        for r in db.execute("SELECT artist, title, duration FROM playlist_missing WHERE playlist_id = ?", (pid,)):
            try:
                results = downloads.search(provider, f"{r['artist'] or ''} {r['title']}".strip(), 6)
            except Exception:
                continue
            def score(x):
                a, t = guess_artist_title(x.title, x.artist)
                s = 2 if norm(t) == norm(r["title"]) else (1 if norm(r["title"]) in norm(x.title) else 0)
                s += 1 if r["artist"] and first_artist(r["artist"]) in norm(f"{a or ''}{x.title}") else 0
                if r["duration"] and x.duration:
                    s += 1 if abs(x.duration - r["duration"]) <= 5 else -1
                return s
            good = sorted((x for x in results if score(x) >= 2), key=score, reverse=True)
            if not good:
                continue
            try:
                jobs.append(downloads.submit(good[0])["id"])
            except (DuplicateDownload, ProviderError):
                continue
        deadline = time.time() + 3 * 3600
        while jobs and time.time() < deadline:
            states = [(downloads.get(j) or {}).get("status") for j in jobs]
            if all(st not in ("queued", "running") for st in states):
                break
            time.sleep(5)
        try:
            _rematch(pid)
        except HTTPException:
            pass  # playlist deleted meanwhile

    @app.get("/api/playlists/{pid}/export", dependencies=auth)
    def export_playlist(pid: int, format: str = "m3u8"):
        from .playlist_io import export_csv, export_m3u
        p = get_playlist(pid)
        paths = {r["id"]: r["path"] for r in db.execute(
            "SELECT t.id, t.path FROM playlist_items i JOIN tracks t ON t.id = i.track_id WHERE i.playlist_id = ?", (pid,))}
        tracks = [{**t, "path": paths.get(t["id"], "")} for t in p["tracks"]]
        safe = re.sub(r'[^\w\- ]+', "_", p["name"]).strip() or "playlist"
        if format == "csv":
            return Response(export_csv(tracks), media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{safe}.csv"'})
        if format != "m3u8":
            raise HTTPException(422, "format must be m3u8 or csv")
        return Response(export_m3u(p["name"], tracks), media_type="audio/x-mpegurl; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{safe}.m3u8"'})

    @app.patch("/api/playlists/{pid}", dependencies=auth)
    def rename_playlist(pid: int, body: PlaylistIn):
        _get_playlist(pid)
        with state_guard():
            db.execute("UPDATE playlists SET name = ? WHERE id = ?", (body.name.strip(), pid))
            after_change("playlist", pid)
        return _get_playlist(pid)

    @app.put("/api/playlists/{pid}/tracks", dependencies=auth)
    def set_playlist_tracks(pid: int, body: TrackIds):
        _get_playlist(pid)
        _check_tracks(body.track_ids)
        with state_guard():
            with db.transaction() as conn:
                conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (pid,))
                conn.executemany("INSERT INTO playlist_items (playlist_id, position, track_id) VALUES (?, ?, ?)",
                                 [(pid, i, t) for i, t in enumerate(body.track_ids)])
            after_change("playlist", pid)
        return get_playlist(pid)

    @app.post("/api/playlists/{pid}/merge", dependencies=auth)
    def merge_playlist(pid: int, body: MergeIn):
        current = [t["id"] for t in get_playlist(pid)["tracks"]]
        known = {r["id"] for r in db.execute("SELECT id FROM tracks")}
        merged = [t for t in merge_lists(body.base, body.new, current) if t in known]
        return set_playlist_tracks(pid, TrackIds(track_ids=merged))

    @app.post("/api/playlists/{pid}/tracks", dependencies=auth)
    def append_playlist_tracks(pid: int, body: TrackIds):
        current = [t["id"] for t in get_playlist(pid)["tracks"]]
        return set_playlist_tracks(pid, TrackIds(track_ids=current + body.track_ids))

    @app.delete("/api/playlists/{pid}", dependencies=auth, status_code=204)
    def delete_playlist(pid: int):
        _get_playlist(pid)
        with state_guard():
            uid = db.execute("SELECT uuid FROM playlists WHERE id = ?", (pid,))[0]["uuid"]
            db.execute("DELETE FROM playlists WHERE id = ?", (pid,))
            after_change("playlist_deleted", uid=uid)

    # ---- queue (server-side so it can be synced across devices later) -------
    def _get_queue():
        items = [dict(r) for r in db.execute(
            f"SELECT {', '.join('t.' + c.strip() for c in TRACK_COLUMNS.split(','))} FROM queue q "
            "JOIN tracks t ON t.id = q.track_id ORDER BY q.position")]
        cur = db.execute("SELECT value FROM kv WHERE key = 'queue_current'")
        current = int(cur[0]["value"]) if cur else 0
        pos = db.execute("SELECT value FROM kv WHERE key = 'queue_position'")
        try:
            position = json.loads(pos[0]["value"]) if pos else None
        except (TypeError, ValueError):
            position = None
        return {"tracks": items, "current": min(current, max(len(items) - 1, 0)), "position": position}

    @app.get("/api/queue", dependencies=auth)
    def get_queue():
        return _get_queue()

    @app.put("/api/queue", dependencies=auth)
    def set_queue(body: QueueIn):
        _check_tracks(body.track_ids)
        with state_guard():
            with db.transaction() as conn:
                conn.execute("DELETE FROM queue")
                conn.executemany("INSERT INTO queue (position, track_id) VALUES (?, ?)",
                                 list(enumerate(body.track_ids)))
                conn.execute("INSERT INTO kv (key, value) VALUES ('queue_current', ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(body.current),))
            after_change("queue")
        return _get_queue()

    def _from_this_computer(request: Request) -> bool:
        # proxy_headers is off, so this is the real TCP peer. (Behind a local reverse proxy such
        # as `tailscale serve` every request looks local, but it still had to pass the token.)
        try:
            return ipaddress.ip_address(request.client.host).is_loopback if request.client else False
        except ValueError:
            return False

    # ---- settings (edit the config file from the UI, then restart) ---------
    if settings_path is not None:
        from .settings import SettingsError, get_settings, update_settings

        @app.get("/api/settings", dependencies=auth)
        def settings_get(request: Request):
            return {**get_settings(settings_path), "can_restart": request_restart is not None,
                    "network_editable": _from_this_computer(request)}

        @app.get("/api/settings/folders", dependencies=auth)
        def settings_folders(request: Request, q: str = Query(default="", max_length=1000),
                             root: list[str] = Query(default=[], max_length=50)):
            """Folder names while typing a path in Settings. Not for paired devices' own tokens."""
            if config.api_token and not _owner(request):
                raise HTTPException(403, "Only with the main login")
            from .folders import suggest
            return suggest(q, root)

        @app.put("/api/settings", dependencies=auth)
        def settings_put(body: SettingsIn, request: Request):
            try:
                update_settings(settings_path, body.values, body.features,
                                allow_network=_from_this_computer(request))
            except SettingsError as e:
                raise HTTPException(422, str(e))
            if request_restart is None:
                return {"saved": True, "restarting": False}
            threading.Timer(0.5, request_restart).start()  # after this response is sent
            return {"saved": True, "restarting": True}

    # ---- pairing: encrypted access + per-device tokens ----------------------
    def _pairing_guard(request: Request) -> None:
        # Creating access for new devices happens on the computer itself (you scan its screen),
        # with the owner's login — a paired device can't mint more tokens.
        if not _from_this_computer(request) or (config.api_token and not _owner(request)):
            raise HTTPException(403, "Pair new devices from a browser on the computer NoTrackTunes runs on.")

    def _https_url(addr: str) -> str:
        host = f"[{addr}]" if ":" in addr else addr
        return f"https://{host}:{config.https_port}"

    @app.get("/api/pairing", dependencies=auth)
    def pairing_status(request: Request):
        from .pairing import local_addresses, spki_sha256
        enabled = config.https_port is not None and config.tls_cert is not None
        return {"enabled": enabled, "https_port": config.https_port,
                "addresses": local_addresses() if enabled else [],
                "fingerprint": spki_sha256(config.tls_cert) if enabled else None,
                "can_pair": _from_this_computer(request) and (not config.api_token or _owner(request)),
                "devices": devices.list()}

    @app.post("/api/pairing/enable", dependencies=auth)
    def pairing_enable(body: PairIn, request: Request):
        _pairing_guard(request)
        if settings_path is None:
            raise HTTPException(409, "No config file to save to.")
        if body.https_port == config.port:
            raise HTTPException(422, "Pick a port different from the main one.")
        from .pairing import generate_cert
        from .settings import SettingsError, update_settings
        cert, key = (config.tls_cert, config.tls_key) if config.tls_cert else generate_cert(config.data_dir / "tls")
        values = {"tls_cert": str(cert), "tls_key": str(key), "https_port": body.https_port}
        if not config.api_token:
            values["api_token"] = secrets.token_urlsafe(24)
        try:
            update_settings(settings_path, values, None, allow_network=True)
        except SettingsError as e:
            raise HTTPException(422, str(e))
        restarting = request_restart is not None
        if restarting:
            threading.Timer(0.5, request_restart).start()
        return {"saved": True, "restarting": restarting}

    @app.post("/api/pairing", dependencies=auth)
    def pairing_create(body: PairIn, request: Request):
        _pairing_guard(request)
        from .pairing import local_addresses, pairing_link, qr_data_uri, spki_sha256
        if config.https_port is None or config.tls_cert is None:
            raise HTTPException(409, "Turn on encrypted access first.")
        addrs = local_addresses()
        addr = body.address if body.address in addrs else (addrs[0] if addrs else None)
        if addr is None:
            raise HTTPException(409, "This computer has no network address other devices could use.")
        token = devices.create(body.name)
        url = _https_url(addr)
        link = pairing_link(url, token, spki_sha256(config.tls_cert))
        return {"url": url, "link": link, "qr": qr_data_uri(link)}

    @app.delete("/api/devices/{tid}", dependencies=auth)
    def device_revoke(tid: int, request: Request):
        if config.api_token and not _owner(request):
            raise HTTPException(403, "Only the owner login can remove devices.")
        if not devices.revoke(tid):
            raise HTTPException(404, "Unknown device")
        return {"ok": True}

    # ---- uploads from the phone (feature "uploads") -------------------------
    @app.post("/api/library/upload", dependencies=auth, status_code=201)
    async def upload(request: Request, filename: str):
        if not config.features.uploads:
            raise HTTPException(404, "Uploads are turned off (⚙ Settings → Features)")
        dest_root = config.effective_download_path
        if dest_root is None:
            raise HTTPException(409, "No music folder configured")
        from starlette.concurrency import run_in_threadpool
        from .uploads import UploadError, accept_upload, stage_name
        staging = config.data_dir / "staging" / "uploads"
        staging.mkdir(parents=True, exist_ok=True)
        try:
            tmp = staging / stage_name(filename)
        except UploadError as e:
            raise HTTPException(422, str(e))
        from .downloads import MAX_FILE_BYTES
        size = 0
        try:
            with open(tmp, "xb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_FILE_BYTES:
                        raise HTTPException(413, "File too large")
                    f.write(chunk)
            with state_guard():
                result = await run_in_threadpool(accept_upload, db, tmp, staging, dest_root / "Uploads")
        except UploadError as e:
            raise HTTPException(e.status, str(e))
        finally:
            tmp.unlink(missing_ok=True)
        return result

    # ---- smart playlists ----------------------------------------------------
    _tcols = ", ".join("t." + c.strip() for c in TRACK_COLUMNS.split(","))

    def _smart(sid: int) -> dict:
        rows = db.execute("SELECT id, name, rules FROM smart_playlists WHERE id = ?", (sid,))
        if not rows:
            raise HTTPException(404, "No such smart playlist")
        return {"id": rows[0]["id"], "name": rows[0]["name"], "rules": json.loads(rows[0]["rules"])}

    def _smart_tracks(rules: Rules) -> list[dict]:
        try:
            return evaluate(db, rules, _tcols)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/smart", dependencies=auth)
    def smart_list():
        return [{"id": r["id"], "name": r["name"]} for r in
                db.execute("SELECT id, name FROM smart_playlists ORDER BY name COLLATE NOCASE")]

    @app.post("/api/smart/preview", dependencies=auth)
    def smart_preview(body: Rules):
        tracks = _smart_tracks(body)
        return {"count": len(tracks), "tracks": tracks[:50]}

    @app.post("/api/smart", dependencies=auth, status_code=201)
    def smart_create(body: SmartIn):
        _smart_tracks(body.rules)  # validate
        cur = db.execute("INSERT INTO smart_playlists (name, rules) VALUES (?, ?) RETURNING id",
                         (body.name.strip(), body.rules.model_dump_json()))
        return _smart(cur[0]["id"])

    @app.get("/api/smart/{sid}", dependencies=auth)
    def smart_get(sid: int):
        sp = _smart(sid)
        return {**sp, "tracks": _smart_tracks(Rules(**sp["rules"]))}

    @app.put("/api/smart/{sid}", dependencies=auth)
    def smart_update(sid: int, body: SmartIn):
        _smart(sid); _smart_tracks(body.rules)
        db.execute("UPDATE smart_playlists SET name = ?, rules = ? WHERE id = ?",
                   (body.name.strip(), body.rules.model_dump_json(), sid))
        return _smart(sid)

    @app.delete("/api/smart/{sid}", dependencies=auth, status_code=204)
    def smart_delete(sid: int):
        _smart(sid)
        db.execute("DELETE FROM smart_playlists WHERE id = ?", (sid,))

    # ---- linked devices: browse, stream and copy from your other NoTrackTunes ----
    from .links import LinkError, Links
    from .scanner import index_file as _index_file
    links = Links(db, config.effective_download_path, config.data_dir / "staging" / "links", _index_file)

    def _link_call(fn, *a):
        try:
            return fn(*a)
        except LinkError as e:
            raise HTTPException(e.status, str(e))

    def _owner_only(request: Request):
        if config.api_token and not _owner(request):
            raise HTTPException(403, "Only the owner login can change linked devices.")

    @app.get("/api/links", dependencies=auth)
    def links_list():
        return {"devices": links.list(), "jobs": list(links.jobs.values())}

    @app.post("/api/links", dependencies=auth, status_code=201)
    def links_add(body: LinkIn, request: Request):
        _owner_only(request)
        return _link_call(links.add, body.name, body.link)

    @app.delete("/api/links/{lid}", dependencies=auth, status_code=204)
    def links_remove(lid: int, request: Request):
        _owner_only(request)
        if not links.remove(lid):
            raise HTTPException(404, "No such linked device")

    @app.get("/api/links/{lid}/tracks", dependencies=auth)
    def links_tracks(lid: int, q: str | None = None):
        return _link_call(links.tracks, lid, q)

    @app.post("/api/links/{lid}/copy", dependencies=auth)
    def links_copy(lid: int, body: CopyIn, request: Request):
        _owner_only(request)
        return {"job": _link_call(links.copy, lid, body.track_ids)}

    @app.post("/api/links/jobs/{job_id}/cancel", dependencies=auth)
    def links_cancel(job_id: int):
        links.cancel(job_id)
        return {"ok": True}

    def _relay(lid: int, path: str, request: Request, kind: str):
        from fastapi.responses import StreamingResponse
        _, peer = _link_call(links.peer, lid)
        fwd = {"Range": request.headers["range"]} if "range" in request.headers else {}
        c, resp = _link_call(peer.request, path, fwd)
        if resp.status not in (200, 206):
            c.close()
            raise HTTPException(404 if resp.status == 404 else 502, f"No {kind} on the linked device")
        ctype = resp.getheader("Content-Type", "application/octet-stream")
        if kind == "cover" and not ctype.startswith("image/"):
            c.close(); raise HTTPException(502, "Unexpected response")
        headers = {k: v for k in ("Content-Length", "Content-Range", "Accept-Ranges")
                   if (v := resp.getheader(k)) is not None}
        headers["Cache-Control"] = "private, max-age=3600"

        def body():
            try:
                while chunk := resp.read(64 * 1024):
                    yield chunk
            finally:
                c.close()
        return StreamingResponse(body(), status_code=resp.status, media_type=ctype, headers=headers)

    @app.get("/api/links/{lid}/tracks/{tid}/stream", dependencies=auth)
    def links_stream(lid: int, tid: int, request: Request):
        return _relay(lid, f"/api/tracks/{tid}/stream", request, "song")

    @app.get("/api/links/{lid}/tracks/{tid}/lyrics", dependencies=auth)
    def links_lyrics(lid: int, tid: int, online: bool = False):
        from .links import LinkError
        try:
            _, peer = links.peer(lid)
            return peer.json(f"/api/tracks/{int(tid)}/lyrics" + ("?online=true" if online else ""))
        except LinkError as e:
            raise HTTPException(404 if e.status == 404 else e.status, str(e))

    @app.get("/api/links/{lid}/tracks/{tid}/cover", dependencies=auth)
    def links_cover(lid: int, tid: int, request: Request):
        return _relay(lid, f"/api/tracks/{tid}/cover", request, "cover")

    # ---- encrypted backup of playlists, play counts, history, queue ---------
    @app.post("/api/backup", dependencies=auth)
    def backup_export(body: BackupIn):
        from .backup import BackupError, build, encrypt
        try:
            blob = encrypt(build(db, roots, sync.device_name if sync else None), body.passphrase)
        except BackupError as e:
            raise HTTPException(422, str(e))
        name = time.strftime("notracktunes-%Y-%m-%d.nttbackup")
        return Response(blob, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/api/backup/restore", dependencies=auth)
    async def backup_restore(request: Request, apply: bool = False):
        from starlette.concurrency import run_in_threadpool
        from .backup import MAX_SIZE, BackupError, decrypt, restore
        passphrase = request.headers.get("x-backup-passphrase", "")
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_SIZE:
                raise HTTPException(413, "File too large to be a NoTrackTunes backup.")
            chunks.append(chunk)

        def work():
            data = decrypt(b"".join(chunks), passphrase)
            with state_guard():
                summary = restore(db, roots, data, apply=apply)
                for pid in summary.pop("changed_playlists"):
                    after_change("playlist", pid)
            return summary
        try:
            summary = await run_in_threadpool(work)
        except BackupError as e:
            raise HTTPException(422, str(e))
        return {**summary, "applied": apply}

    # ---- handoff position (resume on another browser / device) -------------
    @app.put("/api/queue/position", dependencies=auth)
    def set_position(body: PositionIn):
        val = json.dumps({"queue_index": body.queue_index, "position": body.position, "track_id": body.track_id,
                          "at": time.time(), "device": sync.device_name if sync else None})
        with state_guard():
            db.execute("INSERT INTO kv (key, value) VALUES ('queue_position', ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (val,))
            if sync:
                sync.export_position()
                sync.local_changed()
        return {"ok": True}

    # ---- live hub: remote control / transfer / multi-room ------------------
    def _ws_allowed(ws: WebSocket) -> bool:
        origin = ws.headers.get("origin")
        if origin is not None and origin.split("://", 1)[-1] != ws.headers.get("host", ""):
            return False  # cross-site WebSocket hijacking
        if config.api_token:
            return _owner(ws) or devices.verify(_bearer(ws.headers)) \
                or devices.verify_session(ws.cookies.get(SESSION_COOKIE))  # app: bearer; web: cookie
        return True

    @app.websocket("/api/live")
    async def live(ws: WebSocket, name: str = "Browser", kind: str = "browser"):
        if not _ws_allowed(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            await hub.handle_socket(ws, name, kind)
        except WebSocketDisconnect:
            pass

    if config.features.multiroom:
        hub.add_local_player(SnapcastPlayer(
            hub, get_queue=lambda: _get_queue()["tracks"], track_path=_track_path,
            host=config.snapcast_host, port=config.snapcast_port,
            on_finished=lambda t: record_play(PlayIn(track_id=t["id"]))))

    # ---- duplicates & trash (core; nothing is deleted without confirmation) --
    def _dd(fn, *a):
        try:
            return fn(*a)
        except DedupeError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/duplicates", dependencies=auth)
    def duplicates():
        return dedupe.groups()

    @app.post("/api/duplicates/ignore", dependencies=auth)
    def duplicates_ignore(body: IdsIn):
        _dd(dedupe.ignore, body.ids)
        return {"ok": True}

    @app.post("/api/trash", dependencies=auth)
    def trash_tracks(body: IdsIn):
        with state_guard():
            n = _dd(dedupe.trash, body.ids)
        return {"moved": n}

    @app.get("/api/trash", dependencies=auth)
    def trash_list():
        return dedupe.list_trash()

    @app.post("/api/trash/{trash_id}/restore", dependencies=auth)
    def trash_restore(trash_id: int):
        with state_guard():
            tid = _dd(dedupe.restore, trash_id)
            if sync:
                sync.materialize()  # restored file may be referenced by synced playlists
        return {"track_id": tid}

    @app.delete("/api/trash", dependencies=auth)
    def trash_empty():
        return {"deleted": dedupe.empty_trash()}

    # ---- downloads (only registered when the feature is enabled) -----------
    if downloads is not None:
        from .providers import ProviderError, SearchResult

        @app.get("/api/downloads/providers", dependencies=auth)
        def dl_providers():
            return [{"name": p.name, "label": p.label, "available": p.available(), "preview": hasattr(p, "preview")}
                    for p in downloads.providers.values()]

        @app.get("/api/downloads/formats", dependencies=auth)
        def dl_formats():
            from .convert import FORMATS
            return {"formats": FORMATS, "default": downloads.default_format}

        @app.get("/api/downloads/search", dependencies=auth)
        def dl_search(provider: str, q: str, limit: int = 20):
            try:
                return [r.to_dict() for r in downloads.search(provider, q[:500], limit)]
            except ProviderError as e:
                raise HTTPException(502, str(e))

        _preview_urls: dict[str, tuple[float, str, str]] = {}   # "provider:ref" -> (expires, url, mime)

        @app.get("/api/downloads/preview", dependencies=auth)
        def dl_preview(provider: str, ref: str, request: Request):
            """Listen to a search result before downloading: the engine streams it through (seeking works),
            so the browser never contacts the source and nothing is saved."""
            import re as _re
            import time as _time
            from starlette.responses import StreamingResponse
            from .net import NetError, open_url
            prov = downloads.providers.get(provider)
            if prov is None or not hasattr(prov, "preview"):
                raise HTTPException(404, "No preview for this source")
            if not _re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ref):
                raise HTTPException(422, "Invalid reference")
            key = f"{provider}:{ref}"
            hit = _preview_urls.get(key)
            if hit is None or hit[0] < _time.time():
                try:
                    url, mime = prov.preview(ref)
                except ProviderError as e:
                    raise HTTPException(502, str(e))
                if len(_preview_urls) > 200:
                    _preview_urls.clear()
                hit = _preview_urls[key] = (_time.time() + 20 * 60, url, mime)
            rng = request.headers.get("range") or "bytes=0-"
            m = _re.fullmatch(r"bytes=(\d+)-(\d*)", rng)
            # YouTube sometimes refuses open-ended or huge ranges: ask for at most 4 MB at a time (the
            # browser simply asks for the next part as it plays).
            a = int(m.group(1)) if m else 0
            b = min(int(m.group(2)), a + 4 * 1024**2 - 1) if m and m.group(2) else a + 4 * 1024**2 - 1
            hdrs = {"Range": f"bytes={a}-{b}"}
            resp = None
            for attempt in range(2):
                _, url, mime = hit
                try:
                    resp = open_url(url, service="YouTube", headers=hdrs, timeout=20)
                    break
                except NetError as e:
                    _preview_urls.pop(key, None)
                    if attempt:
                        raise HTTPException(502, str(e))
                    try:   # the address may have expired or been refused: get a fresh one
                        url, mime = prov.preview(ref)
                    except ProviderError as e2:
                        raise HTTPException(502, str(e2))
                    hit = _preview_urls[key] = (_time.time() + 20 * 60, url, mime)
            out = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
            for h in ("Content-Length", "Content-Range"):
                if resp.headers.get(h):
                    out[h] = resp.headers[h]

            def body():
                with resp:
                    while chunk := resp.read(64 * 1024):
                        yield chunk
            return StreamingResponse(body(), status_code=resp.status, media_type=mime, headers=out)

        @app.get("/api/downloads", dependencies=auth)
        def dl_list():
            return downloads.list()

        @app.post("/api/downloads", dependencies=auth, status_code=202)
        def dl_submit(body: DownloadIn):
            from .downloads import DuplicateDownload
            data = body.model_dump()
            force, fmt = data.pop("force"), data.pop("format")
            try:
                return downloads.submit(SearchResult(**data), force=force, fmt=fmt)
            except DuplicateDownload as e:
                raise HTTPException(409, str(e))
            except ProviderError as e:
                raise HTTPException(422, str(e))

        @app.delete("/api/downloads/{job_id}", dependencies=auth)
        def dl_cancel(job_id: int):
            if not downloads.cancel(job_id):
                raise HTTPException(409, "Only queued jobs can be cancelled")
            return downloads.get(job_id)

        @app.post("/api/downloads/clear", dependencies=auth)
        def dl_clear():
            return {"removed": downloads.clear_finished()}

    # ---- tagging (only registered when the feature is enabled) -------------
    if tagging is not None:
        from .tagging import ConflictError, TaggingError

        def _tag_call(fn, *a, **kw):
            try:
                return fn(*a, **kw)
            except LookupError as e:
                raise HTTPException(404, str(e))
            except ConflictError as e:
                raise HTTPException(409, str(e))
            except TaggingError as e:
                raise HTTPException(422, str(e))

        @app.get("/api/tagging/tracks/{track_id}", dependencies=auth)
        def tag_current(track_id: int):
            return _tag_call(tagging.current, track_id)

        @app.post("/api/tagging/tracks/{track_id}/lookup", dependencies=auth)
        def tag_lookup(track_id: int, body: TagLookupIn):
            return _tag_call(tagging.lookup, track_id, body.title, body.artist, body.album)

        @app.post("/api/tagging/tracks/{track_id}/apply", dependencies=auth)
        def tag_apply(track_id: int, body: TagApplyIn):
            return _tag_call(tagging.apply, track_id, body.values, body.source)

        @app.get("/api/tagging/history", dependencies=auth)
        def tag_history(track_id: int | None = None):
            return tagging.history(track_id)

        @app.post("/api/tagging/history/clear", dependencies=auth)
        def tag_history_clear(body: ClearHistoryIn | None = None):
            return {"removed": tagging.clear_history(bool(body and body.batches_only))}

        @app.post("/api/tagging/history/{history_id}/revert", dependencies=auth)
        def tag_revert(history_id: int, body: RevertIn):
            return _tag_call(tagging.revert, history_id, body.force)

    # ---- ListenBrainz (each part only registered when its own toggle is on) --
    def _full_track(track_id: int) -> dict:
        rows = db.execute(f"SELECT {TRACK_COLUMNS}, mb_recording_id FROM tracks WHERE id = ?", (track_id,))
        if not rows:
            raise HTTPException(404, "Track not found")
        return dict(rows[0])

    if scrobbler is not None:
        @app.post("/api/listens", dependencies=auth)
        def listen(body: ListenIn):
            return {"accepted": scrobbler.record(_full_track(body.track_id), body.played_seconds, body.started_at)}

        @app.post("/api/listens/now-playing", dependencies=auth)
        def now_playing(body: NowPlayingIn):
            scrobbler.now_playing(_full_track(body.track_id))
            return {"ok": True}

        @app.get("/api/listens/status", dependencies=auth)
        def scrobble_status():
            return scrobbler.status()

    if recommender is not None:
        from .listenbrainz import ListenBrainzError

        @app.get("/api/recommendations/playlists", dependencies=auth)
        def rec_playlists():
            try:
                return {"user": recommender.user, "playlists": recommender.playlists()}
            except ListenBrainzError as e:
                raise HTTPException(502, str(e))

        @app.get("/api/recommendations/playlists/{mbid}", dependencies=auth)
        def rec_playlist(mbid: str):
            try:
                return recommender.playlist(mbid)
            except ListenBrainzError as e:
                raise HTTPException(502 if "Invalid playlist" not in str(e) else 422, str(e))

    # ---- sync (only registered when the feature is enabled) ---------------
    if sync is not None:
        @app.get("/api/sync/status", dependencies=auth)
        def sync_status():
            return {**sync.status(),
                    "syncthing": sync.syncthing.overview(roots, sync.sync_dir) if sync.syncthing else None}

        @app.post("/api/sync/now", dependencies=auth)
        def sync_now():
            merged = sync.tick()
            if sync.syncthing and sync.syncthing.configured:
                from .sync import SyncError
                for p in dict.fromkeys([*roots, sync.sync_dir]):
                    try:
                        f = sync.syncthing.folder_for(p)
                        if f:
                            sync.syncthing.rescan(f["id"])
                    except SyncError:
                        pass
            return {"merged": merged}

    # ---- web UI -------------------------------------------------------------
    web_dir = Path(str(files("notracktunes") / "web"))

    # ---- ratings & favourites ----------------------------------------------
    def _rate(ids: list[int], rating: int | None, loved: bool | None) -> int:
        sets, params = ["rated_at = ?"], [time.time()]
        if rating is not None:
            sets.append("rating = ?"); params.append(rating)
        if loved is not None:
            sets.append("loved = ?"); params.append(int(loved))
        if len(sets) == 1:
            raise HTTPException(422, "Nothing to change")
        with state_guard():
            with db.transaction() as conn:
                n = conn.executemany(f"UPDATE tracks SET {', '.join(sets)} WHERE id = ?",
                                     [(*params, i) for i in ids]).rowcount
            if sync:
                sync.export_ratings(ids)
                sync.local_changed()
            else:
                after_change("ratings")
        return n

    @app.put("/api/tracks/{track_id}/rating", dependencies=auth)
    def rate_track(track_id: int, body: RatingIn):
        if not _rate([track_id], body.rating, body.loved):
            raise HTTPException(404, "Track not found")
        return dict(db.execute("SELECT id, rating, loved FROM tracks WHERE id = ?", (track_id,))[0])

    @app.put("/api/tracks/{track_id}/trim", dependencies=auth)
    def trim_track(track_id: int, body: TrimIn):
        """Play only part of a song (skip an intro / a long silence). Stored in the library, the file stays as it is."""
        start = body.start_time or None
        stop = body.stop_time
        if start is not None and stop is not None and stop <= start:
            raise HTTPException(422, "The stop time must be after the start time")
        if not db.execute("SELECT 1 FROM tracks WHERE id = ?", (track_id,)):
            raise HTTPException(404, "Track not found")
        db.execute("UPDATE tracks SET start_time = ?, stop_time = ? WHERE id = ?", (start, stop, track_id))
        return {"id": track_id, "start_time": start, "stop_time": stop}

    @app.post("/api/tracks/{track_id}/reveal", dependencies=auth)
    def reveal_track(track_id: int, request: Request):
        """Show the file in Finder / Explorer / the file manager. Only for requests from this computer."""
        if not _from_this_computer(request):
            raise HTTPException(403, "Only possible on the computer the library is on")
        import subprocess
        import sys as _sys
        path = _track_path(track_id)
        if _sys.platform == "darwin":
            cmd = ["open", "-R", str(path)]
        elif _sys.platform == "win32":
            cmd = ["explorer", "/select," + str(path)]
        else:
            cmd = ["xdg-open", str(path.parent)]
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            raise HTTPException(500, f"Could not open the file manager: {e}")
        return {"ok": True}

    @app.post("/api/ratings", dependencies=auth)
    def rate_tracks(body: RatingsIn):
        return {"changed": _rate(body.track_ids, body.rating, body.loved)}

    @app.get("/api/favourites", dependencies=auth)
    def favourites(limit: int = 2000):
        return [dict(r) for r in db.execute(
            f"SELECT {TRACK_COLUMNS} FROM tracks WHERE loved = 1 ORDER BY rated_at DESC LIMIT ?", (max(1, min(limit, 5000)),))]

    # ---- offline radio ------------------------------------------------------
    @app.get("/api/radio", dependencies=auth)
    def radio(track_id: int | None = None, artist: str | None = None, genre: str | None = None,
              limit: int = 50, exclude: str | None = None):
        from .radio import mix
        ex = [int(x) for x in (exclude or "").split(",") if x.strip().isdigit()][:2000]
        return mix(db, track_id=track_id, artist=artist, genre=genre, limit=max(1, min(limit, 200)), exclude=ex)

    # ---- resume position (audiobooks, long mixes) and chapters ---------------
    @app.get("/api/tracks/{track_id}/resume", dependencies=auth)
    def get_resume(track_id: int):
        rows = db.execute("SELECT position, at FROM resume WHERE track_id = ?", (track_id,))
        return dict(rows[0]) if rows else {"position": 0, "at": None}

    @app.put("/api/tracks/{track_id}/resume", dependencies=auth)
    def set_resume(track_id: int, body: ResumeIn):
        rows = db.execute("SELECT duration FROM tracks WHERE id = ?", (track_id,))
        if not rows:
            raise HTTPException(404, "Track not found")
        dur = rows[0]["duration"] or 0
        if body.position < 15 or (dur and body.position > dur - 20):
            db.execute("DELETE FROM resume WHERE track_id = ?", (track_id,))  # finished or barely started
        else:
            db.execute("INSERT INTO resume (track_id, position, at) VALUES (?, ?, ?) ON CONFLICT(track_id) "
                       "DO UPDATE SET position = excluded.position, at = excluded.at", (track_id, body.position, time.time()))
        return {"ok": True}

    @app.get("/api/resume", dependencies=auth)
    def list_resume():
        return [dict(r) for r in db.execute(
            f"SELECT {', '.join('t.' + c.strip() for c in TRACK_COLUMNS.split(','))}, r.position, r.at AS resumed_at "
            "FROM resume r JOIN tracks t ON t.id = r.track_id ORDER BY r.at DESC LIMIT 50")]

    @app.get("/api/tracks/{track_id}/chapters", dependencies=auth)
    def chapters(track_id: int):
        from .chapters import read_chapters
        return read_chapters(_track_path(track_id))

    # ---- library health: unreadable files, spelling fixes, covers, renames --
    @app.get("/api/library/broken", dependencies=auth)
    def broken_files():
        rows = db.execute("SELECT value FROM kv WHERE key = 'scan_errors'")
        return json.loads(rows[0]["value"]) if rows else []

    from .bulk import BulkError, Renamer
    renamer = Renamer(db, roots)

    def _bulk(fn, *a):
        try:
            return fn(*a)
        except BulkError as e:
            raise HTTPException(422, str(e))
        except LookupError as e:
            raise HTTPException(404, str(e))

    @app.post("/api/library/rename/preview", dependencies=auth)
    def rename_preview(body: RenameIn):
        plan = _bulk(renamer.plan, body.track_ids, body.pattern)
        return {"items": plan[:500], "total": len(plan), "ok": sum(1 for i in plan if i["status"] == "ok")}

    @app.post("/api/library/rename", dependencies=auth)
    def rename_apply(body: RenameIn):
        with state_guard():
            r = _bulk(renamer.apply, body.track_ids, body.pattern)
        if sync:
            sync.materialize()
        return r

    @app.get("/api/library/renames", dependencies=auth)
    def rename_batches():
        return renamer.batches()

    @app.post("/api/library/renames/clear", dependencies=auth)
    def rename_clear():
        return {"removed": renamer.clear()}

    @app.post("/api/library/renames/{batch}/undo", dependencies=auth)
    def rename_undo(batch: str):
        with state_guard():
            return _bulk(renamer.undo, batch)

    if tagging is not None:
        @app.post("/api/tagging/bulk", dependencies=auth)
        def tag_bulk(body: BulkTagIn):
            return _tag_call(tagging.apply_bulk, body.track_ids, body.values)

        @app.get("/api/tagging/batches", dependencies=auth)
        def tag_batches():
            return tagging.batches()

        @app.post("/api/tagging/batches/{batch}/revert", dependencies=auth)
        def tag_batch_revert(batch: str, body: RevertIn):
            return _tag_call(tagging.revert_batch, batch, body.force)

        @app.post("/api/library/fix/spelling", dependencies=auth)
        def fix_spelling(body: SpellingIn):
            """One spelling for an artist: rewrites artist (and album artist) on the songs using the others."""
            names = [n for n in body.names if n != body.use]
            if not names:
                return {"changed": 0}
            q = ",".join("?" * len(names))
            res = {"changed": 0, "batches": [], "failed": 0}
            for field, col in (("artist", "artist"), ("albumartist", "albumartist")):
                ids = [r["id"] for r in db.execute(f"SELECT id FROM tracks WHERE {col} IN ({q})", tuple(names))]
                if ids:
                    r = _tag_call(tagging.apply_bulk, ids, {field: body.use})
                    res["changed"] += r["changed"]; res["failed"] += r["failed"]
                    if r["batch"]:
                        res["batches"].append(r["batch"])
            return res

    if config.features.covers_online:
        from .bulk import CoverFinder
        from .tagging import MusicBrainzClient
        covers = CoverFinder(db, tagging.client if tagging is not None else (mb_client or MusicBrainzClient()))

        missing_cache = {"at": 0.0, "n": 0}

        @app.get("/api/library/covers", dependencies=auth)
        def covers_status():
            # Counting reads every album's files: not on every poll (that slowed down playback).
            if not covers.status.get("running") and time.time() - missing_cache["at"] > 120:
                missing_cache.update(at=time.time(), n=len(covers.missing()))
            return {**covers.status, "missing": missing_cache["n"]}

        @app.post("/api/library/covers/find", dependencies=auth)
        def covers_find(body: CoversIn):
            return covers.start(body.albums)

    else:
        covers = None

    # ---- library cleanup (local only: junk, duplicates, playlists, tags, folders) ----
    from .cleanup import Cleanup

    def _save_imported(name: str, ids: list[int], missing: list[dict], existing: int | None) -> int:
        if existing is not None and db.execute("SELECT 1 FROM playlists WHERE id = ?", (existing,)):
            pid = existing
            current = [t["id"] for t in get_playlist(pid)["tracks"]]
            set_playlist_tracks(pid, TrackIds(track_ids=current + [i for i in ids if i not in set(current)]))
        else:
            pid = create_playlist(PlaylistIn(name=name[:200]))["id"]
            set_playlist_tracks(pid, TrackIds(track_ids=ids))
        with db.transaction() as conn:
            conn.executemany("INSERT INTO playlist_missing (playlist_id, after_track, artist, title, album, duration) "
                             "VALUES (?, ?, ?, ?, ?, ?)",
                             [(pid, m.get("after_track"), m.get("artist"), m["title"], m.get("album"), m.get("duration"))
                              for m in missing[:5000] if m.get("title")])
        return pid

    def _playlists_changed(pids: list[int]) -> None:
        for pid in pids:
            after_change("playlist", pid)

    from .tagging import TaggingService
    cleanup = Cleanup(db, roots, dedupe, renamer,
                      tagging=tagging or TaggingService(db, roots, mb_client),   # local tag writes only
                      covers=covers, save_playlist=_save_imported, playlists_changed=_playlists_changed)

    @app.get("/api/library/cleanup", dependencies=auth)
    def cleanup_status():
        return cleanup.public_status()

    @app.post("/api/library/cleanup/scan", dependencies=auth)
    def cleanup_scan(body: CleanupScanIn):
        from .bulk import render
        try:
            render(body.pattern or "{albumartist}/{album}/{track:02} {title}", {})
        except BulkError as e:
            raise HTTPException(422, str(e))
        return cleanup.start_scan(body.pattern)

    @app.post("/api/library/cleanup/apply", dependencies=auth)
    def cleanup_apply(body: CleanupApplyIn):
        try:
            with state_guard():
                return cleanup.start_apply(body.model_dump())
        except ValueError as e:
            raise HTTPException(409, str(e))

    # ---- podcasts (feature `podcasts`) ---------------------------------------
    podcasts = None
    if config.features.podcasts:
        from .podcasts import PodcastError, Podcasts
        podcasts = Podcasts(db, config.data_dir)

        def _pc(fn, *a):
            try:
                return fn(*a)
            except PodcastError as e:
                raise HTTPException(422, str(e))
            except LookupError as e:
                raise HTTPException(404, str(e))

        @app.get("/api/podcasts", dependencies=auth)
        def podcast_list():
            return podcasts.list()

        @app.post("/api/podcasts", dependencies=auth)
        def podcast_add(body: PodcastIn):
            if body.opml:
                return _pc(podcasts.import_opml, body.opml.encode("utf-8", "replace"))
            if not body.url:
                raise HTTPException(422, "Paste the podcast's feed (RSS) link")
            return _pc(podcasts.subscribe, body.url)

        @app.delete("/api/podcasts/{pid}", dependencies=auth)
        def podcast_remove(pid: int):
            podcasts.unsubscribe(pid)
            return {"ok": True}

        @app.post("/api/podcasts/{pid}/refresh", dependencies=auth)
        def podcast_refresh(pid: int):
            return _pc(podcasts.refresh, pid)

        @app.put("/api/podcasts/{pid}/auto", dependencies=auth)
        def podcast_auto(pid: int, body: PodcastAutoIn):
            podcasts.set_auto(pid, body.auto_download)
            return {"ok": True}

        @app.get("/api/podcasts/episodes", dependencies=auth)
        def podcast_episodes(podcast_id: int | None = None, only: str | None = None, limit: int = 100, offset: int = 0):
            return podcasts.episodes(podcast_id, limit, offset, only)

        @app.post("/api/podcasts/episodes/{eid}/download", dependencies=auth)
        def episode_download(eid: int):
            return _pc(podcasts.download, eid)

        @app.delete("/api/podcasts/episodes/{eid}/file", dependencies=auth)
        def episode_delete(eid: int):
            _pc(podcasts.delete_file, eid)
            return {"ok": True}

        @app.put("/api/podcasts/episodes/{eid}/position", dependencies=auth)
        def episode_position(eid: int, body: EpisodePosIn):
            _pc(podcasts.set_position, eid, body.position, body.played)
            return {"ok": True}

        @app.get("/api/podcasts/episodes/{eid}/stream", dependencies=auth)
        def episode_stream(eid: int):
            path = _pc(podcasts.file, eid)
            if path is None:
                raise HTTPException(404, "Episode not downloaded yet")
            return FileResponse(path, media_type=MIME.get(path.suffix.lower().lstrip("."), "application/octet-stream"),
                                headers={"Cache-Control": "private, max-age=3600"})

    # ---- Sonos (feature `sonos`) ---------------------------------------------
    sonos = None
    if config.features.sonos:
        from .sonos import SonosError, SonosManager, StreamServer
        secret_row = db.execute("SELECT value FROM kv WHERE key = 'sonos_secret'")
        if secret_row:
            secret = bytes.fromhex(secret_row[0]["value"])
        else:
            import secrets as _secrets
            secret = _secrets.token_bytes(32)
            db.execute("INSERT INTO kv (key, value) VALUES ('sonos_secret', ?)", (secret.hex(),))
        sonos_stream = StreamServer(_track_path, port=config.sonos_port, secret=secret,
                                    cache_dir=config.data_dir / "transcoded")
        sonos = SonosManager(hub, get_queue=lambda: _get_queue()["tracks"], track_path=_track_path,
                             stream=sonos_stream, on_finished=lambda t: record_play(PlayIn(track_id=t["id"])))

        @app.get("/api/sonos", dependencies=auth)
        def sonos_status():
            return {"speakers": [{"id": p.id, "name": p.name, "ip": p.ip, "error": p.error} for p in sonos.players.values()],
                    "error": sonos.last_error, "last_scan": sonos.last_scan, "stream_port": config.sonos_port}

        @app.post("/api/sonos/scan", dependencies=auth)
        async def sonos_scan():
            return {"speakers": await asyncio.to_thread(sonos.scan), "error": sonos.last_error}

    # ---- watch folders ---------------------------------------------------------
    watcher = None
    if config.features.watch_folders and roots:
        from .watch import Watcher

        def _on_disk_change():
            if _rescan() is not None:
                hub.library_changed()
        watcher = Watcher(roots, _on_disk_change)

    background = [x for x in (podcasts, watcher) if x is not None]
    app.state.background = background
    app.state.podcasts = podcasts
    app.state.sonos = sonos

    def _start_background():
        for x in background:
            x.start()
        if sonos is not None:
            try:
                sonos_stream.start()
                sonos.start()
            except SonosError as e:
                sonos.last_error = str(e)

    def _stop_background():
        for x in background:
            x.stop()
        if sonos is not None:
            sonos.stop()
            sonos_stream.stop()

    app.state.start_background = _start_background
    # the web UI last: it catches every path not handled above
    app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    app.state.stop_background = _stop_background

    return app
