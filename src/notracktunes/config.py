"""Configuration: TOML file + environment variables. No hardcoded user paths.

Precedence (highest first): environment variables > config file > defaults.

Every optional subsystem defaults to OFF. With defaults, the app makes zero
network calls other than serving its own API on localhost.
"""

from __future__ import annotations

import ipaddress
import os
import re
import urllib.parse
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir

APP_NAME = "notracktunes"
ENV_PREFIX = "NTT_"


@dataclass(frozen=True)
class Features:
    """Optional subsystems. Off by default (except local-only conveniences in LOCAL_DEFAULT_ON);
    core playback never depends on them."""

    downloads: bool = False
    auto_tag: bool = False  # tags + cover for new downloads from MusicBrainz / Cover Art Archive
    tagging: bool = False
    scrobbling: bool = False  # sending listens to ListenBrainz
    recommendations: bool = False  # fetching recs from ListenBrainz (separate from scrobbling)
    sync: bool = False
    multiroom: bool = False  # server-side player streaming to a local Snapcast server
    uploads: bool = False  # phones may add their own songs to the library (no internet involved)
    lyrics_online: bool = False  # fetch missing lyrics from lrclib.net (artist/title/album/length only)
    covers_online: bool = False  # find missing album covers on MusicBrainz + Cover Art Archive (album/artist only)
    podcasts: bool = False  # subscribe to podcast feeds (contacts the feed / episode hosts you add)
    sonos: bool = False  # Sonos speakers on your network as playback targets (LAN only)
    watch_folders: bool = True  # notice new/changed music without a manual rescan (local only, no network)


# Features that never touch the network and are on by default.
LOCAL_DEFAULT_ON = frozenset({"watch_folders"})


