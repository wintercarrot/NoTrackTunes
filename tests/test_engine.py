import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import TALB, TCON, TIT2, TPE1, TRCK
from mutagen.wave import WAVE

from notracktunes.api import create_app
from notracktunes.config import Config, ConfigError, Features, load_config
from notracktunes.db import Database
from notracktunes.scanner import scan_library


def make_wav(path: Path, title=None, artist=None, album=None, track=None, genre=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\0\0" * 800)
    if any([title, artist, album, track, genre]):
        a = WAVE(path); a.add_tags()
        for cls, val in ((TIT2, title), (TPE1, artist), (TALB, album), (TRCK, track), (TCON, genre)):
            if val:
                a.tags.add(cls(encoding=3, text=val))
        a.save()
    return path


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "music"
    make_wav(root / "A" / "01.wav", "First", "Alpha", "Album One", "1/2", "Rock")
    make_wav(root / "A" / "02.wav", "Second", "Alpha", "Album One", "2/2", "Rock")
    make_wav(root / "B" / "untagged song.wav")
    (root / "B" / "evil.mp3").write_bytes(b"ID3\x04\x00\x00\xff\xff\xff\xff garbage")
    (root / "notes.txt").write_text("not audio")
    return root


def client_for(tmp_path, lib, **kw):
    cfg = Config(library_paths=(lib.resolve(),), data_dir=tmp_path / "data", **kw)
    app = create_app(cfg, Database(":memory:"))
    return TestClient(app)


def test_scan_reads_tags_without_modifying_files(tmp_path, lib):
    before = {p: p.read_bytes() for p in lib.rglob("*") if p.is_file()}
    db = Database(":memory:")
    r = scan_library(db, (lib.resolve(),))
    assert r.added == 3 and r.errors == 1
    rows = {row["title"]: dict(row) for row in db.execute("SELECT * FROM tracks")}
    assert rows["First"]["artist"] == "Alpha" and rows["First"]["track_no"] == 1
    assert "untagged song" in rows  # filename fallback
    assert before == {p: p.read_bytes() for p in lib.rglob("*") if p.is_file()}  # read-only

    r2 = scan_library(db, (lib.resolve(),))
    assert r2.unchanged == 3 and r2.added == 0
    (lib / "A" / "02.wav").unlink()
    assert scan_library(db, (lib.resolve(),)).removed == 1


def test_missing_root_keeps_tracks(tmp_path, lib):
    db = Database(":memory:")
    scan_library(db, (lib.resolve(),))
    gone = lib.resolve()
    lib.rename(tmp_path / "unmounted")
    assert scan_library(db, (gone,)).removed == 0


def test_defaults_are_private(tmp_path):
    cfg = load_config(tmp_path / "none.toml", env={})
    assert cfg.host == "127.0.0.1"
    from notracktunes.config import LOCAL_DEFAULT_ON
    assert not any(v for k, v in vars(cfg.features).items() if k not in LOCAL_DEFAULT_ON)


def test_remote_bind_requires_token(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "none.toml", env={"NTT_HOST": "0.0.0.0"})
    cfg = load_config(tmp_path / "none.toml", env={"NTT_HOST": "0.0.0.0", "NTT_API_TOKEN": "x" * 20})
    assert cfg.api_token


def test_env_feature_toggle(tmp_path):
    cfg = load_config(tmp_path / "none.toml", env={"NTT_FEATURE_TAGGING": "true"})
    assert cfg.features == Features(tagging=True)


def test_api_library_and_stream(tmp_path, lib):
    c = client_for(tmp_path, lib)
    assert c.post("/api/library/scan").json()["added"] == 3
    tracks = c.get("/api/tracks", params={"q": "alpha sec"}).json()
    assert [t["title"] for t in tracks] == ["Second"]
    assert "path" not in tracks[0]  # don't leak filesystem paths
    assert c.get("/api/albums").json()[0]["album"] == "Album One"
    r = c.get(f"/api/tracks/{tracks[0]['id']}/stream", headers={"Range": "bytes=0-9"})
    assert r.status_code == 206 and len(r.content) == 10
    assert c.get("/api/tracks/9999/stream").status_code == 404
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_search_wildcards_are_literal(tmp_path, lib):
    c = client_for(tmp_path, lib)
    c.post("/api/library/scan")
    assert c.get("/api/tracks", params={"q": "%"}).json() == []


def test_playlists_and_queue(tmp_path, lib):
    c = client_for(tmp_path, lib)
    c.post("/api/library/scan")
    ids = [t["id"] for t in c.get("/api/tracks").json()]
    p = c.post("/api/playlists", json={"name": "Mix"}).json()
    c.post(f"/api/playlists/{p['id']}/tracks", json={"track_ids": ids[:2]})
    assert len(c.get(f"/api/playlists/{p['id']}").json()["tracks"]) == 2
    assert c.put(f"/api/playlists/{p['id']}/tracks", json={"track_ids": [424242]}).status_code == 422
    q = c.put("/api/queue", json={"track_ids": ids, "current": 1}).json()
    assert q["current"] == 1 and len(q["tracks"]) == 3
    assert c.delete(f"/api/playlists/{p['id']}").status_code == 204


def test_token_auth(tmp_path, lib):
    token = "s3cret-token-0123456789"
    c = client_for(tmp_path, lib, api_token=token)
    assert c.get("/api/status").json()["auth_required"] is True
    assert c.get("/api/tracks").status_code == 401
    assert c.post("/api/session", json={"token": "wrong"}).status_code == 401
    assert c.get("/api/tracks", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert c.post("/api/session", json={"token": token}).status_code == 200
    assert token not in c.cookies.get("ntt_session")  # cookie never stores the raw token
    assert c.get("/api/tracks").status_code == 200


def test_cross_site_and_rebinding_blocked(tmp_path, lib):
    c = client_for(tmp_path, lib)
    assert c.post("/api/library/scan", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.get("/api/tracks", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.get("/api/tracks", headers={"Host": "evil.example"}).status_code == 400
    assert c.get("/api/tracks", headers={"Origin": "http://testserver"}).status_code == 200


def test_web_ui_served(tmp_path, lib):
    c = client_for(tmp_path, lib)
    r = c.get("/")
    assert r.status_code == 200 and "NoTrackTunes" in r.text


def test_ui_not_heuristically_cached(tmp_path, lib):
    c = client_for(tmp_path, lib)
    assert c.get("/app.js").headers["cache-control"] == "no-cache"


def test_syncthing_conflict_copies_ignored(tmp_path):
    from notracktunes.scanner import iter_audio_files
    make_wav(tmp_path / "Song.wav")
    make_wav(tmp_path / "Song.sync-conflict-20261217-101500-ABCDEFG.wav")
    make_wav(tmp_path / "~syncthing~Song.wav.tmp.wav")
    assert [p.name for p in iter_audio_files(tmp_path)] == ["Song.wav"]


def test_cover_art_embedded_and_folder(tmp_path):
    """Embedded ID3 cover is served with a sniffed type; folder cover.jpg is the fallback; junk is refused."""
    import shutil, subprocess
    from fastapi.testclient import TestClient
    from mutagen.id3 import APIC, ID3
    from notracktunes.api import create_app
    from notracktunes.config import Config
    if not shutil.which("ffmpeg"):
        import pytest; pytest.skip("ffmpeg needed")
    music = tmp_path / "music"; (music / "a").mkdir(parents=True); (music / "b").mkdir(); (music / "c").mkdir()
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
    jpg = b"\xff\xd8\xff\xe0" + b"\0" * 32
    for d in ("a", "b", "c"):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1",
                        "-metadata", f"album=Album {d}", str(music / d / "t.mp3")], check=True)
    tags = ID3(music / "a" / "t.mp3"); tags.add(APIC(mime="image/png", type=3, data=png)); tags.save()
    (music / "b" / "cover.jpg").write_bytes(jpg)
    tags = ID3(music / "c" / "t.mp3"); tags.add(APIC(mime="image/png", type=3, data=b"<script>")); tags.save()
    cfg = Config(library_paths=(music,), data_dir=tmp_path / "d")
    app = create_app(cfg)
    c = TestClient(app)
    c.post("/api/library/scan")
    ids = {t["album"]: t["id"] for t in c.get("/api/tracks").json()}
    r = c.get(f"/api/tracks/{ids['Album a']}/cover")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == png
    r = c.get(f"/api/tracks/{ids['Album b']}/cover")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert c.get(f"/api/tracks/{ids['Album c']}/cover").status_code == 404
    assert c.get("/api/albums/cover", params={"album": "Album a"}).status_code == 200


def test_replaygain_tags_read(tmp_path):
    import shutil, subprocess
    import pytest
    from mutagen.flac import FLAC
    from mutagen.id3 import ID3, TXXX
    from notracktunes.scanner import read_replaygain
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg needed")
    mp3, flac = tmp_path / "a.mp3", tmp_path / "b.flac"
    for f in (mp3, flac):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(f)], check=True)
    t = ID3(mp3)
    t.add(TXXX(desc="REPLAYGAIN_TRACK_GAIN", text=["-7.25 dB"])); t.add(TXXX(desc="replaygain_track_peak", text=["0.98"]))
    t.add(TXXX(desc="REPLAYGAIN_ALBUM_GAIN", text=["nonsense"])); t.save()
    f = FLAC(flac); f["REPLAYGAIN_ALBUM_GAIN"] = "+2.5 dB"; f["REPLAYGAIN_TRACK_GAIN"] = "-999 dB"; f.save()
    a = read_replaygain(mp3)
    assert a["rg_track_gain"] == -7.25 and a["rg_track_peak"] == 0.98 and a["rg_album_gain"] is None
    b = read_replaygain(flac)
    assert b["rg_album_gain"] == 2.5 and b["rg_track_gain"] is None  # out of range ignored
