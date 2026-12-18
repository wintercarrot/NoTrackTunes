"""Listening statistics and library insights — computed locally from play_history and the index.
Nothing leaves the machine."""

from __future__ import annotations

import datetime as dt
import time
from collections import Counter, defaultdict
from pathlib import Path

from .db import Database

LOSSLESS = {"flac", "wav", "aiff", "aif", "alac", "ape", "wv"}
PERIODS = {"week": 7, "month": 30, "year": 365, "all": None}


def listening(db: Database, period: str = "month", now: float | None = None, top: int = 10) -> dict:
    now = now or time.time()
    days = PERIODS.get(period, 30)
    since = now - days * 86400 if days else 0
    rows = [dict(r) for r in db.execute(
        "SELECT h.at, t.id, t.title, t.artist, t.albumartist, t.album, t.genre, t.duration "
        "FROM play_history h JOIN tracks t ON t.id = h.track_id WHERE h.at >= ? ORDER BY h.at", (since,))]
    secs = lambda r: r["duration"] or 0
    def tops(key, label):
        c, s = Counter(), defaultdict(float)
        for r in rows:
            k = key(r)
            if k:
                c[k] += 1; s[k] += secs(r)
        return [{**label(k), "plays": n, "seconds": round(s[k])} for k, n in c.most_common(top)]
    by_hour, by_weekday = [0] * 24, [0] * 7
    per_day: Counter = Counter()
    for r in rows:
        t = dt.datetime.fromtimestamp(r["at"])
        by_hour[t.hour] += 1; by_weekday[t.weekday()] += 1; per_day[t.date()] += 1
    # daily series (last `days` days, or the last 365 for "all")
    span = days or 365
    today = dt.date.fromtimestamp(now)
    series = [{"date": (today - dt.timedelta(days=i)).isoformat(), "plays": per_day.get(today - dt.timedelta(days=i), 0)}
              for i in range(span - 1, -1, -1)]
    cur, best = _streaks(db, today)
    prev_since = since - (days * 86400) if days else None
    prev = db.execute("SELECT COUNT(*) n FROM play_history WHERE at >= ? AND at < ?", (prev_since, since))[0]["n"] if days else None
    return {
        "period": period if period in PERIODS else "month",
        "plays": len(rows), "previous_plays": prev,
        "seconds": round(sum(secs(r) for r in rows)),
        "songs": len({r["id"] for r in rows}), "artists": len({r["artist"] for r in rows if r["artist"]}),
        "days_listened": len(per_day),
        "streak": cur, "longest_streak": best,
        "top_artists": tops(lambda r: r["artist"], lambda k: {"name": k}),
        "top_albums": tops(lambda r: (r["album"], r["albumartist"] or r["artist"]) if r["album"] else None,
                           lambda k: {"album": k[0], "artist": k[1]}),
        "top_tracks": tops(lambda r: r["id"], lambda k: next({"id": r["id"], "title": r["title"], "artist": r["artist"]}
                                                              for r in rows if r["id"] == k)),
        "top_genres": tops(lambda r: r["genre"], lambda k: {"name": k}),
        "by_hour": by_hour, "by_weekday": by_weekday, "series": series,
        "rediscover": rediscover(db, now),
    }


def _streaks(db: Database, today: dt.date) -> tuple[int, int]:
    days = sorted({dt.date.fromtimestamp(r["at"]) for r in db.execute("SELECT at FROM play_history")})
    best = run = 0
    prev = None
    for d in days:
        run = run + 1 if prev and (d - prev).days == 1 else 1
        best = max(best, run); prev = d
    cur = 0
    s = set(days)
    d = today if today in s else today - dt.timedelta(days=1)   # today not played yet doesn't break it
    while d in s:
        cur += 1; d -= dt.timedelta(days=1)
    return cur, best


def rediscover(db: Database, now: float, limit: int = 12) -> list[dict]:
    """Songs you played a lot, but not in the last 3 months."""
    return [dict(r) for r in db.execute(
        "SELECT t.id, t.title, t.artist, t.album, t.plays, MAX(h.at) AS last FROM tracks t "
        "JOIN play_history h ON h.track_id = t.id GROUP BY t.id "
        "HAVING COUNT(h.at) >= 3 AND MAX(h.at) < ? ORDER BY COUNT(h.at) DESC, last LIMIT ?", (now - 90 * 86400, limit))]


def library(db: Database, roots: tuple[Path, ...] = (), cover_budget: float = 3.0) -> dict:
    rows = [dict(r) for r in db.execute(
        "SELECT id, path, title, artist, album, albumartist, genre, year, duration, format, size, plays, added FROM tracks")]
    fmt = Counter((r["format"] or "?").lower() for r in rows)
    quality = Counter()
    low = []
    for r in rows:
        f = (r["format"] or "").lower()
        if f in LOSSLESS:
            quality["lossless"] += 1; continue
        kbps = r["size"] * 8 / r["duration"] / 1000 if r["duration"] else None
        q = "unknown" if kbps is None else "low (<160 kbps)" if kbps < 160 else "good (160–256 kbps)" if kbps < 256 else "high (256+ kbps)"
        quality[q] += 1
        if kbps is not None and kbps < 160 and len(low) < 50:
            low.append({"id": r["id"], "title": r["title"], "artist": r["artist"], "kbps": round(kbps)})
    missing = {k: sum(1 for r in rows if not r[k]) for k in ("artist", "album", "genre", "year")}
    no_tags = [{"id": r["id"], "title": r["title"], "path": Path(r["path"]).name}
               for r in rows if not r["artist"] or not r["title"]][:50]
    # covers: check one file per album, within a time budget
    from . import artwork
    albums: dict = {}
    for r in rows:
        if r["album"]:
            albums.setdefault((r["album"], r["albumartist"] or r["artist"]), r["path"])
    no_cover, checked, t0 = [], 0, time.monotonic()
    for (al, ar), p in albums.items():
        if time.monotonic() - t0 > cover_budget:
            break
        checked += 1
        try:
            has = artwork.get(Path(p)) is not None
        except Exception:
            has = True
        if not has and len(no_cover) < 50:
            no_cover.append({"album": al, "artist": ar})
    # inconsistent artist spellings ("The Beatles" vs "Beatles", case/accents)
    from .search import fold
    groups = defaultdict(set)
    for r in rows:
        if r["artist"]:
            k = fold(r["artist"]).removeprefix("the ").replace(" ", "")
            groups[k].add(r["artist"])
    spellings = [sorted(v) for v in groups.values() if len(v) > 1][:30]
    added = Counter(dt.date.fromtimestamp(r["added"]).strftime("%Y-%m") for r in rows if r["added"])
    months = sorted(added)[-12:]
    return {
        "tracks": len(rows), "artists": len({r["artist"] for r in rows if r["artist"]}), "albums": len(albums),
        "genres": len({r["genre"] for r in rows if r["genre"]}),
        "seconds": round(sum(r["duration"] or 0 for r in rows)), "bytes": sum(r["size"] for r in rows),
        "never_played": sum(1 for r in rows if not r["plays"]),
        "formats": [{"name": k, "tracks": v} for k, v in fmt.most_common()],
        "quality": [{"name": k, "tracks": v} for k, v in quality.most_common()],
        "missing": missing, "untagged": no_tags, "low_bitrate": low,
        "no_cover": no_cover, "covers_checked": checked, "albums_total": len(albums),
        "spellings": spellings,
        "added_by_month": [{"month": m, "tracks": added[m]} for m in months],
        "top_genres": [{"name": k, "tracks": v} for k, v in Counter(r["genre"] for r in rows if r["genre"]).most_common(12)],
    }
