"""Lossless on-the-fly conversion for formats browsers and phones can't play (WMA, APE, WavPack,
Musepack, TTA, DSD, AIFF, ALAC files named .alac, Speex).

The song is converted once to FLAC with the bundled ffmpeg (argv list, no shell) and kept in a
size-limited cache in the data folder, so seeking works like for any other file. Your files are
never changed. Everything is local.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path

NEEDS_TRANSCODE = frozenset({"wma", "asf", "ape", "wv", "mpc", "tta", "dsf", "dff", "aiff", "aif", "alac", "spx"})
CACHE_LIMIT = 2 * 1024**3   # 2 GB, oldest first out
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


class TranscodeError(Exception):
    pass


def needs(path: Path) -> bool:
    return path.suffix.lower().lstrip(".") in NEEDS_TRANSCODE


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        exe = shutil.which("ffmpeg")
        if not exe:
            raise TranscodeError("ffmpeg is not available")
        return exe


def flac_for(path: Path, cache_dir: Path, track_id: int) -> Path:
    """Path of a FLAC copy of `path` (made now if needed)."""
    st = path.stat()
    out = cache_dir / f"{track_id}-{st.st_mtime_ns}-{st.st_size}.flac"
    if out.is_file():
        os.utime(out)  # recently used: keep it
        return out
    with _guard:
        lock = _locks.setdefault(str(out), threading.Lock())
    with lock:
        if out.is_file():
            return out
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".part")
        # DSD → 24-bit PCM at 88.2 kHz (FLAC can't hold DSD); everything else keeps its sample format.
        extra = ["-sample_fmt", "s32", "-ar", "88200"] if path.suffix.lower() in (".dsf", ".dff") else []
        cmd = [_ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
               "-map", "0:a:0", "-map_metadata", "-1", *extra, "-c:a", "flac", "-f", "flac", str(tmp)]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=600, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            tmp.unlink(missing_ok=True)
            raise TranscodeError(f"Conversion failed: {e}") from e
        if r.returncode != 0 or not tmp.is_file():
            tmp.unlink(missing_ok=True)
            raise TranscodeError("Conversion failed: " + r.stderr.decode("utf-8", "replace")[-300:])
        os.replace(tmp, out)
    _trim(cache_dir)
    return out


def _trim(cache_dir: Path) -> None:
    files = sorted((f for f in cache_dir.glob("*.flac") if f.is_file()), key=lambda f: f.stat().st_mtime, reverse=True)
    total = 0
    for f in files:
        total += f.stat().st_size
        if total > CACHE_LIMIT:
            f.unlink(missing_ok=True)
