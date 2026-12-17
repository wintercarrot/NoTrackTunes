"""Fuzzy track identity: used for duplicates, download checks and recommendation matching."""

from __future__ import annotations

import re
import unicodedata

LOSSLESS = frozenset({"flac", "wav", "aiff", "aif", "ape", "wv"})


def norm(s: str | None) -> str:
    """Normalize a title for comparison: case, accents, "(Remastered)", "feat. X"."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s).casefold()
    s = re.sub(r"\s*[\(\[].*?[\)\]]", "", s) or s
    s = re.split(r"\s+(?:feat\.?|ft\.?|featuring)\s+", s)[0]
    # Strip accents for Latin text, but keep non-Latin letters (\w is Unicode-aware).
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "", s)


def first_artist(s: str | None) -> str:
    if not s:
        return ""
    return norm(re.split(r"\s*(?:,|&|\bx\b|\band\b|/|;)\s*", s, maxsplit=1)[0])


def guess_artist_title(title: str, artist: str | None) -> tuple[str | None, str]:
    """Best guess for web search results like "Queen - Bohemian Rhapsody (Official Video)"
    uploaded by "Queen - Topic" / "QueenVEVO"."""
    artist = re.sub(r"\s*-\s*Topic$|VEVO$", "", artist or "").strip() or None
    if " - " in title:
        a, t = title.split(" - ", 1)
        return a.strip() or artist, t.strip()
    return artist, title


def quality_key(track: dict) -> tuple:
    """Higher is better: lossless first, then estimated bitrate, then tag completeness."""
    lossless = 1 if (track.get("format") or "") in LOSSLESS else 0
    dur = track.get("duration") or 0
    bitrate = (track.get("size") or 0) * 8 / dur if dur else 0
    tags = sum(1 for f in ("title", "artist", "album", "albumartist", "year", "track_no", "mb_recording_id")
               if track.get(f))
    return (lossless, round(bitrate / 16000), tags)
