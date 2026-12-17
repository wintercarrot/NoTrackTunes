import io
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config, ConfigError, Features, load_config
from notracktunes.db import Database
from notracktunes.scanner import scan_library
from notracktunes.sync import StateSync, Syncthing
from test_engine import make_wav

SONGS = ["A/one.wav", "A/two.wav", "B/three.wav", "B/four.wav"]


class Device:
    """One device: its own DB and library copy, sharing `shared` (what Syncthing would carry)."""

    def __init__(self, tmp, name, shared, songs=SONGS):
        self.lib = (tmp / name / "music").resolve()
        for s in songs:
            make_wav(self.lib / s, title=s)
        self.data = tmp / name / "data"
        self.db = Database(":memory:")
        scan_library(self.db, (self.lib,))
        self.shared = shared
        self.client = TestClient(create_app(
            Config(library_paths=(self.lib,), data_dir=self.data, features=Features(sync=True),
                   sync_dir=shared, device_name=name), self.db))
        self.sync: StateSync = self._sync()

    def _sync(self):
        return self.client.app.state.sync

    def ids(self, *rel):
        return [self.db.execute("SELECT id FROM tracks WHERE path = ?", (str(self.lib / r),))[0]["id"] for r in rel]

    def tick(self):
        self.sync.tick()

    def playlists(self):
        return {p["name"]: [t["title"] for t in self.client.get(f"/api/playlists/{p['id']}").json()["tracks"]]
                for p in self.client.get("/api/playlists").json()}


@pytest.fixture
def pair(tmp_path):
    shared = tmp_path / "shared"
    a = Device(tmp_path, "laptop", shared)
    b = Device(tmp_path, "phone", shared)
    return a, b


def test_playlist_propagates(pair):
    a, b = pair
    p = a.client.post("/api/playlists", json={"name": "Road trip"}).json()
    a.client.put(f"/api/playlists/{p['id']}/tracks", json={"track_ids": a.ids("A/one.wav", "B/three.wav")})
    a.tick(); b.tick()
    assert b.playlists() == {"Road trip": ["A/one.wav", "B/three.wav"]}


def test_concurrent_offline_edits_merge(pair):
    a, b = pair
    p = a.client.post("/api/playlists", json={"name": "Mix"}).json()
    a.client.put(f"/api/playlists/{p['id']}/tracks", json={"track_ids": a.ids("A/one.wav")})
    a.tick(); b.tick()
    pb = b.client.get("/api/playlists").json()[0]["id"]
    # Both offline: each appends a different track, and A renames.
    a.client.post(f"/api/playlists/{p['id']}/tracks", json={"track_ids": a.ids("A/two.wav")})
    a.client.patch(f"/api/playlists/{p['id']}", json={"name": "Mix 2"})
    b.client.post(f"/api/playlists/{pb}/tracks", json={"track_ids": b.ids("B/four.wav")})
    a.tick(); b.tick(); a.tick()
    pa_, pb_ = a.playlists(), b.playlists()
    assert pa_ == pb_  # converged
    assert sorted(pa_["Mix 2"]) == ["A/one.wav", "A/two.wav", "B/four.wav"]  # nothing lost


def test_delete_propagates_and_stays_deleted(pair):
    a, b = pair
    p = a.client.post("/api/playlists", json={"name": "Temp"}).json()
    a.tick(); b.tick()
    a.client.delete(f"/api/playlists/{p['id']}")
    a.tick(); b.tick()
    assert b.playlists() == {}
    b.tick(); a.tick()
    assert a.playlists() == {}


def test_play_counts_add_up(pair):
    a, b = pair
    [ta] = a.ids("A/one.wav"); [tb] = b.ids("A/one.wav")
    a.client.post("/api/plays", json={"track_id": ta})
    a.client.post("/api/plays", json={"track_id": ta})
    b.client.post("/api/plays", json={"track_id": tb})
    a.tick(); b.tick(); a.tick()
    for dev, tid in ((a, ta), (b, tb)):
        assert dev.db.execute("SELECT plays FROM tracks WHERE id = ?", (tid,))[0]["plays"] == 3


