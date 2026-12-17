"""Encrypted backup of what you can't get back by rescanning: playlists, play counts, play history, queue.

File format (".nttbackup"):  b"NTTB1" | salt (16) | nonce (12) | AES-256-GCM(gzip(JSON))
The key comes from your passphrase via scrypt (n=2^17, r=8, p=1). The header is authenticated, so any
change to the file — or a wrong passphrase — is detected. Standard primitives from `cryptography`;
nothing home-made.

Songs are referenced by their path inside the music folder plus artist/title/album/duration and the
MusicBrainz id, so a restore also works on another computer or after moving files around.
"""

from __future__ import annotations

import gzip
import json
import os
import time
from pathlib import Path

from .db import Database
from .matching import norm

MAGIC = b"NTTB1"
_SALT, _NONCE = 16, 12
MAX_SIZE = 64 * 1024 * 1024
MIN_PASSPHRASE = 8


class BackupError(Exception):
    pass


def _key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(passphrase.encode())


def encrypt(data: dict, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if len(passphrase) < MIN_PASSPHRASE:
        raise BackupError(f"Use a passphrase of at least {MIN_PASSPHRASE} characters.")
    salt, nonce = os.urandom(_SALT), os.urandom(_NONCE)
    header = MAGIC + salt + nonce
    plain = gzip.compress(json.dumps(data, separators=(",", ":")).encode())
    return header + AESGCM(_key(passphrase, salt)).encrypt(nonce, plain, header)


def decrypt(blob: bytes, passphrase: str) -> dict:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if len(blob) > MAX_SIZE:
        raise BackupError("File too large to be a NoTrackTunes backup.")
    hl = len(MAGIC) + _SALT + _NONCE
    if len(blob) < hl + 16 or not blob.startswith(MAGIC):
        raise BackupError("Not a NoTrackTunes backup file.")
    header = blob[:hl]
    salt, nonce = header[len(MAGIC):len(MAGIC) + _SALT], header[len(MAGIC) + _SALT:]
    try:
        plain = AESGCM(_key(passphrase, salt)).decrypt(nonce, blob[hl:], header)
    except InvalidTag:
        raise BackupError("Wrong passphrase, or the file is damaged.") from None
    try:
        with gzip.GzipFile(fileobj=__import__("io").BytesIO(plain)) as g:
            raw = g.read(MAX_SIZE * 8 + 1)
        if len(raw) > MAX_SIZE * 8:
            raise BackupError("Backup content too large.")
        data = json.loads(raw)
    except (OSError, ValueError) as e:
        raise BackupError(f"Backup content is invalid: {e}") from None
    if not isinstance(data, dict) or data.get("format") != "notracktunes-backup" or data.get("version") != 1:
        raise BackupError("Unsupported backup version.")
    return data


# ---- building / restoring ------------------------------------------------------------------------

def _rel(path: str, roots: tuple[Path, ...]) -> str:
    p = Path(path)
    for r in roots:
        if p.is_relative_to(r):
            return p.relative_to(r).as_posix()
    return p.name


def _ref(row, roots) -> dict:
    return {"path": _rel(row["path"], roots), "artist": row["artist"], "title": row["title"],
            "album": row["album"], "duration": row["duration"], "mbid": row["mb_recording_id"]}


def build(db: Database, roots: tuple[Path, ...], device: str | None = None) -> dict:
    tracks = {r["id"]: r for r in db.execute(
        "SELECT id, path, artist, title, album, duration, mb_recording_id, plays FROM tracks")}
    refs: list[dict] = []
    index: dict[int, int] = {}

    def ref(tid: int) -> int | None:
        if tid not in tracks:
            return None
        if tid not in index:
            index[tid] = len(refs)
            refs.append(_ref(tracks[tid], roots))
        return index[tid]

    playlists = []
    for p in db.execute("SELECT id, uuid, name FROM playlists ORDER BY id"):
        items = [ref(r["track_id"]) for r in db.execute(
            "SELECT track_id FROM playlist_items WHERE playlist_id = ? ORDER BY position", (p["id"],))]
        playlists.append({"uuid": p["uuid"], "name": p["name"], "items": [i for i in items if i is not None]})
    plays = [[ref(tid), r["plays"]] for tid, r in tracks.items() if r["plays"]]
    history = [[ref(r["track_id"]), round(r["at"], 3)] for r in db.execute(
        "SELECT track_id, at FROM play_history ORDER BY at")]
    queue = [ref(r["track_id"]) for r in db.execute("SELECT track_id FROM queue ORDER BY position")]
    return {"format": "notracktunes-backup", "version": 1, "created": time.time(), "device": device,
            "tracks": refs, "playlists": playlists, "plays": plays,
            "history": [h for h in history if h[0] is not None], "queue": [q for q in queue if q is not None]}


class _Matcher:
    """Find a backed-up song in this library: same relative path, else MusicBrainz id, else artist+title."""

    def __init__(self, db: Database, roots: tuple[Path, ...]):
        self.by_path: dict[str, int] = {}
        self.by_mbid: dict[str, int] = {}
        self.by_name: dict[tuple, list[tuple[int, float | None]]] = {}
        for r in db.execute("SELECT id, path, artist, title, duration, mb_recording_id FROM tracks"):
            self.by_path.setdefault(_rel(r["path"], roots), r["id"])
            if r["mb_recording_id"]:
                self.by_mbid.setdefault(r["mb_recording_id"], r["id"])
            self.by_name.setdefault((norm(r["artist"]), norm(r["title"])), []).append((r["id"], r["duration"]))

    def find(self, ref: dict) -> int | None:
        if not isinstance(ref, dict):
            return None
        if (tid := self.by_path.get(str(ref.get("path") or ""))) is not None:
            return tid
        if ref.get("mbid") and (tid := self.by_mbid.get(str(ref["mbid"]))) is not None:
            return tid
        cands = self.by_name.get((norm(ref.get("artist")), norm(ref.get("title"))), [])
        if not cands:
            return None
        d = ref.get("duration")
        if isinstance(d, (int, float)):
            close = [c for c in cands if c[1] is not None and abs(c[1] - d) <= 5]
            if close:
                return close[0][0]
        return cands[0][0]


def restore(db: Database, roots: tuple[Path, ...], data: dict, apply: bool = True) -> dict:
    """Merge a backup into this library. Playlists with the same id are replaced, others added;
    play counts take the higher value; history entries are added once. Returns a summary."""
    m = _Matcher(db, roots)
    refs = data.get("tracks") or []
    resolved = [m.find(r) for r in refs]

    def tid(i) -> int | None:
        return resolved[i] if isinstance(i, int) and 0 <= i < len(resolved) else None

    summary = {"songs": len(refs), "songs_found": sum(r is not None for r in resolved),
               "playlists": 0, "history": 0, "plays": 0, "changed_playlists": []}
    playlists = [p for p in data.get("playlists") or [] if isinstance(p, dict) and isinstance(p.get("name"), str)]
    summary["playlists"] = len(playlists)
    if not apply:
        return summary
    import uuid as _uuid
    with db.transaction() as conn:
        for p in playlists:
            uid = str(p.get("uuid") or _uuid.uuid4())[:64]
            ids = [t for t in (tid(i) for i in p.get("items") or []) if t is not None]
            row = conn.execute("SELECT id FROM playlists WHERE uuid = ?", (uid,)).fetchone()
            if row:
                pid = row["id"]
                conn.execute("UPDATE playlists SET name = ? WHERE id = ?", (p["name"][:200], pid))
                conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (pid,))
            else:
                pid = conn.execute("INSERT INTO playlists (name, uuid) VALUES (?, ?)", (p["name"][:200], uid)).lastrowid
            conn.executemany("INSERT INTO playlist_items (playlist_id, position, track_id) VALUES (?, ?, ?)",
                             [(pid, i, t) for i, t in enumerate(ids)])
            summary["changed_playlists"].append(pid)
        for item in data.get("plays") or []:
            if isinstance(item, list) and len(item) == 2 and (t := tid(item[0])) is not None and isinstance(item[1], int):
                conn.execute("UPDATE tracks SET plays = MAX(plays, ?) WHERE id = ?", (max(0, item[1]), t))
                summary["plays"] += 1
        have = {(r["track_id"], round(r["at"], 3)) for r in conn.execute("SELECT track_id, at FROM play_history")}
        new = []
        for item in data.get("history") or []:
            if isinstance(item, list) and len(item) == 2 and (t := tid(item[0])) is not None \
                    and isinstance(item[1], (int, float)) and (t, round(item[1], 3)) not in have:
                new.append((t, float(item[1])))
                have.add((t, round(item[1], 3)))
        conn.executemany("INSERT INTO play_history (track_id, at) VALUES (?, ?)", new)
        summary["history"] = len(new)
    return summary
