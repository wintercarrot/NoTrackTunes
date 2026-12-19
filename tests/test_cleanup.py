"""Library cleanup on a deliberately messy library: junk, broken files, duplicates across folders,
playlists in several formats (relative, Windows and file:// paths) that are the same playlist, untagged
files, scattered folders."""

import time
from pathlib import Path

from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config, Features
from notracktunes.db import Database
from notracktunes.playlist_io import parse, parse_itunes
from notracktunes.scanner import scan_library
from test_engine import make_wav


def messy(root: Path) -> Path:
    make_wav(root / "Downloads" / "one.wav", "One", "Art", "Alb", "1")
    make_wav(root / "old stuff" / "copy of one.wav", "One", "Art", "Alb", "1")          # duplicate
    make_wav(root / "Downloads" / "two.wav", "Two", "Art", "Alb", "2")
    make_wav(root / "misc" / "03 - Art - Three.wav")                                   # untagged
    (root / "misc" / ".DS_Store").write_bytes(b"\0")
    (root / "Downloads" / "._one.wav").write_bytes(b"\0\0")
    (root / "Downloads" / "song.part").write_bytes(b"\0")
    (root / "misc" / "bad.mp3").write_bytes(b"ID3\x04\x00\x00\xff\xff\xff\xff garbage")
    # the same playlist three times, in three formats and path styles
    (root / "Downloads" / "Party.m3u").write_text("#EXTM3U\none.wav\n../misc/03 - Art - Three.wav\n")
    (root / "Party (1).pls").write_text("[playlist]\nFile1=C:\\Users\\me\\Music\\old stuff\\copy of one.wav\n"
                                        "File2=D:\\Music\\Downloads\\two.wav\nNumberOfEntries=2\n")
    (root / "party.xspf").write_text('<?xml version="1.0"?><playlist xmlns="http://xspf.org/ns/0/"><trackList>'
                                     f'<track><location>file://{(root / "Downloads" / "two.wav").as_posix()}</location></track>'
                                     '<track><title>Gone Song</title><creator>Nobody</creator></track></trackList></playlist>')
    return root


def wait(c, state):
    for _ in range(200):
        st = c.get("/api/library/cleanup").json()
        if st["state"] in (state, "error"):
            return st
        time.sleep(0.05)
    raise AssertionError(st)


def test_cleanup_end_to_end(tmp_path):
    root = messy((tmp_path / "music").resolve())
    db = Database(":memory:")
    scan_library(db, (root,))
    cfg = Config(library_paths=(root,), data_dir=tmp_path / "data", features=Features(watch_folders=False))
    c = TestClient(create_app(cfg, db))

    assert c.post("/api/library/cleanup/scan", json={}).status_code == 200
    st = wait(c, "ready")
    assert st["state"] == "ready", st
    plan = st["plan"]
    assert {j["rel"] for j in plan["junk"]} == {"misc/.DS_Store", "Downloads/._one.wav", "Downloads/song.part"}
    assert [b["rel"] for b in plan["broken"]] == ["misc/bad.mp3"]
    assert len(plan["duplicates"]) == 1
    pls = plan["playlists"]
    assert len(pls) == 1 and pls[0]["merged"] == 3, pls          # Party.m3u + Party (1).pls + party.xspf
    assert pls[0]["songs"] == 3 and pls[0]["missing"] == 1
    fix = next(f for f in plan["tags"] if f["rel"] == "misc/03 - Art - Three.wav")
    assert fix["changes"]["tracknumber"][1] == "3" and fix["changes"]["artist"][1] == "Art" and fix["changes"]["title"][1] == "Three"
    assert any(f["changes"].get("albumartist") == [None, "Art"] for f in plan["tags"])
    assert any(o["new_rel"] == "Art/Alb/01 One.wav" for o in plan["organize"])

    r = c.post("/api/library/cleanup/apply", json={"steps": {}, "write_playlists": True, "trash_playlist_files": True})
    assert r.status_code == 200, r.text
    st = wait(c, "done")
    assert st["state"] == "done", st
    res = st["result"]
    assert res["duplicates"] == 1 and res["playlists"] == 1 and res["moved"] >= 3, res

    # tidy folders, nothing deleted (all in the trash), empty folders gone
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and ".notracktunes-trash" not in p.parts)
    assert files == ["Art/Alb/01 One.wav", "Art/Alb/02 Two.wav", "Art/Unknown album/03 Three.wav", "Playlists/Party.m3u8"], files
    assert not (root / "misc").exists() and not (root / "old stuff").exists()
    trash = {t["relpath"] for t in c.get("/api/dedupe/trash").json()} if c.get("/api/dedupe/trash").status_code == 200 else set()
    assert len(list((root / ".notracktunes-trash").rglob("*.*"))) >= 7   # 3 junk, 1 broken, 1 dupe, 3 playlist files

    # one playlist, no repeats, the duplicate's entry points at the copy that stayed, missing song remembered
    p = next(x for x in c.get("/api/playlists").json() if x["name"] == "Party")
    full = c.get(f"/api/playlists/{p['id']}").json()
    assert sorted(t["title"] for t in full["tracks"]) == ["One", "Three", "Two"]
    assert [m["title"] for m in full["missing"]] == ["Gone Song"]
    m3u = (root / "Playlists" / "Party.m3u8").read_text()
    assert "../Art/Alb/01 One.wav" in m3u

    # undo is there: renames batch + tag batch
    assert c.get("/api/library/renames").json()[0]["files"] >= 3


