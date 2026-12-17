from fastapi.testclient import TestClient
from mutagen.id3 import SYLT, USLT
from mutagen.wave import WAVE

from notracktunes.api import create_app
from notracktunes.config import Config
from notracktunes.db import Database
from notracktunes.lyrics import parse_lrc
from notracktunes.scanner import scan_library
from test_engine import make_wav


def test_parse_lrc():
    lrc = "[ar:Someone]\n[offset:+500]\n[00:01.50]First\n[00:03.00][00:10.25]Chorus <00:03.20>word\nno stamp\n"
    assert parse_lrc(lrc) == [{"t": 1.0, "line": "First"}, {"t": 2.5, "line": "Chorus word"},
                              {"t": 9.75, "line": "Chorus word"}]
    assert parse_lrc("just text\nmore text") is None


def test_lyrics_sources(tmp_path):
    root = tmp_path / "music"
    a = make_wav(root / "a.wav", title="A")          # sidecar .lrc
    (root / "a.lrc").write_text("[00:00.00]Hello\n[00:02.00]World\n")
    b = make_wav(root / "b.wav", title="B")          # embedded plain
    w = WAVE(b); w.tags.add(USLT(encoding=3, lang="eng", desc="", text="Line one\nLine two")); w.save()
    c = make_wav(root / "c.wav", title="C")          # embedded synced (SYLT, ms)
    w = WAVE(c); w.tags.add(SYLT(encoding=3, lang="eng", format=2, type=1, text=[("Hi", 0), ("There", 1500)])); w.save()
    make_wav(root / "d.wav", title="D")              # nothing
    db = Database(":memory:")
    scan_library(db, (root,))
    cl = TestClient(create_app(Config(library_paths=(root,), data_dir=tmp_path / "d"), db))
    ids = {r["title"]: r["id"] for r in db.execute("SELECT id, title FROM tracks")}
    ra = cl.get(f"/api/tracks/{ids['A']}/lyrics").json()
    assert ra["source"] == "lrc" and [l["line"] for l in ra["synced"]] == ["Hello", "World"]
    assert cl.get(f"/api/tracks/{ids['B']}/lyrics").json()["plain"] == "Line one\nLine two"
    assert cl.get(f"/api/tracks/{ids['C']}/lyrics").json()["synced"][1] == {"t": 1.5, "line": "There"}
    assert cl.get(f"/api/tracks/{ids['D']}/lyrics").status_code == 404
