"""Live playback: remote control, transfer between players, and multi-room output.

Every browser connected to this server registers as a *player* over a WebSocket.
Any client can see all players and send them commands (play/pause/seek/...),
or transfer playback from one player to another at the same position.

The optional multi-room player (features.multiroom) plays on the server itself:
it decodes with ffmpeg and streams raw PCM to a local Snapcast server, which
plays it in sync on all your Snapcast speakers.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

ACTIONS = {"play", "pause", "toggle", "next", "prev", "seek", "volume", "load"}
MAX_MSG = 64 * 1024


def _clean_state(s: dict) -> dict:
    """Only keep known fields with sane types from a client-reported state."""
    out = {}
    if isinstance(s.get("track_id"), int):
        out["track_id"] = s["track_id"]
    for k in ("title", "artist", "album"):
        if isinstance(s.get(k), str):
            out[k] = s[k][:300]
    for k in ("position", "duration"):
        if isinstance(s.get(k), (int, float)) and 0 <= s[k] < 10**7:
            out[k] = float(s[k])
    if isinstance(s.get("volume"), (int, float)):
        out["volume"] = min(1.0, max(0.0, float(s["volume"])))
    if isinstance(s.get("queue_index"), int):
        out["queue_index"] = s["queue_index"]
    out["paused"] = bool(s.get("paused", True))
    out["updated"] = time.time()
    return out


def clean_command(msg: dict) -> dict | None:
    action = msg.get("action")
    if action not in ACTIONS:
        return None
    cmd = {"action": action}
    if action in ("seek", "load") and isinstance(msg.get("position"), (int, float)):
        cmd["position"] = max(0.0, float(msg["position"]))
    if action == "volume" and isinstance(msg.get("volume"), (int, float)):
        cmd["volume"] = min(1.0, max(0.0, float(msg["volume"])))
    if action == "load":
        if not isinstance(msg.get("queue_index"), int):
            return None
        cmd["queue_index"] = msg["queue_index"]
        cmd["autoplay"] = bool(msg.get("autoplay", True))
    return cmd


class _Outbox:
    """Per-connection outgoing queue, safe to feed from any thread or event loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop, maxsize: int = 256):
        self.loop = loop
        self.queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize)

    def put(self, msg: str | None) -> None:
        def _put():
            try:
                self.queue.put_nowait(msg)
            except asyncio.QueueFull:
                pass  # a stuck client must not block everyone else
        try:
            self.loop.call_soon_threadsafe(_put)
        except RuntimeError:
            pass  # loop closed