def test_more_playlist_formats():
    items, name = parse("Mix.wpl", b'<?wpl version="1.0"?><smil><head><title>My Mix</title></head><body><seq>'
                                   b'<media src="..\\Music\\A\\b.mp3"/><media src="http://x/stream"/></seq></body></smil>')
    assert name == "My Mix" and [i["path"] for i in items] == ["..\\Music\\A\\b.mp3"]
    items, _ = parse("x.asx", b'<ASX version="3.0"><Entry><Ref HREF="file:///C:/Music/a%20b.wma"/></Entry></ASX>')
    assert items[0]["path"] == "C:/Music/a b.wma"
    import plistlib
    lib = {"Major Version": 1, "Tracks": {"1": {"Name": "Song", "Artist": "A", "Total Time": 200000,
                                                "Location": "file:///Users/x/Music/A/Song.m4a"}},
           "Playlists": [{"Name": "Library", "Master": True, "Playlist Items": [{"Track ID": 1}]},
                         {"Name": "Road trip", "Playlist Items": [{"Track ID": 1}]}]}
    lists = parse_itunes(plistlib.dumps(lib))
    assert [n for n, _ in lists] == ["Road trip"] and lists[0][1][0]["duration"] == 200.0


def test_unplayable_formats_are_streamed_as_flac(tmp_path):
    import subprocess
    import imageio_ffmpeg
    root = (tmp_path / "music").resolve()
    wav = make_wav(tmp_path / "src.wav", "S", "A", "B", "1")
    root.mkdir()
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-i", str(wav), str(root / "song.aiff")], check=True)
    db = Database(":memory:")
    scan_library(db, (root,))
    c = TestClient(create_app(Config(library_paths=(root,), data_dir=tmp_path / "data",
                                     features=Features(watch_folders=False)), db))
    tid = db.execute("SELECT id FROM tracks")[0]["id"]
    r = c.get(f"/api/tracks/{tid}/stream")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/flac" and r.content[:4] == b"fLaC"
    assert c.get(f"/api/tracks/{tid}/stream", headers={"Range": "bytes=0-3"}).status_code == 206   # seeking works
    assert (root / "song.aiff").is_file()   # the original is untouched


def test_big_playlist_does_not_swallow_the_others(tmp_path):
    root = (tmp_path / "music").resolve()
    for i in range(6):
        make_wav(root / "a" / f"s{i}.wav", f"S{i}", "Art", "Alb", str(i + 1))
    (root / "m4a.m3u").write_text("".join(f"a/s{i}.wav\n" for i in range(6)))     # "everything" export
    (root / "Party.m3u8").write_text("a/s0.wav\na/s1.wav\n")
    (root / "Chill.m3u").write_text("a/s2.wav\na/s3.wav\na/s4.wav\n")
    db = Database(":memory:")
    scan_library(db, (root,))
    cfg = Config(library_paths=(root,), data_dir=tmp_path / "data", features=Features(watch_folders=False))
    c = TestClient(create_app(cfg, db))
    c.post("/api/library/cleanup/scan", json={})
    pls = {p["name"]: p for p in wait(c, "ready")["plan"]["playlists"]}
    assert set(pls) == {"m4a", "Party", "Chill"}
    assert pls["Party"]["songs"] == 2 and pls["Chill"]["songs"] == 3


def test_choose_cover_image_and_album_names(tmp_path):
    from notracktunes.bulk import _clean_album
    assert _clean_album("Abbey Road (Remastered 2009)") == "Abbey Road"
    assert _clean_album("The Wall CD1") == "The Wall"
    root = (tmp_path / "music").resolve()
    make_wav(root / "Art" / "Alb" / "01.wav", "One", "Art", "Alb", "1")
    db = Database(":memory:")
    scan_library(db, (root,))
    c = TestClient(create_app(Config(library_paths=(root,), data_dir=tmp_path / "d",
                                     features=Features(watch_folders=False)), db))
    assert c.get("/api/albums/cover", params={"album": "Alb"}).status_code == 404
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    assert c.put("/api/albums/cover", params={"album": "Alb", "artist": "Art"}, content=b"not an image").status_code == 415
    assert c.put("/api/albums/cover", params={"album": "Alb", "artist": "Art"}, content=png).json() == {"saved": "cover.png"}
    assert (root / "Art" / "Alb" / "cover.png").exists()
    assert c.get("/api/albums/cover", params={"album": "Alb"}).status_code == 200


