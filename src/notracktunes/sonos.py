"""Sonos speakers as playback targets (feature `sonos`, off by default; local network only).

- Discovery: SSDP multicast on your LAN; only private addresses are accepted.
- Control: UPnP/SOAP to the speaker (port 1400): set the song URL, play/pause/seek/volume.
- Audio: Sonos fetches the song itself from a small, separate stream server (``sonos_port``,
  default 8413) that only serves signed, expiring links to single songs — your API and token are
  never exposed to the network for this. Formats Sonos can't play are converted to FLAC by ffmpeg.

Nothing here talks to the internet or to Sonos' cloud.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import logging
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger(__name__)
SSDP = ("239.255.255.250", 1900)
ST = "urn:schemas-upnp-org:device:ZonePlayer:1"
NATIVE = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".aac": "audio/aac",
          ".ogg": "audio/ogg", ".wav": "audio/wav", ".aif": "audio/aiff", ".aiff": "audio/aiff"}
MAX_XML = 2 * 1024 * 1024


class SonosError(Exception):
    pass


def _private(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private and not a.is_loopback


def _http(url: str, data: bytes | None = None, headers: dict | None = None, timeout: float = 4) -> bytes:
    host = urllib.parse.urlparse(url).hostname or ""
    if not _private(host):
        raise SonosError("Refusing to contact a non-local address")
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # LAN only: never via a proxy
    try:
        with opener.open(req, timeout=timeout) as r:
            body = r.read(MAX_XML + 1)
    except urllib.error.HTTPError as e:
        detail = e.read(65536).decode("utf-8", "replace")
        code = re.search(r"<errorCode>(\d+)</errorCode>", detail)
        raise SonosError(f"Speaker refused (UPnP error {code.group(1) if code else e.code})") from e
    except OSError as e:
        raise SonosError(f"Speaker not reachable ({e})") from e
    if len(body) > MAX_XML:
        raise SonosError("Speaker answer too large")
    return body


def _xml(data: bytes) -> ET.Element:
    if b"<!DOCTYPE" in data[:2048].upper() or b"<!ENTITY" in data.upper():
        raise SonosError("Unexpected XML from speaker")
    return ET.fromstring(data)


def discover(timeout: float = 2.5) -> list[str]:
    """IPs of Sonos speakers that answer an SSDP search on the local network."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
           f"MX: 1\r\nST: {ST}\r\n\r\n").encode()
    found: list[str] = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.settimeout(0.5)
        for _ in range(2):
            s.sendto(msg, SSDP)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, (ip, _) = s.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if b"Sonos" in data and _private(ip) and ip not in found:
                found.append(ip)
    finally:
        s.close()
    return found


def zone_groups(ip: str) -> list[dict]:
    """[{coordinator_ip, uuid, name}] — one entry per Sonos group (rooms playing together)."""
    body = _soap(ip, "ZoneGroupTopology", "GetZoneGroupState", {})
    state = re.search(r"<ZoneGroupState>(.*)</ZoneGroupState>", body, re.S)
    if not state:
        return []
    root = _xml(html.unescape(state.group(1)).encode())
    out = []
    for g in root.iter("ZoneGroup"):
        coord = g.get("Coordinator")
        members = [m for m in g.iter("ZoneGroupMember") if m.get("Invisible") != "1"]
        c = next((m for m in members if m.get("UUID") == coord), None)
        if c is None:
            continue
        loc = urllib.parse.urlparse(c.get("Location", ""))
        if not loc.hostname or not _private(loc.hostname):
            continue
        names = sorted({m.get("ZoneName", "Sonos") for m in members})
        out.append({"ip": loc.hostname, "uuid": coord, "name": " + ".join(names)[:60]})
    return out


_SERVICES = {"AVTransport": "/MediaRenderer/AVTransport/Control",
             "RenderingControl": "/MediaRenderer/RenderingControl/Control",
             "ZoneGroupTopology": "/ZoneGroupTopology/Control"}


