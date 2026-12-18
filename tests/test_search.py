from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config
from notracktunes.db import Database


def _c(tmp_path):
    db = Database(":memory:")
    rows = [("Beyoncé", "Lemonade", "Formation", "R&B"), ("Radiohead", "OK Computer", "Airbag", "Rock"),
            ("Radiohead", "OK Computer", "Paranoid Android", "Rock"), ("The Rad Ones", "Rad", "Radio Song", "Pop")]
    for i, (ar, al, ti, g) in enumerate(rows, 1):
        db.execute("INSERT INTO tracks (id, path, mtime_ns, size, artist, album, title, genre) VALUES (?, ?, 0, 0, ?, ?, ?, ?)",
                   (i, f"/m/{i}.mp3", ar, al, ti, g))
    db.execute("INSERT INTO playlists (id, name, uuid) VALUES (1, 'Rainy radio days', 'u')")
    return TestClient(create_app(Config(library_paths=(), data_dir=tmp_path / "d"), db))


def test_search_everything(tmp_path):
    c = _c(tmp_path)
    r = c.get("/api/search?q=beyonce").json()   # accents ignored
    assert [a["name"] for a in r["artists"]] == ["Beyoncé"] and r["tracks"][0]["title"] == "Formation"
    r = c.get("/api/search?q=radio").json()
    assert [a["name"] for a in r["artists"]] == ["Radiohead"]          # "The Rad Ones" doesn't contain "radio"
    assert r["playlists"][0]["name"] == "Rainy radio days"
    assert r["tracks"][0]["title"] == "Radio Song"                     # title match ranks first
    r = c.get("/api/search?q=radiohead ok").json()
    assert r["albums"][0]["album"] == "OK Computer" and {t["title"] for t in r["tracks"]} == {"Airbag", "Paranoid Android"}
    assert c.get("/api/search?q=rock").json()["genres"][0]["name"] == "Rock"
    assert c.get("/api/search?q=%20").json()["tracks"] == []


def test_folders(tmp_path):
    from test_engine import make_wav
    from notracktunes.scanner import scan_library
    a, b = tmp_path / "Music", tmp_path / "Podcasts"
    make_wav(a / "Rock" / "x.wav", title="X"); make_wav(a / "Rock" / "Live" / "y.wav", title="Y"); make_wav(b / "z.wav", title="Z")
    make_wav(a / "Ro_ck" / "w.wav", title="W")
    db = Database(":memory:"); scan_library(db, (a.resolve(), b.resolve()))
    c = TestClient(create_app(Config(library_paths=(a, b), data_dir=tmp_path / "d"), db))
    f = {x["name"]: x for x in c.get("/api/folders").json()}
    assert set(f) == {"Rock", "Rock/Live", "Ro_ck", "Podcasts"} and f["Rock"]["tracks"] == 1
    assert [t["title"] for t in c.get("/api/tracks", params={"folder": f["Rock"]["path"]}).json()] == ["X"]
    assert [t["title"] for t in c.get("/api/tracks", params={"folder": f["Ro_ck"]["path"]}).json()] == ["W"]


def test_sorting(tmp_path):
    from fastapi.testclient import TestClient
    from notracktunes.api import create_app
    from notracktunes.config import Config
    from notracktunes.db import Database
    db = Database(tmp_path / "t.db")
    for i, (t, a) in enumerate([("b", "X"), ("a", "Y"), ("c", "X")]):
        db.execute("INSERT INTO tracks(path, mtime_ns, size, title, artist, album, duration) VALUES (?,?,?,?,?,?,?)",
                   (f"/m/{i}.mp3", 0, 1, t, a, f"Al{a}", 10 * (i + 1)))
    c = TestClient(create_app(Config(data_dir=tmp_path), db))
    assert [t["title"] for t in c.get("/api/tracks?sort=title").json()] == ["a", "b", "c"]
    assert [t["title"] for t in c.get("/api/tracks?sort=recent").json()] == ["c", "a", "b"]
    assert c.get("/api/tracks?sort=nonsense").status_code == 200
    assert [a["album"] for a in c.get("/api/albums?sort=recent").json()] == ["AlX", "AlY"]