def test_music_app_kinds_compilations_audiobooks_empty_and_itc_covers(tmp_path):
    import plistlib
    from notracktunes import itunes
    root = (tmp_path / "music").resolve()
    media = root / "iTunes Media"
    for i, art in enumerate(["A", "B", "C"]):
        make_wav(media / "Music" / "Comp" / f"{i:02} s.wav", f"S{i}", art, "Hits", str(i + 1))
    make_wav(media / "Music" / "Solo" / "x.wav", "X", "Solo", "Lone", "1")
    (media / "Mobile Applications").mkdir(parents=True)
    (media / "Mobile Applications" / "game.ipa").write_bytes(b"PK")
    (media / "Tones").mkdir()
    (media / "Tones" / "ring.m4r").write_bytes(b"\0")
    (root / "iTunes Library.itl").write_bytes(b"hdfm")
    (root / "old" / "deep" / "er").mkdir(parents=True)
    (root / "old" / "deep" / ".DS_Store").write_bytes(b"\0")
    (root / "old" / "Folder.DS_Store").write_bytes(b"\0")
    # artwork cache + Library.xml mapping the persistent id to the Solo song
    jpg = b"\xff\xd8\xff\xe0" + b"\0" * 200 + b"\xff\xd9"
    itc = root / "Album Artwork" / "Cache" / "AAAABBBBCCCCDDDD" / "00" / "AAAABBBBCCCCDDDD-1111222233334444.itc"
    itc.parent.mkdir(parents=True)
    itc.write_bytes(struct_itc(jpg))
    assert itunes.itc_image(itc.read_bytes()) == jpg
    xml = {"Tracks": {"1": {"Track ID": 1, "Persistent ID": "1111222233334444", "Name": "X",
                            "Location": (media / "Music" / "Solo" / "x.wav").as_uri()}}, "Playlists": []}
    (root / "iTunes Music Library.xml").write_bytes(plistlib.dumps(xml, fmt=plistlib.FMT_XML))

    db = Database(":memory:")
    scan_library(db, (root,))
    cfg = Config(library_paths=(root,), data_dir=tmp_path / "data", features=Features(watch_folders=False))
    c = TestClient(create_app(cfg, db))
    c.post("/api/library/cleanup/scan", json={})
    plan = wait(c, "ready")["plan"]
    assert plan["music_app"]["found"]
    assert {k["new_rel"] for k in plan["kinds"]} == {"Apps/game.ipa", "Ringtones/ring.m4r"}
    assert {o["new_rel"] for o in plan["organize"]} >= {"Compilations/Hits/01 S0.wav", "Solo/Lone/01 X.wav"}
    assert [e["rel"] for e in plan["empty"]] == ["old"]
    assert "old/Folder.DS_Store" in {j["rel"] for j in plan["junk"]}
    assert [x["rel"] for x in plan["itunes_covers"]] == ["iTunes Media/Music/Solo"]

    # Still using Music.app: nothing moves, even if the steps are sent
    c.post("/api/library/cleanup/apply", json={"steps": {"organize": True, "kinds": True, "empty": True,
                                                         "itunes_covers": True}, "keep_music_app": True})
    res = wait(c, "done")["result"]
    assert res["moved"] == 0 and res["kinds"] == 0 and res["itunes_covers"] == 1 and res["empty_dirs"] == 3
    assert (media / "Mobile Applications" / "game.ipa").exists()
    assert (media / "Music" / "Solo" / "cover.jpg").read_bytes() == jpg
    assert (root / "iTunes Library.itl").exists() and itc.exists()

    # Moved away from Music.app: now it sorts
    c.post("/api/library/cleanup/scan", json={})
    wait(c, "ready")
    c.post("/api/library/cleanup/apply", json={"steps": {"organize": True, "kinds": True, "duplicates": False}})
    res = wait(c, "done")["result"]
    assert res["kinds"] == 2 and (root / "Apps" / "game.ipa").exists()
    assert (root / "Compilations" / "Hits" / "03 S2.wav").exists(), sorted(str(p.relative_to(root)) for p in root.rglob("*.wav"))
    assert (root / "Solo" / "Lone" / "cover.jpg").exists()           # the saved cover moved along
    assert (root / "iTunes Library.itl").exists() and itc.exists()   # Music.app's own files stay


def struct_itc(img: bytes) -> bytes:
    import struct
    head = struct.pack(">I", 16) + b"itch" + b"\0" * 8
    body = b"\0" * 20 + img
    return head + struct.pack(">I", 8 + len(body)) + b"item" + body