class Hub:
    def __init__(self):
        self.players: dict[str, dict] = {}     # id -> {name, kind, state, outbox}
        self.clients: dict[str, _Outbox] = {}  # connection id -> outbox (receives broadcasts)
        self._local: dict[str, object] = {}    # server-side players (multi-room)
        self._lock = threading.Lock()

    # ---- registry ----
    def snapshot(self) -> list[dict]:
        return [{"id": pid, "name": p["name"], "kind": p["kind"], "state": p["state"]}
                for pid, p in self.players.items()]

    def library_changed(self) -> None:
        """Tell every open app/browser that the library changed on disk (they reload their lists)."""
        msg = json.dumps({"type": "library"})
        with self._lock:
            outboxes = list(self.clients.values())
        for box in outboxes:
            box.put(msg)

    def broadcast(self) -> None:
        with self._lock:
            msg = json.dumps({"type": "players", "players": self.snapshot()})
            outboxes = list(self.clients.values())
        for box in outboxes:
            box.put(msg)

    def add_local_player(self, player) -> None:
        self._local[player.id] = player
        self.players[player.id] = {"name": player.name, "kind": player.kind, "state": player.state(), "outbox": None}

    def remove_local_player(self, pid: str) -> None:
        self._local.pop(pid, None)
        self.players.pop(pid, None)
        self.broadcast()

    def local_state_changed(self, player) -> None:
        if player.id in self.players:
            self.players[player.id]["state"] = player.state()
            self.broadcast()

    # ---- messages ----
    async def command(self, target: str, cmd: dict) -> bool:
        p = self.players.get(target)
        if p is None:
            return False
        if target in self._local:
            await asyncio.to_thread(self._local[target].handle, cmd)
            return True
        p["outbox"].put(json.dumps({"type": "command", **cmd}))
        return True

    async def transfer(self, source: str, target: str) -> bool:
        """Pause `source` and continue the same track at the same position on `target`."""
        src = self.players.get(source)
        if src is None or target not in self.players or source == target:
            return False
        st = dict(src["state"])
        pos = st.get("position", 0.0)
        if not st.get("paused") and "updated" in st:
            pos += time.time() - st["updated"]  # it kept playing since its last report
        if "queue_index" not in st:
            return False
        await self.command(source, {"action": "pause"})
        return await self.command(target, {"action": "load", "queue_index": st["queue_index"],
                                           "position": pos, "autoplay": True})

    async def handle_socket(self, ws, name: str, kind: str = "browser") -> None:
        """Lifecycle of one browser connection (both a controller and a player)."""
        pid = str(uuid.uuid4())
        box = _Outbox(asyncio.get_running_loop())

        async def sender():
            while (msg := await box.queue.get()) is not None:
                await ws.send_text(msg)

        send_task = asyncio.create_task(sender())
        box.put(json.dumps({"type": "welcome", "player_id": pid}))
        with self._lock:
            self.clients[pid] = box
            self.players[pid] = {"name": name[:60] or "Browser", "kind": kind if kind in ("browser", "phone") else "browser",
                                 "state": {"paused": True, "updated": time.time()}, "outbox": box}
        self.broadcast()
        try:
            while True:
                raw = await ws.receive_text()
                if len(raw) > MAX_MSG:
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                kind = msg.get("type")
                if kind == "state" and isinstance(msg.get("state"), dict):
                    self.players[pid]["state"] = _clean_state(msg["state"])
                    self.broadcast()
                elif kind == "rename" and isinstance(msg.get("name"), str):
                    self.players[pid]["name"] = msg["name"][:60] or "Browser"
                    self.broadcast()
                elif kind == "command" and isinstance(msg.get("target"), str):
                    cmd = clean_command(msg)
                    if cmd:
                        await self.command(msg["target"], cmd)
                elif kind == "transfer":
                    await self.transfer(str(msg.get("source")), str(msg.get("target")))
        finally:
            with self._lock:
                self.clients.pop(pid, None)
                self.players.pop(pid, None)
            box.put(None)
            send_task.cancel()
            self.broadcast()


# ---------------------------------------------------------------------------
# Multi-room: server-side player streaming to Snapcast
# ---------------------------------------------------------------------------

