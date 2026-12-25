"""Encrypted access for other devices: a local certificate, per-device tokens and QR pairing.

- The certificate is self-signed and created on this computer (cryptography library, EC P-256).
  Devices don't need to trust a CA: the pairing QR code carries the certificate's public-key
  fingerprint, and the app trusts exactly that key ("pinning").
- Each paired device gets its own random token. Only a SHA-256 hash is stored, so the database
  can't be used to log in, and every device can be revoked on its own.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
import urllib.parse
from pathlib import Path

from .db import Database

SCHEMA = """CREATE TABLE IF NOT EXISTS device_tokens (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
    created REAL NOT NULL, last_used REAL)"""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def session_value(token: str) -> str:
    """What the web session cookie holds instead of the token (the phone app derives it the same way)."""
    return hmac.new(token.encode(), b"ntt-session-v1", hashlib.sha256).hexdigest()


class DeviceTokens:
    def __init__(self, db: Database):
        self.db = db
        db.execute(SCHEMA)
        if "session_hash" not in {r["name"] for r in db.execute("PRAGMA table_info(device_tokens)")}:
            db.execute("ALTER TABLE device_tokens ADD COLUMN session_hash TEXT")
        self._touched: dict[int, float] = {}

    def create(self, name: str) -> str:
        token = secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO device_tokens (name, token_hash, session_hash, created) VALUES (?, ?, ?, ?)",
                        (name.strip()[:60] or "Device", _hash(token), _hash(session_value(token)), time.time()))
        return token

    def verify(self, token: str | None) -> bool:
        if not token or len(token) > 200:
            return False
        rows = self.db.execute("SELECT id, session_hash FROM device_tokens WHERE token_hash = ?", (_hash(token),))
        if not rows:
            return False
        if not rows[0]["session_hash"]:  # paired before web sessions for devices existed
            self.db.execute("UPDATE device_tokens SET session_hash = ? WHERE id = ?",
                            (_hash(session_value(token)), rows[0]["id"]))
        tid, now = rows[0]["id"], time.time()
        if now - self._touched.get(tid, 0) > 300:  # don't write on every request
            self._touched[tid] = now
            self.db.execute("UPDATE device_tokens SET last_used = ? WHERE id = ?", (now, tid))
        return True

    def verify_session(self, cookie: str | None) -> bool:
        """The web interface inside a paired phone's app. Ends when the device is removed."""
        if not cookie or len(cookie) > 200:
            return False
        return bool(self.db.execute("SELECT 1 FROM device_tokens WHERE session_hash = ?", (_hash(cookie),)))

    def list(self) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT id, name, created, last_used FROM device_tokens ORDER BY created DESC")]

    def revoke(self, tid: int) -> bool:
        return bool(self.db.execute("DELETE FROM device_tokens WHERE id = ? RETURNING id", (tid,)))


# ---- addresses ---------------------------------------------------------------------------------

_INET = re.compile(r"\binet6?\s+(?:addr:)?([0-9a-fA-F:.]+)")


def local_addresses() -> list[str]:
    """IP addresses other devices could use to reach this computer (LAN, WireGuard, Tailscale)."""
    found: list[str] = []
    for cmd in (["ip", "-o", "addr"], ["ifconfig"]):
        exe = shutil.which(cmd[0])
        if not exe:
            continue
        try:
            out = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=3, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        found += _INET.findall(out)
        break
    try:  # fallback / extra: the address used for the default route (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    out: list[str] = []
    for a in found:
        try:
            ip = ipaddress.ip_address(a.split("%")[0])
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            continue
        if ip.version == 6 and not ip.is_private:
            continue
        if str(ip) not in out:
            out.append(str(ip))
    # Private first (home network / VPN), public last.
    out = sorted(out, key=lambda a: (not ipaddress.ip_address(a).is_private, ipaddress.ip_address(a).version, a))
    # NTT_ADVERTISE_ADDRESSES (comma-separated IPs/host names) come first: inside Docker the container only
    # sees its own bridge address, so the host's LAN address has to be given.
    extra = [a.strip() for a in os.environ.get("NTT_ADVERTISE_ADDRESSES", "").split(",") if a.strip()]
    extra = [a for a in extra if re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", a)]
    return [*extra, *(a for a in out if a not in extra)]


# ---- certificate -------------------------------------------------------------------------------

def generate_cert(directory: Path, extra_names: list[str] | None = None) -> tuple[Path, Path]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    key = ec.generate_private_key(ec.SECP256R1())
    names: list[x509.GeneralName] = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    host = socket.gethostname()
    if host and re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
        names.append(x509.DNSName(host))
    for n in [*local_addresses(), *(extra_names or [])]:
        try:
            g = x509.IPAddress(ipaddress.ip_address(n))
        except ValueError:
            if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", n):
                continue
            g = x509.DNSName(n)
        if g not in names:
            names.append(g)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "NoTrackTunes")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = directory / "cert.pem", directory / "key.pem"
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def spki_sha256(cert_path: Path) -> str:
    """Base64 SHA-256 of the certificate's public key (the format OkHttp/HPKP pins use)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    spki = cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


# ---- pairing link / QR -------------------------------------------------------------------------

def pairing_link(base_url: str, token: str, pin: str | None) -> str:
    q = {"u": base_url, "t": token}
    if pin:
        q["fp"] = pin
    return "notracktunes://pair?" + urllib.parse.urlencode(q)


def qr_data_uri(text: str) -> str:
    import segno
    return segno.make(text, error="m").svg_data_uri(scale=6, border=2)
