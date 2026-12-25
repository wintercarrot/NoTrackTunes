"""File format of downloads: keep the original, or convert before the file enters the library.

- original: whatever the source has (YouTube: usually Opus), never re-encoded.
- apple:    everything Apple Music / iTunes can open stays as it is; the rest becomes M4A
            (lossless sources → Apple Lossless, others → AAC).
- m4a:      AAC in .m4a.   - mp3: MP3.
Tags and the embedded cover are carried over. ffmpeg runs with an argv list (no shell), all local.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import mutagen

from . import artwork
from .transcode import TranscodeError, _ffmpeg

FORMATS = ("original", "apple", "m4a", "mp3")
_APPLE_OK = frozenset({".mp3", ".m4a", ".m4b", ".mp4", ".aac", ".wav", ".aif", ".aiff"})
_LOSSLESS = frozenset({".flac", ".wav", ".aif", ".aiff", ".ape", ".wv", ".tta", ".dsf", ".dff", ".alac"})
_CODECS = {
    "alac": (".m4a", ["-c:a", "alac"], "ipod"),
    "aac": (".m4a", ["-c:a", "aac", "-b:a", "256k"], "ipod"),
    "mp3": (".mp3", ["-c:a", "libmp3lame", "-q:a", "0"], "mp3"),
}


def _codec_for(path: Path, fmt: str) -> str | None:
    """Codec to convert to, or None if the file is fine already."""
    ext = path.suffix.lower()
    if fmt == "apple":
        return None if ext in _APPLE_OK else "alac" if ext in _LOSSLESS else "aac"
    if fmt == "mp3":
        return None if ext == ".mp3" else "mp3"
    if fmt == "m4a":
        if ext in (".m4a", ".mp4", ".m4b"):
            try:
                if str(getattr(mutagen.File(path).info, "codec", "")).startswith("mp4a"):
                    return None
            except Exception:
                pass
        return "aac"
    return None


def convert(path: Path, fmt: str) -> Path:
    """Convert a file in place (its folder); returns the new path, or the same one if nothing was needed."""
    codec = _codec_for(path, fmt)
    if codec is None:
        return path
    ext, args, muxer = _CODECS[codec]
    out, i = path.with_suffix(ext), 1
    while out.exists():
        out, i = path.with_name(f"{path.stem} ({i}){ext}"), i + 1
    cover = artwork.embedded(path)
    # Ogg/Opus keep their tags on the audio stream, everything else on the file.
    tags = "0:s:a:0" if path.suffix.lower() in (".opus", ".ogg", ".oga", ".spx") else "0"
    if path.suffix.lower() in (".dsf", ".dff"):
        args = ["-ar", "88200" if codec == "alac" else "48000", *args]
    cmd = [_ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-n", "-i", str(path),
           "-map", "0:a:0", "-map_metadata", tags, *args, "-f", muxer, str(out)]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=1800, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        out.unlink(missing_ok=True)
        raise TranscodeError(f"Conversion failed: {type(e).__name__}") from e
    if r.returncode != 0 or not out.is_file():
        out.unlink(missing_ok=True)
        raise TranscodeError("Conversion failed: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
    if cover:
        artwork.embed(out, cover)
    path.unlink()
    return out
