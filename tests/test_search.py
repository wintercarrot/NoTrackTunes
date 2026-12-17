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