def test_files_not_yet_synced_are_preserved(tmp_path):
    shared = tmp_path / "shared"
    a = Device(tmp_path, "laptop", shared)
    b = Device(tmp_path, "phone", shared, songs=SONGS[1:])  # phone lacks A/one.wav (still syncing)
    p = a.client.post("/api/playlists", json={"name": "P"}).json()
    a.client.put(f"/api/playlists/{p['id']}/tracks", json={"track_ids": a.ids("A/one.wav", "A/two.wav")})
    a.tick(); b.tick()
    assert b.playlists() == {"P": ["A/two.wav"]}
    pb = b.client.get("/api/playlists").json()[0]["id"]
    b.client.post(f"/api/playlists/{pb}/tracks", json={"track_ids": b.ids("B/three.wav")})  # edit on phone
    b.tick(); a.tick()
    assert a.playlists() == {"P": ["A/one.wav", "A/two.wav", "B/three.wav"]}  # one.wav kept
    # File arrives on the phone -> it shows up after a rescan.
    make_wav(b.lib / "A/one.wav", title="A/one.wav")
    b.client.post("/api/library/scan")
    assert b.playlists() == {"P": ["A/one.wav", "A/two.wav", "B/three.wav"]}


def test_queue_syncs(pair):
    a, b = pair
    a.client.put("/api/queue", json={"track_ids": a.ids("B/three.wav", "A/one.wav"), "current": 1})
    a.tick(); b.tick()
    q = b.client.get("/api/queue").json()
    assert [t["title"] for t in q["tracks"]] == ["B/three.wav", "A/one.wav"] and q["current"] == 1


def test_edits_made_while_sync_off_are_pushed(tmp_path):
    shared = tmp_path / "shared"
    lib = (tmp_path / "solo" / "music").resolve()
    for s in SONGS:
        make_wav(lib / s, title=s)
    db = Database(":memory:")
    scan_library(db, (lib,))
    cfg = dict(library_paths=(lib,), data_dir=tmp_path / "solo" / "data", sync_dir=shared)
    c = TestClient(create_app(Config(**cfg, features=Features(sync=True)), db))
    c = TestClient(create_app(Config(**cfg), db))  # sync turned off
    c.post("/api/playlists", json={"name": "Made offline"})
    TestClient(create_app(Config(**cfg, features=Features(sync=True)), db))  # turned back on
    other = Device(tmp_path, "phone", shared)
    other.tick()
    assert "Made offline" in other.playlists()


def test_corrupt_remote_file_is_skipped(pair):
    a, b = pair
    (a.shared / "garbage.ntt-state").write_bytes(b"\x00\xff not a crdt")
    a.client.post("/api/playlists", json={"name": "OK"})
    a.tick(); b.tick()
    assert "OK" in b.playlists()
    assert "garbage" in (b.sync.last_error or "")


def test_state_files_single_writer(pair):
    a, b = pair
    a.tick(); b.tick()
    names = sorted(f.name for f in a.shared.iterdir())
    assert names == sorted([f"{a.sync.device_id}.ntt-state", f"{b.sync.device_id}.ntt-state"])
    status = b.client.get("/api/sync/status").json()
    assert {d["name"] for d in status["devices"]} == {"laptop", "phone"}


def test_sync_off_by_default_and_dir_hidden_from_scan(tmp_path):
    lib = (tmp_path / "music").resolve()
    make_wav(lib / "x.wav", title="x")
    (lib / ".notracktunes").mkdir()
    (lib / ".notracktunes" / "fake.wav").write_bytes(b"")
    c = TestClient(create_app(Config(library_paths=(lib,), data_dir=tmp_path / "d"), Database(":memory:")))
    assert c.get("/api/sync/status").status_code == 404
    assert c.post("/api/library/scan").json()["added"] == 1


def test_syncthing_url_must_be_local_or_https(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "x", env={"NTT_SYNCTHING_URL": "http://192.168.1.5:8384"})
    load_config(tmp_path / "x", env={"NTT_SYNCTHING_URL": "https://nas.local:8384"})


