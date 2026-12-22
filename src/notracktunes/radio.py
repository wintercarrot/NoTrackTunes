"""Offline radio: "more like this" mixes from your own library. No internet.

Candidates are scored by what they share with the seed (artist, genre, decade, album artist) and by
listening habits (songs you played within half an hour of the seed's plays, favourites, ratings),
with some randomness. Songs played very recently are pushed down and one artist can't dominate.
"""

from __future__ import annotations

import random
from collections import defaultdict

from .db import Database
from .search import fold

COLUMNS = ("id, title, artist, album, albumartist, genre, year, track_no, disc_no, duration, format, plays, "
           "rg_track_gain, rg_album_gain, rg_track_peak, rg_album_peak, rating, loved, start_time, stop_time")
SESSION = 30 * 60


def _genres(g: str | None) -> set[str]:
    if not g:
        return set()
    return {fold(x).strip() for x in g.replace(";", "/").replace(",", "/").split("/") if x.strip()}


def mix(db: Database, *, track_id: int | None = None, artist: str | None = None, genre: str | None = None,
        limit: int = 50, exclude: list[int] | None = None, rng: random.Random | None = None) -> dict:
    rng = rng or random.Random()
    rows = [dict(r) for r in db.execute(f"SELECT {COLUMNS} FROM tracks")]
    by_id = {r["id"]: r for r in rows}
    seed_tracks: list[dict] = []
    title = "Radio"
    if track_id is not None and track_id in by_id:
        seed_tracks = [by_id[track_id]]
        title = f"Radio: {by_id[track_id]['title'] or 'song'}"
    elif artist:
        fa = fold(artist)
        seed_tracks = [r for r in rows if fold(r["albumartist"] or r["artist"] or "") == fa or fold(r["artist"] or "") == fa]
        title = f"Radio: {artist}"
    elif genre:
        fg = fold(genre)
        seed_tracks = [r for r in rows if fg in _genres(r["genre"])]
        title = f"Radio: {genre}"
    if not seed_tracks:
        return {"title": title, "tracks": []}

    seed_artists = {fold(r["artist"] or "") for r in seed_tracks} - {""}
    seed_aa = {fold(r["albumartist"] or "") for r in seed_tracks} - {""}
    seed_genres = set().union(*(_genres(r["genre"]) for r in seed_tracks))
    years = [r["year"] for r in seed_tracks if r["year"]]
    seed_year = sorted(years)[len(years) // 2] if years else None
    seed_ids = {r["id"] for r in seed_tracks}

    # Played together: plays of other songs within SESSION of a play of a seed song.
    together: dict[int, int] = defaultdict(int)
    seed_list = list(seed_ids)[:500]
    if seed_list:
        q = ",".join("?" * len(seed_list))
        for r in db.execute(
                f"SELECT h2.track_id AS id, COUNT(*) AS n FROM play_history h1 JOIN play_history h2 "
                f"ON h2.at BETWEEN h1.at - {SESSION} AND h1.at + {SESSION} AND h2.track_id != h1.track_id "
                f"WHERE h1.track_id IN ({q}) GROUP BY h2.track_id ORDER BY n DESC LIMIT 2000", tuple(seed_list)):
            together[r["id"]] = r["n"]
    recent = {r["track_id"] for r in db.execute(
        "SELECT track_id FROM play_history ORDER BY at DESC LIMIT 60")}
    skip = set(exclude or [])

    scored = []
    for r in rows:
        if r["id"] in skip:
            continue
        a = fold(r["artist"] or "")
        s = 0.0
        if a and a in seed_artists:
            s += 3 if track_id is not None else 4
        if r["albumartist"] and fold(r["albumartist"]) in seed_aa:
            s += 1
        shared = len(_genres(r["genre"]) & seed_genres)
        s += min(shared, 2) * 2
        if seed_year and r["year"]:
            d = abs(r["year"] - seed_year)
            s += 1.5 if d <= 3 else 0.75 if d <= 8 else 0
        if together.get(r["id"]):
            s += min(4.0, 1 + together[r["id"]] ** 0.5)
        if s <= 0:
            # nothing in common: only used to keep the radio going when the library has little similar music
            s = -10 + rng.random()
        s += r["loved"] * 1.5 + max(0, (r["rating"] or 0) - 3) * 0.75
        if r["rating"] and r["rating"] <= 2:
            s -= 2
        if r["id"] in recent:
            s -= 2.5
        s += rng.random() * 2.5
        scored.append((s, r))
    scored.sort(key=lambda x: x[0], reverse=True)

    out, per_artist, last = [], defaultdict(int), None
    if track_id is not None and track_id in by_id and track_id not in skip:
        out.append(by_id[track_id])
        per_artist[fold(by_id[track_id]["artist"] or "")] += 1
        last = fold(by_id[track_id]["artist"] or "")
    cap = max(3, limit // 5) if (track_id is not None or genre) else limit
    similar = [r for sc, r in scored if sc > -5 and r["id"] not in {t["id"] for t in out}]
    filler = [r for sc, r in scored if sc <= -5]
    # Keep it "like this": filler songs only if fewer than 10 similar ones exist.
    pool = similar + (filler[: max(0, limit - len(similar) - len(out))] if len(similar) < 10 else [])
    while pool and len(out) < limit:
        pick = None
        for i, r in enumerate(pool[:40]):
            a = fold(r["artist"] or "")
            if per_artist[a] < cap and (a != last or len(pool) < 3):
                pick = pool.pop(i)
                break
        if pick is None:
            pick = pool.pop(0)
        a = fold(pick["artist"] or "")
        per_artist[a] += 1
        last = a
        out.append(pick)
    return {"title": title, "tracks": out}
