# -*- coding: utf-8 -*-
"""
What the Playout hands over to the rest of the network: its audio, numbered sample by sample, and its
CUEs. To two places, each with its own connection:

    the CUE Server, which passes it on to the local stations (GIMEL Nexus)
    the DIRECT LINK: a GIMEL Nexus of this station, which puts this Playout on air when the network
    sends a local programming CUE

The CUEs leave as soon as the break is known (a few seconds early), saying on which frame they have to be
executed. They are of two kinds: `ads`, one per ad / break block, and `local`, one per local programming
window (config.LocalWindow).
"""

import heapq
import itertools
import threading
import time
from datetime import datetime

from . import net
from .language import tr
from .nexus import CUE_PORT, DIRECT_PORT, direct_key

EARLY = 1.0              # s ahead the rejoin CUE is sent


class _Link:
    """The engine's output to one place."""

    def __init__(self, ffmpeg: str, engine, address: str, port: int, key: str, name: str, codec: str, bitrate: int):
        self._ffmpeg, self._engine = ffmpeg, engine
        self._codec, self._bitrate = codec, bitrate
        self._sender = None
        self.state = {}
        self.client = net.Client(address, port, key, "playout", name, self._joined)

    def _joined(self, conn) -> None:
        old, self._sender = self._sender, net.AudioSender(self._ffmpeg, conn, self._codec, self._bitrate)
        if old is not None:
            old.close()

        def message(_, d):
            if d.get("type") == "state":
                self.state = d
        conn.on_message = message

    def tap(self, block) -> None:
        s = self._sender
        if s is not None and s.conn.open:
            # the limiter holds one block back: what comes out now is the last but one that was mixed
            s.feed(self._engine.m - 2 * self._engine.B, block)

    def clock(self) -> None:
        self.client.send({"type": "clock", "wall": self._engine.wall_at(0)})

    def close(self) -> None:
        self.client.close()
        if self._sender is not None:
            self._sender.close()


class NetworkOut:
    def __init__(self, ffmpeg: str, engine):
        self._ffmpeg = ffmpeg
        self._engine = engine
        self._cfg = None
        self._station = ""
        self._server = self._direct = None
        self._lock = threading.RLock()
        self._heap, self._seq = [], itertools.count()
        self._sent_windows = {}
        self.airing = lambda: False             # set by the core: whether the Playout is on air
        self._end = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="network").start()

    def configure(self, cfg, station: str) -> None:
        with self._lock:
            old = self._cfg
            self._cfg = cfg
            if old is not None and self._station == station and \
                    all(getattr(old, k) == getattr(cfg, k) for k in old.__dict__ if k != "windows"):
                return
            self._station = station
            self._close_links()
            if not self._ffmpeg:
                return
            if cfg.active and cfg.server.strip():
                self._server = _Link(self._ffmpeg, self._engine, cfg.server, CUE_PORT, cfg.key, station,
                                     cfg.codec, cfg.bitrate)
                self._engine.taps.append(self._server.tap)
            if cfg.direct:
                there = cfg.direct_host.strip()
                self._direct = _Link(self._ffmpeg, self._engine, there or "127.0.0.1", DIRECT_PORT,
                                     cfg.direct_key if there else direct_key(), station, "pcm", 0)
                self._engine.taps.append(self._direct.tap)

    def _close_links(self) -> None:
        for x in (self._server, self._direct):
            if x is not None:
                if x.tap in self._engine.taps:
                    self._engine.taps.remove(x.tap)
                x.close()
        self._server = self._direct = None

    def close(self) -> None:
        self._end.set()
        with self._lock:
            self._close_links()

    # ------------------------------------------------------------ CUEs

    def _send(self, d: dict) -> None:
        s = self._server
        if s is not None:
            s.client.send(dict(d, type="cue"))

    def announce(self, kind: str, f1: int, f2: int, name: str, codes: str = "") -> None:
        """A break from frame f1 to f2: its CUE now and the rejoin one in due course."""
        with self._lock:
            if self._server is None:
                return
            e = self._engine
            common = {"id": "%s-%d" % (kind, f1), "kind": kind, "block": name, "codes": codes,
                      "duration": (f2 - f1) / float(e.fs)}
            self._send(dict(common, event="break", frame=int(f1), wall=e.wall_at(f1)))
            heapq.heappush(self._heap, (e.wall_at(f2) - EARLY, next(self._seq),
                                        dict(common, event="endbreak", frame=int(f2)), int(f2)))

    def _windows(self) -> None:
        """Local programming: whatever starts within the next few seconds."""
        cfg, e = self._cfg, self._engine
        if cfg is None or self._server is None or not self.airing():
            return
        now = e.now()
        for w in cfg.windows:
            for h in (int(now // 3600) * 3600.0, int(now // 3600) * 3600.0 + 3600.0):
                # hours go by the clock on the wall: with a half-hour time zone, too
                d = datetime.fromtimestamp(h)
                h -= d.minute * 60
                d = datetime.fromtimestamp(h + 1)
                t = h + w.offset()
                key = (w.name, w.codes, int(t))
                if key in self._sent_windows or not -2.0 < t - now < 6.0 or not w.covers(d.weekday(), d.hour):
                    continue
                self._sent_windows[key] = now
                f1 = e.frame_at(t)
                self.announce("local", f1, f1 + int(round(w.duration * 60.0 * e.fs)), w.name, w.codes)
        for k in [k for k, t in self._sent_windows.items() if now - t > 7200.0]:
            del self._sent_windows[k]

    def _loop(self) -> None:
        n = 0
        while not self._end.wait(0.1):
            n += 1
            try:
                with self._lock:
                    now = self._engine.now()
                    while self._heap and self._heap[0][0] <= now:
                        _, _, d, f2 = heapq.heappop(self._heap)
                        self._send(dict(d, wall=self._engine.wall_at(f2)))
                    if n % 10 == 0:
                        for x in (self._server, self._direct):
                            if x is not None and self._engine.is_open():
                                x.clock()
                        self._windows()
            except Exception:
                pass                                      # the network never takes the broadcast down

    def state(self) -> dict:
        def one(x):
            if x is None:
                return None
            return {"connected": x.client.connected, "error": "" if x.client.connected else x.client.error,
                    "stations": x.state.get("stations", [])}
        with self._lock:
            return {"server": one(self._server), "direct": one(self._direct)}

    def text(self) -> str:
        s = self.state()
        res = []
        if s["server"] is not None:
            res.append(tr("CUE Server: ") + (tr("connected, %d local stations") % len(s["server"]["stations"])
                                             if s["server"]["connected"] else s["server"]["error"] or tr("connecting…")))
        if s["direct"] is not None:
            res.append(tr("Direct link to Nexus: ") + (tr("open") if s["direct"]["connected"]
                                                       else s["direct"]["error"] or tr("connecting…")))
        return "\n".join(res)
