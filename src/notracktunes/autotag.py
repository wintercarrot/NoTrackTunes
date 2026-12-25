"""Tags and cover for a fresh download, straight away (feature `auto_tag`, off by default).

Asks MusicBrainz for the song and the Cover Art Archive for the cover. Nobody checks the result
first, so it only writes when title, artist, version (live, remix, …) and length all fit; otherwise the
file stays as it is. Writes go through TaggingService.apply, so they're in the tag history and can be undone.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from . import artwork
from .matching import first_artist, guess_artist_title, norm
from .net import NetError, fetch_bytes
from .scanner import index_file
from .tagging import TaggingError, TaggingService, candidates_from_recordings

log = logging.getLogger(__name__)

MAX_LENGTH_DIFF = 10  # seconds; videos often have a short intro or outro
_VERSION = re.compile(r"\b(live|remix|mix|acoustic|unplugged|cover|karaoke|instrumental|demo|nightcore|slowed|sped up|"
                      r"8d|reverb|orchestral|a cappella|acapella)\b", re.I)
_ALBUM_FIELDS = ("album", "albumartist", "date", "tracknumber", "discnumber", "musicbrainz_albumid")
_UUID = re.compile(r"[0-9a-f-]{36}")


def _versions(*texts: str | None) -> set[str]:
    return {m.casefold() for t in texts for m in _VERSION.findall(t or "")}


def _plain(title: str) -> str:
    """Without "(Official Video)", "[HD]", "feat. X"."""
    t = re.sub(r"\s*[\(\[].*?[\)\]]", "", title)
    return re.split(r"\s+(?:feat\.?|ft\.?|featuring)\s+", t, flags=re.I)[0].strip() or title


def candidates(recordings: list[dict], album: str | None = None) -> list[dict]:
    """Best release first: the file's own album, then regular albums before singles and compilations, oldest first."""
    out = []
    for rec in recordings:
        if not isinstance(rec, dict):
            continue
        for rel in [r for r in rec.get("releases") or [] if isinstance(r, dict)]:
            group = rel.get("release-group") or {}
            kinds = [str(k).casefold() for k in group.get("secondary-types") or []]
            for c in candidates_from_recordings([{**rec, "releases": [rel]}]):
                c["note"] = " ".join(filter(None, [c.get("note"), *(k for k in kinds if k in ("live", "remix", "demo"))]))
                various = norm(c["tags"].get("albumartist")) == norm("Various Artists")
                rank = (norm(c["tags"].get("album")) != norm(album) if album else False, various, bool(kinds),
                        group.get("primary-type") != "Album", c["tags"].get("date") or "9999")
                out.append((rank, c))
    return [c for _, c in sorted(out, key=lambda x: x[0])]


def pick(candidates: list[dict], title: str, artist: str, duration: float | None) -> dict | None:
    """The best candidate that is certainly this song (see candidates() for the order)."""
    for c in candidates:
        t = c["tags"]
        if norm(t.get("title")) != norm(title) or first_artist(t.get("artist")) != first_artist(artist):
            continue
        if _versions(title) != _versions(t.get("title"), c.get("note")):
            continue
        if duration and c.get("length") and abs(c["length"] - duration) > MAX_LENGTH_DIFF:
            continue
        return c
    return None


class AutoTagger:
    def __init__(self, tagging: TaggingService, fetch=fetch_bytes):
        self.tagging = tagging
        self.fetch = fetch  # injectable for tests

    def run(self, track_id: int, title: str, artist: str | None) -> str:
        """Tag one song; returns a line for the job list. Never raises: the download itself worked."""
        try:
            return self._run(track_id, title, artist)
        except (TaggingError, LookupError, NetError) as e:
            return f"Tags not looked up: {str(e)[:200]}"
        except Exception as e:
            log.exception("Automatic tagging failed")
            return f"Tags not looked up: {type(e).__name__}"

    def _run(self, track_id: int, title: str, artist: str | None) -> str:
        row = self.tagging.db.execute("SELECT duration FROM tracks WHERE id = ?", (track_id,))[0]
        cur = self.tagging.current(track_id)
        have = cur["tags"]
        # A file that names its album was tagged by someone: trust it and only fill gaps.
        tagged = bool(have.get("title") and have.get("artist") and have.get("album"))
        if tagged:
            title, artist = have["title"], have["artist"]
        else:
            artist, title = guess_artist_title(re.sub(r"\s+[–—]\s+", " - ", title), artist)
        if not artist or not norm(title):
            return "Tags unchanged: no artist to search for"
        client = self.tagging.client
        recs = client.search_song(_plain(title), re.split(r"\s*[,;&]\s*", artist)[0], row["duration"], "live" in _versions(title))
        best = pick(candidates(recs, have.get("album")), title, artist, row["duration"])
        if best is None:
            return "Tags unchanged: no certain match on MusicBrainz"
        tags = {k: v for k, v in best["tags"].items() if k in cur["writable"]
                and (k not in ("tracknumber", "discnumber") or v.isdecimal())}  # vinyl: "B4", which M4A can't hold
        if "genre" in cur["writable"] and not (tagged and have.get("genre")):
            try:
                genre = client.genre(best["tags"].get("musicbrainz_trackid"), best["tags"].get("musicbrainz_artistid"))
            except TaggingError:
                genre = None
            if genre:
                tags["genre"] = genre
        same_album = not tagged or norm(tags.get("album")) == norm(have["album"])
        if not same_album:
            tags = {k: v for k, v in tags.items() if k not in _ALBUM_FIELDS}
        if tagged:
            tags = {k: v for k, v in tags.items() if not have.get(k)}
        if tags:
            self.tagging.apply(track_id, tags, source="auto")
        cover = self._cover(track_id, best) if same_album else False
        if not tags and not cover:
            return "Tags were already complete"
        name = " – ".join(x for x in (best["tags"].get("artist"), best["tags"].get("title")) if x)
        return f"Tagged: {name}" + (" (with cover)" if cover else "")

    def _cover(self, track_id: int, cand: dict) -> bool:
        path: Path = self.tagging._path(track_id)
        if artwork.embedded(path):
            return False
        # Into the file, not cover.jpg: download folders hold songs from different albums.
        for kind, mbid in (("release", cand["tags"].get("musicbrainz_albumid") or cand.get("release")),
                           ("release-group", cand.get("release_group"))):
            if not mbid or not _UUID.fullmatch(mbid):
                continue
            try:
                img, _ = self.fetch(f"https://coverartarchive.org/{kind}/{mbid}/front-500",
                                    service="Cover Art Archive", max_bytes=artwork.MAX_BYTES)
            except NetError:
                continue
            if artwork.embed(path, img):
                index_file(self.tagging.db, path)
                return True
        return False
