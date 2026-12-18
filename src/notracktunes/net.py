"""Shared outbound HTTP client for optional subsystems (MusicBrainz, ListenBrainz).

- HTTPS only, default certificate verification.
- Generic User-Agent; never sends anything identifying beyond what the caller passes.
- Retries transient failures (dropped connections, timeouts, 429/503) with backoff.
- Response size is capped; JSON only.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__

USER_AGENT = f"NoTrackTunes/{__version__} ( privacy-first FOSS music player )"
MAX_BYTES = 4 * 1024 * 1024


class NetError(Exception):
    """User-presentable network failure."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def request_json(url: str, *, service: str, method: str = "GET", body: dict | list | None = None,
                 headers: dict[str, str] | None = None, opener=urllib.request.urlopen,
                 attempts: int = 4, timeout: float = 15, sleep=None,
                 allow_local_http: bool = False) -> dict:
    sleep = sleep or time.sleep
    parsed = urllib.parse.urlparse(url)
    local_http = (allow_local_http and parsed.scheme == "http"
                  and parsed.hostname in ("127.0.0.1", "localhost", "::1"))
    if parsed.scheme != "https" and not local_http:
        raise NetError(f"Refusing non-HTTPS request to {service}")
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)

    for attempt in range(attempts):
        last_try = attempt == attempts - 1
        try:
            with opener(req, timeout=timeout) as resp:
                raw = resp.read(MAX_BYTES + 1)
            break
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504) and not last_try:
                retry_in = e.headers.get("X-RateLimit-Reset-In") if e.headers else None
                try:
                    wait = min(float(retry_in), 10.0) if retry_in else 1.5 * (attempt + 1)
                except ValueError:
                    wait = 1.5 * (attempt + 1)
                sleep(wait)
                continue
            if e.code in (429, 502, 503, 504):
                raise NetError(f"{service} is busy right now, please try again in a minute.", e.code) from e
            detail = ""
            try:
                detail = json.loads(e.read(65536) or b"{}").get("error", "")
            except Exception:
                pass
            raise NetError(f"{service} request failed (HTTP {e.code}){': ' + str(detail)[:200] if detail else ''}",
                           e.code) from e
        except (urllib.error.URLError, OSError) as e:
            if last_try:
                raise NetError(f"Couldn't reach {service} (connection dropped). "
                               "Check your internet connection and try again.") from e
            sleep(1.5 * (attempt + 1))

    if len(raw) > MAX_BYTES:
        raise NetError(f"{service} response too large")
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise NetError(f"Invalid response from {service}") from e


def _public_host(host: str | None) -> bool:
    """True if every address of host is a public internet address (no LAN / loopback: no SSRF)."""
    import ipaddress
    import socket
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            return False
    return True


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_http: bool):
        self.allow_http = allow_http

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        p = urllib.parse.urlparse(newurl)
        if p.scheme not in (("https", "http") if self.allow_http else ("https",)) or not _public_host(p.hostname):
            raise urllib.error.HTTPError(newurl, code, "Redirect to a disallowed address", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url: str, *, service: str, allow_http: bool = False, timeout: float = 20,
             headers: dict[str, str] | None = None):
    """Open a public internet URL (https; http only if allow_http). Redirects are checked too."""
    p = urllib.parse.urlparse(url)
    if p.scheme not in (("https", "http") if allow_http else ("https",)):
        raise NetError(f"Refusing non-HTTPS request to {service}")
    if not _public_host(p.hostname):
        raise NetError(f"{service}: refusing to contact a local or unknown address")
    opener = urllib.request.build_opener(_SafeRedirects(allow_http))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise NetError(f"{service} request failed (HTTP {e.code})", e.code) from e
    except (urllib.error.URLError, OSError) as e:
        raise NetError(f"Couldn't reach {service}. Check your internet connection.") from e


def fetch_bytes(url: str, *, service: str, max_bytes: int = MAX_BYTES, allow_http: bool = False,
                timeout: float = 20) -> tuple[bytes, str]:
    """GET a (small) resource; returns (body, content type). Size-capped."""
    with open_url(url, service=service, allow_http=allow_http, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
        ctype = resp.headers.get("Content-Type", "")
    if len(data) > max_bytes:
        raise NetError(f"{service} response too large")
    return data, ctype


def download_file(url: str, dest, *, service: str, max_bytes: int, allow_http: bool = False,
                  timeout: float = 30, stop=None) -> int:
    """Stream a URL into dest (a Path); deletes the partial file on failure. Returns bytes written."""
    n = 0
    try:
        with open_url(url, service=service, allow_http=allow_http, timeout=timeout) as resp, open(dest, "wb") as f:
            while chunk := resp.read(256 * 1024):
                n += len(chunk)
                if n > max_bytes:
                    raise NetError(f"{service}: file too large")
                if stop is not None and stop.is_set():
                    raise NetError("Cancelled")
                f.write(chunk)
    except BaseException:
        try:
            dest.unlink()
        except OSError:
            pass
        raise
    return n
