import time

import pytest
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config, ConfigError, Features, load_config
from notracktunes.db import Database
from notracktunes.listenbrainz import (ListenBrainzError, Recommender, Scrobbler, _norm,
                                       should_scrobble, track_metadata)
from notracktunes.scanner import scan_library
from test_engine import make_wav

PL_ID = "11111111-2222-3333-4444-555555555555"
REC_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class FakeLB:
    def __init__(self, fail=None):
        self.submitted, self.fail, self.validated = [], fail, 0

    def validate_token(self):
        self.validated += 1
        return "tester"

    def submit(self, listen_type, listens):
        if self.fail:
            err = self.fail.pop(0) if isinstance(self.fail, list) else self.fail
            if err:
                raise ListenBrainzError(err)
        self.submitted.append((listen_type, listens))

    def created_for(self, user):
        return {"playlists": [{"playlist": {"identifier": f"https://listenbrainz.org/playlist/{PL_ID}",
                                            "title": "Weekly Jams for tester", "date": "2026-12-14T00:00:00"}},
                              {"playlist": {"identifier": "../../etc", "title": "bad"}}]}

    def playlist(self, mbid):
        return {"playlist": {"title": "Weekly Jams", "track": [
            {"title": "First (Remastered 2011)", "creator": "Alpha & Friends", "identifier": ["https://musicbrainz.org/recording/" + "f" * 8 + "-ffff-ffff-ffff-" + "f" * 12]},
            {"title": "Unknown Song", "creator": "Nobody", "identifier": f"https://musicbrainz.org/recording/{REC_ID}"},
        ]}}


TRACK = {"id": 1, "title": "Song", "artist": "Band", "album": "LP", "duration": 300.0, "track_no": 2,
         "mb_recording_id": REC_ID}


def test_threshold():
    assert not should_scrobble(100, 300)
    assert should_scrobble(150, 300)       # half
    assert should_scrobble(240, 1200)      # 4 minutes cap
    assert not should_scrobble(200, None)  # unknown duration -> 4 min
    assert not should_scrobble(0, 10)


def test_metadata_requires_artist_and_title():
    assert track_metadata({**TRACK, "artist": None}) is None
    md = track_metadata(TRACK)
    assert md["additional_info"]["recording_mbid"] == REC_ID and md["additional_info"]["duration_ms"] == 300000
    assert track_metadata({**TRACK, "mb_recording_id": "not-a-uuid"})["additional_info"].get("recording_mbid") is None


def test_offline_queue_then_flush():
    db = Database(":memory:")
    lb = FakeLB(fail=["Couldn't reach ListenBrainz", None])
    s = Scrobbler(db, lb)
    assert s.record(TRACK, 160, time.time() - 200)
    assert not s.record(TRACK, 10)
    assert s.flush() == 0 and s.pending() == 1 and "reach" in s.last_error  # offline: kept
    assert s.flush() == 1 and s.pending() == 0
    kind, listens = lb.submitted[0]
    assert kind == "single" and listens[0]["track_metadata"]["track_name"] == "Song"


def test_batch_uses_import_and_bad_listen_dropped():
    db = Database(":memory:")
    lb = FakeLB(fail=["ListenBrainz request failed (HTTP 400)", "ListenBrainz request failed (HTTP 400)", None])
    s = Scrobbler(db, lb)
    s.record(TRACK, 200); s.record({**TRACK, "title": "Other"}, 200)
    s.flush()
    assert s.pending() == 0  # first rejected individually, second sent
    assert [l[0]["track_metadata"]["track_name"] for _, l in lb.submitted] == ["Other"]


def test_invalid_token_stops_sending():
    class BadToken(FakeLB):
        def validate_token(self):
            raise ListenBrainzError("ListenBrainz token is invalid.")
    s = Scrobbler(Database(":memory:"), BadToken())
    s.record(TRACK, 200)
    assert s.flush() == 0 and s.auth_failed and s.pending() == 1


def test_matching(tmp_path):
    lib = (tmp_path / "music").resolve()
    make_wav(lib / "a.wav", "First", "Alpha")
    db = Database(":memory:"); scan_library(db, (lib,))
    r = Recommender(db, FakeLB(), "tester")
    assert [p["id"] for p in r.playlists()] == [PL_ID]  # bad identifier filtered
    pl = r.playlist(PL_ID)
    assert pl["tracks"][0]["local"]["title"] == "First"   # fuzzy: "(Remastered)" + "& Friends"
    assert pl["tracks"][1]["local"] is None
    with pytest.raises(ListenBrainzError):
        r.playlist("../../etc/passwd")


def test_norm_keeps_non_latin():
    assert _norm("夜に駆ける") == "夜に駆ける" and _norm("Héroes (Live)") == "heroes"


def test_config_requires_credentials(tmp_path):
    with pytest.raises(ConfigError, match="token"):
        load_config(tmp_path / "x.toml", env={"NTT_FEATURE_SCROBBLING": "1"})
    with pytest.raises(ConfigError, match="user"):
        load_config(tmp_path / "x.toml", env={"NTT_FEATURE_RECOMMENDATIONS": "1"})
    with pytest.raises(ConfigError):
        load_config(tmp_path / "x.toml", env={"NTT_FEATURE_RECOMMENDATIONS": "1", "NTT_LISTENBRAINZ_USER": "../x"})
    cfg = load_config(tmp_path / "x.toml", env={"NTT_FEATURE_SCROBBLING": "1", "NTT_LISTENBRAINZ_TOKEN": "tok"})
    assert "tok" not in repr(cfg)  # secret not in logs/reprs


def _client(tmp_path, features, lb):
    lib = (tmp_path / "music").resolve()
    make_wav(lib / "a.wav", "First", "Alpha")
    cfg = Config(library_paths=(lib,), data_dir=tmp_path / "d", features=features,
                 listenbrainz_token="secret-token-value", listenbrainz_user="tester")
    return TestClient(create_app(cfg, Database(":memory:"), lb_client=lb))


def test_toggles_are_independent(tmp_path):
    lb = FakeLB()
    with _client(tmp_path, Features(recommendations=True), lb) as c:
        c.post("/api/library/scan")
        assert c.get("/api/recommendations/playlists").json()["user"] == "tester"
        assert c.post("/api/listens", json={"track_id": 1, "played_seconds": 999}).status_code in (404, 405)
        assert lb.submitted == []  # recs never send listening data

    lb2 = FakeLB()
    with _client(tmp_path / "b", Features(scrobbling=True), lb2) as c:
        c.post("/api/library/scan")
        assert c.get("/api/recommendations/playlists").status_code == 404
        assert c.post("/api/listens", json={"track_id": 1, "played_seconds": 0.5}).json()["accepted"] is True
        for _ in range(100):
            if any(k != "playing_now" for k, _ in lb2.submitted):
                break
            time.sleep(0.02)
        assert any(k == "single" for k, _ in lb2.submitted)
        status = c.get("/api/listens/status").json()
        assert "secret-token-value" not in str(status) and status["user"] == "tester"


def test_everything_off_by_default(tmp_path):
    lib = (tmp_path / "music").resolve(); lib.mkdir(parents=True)
    c = TestClient(create_app(Config(library_paths=(lib,), data_dir=tmp_path / "d"), Database(":memory:")))
    for path in ("/api/recommendations/playlists", "/api/listens/status"):
        assert c.get(path).status_code == 404
