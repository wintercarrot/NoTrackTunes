import csv, io
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config
from notracktunes.db import Database
from notracktunes.playlist_io import parse, export_csv


def _c(tmp_path):
    db = Database(":memory:")
    rows = [("Radiohead", "Airbag", 284), ("Beyoncé", "Formation", 206), ("Daft Punk", "One More Time", 320)]
    for i, (ar, ti, d) in enumerate(rows, 1):
        db.execute("INSERT INTO tracks (id, path, mtime_ns, size, artist, title, duration) VALUES (?, ?, 0, 0, ?, ?, ?)",
                   (i, f"/m/{i}.mp3", ar, ti, d))
    return TestClient(create_app(Config(library_paths=(), data_dir=tmp_path / "d"), db)), db


def test_parse_formats():
    spotify = 'Track URI,Track Name,Artist Name(s),Album Name,Duration (ms)\nx,Airbag,Radiohead,OK Computer,284000\n'
    items, _ = parse("My.csv", spotify.encode())
    assert items[0] == {"title": "Airbag", "artist": "Radiohead", "album": "OK Computer", "duration": 284.0, "path": None}
    m3u = "#EXTM3U\n#EXTINF:206,Beyoncé - Formation\n/x/f.mp3\nDaft Punk - One More Time.flac\n"
    items, name = parse("road trip.m3u8", m3u.encode())
    assert name == "road trip" and [(i["artist"], i["title"]) for i in items] == [("Beyoncé", "Formation"), ("Daft Punk", "One More Time")]
    xspf = '<?xml version="1.0"?><playlist xmlns="http://xspf.org/ns/0/"><title>X</title><trackList>' \
           '<track><title>Airbag</title><creator>Radiohead</creator><duration>284000</duration></track></trackList></playlist>'
    items, name = parse("a.xspf", xspf.encode())
    assert name == "X" and items[0]["duration"] == 284.0
    items, _ = parse("list.txt", "1. Radiohead - Airbag\n2) Unknown - Song\n".encode())
    assert [i["title"] for i in items] == ["Airbag", "Song"]


def test_import_match_rematch_export(tmp_path):
    c, db = _c(tmp_path)
    text = "Title,Artist\nFormation,beyonce\nAirbag,Radiohead\nNew Song,Somebody\nOne More Time,Daft Punk\n"
    pv = c.post("/api/playlists/import/preview", json={"filename": "Mix.csv", "content": text}).json()
    assert pv["name"] == "Mix" and pv["found"] == 3 and pv["missing"] == 1
    r = c.post("/api/playlists/import", json={"name": "Mix", "items": pv["items"]}).json()
    assert [t["title"] for t in r["tracks"]] == ["Formation", "Airbag", "One More Time"]
    assert [m["title"] for m in r["missing"]] == ["New Song"]
    # the song shows up later (downloaded) -> rematch puts it where it belongs
    db.execute("INSERT INTO tracks (id, path, mtime_ns, size, artist, title) VALUES (9, '/m/9.mp3', 0, 0, 'Somebody', 'New Song')")
    assert c.post(f"/api/playlists/{r['id']}/rematch").json() == {"found": 1, "missing": 0}
    p = c.get(f"/api/playlists/{r['id']}").json()
    assert [t["title"] for t in p["tracks"]] == ["Formation", "Airbag", "New Song", "One More Time"] and p["missing"] == []
    m3u = c.get(f"/api/playlists/{r['id']}/export?format=m3u8").text
    assert m3u.startswith("#EXTM3U") and "/m/9.mp3" in m3u
    rows = list(csv.reader(io.StringIO(c.get(f"/api/playlists/{r['id']}/export?format=csv").text)))
    assert rows[0] == ["Title", "Artist", "Album", "Duration"] and rows[3][0] == "New Song"
    assert c.post("/api/playlists/import/preview", json={"url": "https://youtube.com/playlist?list=PL1234567890"}).status_code == 422


def test_csv_export_blocks_formulas():
    out = export_csv([{"title": "=HYPERLINK(\"x\")", "artist": "@a", "album": None, "duration": None}])
    assert "'=HYPERLINK" in out and "'@a" in out


def test_import_downloads_missing_songs(tmp_path):
    import time
    from notracktunes.config import Features
    from notracktunes.providers.base import DownloadProvider, SearchResult
    from test_engine import make_wav

    class P(DownloadProvider):
        name, label = "fake", "Fake"
        def search(self, query, limit=20):
            return [SearchResult(provider="fake", ref="r1", title="Someone - New Song", artist="Someone", duration=200)]
        def download(self, result, dest_dir, fmt="original"):
            return [make_wav(dest_dir / "new.wav", title="New Song", artist="Someone")]

    lib = tmp_path / "music"; lib.mkdir()
    cfg = Config(library_paths=(lib,), data_dir=tmp_path / "d", features=Features(downloads=True))
    with TestClient(create_app(cfg, Database(":memory:"), providers={"fake": P()})) as c:
        r = c.post("/api/playlists/import", json={"name": "X", "download_missing": True,
                   "items": [{"title": "New Song", "artist": "Someone", "duration": 201}]}).json()
        assert r["downloading"] and r["missing"]
        for _ in range(100):
            p = c.get(f"/api/playlists/{r['id']}").json()
            if p["tracks"]: break
            time.sleep(0.1)
        assert [t["title"] for t in p["tracks"]] == ["New Song"] and p["missing"] == []
