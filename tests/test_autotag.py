"""Download formats and automatic tagging (no network: MusicBrainz and the cover archive are fakes)."""
import base64
import subprocess

import mutagen
import pytest

from notracktunes import artwork
from notracktunes.autotag import AutoTagger
from notracktunes.config import Config, ConfigError, load_config
from notracktunes.convert import convert
from notracktunes.db import Database
from notracktunes.downloads import DownloadManager
from notracktunes.net import NetError
from notracktunes.providers import DownloadProvider, ProviderError, SearchResult
from notracktunes.providers.ytdlp import YtDlpProvider
from notracktunes.scanner import index_file, read_tags
from notracktunes.tagging import TagFile, TaggingService
from notracktunes.transcode import _ffmpeg
from test_downloads import Recorder

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
CODEC = {".flac": "flac", ".opus": "libopus", ".mp3": "libmp3lame", ".m4a": "aac", ".wav": "pcm_s16le"}


def tone(path, **tags):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([_ffmpeg(), "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=duration=1",
                    "-c:a", CODEC[path.suffix], str(path)], check=True, timeout=60)
    if tags:
        tf = TagFile(path)
        for k, v in tags.items():
            tf.set(k, v)
        tf.save()
    return path


@pytest.mark.parametrize("src,fmt,ext,codec", [
    (".flac", "apple", ".m4a", "alac"), (".opus", "apple", ".m4a", "mp4a"), (".opus", "mp3", ".mp3", None),
    (".flac", "m4a", ".m4a", "mp4a"),
])
def test_convert_keeps_tags_and_cover(tmp_path, src, fmt, ext, codec):
    f = tone(tmp_path / f"a{src}", title="Söng", artist="Band", album="LP")
    assert artwork.embed(f, PNG)
    out = convert(f, fmt)
    assert out.suffix == ext and not f.exists()
    t = read_tags(out)
    assert (t["title"], t["artist"], t["album"]) == ("Söng", "Band", "LP") and 0.9 < t["duration"] < 1.2
    assert artwork.embedded(out) == PNG
    if codec:
        assert mutagen.File(out).info.codec.startswith(codec)


def test_convert_leaves_fitting_files_alone(tmp_path):
    for src, fmt in ((".mp3", "apple"), (".m4a", "apple"), (".m4a", "m4a"), (".mp3", "mp3"), (".opus", "original")):
        f = tone(tmp_path / f"x{src}")
        before = f.read_bytes()
        assert convert(f, fmt) == f and f.read_bytes() == before


def test_ytdlp_prefers_aac_for_apple(tmp_path):
    for fmt, want in (("apple", "bestaudio[ext=m4a]/bestaudio/best"), ("original", "bestaudio/best")):
        rec = Recorder()
        YtDlpProvider(runner=rec).download(SearchResult(provider="ytdlp", ref="dQw4w9WgXcQ", title="x"), tmp_path, fmt)
        argv = rec.calls[0][0]
        assert argv[argv.index("-f") + 1] == want


def test_format_config(tmp_path):
    assert load_config(tmp_path / "none.toml", env={"NTT_DOWNLOAD_FORMAT": "apple"}).download_format == "apple"
    with pytest.raises(ConfigError):
        Config(download_format="exe").validate()


def recording(title="Real Song", artist="Band", length=1000, **kw):
    return {"id": "a" * 36, "score": 100, "title": title, "length": length,
            "artist-credit": [{"name": artist, "artist": {"id": "b" * 36}}],
            "releases": [{"id": "c" * 36, "title": "The Album", "date": "1999-01-02", "release-group": {"id": "d" * 36},
                          "media": [{"position": 1, "track": [{"number": "4"}]}]}], **kw}


class FakeMB:
    def __init__(self, *recs):
        self.recs, self.asked = list(recs), []

    def search_song(self, title, artist, duration, live=False):
        self.asked.append((title, artist, live))
        return self.recs

    def genre(self, *a):
        return "Rock"


class Provider(DownloadProvider):
    name = label = "fake"
    suffix, tags = ".opus", {}

    def search(self, query, limit=20):
        return []

    def download(self, result, dest_dir, fmt="original"):
        return [tone(dest_dir / "Uploader" / f"video{self.suffix}", **self.tags)]


def run(tmp_path, mb, title="Band – Real Song (Official Video)", fetch=lambda url, **kw: (PNG, "image/png"), **tags):
    lib = tmp_path / "lib"; lib.mkdir()
    (tmp_path / "staging").mkdir()
    db = Database(":memory:")
    p = Provider(); p.tags = tags
    tagging = TaggingService(db, (lib.resolve(),), mb)
    m = DownloadManager(db, {"fake": p}, tmp_path / "staging", lib, default_format="apple",
                        tagger=AutoTagger(tagging, fetch))
    job = m.submit(SearchResult(provider="fake", ref="x", title=title, artist="BandVEVO"))
    tid, = m.run_job(job)
    row = dict(db.execute("SELECT * FROM tracks WHERE id = ?", (tid,))[0])
    return row, m.get(job["id"])["note"], tagging, tid


