"""Soulseek via your own slskd (https://github.com/slskd/slskd) — a self-hosted Soulseek client.

NoTrackTunes only talks to slskd's local API (API key auth). slskd does the peer-to-peer part, so
the privacy trade-offs are Soulseek's: other users can see your Soulseek username, your IP address
(unless slskd runs behind a VPN), what you search for and what you download.

Finished files are picked up from slskd's download folder, copied into the staging area and then
checked like every other download before they enter the library.
"""

from __future__ import annotations

import json
import re
import shutil
import time
import urllib.parse
import urllib.request
from pathlib import Path, PureWindowsPath

from ..matching import guess_artist_title
from ..net import NetError, request_json
from ..scanner import AUDIO_EXTENSIONS
from .base import DownloadProvider, ProviderError, SearchResult

LOSSLESS = {".flac", ".wav", ".aiff", ".aif", ".alac", ".ape", ".wv"}


class SlskdProvider(DownloadProvider):
    name = "soulseek"
    label = "Soulseek (via your slskd)"

    def __init__(self, url: str, api_key: str, downloads_dir: Path, opener=urllib.request.urlopen,
                 sleep=time.sleep, search_seconds: float = 12, download_timeout: float = 1800):
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.downloads_dir = Path(downloads_dir)
        self.opener, self.sleep = opener, sleep
        self.search_seconds, self.download_timeout = search_seconds, download_timeout

    def _api(self, method: str, path: str, body=None):
        try:
            return request_json(f"{self.url}/api/v0/{path}", service="slskd", method=method, body=body,
                                headers={"X-API-Key": self.api_key}, opener=self.opener, attempts=2,
                                allow_local_http=True)
        except NetError as e:
            raise ProviderError(str(e)) from e

    def available(self) -> bool:
        try:
            self._api("GET", "application")
            return self.downloads_dir.is_dir()
        except ProviderError:
            return False

    # ---- search ----------------------------------------------------------------------------------
    def search(self, query: str, limit: int = 20) -> list[SearchResult]:
        query = query.strip()[:200]
        if not query:
            return []
        s = self._api("POST", "searches", {"searchText": query})
        sid = str(s.get("id", ""))
        if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid):
            raise ProviderError("slskd returned an unexpected search id")
        deadline = time.monotonic() + self.search_seconds
        while time.monotonic() < deadline:
            st = self._api("GET", f"searches/{sid}")
            if st.get("isComplete") or (st.get("responseCount") or 0) >= 50:
                break
            self.sleep(1)
        responses = self._api("GET", f"searches/{sid}/responses")
        try:
            self._api("DELETE", f"searches/{sid}")  # tidy up slskd's search list
        except ProviderError:
            pass
        return self._results(responses if isinstance(responses, list) else [], limit)

    def _results(self, responses: list, limit: int) -> list[SearchResult]:
        scored = []
        for r in responses:
            if not isinstance(r, dict) or not isinstance(r.get("username"), str):
                continue
            free = bool(r.get("hasFreeUploadSlot"))
            speed = r.get("uploadSpeed") or 0
            for f in r.get("files") or []:
                name = f.get("filename") if isinstance(f, dict) else None
                if not isinstance(name, str) or len(name) > 1000:
                    continue
                p = PureWindowsPath(name.replace("/", "\\"))
                ext = p.suffix.lower()
                if ext not in AUDIO_EXTENSIONS:
                    continue
                size = f.get("size") if isinstance(f.get("size"), int) else 0
                stem = re.sub(r"^\d{1,3}[\s.\-_]+", "", p.stem).strip() or p.stem  # "01 - Song" -> "Song"
                artist, title = guess_artist_title(stem, p.parent.parent.name or None)
                ref = json.dumps({"user": r["username"], "file": name, "size": size}, separators=(",", ":"))
                bitrate = f.get("bitRate") or 0
                quality = 2000 if ext in LOSSLESS else bitrate
                res = SearchResult(provider=self.name, ref=ref, title=title[:300], artist=(artist or None),
                                   album=p.parent.name[:300] or None,
                                   duration=float(f["length"]) if isinstance(f.get("length"), (int, float)) else None)
                scored.append(((free, quality, speed), res))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [r for _, r in scored[:limit]]

    # ---- download --------------------------------------------------------------------------------
    def download(self, result: SearchResult, dest_dir: Path, fmt: str = "original") -> list[Path]:
        try:
            ref = json.loads(result.ref)
            user, remote, size = str(ref["user"]), str(ref["file"]), int(ref.get("size") or 0)
        except (ValueError, KeyError, TypeError):
            raise ProviderError("Invalid Soulseek result") from None
        quser = urllib.parse.quote(user, safe="")
        self._api("POST", f"transfers/downloads/{quser}", [{"filename": remote, "size": size}])
        deadline = time.monotonic() + self.download_timeout
        while True:
            state = self._state(quser, remote)
            if state and state.startswith("Completed"):
                if "Succeeded" not in state:
                    raise ProviderError(f"Soulseek transfer failed: {state}")
                break
            if time.monotonic() > deadline:
                raise ProviderError("Soulseek transfer took too long")
            self.sleep(2)
        src = self._locate(remote, size)
        if src is None:
            raise ProviderError("slskd finished but the file isn't in the configured slskd download folder")
        target = dest_dir / src.name
        shutil.move(str(src), str(target))
        return [target]

    def _state(self, quser: str, remote: str) -> str | None:
        data = self._api("GET", f"transfers/downloads/{quser}")
        dirs = data.get("directories", []) if isinstance(data, dict) else []
        for d in dirs:
            for f in d.get("files", []) if isinstance(d, dict) else []:
                if isinstance(f, dict) and f.get("filename") == remote:
                    return str(f.get("state", ""))
        return None

    def _locate(self, remote: str, size: int) -> Path | None:
        """slskd saves to <downloads>/<remote parent folder>/<file name>. Never follow paths out of it."""
        p = PureWindowsPath(remote.replace("/", "\\"))
        base = self.downloads_dir.resolve()
        cands = [base / _safe(p.parent.name) / _safe(p.name), base / _safe(p.name)]
        for c in cands:
            if c.is_file() and not c.is_symlink() and c.resolve().is_relative_to(base):
                return c
        for c in base.rglob(_safe(p.name)):  # newer slskd versions may nest differently
            if c.is_file() and not c.is_symlink() and (not size or c.stat().st_size == size):
                return c
        return None


def _safe(part: str) -> str:
    part = part.replace("\x00", "")
    return "_" if part in ("", ".", "..") else part
