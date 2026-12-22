"""Ratings, offline radio, resume/chapters, bulk edits, renames, health fixes, podcasts, Sonos, watch folders."""

import random
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config, Features
from notracktunes.db import Database
from notracktunes.scanner import scan_library
from test_engine import make_wav
from test_sync import Device


@pytest.fixture
def lib(tmp_path):
    root = (tmp_path / "music").resolve()
    make_wav(root / "a1.wav", "Song A1", "Alpha", "One", "1", "Rock")
    make_wav(root / "a2.wav", "Song A2", "Alpha", "One", "2", "Rock")
    make_wav(root / "b1.wav", "Song B1", "Beta", "Two", "1", "Rock")
    make_wav(root / "c1.wav", "Song C1", "Gamma", "Three", "1", "Jazz")
    make_wav(root / "d1.wav", "Song D1", "The Beatles", "Four", "1", "Pop")
    make_wav(root / "d2.wav", "Song D2", "Beatles", "Four", "2", "Pop")
    return root


def app_for(tmp_path, lib, **features):
    db = Database(":memory:")
    scan_library(db, (lib,))
    cfg = Config(library_paths=(lib,), data_dir=tmp_path / "data", features=Features(watch_folders=False, **features))
    return TestClient(create_app(cfg, db)), db


def tid(db, title):
    return db.execute("SELECT id FROM tracks WHERE title = ?", (title,))[0]["id"]


def test_ratings_and_smart_rule(tmp_path, lib):
    c, db = app_for(tmp_path, lib)
    a1 = tid(db, "Song A1")
    assert c.put(f"/api/tracks/{a1}/rating", json={"rating": 5, "loved": True}).json() == {"id": a1, "rating": 5, "loved": 1}
    assert c.put(f"/api/tracks/{a1}/rating", json={"rating": 9}).status_code == 422
    assert c.post("/api/ratings", json={"track_ids": [tid(db, "Song B1")], "rating": 4}).json()["changed"] == 1
    assert [t["title"] for t in c.get("/api/favourites").json()] == ["Song A1"]
    t = next(t for t in c.get("/api/tracks").json() if t["id"] == a1)
    assert t["rating"] == 5 and t["loved"] == 1
    prev = c.post("/api/smart/preview", json={"match": "all", "rules": [{"field": "rating", "op": "gte", "value": 4}],
                                              "sort": "rating"})
    assert [t["title"] for t in prev.json()["tracks"]] == ["Song A1", "Song B1"]
    # rescanning (file changed) keeps the rating
    db.execute("UPDATE tracks SET mtime_ns = 0")
    scan_library(db, (lib,))
    assert db.execute("SELECT rating FROM tracks WHERE id = ?", (a1,))[0]["rating"] == 5


def test_trim_start_stop_and_reveal_guard(tmp_path, lib):
    c, db = app_for(tmp_path, lib)
    a1 = tid(db, "Song A1")
    assert c.put(f"/api/tracks/{a1}/trim", json={"start_time": 1.5, "stop_time": 3}).json() == \
        {"id": a1, "start_time": 1.5, "stop_time": 3}
    assert c.put(f"/api/tracks/{a1}/trim", json={"start_time": 4, "stop_time": 3}).status_code == 422
    assert c.put("/api/tracks/999999/trim", json={}).status_code == 404
    t = next(t for t in c.get("/api/tracks").json() if t["id"] == a1)
    assert (t["start_time"], t["stop_time"]) == (1.5, 3)
    db.execute("UPDATE tracks SET mtime_ns = 0")
    scan_library(db, (lib,))   # a rescan keeps it
    assert db.execute("SELECT start_time FROM tracks WHERE id = ?", (a1,))[0]["start_time"] == 1.5
    assert c.put(f"/api/tracks/{a1}/trim", json={"start_time": 0, "stop_time": None}).json()["start_time"] is None
    # the test client isn't on loopback: no file manager is opened for other devices
    assert c.post(f"/api/tracks/{a1}/reveal").status_code == 403


