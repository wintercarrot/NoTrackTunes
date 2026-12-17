import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config, Features
from notracktunes.db import Database
from notracktunes.dedupe import Dedupe
from notracktunes.downloads import DownloadManager, DuplicateDownload
from notracktunes.matching import guess_artist_title
from notracktunes.providers import SearchResult
from notracktunes.scanner import scan_library
from test_downloads import FakeProvider
from test_engine import make_wav
from test_sync import Device


def lib_with(tmp_path, files):
    lib = (tmp_path / "music").resolve()
    for rel, (title, artist) in files.items():
        make_wav(lib / rel, title=title, artist=artist)
    db = Database(":memory:")
    scan_library(db, (lib,))
    return lib, db


def test_groups_by_name_and_suggests_best(tmp_path):
    lib, db = lib_with(tmp_path, {
        "a/Song.wav": ("Song", "Band"),
        "b/Song (Remastered).wav": ("Song (Remastered 2011)", "Band feat. X"),
        "c/Other.wav": ("Other", "Band"),
    })
    db.execute("UPDATE tracks SET format = 'mp3' WHERE path LIKE '%/a/%'")  # pretend lossy
    groups = Dedupe(db, (lib,)).groups()
    assert len(groups) == 1
    g = groups[0]
    assert [t["relpath"] for t in g["tracks"]] == ["b/Song (Remastered).wav", "a/Song.wav"]
    assert g["keep"] == g["tracks"][0]["id"] and g["tracks"][0]["lossless"]
    assert "path" not in g["tracks"][0]


def test_different_lengths_or_mbids_not_grouped(tmp_path):
    lib, db = lib_with(tmp_path, {"a.wav": ("Song", "Band"), "b.wav": ("Song", "Band"), "c.wav": ("Song", "Band")})
    db.execute("UPDATE tracks SET duration = 200 WHERE path LIKE '%a.wav'")
    db.execute("UPDATE tracks SET duration = 320 WHERE path LIKE '%b.wav'")  # live version
    db.execute("UPDATE tracks SET duration = 201, mb_recording_id = 'x' WHERE path LIKE '%c.wav'")
    groups = Dedupe(db, (lib,)).groups()
    assert [sorted(t["relpath"] for t in g["tracks"]) for g in groups] == [["a.wav", "c.wav"]]
    db.execute("UPDATE tracks SET mb_recording_id = 'y' WHERE path LIKE '%a.wav'")
    assert Dedupe(db, (lib,)).groups() == []  # MusicBrainz says different recordings


def test_trash_restore_and_empty(tmp_path):
    lib, db = lib_with(tmp_path, {"a/Song.wav": ("Song", "Band"), "b/Song.wav": ("Song", "Band")})
    d = Dedupe(db, (lib,))
    g = d.groups()[0]
    loser = g["tracks"][1]["id"]
    assert d.trash([loser]) == 1
    assert d.groups() == []
    assert not (lib / g["tracks"][1]["relpath"]).exists()
    assert list((lib / ".notracktunes-trash").rglob("Song.wav"))
    assert scan_library(db, (lib,)).added == 0  # trash folder is hidden from the library
    item = d.list_trash()[0]
    d.restore(item["id"])
    assert (lib / g["tracks"][1]["relpath"]).exists() and len(d.groups()) == 1
    d.trash([loser if db.execute("SELECT 1 FROM tracks WHERE id = ?", (loser,)) else d.groups()[0]["tracks"][1]["id"]])
    assert d.empty_trash() == 1
    assert not list((lib / ".notracktunes-trash").rglob("*.wav"))


def test_ignore_group(tmp_path):
    lib, db = lib_with(tmp_path, {"a.wav": ("Song", "Band"), "b.wav": ("Song", "Band")})
    d = Dedupe(db, (lib,))
    d.ignore([t["id"] for t in d.groups()[0]["tracks"]])
    assert d.groups() == []