def test_syncthing_overview(tmp_path):
    lib = (tmp_path / "music").resolve(); lib.mkdir()
    responses = {
        "/rest/system/status": {"myID": "ME"},
        "/rest/system/connections": {"connections": {"PHONE": {"connected": True}}},
        "/rest/config/devices": [{"deviceID": "ME", "name": "laptop"}, {"deviceID": "PHONE", "name": "phone"}],
        "/rest/config/folders": [{"id": "music", "path": str(lib), "devices": [{"deviceID": "ME"}, {"deviceID": "PHONE"}]}],
        "/rest/db/status": {"state": "idle", "needFiles": 0, "sequence": 5},
    }
    seen = []

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def opener(req, timeout):
        seen.append((req.full_url, req.get_header("X-api-key")))
        return Resp(json.dumps(responses[req.full_url.split("127.0.0.1:8384")[1].split("?")[0]]).encode())

    st = Syncthing("http://127.0.0.1:8384", "KEY", opener=opener)
    o = st.overview((lib,), lib / ".notracktunes")
    assert o["devices"] == [{"name": "phone", "connected": True}]
    assert o["folders"][0]["state"] == "idle" and o["folders"][0]["devices"] == ["phone"]
    assert all(k == "KEY" for _, k in seen)
    assert Syncthing("http://127.0.0.1:8384", None).overview((lib,), lib) == {"configured": False}


@pytest.mark.parametrize("seed", range(5))
def test_random_concurrent_edits_converge(tmp_path, seed):
    import random
    rng = random.Random(seed)
    shared = tmp_path / "shared"
    devs = [Device(tmp_path, f"d{i}", shared) for i in range(3)]
    for rnd in range(4):
        for d in devs:  # offline edits
            for _ in range(rng.randint(1, 4)):
                pls = d.client.get("/api/playlists").json()
                op = rng.choice(["new", "add", "remove", "rename", "delete", "queue", "play"])
                tid = d.ids(rng.choice(SONGS))
                if op == "new" or not pls:
                    d.client.post("/api/playlists", json={"name": f"p{rng.randint(0, 99)}"})
                elif op == "add":
                    d.client.post(f"/api/playlists/{rng.choice(pls)['id']}/tracks", json={"track_ids": tid})
                elif op == "remove":
                    p = rng.choice(pls)
                    ids = [t["id"] for t in d.client.get(f"/api/playlists/{p['id']}").json()["tracks"]]
                    if ids:
                        ids.pop(rng.randrange(len(ids)))
                    d.client.put(f"/api/playlists/{p['id']}/tracks", json={"track_ids": ids})
                elif op == "rename":
                    d.client.patch(f"/api/playlists/{rng.choice(pls)['id']}", json={"name": f"r{rng.randint(0, 99)}"})
                elif op == "delete":
                    d.client.delete(f"/api/playlists/{rng.choice(pls)['id']}")
                elif op == "queue":
                    d.client.put("/api/queue", json={"track_ids": d.ids(*rng.sample(SONGS, 3)), "current": 1})
                else:
                    d.client.post("/api/plays", json={"track_id": tid[0]})
        order = devs[:]
        rng.shuffle(order)
        for d in order:  # partial sync in random order
            if rng.random() < 0.7:
                d.tick()
    for _ in range(2):  # finally everyone comes online
        for d in devs:
            d.tick()

    def snapshot(d):
        pls = sorted((p["name"], tuple(t["title"] for t in d.client.get(f"/api/playlists/{p['id']}").json()["tracks"]))
                     for p in d.client.get("/api/playlists").json())
        q = d.client.get("/api/queue").json()
        plays = sorted((r["path"].split("/music/")[1], r["plays"]) for r in d.db.execute("SELECT path, plays FROM tracks"))
        return pls, [t["title"] for t in q["tracks"]], q["current"], plays

    snaps = [snapshot(d) for d in devs]
    assert snaps[0] == snaps[1] == snaps[2]
