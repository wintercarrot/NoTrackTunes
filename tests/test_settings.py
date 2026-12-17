import os
import stat
import tomllib

import pytest
from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config, load_config
from notracktunes.db import Database
from notracktunes.settings import SettingsError, dump_toml, get_settings, update_settings


def test_roundtrip_and_permissions(tmp_path):
    music = tmp_path / "Music"; music.mkdir()
    cfg = tmp_path / "conf" / "config.toml"
    update_settings(cfg, {"library_paths": [str(music)], "device_name": 'Al\'s "laptop"'},
                    {"tagging": True}, env={})
    assert stat.S_IMODE(os.stat(cfg).st_mode) == 0o600
    loaded = load_config(cfg, env={})
    assert loaded.library_paths == (music.resolve(),) and loaded.features.tagging
    assert loaded.device_name == 'Al\'s "laptop"'
    s = get_settings(cfg, env={})
    assert s["features"]["tagging"] is True and s["values"]["library_paths"] == [str(music)]


def test_invalid_change_not_saved(tmp_path):
    cfg = tmp_path / "config.toml"
    update_settings(cfg, {}, {"tagging": True}, env={})
    before = cfg.read_text()
    with pytest.raises(SettingsError, match="token"):
        update_settings(cfg, {}, {"scrobbling": True}, env={})  # needs a ListenBrainz token
    assert cfg.read_text() == before
    with pytest.raises(SettingsError, match="Folder not found"):
        update_settings(cfg, {"library_paths": [str(tmp_path / "nope")]}, env={})


def test_network_settings_not_editable(tmp_path):
    cfg = tmp_path / "config.toml"
    for key in ("data_dir",):
        with pytest.raises(SettingsError, match="Not editable"):
            update_settings(cfg, {key: "x"}, env={})
    for key in ("host", "api_token", "port", "tls_cert", "https_port"):  # only with allow_network (request from this computer)
        with pytest.raises(SettingsError, match="computer"):
            update_settings(cfg, {key: "x"}, env={})


def test_secrets_write_only_and_clearable(tmp_path):
    cfg = tmp_path / "config.toml"
    update_settings(cfg, {"listenbrainz_token": "sekrit-123"}, {"scrobbling": True}, env={})
    s = get_settings(cfg, env={})
    assert s["secrets_set"]["listenbrainz_token"] is True
    assert "sekrit-123" not in str(s)
    update_settings(cfg, {"listenbrainz_token": None}, {"scrobbling": False}, env={})
    assert "listenbrainz_token" not in tomllib.loads(cfg.read_text())


def test_env_locks_fields(tmp_path):
    cfg = tmp_path / "config.toml"
    env = {"NTT_FEATURE_DOWNLOADS": "true", "NTT_DEVICE_NAME": "envbox"}
    s = get_settings(cfg, env=env)
    assert s["locked"]["features.downloads"] == "NTT_FEATURE_DOWNLOADS"
    assert s["values"]["device_name"] == "envbox"
    with pytest.raises(SettingsError, match="environment"):
        update_settings(cfg, {}, {"downloads": False}, env=env)


def test_preserves_unknown_file_keys(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('host = "127.0.0.1"\nport = 9000\n')
    update_settings(cfg, {"device_name": "x"}, env={})
    data = tomllib.loads(cfg.read_text())
    assert data["port"] == 9000 and data["device_name"] == "x"


def test_toml_escaping():
    tricky = {"a": 'quote " backslash \\ newline \n tab \t ünïcode', "b": ["x", 'y"z']}
    assert tomllib.loads(dump_toml(tricky)) == tricky


def test_settings_api(tmp_path):
    music = (tmp_path / "Music"); music.mkdir()
    cfg_path = tmp_path / "config.toml"
    restarted = []
    app = create_app(Config(library_paths=(), data_dir=tmp_path / "d"), Database(":memory:"),
                     settings_path=cfg_path, request_restart=lambda: restarted.append(1))
    c = TestClient(app)
    assert c.get("/api/settings").json()["can_restart"] is True
    r = c.put("/api/settings", json={"values": {"library_paths": [str(music)]}, "features": {"tagging": True}})
    assert r.json() == {"saved": True, "restarting": True}
    assert c.put("/api/settings", json={"values": {"host": "0.0.0.0"}}).status_code == 422
    import time; time.sleep(0.8)
    assert restarted == [1]


def test_settings_api_absent_without_path(tmp_path):
    c = TestClient(create_app(Config(library_paths=(), data_dir=tmp_path / "d"), Database(":memory:")))
    assert c.get("/api/settings").status_code == 404


def test_network_fields_only_from_this_computer(tmp_path):
    from notracktunes.settings import SettingsError, get_settings, update_settings
    music = tmp_path / "m"; music.mkdir()
    cfg = tmp_path / "c.toml"
    update_settings(cfg, {"library_paths": [str(music)]}, env={})
    with pytest.raises(SettingsError, match="computer"):
        update_settings(cfg, {"host": "0.0.0.0", "api_token": "x" * 20}, env={})
    with pytest.raises(SettingsError, match="token"):  # validation still applies
        update_settings(cfg, {"host": "0.0.0.0"}, env={}, allow_network=True)
    update_settings(cfg, {"host": "0.0.0.0", "port": 8500, "api_token": "y" * 24}, env={}, allow_network=True)
    st = get_settings(cfg, env={})
    assert st["values"]["host"] == "0.0.0.0" and st["values"]["port"] == 8500
    assert st["secrets_set"]["api_token"] and "api_token" not in st["values"]
    assert cfg.stat().st_mode & 0o777 == 0o600


def test_network_settings_api_requires_loopback_peer(tmp_path):
    from fastapi.testclient import TestClient
    from notracktunes.api import create_app
    from notracktunes.config import load_config
    music = tmp_path / "m"; music.mkdir()
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'library_paths = ["{music}"]\ndata_dir = "{tmp_path / "d"}"\n')
    app = create_app(load_config(cfg, {}), settings_path=cfg)
    body = {"values": {"host": "0.0.0.0", "api_token": "z" * 24}}
    remote = TestClient(app, client=("192.168.1.50", 5000))
    assert remote.get("/api/settings").json()["network_editable"] is False
    assert remote.put("/api/settings", json=body).status_code == 422
    local = TestClient(app, client=("127.0.0.1", 5000))
    assert local.get("/api/settings").json()["network_editable"] is True
    assert local.put("/api/settings", json=body).status_code == 200
