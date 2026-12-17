"""Two real engines: B (with music, HTTPS + pairing) and A (empty) linked to B."""
import socket
import threading
import time
import urllib.parse

import pytest
import uvicorn
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config
from notracktunes.db import Database
from notracktunes.pairing import generate_cert
from notracktunes.scanner import scan_library
from test_engine import make_wav

TOKEN = "owner-token-0123456789"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


@pytest.fixture
def device_b(tmp_path):
    music = tmp_path / "b-music"
    make_wav(music / "Artist" / "Album" / "one.wav", title="One", artist="Artist", album="Album")
    make_wav(music / "Artist" / "Album" / "two.wav", title="Two", artist="Artist", album="Album")
    (music / "Artist" / "Album" / "one.lrc").write_text("[00:00.50]Linked line\n")
    cert, key = generate_cert(tmp_path / "b-tls")
    port = _free_port()
    cfg = Config(library_paths=(music,), data_dir=tmp_path / "b-data", api_token=TOKEN, tls_cert=cert, tls_key=key,
                 https_port=8412)
    db = Database(tmp_path / "b.db"); scan_library(db, (music,))
    app = create_app(cfg, db)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           ssl_certfile=str(cert), ssl_keyfile=str(key)))
    t = threading.Thread(target=server.run, daemon=True); t.start()
    for _ in range(100):
        if server.started: break
        time.sleep(0.05)
    # Pair "A" on B (as you would from B's settings page) and point the link at the test port.
    b = TestClient(app, client=("127.0.0.1", 5000))
    link = b.post("/api/pairing", json={"name": "Computer A"}, headers={"Authorization": f"Bearer {TOKEN}"}).json()["link"]
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(link).query)); q["u"] = f"https://127.0.0.1:{port}"
    yield "notracktunes://pair?" + urllib.parse.urlencode(q), q
    server.should_exit = True; t.join(5)


def _a(tmp_path):
    music = tmp_path / "a-music"; music.mkdir()
    db = Database(":memory:")
    return TestClient(create_app(Config(library_paths=(music,), data_dir=tmp_path / "a-data"), db)), music, db


def test_link_stream_and_copy(tmp_path, device_b):
    link, _ = device_b
    a, music, db = _a(tmp_path)
    r = a.post("/api/links", json={"name": "Laptop B", "link": link})
    assert r.status_code == 201, r.text
    assert r.json()["tracks"] == 2
    lid = r.json()["id"]
    tracks = a.get(f"/api/links/{lid}/tracks").json()
    assert sorted(t["title"] for t in tracks) == ["One", "Two"] and not any(t["have"] for t in tracks)
    s = a.get(f"/api/links/{lid}/tracks/{tracks[0]['id']}/stream", headers={"Range": "bytes=0-9"})
    assert s.status_code == 206 and len(s.content) == 10
    job = a.post(f"/api/links/{lid}/copy", json={"track_ids": None}).json()["job"]
    for _ in range(100):
        j = a.get("/api/links").json()["jobs"][0]
        if not j["running"]: break
        time.sleep(0.05)
    assert j["done"] == 2 and j["failed"] == 0
    files = sorted(p.name for p in (music / "Linked" / "Laptop B").rglob("*.wav"))
    assert files == ["One.wav", "Two.wav"]
    assert all(t["have"] for t in a.get(f"/api/links/{lid}/tracks").json())
    # copying again skips what's already here
    a.post(f"/api/links/{lid}/copy", json={"track_ids": None})
    time.sleep(0.3)
    assert a.get("/api/links").json()["jobs"][-1]["total"] == 0


def test_wrong_pin_never_sends_token(tmp_path, device_b):
    _, q = device_b
    q = {**q, "fp": "A" * 43 + "="}
    a, _, _ = _a(tmp_path)
    r = a.post("/api/links", json={"name": "x", "link": "notracktunes://pair?" + urllib.parse.urlencode(q)})
    assert r.status_code == 502 and "certificate" in r.json()["detail"]
    assert a.post("/api/links", json={"name": "x", "link": "https://example.com"}).status_code == 422


def test_linked_lyrics(tmp_path, device_b):
    a, _, _ = _a(tmp_path)
    lid = a.post("/api/links", json={"name": "B", "link": device_b[0]}).json()["id"]
    ids = {t["title"]: t["id"] for t in a.get(f"/api/links/{lid}/tracks").json()}
    assert a.get(f"/api/links/{lid}/tracks/{ids['One']}/lyrics").json()["synced"][0]["line"] == "Linked line"
    assert a.get(f"/api/links/{lid}/tracks/{ids['Two']}/lyrics").status_code == 404
