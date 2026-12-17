import io
import json
import urllib.parse

import pytest

from notracktunes.providers.base import ProviderError
from notracktunes.providers.slskd import SlskdProvider


class FakeSlskd:
    """Just enough of slskd's API for search + download."""

    def __init__(self, downloads, files, finish_state="Completed, Succeeded"):
        self.downloads, self.files, self.finish_state = downloads, files, finish_state
        self.calls, self.polls = [], 0

    def __call__(self, req, timeout=None):
        path = urllib.parse.urlparse(req.full_url).path.removeprefix("/api/v0/")
        assert req.headers.get("X-api-key") == "KEY"
        self.calls.append((req.get_method(), path))
        body = json.loads(req.data) if req.data else None
        if path == "searches" and req.get_method() == "POST":
            out = {"id": "0f1e2d3c-aaaa-bbbb-cccc-1234567890ab"}
        elif path.endswith("/responses"):
            out = [{"username": "slow", "hasFreeUploadSlot": False, "uploadSpeed": 10,
                    "files": [{"filename": "@@music\\Artist\\Album\\01 - Song.mp3", "size": 5, "bitRate": 320, "length": 200}]},
                   {"username": "fast user", "hasFreeUploadSlot": True, "uploadSpeed": 9000,
                    "files": [{"filename": "@@music\\Artist\\Album\\01 - Song.flac", "size": 7, "length": 200},
                              {"filename": "@@music\\Artist\\Album\\cover.jpg", "size": 1}]}]
        elif path.startswith("searches/"):
            out = {"isComplete": True}
        elif path.startswith("transfers/downloads/") and req.get_method() == "POST":
            self.requested = (urllib.parse.unquote(path.rsplit("/", 1)[1]), body)
            out = {}
        elif path.startswith("transfers/downloads/"):
            self.polls += 1
            state = "InProgress" if self.polls < 2 else self.finish_state
            if self.polls == 2 and "Succeeded" in state:
                for rel, data in self.files.items():
                    (self.downloads / rel).parent.mkdir(parents=True, exist_ok=True)
                    (self.downloads / rel).write_bytes(data)
            out = {"directories": [{"files": [{"filename": self.requested[1][0]["filename"], "state": state}]}]}
        else:
            out = {}
        return io.BytesIO(json.dumps(out).encode())


def _p(fake, tmp_path):
    return SlskdProvider("http://127.0.0.1:5030", "KEY", tmp_path / "slskd", opener=fake, sleep=lambda s: None)


def test_search_prefers_free_slot_and_lossless(tmp_path):
    (tmp_path / "slskd").mkdir()
    rs = _p(FakeSlskd(tmp_path / "slskd", {}), tmp_path).search("artist song")
    assert [json.loads(r.ref)["user"] for r in rs] == ["fast user", "slow"]  # no cover.jpg
    assert rs[0].title == "Song" and rs[0].album == "Album" and rs[0].artist == "Artist"


def test_download_moves_file_into_staging(tmp_path):
    dl = tmp_path / "slskd"; dl.mkdir(); stage = tmp_path / "stage"; stage.mkdir()
    fake = FakeSlskd(dl, {"Album/01 - Song.flac": b"flacdata"})
    p = _p(fake, tmp_path)
    r = p.search("x")[0]
    files = p.download(r, stage)
    assert files == [stage / "01 - Song.flac"] and files[0].read_bytes() == b"flacdata"
    assert fake.requested[0] == "fast user"  # username URL-encoded on the way, decoded here


def test_failed_transfer_and_path_escape(tmp_path):
    dl = tmp_path / "slskd"; dl.mkdir(); stage = tmp_path / "stage"; stage.mkdir()
    p = _p(FakeSlskd(dl, {}, finish_state="Completed, Rejected"), tmp_path)
    with pytest.raises(ProviderError, match="Rejected"):
        p.download(p.search("x")[0], stage)
    # A peer's file name can't point outside the slskd folder.
    (tmp_path / "secret.flac").write_bytes(b"x")
    assert p._locate("..\\..\\secret.flac", 0) is None
