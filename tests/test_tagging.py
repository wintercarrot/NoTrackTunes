import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config, Features
from notracktunes.db import Database
from notracktunes.scanner import scan_library
from notracktunes.tagging import (ConflictError, MusicBrainzClient, TagFile, TaggingError,
                                  TaggingService, candidates_from_recordings)
from test_engine import make_wav

MB_RESPONSE = {"recordings": [{
    "id": "rec-1", "score": 100, "title": "First",
    "artist-credit": [{"name": "Alpha", "joinphrase": " feat. ", "artist": {"id": "art-1"}},
                      {"name": "Beta", "artist": {"id": "art-2"}}],
    "releases": [{"id": "rel-1", "title": "Album One", "date": "2004-05-01", "country": "XE",
                  "media": [{"position": 1, "track": [{"number": "1"}]}]}],
}]}


class FakeMB:
    def __init__(self):
        self.calls = []

    def search_recordings(self, title, artist=None, album=None, limit=8):
        self.calls.append((title, artist, album))
        return MB_RESPONSE["recordings"]

    def genre(self, recording_id, artist_id):
        self.calls.append(("genre", recording_id, artist_id))
        return "Alternative Rock"


@pytest.fixture
def setup(tmp_path):
    lib = (tmp_path / "music").resolve()
    make_wav(lib / "a.wav", "First", "Alpha")  # no album, no track number
    db = Database(":memory:")
    scan_library(db, (lib,))
    tid = db.execute("SELECT id FROM tracks")[0]["id"]
    return TaggingService(db, (lib,), FakeMB()), db, tid, lib / "a.wav"


def test_candidates_parsing():
    c = candidates_from_recordings(MB_RESPONSE["recordings"])[0]
    assert c["tags"]["artist"] == "Alpha feat. Beta"
    assert c["tags"]["album"] == "Album One" and c["tags"]["tracknumber"] == "1"
    assert candidates_from_recordings([{"garbage": True}, "junk"]) == [{"score": None, "label": None, "tags": {}}]


def test_lookup_previews_without_writing(setup):
    svc, _, tid, path = setup
    before = path.read_bytes()
    r = svc.lookup(tid)
    assert svc.client.calls[0] == ("First", "Alpha", None)
    cand = r["candidates"][0]
    assert cand["changes"]["album"] == [None, "Album One"]
    assert "title" not in cand["changes"]  # unchanged fields aren't proposed
    assert "musicbrainz_trackid" not in cand["tags"]  # WAV (raw ID3) can't store it -> filtered
    assert path.read_bytes() == before


def test_apply_and_revert(setup):
    svc, db, tid, path = setup
    r = svc.apply(tid, {"album": "Album One", "artist": "Alpha feat. Beta"})
    assert r["changed"] == {"album": "Album One", "artist": "Alpha feat. Beta"}
    assert TagFile(path).get("album") == "Album One"
    assert db.execute("SELECT album FROM tracks WHERE id = ?", (tid,))[0]["album"] == "Album One"  # re-indexed
    h = svc.history(tid)[0]
    assert h["old_values"] == {"album": None, "artist": "Alpha"}

    svc.revert(h["id"])
    tf = TagFile(path)
    assert tf.get("album") is None and tf.get("artist") == "Alpha"
    with pytest.raises(ConflictError):
        svc.revert(h["id"])  # already reverted


def test_revert_detects_later_edits(setup):
    svc, _, tid, _ = setup
    h1 = svc.apply(tid, {"album": "One"})["history_id"]
    svc.apply(tid, {"album": "Two"}, source="manual")
    with pytest.raises(ConflictError):
        svc.revert(h1)
    svc.revert(h1, force=True)


def test_apply_rejects_bad_fields_and_noop(setup):
    svc, _, tid, _ = setup
    with pytest.raises(TaggingError):
        svc.apply(tid, {"comment": "x"})
    with pytest.raises(TaggingError):
        svc.apply(tid, {"musicbrainz_trackid": "x"})  # unsupported for WAV
    assert svc.apply(tid, {"title": "First"}) == {"changed": {}, "history_id": None}
    assert svc.history(tid) == []


def test_apply_outside_library_refused(setup, tmp_path):
    svc, db, tid, _ = setup
    outside = make_wav(tmp_path / "elsewhere.wav", "X")
    db.execute("UPDATE tracks SET path = ? WHERE id = ?", (str(outside), tid))
    with pytest.raises(LookupError):
        svc.apply(tid, {"title": "pwned"})


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg needed to generate test files")
@pytest.mark.parametrize("ext", ["mp3", "m4a", "flac", "ogg"])
def test_roundtrip_formats(tmp_path, ext):
    lib = (tmp_path / "music").resolve(); lib.mkdir()
    path = lib / f"t.{ext}"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
                    "-t", "1", "-metadata", "title=Orig", str(path)], check=True)
    db = Database(":memory:")
    scan_library(db, (lib,))
    tid = db.execute("SELECT id FROM tracks")[0]["id"]
    svc = TaggingService(db, (lib,), FakeMB())
    vals = {"album": "Album One", "tracknumber": "3", "musicbrainz_trackid": "rec-1"}
    h = svc.apply(tid, vals)["history_id"]
    tf = TagFile(path)
    assert {k: tf.get(k) for k in vals} == vals and tf.get("title") == "Orig"
    svc.revert(h)
    tf = TagFile(path)
    assert tf.get("album") is None and tf.get("musicbrainz_trackid") is None and tf.get("title") == "Orig"