@dataclass(frozen=True)
class Config:
    library_paths: tuple[Path, ...] = ()
    data_dir: Path = field(default_factory=lambda: Path(user_data_dir(APP_NAME)))
    host: str = "127.0.0.1"
    port: int = 8411
    api_token: str | None = field(default=None, repr=False)
    features: Features = field(default_factory=Features)
    # Where downloads land. Must be inside a library path; defaults to the first one.
    download_path: Path | None = None
    # File format of downloads: original | apple | m4a | mp3 (see convert.py).
    download_format: str = "original"
    # ListenBrainz. Token: needed for scrobbling (secret, never exposed via the API).
    # User: enough for recommendations (public data); derived from the token if unset.
    listenbrainz_token: str | None = field(default=None, repr=False)
    listenbrainz_user: str | None = None
    # Sync. State files live in a folder Syncthing shares between your devices.
    # Default: <first library path>/.notracktunes (hidden; ignored by the scanner).
    device_name: str | None = None
    sync_dir: Path | None = None
    syncthing_url: str = "http://127.0.0.1:8384"
    syncthing_api_key: str | None = field(default=None, repr=False)
    # Optional TLS (e.g. a cert from Tailscale/mkcert/Let's Encrypt) for access from other devices.
    tls_cert: Path | None = None
    tls_key: Path | None = None
    # Built-in HTTPS for other devices (⚙ Settings → "Encrypted access"): an extra HTTPS listener on
    # https_host:https_port with tls_cert/tls_key, while the main listener (host:port) stays as configured.
    # Without https_port, tls_cert/tls_key make the main listener itself HTTPS (reverse-proxy style setups).
    https_port: int | None = None
    https_host: str = "0.0.0.0"
    snapcast_host: str = "127.0.0.1"
    snapcast_port: int = 4953
    # Port of the small stream server Sonos speakers fetch songs from (signed links only; feature `sonos`).
    sonos_port: int = 8413
    # Soulseek download provider through your own slskd (only used when downloads are on).
    slskd_url: str | None = None
    slskd_api_key: str | None = field(default=None, repr=False)
    slskd_downloads_dir: Path | None = None

    @property
    def effective_sync_dir(self) -> Path | None:
        if self.sync_dir is not None:
            return self.sync_dir
        return self.library_paths[0] / ".notracktunes" if self.library_paths else None

    @property
    def effective_download_path(self) -> Path | None:
        if self.download_path is not None:
            return self.download_path
        return self.library_paths[0] if self.library_paths else None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "library.db"

    @property
    def is_loopback(self) -> bool:
        if self.host == "localhost":
            return True
        try:
            return ipaddress.ip_address(self.host).is_loopback
        except ValueError:
            return False

    @property
    def exposed(self) -> bool:
        """Reachable from other devices (by plain http or by the built-in HTTPS listener)."""
        return not self.is_loopback or self.https_port is not None

    def validate(self) -> None:
        if self.https_port is not None:
            if not self.tls_cert:
                raise ConfigError("https_port needs tls_cert and tls_key.")
            if not self.api_token:
                raise ConfigError("Encrypted access for other devices needs an api_token.")
            if not 1 <= self.https_port <= 65535 or self.https_port == self.port:
                raise ConfigError("https_port must be a free port different from port.")
        if not self.is_loopback and not self.api_token:
            raise ConfigError(
                f"Refusing to listen on non-loopback address {self.host!r} without an API token. "
                f"Set {ENV_PREFIX}API_TOKEN (or api_token in the config file), and put TLS in front "
                "(e.g. a reverse proxy) for remote access."
            )
        if self.download_path is not None and not any(
            self.download_path.is_relative_to(r) for r in self.library_paths
        ):
            raise ConfigError("download_path must be inside one of the library_paths.")
        from .convert import FORMATS
        if self.download_format not in FORMATS:
            raise ConfigError(f"download_format must be one of: {', '.join(FORMATS)}.")
        if self.features.scrobbling and not self.listenbrainz_token:
            raise ConfigError(
                f"Scrobbling is enabled but no ListenBrainz token is set. Set {ENV_PREFIX}LISTENBRAINZ_TOKEN "
                "(find it at https://listenbrainz.org/settings/) or turn scrobbling off.")
        if self.features.recommendations and not (self.listenbrainz_user or self.listenbrainz_token):
            raise ConfigError(
                f"Recommendations are enabled but no ListenBrainz user is set. Set {ENV_PREFIX}LISTENBRAINZ_USER "
                "(your public username) or turn recommendations off.")
        if self.listenbrainz_user is not None and not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", self.listenbrainz_user):
            raise ConfigError("listenbrainz_user contains invalid characters.")
        if self.features.sync and self.effective_sync_dir is None:
            raise ConfigError("Sync is enabled but there is no library path or sync_dir to store sync state in.")
        if self.syncthing_url:
            u = urllib.parse.urlparse(self.syncthing_url)
            local = u.hostname in ("127.0.0.1", "localhost", "::1")
            if u.scheme not in ("http", "https") or (u.scheme == "http" and not local):
                raise ConfigError("syncthing_url must be https, or http only on localhost.")
        if self.slskd_url:
            u = urllib.parse.urlparse(self.slskd_url)
            local = u.hostname in ("127.0.0.1", "localhost", "::1")
            if u.scheme not in ("http", "https") or (u.scheme == "http" and not local):
                raise ConfigError("slskd_url must be https, or http only on localhost.")
        if self.slskd_downloads_dir is not None and not self.slskd_downloads_dir.is_dir():
            raise ConfigError(f"slskd download folder not found: {self.slskd_downloads_dir}")
        if (self.tls_cert is None) != (self.tls_key is None):
            raise ConfigError("Set both tls_cert and tls_key, or neither.")
        for f in (self.tls_cert, self.tls_key):
            if f is not None and not f.is_file():
                raise ConfigError(f"TLS file not found: {f}")
        if self.api_token is not None and len(self.api_token) < 16:
            raise ConfigError("api_token must be at least 16 characters.")


class ConfigError(Exception):
    pass


def default_config_path() -> Path:
    return Path(user_config_dir(APP_NAME)) / "config.toml"


def _parse_bool(value: str) -> bool:
    v = value.strip().lower()
    if v in {"1", "true", "yes", "on"}:
        return True
    if v in {"0", "false", "no", "off", ""}:
        return False
    raise ConfigError(f"Invalid boolean value: {value!r}")