def test_download_is_converted_and_tagged(tmp_path):
    mb = FakeMB(recording(title="Real Song (live)"), recording())
    row, note, tagging, tid = run(tmp_path, mb)
    assert row["format"] == "m4a"
    assert (row["title"], row["artist"], row["album"], row["year"], row["track_no"], row["genre"]) == \
        ("Real Song", "Band", "The Album", 1999, 4, "Rock")
    assert note == "Tagged: Band – Real Song (with cover)" and mb.asked[0] == ("Real Song", "Band", False)
    from pathlib import Path
    assert artwork.embedded(Path(row["path"])) == PNG
    tagging.revert(tagging.history(tid)[0]["id"])  # undoable
    assert tagging.current(tid)["tags"]["album"] is None


@pytest.mark.parametrize("rec", [recording(title="Other"), recording(artist="Tribute Band"), recording(length=60_000),
                                 recording(disambiguation="live, 2001"), recording(title="Real Song (Remix)")])
def test_uncertain_matches_change_nothing(tmp_path, rec):
    row, note, tagging, tid = run(tmp_path, FakeMB(rec))
    assert row["album"] is None and "no certain match" in note and not tagging.history(tid)


def test_prefers_the_original_album():
    from notracktunes.autotag import candidates
    def rel(title, date, *kinds, primary="Album"):
        return {"id": title, "title": title, "date": date, "release-group": {"primary-type": primary, "secondary-types": list(kinds)}}
    recs = [recording(releases=[rel("Hits", "1981", "Compilation"), rel("Single", "1975", primary="Single"), rel("Reissue", "2011"),
                                rel("The Album", "1975-11"), rel("Show", "1970", "Live")])]
    order = [c["tags"]["album"] for c in candidates(recs)]
    assert order[:2] == ["The Album", "Reissue"] and candidates(recs, "Hits")[0]["tags"]["album"] == "Hits"
    assert "live" in next(c for c in candidates(recs) if c["tags"]["album"] == "Show")["note"]


def test_vinyl_track_numbers_are_left_out(tmp_path):
    rec = recording(); rec["releases"][0]["media"][0]["track"][0]["number"] = "B4"
    row, note, _, _ = run(tmp_path, FakeMB(rec))
    assert row["album"] == "The Album" and row["track_no"] is None and note.startswith("Tagged")


def test_song_search_query():
    from notracktunes.tagging import MusicBrainzClient
    urls = []
    c = MusicBrainzClient(min_interval=0)
    c._get = lambda url: urls.append(url) or {}
    c.search_song('A "b"', "C", 100.0)
    from urllib.parse import parse_qs, urlparse
    q = parse_qs(urlparse(urls[0]).query)["query"][0]
    assert q == 'recording:"A \\"b\\"" AND artist:"C" AND status:official AND dur:[90000 TO 110000] AND NOT secondarytype:live'


def test_existing_tags_win(tmp_path):
    mb = FakeMB(recording())
    lib = tmp_path / "lib"; lib.mkdir()
    db = Database(":memory:")
    f = tone(lib / "a.mp3", title="Real Song", artist="Band", album="Best Of")
    tid = index_file(db, f)
    fetched = []
    AutoTagger(TaggingService(db, (lib.resolve(),), mb), lambda url, **k: fetched.append(url)).run(tid, "whatever", None)
    row = db.execute("SELECT * FROM tracks WHERE id = ?", (tid,))[0]
    assert (row["album"], row["track_no"], row["genre"]) == ("Best Of", None, "Rock")
    assert not fetched  # that would be the cover of another album


def test_tagging_problems_never_fail_the_download(tmp_path):
    class Down(FakeMB):
        def search_song(self, *a, **k):
            raise RuntimeError("boom")
    row, note, _, _ = run(tmp_path, Down())
    assert row["id"] and note.startswith("Tags not looked up")


def test_missing_cover_is_fine(tmp_path):
    def fetch(url, **kw):
        raise NetError("404")
    assert run(tmp_path, FakeMB(recording()), fetch=fetch)[1] == "Tagged: Band – Real Song"


def test_restart_while_tagging_does_not_download_again(tmp_path):
    db = Database(":memory:")
    m = DownloadManager(db, {"fake": Provider()}, tmp_path / "s", tmp_path)
    a = m.submit(SearchResult(provider="fake", ref="1", title="A"))["id"]
    b = m.submit(SearchResult(provider="fake", ref="2", title="B"))["id"]
    m._set(a, status="running", track_ids="[7]"); m._set(b, status="running")
    m2 = DownloadManager(db, {"fake": Provider()}, tmp_path / "s", tmp_path)
    assert m2.get(a)["status"] == "done" and m2.get(b)["status"] == "queued"
    with pytest.raises(ProviderError):
        m2.submit(SearchResult(provider="fake", ref="3", title="C"), fmt="exe")
