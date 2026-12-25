"""In-app settings: read/write the config file from the web UI.

- Only the fields below are editable from the UI. Network exposure (host, port,
  api_token) is editable only from a browser on this computer itself (see
  NETWORK_FIELDS and the API's loopback check); TLS and data_dir stay file/env-only.
- Environment variables still take precedence; such fields are reported as locked.
- Secrets are write-only: the API only says whether they are set.
- A change is validated with the real config loader *before* it is saved.
- The file is written atomically with owner-only permissions (it may hold tokens).
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path

from .config import ENV_PREFIX, ConfigError, Features, load_config

# field -> (type, env var)
FIELDS: dict[str, tuple[str, str]] = {
    "library_paths": ("paths", f"{ENV_PREFIX}LIBRARY_PATHS"),
    "download_path": ("path", f"{ENV_PREFIX}DOWNLOAD_PATH"),
    "download_format": ("str", f"{ENV_PREFIX}DOWNLOAD_FORMAT"),
    "device_name": ("str", f"{ENV_PREFIX}DEVICE_NAME"),
    "listenbrainz_user": ("str", f"{ENV_PREFIX}LISTENBRAINZ_USER"),
    "listenbrainz_token": ("secret", f"{ENV_PREFIX}LISTENBRAINZ_TOKEN"),
    "syncthing_url": ("str", f"{ENV_PREFIX}SYNCTHING_URL"),
    "syncthing_api_key": ("secret", f"{ENV_PREFIX}SYNCTHING_API_KEY"),
    "slskd_url": ("str", f"{ENV_PREFIX}SLSKD_URL"),
    "slskd_api_key": ("secret", f"{ENV_PREFIX}SLSKD_API_KEY"),
    "slskd_downloads_dir": ("path", f"{ENV_PREFIX}SLSKD_DOWNLOADS_DIR"),
    "snapcast_host": ("str", f"{ENV_PREFIX}SNAPCAST_HOST"),
    "snapcast_port": ("int", f"{ENV_PREFIX}SNAPCAST_PORT"),
    "sonos_port": ("int", f"{ENV_PREFIX}SONOS_PORT"),
    "host": ("str", f"{ENV_PREFIX}HOST"),
    "port": ("int", f"{ENV_PREFIX}PORT"),
    "api_token": ("secret", f"{ENV_PREFIX}API_TOKEN"),
    "tls_cert": ("path", f"{ENV_PREFIX}TLS_CERT"),
    "tls_key": ("path", f"{ENV_PREFIX}TLS_KEY"),
    "https_port": ("int", f"{ENV_PREFIX}HTTPS_PORT"),
}
# Opening the server to other devices: only allowed from the computer it runs on.
NETWORK_FIELDS = frozenset({"host", "port", "api_token", "tls_cert", "tls_key", "https_port"})
FEATURES = tuple(Features.__dataclass_fields__)


class SettingsError(Exception):
    pass


def _read(path: Path) -> dict:
    if not path.is_file():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def get_settings(path: Path, env: dict[str, str] | None = None) -> dict:
    env = dict(os.environ if env is None else env)
    data = _read(path)
    values, locked, secrets = {}, {}, {}
    for name, (kind, var) in FIELDS.items():
        if var in env:
            locked[name] = var
        raw = data.get(name)
        if kind == "secret":
            secrets[name] = bool(raw) or var in env
        elif kind == "paths":
            raw = [raw] if isinstance(raw, str) else (raw or [])
            values[name] = env[var].split(os.pathsep) if var in env else list(raw)
        else:
            values[name] = env.get(var, raw) if var in env else raw
    features = {}
    for f in FEATURES:
        var = f"{ENV_PREFIX}FEATURE_{f.upper()}"
        if var in env:
            locked[f"features.{f}"] = var
        features[f] = bool(data.get("features", {}).get(f, False))
    try:
        effective = vars(load_config(path, env).features)
    except ConfigError:
        effective = features
    return {"values": values, "features": features, "effective_features": effective,
            "locked": locked, "secrets_set": secrets, "config_path": str(path)}


def _clean(name: str, kind: str, value):
    if value is None:
        return None
    if kind == "paths":
        if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
            raise SettingsError(f"{name} must be a list of folders")
        paths = [p.strip() for p in value if p.strip()]
        for p in paths:
            if not Path(p).expanduser().is_dir():
                raise SettingsError(f"Folder not found: {p}")
        return paths
    if kind == "path":
        if not isinstance(value, str):
            raise SettingsError(f"{name} must be a folder path")
        return value.strip() or None
    if kind == "int":
        try:
            n = int(value)
            if name in ("port", "https_port") and not 1 <= n <= 65535:
                raise ValueError
            return n
        except (TypeError, ValueError):
            raise SettingsError(f"{name} must be a number") from None
    if not isinstance(value, str):
        raise SettingsError(f"{name} must be text")
    value = value.strip()
    if len(value) > 500 or any(ord(c) < 32 for c in value):
        raise SettingsError(f"{name} contains invalid characters")
    return value or None


def update_settings(path: Path, values: dict | None = None, features: dict | None = None,
                    env: dict[str, str] | None = None, allow_network: bool = False) -> None:
    """Apply changes, validate with the real loader, then save atomically.

    values: {field: new value}. For secrets, omit to keep, null/"" to clear.
    """
    env = dict(os.environ if env is None else env)
    data = _read(path)
    for name, value in (values or {}).items():
        if name not in FIELDS:
            raise SettingsError(f"Not editable here: {name}")
        kind, var = FIELDS[name]
        if name in NETWORK_FIELDS and not allow_network:
            if name == "api_token" or data.get(name) != value:
                raise SettingsError("Network access can only be changed from the computer NoTrackTunes runs on")
            continue
        if var in env:
            raise SettingsError(f"{name} is set by the environment variable {var}")
        cleaned = _clean(name, kind, value)
        if cleaned is None or cleaned == []:
            data.pop(name, None)
        else:
            data[name] = cleaned
    if features:
        feats = dict(data.get("features", {}))
        for f, on in features.items():
            if f not in FEATURES or not isinstance(on, bool):
                raise SettingsError(f"Unknown feature: {f}")
            if f"{ENV_PREFIX}FEATURE_{f.upper()}" in env:
                raise SettingsError(f"{f} is set by the environment variable {ENV_PREFIX}FEATURE_{f.upper()}")
            feats[f] = on
        data["features"] = feats

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(dump_toml(data))
    try:
        load_config(tmp, {k: v for k, v in env.items() if k != f"{ENV_PREFIX}CONFIG"})
    except ConfigError as e:
        tmp.unlink(missing_ok=True)
        raise SettingsError(str(e)) from e
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)  # JSON string escapes are valid TOML basic strings
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise SettingsError(f"Can't store value of type {type(v).__name__}")


def dump_toml(data: dict) -> str:
    lines = ["# NoTrackTunes configuration (edited by the app's Settings page; manual edits are fine too)"]
    tables = {k: v for k, v in data.items() if isinstance(v, dict)}
    for k, v in data.items():
        if not isinstance(v, dict):
            lines.append(f"{k} = {_toml_value(v)}")
    for name, table in tables.items():
        lines += ["", f"[{name}]"] + [f"{k} = {_toml_value(v)}" for k, v in table.items()]
    return "\n".join(lines) + "\n"
