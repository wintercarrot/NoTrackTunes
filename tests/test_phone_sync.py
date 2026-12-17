from pathlib import Path

from fastapi.testclient import TestClient

from notracktunes.api import create_app, merge_lists
from notracktunes.config import Config, Features
from notracktunes.db import Database


def test_merge_lists():
    # phone removed 2 and added 9 after 3; meanwhile the server got 7 appended
    assert merge_lists([1, 2, 3], [1, 3, 9], [1, 2, 3, 7]) == [1, 3, 9, 7]
    # phone only reordered -> its order wins
    assert merge_lists([1, 2, 3], [3, 1, 2], [1, 2, 3]) == [3, 1, 2]
    # server already removed what the phone removed
    assert merge_lists([1, 2], [1], [1]) == [1]
    # several songs added at the top keep their order
    assert merge_lists([5], [1, 2, 5], [5, 6]) == [1, 2, 5, 6]


def test_offline_plays_are_deduplicated(tmp_path):
    db = Database(":memory:")
    db.execute("INSERT INTO tracks (id, path, mtime_ns, size, title) VALUES (1, '/x.mp3', 0, 0, 'X')")
    c = TestClient(create_app(Config(library_paths=(), data_dir=tmp_path / "d"), db))
    for _ in range(2):  # the phone retries after a lost response
        assert c.post("/api/plays", json={"track_id": 1, "at": 1_000_000_000.25}).status_code == 200
    assert db.execute("SELECT plays FROM tracks")[0]["plays"] == 1
    assert len(db.execute("SELECT * FROM play_history")) == 1


def test_upload(tmp_path):
    from test_engine import make_wav
    music = tmp_path / "music"; music.mkdir()
    sample = tmp_path / "in.wav"
    make_wav(sample, title="Uploaded", artist="Phone Artist", album="Pocket")
    cfg = Config(library_paths=(music,), data_dir=tmp_path / "d", features=Features(uploads=True))
    c = TestClient(create_app(cfg, Database(":memory:")))
    r = c.post("/api/library/upload?filename=../../evil/in.wav", content=sample.read_bytes())
    assert r.status_code == 201 and not r.json()["duplicate"], r.text
    files = list((music / "Uploads").rglob("*.wav"))
    assert len(files) == 1 and files[0].is_relative_to(music / "Uploads" / "Phone Artist" / "Pocket")
    again = c.post("/api/library/upload?filename=in.wav", content=sample.read_bytes())
    assert again.json()["duplicate"]
    assert c.post("/api/library/upload?filename=x.wav", content=b"not audio" * 100).status_code == 422
    assert c.post("/api/library/upload?filename=x.exe", content=b"x").status_code == 422
    off = TestClient(create_app(Config(library_paths=(music,), data_dir=tmp_path / "e"), Database(":memory:")))
    assert off.post("/api/library/upload?filename=in.mp3", content=b"x").status_code == 404
