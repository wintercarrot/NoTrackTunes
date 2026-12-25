import json
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config, ConfigError, Features
from notracktunes.db import Database
from notracktunes.downloads import DownloadManager, validate_staged_file
from notracktunes.providers import DownloadProvider, ProviderError, SearchResult
from notracktunes.providers.ytdlp import YtDlpProvider
from test_engine import make_wav


class FakeProvider(DownloadProvider):
    name = "fake"
    label = "Fake"

    def __init__(self, extra_files=None):
        self.extra = extra_files or {}

    def search(self, query, limit=20):
        return [SearchResult(provider="fake", ref="abc", title=f"{query} song", artist="Someone")]

    def download(self, result, dest_dir: Path, fmt="original"):
        out = make_wav(dest_dir / "Someone" / f"{result.title}.wav", title=result.title, artist="Someone")
        for name, data in self.extra.items():
            (dest_dir / name).write_bytes(data)
        if result.ref == "boom":
            raise ProviderError("network down")
        return [out]


# ---- yt-dlp provider: argv construction is the security boundary ----

class Recorder:
    def __init__(self, stdout=""):
        self.calls, self.stdout = [], stdout

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, 0, self.stdout, "")


def test_ytdlp_search_is_injection_safe(monkeypatch):
    monkeypatch.setenv("SECRET_TOKEN", "hunter2")
    out = json.dumps({"entries": [
        {"id": "dQw4w9WgXcQ", "title": "Good", "channel": "Ch", "duration": 212},
        {"id": "../../etc/passwd", "title": "Bad id"},
    ]})
    rec = Recorder(out)
    results = YtDlpProvider(runner=rec).search("--exec 'rm -rf /' ; $(whoami)")
    argv, kw = rec.calls[0]
    assert kw["shell"] is False
    assert "--ignore-config" in argv
    assert argv[-2] == "--" and argv[-1].startswith("ytsearch20:--exec")  # one argv element, after --
    assert "SECRET_TOKEN" not in kw["env"]
    assert [r.ref for r in results] == ["dQw4w9WgXcQ"]


def test_ytdlp_download_validates_ref(tmp_path):
    rec = Recorder()
    p = YtDlpProvider(runner=rec)
    with pytest.raises(ProviderError):
        p.download(SearchResult(provider="ytdlp", ref="https://evil/x", title="x"), tmp_path)
    assert not rec.calls
    p.download(SearchResult(provider="ytdlp", ref="dQw4w9WgXcQ", title="x"), tmp_path)
    argv = rec.calls[0][0]
    assert argv[-1] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ" and argv[-2] == "--"


# ---- manager ----

def make_manager(tmp_path, provider=None):
    lib = tmp_path / "music"; lib.mkdir(exist_ok=True)
    db = Database(":memory:")
    return DownloadManager(db, {"fake": provider or FakeProvider()}, tmp_path / "staging", lib), db, lib


def test_job_moves_valid_audio_and_indexes(tmp_path):
    evil = {"payload.mp3": b"not really audio", "run.sh": b"#!/bin/sh\n"}
    m, db, lib = make_manager(tmp_path, FakeProvider(evil))
    m.staging_root.mkdir()
    job = m.submit(SearchResult(provider="fake", ref="abc", title="Hello"))
    ids = m.run_job(job)
    assert len(ids) == 1
    assert (lib / "Someone" / "Hello.wav").is_file()
    assert not list(lib.rglob("*.sh")) and not list(lib.rglob("payload*"))  # rejected
    assert db.execute("SELECT title FROM tracks WHERE id = ?", (ids[0],))[0]["title"] == "Hello"
    assert not any(m.staging_root.iterdir())  # staging cleaned
    # second download of same title doesn't overwrite
    m.run_job(job)
    assert (lib / "Someone" / "Hello (1).wav").is_file()


def test_worker_marks_failures(tmp_path):
    m, _, _ = make_manager(tmp_path)
    m.start()
    try:
        ok = m.submit(SearchResult(provider="fake", ref="abc", title="A"))
        bad = m.submit(SearchResult(provider="fake", ref="boom", title="B"))
        for _ in range(100):
            if m.get(bad["id"])["status"] not in ("queued", "running"):
                break
            time.sleep(0.05)
        assert m.get(ok["id"])["status"] == "done"
        assert m.get(bad["id"])["status"] == "failed" and "network down" in m.get(bad["id"])["error"]
    finally:
        m.stop()


def test_duplicate_active_submit_dedupes(tmp_path):
    m, _, _ = make_manager(tmp_path)
    r = SearchResult(provider="fake", ref="abc", title="A")
    assert m.submit(r)["id"] == m.submit(r)["id"]
    assert m.cancel(m.list()[0]["id"])


def test_symlink_rejected(tmp_path):
    staging = tmp_path / "s"; staging.mkdir()
    real = make_wav(tmp_path / "outside.wav")
    (staging / "link.wav").symlink_to(real)
    assert not validate_staged_file(staging / "link.wav", staging)