def test_trash_refuses_outside_library(tmp_path):
    lib, db = lib_with(tmp_path, {"a.wav": ("Song", "Band")})
    outside = make_wav(tmp_path / "elsewhere.wav")
    db.execute("UPDATE tracks SET path = ?", (str(outside),))
    from notracktunes.dedupe import DedupeError
    with pytest.raises(DedupeError):
        Dedupe(db, (lib,)).trash([1])
    assert outside.exists()


def test_guess_artist_title():
    assert guess_artist_title("Queen - Bohemian Rhapsody (Official Video)", "Queen VEVO") == \
        ("Queen", "Bohemian Rhapsody (Official Video)")
    assert guess_artist_title("Bohemian Rhapsody", "Queen - Topic") == ("Queen", "Bohemian Rhapsody")


def test_download_warns_when_already_in_library(tmp_path):
    lib, db = lib_with(tmp_path, {"Song.wav": ("Bohemian Rhapsody", "Queen")})
    m = DownloadManager(db, {"fake": FakeProvider()}, tmp_path / "staging", lib)
    r = SearchResult(provider="fake", ref="x1", title="Queen - Bohemian Rhapsody (Official Video)", artist="QueenVEVO")
    with pytest.raises(DuplicateDownload, match="already have"):
        m.submit(r)
    assert m.submit(r, force=True)["status"] == "queued"


def test_download_claimed_on_other_device(tmp_path):
    shared = tmp_path / "shared"
    a, b = Device(tmp_path, "laptop", shared), Device(tmp_path, "phone", shared)
    ma = DownloadManager(a.db, {"fake": FakeProvider()}, tmp_path / "sa", a.lib, claims=a.sync)
    mb = DownloadManager(b.db, {"fake": FakeProvider()}, tmp_path / "sb", b.lib, claims=b.sync)
    r = SearchResult(provider="fake", ref="vid1", title="Brand new song", artist="Someone")
    ma.submit(r)
    a.tick(); b.tick()
    with pytest.raises(DuplicateDownload, match="queued for download on laptop"):
        mb.submit(r)
    a.sync.claim_download("fake", "vid1", r.title, "done")
    a.tick(); b.tick()
    with pytest.raises(DuplicateDownload, match="Already downloaded on laptop"):
        mb.submit(r)
    assert mb.submit(r, force=True)["status"] == "queued"


def test_api_duplicates_flow(tmp_path):
    lib = (tmp_path / "music").resolve()
    make_wav(lib / "a.wav", "Song", "Band"); make_wav(lib / "b.wav", "Song", "Band")
    c = TestClient(create_app(Config(library_paths=(lib,), data_dir=tmp_path / "d"), Database(":memory:")))
    c.post("/api/library/scan")
    g = c.get("/api/duplicates").json()[0]
    assert c.post("/api/trash", json={"ids": [g["tracks"][1]["id"]]}).json()["moved"] == 1
    assert c.get("/api/duplicates").json() == []
    t = c.get("/api/trash").json()[0]
    c.post(f"/api/trash/{t['id']}/restore")
    assert len(c.get("/api/tracks").json()) == 2
    assert c.delete("/api/trash").json()["deleted"] == 0


def test_api_download_conflict_is_409(tmp_path):
    lib = (tmp_path / "music").resolve()
    make_wav(lib / "a.wav", "Tune song", "Someone")
    cfg = Config(library_paths=(lib,), data_dir=tmp_path / "d", features=Features(downloads=True))
    with TestClient(create_app(cfg, Database(":memory:"), providers={"fake": FakeProvider()})) as c:
        c.post("/api/library/scan")
        r = c.get("/api/downloads/search", params={"provider": "fake", "q": "Tune"}).json()[0]
        res = c.post("/api/downloads", json=r)
        assert res.status_code == 409 and "already have" in res.json()["detail"]
        assert c.post("/api/downloads", json={**r, "force": True}).status_code == 202