def _soap(ip: str, service: str, action: str, args: dict) -> str:
    urn = f"urn:schemas-upnp-org:service:{service}:1"
    inner = "".join(f"<{k}>{html.escape(str(v), quote=False)}</{k}>" for k, v in args.items())
    body = ('<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{urn}">{inner}</u:{action}></s:Body></s:Envelope>').encode()
    return _http(f"http://{ip}:1400{_SERVICES[service]}", body,
                 {"Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{urn}#{action}"'}).decode("utf-8", "replace")


def _tag(body: str, name: str) -> str | None:
    m = re.search(rf"<{name}>(.*?)</{name}>", body, re.S)
    return html.unescape(m.group(1)) if m else None


def _hms(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}"


def _secs(v: str | None) -> float:
    try:
        h, m, s = (v or "0:0:0").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    except ValueError:
        return 0.0


def local_ip_for(remote_ip: str) -> str:
    """Our address on the interface that reaches the speaker."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((remote_ip, 1400))
        return s.getsockname()[0]
    finally:
        s.close()


# ---------------------------------------------------------------------------- stream server

class StreamServer:
    """Serves single songs to speakers through signed, expiring URLs: /s/<id>/<expiry>/<sig>.<ext>"""

    def __init__(self, track_path, port: int = 8413, host: str = "0.0.0.0", secret: bytes | None = None,
                 cache_dir: Path | None = None):
        self.track_path = track_path   # (track_id) -> Path (validated, inside the library)
        self.cache_dir = cache_dir     # converted FLAC copies (shared with /stream): seekable, with a length
        self.port, self.host = port, host
        self.secret = secret or secrets.token_bytes(32)
        self._server: ThreadingHTTPServer | None = None

    def sign(self, track_id: int, ttl: float) -> tuple[int, str]:
        exp = int(time.time() + ttl)
        sig = hmac.new(self.secret, f"{track_id}:{exp}".encode(), hashlib.sha256).hexdigest()[:40]
        return exp, sig

    def url(self, host_ip: str, track_id: int, path: Path, duration: float | None) -> tuple[str, str]:
        exp, sig = self.sign(track_id, max(6 * 3600, (duration or 0) * 4))
        ext = path.suffix.lower()
        if ext in NATIVE:
            return f"http://{host_ip}:{self.port}/s/{track_id}/{exp}/{sig}{ext}", NATIVE[ext]
        return f"http://{host_ip}:{self.port}/s/{track_id}/{exp}/{sig}.flac", "audio/flac"

    def verify(self, track_id: int, exp: int, sig: str) -> bool:
        if exp < time.time():
            return False
        good = hmac.new(self.secret, f"{track_id}:{exp}".encode(), hashlib.sha256).hexdigest()[:40]
        return hmac.compare_digest(good, sig)

    def start(self) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):  # quiet
                pass

            def _deny(self, code=404):
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_HEAD(self):
                self.do_GET(head=True)

            def do_GET(self, head: bool = False):
                m = re.fullmatch(r"/s/(\d{1,12})/(\d{1,12})/([0-9a-f]{40})(\.[a-z0-9]{2,5})", self.path)
                if not m or not outer.verify(int(m.group(1)), int(m.group(2)), m.group(3)):
                    return self._deny(403)
                try:
                    path = outer.track_path(int(m.group(1)))
                except Exception:
                    return self._deny()
                if m.group(4) == ".flac" and path.suffix.lower() != ".flac":
                    if outer.cache_dir is not None:
                        # A finished file with Content-Length and ranges: speakers stall on endless pipes.
                        from .transcode import TranscodeError, flac_for
                        try:
                            return self._file(flac_for(path, outer.cache_dir, int(m.group(1))), head)
                        except (TranscodeError, OSError):
                            pass
                    return self._transcode(path, head)
                self._file(path, head)

            def _file(self, path: Path, head: bool):
                size = path.stat().st_size
                start, end = 0, size - 1
                rng = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "") or "")
                if rng and (rng.group(1) or rng.group(2)):
                    if rng.group(1):
                        start = int(rng.group(1))
                        end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
                    else:
                        start = max(0, size - int(rng.group(2)))
                    if start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        return self.end_headers()
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                else:
                    self.send_response(200)
                self.send_header("Content-Type", NATIVE.get(path.suffix.lower(), "application/octet-stream"))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                if head:
                    return
                with path.open("rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0 and (chunk := f.read(min(256 * 1024, left))):
                        try:
                            self.wfile.write(chunk)
                        except OSError:
                            return
                        left -= len(chunk)

            def _transcode(self, path: Path, head: bool):
                from .providers.ytdlp import ffmpeg_path
                ff = ffmpeg_path()
                if not ff:
                    return self._deny(415)
                self.send_response(200)
                self.send_header("Content-Type", "audio/flac")
                self.send_header("Connection", "close")
                self.end_headers()
                if head:
                    return
                proc = subprocess.Popen([ff, "-nostdin", "-loglevel", "error", "-i", str(path), "-vn", "-map", "0:a:0",
                                         "-f", "flac", "pipe:1"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        stdin=subprocess.DEVNULL, shell=False)
                try:
                    while chunk := proc.stdout.read(64 * 1024):
                        self.wfile.write(chunk)
                except OSError:
                    pass
                finally:
                    proc.kill()
                    proc.wait()
                self.close_connection = True

        try:
            self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        except OSError as e:
            raise SonosError(f"Could not open the Sonos stream port {self.port} ({e.strerror or e})") from e
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, name="sonos-stream", daemon=True).start()

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()


# ---------------------------------------------------------------------------- player

class SonosPlayer:
    """One Sonos group as a NoTrackTunes player: plays the shared queue, like the multi-room player."""

    kind = "sonos"

    def __init__(self, hub, ip: str, uuid: str, name: str, get_queue, track_path, stream: StreamServer,
                 on_finished=None, soap=_soap):
        self.id = f"sonos:{uuid}"
        self.name = f"{name} (Sonos)"
        self.ip, self.hub = ip, hub
        self.get_queue, self.track_path, self.stream = get_queue, track_path, stream
        self.on_finished = on_finished
        self.soap = soap
        self.index, self.position, self.duration = 0, 0.0, None
        self.paused, self.volume, self.error = True, None, None
        self._polled = 0.0
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._loaded_track: int | None = None
        self.queue: list[dict] = []    # the songs it was started with (others may change the shared queue meanwhile)
        self._quiet_until = 0.0        # don't let a stale poll undo a command that was just sent
        self._loaded_at = 0.0
        self._seen_playing = False
        threading.Thread(target=self._poll_loop, name="sonos-poll", daemon=True).start()

    def _q(self) -> list[dict]:
        return self.queue or self.get_queue()

    def state(self) -> dict:
        q = self._q()
        t = q[self.index] if 0 <= self.index < len(q) else {}
        return {"track_id": t.get("id"), "title": t.get("title"), "artist": t.get("artist"), "album": t.get("album"),
                "duration": self.duration or t.get("duration"), "position": self.position, "paused": self.paused,
                "volume": self.volume, "queue_index": self.index, "error": self.error, "updated": time.time()}

    def handle(self, cmd: dict) -> None:
        a = cmd["action"]
        try:
            with self._lock:
                self._quiet_until = time.monotonic() + 3
                if a == "load":
                    self.queue = list(self.get_queue())
                    self.index = cmd["queue_index"]
                    self._load(cmd.get("position", 0.0), cmd.get("autoplay", True))
                elif a == "play" or (a == "toggle" and self.paused):
                    if self._loaded_track is None:
                        self._load(self.position, True)
                    else:
                        self._play()
                        self.paused = False
                elif a == "pause" or a == "toggle":
                    self.soap(self.ip, "AVTransport", "Pause", {"InstanceID": 0})
                    self.paused = True
                elif a == "seek":
                    self.position = float(cmd.get("position", 0.0))
                    self.soap(self.ip, "AVTransport", "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": _hms(self.position)})
                elif a == "next":
                    self.index += 1
                    self._load(0.0, not self.paused)
                elif a == "prev":
                    if self.position <= 3:
                        self.index = max(0, self.index - 1)
                    self._load(0.0, not self.paused)
                elif a == "volume":
                    v = max(0.0, min(1.0, float(cmd.get("volume", 0.5))))
                    self.soap(self.ip, "RenderingControl", "SetVolume",
                              {"InstanceID": 0, "Channel": "Master", "DesiredVolume": round(v * 100)})
                    self.volume = v
                self.error = None
        except SonosError as e:
            self.error = str(e)
        except Exception as e:   # missing file, network trouble…: show it instead of silently keeping the old song
            self.error = getattr(e, "detail", None) or str(e) or type(e).__name__
        self.hub.local_state_changed(self)

    def _play(self) -> None:
        # Right after SetAVTransportURI the speaker can still be "TRANSITIONING" and refuse Play (UPnP 701).
        for attempt in range(4):
            try:
                self.soap(self.ip, "AVTransport", "Play", {"InstanceID": 0, "Speed": 1})
                return
            except SonosError:
                if attempt == 3:
                    raise
                time.sleep(0.5)

    def _load(self, position: float, play: bool) -> None:
        q = self._q()
        if not 0 <= self.index < len(q):
            self.paused, self._loaded_track = True, None
            try:
                self.soap(self.ip, "AVTransport", "Stop", {"InstanceID": 0})
            except SonosError:
                pass
            return
        t = q[self.index]
        path = self.track_path(t["id"])
        url, mime = self.stream.url(local_ip_for(self.ip), t["id"], path, t.get("duration"))
        didl = ('<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                f'<item id="ntt{t["id"]}" parentID="ntt" restricted="true">'
                f'<dc:title>{html.escape(t.get("title") or path.stem)}</dc:title>'
                f'<dc:creator>{html.escape(t.get("artist") or "")}</dc:creator>'
                f'<upnp:album>{html.escape(t.get("album") or "")}</upnp:album>'
                f'<upnp:class>object.item.audioItem.musicTrack</upnp:class>'
                f'<res protocolInfo="http-get:*:{mime}:*">{html.escape(url)}</res></item></DIDL-Lite>')
        self.soap(self.ip, "AVTransport", "SetAVTransportURI", {"InstanceID": 0, "CurrentURI": url, "CurrentURIMetaData": didl})
        self._loaded_track = t["id"]
        self._loaded_at, self._seen_playing = time.monotonic(), False
        self.position, self.duration = position, t.get("duration")
        if position > 1:
            try:
                self.soap(self.ip, "AVTransport", "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": _hms(position)})
            except SonosError:
                pass
        if play:
            self._play()
        self.paused = not play

    def _poll_loop(self) -> None:
        """Follow the speaker: position, volume, pause from the Sonos app, and next song at the end."""
        while not self._stop.wait(2):
            if self._loaded_track is None and self.volume is not None:
                continue
            try:
                vol = _tag(self.soap(self.ip, "RenderingControl", "GetVolume", {"InstanceID": 0, "Channel": "Master"}),
                           "CurrentVolume")
                if vol is not None:
                    self.volume = int(vol) / 100
                if self._loaded_track is None:
                    continue
                info = self.soap(self.ip, "AVTransport", "GetPositionInfo", {"InstanceID": 0})
                tstate = _tag(self.soap(self.ip, "AVTransport", "GetTransportInfo", {"InstanceID": 0}),
                              "CurrentTransportState") or ""
                uri = _tag(info, "TrackURI") or ""
                with self._lock:
                    if f"/s/{self._loaded_track}/" not in uri:
                        # someone started something else from the Sonos app: let go
                        self._loaded_track, self.paused = None, True
                    else:
                        self.position = _secs(_tag(info, "RelTime"))
                        self.duration = _secs(_tag(info, "TrackDuration")) or self.duration
                        was_playing = not self.paused
                        quiet = time.monotonic() < self._quiet_until
                        if tstate == "PLAYING":
                            self._seen_playing = True
                            if not quiet:
                                self.paused = False
                        elif tstate == "PAUSED_PLAYBACK":
                            if not quiet:
                                self.paused = True
                        elif tstate in ("STOPPED", "NO_MEDIA_PRESENT") and was_playing and not quiet and not self._seen_playing:
                            # never started: the speaker couldn't fetch or play the file. Say so instead of
                            # showing "playing" (or racing through the whole queue).
                            if time.monotonic() - self._loaded_at > 8:
                                self.paused = True
                                self.error = ("The speaker couldn't play this song. Check that it can reach this "
                                              f"computer on port {self.stream.port} (firewall).")
                                self.hub.local_state_changed(self)
                                continue
                        elif tstate == "STOPPED" and was_playing and not quiet:
                            # finished: count the play and go on with the queue
                            q = self._q()
                            if self.on_finished and 0 <= self.index < len(q):
                                self.on_finished(q[self.index])
                            self.index += 1
                            self._load(0.0, True)
                    if self._seen_playing:
                        self.error = None
            except SonosError as e:
                self.error = str(e)
            except Exception:
                log.exception("sonos poll")
            self.hub.local_state_changed(self)

    def close(self) -> None:
        self._stop.set()


class SonosManager:
    """Finds the speakers (at start and on demand) and keeps one player per Sonos group in the hub."""

    def __init__(self, hub, get_queue, track_path, stream: StreamServer, on_finished=None,
                 discover_fn=discover, groups_fn=zone_groups):
        self.hub, self.get_queue, self.track_path, self.stream = hub, get_queue, track_path, stream
        self.on_finished = on_finished
        self.discover_fn, self.groups_fn = discover_fn, groups_fn
        self.players: dict[str, SonosPlayer] = {}
        self.last_error: str | None = None
        self.last_scan: float | None = None
        self._lock = threading.Lock()

    def scan(self) -> list[dict]:
        with self._lock:
            try:
                ips = self.discover_fn()
                groups: dict[str, dict] = {}
                for ip in ips:
                    try:
                        for g in self.groups_fn(ip):
                            groups[g["uuid"]] = g
                        break  # every speaker knows the whole household
                    except SonosError:
                        continue
                for uuid, g in groups.items():
                    pid = f"sonos:{uuid}"
                    if pid not in self.players:
                        p = SonosPlayer(self.hub, g["ip"], uuid, g["name"], self.get_queue, self.track_path,
                                        self.stream, self.on_finished)
                        self.players[pid] = p
                        self.hub.add_local_player(p)
                    else:
                        self.players[pid].ip = g["ip"]
                        self.players[pid].name = f"{g['name']} (Sonos)"
                        self.hub.players.get(pid, {})["name"] = self.players[pid].name
                for pid in [p for p in self.players if p.split(":", 1)[1] not in groups]:
                    self.players.pop(pid).close()
                    self.hub.remove_local_player(pid)
                self.last_error = None if ips else "No Sonos speakers found on this network"
            except OSError as e:
                self.last_error = f"Search failed: {e}"
            self.last_scan = time.time()
            self.hub.broadcast()
            return [{"id": p.id, "name": p.name, "ip": p.ip} for p in self.players.values()]

    def start(self) -> None:
        def loop():
            while True:
                self.scan()
                time.sleep(300)
        threading.Thread(target=loop, name="sonos-discover", daemon=True).start()

    def stop(self) -> None:
        for p in self.players.values():
            p.close()