def test_ratings_sync_between_devices(tmp_path):
    shared = tmp_path / "shared"
    a, b = Device(tmp_path, "laptop", shared), Device(tmp_path, "phone", shared)
    one = a.ids("A/one.wav")[0]
    a.client.put(f"/api/tracks/{one}/rating", json={"rating": 4, "loved": True})
    a.tick(); b.tick()
    row = b.db.execute("SELECT rating, loved FROM tracks WHERE id = ?", (b.ids("A/one.wav")[0],))[0]
    assert (row["rating"], row["loved"]) == (4, 1)
    time.sleep(0.01)
    b.client.put(f"/api/tracks/{b.ids('A/one.wav')[0]}/rating", json={"loved": False})
    b.tick(); a.tick()
    assert a.db.execute("SELECT loved FROM tracks WHERE id = ?", (one,))[0]["loved"] == 0


def test_radio_prefers_similar(tmp_path, lib):
    c, db = app_for(tmp_path, lib)
    from notracktunes.radio import mix
    r = mix(db, track_id=tid(db, "Song A1"), limit=10, rng=random.Random(1))
    titles = [t["title"] for t in r["tracks"]]
    assert titles[0] == "Song A1" and set(titles[1:3]) == {"Song A2", "Song B1"}
    assert titles.index("Song C1") > 2   # Jazz shares nothing: only filler, after the similar songs (tiny library)
    g = c.get("/api/radio", params={"genre": "pop"}).json()
    assert {t["title"] for t in g["tracks"][:2]} == {"Song D1", "Song D2"} and g["title"] == "Radio: pop"
    ex = c.get("/api/radio", params={"track_id": tid(db, "Song A1"), "exclude": str(tid(db, "Song A2"))}).json()
    assert "Song A2" not in [t["title"] for t in ex["tracks"]]
    assert c.get("/api/radio", params={"artist": "Nobody"}).json()["tracks"] == []


def test_resume_position(tmp_path, lib):
    c, db = app_for(tmp_path, lib)
    a1 = tid(db, "Song A1")
    db.execute("UPDATE tracks SET duration = 3600 WHERE id = ?", (a1,))
    c.put(f"/api/tracks/{a1}/resume", json={"position": 1234.5})
    assert c.get(f"/api/tracks/{a1}/resume").json()["position"] == 1234.5
    assert [t["id"] for t in c.get("/api/resume").json()] == [a1]
    c.put(f"/api/tracks/{a1}/resume", json={"position": 3590})   # finished: forgotten
    assert c.get(f"/api/tracks/{a1}/resume").json()["position"] == 0
    assert c.get(f"/api/tracks/{a1}/chapters").json() == []


def test_chapters_from_id3(tmp_path):
    from mutagen.id3 import CHAP, ID3, TIT2
    from notracktunes.chapters import read_chapters
    p = make_wav(tmp_path / "book.wav", "Book")
    from mutagen.wave import WAVE
    w = WAVE(p)
    w.tags.add(CHAP(element_id="c1", start_time=0, end_time=60000, sub_frames=[TIT2(encoding=3, text="Opening")]))
    w.tags.add(CHAP(element_id="c2", start_time=60000, end_time=90000, sub_frames=[]))
    w.save()
    assert read_chapters(p) == [{"start": 0.0, "title": "Opening"}, {"start": 60.0, "title": "Chapter 2"}]


