"""Download job manager (optional subsystem; only constructed when features.downloads is on).

Flow per job: provider downloads into a private staging dir -> every file is
validated as untrusted input -> accepted files are moved into the library
(next to manually added music; no "managed" area) -> indexed immediately.
"""

from __future__ import annotations

import json
import logging
import queue
import shutil
import tempfile
import threading
import time
from pathlib import Path

import mutagen

from .convert import FORMATS, convert
from .db import Database
from .matching import first_artist, guess_artist_title, norm
from .providers import DownloadProvider, ProviderError, SearchResult
from .scanner import AUDIO_EXTENSIONS, index_file
from .transcode import TranscodeError

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS download_jobs (
    id         INTEGER PRIMARY KEY,
    provider   TEXT NOT NULL,
    ref        TEXT NOT NULL,
    result     TEXT NOT NULL,
    status     TEXT NOT NULL,      -- queued | running | done | failed | cancelled
    error      TEXT,
    track_ids  TEXT,
    format     TEXT,               -- see convert.FORMATS
    note       TEXT,               -- e.g. what automatic tagging did
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""
ACTIVE = ("queued", "running")
MAX_FILE_BYTES = 2 * 1024**3


class DuplicateDownload(ProviderError):
    """Raised when a download looks redundant; can be overridden with force=True."""


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise ProviderError(f"Too many files named {path.name}")


def validate_staged_file(path: Path, staging: Path) -> bool:
    """True if a staged file is safe to move into the library."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        if not path.resolve().is_relative_to(staging.resolve()):
            return False
        if path.suffix.lower() not in AUDIO_EXTENSIONS:
            return False
        if path.stat().st_size > MAX_FILE_BYTES:
            return False
        return mutagen.File(path) is not None  # must parse as real audio
    except Exception:
        return False


class DownloadManager:
    def __init__(self, db: Database, providers: dict[str, DownloadProvider], staging_root: Path, dest: Path,
                 claims=None, default_format: str = "original", tagger=None):
        self.db = db
        self.claims = claims  # optional cross-device registry (sync); see sync.StateSync
        self.providers = providers
        self.default_format = default_format
        self.tagger = tagger  # optional autotag.AutoTagger
        self.staging_root = staging_root
        self.dest = dest
        self._queue: queue.Queue[int | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        with db.transaction() as conn:
            conn.executescript(SCHEMA)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(download_jobs)")}
            for col in ("format", "note"):
                if col not in cols:
                    conn.execute(f"ALTER TABLE download_jobs ADD COLUMN {col} TEXT")
            # Jobs interrupted by a restart go back to the queue, unless the songs were already in the
            # library (stopped while looking up tags): don't download those twice.
            conn.execute("UPDATE download_jobs SET status = 'done' WHERE status = 'running' AND track_ids IS NOT NULL")
            conn.execute("UPDATE download_jobs SET status = 'queued' WHERE status = 'running'")

    # ---- lifecycle ----
    def start(self) -> None:
        if self._thread:
            return
        self.staging_root.mkdir(parents=True, exist_ok=True)
        for row in self.db.execute("SELECT id FROM download_jobs WHERE status = 'queued' ORDER BY id"):
            self._queue.put(row["id"])
        self._thread = threading.Thread(target=self._worker, name="downloads", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread:
            self._queue.put(None)
            self._thread.join(timeout=5)
            self._thread = None

    # ---- API ----
    def search(self, provider: str, query: str, limit: int = 20) -> list[SearchResult]:
        return self._provider(provider).search(query, limit)

    def duplicate_reason(self, result: SearchResult) -> str | None:
        done = self.db.execute("SELECT id FROM download_jobs WHERE provider = ? AND ref = ? AND status = 'done'",
                               (result.provider, result.ref))
        if done:
            return "You already downloaded this on this device."
        if self.claims is not None:
            other = self.claims.download_claimed_elsewhere(result.provider, result.ref)
            if other:
                return other
        artist, title = guess_artist_title(result.title, result.artist)
        nt, na = norm(title), first_artist(artist)
        if nt and na:
            for row in self.db.execute("SELECT title, artist FROM tracks WHERE title IS NOT NULL AND artist IS NOT NULL"):
                if norm(row["title"]) == nt and first_artist(row["artist"]) == na:
                    return f"Looks like you already have “{row['title']}” by {row['artist']}."
        return None

    def submit(self, result: SearchResult, force: bool = False, fmt: str | None = None) -> dict:
        fmt = fmt or self.default_format
        if fmt not in FORMATS:
            raise ProviderError(f"Unknown format: {fmt}")
        self._provider(result.provider)
        existing = self.db.execute(
            f"SELECT id FROM download_jobs WHERE provider = ? AND ref = ? AND status IN {ACTIVE}",
            (result.provider, result.ref))
        if existing:
            return self.get(existing[0]["id"])
        if not force:
            reason = self.duplicate_reason(result)
            if reason:
                raise DuplicateDownload(reason)
        if self.claims is not None:
            self.claims.claim_download(result.provider, result.ref, result.title, "queued")
        now = time.time()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO download_jobs (provider, ref, result, format, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'queued', ?, ?)",
                (result.provider, result.ref, json.dumps(result.to_dict()), fmt, now, now))
        self._queue.put(cur.lastrowid)
        return self.get(cur.lastrowid)

    def list(self, limit: int = 200) -> list[dict]:
        rows = self.db.execute("SELECT * FROM download_jobs ORDER BY id DESC LIMIT ?", (limit,))
        return [self._row(r) for r in rows]

    def get(self, job_id: int) -> dict | None:
        rows = self.db.execute("SELECT * FROM download_jobs WHERE id = ?", (job_id,))
        return self._row(rows[0]) if rows else None

    def cancel(self, job_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("UPDATE download_jobs SET status = 'cancelled', updated_at = ? "
                               "WHERE id = ? AND status = 'queued'", (time.time(), job_id))
        return cur.rowcount > 0

    def clear_finished(self) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM download_jobs WHERE status NOT IN ('queued', 'running')")
        return cur.rowcount

    # ---- internals ----
    def _provider(self, name: str) -> DownloadProvider:
        p = self.providers.get(name)
        if p is None:
            raise ProviderError(f"Unknown provider: {name}")
        return p

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        d["result"] = json.loads(d["result"])
        d["track_ids"] = json.loads(d["track_ids"]) if d["track_ids"] else []
        return d

    def _set(self, job_id: int, **fields) -> None:
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE download_jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))

    def _worker(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                return
            job = self.get(job_id)
            if not job or job["status"] != "queued":
                continue
            self._set(job_id, status="running", error=None)
            try:
                track_ids = self.run_job(job)
                self._set(job_id, status="done", track_ids=json.dumps(track_ids))
                if self.claims is not None:
                    self.claims.claim_download(job["provider"], job["ref"], job["result"]["title"], "done")
            except ProviderError as e:
                self._set(job_id, status="failed", error=str(e)[:500])
                if self.claims is not None:
                    self.claims.release_download(job["provider"], job["ref"])
            except Exception as e:  # never kill the worker
                log.exception("Download job %s crashed", job_id)
                self._set(job_id, status="failed", error=f"Internal error: {type(e).__name__}")

    def run_job(self, job: dict) -> list[int]:
        result = SearchResult(**job["result"])
        provider = self._provider(result.provider)
        fmt = job.get("format") or "original"
        staging = Path(tempfile.mkdtemp(prefix=f"job{job['id']}-", dir=self.staging_root))
        try:
            provider.download(result, staging, fmt)
            # Don't trust the provider's list of files: inspect what's actually on disk.
            staged = [p for p in staging.rglob("*") if p.is_file() or p.is_symlink()]
            accepted = [p for p in staged if validate_staged_file(p, staging)]
            if not accepted:
                raise ProviderError("Download produced no playable audio file")
            try:
                accepted = [convert(p, fmt) for p in accepted]
            except TranscodeError as e:
                raise ProviderError(str(e)) from e
            if not all(validate_staged_file(p, staging) for p in accepted):
                raise ProviderError("Conversion produced no playable audio file")
            track_ids = []
            for src in accepted:
                rel = src.relative_to(staging)
                target = _unique_path(self.dest / rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(target))
                track_ids.append(index_file(self.db, target))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self._set(job["id"], track_ids=json.dumps(track_ids))
        if self.tagger is not None:
            # Several files = an album or a pack: the result's title fits only a single one.
            notes = [self.tagger.run(tid, result.title if len(track_ids) == 1 else "", result.artist)
                     for tid in track_ids]
            self._set(job["id"], note=notes[0] if len(notes) == 1 else None)
        return track_ids
