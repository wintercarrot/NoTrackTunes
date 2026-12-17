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
