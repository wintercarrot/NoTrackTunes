"""yt-dlp download provider.

Hardening:
- Invoked as a subprocess with an argv list (never a shell), user input placed
  after ``--`` so it can't be interpreted as an option.
- ``--ignore-config`` so no yt-dlp config file can inject options like --exec.
- Minimal environment (no inherited secrets/tokens), no cookies, no cache.
- Only YouTube video ids we validated ourselves are downloaded; we build the URL.
- Output goes to a staging dir; the download manager validates files before
  they're moved into the library.
"""

from __future__ import annotations

import importlib.util
import json
import time
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .base import DownloadProvider, ProviderError, SearchResult

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MAX_QUERY_LEN = 200
SEARCH_TIMEOUT = 60
DOWNLOAD_TIMEOUT = 30 * 60
_SAFE_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT")


def _base_cmd() -> list[str] | None:
    if getattr(sys, "frozen", False):
        # Packaged app (PyInstaller): the engine binary runs yt-dlp itself (see packaging/*_entry.py).
        return [sys.executable, "--run-yt-dlp"]
    if importlib.util.find_spec("yt_dlp") is not None:
        return [sys.executable, "-m", "yt_dlp"]
    exe = shutil.which("yt-dlp")
    return [exe] if exe else None


def ffmpeg_path() -> str | None:
    """System ffmpeg if there is one, else the copy bundled with imageio-ffmpeg."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _clean(value, limit: int = 300) -> str | None:
    if value is None:
        return None
    s = str(value).replace("\x00", "").strip()
    return s[:limit] or None


class YtDlpProvider(DownloadProvider):
    name = "ytdlp"
    label = "YouTube (yt-dlp)"

    def __init__(self, runner=subprocess.run):
        self._run = runner  # injectable for tests

    def available(self) -> bool:
        return _base_cmd() is not None

    def _exec(self, args: list[str], timeout: int, cwd: Path | None = None, playlist: bool = False) -> subprocess.CompletedProcess:
        base = _base_cmd()
        if base is None:
            raise ProviderError("yt-dlp is not installed. Install with: pip install 'notracktunes[downloads]'")
        env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
        common = ["--ignore-config", "--no-cache-dir", "--no-warnings", "--no-progress"] + ([] if playlist else ["--no-playlist"])
        try:
            proc = self._run([*base, *common, *args], capture_output=True, text=True, timeout=timeout,
                             env=env, cwd=str(cwd) if cwd else None, shell=False, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            raise ProviderError("yt-dlp timed out") from e
        if proc.returncode != 0:
            msg = (proc.stderr or "").strip().splitlines()
            raise ProviderError(_clean(msg[-1] if msg else f"yt-dlp exited with {proc.returncode}", 500))
        return proc

    def search(self, query: str, limit: int = 20) -> list[SearchResult]:
        query = " ".join(query.split())[:MAX_QUERY_LEN]
        if not query:
            return []
        limit = max(1, min(limit, 50))
        proc = self._exec(["--flat-playlist", "--dump-single-json", "--", f"ytsearch{limit}:{query}"],
                          timeout=SEARCH_TIMEOUT)
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as e:
            raise ProviderError("Unexpected output from yt-dlp") from e
        results = []
        for entry in data.get("entries") or []:
            vid = entry.get("id") if isinstance(entry, dict) else None
            if not isinstance(vid, str) or not _VIDEO_ID.match(vid):
                continue
            dur = entry.get("duration")
            results.append(SearchResult(
                provider=self.name, ref=vid,
                title=_clean(entry.get("title")) or vid,
                artist=_clean(entry.get("channel") or entry.get("uploader")),
                duration=float(dur) if isinstance(dur, (int, float)) else None,
            ))
        return results

    def playlist(self, url: str, limit: int = 2000) -> tuple[list[dict], str | None]:
        """Song list of a public YouTube / YouTube Music playlist (titles only, nothing downloaded)."""
        from urllib.parse import urlparse, parse_qs
        u = urlparse(url.strip())
        host = (u.hostname or "").lower()
        if u.scheme != "https" or host not in ("www.youtube.com", "youtube.com", "music.youtube.com", "m.youtube.com"):
            raise ProviderError("Only https://(music.)youtube.com playlist links are supported")
        lid = (parse_qs(u.query).get("list") or [""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{10,64}", lid):
            raise ProviderError("That link has no playlist id (…?list=…)")
        proc = self._exec(["--flat-playlist", "--dump-single-json", "--playlist-items", f"1:{int(limit)}", "--",
                           f"https://www.youtube.com/playlist?list={lid}"], timeout=SEARCH_TIMEOUT * 3, playlist=True)
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as e:
            raise ProviderError("Unexpected output from yt-dlp") from e
        out = []
        for e in data.get("entries") or []:
            if not isinstance(e, dict) or not _clean(e.get("title")):
                continue
            dur = e.get("duration")
            out.append({"title": _clean(e.get("title")), "artist": _clean(e.get("channel") or e.get("uploader")),
                        "duration": float(dur) if isinstance(dur, (int, float)) else None})
        return out, _clean(data.get("title"), 200)

    def preview(self, ref: str) -> tuple[str, str]:
        """Direct address of the song's audio (AAC/M4A if there is one) for listening before downloading.
        The engine relays it, so the browser never talks to YouTube itself. Returns (url, mime type)."""
        if not _VIDEO_ID.match(ref):
            raise ProviderError("Invalid video id")
        proc = self._exec(["-f", "bestaudio[ext=m4a]/bestaudio", "--print", "urls", "--print", "ext", "--",
                           f"https://www.youtube.com/watch?v={ref}"], timeout=SEARCH_TIMEOUT)
        lines = [x.strip() for x in proc.stdout.splitlines() if x.strip()]
        url = next((x for x in lines if x.startswith("https://")), None)
        ext = next((x for x in lines if re.fullmatch(r"[a-z0-9]{2,5}", x)), "m4a")
        if not url:
            raise ProviderError("No preview for this one")
        from urllib.parse import urlparse
        if not (urlparse(url).hostname or "").endswith(".googlevideo.com"):
            raise ProviderError("Unexpected preview address")
        return url, {"m4a": "audio/mp4", "webm": "audio/webm", "mp3": "audio/mpeg", "opus": "audio/ogg"}.get(ext, "audio/mp4")

    def download(self, result: SearchResult, dest_dir: Path, fmt: str = "original") -> list[Path]:
        if not _VIDEO_ID.match(result.ref):
            raise ProviderError("Invalid video id")
        url = f"https://www.youtube.com/watch?v={result.ref}"
        ffmpeg = ffmpeg_path()
        if ffmpeg:
            # Extract audio without re-encoding (keeps original quality) and embed tags.
            # Apple Music and M4A: take YouTube's own AAC stream, so nothing has to be converted.
            source = "bestaudio[ext=m4a]/bestaudio/best" if fmt in ("apple", "m4a") else "bestaudio/best"
            fmt_args = ["-f", source, "-x", "--embed-metadata", "--ffmpeg-location", ffmpeg]
        else:
            # No ffmpeg: pick a natively audio-only container mutagen can read.
            fmt_args = ["-f", "bestaudio[ext=m4a]/bestaudio[ext=mp3]"]
        args = [*fmt_args, "--retries", "5", "--fragment-retries", "5",
                "--windows-filenames", "--trim-filenames", "120",
                "-P", str(dest_dir),
                "-o", "%(uploader,channel|Unknown)s/%(title)s.%(ext)s",
                "--print", "after_move:filepath"]
        # YouTube sometimes answers 403 for one client; try again with other clients before giving up.
        attempts = [[], ["--extractor-args", "youtube:player_client=tv,web_safari,mweb"],
                    ["--extractor-args", "youtube:player_client=web_embedded,ios"]]
        for i, extra in enumerate(attempts):
            try:
                proc = self._exec([*args, *extra, "--", url], timeout=DOWNLOAD_TIMEOUT, cwd=dest_dir)
                break
            except ProviderError as e:
                if i == len(attempts) - 1 or not any(k in str(e) for k in ("403", "Forbidden", "Sign in", "unavailable")):
                    raise
                time.sleep(1 + i)
        return [Path(line) for line in proc.stdout.splitlines() if line.strip()]
