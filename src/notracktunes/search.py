"""One search box for everything: artists, albums, genres, playlists and songs at once.

Matching ignores case and accents ("beyonce" finds "Beyoncé"), every word you type has to match,
and results are ranked: exact name > starts with > a word starts with > contains anywhere.
"""

from __future__ import annotations

import functools
import re
import unicodedata

from .db import Database


@functools.lru_cache(maxsize=300_000)
def fold(s: str | None) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", s).casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^\w]+", " ", s).strip()


def score(name: str | None, terms: list[str], whole: str) -> int:
    """0 = no match; higher is better."""
    f = fold(name)
    if not f or not all(t in f for t in terms):
        return 0
    if f == whole:
        return 100
    if f.startswith(whole):
        return 80
    words = f.split()
    if all(any(w.startswith(t) for w in words) for t in terms):
        return 60
    return 40


def search(db: Database, q: str, track_columns: str, limit: int = 8, track_limit: int = 50) -> dict:
    whole = fold(q)[:200]
    terms = whole.split()[:10]
    empty = {"artists": [], "albums": [], "genres": [], "playlists": [], "smart": [], "tracks": []}
    if not terms:
        return empty

    def ranked(rows, key, n=limit):
        scored = [(score(key(r), terms, whole), r) for r in rows]
        scored = [x for x in scored if x[0]]
        scored.sort(key=lambda x: (-x[0], fold(key(x[1]))))
        return [r for _, r in scored[:n]]

    lib = _library(db, track_columns)
    artists = ranked(lib["artists"], lambda r: r["name"])
    albums = ranked(lib["albums"], lambda r: r["album"])
    if len(terms) > 1:  # albums also match "artist album" ("radiohead ok computer")
        seen = {(a["album"], a["artist"]) for a in albums}
        extra = ranked(lib["albums"], lambda r: f"{r['artist'] or ''} {r['album']}")
        albums += [a for a in extra if (a["album"], a["artist"]) not in seen][: max(0, limit - len(albums))]
    genres = ranked(lib["genres"], lambda r: r["name"])
    playlists = ranked([dict(r) for r in db.execute(
        "SELECT p.id, p.name, COUNT(i.track_id) AS tracks FROM playlists p "
        "LEFT JOIN playlist_items i ON i.playlist_id = p.id GROUP BY p.id")], lambda r: r["name"])
    smart = ranked([dict(r) for r in db.execute("SELECT id, name FROM smart_playlists")], lambda r: r["name"])

    # Songs: every word must appear in title/artist/album/genre; songs whose *title* matches rank first.
    cands = lib["tracks"]
    def track_score(t):
        hay = t["_hay"]
        if not all(term in hay for term in terms):
            return 0
        return max(score(t.get("title"), terms, whole) + 10, 20)
    scored = [(track_score(t), t) for t in cands]
    scored = [x for x in scored if x[0]]
    scored.sort(key=lambda x: (-x[0], fold(x[1].get("artist")), fold(x[1].get("album")), x[1].get("track_no") or 0))
    return {"artists": artists, "albums": albums, "genres": genres, "playlists": playlists, "smart": smart,
            "tracks": [{k: v for k, v in t.items() if k != "_hay"} for _, t in scored[:track_limit]],
            "track_count": len(scored)}


_cache: dict = {}


def _library(db: Database, cols: str) -> dict:
    """Tracks (with folded search text) and the artist/album/genre lists, cached until the library changes."""
    sig = tuple(db.execute("SELECT COUNT(*) c, MAX(id) m, TOTAL(mtime_ns) t, TOTAL(plays) p FROM tracks")[0])
    hit = _cache.get(id(db))
    if hit and hit[0] == (sig, cols):
        return hit[1]
    rows = [dict(r) for r in db.execute(f"SELECT {cols}, albumartist AS _aa FROM tracks")]
    artists: dict = {}; albums: dict = {}; genres: dict = {}
    for t in rows:
        aa = t.pop("_aa", None)
        t["_hay"] = fold(" ".join(str(x or "") for x in (t.get("title"), t.get("artist"), aa, t.get("album"), t.get("genre"))))
        if t.get("artist"):
            artists[t["artist"]] = artists.get(t["artist"], 0) + 1
        if t.get("genre"):
            genres[t["genre"]] = genres.get(t["genre"], 0) + 1
        if t.get("album"):
            k = (t["album"], aa or t.get("artist"))
            a = albums.setdefault(k, {"album": k[0], "artist": k[1], "year": t.get("year"), "tracks": 0})
            a["tracks"] += 1
            if t.get("year") and (not a["year"] or t["year"] < a["year"]):
                a["year"] = t["year"]
    lib = {"tracks": rows, "albums": list(albums.values()),
           "artists": [{"name": k, "tracks": v} for k, v in artists.items()],
           "genres": [{"name": k, "tracks": v} for k, v in genres.items()]}
    _cache[id(db)] = ((sig, cols), lib)
    return lib
