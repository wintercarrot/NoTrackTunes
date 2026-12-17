"""Linked devices: another NoTrackTunes (e.g. your other computer) whose library you can browse,
stream from and copy music from.

You link by pasting the other device's pairing link (⚙ Settings → Encrypted access → Pair a new
device, on that device). It contains the address, a token just for this link and the certificate's
public-key fingerprint. Every connection checks that fingerprint *before* the token is sent, so
the token never reaches anything but the device you linked.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import re
import shutil
import ssl
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from .db import Database
from .matching import norm
from .net import USER_AGENT

SCHEMA = """CREATE TABLE IF NOT EXISTS linked_devices (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL, token TEXT NOT NULL,
    pin TEXT, created REAL NOT NULL)"""

MAX_JSON = 64 * 1024 * 1024
MAX_FILE = 2 * 1024**3


class LinkError(Exception):
    def __init__(self, msg: str, status: int = 502):
        super().__init__(msg)
        self.status = status


def parse_link(link: str) -> tuple[str, str, str | None]:
    u = urllib.parse.urlparse(link.strip())
    if u.scheme != "notracktunes" or u.netloc != "pair":
        raise LinkError("That isn't a NoTrackTunes pairing link (it starts with notracktunes://pair).", 422)
    q = dict(urllib.parse.parse_qsl(u.query))
    url, token, pin = q.get("u", ""), q.get("t", ""), q.get("fp")
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("https", "http") or not p.hostname or not token:
        raise LinkError("The pairing link is incomplete.", 422)
    if p.scheme == "http" and not pin:
        import ipaddress
        try:
            private = ipaddress.ip_address(p.hostname).is_private
        except ValueError:
            private = False
        if not private:
            raise LinkError("Plain http is only allowed to private (home/VPN) addresses.", 422)
    if pin is not None and not re.fullmatch(r"[A-Za-z0-9+/]{43}=", pin):
        raise LinkError("The pairing link has an invalid fingerprint.", 422)
    return url.rstrip("/"), token, pin


class Peer:
    """HTTP(S) client for one linked device, with certificate pinning."""

    def __init__(self, url: str, token: str, pin: str | None, timeout: float = 20):
        self.url, self.token, self.pin, self.timeout = url, token, pin, timeout
        p = urllib.parse.urlparse(url)
        self.https = p.scheme == "https"
        self.host, self.port = p.hostname, p.port or (443 if self.https else 80)

    def _conn(self) -> http.client.HTTPConnection:
        if not self.https:
            c = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            c.connect()
            return c
        ctx = ssl.create_default_context()
        if self.pin:  # the device's own certificate: trust exactly its key, nothing else
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        c = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout, context=ctx)
        c.connect()
        if self.pin:
            der = c.sock.getpeercert(binary_form=True)
            if not der or _spki_b64(der) != self.pin:
                c.close()
                raise LinkError("The linked device's certificate changed. If you reset it, link it again.", 502)
        return c

    def request(self, path: str, headers: dict | None = None):
        c = self._conn()
        h = {"Authorization": f"Bearer {self.token}", "User-Agent": USER_AGENT, **(headers or {})}
        try:
            c.request("GET", path, headers=h)
            resp = c.getresponse()
        except (OSError, http.client.HTTPException) as e:
            c.close()
            raise LinkError(f"Couldn't reach the linked device: {e}") from e
        if resp.status == 401:
            c.close()
            raise LinkError("The linked device no longer accepts this link (removed there?). Link it again.", 502)
        return c, resp

    def json(self, path: str):
        try:
            c, resp = self.request(path)
        except OSError as e:
            raise LinkError(f"Couldn't reach the linked device: {e}") from e
        try:
            data = resp.read(MAX_JSON + 1)
            if resp.status != 200:
                raise LinkError(f"The linked device answered HTTP {resp.status}", 404 if resp.status == 404 else 502)
        finally:
            c.close()
        if len(data) > MAX_JSON:
            raise LinkError("Response too large")
        return json.loads(data)


def _spki_b64(der: bytes) -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_der_x509_certificate(der)
    spki = cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


_SAFE = re.compile(r'[\x00-\x1f/\\:*?"<>|]+')


def _safe(s: str | None, fallback: str) -> str:
    return _SAFE.sub("_", (s or "").strip()).strip(" .")[:100] or fallback


class Links:
    def __init__(self, db: Database, dest_root: Path | None, staging: Path, index_file):
        self.db, self.dest_root, self.staging, self.index_file = db, dest_root, staging, index_file
        db.execute(SCHEMA)
        self.jobs: dict[int, dict] = {}
        self._lock = threading.Lock()

    # ---- management ----
    def add(self, name: str, link: str) -> dict:
        url, token, pin = parse_link(link)
        peer = Peer(url, token, pin, timeout=8)
        stats = peer.json("/api/library/stats")  # proves the link works before saving it
        name = name.strip()[:60] or "Linked device"
        existing = self.db.execute("SELECT id FROM linked_devices WHERE url = ?", (url,))
        if existing:  # linking the same device again just refreshes the link
            self.db.execute("UPDATE linked_devices SET name = ?, token = ?, pin = ? WHERE id = ?",
                            (name, token, pin, existing[0]["id"]))
            return {"id": existing[0]["id"], "tracks": stats.get("tracks")}
        rows = self.db.execute("INSERT INTO linked_devices (name, url, token, pin, created) VALUES (?, ?, ?, ?, ?) RETURNING id",
                               (name, url, token, pin, time.time()))
        return {"id": rows[0]["id"], "tracks": stats.get("tracks")}

    def list(self) -> list[dict]:
        return [{"id": r["id"], "name": r["name"], "url": r["url"], "pinned": bool(r["pin"]), "created": r["created"]}
                for r in self.db.execute("SELECT * FROM linked_devices ORDER BY name COLLATE NOCASE")]

    def remove(self, lid: int) -> bool:
        return bool(self.db.execute("DELETE FROM linked_devices WHERE id = ? RETURNING id", (lid,)))

    def peer(self, lid: int) -> tuple[dict, Peer]:
        rows = self.db.execute("SELECT * FROM linked_devices WHERE id = ?", (lid,))
        if not rows:
            raise LinkError("No such linked device", 404)
        r = rows[0]
        return dict(r), Peer(r["url"], r["token"], r["pin"])

    # ---- library ----
    def tracks(self, lid: int, q: str | None = None) -> list[dict]:
        _, p = self.peer(lid)
        path = "/api/tracks?limit=5000" + (f"&q={urllib.parse.quote(q)}" if q else "")
        rows = p.json(path)
        have = self._have()
        for t in rows if isinstance(rows, list) else []:
            t["have"] = self._key(t) in have
        return rows

    def _key(self, t: dict) -> tuple:
        return (norm(t.get("artist")), norm(t.get("title")))

    def _have(self) -> set:
        return {self._key(dict(r)) for r in self.db.execute("SELECT artist, title FROM tracks")}

    # ---- copying files ----
    def copy(self, lid: int, track_ids: list[int] | None) -> int:
        """Start copying (in the background). None = everything this library doesn't have yet."""
        if self.dest_root is None:
            raise LinkError("No music folder to copy into", 409)
        info, p = self.peer(lid)
        remote = p.json("/api/tracks?limit=100000")
        have = self._have()
        if track_ids is None:
            todo = [t for t in remote if self._key(t) not in have]
        else:
            want = set(track_ids)
            todo = [t for t in remote if t["id"] in want]
        job = {"id": int(time.time() * 1000), "device": info["name"], "total": len(todo), "done": 0,
               "skipped": 0, "failed": 0, "running": True, "current": None}
        with self._lock:
            self.jobs = {k: v for k, v in self.jobs.items() if v["running"]}
            self.jobs[job["id"]] = job
        threading.Thread(target=self._copy_all, args=(info, p, todo, job), daemon=True).start()
        return job["id"]

    def cancel(self, job_id: int) -> None:
        if job := self.jobs.get(job_id):
            job["cancel"] = True

    def _copy_all(self, info: dict, p: Peer, todo: list[dict], job: dict) -> None:
        from .downloads import _unique_path, validate_staged_file
        dest = self.dest_root / "Linked" / _safe(info["name"], "Linked device")
        self.staging.mkdir(parents=True, exist_ok=True)
        try:
            for t in todo:
                if job.get("cancel"):
                    break
                job["current"] = t.get("title")
                if self._key(t) in self._have():
                    job["skipped"] += 1
                    continue
                tmpdir = Path(tempfile.mkdtemp(dir=self.staging))
                try:
                    ext = (t.get("format") or "mp3").lower()
                    if not re.fullmatch(r"[a-z0-9]{1,5}", ext):
                        ext = "mp3"
                    staged = tmpdir / f"track.{ext}"
                    c, resp = p.request(f"/api/tracks/{int(t['id'])}/stream")
                    try:
                        if resp.status != 200:
                            job["failed"] += 1
                            continue
                        size = 0
                        with open(staged, "wb") as f:
                            while chunk := resp.read(256 * 1024):
                                size += len(chunk)
                                if size > MAX_FILE:
                                    raise LinkError("File too large")
                                f.write(chunk)
                    finally:
                        c.close()
                    if not validate_staged_file(staged, tmpdir):
                        job["failed"] += 1
                        continue
                    folder = dest / _safe(t.get("albumartist") or t.get("artist"), "Unknown artist") / _safe(t.get("album"), "Unknown album")
                    stem = _safe(t.get("title"), f"Track {t['id']}")
                    if isinstance(t.get("track_no"), int):
                        stem = f"{t['track_no']:02d} {stem}"
                    target = _unique_path(folder / f"{stem}.{ext}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(staged), str(target))
                    self.index_file(self.db, target)
                    job["done"] += 1
                except (LinkError, OSError, http.client.HTTPException):
                    job["failed"] += 1
                finally:
                    shutil.rmtree(tmpdir, ignore_errors=True)
        finally:
            job["running"] = False
            job["current"] = None
