import time

from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config
from notracktunes.db import Database


def _client(tmp_path):
    db = Database(":memory:")
    now = time.time()
    rows = [(1, "Miles", "Kind of Blue", "So What", "Jazz", 1959, 10, now - 400 * 86400),
            (2, "Miles", "Kind of Blue", "Blue in Green", "Jazz", 1959, 0, now - 2 * 86400),
            (3, "Daft Punk", "Discovery", "One More Time", "Electronic", 2001, 3, now - 5 * 86400),
            (4, "100% Pure", "x", "Percent", "Pop", 2020, 0, now)]
    for i, ar, al, ti, g, y, p, added in rows:
        db.execute("INSERT INTO tracks (id, path, mtime_ns, size, artist, album, title, genre, year, plays, added) "
                   "VALUES (?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?)", (i, f"/m/{i}.mp3", ar, al, ti, g, y, p, added))
    db.execute("INSERT INTO play_history (track_id, at) VALUES (3, ?)", (now - 86400,))
    return TestClient(create_app(Config(library_paths=(), data_dir=tmp_path / "d"), db))


def ids(r):
    return [t["id"] for t in r.json()["tracks"]]


def test_rules(tmp_path):
    c = _client(tmp_path)
    p = lambda rules, **kw: c.post("/api/smart/preview", json={"rules": rules, **kw})
    assert ids(p([{"field": "genre", "op": "is", "value": "jazz"}], sort="most_played")) == [1, 2]
    assert sorted(ids(p([{"field": "year", "op": "between", "value": 1950, "value2": 2000}]))) == [1, 2]
    assert ids(p([{"field": "added_days", "op": "within", "value": 7}], sort="recently_added")) == [4, 2, 3]
    assert sorted(ids(p([{"field": "played_days", "op": "never"}, {"field": "genre", "op": "is", "value": "Jazz"}]))) == [1, 2]
    assert ids(p([{"field": "played_days", "op": "within", "value": 3}])) == [3]
    assert ids(p([{"field": "artist", "op": "contains", "value": "%"}])) == [4]  # % is literal
    any_ = p([{"field": "genre", "op": "is", "value": "Pop"}, {"field": "plays", "op": "gte", "value": 5}], match="any")
    assert sorted(ids(any_)) == [1, 4]
    assert len(ids(p([], sort="random", limit=2))) == 2


def test_invalid_rules_rejected(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/smart/preview", json={"rules": [{"field": "path", "op": "is", "value": "x"}]}).status_code == 422
    assert c.post("/api/smart/preview", json={"rules": [{"field": "genre", "op": "gte", "value": 1}]}).status_code == 422
    assert c.post("/api/smart/preview", json={"sort": "t.id; DROP TABLE tracks"}).status_code == 422


def test_crud(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/smart", json={"name": "Jazz", "rules": {"rules": [{"field": "genre", "op": "is", "value": "Jazz"}]}})
    sid = r.json()["id"]
    assert [s["name"] for s in c.get("/api/smart").json()] == ["Jazz"]
    assert len(c.get(f"/api/smart/{sid}").json()["tracks"]) == 2
    c.put(f"/api/smart/{sid}", json={"name": "Electronic", "rules": {"rules": [{"field": "genre", "op": "is", "value": "Electronic"}]}})
    assert ids(c.get(f"/api/smart/{sid}")) == [3]
    assert c.delete(f"/api/smart/{sid}").status_code == 204
