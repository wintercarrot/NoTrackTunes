import json
import shutil
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from notracktunes.api import create_app
from notracktunes.config import Config, Features
from notracktunes.db import Database
from notracktunes.live import Hub, SnapcastPlayer, _clean_state, clean_command
from test_engine import make_wav
from test_sync import Device


def make_client(tmp_path, **kw):
    lib = (tmp_path / "music").resolve()
    make_wav(lib / "a.wav", "A", "X"); make_wav(lib / "b.wav", "B", "X")
    c = TestClient(create_app(Config(library_paths=(lib,), data_dir=tmp_path / "d", **kw), Database(":memory:")))
    c.post("/api/library/scan")
    return c


def recv_until(ws, pred, n=20):
    for _ in range(n):
        m = json.loads(ws.receive_text())
        if pred(m):
            return m
    raise AssertionError("message not received")


def test_remote_control_and_transfer(tmp_path):
    c = make_client(tmp_path)
    with c.websocket_connect("/api/live?name=Laptop") as laptop, c.websocket_connect("/api/live?name=Phone") as phone:
        me_l = recv_until(laptop, lambda m: m["type"] == "welcome")["player_id"]
        me_p = recv_until(phone, lambda m: m["type"] == "welcome")["player_id"]
        laptop.send_text(json.dumps({"type": "state", "state": {
            "track_id": 1, "title": "A", "position": 42.0, "paused": False, "queue_index": 3, "evil": "<script>"}}))
        players = recv_until(phone, lambda m: m["type"] == "players" and any(
            p["state"].get("title") == "A" for p in m["players"]))["players"]
        lap = next(p for p in players if p["id"] == me_l)
        assert lap["name"] == "Laptop" and "evil" not in lap["state"]

        # Phone controls the laptop.
        phone.send_text(json.dumps({"type": "command", "target": me_l, "action": "pause"}))
        assert recv_until(laptop, lambda m: m["type"] == "command")["action"] == "pause"
        phone.send_text(json.dumps({"type": "command", "target": me_l, "action": "rm -rf"}))  # unknown: dropped

        # Transfer laptop -> phone: laptop pauses, phone loads same index near the same position.
        phone.send_text(json.dumps({"type": "transfer", "source": me_l, "target": me_p}))
        assert recv_until(laptop, lambda m: m["type"] == "command")["action"] == "pause"
        load = recv_until(phone, lambda m: m["type"] == "command")
        assert load["action"] == "load" and load["queue_index"] == 3 and 42 <= load["position"] < 45


def test_ws_rejects_cross_site_and_unauthenticated(tmp_path):
    c = make_client(tmp_path)
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/api/live", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_text()
    tok = "a-long-api-token-123456"
    c2 = make_client(tmp_path / "t", api_token=tok)
    with pytest.raises(WebSocketDisconnect):
        with c2.websocket_connect("/api/live") as ws:
            ws.receive_text()
    c2.post("/api/session", json={"token": tok})
    with c2.websocket_connect("/api/live") as ws:
        assert json.loads(ws.receive_text())["type"] == "welcome"


def test_clean_command_and_state():
    assert clean_command({"action": "load"}) is None  # needs queue_index
    assert clean_command({"action": "volume", "volume": 7}) == {"action": "volume", "volume": 1.0}
    st = _clean_state({"title": "x" * 1000, "position": -5, "volume": 3})
    assert len(st["title"]) == 300 and "position" not in st and st["volume"] == 1.0


def test_position_handoff_syncs(tmp_path):
    shared = tmp_path / "shared"
    a, b = Device(tmp_path, "laptop", shared), Device(tmp_path, "phone", shared)
    ids = a.ids("A/one.wav", "B/three.wav")
    a.client.put("/api/queue", json={"track_ids": ids, "current": 1})
    a.client.put("/api/queue/position", json={"queue_index": 1, "position": 151.5, "track_id": ids[1]})
    a.tick(); b.tick()
    pos = b.client.get("/api/queue").json()["position"]
    assert pos["queue_index"] == 1 and pos["position"] == 151.5 and pos["device"] == "laptop"
    assert pos["track_id"] == b.ids("B/three.wav")[0]


def test_position_without_sync(tmp_path):
    c = make_client(tmp_path)
    ids = [t["id"] for t in c.get("/api/tracks").json()]
    c.put("/api/queue", json={"track_ids": ids, "current": 0})
    c.put("/api/queue/position", json={"queue_index": 0, "position": 12, "track_id": ids[0]})
    assert c.get("/api/queue").json()["position"]["position"] == 12


# ---- multi-room (Snapcast) ----

class FakeSnapserver:
    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0)); self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.received = 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._read, args=(conn,), daemon=True).start()

    def _read(self, conn):
        while data := conn.recv(65536):
            self.received += len(data)


class HubSpy(Hub):
    def __init__(self):
        super().__init__(); self.states = []

    def local_state_changed(self, player):
        self.states.append(player.state())


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_snapcast_streams_pcm_and_pauses(tmp_path):
    srv = FakeSnapserver()
    wav = make_wav(tmp_path / "t.wav")  # 0.1 s of silence
    track = {"id": 1, "title": "T", "duration": 0.1}
    finished = []
    hub = HubSpy()
    p = SnapcastPlayer(hub, get_queue=lambda: [track], track_path=lambda i: wav, port=srv.port,
                       on_finished=finished.append)
    p.handle({"action": "load", "queue_index": 0, "position": 0, "autoplay": True})
    for _ in range(100):
        if finished:
            break
        time.sleep(0.05)
    assert finished == [track]
    assert srv.received >= 0.09 * 48000 * 4  # ~0.1 s of 48 kHz stereo s16
    assert p.state()["queue_index"] == 1 and p.paused  # end of queue -> stops


def test_snapcast_unreachable_reports_error(tmp_path):
    hub = HubSpy()
    wav = make_wav(tmp_path / "t.wav")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    p = SnapcastPlayer(hub, get_queue=lambda: [{"id": 1}], track_path=lambda i: wav, port=port)
    p.handle({"action": "play"})
    for _ in range(60):
        if p.error:
            break
        time.sleep(0.05)
    if shutil.which("ffmpeg"):
        assert "not reachable" in p.error and p.paused


def test_multiroom_player_listed_only_when_enabled(tmp_path):
    c = make_client(tmp_path)
    with c.websocket_connect("/api/live") as ws:
        players = recv_until(ws, lambda m: m["type"] == "players")["players"]
        assert all(p["kind"] == "browser" for p in players)
    c2 = make_client(tmp_path / "m", features=Features(multiroom=True))
    with c2.websocket_connect("/api/live") as ws:
        players = recv_until(ws, lambda m: m["type"] == "players")["players"]
        assert any(p["kind"] == "multiroom" for p in players)


def test_ws_accepts_bearer_token_for_apps(tmp_path):
    tok = "a-long-api-token-123456"
    c = make_client(tmp_path, api_token=tok)
    with c.websocket_connect("/api/live", headers={"Authorization": f"Bearer {tok}"}) as ws:
        assert json.loads(ws.receive_text())["type"] == "welcome"
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/api/live", headers={"Authorization": "Bearer wrong"}) as ws:
            ws.receive_text()