def test_bulk_tags_and_spelling_fix_undo(tmp_path, lib):
    c, db = app_for(tmp_path, lib, tagging=True)
    ids = [tid(db, "Song A1"), tid(db, "Song A2")]
    r = c.post("/api/tagging/bulk", json={"track_ids": ids, "values": {"genre": "Shoegaze"}}).json()
    assert r["changed"] == 2 and r["batch"]
    assert {t["genre"] for t in c.get("/api/tracks", params={"album": "One"}).json()} == {"Shoegaze"}
    assert c.get("/api/tagging/batches").json()[0]["songs"] == 2
    assert c.post(f"/api/tagging/batches/{r['batch']}/revert", json={}).json()["reverted"] == 2
    assert {t["genre"] for t in c.get("/api/tracks", params={"album": "One"}).json()} == {"Rock"}
    assert c.post("/api/tagging/bulk", json={"track_ids": ids, "values": {"path": "x"}}).status_code == 422
    # library health: one spelling for The Beatles
    assert ["Beatles", "The Beatles"] in c.get("/api/stats/library").json()["spellings"]
    f = c.post("/api/library/fix/spelling", json={"names": ["Beatles", "The Beatles"], "use": "The Beatles"}).json()
    assert f["changed"] == 1
    assert c.get("/api/stats/library").json()["spellings"] == []


def test_rename_from_tags_and_undo(tmp_path, lib):
    c, db = app_for(tmp_path, lib)
    (lib / "a1.lrc").write_text("[00:01.00]hi")
    ids = [tid(db, "Song A1"), tid(db, "Song A2")]
    c.put(f"/api/tracks/{ids[0]}/rating", json={"rating": 3})
    prev = c.post("/api/library/rename/preview", json={"track_ids": ids, "pattern": "{artist}/{album}/{track:02} {title}"}).json()
    assert [i["new_rel"] for i in prev["items"]] == ["Alpha/One/01 Song A1.wav", "Alpha/One/02 Song A2.wav"]
    assert c.post("/api/library/rename/preview", json={"track_ids": ids, "pattern": "../{title}"}).status_code == 422
    assert c.post("/api/library/rename/preview", json={"track_ids": ids, "pattern": "{nope}"}).status_code == 422
    r = c.post("/api/library/rename", json={"track_ids": ids, "pattern": "{artist}/{album}/{track:02} {title}"}).json()
    assert r["moved"] == 2
    assert (lib / "Alpha/One/01 Song A1.wav").is_file() and (lib / "Alpha/One/01 Song A1.lrc").is_file()
    assert not (lib / "a1.wav").exists()
    assert c.get(f"/api/tracks/{ids[0]}/stream").status_code == 200   # same id, new path, rating kept
    assert db.execute("SELECT rating FROM tracks WHERE id = ?", (ids[0],))[0]["rating"] == 3
    # a name that's taken is skipped, never overwritten
    clash = c.post("/api/library/rename/preview", json={"track_ids": [tid(db, "Song B1")], "pattern": "Alpha/One/01 Song A1"}).json()
    assert clash["items"][0]["status"] == "name already taken"
    assert c.post(f"/api/library/renames/{r['batch']}/undo").json()["restored"] == 2
    assert (lib / "a1.wav").is_file() and (lib / "a1.lrc").is_file() and not (lib / "Alpha").exists()


def test_broken_files_listed(tmp_path, lib):
    (lib / "broken.mp3").write_bytes(b"ID3\x04\x00\x00\xff\xff\xff\xff garbage")
    c, db = app_for(tmp_path, lib)
    b = c.get("/api/library/broken").json()
    assert len(b) == 1 and b[0]["path"].endswith("broken.mp3")


