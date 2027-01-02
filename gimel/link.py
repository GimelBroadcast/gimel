# -*- coding: utf-8 -*-
"""
GIMEL Link: live audio from one place to another over the internet, both ways.

One end waits (the studio, with a port open on its router) and the other calls (the remote, which needs
nothing open). Each end sends what comes in through its input and plays what the other one sends: the
programme one way and the return the other. Either of them can be left empty.

What arrives can also go straight into a GIMEL Playout on the same machine, without a card in between: as
http://127.0.0.1:8968/live.wav, for an event of the "network join" kind or for a scheduled recording.
"""

import os
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from . import config as config_module
from . import net, paths
from .config import Output
from .engine import WITHOUT_CARD, Engine
from .feed import Feed
from .language import tr
from .net import FS
from .nexus import _Tap
from .remote import Door

PORT, LIVE_PORT = 8965, 8968


@dataclass
class LinkConfig:
    name: str = "GIMEL Link"
    role: str = "call"               # call | wait
    address: str = ""                # role = call: who is called
    port: int = PORT
    key: str = ""
    input: str = ""                  # what is sent: "API|name", "-" nothing, empty = the default input
    url: str = ""                    # or a stream, which goes before the input
    gain_db: float = 0.0
    codec: str = "opus"
    bitrate: int = 160
    cushion_ms: int = 250            # what is kept in hand of what arrives
    output: Output = field(default_factory=Output)
    live: bool = False               # offer what arrives to the Playout of this machine
    control_key: str = ""            # for GIMEL Control; empty = it does not get in
    auto_start: bool = False
    language: str = "es"


class LinkEngine(Engine):
    def __init__(self):
        super().__init__(FS)
        self.feed = Feed(0.25)

    def _mix_down(self):
        self._commands()
        x, _, _ = self.feed.read(self.B)
        self._mix[:] = x
        if float(np.abs(x).max()) > self.silence_threshold:
            self.f_sound = self.m
        self.m += self.B
        return self._mix


class _Out:
    """Takes the input, measures it, and hands it to the connection."""

    def __init__(self, link):
        self.link = link
        self.frame = 0

    def push(self, x, frame=None) -> None:
        k = self.link
        y = x * np.float32(10.0 ** (k.cfg.gain_db / 20.0)) if k.cfg.gain_db else x
        if k.muted:
            y = np.zeros_like(y)
        p = np.abs(y).max(axis=0) if len(y) else (0.0, 0.0)
        k.vu_in = [max(float(p[0]), k.vu_in[0]), max(float(p[-1]), k.vu_in[1])]
        s = k._sender
        if s is not None and s.conn.open:
            s.feed(self.frame, y)
        self.frame += len(y)