class SnapcastPlayer:
    """Plays the shared queue on the server, streaming PCM to a Snapcast TCP source.

    Snapserver config:  source = tcp://127.0.0.1:4953?name=NoTrackTunes&mode=server
    """

    RATE, CHANNELS, BYTES = 48000, 2, 2
    kind = "multiroom"

    def __init__(self, hub: Hub, get_queue, track_path, host: str = "127.0.0.1", port: int = 4953,
                 name: str = "Multi-room (Snapcast)", on_finished=None):
        self.id = "multiroom"
        self.name = name
        self.hub = hub
        self.get_queue = get_queue          # () -> list[dict] tracks
        self.track_path = track_path        # (track_id) -> Path (validated)
        self.host, self.port = host, port
        self.on_finished = on_finished      # (track) -> None, e.g. count a play
        self.index = 0
        self.position = 0.0
        self.volume = 1.0
        self.paused = True
        self.error: str | None = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None

    def state(self) -> dict:
        with self._lock:
            q = self.get_queue()
            t = q[self.index] if 0 <= self.index < len(q) else {}
            return {"track_id": t.get("id"), "title": t.get("title"), "artist": t.get("artist"),
                    "album": t.get("album"), "duration": t.get("duration"), "position": self.position,
                    "paused": self.paused, "volume": self.volume, "queue_index": self.index,
                    "error": self.error, "updated": time.time()}

    def handle(self, cmd: dict) -> None:
        a = cmd["action"]
        with self._lock:
            if a == "load":
                self.index, self.position = cmd["queue_index"], cmd.get("position", 0.0)
                self._restart(play=cmd.get("autoplay", True))
            elif a == "play" or (a == "toggle" and self.paused):
                self._restart(play=True)
            elif a == "pause" or a == "toggle":
                self._halt()
            elif a == "seek":
                self.position = cmd.get("position", 0.0)
                self._restart(play=not self.paused)
            elif a == "next":
                self.index, self.position = self.index + 1, 0.0
                self._restart(play=not self.paused)
            elif a == "prev":
                self.index, self.position = (self.index if self.position > 3 else max(0, self.index - 1)), 0.0
                self._restart(play=not self.paused)
            elif a == "volume":
                self.volume = cmd.get("volume", 1.0)
                self._restart(play=not self.paused)  # volume is applied in the ffmpeg filter
        self.hub.local_state_changed(self)

    # ---- internals ----
    def _halt(self) -> None:
        # Signal the stream and kill ffmpeg; never wait for the thread (it may need our lock).
        self._stop.set()
        proc = self._proc
        if proc and proc.poll() is None:
            proc.kill()
        self.paused = True

    def _restart(self, play: bool) -> None:
        self._halt()
        if not play:
            return
        q = self.get_queue()
        if not 0 <= self.index < len(q):
            self.paused = True
            return
        self._stop = threading.Event()
        self.paused = False
        self.error = None
        threading.Thread(target=self._run, args=(q[self.index], self.position, self._stop),
                         name="snapcast", daemon=True).start()

    def _run(self, track: dict, start: float, stop: threading.Event) -> None:
        from .providers.ytdlp import ffmpeg_path
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            self._fail("ffmpeg is required for multi-room playback")
            return
        try:
            path: Path = self.track_path(track["id"])
        except Exception:
            self._fail("Track file not available")
            return
        bytes_per_sec = self.RATE * self.CHANNELS * self.BYTES
        # argv list, no shell; "-re" paces output at real-time speed for Snapcast.
        argv = [ffmpeg, "-nostdin", "-loglevel", "error", "-re", "-ss", f"{start:.3f}", "-i", str(path),
                "-vn", "-af", f"volume={self.volume:.2f}", "-f", "s16le", "-acodec", "pcm_s16le",
                "-ac", str(self.CHANNELS), "-ar", str(self.RATE), "pipe:1"]
        proc = None
        try:
            sock = socket.create_connection((self.host, self.port), timeout=5)
        except OSError as e:
            self._fail(f"Snapcast server not reachable at {self.host}:{self.port} ({e.strerror or e})")
            return
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL, shell=False)
            with self._lock:
                if stop.is_set():  # paused before we even started
                    proc.kill()
                else:
                    self._proc = proc
            sent, last_report = 0, 0.0
            while not stop.is_set():
                chunk = proc.stdout.read(4096)
                if not chunk:
                    break
                sock.sendall(chunk)
                sent += len(chunk)
                if not stop.is_set():  # a stale stream must not overwrite a newer position
                    self.position = start + sent / bytes_per_sec
                if time.time() - last_report > 2:
                    last_report = time.time()
                    self.hub.local_state_changed(self)
            finished = not stop.is_set()
        except OSError as e:
            self._fail(f"Multi-room stream interrupted: {e}")
            finished = False
        finally:
            if proc:
                proc.kill()
                proc.wait(timeout=5)
            sock.close()
        if finished:
            if self.on_finished:
                try:
                    self.on_finished(track)
                except Exception:
                    log.exception("on_finished failed")
            with self._lock:
                if stop.is_set():
                    return  # someone paused/skipped meanwhile
                self.index, self.position = self.index + 1, 0.0
                self._restart(play=True)
            self.hub.local_state_changed(self)

    def _fail(self, msg: str, stop: threading.Event | None = None) -> None:
        with self._lock:
            self.error, self.paused = msg, True
        self.hub.local_state_changed(self)
