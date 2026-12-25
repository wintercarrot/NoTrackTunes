import os

import pytest
from fastapi.testclient import TestClient

from notracktunes import folders
from notracktunes.api import create_app
from notracktunes.config import Config
from notracktunes.db import Database


@pytest.fixture
def home(tmp_path, monkeypatch):
    for d in ("Music/Rock/Queen", "Music/Rockabilly", "Movies", ".secret", "Library/Rock", "Files/Old/Rock"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "Music.txt").write_text("a file")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(folders, "_drives", lambda: [])
    return tmp_path


def rel(home, r):
    return [os.path.relpath(p, home) for p in r["items"]]


def test_completes_paths(home):
    r = folders.suggest("~/m")
    assert rel(home, r) == ["Movies", "Music"] and r["common"] == str(home / "M")  # case-insensitive, no files
    r = folders.suggest(str(home / "Music" / "Ro"))
    assert rel(home, r) == ["Music/Rock", "Music/Rockabilly"] and r["common"] == str(home / "Music" / "Rock")
    assert ".secret" not in rel(home, folders.suggest("~/"))
    assert rel(home, folders.suggest("~/.s")) == [".secret"]
    assert folders.suggest("~/nope/x")["items"] == [] and folders.suggest("/\0/x")["items"] == []


def test_roots_limit_suggestions(home):
    root = [str(home / "Music")]
    assert rel(home, folders.suggest("~/", root)) == ["Music"]  # on the way to the root
    assert rel(home, folders.suggest("~/Files/", root)) == []
    assert rel(home, folders.suggest("", root)) == ["Music"]
    assert rel(home, folders.suggest("rock", root)) == ["Music/Rock", "Music/Rockabilly"]


def test_search_by_name(home):
    (home / "Files" / "loop").symlink_to(home)
    assert rel(home, folders.suggest("rock")) == ["Music/Rock", "Files/Old/Rock", "Music/Rockabilly"]  # not Library
    assert rel(home, folders.suggest("rock/que")) == ["Music/Rock/Queen"]


def test_api_owner_only(home, tmp_path):
    cfg = Config(library_paths=(home / "Music",), data_dir=tmp_path / "d", api_token="t" * 20)
    db = Database(":memory:")
    from notracktunes.pairing import DeviceTokens
    c = TestClient(create_app(cfg, db, settings_path=tmp_path / "config.toml"))
    url, q = "/api/settings/folders", {"q": "~/Mu", "root": [str(home / "Music")]}
    assert c.get(url, params=q).status_code == 401
    r = c.get(url, params=q, headers={"Authorization": "Bearer " + "t" * 20})
    assert r.json()["items"] == [str(home / "Music")]
    made = DeviceTokens(db).create("phone")
    token = made if isinstance(made, str) else next(x for x in (made.values() if isinstance(made, dict) else made)
                                                    if isinstance(x, str) and len(x) > 20)
    assert c.get(url, params=q, headers={"Authorization": "Bearer " + token}).status_code == 403