class Link:
    def __init__(self, data: str, cfg: LinkConfig = None):
        self.path_cfg = os.path.join(data, "link.json")
        self.cfg = cfg or config_module.load_as(LinkConfig, self.path_cfg)
        self.ffmpeg = paths.find_ffmpeg()
        self.engine = LinkEngine()
        self.running = False
        self.muted = False
        self.vu_in = [0.0, 0.0]
        self.notices = deque(maxlen=60)
        self._vu = [0.0, 0.0]
        self._vin = [0.0, 0.0]
        self._tap = self._client = self._server = self._conn = self._sender = self._receiver = self._http = None
        self._listeners = []
        self._lock = threading.RLock()
        self.door = Door("link", lambda: self.cfg.name, self.state, self.act)
        self.door.open(self.cfg.control_key)

    def notice(self, text: str) -> None:
        self.notices.append((time.time(), text))

    def start(self) -> tuple:
        if self.running:
            return True, ""
        c = self.cfg
        if not self.ffmpeg:
            return False, tr("ffmpeg cannot be found.")
        if not c.key:
            return False, tr("Set a password first: without one, nobody can connect.")
        self.engine.feed = Feed(max(0.06, c.cushion_ms / 1000.0))
        s = c.output
        self.engine.volume, self.engine.limiter = 10.0 ** (s.volume_db / 20.0), s.limiter
        notice = ""
        try:
            notice = self.engine.open(s.api, s.device, s.latency_ms / 1000.0)
        except Exception as e:
            return False, tr("Cannot open the audio output: %s") % e
        if c.role == "wait":
            self._server = net.Server(c.port, c.key, c.name, self._joined)
            if not self._server.start():
                self.engine.close()
                return False, self._server.error
        else:
            self._client = net.Client(c.address, c.port, c.key, "link", c.name, self._joined)
        if c.url.strip() or c.input != "-":
            self._tap = _Tap(self.ffmpeg, c.url.strip() or "input:" + c.input, _Out(self))
            self._tap.prepare()
        if c.live:
            self._serve_live()
        self.running = True
        return True, notice

    def stop(self) -> None:
        self.running = False
        if self._http is not None:
            self.engine.taps.clear()
            self._listeners = []
            self._http.shutdown()
            self._http.server_close()
        for x in (self._tap, self._client, self._conn, self._sender, self._receiver):
            if x is not None:
                x.close()
        if self._server is not None:
            self._server.stop()
        self.engine.close()
        self._tap = self._client = self._server = self._conn = self._sender = self._receiver = self._http = None

    def close(self) -> None:
        self.stop()
        self.door.close()

    def save_config(self, cfg: LinkConfig) -> str:
        running = self.running
        if running:
            self.stop()
        self.cfg = cfg
        config_module.save(cfg, self.path_cfg)
        self.door.open(cfg.control_key)
        return self.start()[1] if running else ""

    def _joined(self, conn) -> None:
        with self._lock:
            old = self._conn, self._sender, self._receiver
            self._conn = conn
            self._sender = net.AudioSender(self.ffmpeg, conn, self.cfg.codec, self.cfg.bitrate)
            self._receiver = net.AudioReceiver(self.ffmpeg, conn, lambda f, x: self.engine.feed.push(x, f))
            self.engine.feed.reset()
        for x in old:
            if x is not None:
                x.close()
        who = conn.peer.get("name") or conn.address
        self.notice(tr("Connected to %s") % who)
        conn.on_close = lambda c: self.running and c is self._conn and self.notice(tr("The connection with %s was lost") % who)

    # ------------------------------------------------------------ straight to the Playout

    def _serve_live(self) -> None:
        me = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                q = deque(maxlen=200)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.end_headers()
                # a WAV that never ends: the lengths, at their maximum
                self.wfile.write(b"RIFF\xff\xff\xff\xffWAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, FS, FS * 4, 4, 16)
                                 + b"data\xff\xff\xff\xff")
                me._listeners.append(q)
                try:
                    while me.running and q in me._listeners:
                        if not q:
                            time.sleep(0.01)
                            continue
                        self.wfile.write(q.popleft())
                except OSError:
                    pass
                if q in me._listeners:
                    me._listeners.remove(q)

            def log_message(self, *_):
                pass

        def tap(block):
            if me._listeners:
                b = (np.clip(block, -1, 1) * 32767.0).astype("<i2").tobytes()
                for q in list(me._listeners):
                    q.append(b)
        try:
            self._http = ThreadingHTTPServer(("127.0.0.1", LIVE_PORT), Handler)
        except OSError as e:
            self.notice(tr("The audio cannot be offered to the Playout: %s") % e)
            return
        self._http.daemon_threads = True
        self.engine.taps.append(tap)
        threading.Thread(target=self._http.serve_forever, daemon=True, name="link-live").start()

    # ------------------------------------------------------------ state

    def act(self, d: dict) -> tuple:
        what = d.get("action")
        if what == "start":
            return self.start()
        if what == "stop":
            self.stop()
            return True, ""
        if what == "mute":
            self.muted = bool(d.get("on"))
            return True, ""
        return False, tr("unknown action")

    def state(self) -> dict:
        l, r, _ = self.engine.levels()
        self._vu = [max(l, self._vu[0] * 0.8), max(r, self._vu[1] * 0.8)]
        a, self.vu_in = self.vu_in, [0.0, 0.0]
        self._vin = [max(a[0], self._vin[0] * 0.8), max(a[1], self._vin[1] * 0.8)]
        c = self._conn
        ok = c is not None and c.open
        error = ""
        if self.running and not ok:
            error = self._client.error if self._client is not None else \
                (self._server.last_error if self._server is not None else "")
        return {"program": "link", "station": self.cfg.name, "on_air": self.running, "connected": ok,
                "peer": (c.peer.get("name") or c.address) if ok else "", "rtt": c.rtt if ok else 0.0, "error": error,
                "vu": list(self._vu), "vu_in": list(self._vin), "hearing": self.engine.feed.running,
                "delay": self.engine.feed.level() + self.engine.latency() if self.running else 0.0,
                "gaps": self.engine.feed.gaps, "muted": self.muted,
                "input_error": self._tap.error if self._tap is not None else "",
                "no_card": self.cfg.output.api == WITHOUT_CARD,
                "notices": [{"t": t, "text": x} for t, x in self.notices], "clock": time.time()}