FEED = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Test Cast</title><itunes:author>Someone</itunes:author><itunes:image href="https://img.example/c.jpg"/>
<description>&lt;p&gt;About &lt;b&gt;stuff&lt;/b&gt;&lt;/p&gt;</description>
<item><title>Ep 2</title><guid>e2</guid><pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate><itunes:duration>1:02:03</itunes:duration>
<enclosure url="https://cdn.example/e2.mp3" type="audio/mpeg" length="1"/></item>
<item><title>Ep 1</title><guid>e1</guid><pubDate>Tue, 08 Dec 2026 10:00:00 GMT</pubDate><itunes:duration>300</itunes:duration>
<enclosure url="https://cdn.example/e1.mp3" type="audio/mpeg" length="1"/></item>
<item><title>No audio</title></item>
</channel></rss>"""


def test_podcast_feed_parsing():
    from notracktunes.podcasts import PodcastError, parse_feed, parse_opml
    meta, eps = parse_feed(FEED)
    assert meta["title"] == "Test Cast" and meta["description"] == "About stuff" and meta["image_url"].startswith("https://")
    assert [e["title"] for e in eps] == ["Ep 2", "Ep 1"] and eps[0]["duration"] == 3723 and eps[1]["duration"] == 300
    with pytest.raises(PodcastError):
        parse_feed(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss>&a;</rss>')
    assert parse_opml(b'<opml><body><outline xmlUrl="https://a.example/f"/><outline xmlUrl="file:///etc/passwd"/></body></opml>') \
        == ["https://a.example/f"]


def test_podcasts_api(tmp_path, lib):
    c, db = app_for(tmp_path, lib, podcasts=True)
    from notracktunes import podcasts as pmod
    wav = make_wav(tmp_path / "ep.wav", "x")

    def fake_download(url, dest, **kw):
        dest.write_bytes(wav.read_bytes())
        return wav.stat().st_size
    podcasts = c.app.state.podcasts
    podcasts.fetch = lambda url: FEED
    podcasts.download_fn = fake_download
    p = c.post("/api/podcasts", json={"url": "https://feeds.example/test"}).json()
    assert p["title"] == "Test Cast" and p["episodes"] == 2 and p["unplayed"] == 2
    eps = c.get("/api/podcasts/episodes", params={"podcast_id": p["id"]}).json()
    e2 = eps[0]["id"]
    assert c.get(f"/api/podcasts/episodes/{e2}/stream").status_code == 404
    assert c.post(f"/api/podcasts/episodes/{e2}/download").json()["status"] == "downloading"
    for _ in range(50):
        if c.get("/api/podcasts/episodes", params={"only": "downloaded"}).json():
            break
        time.sleep(0.05)
    assert c.get(f"/api/podcasts/episodes/{e2}/stream").status_code == 200
    db.execute("UPDATE episodes SET duration = 3723 WHERE id = ?", (e2,))  # the fake file is tiny
    c.put(f"/api/podcasts/episodes/{e2}/position", json={"position": 600})
    assert c.get("/api/podcasts/episodes", params={"only": "in_progress"}).json()[0]["position"] == 600
    c.put(f"/api/podcasts/episodes/{e2}/position", json={"position": 3720})   # near the end: played
    assert c.get("/api/podcasts").json()[0]["unplayed"] == 1
    c.delete(f"/api/podcasts/episodes/{e2}/file")
    assert not [f for f in (tmp_path / "data" / "podcasts").rglob("*") if f.is_file()]
    c.delete(f"/api/podcasts/{p['id']}")
    assert c.get("/api/podcasts").json() == []
    assert c.post("/api/podcasts", json={}).status_code == 422


def test_podcasts_off_by_default(tmp_path, lib):
    c, _ = app_for(tmp_path, lib)
    assert c.get("/api/podcasts").status_code == 404


def test_net_refuses_local_addresses():
    from notracktunes.net import NetError, fetch_bytes
    for url in ("https://127.0.0.1/x", "https://192.168.1.1/feed", "http://example.com/x", "file:///etc/passwd"):
        with pytest.raises(NetError):
            fetch_bytes(url, service="test")


def test_sonos_stream_server_signed_links(tmp_path, lib):
    from notracktunes.sonos import StreamServer
    path = lib / "a1.wav"
    srv = StreamServer(lambda i: path if i == 7 else (_ for _ in ()).throw(LookupError()), port=0, host="127.0.0.1")
    srv.start()
    port = srv._server.server_address[1]
    srv.port = port
    try:
        url, mime = srv.url("127.0.0.1", 7, path, 10)
        assert mime == "audio/wav" and url.endswith(".wav")
        data = urllib.request.urlopen(url).read()
        assert data == path.read_bytes()
        req = urllib.request.Request(url, headers={"Range": "bytes=0-9"})
        with urllib.request.urlopen(req) as r:
            assert r.status == 206 and len(r.read()) == 10
        bad = url.replace("/7/", "/8/")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(bad)
        assert e.value.code == 403
        exp, sig = srv.sign(7, -10)  # expired
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/s/7/{exp}/{sig}.wav")
    finally:
        srv.stop()


def test_sonos_player_drives_speaker(tmp_path, lib):
    from notracktunes.live import Hub
    from notracktunes.sonos import SonosManager, StreamServer
    calls = []

    def soap(ip, service, action, args):
        calls.append((action, args))
        if action == "GetPositionInfo":
            return f"<RelTime>0:00:05</RelTime><TrackDuration>0:03:00</TrackDuration><TrackURI>{calls_uri[0]}</TrackURI>"
        if action == "GetTransportInfo":
            return "<CurrentTransportState>PLAYING</CurrentTransportState>"
        if action == "GetVolume":
            return "<CurrentVolume>30</CurrentVolume>"
        if action == "SetAVTransportURI":
            calls_uri[0] = args["CurrentURI"]
        return ""
    calls_uri = [""]
    queue = [{"id": 1, "title": "One & Two", "artist": "A", "album": "B", "duration": 180}]
    hub = Hub()
    stream = StreamServer(lambda i: lib / "a1.wav", port=8413)
    m = SonosManager(hub, lambda: queue, lambda i: lib / "a1.wav", stream,
                     discover_fn=lambda: ["192.168.1.50"],
                     groups_fn=lambda ip: [{"ip": "192.168.1.50", "uuid": "RINCON_1", "name": "Kitchen"}])
    import notracktunes.sonos as s
    orig = s.local_ip_for
    s.local_ip_for = lambda ip: "192.168.1.10"
    try:
        assert m.scan()[0]["name"] == "Kitchen (Sonos)"
        p = m.players["sonos:RINCON_1"]
        p.soap = soap
        assert hub.players["sonos:RINCON_1"]["kind"] == "sonos"
        p.handle({"action": "load", "queue_index": 0, "position": 0, "autoplay": True})
        set_uri = next(a for n, a in calls if n == "SetAVTransportURI")
        assert set_uri["CurrentURI"].startswith("http://192.168.1.10:8413/s/1/") and "One &amp; Two" in set_uri["CurrentURIMetaData"]
        assert ("Play", {"InstanceID": 0, "Speed": 1}) in calls and not p.paused
        p.handle({"action": "volume", "volume": 0.25})
        assert ("SetVolume", {"InstanceID": 0, "Channel": "Master", "DesiredVolume": 25}) in calls
        p.handle({"action": "seek", "position": 65})
        assert calls[-1][1]["Target"] == "0:01:05"
        time.sleep(2.5)  # one poll
        assert p.position == 5 and p.volume == 0.3
        m.discover_fn = lambda: []
        m.scan()
        assert "sonos:RINCON_1" not in hub.players
    finally:
        s.local_ip_for = orig
        m.stop()


def test_sonos_refuses_public_addresses():
    from notracktunes.sonos import SonosError, _http
    with pytest.raises(SonosError):
        _http("http://8.8.8.8:1400/x")


def test_watch_folders_picks_up_new_files(tmp_path, lib):
    from notracktunes.watch import Watcher
    db = Database(":memory:")
    scan_library(db, (lib,))
    changed = threading.Event()
    w = Watcher((lib,), lambda: (scan_library(db, (lib,)), changed.set()), interval=0.2, settle=0.2)
    w.interval = 0.2
    w.start()
    try:
        time.sleep(0.4)
        make_wav(lib / "new" / "n.wav", "Brand new")
        assert changed.wait(5)
        assert db.execute("SELECT 1 FROM tracks WHERE title = 'Brand new'")
    finally:
        w.stop()
