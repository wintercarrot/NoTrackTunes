import datetime as dt
import time

from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config
from notracktunes.db import Database
from notracktunes.stats import listening


def _db():
    db = Database(":memory:")
    for i, (ar, ti, g, f, size, d) in enumerate([("Radiohead", "Airbag", "Rock", "flac", 30_000_000, 284),
                                                  ("radiohead", "Lucky", "Rock", "mp3", 2_000_000, 260),
                                                  ("Beyoncé", "Formation", None, "mp3", 9_000_000, 206)], 1):
        db.execute("INSERT INTO tracks (id, path, mtime_ns, size, artist, title, genre, format, duration, album, added) "
                   "VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, 'X', ?)", (i, f"/m/{i}.{f}", size, ar, ti, g, f, d, time.time()))
    return db


def test_listening_stats():
    db = _db()
    now = time.time()
    today = dt.datetime.combine(dt.date.today(), dt.time(12)).timestamp()
    plays = [(1, today), (1, today - 86400), (2, today - 2 * 86400), (3, today), (3, now - 200 * 86400),
             (3, now - 201 * 86400), (3, now - 202 * 86400)]
    for tid, at in plays:
        db.execute("INSERT INTO play_history (track_id, at) VALUES (?, ?)", (tid, at))
    r = listening(db, "week", now=max(now, today + 1))
    assert r["plays"] == 4 and r["top_artists"][0] == {"name": "Radiohead", "plays": 2, "seconds": 568}
    assert r["streak"] == 3 and r["longest_streak"] == 3 and sum(r["by_hour"]) == 4 and len(r["series"]) == 7
    assert r["top_genres"][0]["name"] == "Rock"
    r = listening(db, "all", now=max(now, today + 1))
    assert r["plays"] == 7 and r["rediscover"] == []           # Formation was played this week
    db.execute("DELETE FROM play_history WHERE at > ?", (now - 100 * 86400,))
    assert [x["title"] for x in listening(db, "all")["rediscover"]] == ["Formation"]


def test_library_insights(tmp_path):
    c = TestClient(create_app(Config(library_paths=(), data_dir=tmp_path / "d"), _db()))
    r = c.get("/api/stats/library").json()
    assert r["tracks"] == 3 and r["missing"]["genre"] == 1 and r["never_played"] == 3
    q = {x["name"]: x["tracks"] for x in r["quality"]}
    assert q["lossless"] == 1 and q["low (<160 kbps)"] == 1 and q["high (256+ kbps)"] == 1
    assert r["spellings"] == [["Radiohead", "radiohead"]]
    assert c.get("/api/stats?period=year").json()["plays"] == 0
