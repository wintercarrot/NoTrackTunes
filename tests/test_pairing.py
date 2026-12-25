import urllib.parse

from fastapi.testclient import TestClient

from notracktunes.api import create_app
from notracktunes.config import Config
from notracktunes.db import Database
from notracktunes.pairing import generate_cert, spki_sha256

OWNER = "owner-token-0123456789"


def _app(tmp_path, **kw):
    cert, key = generate_cert(tmp_path / "tls")
    cfg = Config(library_paths=(), data_dir=tmp_path / "d", api_token=OWNER, tls_cert=cert, tls_key=key,
                 https_port=8412, **kw)
    cfg.validate()
    return TestClient(create_app(cfg, Database(":memory:")), client=("127.0.0.1", 5000)), cert


def test_cert_is_private_and_pinnable(tmp_path):
    cert, key = generate_cert(tmp_path / "tls")
    assert oct(key.stat().st_mode & 0o777) == "0o600"
    pin = spki_sha256(cert)
    assert len(pin) == 44 and pin.endswith("=")


def test_pair_device_then_revoke(tmp_path):
    c, cert = _app(tmp_path)
    owner = {"Authorization": f"Bearer {OWNER}"}
    r = c.post("/api/pairing", json={"name": "Pixel"}, headers=owner)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["qr"].startswith("data:image/svg+xml")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(body["link"]).query)
    assert q["u"][0].startswith("https://") and q["fp"][0] == spki_sha256(cert)
    dev = {"Authorization": f"Bearer {q['t'][0]}"}
    assert c.get("/api/tracks", headers=dev).status_code == 200

    # A paired device can use the library but can't create or remove device access.
    assert c.post("/api/pairing", json={"name": "x"}, headers=dev).status_code == 403
    listing = c.get("/api/pairing", headers=owner).json()
    assert [d["name"] for d in listing["devices"]] == ["Pixel"] and listing["enabled"]
    assert "token" not in str(listing["devices"])
    tid = listing["devices"][0]["id"]
    assert c.delete(f"/api/devices/{tid}", headers=dev).status_code == 403
    assert c.delete(f"/api/devices/{tid}", headers=owner).status_code == 200
    assert c.get("/api/tracks", headers=dev).status_code == 401


def test_pairing_only_from_this_computer(tmp_path):
    c, _ = _app(tmp_path)
    remote = TestClient(c.app, client=("192.168.1.20", 5000))
    r = remote.post("/api/pairing", json={"name": "x"}, headers={"Authorization": f"Bearer {OWNER}"})
    assert r.status_code == 403


def test_https_port_requires_token_and_cert(tmp_path):
    import pytest
    from notracktunes.config import ConfigError
    with pytest.raises(ConfigError):
        Config(library_paths=(), https_port=8412).validate()


def test_advertise_addresses(monkeypatch):
    from notracktunes.pairing import local_addresses
    monkeypatch.setenv("NTT_ADVERTISE_ADDRESSES", "192.168.1.50, nas.local, bad name;rm")
    addrs = local_addresses()
    assert addrs[:2] == ["192.168.1.50", "nas.local"]
    assert "bad name;rm" not in addrs


def test_paired_device_web_session(tmp_path):
    """The app's web view signs in with a cookie derived from the device's own token."""
    from notracktunes.pairing import DeviceTokens, session_value
    db = Database(":memory:")
    c = TestClient(create_app(Config(data_dir=tmp_path / "d", api_token="t" * 20), db))
    dt = DeviceTokens(db)
    token = dt.create("phone")
    c.cookies.set("ntt_session", session_value(token))
    assert c.get("/api/features").status_code == 200
    assert c.delete("/api/devices/1").status_code == 403  # still not the owner
    db.execute("UPDATE device_tokens SET session_hash = NULL")  # paired with an older version
    assert c.get("/api/features").status_code == 401
    assert dt.verify(token) and c.get("/api/features").status_code == 200  # learned from the app's own requests
    c.cookies.set("ntt_session", token)
    assert c.get("/api/features").status_code == 401  # the token itself is not a cookie
    c.cookies.set("ntt_session", session_value(token))
    dt.revoke(dt.list()[0]["id"])
    assert c.get("/api/features").status_code == 401