def _split_paths(value: str) -> list[str]:
    return [p for p in value.split(os.pathsep) if p.strip()]


def load_config(path: Path | None = None, env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ if env is None else env)
    path = Path(env[f"{ENV_PREFIX}CONFIG"]) if f"{ENV_PREFIX}CONFIG" in env else (path or default_config_path())

    data: dict = {}
    if path.is_file():
        with path.open("rb") as f:
            data = tomllib.load(f)

    feat_data = dict(data.get("features", {}))
    for name in Features.__dataclass_fields__:
        key = f"{ENV_PREFIX}FEATURE_{name.upper()}"
        if key in env:
            feat_data[name] = _parse_bool(env[key])
    unknown = set(feat_data) - set(Features.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"Unknown feature(s) in config: {sorted(unknown)}")
    features = Features(**{k: bool(v) for k, v in feat_data.items()})

    lib = data.get("library_paths", [])
    if f"{ENV_PREFIX}LIBRARY_PATHS" in env:
        lib = _split_paths(env[f"{ENV_PREFIX}LIBRARY_PATHS"])
    if isinstance(lib, str):
        lib = [lib]

    kwargs: dict = {
        "library_paths": tuple(Path(p).expanduser().resolve() for p in lib),
        "features": features,
    }
    data_dir = env.get(f"{ENV_PREFIX}DATA_DIR", data.get("data_dir"))
    if data_dir:
        kwargs["data_dir"] = Path(data_dir).expanduser().resolve()
    if host := env.get(f"{ENV_PREFIX}HOST", data.get("host")):
        kwargs["host"] = str(host)
    if port := env.get(f"{ENV_PREFIX}PORT", data.get("port")):
        kwargs["port"] = int(port)
    dl = env.get(f"{ENV_PREFIX}DOWNLOAD_PATH", data.get("download_path"))
    if dl:
        kwargs["download_path"] = Path(dl).expanduser().resolve()
    if df := env.get(f"{ENV_PREFIX}DOWNLOAD_FORMAT", data.get("download_format")):
        kwargs["download_format"] = str(df).strip().lower()
    for key in ("tls_cert", "tls_key"):
        if val := env.get(f"{ENV_PREFIX}{key.upper()}", data.get(key)):
            kwargs[key] = Path(val).expanduser().resolve()
    if hp := env.get(f"{ENV_PREFIX}HTTPS_PORT", data.get("https_port")):
        kwargs["https_port"] = int(hp)
    if hh := env.get(f"{ENV_PREFIX}HTTPS_HOST", data.get("https_host")):
        kwargs["https_host"] = str(hh)
    if sh := env.get(f"{ENV_PREFIX}SNAPCAST_HOST", data.get("snapcast_host")):
        kwargs["snapcast_host"] = str(sh)
    if sp := env.get(f"{ENV_PREFIX}SNAPCAST_PORT", data.get("snapcast_port")):
        kwargs["snapcast_port"] = int(sp)
    if so := env.get(f"{ENV_PREFIX}SONOS_PORT", data.get("sonos_port")):
        kwargs["sonos_port"] = int(so)
    sd = env.get(f"{ENV_PREFIX}SYNC_DIR", data.get("sync_dir"))
    if sd:
        kwargs["sync_dir"] = Path(sd).expanduser().resolve()
    if sdl := env.get(f"{ENV_PREFIX}SLSKD_DOWNLOADS_DIR", data.get("slskd_downloads_dir")):
        kwargs["slskd_downloads_dir"] = Path(sdl).expanduser().resolve()
    for key in ("listenbrainz_token", "listenbrainz_user", "device_name", "syncthing_url", "syncthing_api_key",
                "slskd_url", "slskd_api_key"):
        val = env.get(f"{ENV_PREFIX}{key.upper()}", data.get(key))
        if val:
            kwargs[key] = str(val).strip()
    token = env.get(f"{ENV_PREFIX}API_TOKEN", data.get("api_token"))
    if token:
        kwargs["api_token"] = str(token)

    cfg = Config(**kwargs)
    cfg.validate()
    return cfg
