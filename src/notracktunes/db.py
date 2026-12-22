"""SQLite index. This is a *cache* of what's on disk plus app state (playlists,
queue). Audio files and their tags remain the source of truth; deleting this
database never loses music or metadata."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tracks (
    id          INTEGER PRIMARY KEY,
    path        TEXT NOT NULL UNIQUE,
    mtime_ns    INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    title       TEXT,
    artist      TEXT,
    album       TEXT,
    albumartist TEXT,
    genre       TEXT,
    year        INTEGER,
    track_no    INTEGER,
    disc_no     INTEGER,
    duration    REAL,
    format      TEXT,
    mb_recording_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_tracks_artist ON tracks(artist);
CREATE INDEX IF NOT EXISTS idx_tracks_album  ON tracks(album);

CREATE TABLE IF NOT EXISTS playlists (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    track_id    INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    PRIMARY KEY (playlist_id, position)
);

CREATE TABLE IF NOT EXISTS queue (
    position INTEGER PRIMARY KEY,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


class Database:
    """Thin thread-safe wrapper around one SQLite connection."""

    def __init__(self, path: Path | str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()

    def _migrate(self) -> None:
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(tracks)")}
        if "mb_recording_id" not in cols:
            self._conn.execute("ALTER TABLE tracks ADD COLUMN mb_recording_id TEXT")
            self._conn.execute("UPDATE tracks SET mtime_ns = 0")  # force re-read on next scan
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_mbid ON tracks(mb_recording_id)")
        if "rg_track_gain" not in cols:
            for c in ("rg_track_gain", "rg_album_gain", "rg_track_peak", "rg_album_peak"):
                self._conn.execute(f"ALTER TABLE tracks ADD COLUMN {c} REAL")
            self._conn.execute("UPDATE tracks SET mtime_ns = 0")  # re-read tags on next scan
        if "added" not in cols:  # when a song first appeared in the library (for smart playlists)
            self._conn.execute("ALTER TABLE tracks ADD COLUMN added REAL")
            self._conn.execute("UPDATE tracks SET added = unixepoch('subsec')")
        # Songs of an imported playlist that weren't in the library (yet); re-matched later.
        self._conn.execute("CREATE TABLE IF NOT EXISTS playlist_missing ("
                           "id INTEGER PRIMARY KEY, playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE, "
                           "after_track INTEGER, artist TEXT, title TEXT NOT NULL, album TEXT, duration REAL)")
        self._conn.execute("CREATE TABLE IF NOT EXISTS smart_playlists ("
                           "id INTEGER PRIMARY KEY, name TEXT NOT NULL, rules TEXT NOT NULL)")
        if "plays" not in cols:
            self._conn.execute("ALTER TABLE tracks ADD COLUMN plays INTEGER NOT NULL DEFAULT 0")
        # Play history (when each song was played). Local only; used for backups and smart playlists.
        self._conn.execute("CREATE TABLE IF NOT EXISTS play_history ("
                           "track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE, at REAL NOT NULL)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_history_at ON play_history(at)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_history_track ON play_history(track_id)")
        pl_cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(playlists)")}
        if "uuid" not in pl_cols:
            self._conn.execute("ALTER TABLE playlists ADD COLUMN uuid TEXT")
        for row in self._conn.execute("SELECT id FROM playlists WHERE uuid IS NULL").fetchall():
            self._conn.execute("UPDATE playlists SET uuid = ? WHERE id = ?", (str(uuid.uuid4()), row["id"]))
        self._conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_playlists_uuid ON playlists(uuid)")
        # Ratings (1-5 stars, 0 = none) and favourites; kept when a file is re-read (upsert keeps them).
        for col, decl in (("rating", "INTEGER NOT NULL DEFAULT 0"), ("loved", "INTEGER NOT NULL DEFAULT 0"),
                          ("rated_at", "REAL")):
            if col not in cols:
                self._conn.execute(f"ALTER TABLE tracks ADD COLUMN {col} {decl}")
        # Start/stop time (like iTunes "Options"): playback skips the part before/after; the file is not changed.
        for col in ("start_time", "stop_time"):
            if col not in cols:
                self._conn.execute(f"ALTER TABLE tracks ADD COLUMN {col} REAL")
        # Remembered position for long tracks (audiobooks, mixes, podcasts in the library).
        self._conn.execute("CREATE TABLE IF NOT EXISTS resume ("
                           "track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE, "
                           "position REAL NOT NULL, at REAL NOT NULL)")
        # Podcasts (feature `podcasts`): subscriptions and episodes, outside the music library.
        self._conn.execute("CREATE TABLE IF NOT EXISTS podcasts (id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, "
                           "title TEXT, author TEXT, image_url TEXT, description TEXT, auto_download INTEGER NOT NULL DEFAULT 0, "
                           "last_checked REAL, error TEXT)")
        self._conn.execute("CREATE TABLE IF NOT EXISTS episodes (id INTEGER PRIMARY KEY, "
                           "podcast_id INTEGER NOT NULL REFERENCES podcasts(id) ON DELETE CASCADE, guid TEXT NOT NULL, "
                           "title TEXT, published REAL, duration REAL, audio_url TEXT NOT NULL, mime TEXT, description TEXT, "
                           "file TEXT, position REAL NOT NULL DEFAULT 0, played INTEGER NOT NULL DEFAULT 0, "
                           "status TEXT, UNIQUE(podcast_id, guid))")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_episodes_pub ON episodes(published)")
        # Bulk edits: tag changes made together can be undone together; file renames are logged for undo.
        self._conn.execute("CREATE TABLE IF NOT EXISTS renames (id INTEGER PRIMARY KEY, batch TEXT NOT NULL, "
                           "old_path TEXT NOT NULL, new_path TEXT NOT NULL, at REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0)")
        self._conn.commit()

    def execute(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute(sql, params)
            rows = cur.fetchall()
            self._conn.commit()
            return rows

    def transaction(self):
        return _Tx(self)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class _Tx:
    def __init__(self, db: Database):
        self.db = db

    def __enter__(self) -> sqlite3.Connection:
        self.db._lock.acquire()
        return self.db._conn

    def __exit__(self, exc_type, *_):
        try:
            if exc_type is None:
                self.db._conn.commit()
            else:
                self.db._conn.rollback()
        finally:
            self.db._lock.release()
