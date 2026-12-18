"""Multi-device sync (optional; only constructed when features.sync is on).

Two separate concerns, as the design asks:

1. File sync is delegated to Syncthing. We only use its local REST API to
   show status and trigger rescans; we never move files between devices ourselves.

2. State sync (playlists, play queue, play counts) uses a CRDT (pycrdt, i.e. Yjs).
   Each device writes its CRDT state to its *own* file in a folder that Syncthing
   shares (default: <library>/.notracktunes/). Devices merge every other device's
   file. Every file has one writer, so Syncthing never sees conflicts. CRDT merges
   are commutative and idempotent, so offline edits on several devices converge.
   No custom networking, auth or crypto: transport security is Syncthing's TLS.

Tracks are identified across devices by their path relative to the library root,
which matches on every device because Syncthing mirrors the folder.

While sync is on, the CRDT document is the source of truth for synced state;
the SQLite tables are a materialized view rebuilt from it.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

import pycrdt as Y

from .db import Database
from .net import NetError, request_json

log = logging.getLogger(__name__)

STATE_SUFFIX = ".ntt-state"
MAX_STATE_BYTES = 64 * 1024 * 1024


class SyncError(Exception):
    pass


# ---------------------------------------------------------------------------
# Syncthing REST client (file sync status + rescans)
# ---------------------------------------------------------------------------

class Syncthing:
    def __init__(self, url: str, api_key: str | None, opener=None):
        self.url = url.rstrip("/")
        self.api_key = api_key
        self._opener = opener
        self._folder_cache: tuple[float, list] | None = None

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _get(self, path: str, method: str = "GET") -> dict | list:
        kw = {"opener": self._opener} if self._opener else {}
        try:
            return request_json(f"{self.url}{path}", service="Syncthing", method=method,
                                headers={"X-API-Key": self.api_key or ""}, attempts=2, timeout=5,
                                allow_local_http=True, **kw)
        except NetError as e:
            raise SyncError(str(e)) from e

    def folders(self) -> list[dict]:
        if self._folder_cache and time.time() - self._folder_cache[0] < 60:
            return self._folder_cache[1]
        folders = self._get("/rest/config/folders")
        self._folder_cache = (time.time(), folders if isinstance(folders, list) else [])
        return self._folder_cache[1]

    def folder_for(self, path: Path) -> dict | None:
        path = path.resolve()
        for f in self.folders():
            try:
                fp = Path(os.path.expanduser(str(f.get("path", "")))).resolve()
            except (OSError, ValueError):
                continue
            if path == fp or path.is_relative_to(fp):
                return f
        return None

    def folder_status(self, folder_id: str) -> dict:
        return self._get(f"/rest/db/status?folder={urllib.parse.quote(folder_id)}")

    def rescan(self, folder_id: str) -> None:
        self._get(f"/rest/db/scan?folder={urllib.parse.quote(folder_id)}", method="POST")

    def overview(self, library_paths: tuple[Path, ...], sync_dir: Path) -> dict:
        if not self.configured:
            return {"configured": False}
        try:
            status = self._get("/rest/system/status")
            conns = self._get("/rest/system/connections").get("connections", {})
            devices = {d.get("deviceID"): d.get("name") for d in self._get("/rest/config/devices")}
            my_id = status.get("myID")
            out_folders = []
            for p in dict.fromkeys([*library_paths, sync_dir]):
                f = self.folder_for(p)
                if f is None:
                    out_folders.append({"path": str(p), "shared": False})
                    continue
                st = self.folder_status(f["id"])
                out_folders.append({
                    "path": str(p), "shared": True, "id": f["id"], "label": f.get("label"),
                    "state": st.get("state"), "need_files": st.get("needFiles"),
                    "devices": [devices.get(d.get("deviceID")) or d.get("deviceID", "")[:7]
                                for d in f.get("devices", []) if d.get("deviceID") != my_id],
                })
            return {
                "configured": True, "reachable": True,
                "devices": [{"name": devices.get(i) or i[:7], "connected": bool(c.get("connected"))}
                            for i, c in conns.items() if i != my_id],
                "folders": out_folders,
            }
        except SyncError as e:
            return {"configured": True, "reachable": False, "error": str(e)}


# ---------------------------------------------------------------------------
# CRDT state sync
# ---------------------------------------------------------------------------

class StateSync:
    def __init__(self, db: Database, roots: tuple[Path, ...], sync_dir: Path, data_dir: Path,
                 device_name: str | None = None, syncthing: Syncthing | None = None,
                 interval: float = 10):
        self.db = db
        self.roots = tuple(r.resolve() for r in roots)
        self.sync_dir = sync_dir
        self.data_dir = data_dir
        self.syncthing = syncthing
        self.interval = interval
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._seen_files: dict[str, tuple[int, int]] = {}
        self._written_state: bytes | None = None
        self._st_sequence: dict[str, int] = {}
        self.last_error: str | None = None
        self.last_merge: float | None = None

        self.device_id = self._kv("sync_device_id") or str(uuid.uuid4())
        self._kv_set("sync_device_id", self.device_id)
        import socket
        self.device_name = (device_name or socket.gethostname() or "device")[:100]

        self.doc = Y.Doc()
        self.playlists: Y.Map = self.doc.get("playlists", type=Y.Map)
        # Root-level types (never nested containers created on demand under a shared key:
        # if two devices both create one, the CRDT keeps only one and the other's data is lost).
        self.queue: Y.Map = self.doc.get("queue", type=Y.Map)            # scalars only
        self.queue_tracks: Y.Array = self.doc.get("queue_tracks", type=Y.Array)
        self.plays: Y.Map = self.doc.get("plays", type=Y.Map)            # "<device>\x1f<key>" -> count
        self.devices: Y.Map = self.doc.get("devices", type=Y.Map)
        # "<provider>:<ref>" -> JSON {device, status, title, at}: stops two devices downloading the same thing.
        self.download_claims: Y.Map = self.doc.get("download_claims", type=Y.Map)
        # "<track key>" -> JSON {"r": stars 0-5, "l": loved 0/1, "at": time}; newest edit wins.
        self.ratings: Y.Map = self.doc.get("ratings", type=Y.Map)

        had_state = self._load_own_state()
        self._merge_remote_files()
        if not had_state or self._kv("sync_local_dirty") == "1":
            # First run (or edits made while sync was off): push local state into the doc.
            self.export_all()
            self._kv_set("sync_local_dirty", "0")
        self._touch_device()
        self.materialize()
        self._write_own_state()

    # ---- small helpers ----
    def _kv(self, key: str) -> str | None:
        rows = self.db.execute("SELECT value FROM kv WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def _kv_set(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO kv (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    @property
    def own_file(self) -> Path:
        return self.sync_dir / f"{self.device_id}{STATE_SUFFIX}"

    @property
    def backup_file(self) -> Path:
        return self.data_dir / "sync-state.bin"

    def key_for_path(self, path: str) -> str | None:
        p = Path(path)
        for r in self.roots:
            if p.is_relative_to(r):
                return p.relative_to(r).as_posix()
        return None

    def _key_maps(self) -> tuple[dict[int, str], dict[str, int]]:
        id_to_key, key_to_id = {}, {}
        for row in self.db.execute("SELECT id, path FROM tracks"):
            k = self.key_for_path(row["path"])
            if k is not None:
                id_to_key[row["id"]] = k
                key_to_id.setdefault(k, row["id"])
        return id_to_key, key_to_id

    # ---- persistence ----
    def _load_own_state(self) -> bool:
        for f in (self.own_file, self.backup_file):
            try:
                if f.is_file() and 0 < f.stat().st_size <= MAX_STATE_BYTES:
                    self.doc.apply_update(f.read_bytes())
                    return True
            except Exception as e:
                log.warning("Could not load sync state from %s: %s", f, e)
        return False

    def _merge_remote_files(self) -> bool:
        """Apply every other device's state file that changed. Returns True if any applied."""
        if not self.sync_dir.is_dir():
            return False
        applied = False
        for f in self.sync_dir.glob(f"*{STATE_SUFFIX}"):
            if f.name == self.own_file.name or f.is_symlink():
                continue
            try:
                st = f.stat()
                sig = (st.st_mtime_ns, st.st_size)
                if self._seen_files.get(f.name) == sig:
                    continue
                if st.st_size > MAX_STATE_BYTES:
                    raise SyncError("state file too large")
                with self._lock:
                    self.doc.apply_update(f.read_bytes())
                self._seen_files[f.name] = sig
                applied = True
            except Exception as e:  # a corrupt/partial file from another device: skip, retry later
                log.warning("Skipping sync state %s: %s", f.name, e)
                self.last_error = f"Could not read {f.name}: {e}"
        if applied:
            self.last_merge = time.time()
        return applied

    def _write_own_state(self) -> None:
        with self._lock:
            state = self.doc.get_state()
            if state == self._written_state:
                return
            data = self.doc.get_update()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.backup_file, data, self.data_dir / ".sync-state.tmp")
        try:
            self.sync_dir.mkdir(parents=True, exist_ok=True)
            # ".syncthing.*.tmp" is Syncthing's own temp-file pattern, so it never syncs the partial file.
            _atomic_write(self.own_file, data, self.sync_dir / f".syncthing.{self.device_id}.tmp")
            self._written_state = state
        except OSError as e:
            self.last_error = f"Could not write sync state: {e}"

    def _touch_device(self) -> None:
        with self._lock, self.doc.transaction():
            self.devices[self.device_id] = Y.Map({"name": self.device_name, "last_seen": time.time()})

    # ---- local -> doc ----
    @staticmethod
    def _apply_list(arr: Y.Array, new_keys: list[str], visible) -> None:
        """Edit a CRDT array so its *visible* items equal new_keys, using minimal ops.

        Items not visible on this device (e.g. a file that hasn't synced here yet) are
        preserved rather than deleted, and concurrent edits from other devices merge.
        """
        full = list(arr)
        vis = [i for i, k in enumerate(full) if visible(k)]
        old = [full[i] for i in vis]
        ops = difflib.SequenceMatcher(None, old, new_keys, autojunk=False).get_opcodes()
        for tag, i1, i2, j1, j2 in reversed(ops):
            if tag == "equal":
                continue
            at = vis[i1] if i1 < len(vis) else (vis[-1] + 1 if vis else len(full))
            if tag in ("replace", "delete"):
                for idx in reversed(vis[i1:i2]):
                    del arr[idx]
            if tag in ("replace", "insert"):
                for n, k in enumerate(new_keys[j1:j2]):
                    arr.insert(at + n, k)

    def export_playlist(self, pid: int, id_to_key=None, key_to_id=None) -> None:
        if id_to_key is None:
            id_to_key, key_to_id = self._key_maps()
        rows = self.db.execute("SELECT uuid, name FROM playlists WHERE id = ?", (pid,))
        if not rows:
            return
        uid, name = rows[0]["uuid"], rows[0]["name"]
        keys = [id_to_key[r["track_id"]] for r in self.db.execute(
            "SELECT track_id FROM playlist_items WHERE playlist_id = ? ORDER BY position", (pid,))
            if r["track_id"] in id_to_key]
        with self._lock, self.doc.transaction():
            pl = self.playlists.get(uid)
            if pl is None:
                self.playlists[uid] = Y.Map({"name": name, "tracks": Y.Array(), "deleted": False})
                pl = self.playlists[uid]
            if pl.get("name") != name:
                pl["name"] = name
            if pl.get("deleted"):
                pl["deleted"] = False
            self._apply_list(pl["tracks"], keys, lambda k: k in key_to_id)

    def delete_playlist(self, uid: str) -> None:
        with self._lock, self.doc.transaction():
            pl = self.playlists.get(uid)
            if pl is not None:
                pl["deleted"] = True  # tombstone, so a stale device can't resurrect it

    def export_queue(self, id_to_key=None, key_to_id=None) -> None:
        if id_to_key is None:
            id_to_key, key_to_id = self._key_maps()
        rows = self.db.execute("SELECT track_id FROM queue ORDER BY position")
        keys = [id_to_key[r["track_id"]] for r in rows if r["track_id"] in id_to_key]
        cur = self._kv("queue_current")
        cur_idx = int(cur) if cur else 0
        cur_key = keys[cur_idx] if 0 <= cur_idx < len(keys) else None
        with self._lock, self.doc.transaction():
            self._apply_list(self.queue_tracks, keys, lambda k: k in key_to_id)
            if self.queue.get("current") != cur_key:
                self.queue["current"] = cur_key

    def export_position(self) -> None:
        """Playback position for handoff ("resume where you left off on another device")."""
        raw = self._kv("queue_position")
        if not raw:
            return
        pos = json.loads(raw)
        id_to_key, _ = self._key_maps()
        key = id_to_key.get(pos.get("track_id"))
        if key is None:
            return
        with self._lock, self.doc.transaction():
            self.queue["position"] = json.dumps({**{k: pos[k] for k in ("position", "at") if k in pos},
                                                 "track": key, "device": self.device_name})

    def record_play(self, track_id: int) -> None:
        id_to_key, _ = self._key_maps()
        key = id_to_key.get(track_id)
        if key is None:
            return
        with self._lock, self.doc.transaction():
            # Per-device counter (a G-counter): each device only writes its own entries,
            # so concurrent plays on two devices both count.
            pk = self._play_key(key)
            self.plays[pk] = int(self.plays.get(pk, 0)) + 1

    def _play_key(self, key: str) -> str:
        return f"{self.device_id}\x1f{key}"

    def _play_totals(self) -> dict[str, int]:
        totals: dict[str, int] = {}
        for pk, n in self.plays.to_py().items():
            _, _, key = str(pk).partition("\x1f")
            try:
                totals[key] = totals.get(key, 0) + max(0, int(n))
            except (TypeError, ValueError):
                continue
        return totals

    def export_all(self) -> None:
        id_to_key, key_to_id = self._key_maps()
        for row in self.db.execute("SELECT id FROM playlists"):
            self.export_playlist(row["id"], id_to_key, key_to_id)
        self.export_queue(id_to_key, key_to_id)
        self.export_ratings(None, id_to_key)
        with self._lock:
            totals = self._play_totals()
            with self.doc.transaction():
                for row in self.db.execute("SELECT id, plays FROM tracks WHERE plays > 0"):
                    key = id_to_key.get(row["id"])
                    if key is None:
                        continue
                    pk = self._play_key(key)
                    mine = int(self.plays.get(pk, 0))
                    others = totals.get(key, 0) - mine
                    new_mine = max(mine, row["plays"] - others)
                    if new_mine != mine:
                        self.plays[pk] = new_mine

    def export_ratings(self, track_ids: list[int] | None = None, id_to_key=None) -> None:
        if id_to_key is None:
            id_to_key, _ = self._key_maps()
        sql = "SELECT id, rating, loved, rated_at FROM tracks WHERE rated_at IS NOT NULL"
        rows = self.db.execute(sql)
        wanted = set(track_ids) if track_ids is not None else None
        with self._lock, self.doc.transaction():
            for r in rows:
                if wanted is not None and r["id"] not in wanted:
                    continue
                key = id_to_key.get(r["id"])
                if key is None:
                    continue
                cur = self.ratings.get(key)
                try:
                    cur_at = json.loads(cur).get("at", 0) if cur else 0
                except (TypeError, ValueError, AttributeError):
                    cur_at = 0
                if r["rated_at"] > cur_at:
                    self.ratings[key] = json.dumps({"r": r["rating"], "l": r["loved"], "at": r["rated_at"]})

    # ---- download claims (used by DownloadManager) ----
    def claim_download(self, provider: str, ref: str, title: str, status: str) -> None:
        with self._lock, self.doc.transaction():
            self.download_claims[f"{provider}:{ref}"] = json.dumps(
                {"device": self.device_id, "status": status, "title": title[:300], "at": time.time()})
        self._wake.set()

    def release_download(self, provider: str, ref: str) -> None:
        key = f"{provider}:{ref}"
        with self._lock, self.doc.transaction():
            raw = self.download_claims.get(key)
            if raw and json.loads(raw).get("device") == self.device_id:
                del self.download_claims[key]
        self._wake.set()

    def download_claimed_elsewhere(self, provider: str, ref: str) -> str | None:
        with self._lock:
            raw = self.download_claims.get(f"{provider}:{ref}")
            devices = self.devices.to_py()
        if not raw:
            return None
        try:
            c = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if c.get("device") == self.device_id:
            return None
        name = (devices.get(c.get("device")) or {}).get("name") or "another device"
        if c.get("status") == "done":
            return f"Already downloaded on {name}. Syncthing will bring the file here."
        if time.time() - float(c.get("at") or 0) < 86400:
            return f"Already queued for download on {name}."
        return None

    def local_changed(self) -> None:
        """Call after any local edit was exported; persists soon."""
        self._wake.set()

    # ---- doc -> local ----
    def materialize(self) -> None:
        # Holds the sync lock for the whole rebuild so it can't interleave with a local edit.
        with self._lock:
            self._materialize()

    def _materialize(self) -> None:
        _, key_to_id = self._key_maps()
        playlists = {uid: pl.to_py() for uid, pl in self.playlists.items()}
        queue = self.queue.to_py()
        queue_keys = list(self.queue_tracks)
        plays = self._play_totals()
        ratings = self.ratings.to_py()
        with self.db.transaction() as conn:
            for uid, pl in playlists.items():
                row = conn.execute("SELECT id FROM playlists WHERE uuid = ?", (uid,)).fetchone()
                if pl.get("deleted"):
                    if row:
                        conn.execute("DELETE FROM playlists WHERE id = ?", (row["id"],))
                    continue
                name = str(pl.get("name") or "Playlist")[:200]
                if row:
                    pid = row["id"]
                    conn.execute("UPDATE playlists SET name = ? WHERE id = ?", (name, pid))
                else:
                    pid = conn.execute("INSERT INTO playlists (name, uuid) VALUES (?, ?)", (name, uid)).lastrowid
                ids = [key_to_id[k] for k in pl.get("tracks") or [] if isinstance(k, str) and k in key_to_id]
                conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (pid,))
                conn.executemany("INSERT INTO playlist_items (playlist_id, position, track_id) VALUES (?, ?, ?)",
                                 [(pid, i, t) for i, t in enumerate(ids)])

            if queue_keys or "current" in queue:
                keys = [k for k in queue_keys if isinstance(k, str) and k in key_to_id]
                conn.execute("DELETE FROM queue")
                conn.executemany("INSERT INTO queue (position, track_id) VALUES (?, ?)",
                                 [(i, key_to_id[k]) for i, k in enumerate(keys)])
                cur_key = queue.get("current")
                cur = keys.index(cur_key) if cur_key in keys else 0
                conn.execute("INSERT INTO kv (key, value) VALUES ('queue_current', ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(cur),))
                try:
                    pos = json.loads(queue["position"]) if queue.get("position") else None
                except (TypeError, ValueError):
                    pos = None
                if pos and pos.get("track") in key_to_id and pos["track"] in keys:
                    local = {"track_id": key_to_id[pos["track"]], "queue_index": keys.index(pos["track"]),
                             "position": float(pos.get("position") or 0), "at": pos.get("at"),
                             "device": pos.get("device")}
                    conn.execute("INSERT INTO kv (key, value) VALUES ('queue_position', ?) "
                                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(local),))

            for key, total in plays.items():
                tid = key_to_id.get(key)
                if tid is not None:
                    conn.execute("UPDATE tracks SET plays = ? WHERE id = ?", (total, tid))

            for key, raw in ratings.items():
                tid = key_to_id.get(key)
                try:
                    v = json.loads(raw)
                    r, lv, at = int(v.get("r", 0)), int(bool(v.get("l"))), float(v.get("at", 0))
                except (TypeError, ValueError, AttributeError):
                    continue
                if tid is not None and 0 <= r <= 5:
                    conn.execute("UPDATE tracks SET rating = ?, loved = ?, rated_at = ? WHERE id = ? "
                                 "AND (rated_at IS NULL OR rated_at < ?)", (r, lv, at, tid, at))

    # ---- background loop ----
    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, name="sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._write_own_state()

    def tick(self) -> bool:
        """One sync round. Returns True if remote changes were merged."""
        with self._lock:
            changed = self._merge_remote_files()
            if changed:
                self._materialize()
        self._write_own_state()
        return changed

    def library_changed_on_disk(self) -> bool:
        """Ask Syncthing whether the library folders received changes since last check."""
        if not (self.syncthing and self.syncthing.configured):
            return False
        changed = False
        try:
            for root in self.roots:
                f = self.syncthing.folder_for(root)
                if not f:
                    continue
                st = self.syncthing.folder_status(f["id"])
                seq = int(st.get("sequence", 0))
                if st.get("state") == "idle" and self._st_sequence.get(f["id"]) != seq:
                    if f["id"] in self._st_sequence:
                        changed = True
                    self._st_sequence[f["id"]] = seq
        except SyncError as e:
            self.last_error = str(e)
        return changed

    def _worker(self) -> None:
        last_touch = 0.0
        while not self._stop.is_set():
            try:
                if time.time() - last_touch > 300:
                    self._touch_device()
                    last_touch = time.time()
                if self.library_changed_on_disk() and self.on_library_changed:
                    self.on_library_changed()
                self.tick()
            except Exception:
                log.exception("sync tick crashed")
            self._wake.wait(self.interval)
            self._wake.clear()

    on_library_changed = None  # set by the app: callable that rescans the library

    def status(self) -> dict:
        with self._lock:
            devices = self.devices.to_py()
        return {
            "device_id": self.device_id, "device_name": self.device_name, "sync_dir": str(self.sync_dir),
            "sync_dir_exists": self.sync_dir.is_dir(),
            "devices": [{"id": d, "name": v.get("name"), "last_seen": v.get("last_seen"), "this": d == self.device_id}
                        for d, v in devices.items() if isinstance(v, dict)],
            "last_merge": self.last_merge, "last_error": self.last_error,
        }


def _atomic_write(path: Path, data: bytes, tmp: Path) -> None:
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
