import pytest
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.backup import BackupError, build, decrypt, encrypt, restore
from notracktunes.config import Config
from notracktunes.db import Database


def _lib(db, root, rows):
    for i, (path, artist, title) in enumerate(rows, 1):
        db.execute("INSERT INTO tracks (id, path, mtime_ns, size, artist, title, duration) VALUES (?, ?, 0, 0, ?, ?, 200)",
                   (i, str(root / path), artist, title))


def test_encrypt_roundtrip_and_tamper():
    blob = encrypt({"format": "notracktunes-backup", "version": 1, "x": [1, 2]}, "correct horse")
    assert b"correct" not in blob and decrypt(blob, "correct horse")["x"] == [1, 2]
    with pytest.raises(BackupError, match="Wrong passphrase"):
        decrypt(blob, "wrong horse!")
    bad = bytearray(blob); bad[-1] ^= 1
    with pytest.raises(BackupError):
        decrypt(bytes(bad), "correct horse")
    with pytest.raises(BackupError, match="at least"):
        encrypt({}, "short")


def test_restore_on_other_computer(tmp_path):
    a_root, b_root = tmp_path / "a", tmp_path / "b"
    a = Database(":memory:")
    _lib(a, a_root, [("x/one.mp3", "Artist", "One"), ("x/two.mp3", "Artist", "Two")])
    a.execute("INSERT INTO playlists (id, name, uuid) VALUES (1, 'Road trip', 'u-1')")
    a.execute("INSERT INTO playlist_items VALUES (1, 0, 2), (1, 1, 1)")
    a.execute("UPDATE tracks SET plays = 5 WHERE id = 2")
    a.execute("INSERT INTO play_history (track_id, at) VALUES (2, 1000.5)")
    data = decrypt(encrypt(build(a, (a_root,)), "passphrase!"), "passphrase!")

    # Other library: different folder, same relative path for "One", "Two" moved but same artist/title.
    b = Database(":memory:")
    _lib(b, b_root, [("moved/2.mp3", "ARTIST", "Two"), ("x/one.mp3", "Artist", "One")])
    s = restore(b, (b_root,), data, apply=False)
    assert s["songs_found"] == 2 and b.execute("SELECT COUNT(*) c FROM playlists")[0]["c"] == 0
    s = restore(b, (b_root,), data)
    items = [r["track_id"] for r in b.execute("SELECT track_id FROM playlist_items ORDER BY position")]
    assert items == [1, 2]  # Two (now id 1), One (now id 2)
    assert b.execute("SELECT plays FROM tracks WHERE id = 1")[0]["plays"] == 5
    assert s["history"] == 1
    assert restore(b, (b_root,), data)["history"] == 0  # idempotent
    assert b.execute("SELECT COUNT(*) c FROM playlists")[0]["c"] == 1


def test_backup_api(tmp_path):
    c = TestClient(create_app(Config(library_paths=(), data_dir=tmp_path / "d"), Database(":memory:")))
    c.post("/api/playlists", json={"name": "Mine"})
    r = c.post("/api/backup", json={"passphrase": "secret pass"})
    assert r.status_code == 200 and r.content.startswith(b"NTTB1")
    c.delete("/api/playlists/1")
    bad = c.post("/api/backup/restore?apply=true", content=r.content, headers={"X-Backup-Passphrase": "nope nope"})
    assert bad.status_code == 422
    ok = c.post("/api/backup/restore?apply=true", content=r.content, headers={"X-Backup-Passphrase": "secret pass"})
    assert ok.json()["playlists"] == 1 and [p["name"] for p in c.get("/api/playlists").json()] == ["Mine"]