# ---- config & API gating ----

def test_download_path_must_be_in_library(tmp_path):
    with pytest.raises(ConfigError):
        Config(library_paths=(tmp_path / "music",), download_path=tmp_path / "elsewhere").validate()


def test_download_api_hidden_when_disabled(tmp_path):
    lib = tmp_path / "music"; lib.mkdir()
    c = TestClient(create_app(Config(library_paths=(lib,), data_dir=tmp_path / "d"), Database(":memory:")))
    assert c.get("/api/features").json()["downloads"] is False
    assert c.get("/api/downloads").status_code in (404, 405)
    assert c.post("/api/downloads", json={}).status_code in (404, 405)


def test_download_api_end_to_end(tmp_path):
    lib = tmp_path / "music"; lib.mkdir()
    cfg = Config(library_paths=(lib,), data_dir=tmp_path / "d", features=Features(downloads=True))
    with TestClient(create_app(cfg, Database(":memory:"), providers={"fake": FakeProvider()})) as c:
        assert c.get("/api/downloads/providers").json()[0]["name"] == "fake"
        r = c.get("/api/downloads/search", params={"provider": "fake", "q": "Tune"}).json()[0]
        job = c.post("/api/downloads", json=r).json()
        for _ in range(100):
            job = next(j for j in c.get("/api/downloads").json() if j["id"] == job["id"])
            if job["status"] == "done":
                break
            time.sleep(0.05)
        assert job["status"] == "done"
        assert [t["title"] for t in c.get("/api/tracks").json()] == ["Tune song"]
        assert c.post("/api/downloads", json={**r, "provider": "nope"}).status_code == 422


def test_ytdlp_playlist_argv_and_url_checks():
    from notracktunes.providers.ytdlp import YtDlpProvider
    rec = Recorder(json.dumps({"title": "Mix", "entries": [{"id": "abc", "title": "A - B", "channel": "A", "duration": 100}]}))
    p = YtDlpProvider(runner=rec)
    p._exec.__func__  # exists
    import notracktunes.providers.ytdlp as y
    y_base = y._base_cmd
    y._base_cmd = lambda: ["yt-dlp"]
    try:
        items, name = p.playlist("https://music.youtube.com/playlist?list=PLabcdefghij")
        argv = rec.calls[0][0]
        assert name == "Mix" and items[0]["title"] == "A - B" and "--no-playlist" not in argv
        assert argv[-1] == "https://www.youtube.com/playlist?list=PLabcdefghij" and argv[-2] == "--"
        for bad in ("http://youtube.com/playlist?list=PLabcdefghij", "https://evil.com/playlist?list=PLabcdefghij",
                    "https://youtube.com/watch?v=x", "https://youtube.com/playlist?list=--exec"):
            with pytest.raises(ProviderError):
                p.playlist(bad)
    finally:
        y._base_cmd = y_base


def test_preview_is_relayed_with_ranges(tmp_path, monkeypatch):
    class P(FakeProvider):
        name = "clips"
        calls = 0

        def preview(self, ref):
            P.calls += 1
            return "https://rr1.googlevideo.com/x", "audio/mp4"

    class Resp:
        status = 206
        headers = {"Content-Length": "4", "Content-Range": "bytes 0-3/10"}

        def __init__(self): self.data = [b"abcd", b""]
        def read(self, n): return self.data.pop(0)
        def __enter__(self): return self
        def __exit__(self, *a): pass

    seen = {}

    def fake_open(url, service, headers=None, timeout=20):
        seen["url"], seen["headers"] = url, headers
        return Resp()
    import notracktunes.net as net
    monkeypatch.setattr(net, "open_url", fake_open)
    lib = tmp_path / "lib"; lib.mkdir()
    cfg = Config(library_paths=(lib,), data_dir=tmp_path / "data", features=Features(downloads=True, watch_folders=False))
    with TestClient(create_app(cfg, Database(":memory:"), providers={"clips": P(), "fake": FakeProvider()})) as c:
        assert {p["name"]: p["preview"] for p in c.get("/api/downloads/providers").json()} == {"clips": True, "fake": False}
        r = c.get("/api/downloads/preview", params={"provider": "clips", "ref": "abc"}, headers={"Range": "bytes=0-3"})
        assert r.status_code == 206 and r.content == b"abcd" and r.headers["content-range"] == "bytes 0-3/10"
        assert seen["headers"] == {"Range": "bytes=0-3"} and r.headers["content-type"] == "audio/mp4"
        c.get("/api/downloads/preview", params={"provider": "clips", "ref": "abc"}, headers={"Range": "x; evil"})
        # address reused; odd Range headers are replaced by a capped range from the start
        assert P.calls == 1 and seen["headers"] == {"Range": f"bytes=0-{4 * 1024**2 - 1}"}
        assert c.get("/api/downloads/preview", params={"provider": "clips", "ref": "../x"}).status_code == 422
        assert c.get("/api/downloads/preview", params={"provider": "fake", "ref": "abc"}).status_code == 404