def test_musicbrainz_client_request():
    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def opener(req, timeout):
        seen["url"], seen["ua"], seen["timeout"] = req.full_url, req.get_header("User-agent"), timeout
        return Resp(json.dumps(MB_RESPONSE).encode())

    c = MusicBrainzClient(min_interval=0, opener=opener)
    recs = c.search_recordings('Say "Hi"', "AC/DC")
    assert recs[0]["id"] == "rec-1"
    assert seen["url"].startswith("https://musicbrainz.org/ws/2/recording?")
    assert "%5C%22Hi%5C%22" in seen["url"]  # quotes escaped inside the Lucene phrase
    assert "@" not in seen["ua"] and seen["timeout"] == 15


def test_tagging_api_gated(tmp_path):
    lib = (tmp_path / "music").resolve()
    make_wav(lib / "a.wav", "First", "Alpha")
    off = TestClient(create_app(Config(library_paths=(lib,), data_dir=tmp_path / "d"), Database(":memory:")))
    assert off.get("/api/features").json()["tagging"] is False
    assert off.get("/api/tagging/history").status_code == 404

    cfg = Config(library_paths=(lib,), data_dir=tmp_path / "d", features=Features(tagging=True))
    c = TestClient(create_app(cfg, Database(":memory:"), mb_client=FakeMB()))
    c.post("/api/library/scan")
    tid = c.get("/api/tracks").json()[0]["id"]
    assert c.post(f"/api/tagging/tracks/{tid}/lookup", json={}).json()["candidates"]
    r = c.post(f"/api/tagging/tracks/{tid}/apply", json={"values": {"album": "X"}}).json()
    assert c.get("/api/tracks").json()[0]["album"] == "X"
    assert c.post(f"/api/tagging/history/{r['history_id']}/revert", json={}).status_code == 200
    assert c.post(f"/api/tagging/tracks/{tid}/apply", json={"values": {"bogus": "x"}}).status_code == 422


@pytest.mark.skipif(shutil.which("osascript") is None, reason="uses macOS JavaScriptCore")
def test_web_js_parses():
    js = Path(__file__).parents[1] / "src/notracktunes/web/app.js"
    script = ('ObjC.import("Foundation"); const s=$.NSString.stringWithContentsOfFileEncodingError('
              f'"{js}",4,null).js; try {{ new Function(s); "OK" }} catch (e) {{ "ERR " + e }}')
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", script], capture_output=True, text=True).stdout
    assert out.strip() == "OK", out


def _flaky_opener(failures):
    import urllib.error

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass

    calls = {"n": 0}

    def opener(req, timeout):
        calls["n"] += 1
        if calls["n"] <= len(failures):
            raise failures[calls["n"] - 1]
        return Resp(json.dumps(MB_RESPONSE).encode())
    return opener, calls


def test_musicbrainz_retries_transient_errors(monkeypatch):
    import urllib.error
    monkeypatch.setattr("notracktunes.tagging.time.sleep", lambda s: None)
    reset = urllib.error.URLError(ConnectionResetError(54, "Connection reset by peer"))
    busy = urllib.error.HTTPError("u", 503, "busy", {}, None)
    opener, calls = _flaky_opener([reset, busy, reset])
    assert MusicBrainzClient(min_interval=0, opener=opener).search_recordings("x")[0]["id"] == "rec-1"
    assert calls["n"] == 4


def test_musicbrainz_gives_friendly_error(monkeypatch):
    import urllib.error
    monkeypatch.setattr("notracktunes.tagging.time.sleep", lambda s: None)
    reset = urllib.error.URLError(ConnectionResetError(54, "reset"))
    opener, _ = _flaky_opener([reset] * 10)
    with pytest.raises(TaggingError, match="Couldn't reach MusicBrainz"):
        MusicBrainzClient(min_interval=0, opener=opener).search_recordings("x")


def test_lookup_suggests_genre_and_writes_it(setup):
    svc, db, tid, path = setup
    cand = svc.lookup(tid)["candidates"][0]
    assert cand["changes"]["genre"] == [None, "Alternative Rock"]
    svc.apply(tid, {"genre": cand["tags"]["genre"]})
    assert TagFile(path).get("genre") == "Alternative Rock"
    assert db.execute("SELECT genre FROM tracks WHERE id = ?", (tid,))[0]["genre"] == "Alternative Rock"


def test_musicbrainz_genre_lookup():
    import io, json as _j
    seen = []
    def opener(req, timeout=None):
        seen.append(req.full_url)
        body = {"genres": []} if "/recording/" in req.full_url else \
               {"genres": [{"name": "rock", "count": 3}, {"name": "art pop", "count": 9}]}
        return io.BytesIO(_j.dumps(body).encode())
    c = MusicBrainzClient(min_interval=0, opener=opener)
    rid, aid = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    assert c.genre(rid, aid) == "Art Pop"   # recording has none -> artist's top genre
    assert seen[0].endswith(f"/recording/{rid}?inc=genres&fmt=json") and "/artist/" in seen[1]
    assert c.genre("not-an-id", None) is None
