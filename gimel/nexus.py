# -*- coding: utf-8 -*-
"""
GIMEL Nexus: the local station of a network.

It carries the network's feed and, when the CUE arrives, cuts away to local content and back. There
are two kinds of CUE:

    ads      the local spots, from a folder or playlist, for the length the CUE says
    local    local programming: the audio of this station's own GIMEL Playout, which hands it over
             through the DIRECT LINK (or whatever comes in through another input)

The feed arrives in one of three ways:

    network  from the GIMEL CUE Server, over the network or the internet. Each sample carries its
             number and so does each CUE: the cut falls on the exact sample, whatever the delay
    input    a line: an analogue input, a satellite receiver, a Dante Virtual Soundcard (which is one
             more input to the system)...
    url      a stream

With `input` and `url` nobody numbers the samples: the CUE says at what time the network broadcast
the cut, and it is executed at that time plus the delay of the feed (feed_delay_ms).

Cuts are HARD: one sample is the network's and the next one is local. There is no crossfade and the
two are never heard at once. That is not left to chance: the engine has one single source at each
instant (NexusEngine._mix_down), it does not mix them.

If the rejoin CUE got lost, Nexus goes back to the network when the announced length is over.
"""

import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
import typing

import numpy as np

from . import config as config_module
from . import net, paths
from .config import Icecast, Output
from .engine import Engine
from .feed import Feed
from .icecast import Broadcasts
from .language import N_, tr
from .library import Library
from .broadcast_log import BroadcastLog
from .net import FS
from .remote import Door
from .rotation import Rotation
from .sources import LiveSource

CUE_PORT = 8960                  # the CUE Server listens here
DIRECT_PORT = 8961               # the direct link: a Playout hands over its audio to Nexus
NETWORK, LOCAL = 0, 1
EVERYONE = "ALL"                 # as who a CUE is for: the same as nobody in particular


@dataclass
class NexusConfig:
    station: str = "GIMEL"
    feed: str = "network"            # network | input | url
    server: str = ""                 # CUE Server: host or host:port
    key: str = ""
    codec: str = "opus"              # opus | pcm
    bitrate: int = 192
    cushion: float = 2.0             # s of audio kept in hand (network feed)
    input: str = ""                  # feed = input: "API|name"
    url: str = ""                    # feed = url
    feed_delay_ms: float = 0.0       # feed = input / url: how late the feed arrives here
    ads: bool = True                 # obey the ad CUEs
    ads_source: str = ""             # folder or playlist with the local spots
    ads_order: str = "shuffle"
    ads_filler: str = ""             # what fills the time the spots leave
    local: bool = True               # obey the local programming CUEs...
    codes: str = ""                  # ...those for everyone, for this station by its name, or for one of these groups
    local_source: str = "playout"    # playout (direct link) | input
    local_input: str = ""
    direct_network: bool = False     # let a Playout on another machine use the direct link
    direct_key: str = ""
    fallback: str = ""               # folder or playlist for when the network is lost
    fallback_after: float = 5.0
    output: Output = field(default_factory=Output)
    icecast: typing.List[Icecast] = field(default_factory=list)
    target_lufs: float = -14.0
    control_key: str = ""            # for GIMEL Control; empty = it does not get in
    auto_start: bool = True
    language: str = "es"


class Spots:
    """
    The content of an ad break, whole in memory BEFORE the CUE arrives: that is what allows going
    from the network to the first spot on the next sample.
    """

    READY = 180.0                # s of spots kept decoded

    def __init__(self, ffmpeg: str, library: Library, rotation: Rotation, cfg):
        self._ffmpeg = ffmpeg
        self._lib = library
        self._rot = rotation
        self._cfg = cfg                 # function -> NexusConfig
        self._pcm = {}                  # path -> (track, samples)
        self._lock = threading.Lock()
        self.error = ""

    def _load(self, track) -> np.ndarray:
        from .program import decode
        x = decode(self._ffmpeg, track.path, begin=track.cue_in, dur=track.length)
        return x * np.float32(10.0 ** (track.gain_db(self._cfg().target_lufs) / 20.0))

    def _queue(self, source: str, order: str) -> list:
        res = []
        found = self._lib.list_files(source) if source else None
        for p in self._rot.queue(source, order, found, least=40)[:60] if found else []:
            t = self._lib.track(p, urgent=True)
            if t is not None and not t.error and t.length > 0.2:
                res.append(t)
        return res

    def refresh(self) -> None:
        """Keep what comes next decoded. Called every second from a normal thread."""
        c = self._cfg()
        want, total = [], 0.0
        for source, order, cap in ((c.ads_source, c.ads_order, self.READY), (c.ads_filler, "shuffle", 30.0)):
            total = 0.0
            for t in self._queue(source, order):
                if total > cap:
                    break
                if t not in want:
                    want.append(t)
                    total += t.length
        self.error = "" if want or not c.ads_source else tr("There are no spots to play in the folder")
        for t in want:
            if t.path not in self._pcm:
                try:
                    x = self._load(t)
                except Exception as e:
                    self.error = "%s: %s" % (t.name(), e)
                    continue
                with self._lock:
                    self._pcm[t.path] = (t, x)
        keep = {t.path for t in want}
        with self._lock:
            for p in [p for p in self._pcm if p not in keep]:
                del self._pcm[p]

    def build(self, seconds: float) -> list:
        """
        [(track, samples)] for a break of this length: the spots that fit, in their order, and then
        filler. With no length (0) everything that is ready goes, and the rejoin CUE cuts it.
        """
        c = self._cfg()
        with self._lock:
            pcm = dict(self._pcm)
        n = int(round(seconds * FS)) if seconds > 0 else 1 << 60
        res, used = [], 0
        ready = []
        for t in self._queue(c.ads_source, c.ads_order):
            if t.path in pcm and not any(t is r for r in ready):
                ready.append(t)
        if seconds > 0:
            ready = best_fit(ready, [len(pcm[t.path][1]) / FS for t in ready], seconds + 0.25)
        for t in ready:                                     # a quarter of a second over is let in: it gets cut
            res.append((t, pcm[t.path][1], True))
            used += len(pcm[t.path][1])
        if seconds > 0:
            i, filler = 0, [t for t in self._queue(c.ads_filler, "shuffle") if t.path in pcm]
            while filler and used < n and i < 200:
                t = filler[i % len(filler)]
                x = pcm[t.path][1][:n - used]
                if len(x) == n - used and len(x) > FS:      # the last one fades out instead of being chopped
                    x = x.copy()
                    k = min(2 * FS, len(x))
                    x[-k:] *= np.linspace(1.0, 0.0, k, dtype=np.float32)[:, None]
                res.append((t, x, False))
                used += len(x)
                i += 1
        return res

    def played(self, track, spot: bool) -> None:
        c = self._cfg()
        self._rot.consume(c.ads_source if spot else c.ads_filler, c.ads_order if spot else "shuffle", track.path)


def best_fit(items: list, seconds: list, room: float) -> list:
    """
    Of the spots that are due, the ones that fill the break best, in their order. Between two ways of filling
    it just as well, the one that uses those that come first.
    """
    step = 0.05
    top = int(room / step + 1e-6)
    best = {0: ()}                                        # steps filled -> which ones
    for i, s in enumerate(seconds[:60]):
        n = int(-(-s // step))                              # rounded up: better short than over
        if n > top:
            continue
        for t in sorted(best, reverse=True):
            if t + n <= top and t + n not in best:
                best[t + n] = best[t] + (i,)
    return [items[i] for i in best[max(best)]]


class NexusEngine(Engine):
    """
    The usual engine (card, limiter, meters, Icecast), with something else inside: at each sample,
    the network OR the local content.
    """

    def __init__(self, simulated: bool = False, t0: float = 0.0):
        super().__init__(FS, simulated, t0)
        self.feed = Feed(2.0)
        self.direct = Feed(0.5)            # local programming
        self.fallback = None               # function(n) -> block, when the network is lost
        self.where = NETWORK
        self.what = ""                     # "ads" | "local", while away
        self.pending = []                  # [[frame, in network frames or in engine frames, action, data]], in order
        self.done = deque()                # (what, engine frame, data): for the thread that keeps the log
        self._reel = []                    # what is left of the break: [track, samples, position, spot]
        self._plock = threading.Lock()

    def at(self, frame, numbered: bool, action: str, data=None) -> None:
        """
        Execute `action` ("away" | "back") at that frame; None = now, on the next sample. `numbered`:
        it is a frame of the network feed, not one of ours.
        """
        with self._plock:
            self.pending.append([frame, numbered, action, data])

    def forget(self, action: str) -> None:
        with self._plock:
            self.pending = [p for p in self.pending if p[2] != action]

    def _local(self, n: int, m: int) -> np.ndarray:
        if self.what == "local":
            return self.direct.read(n)[0]
        out = np.zeros((n, 2), dtype=np.float32)
        k = 0
        while k < n and self._reel:
            r = self._reel[0]
            if r[2] == 0:
                self.done.append(("spot", m + k, r[0], r[3]))
            x = r[1][r[2]:r[2] + n - k]
            out[k:k + len(x)] = x
            r[2] += len(x)
            k += len(x)
            if r[2] >= len(r[1]):
                self._reel.pop(0)
        return out

    def _mix_down(self) -> np.ndarray:
        B, m0 = self.B, self.m
        self._commands()
        net_block, first, pace = self.feed.read(B)
        if self.what != "local":
            self.direct.read(B)                        # it runs along, so that it is on time when it is its turn
        if first is None and self.fallback is not None:
            fb = self.fallback(B)
            if fb is not None:
                net_block = fb
        cuts = []
        with self._plock:
            rest = []
            for p in self.pending:
                frame, numbered, action, data = p
                if frame is None:
                    i = 0
                elif numbered:
                    i = None if first is None else int(np.ceil((frame - first) / pace - 1e-6))
                else:
                    i = frame - m0
                if i is None or i >= B:
                    rest.append(p)
                else:
                    cuts.append((max(0, i), action, data))
            self.pending = rest
        cuts.sort(key=lambda x: x[0])
        out = self._mix
        a = 0
        for i, action, data in cuts + [(B, "", None)]:
            if i > a:
                out[a:i] = net_block[a:i] if self.where == NETWORK else self._local(i - a, m0 + a)
                a = i
            if action == "away" and self.where == NETWORK:
                self.where, self.what = LOCAL, data["what"]
                self._reel = [[t, x, 0, spot] for t, x, spot in data.get("reel", ())]
                self.done.append(("away", m0 + i, data, None))
            elif action == "back" and self.where == LOCAL:
                self.where, self.what, self._reel = NETWORK, "", []
                self.done.append(("back", m0 + i, data, None))
        if float(np.abs(out).max()) > self.silence_threshold:
            self.f_sound = m0
        if self.probe is not None:
            self.probe(m0, out)
        self.m = m0 + B
        return out


class Nexus:
    """The whole program but the window."""

    def __init__(self, data: str, cfg: NexusConfig = None, engine: NexusEngine = None):
        self.data = data
        os.makedirs(data, exist_ok=True)
        self.path_cfg = os.path.join(data, "nexus.json")
        self.cfg = cfg or config_module.load_as(NexusConfig, self.path_cfg)
        self.ffmpeg = paths.find_ffmpeg()
        self.engine = engine or NexusEngine()
        folder = os.path.join(data, "nexus")
        os.makedirs(folder, exist_ok=True)
        self.library = Library(folder, self.ffmpeg)
        self.rotation = Rotation(os.path.join(folder, "rotation.json"))
        self.broadcast_log = BroadcastLog(os.path.join(folder, "registro"))
        self.spots = Spots(self.ffmpeg, self.library, self.rotation, lambda: self.cfg)
        self.broadcasts = Broadcasts(self.ffmpeg, self.engine)
        self.on_air = False
        self.error = ""
        self.notices = deque(maxlen=60)
        self.break_ = None              # the break under way or announced: {id, what, name, duration, end}
        self.playing = None             # the track of the local spot on air
        self._client = None
        self._receiver = None
        self._direct = None             # server of the direct link
        self._direct_conn = None
        self._direct_wall = None        # clock time of frame 0 of the local Playout
        self._feed_wall = None          # the same for the network feed
        self._live = []                 # card / URL readers
        self._vu = [0.0, 0.0]
        self._t_lost = 0.0
        self._fallback = None
        self._seen = deque(maxlen=50)   # CUE ids already obeyed
        self.door = Door("nexus", lambda: self.cfg.station, self.state, self.act)
        self.door.open(self.cfg.control_key)
        self._end = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="nexus").start()

    # ------------------------------------------------------------ start and stop

    def notice(self, text: str) -> None:
        self.notices.append((time.time(), text))

    def start(self) -> tuple:
        if self.on_air:
            return True, ""
        if not self.ffmpeg:
            return False, tr("ffmpeg cannot be found.")
        s = self.cfg.output
        self.engine.volume = 10.0 ** (s.volume_db / 20.0)
        self.engine.limiter = s.limiter
        self.engine.delay = s.delay_ms / 1000.0
        self._open_feeds()
        try:
            notice = self.engine.open(s.api, s.device, s.latency_ms / 1000.0)
        except Exception as e:
            self._close_feeds()
            return False, tr("Cannot open the audio output: %s") % e
        self.broadcasts.configure(self.cfg.icecast, self.cfg.station)
        self.broadcasts.start()
        self.on_air = True
        self.broadcast_log.write(time.time(), "system", N_("Broadcast started"))
        return True, notice

    def stop(self) -> None:
        if not self.on_air:
            return
        self.on_air = False
        self.broadcasts.stop()
        self.engine.close()
        self._close_feeds()
        self.engine.pending, self.engine.where = [], NETWORK
        self.break_ = None
        self.broadcast_log.write(time.time(), "system", N_("Broadcast stopped"))

    def close(self) -> None:
        self.stop()
        self.door.close()
        self._end.set()
        self.rotation.save()
        self.broadcast_log.flush()
        self.library.close()

    def save_config(self, cfg: NexusConfig) -> str:
        """Save and apply. What does not change does not stop."""
        running = self.on_air
        different = config_module.to_dict(cfg) != config_module.to_dict(self.cfg)
        self.cfg = cfg
        config_module.save(cfg, self.path_cfg)
        self.door.open(cfg.control_key)
        if running and different:
            self.stop()
            return self.start()[1]
        return ""

    def _open_feeds(self) -> None:
        c, e = self.cfg, self.engine
        numbered = c.feed == "network"
        e.feed = Feed(max(0.3, c.cushion) if numbered else 0.08 if c.feed == "input" else 1.0)
        e.direct = Feed(0.3 if c.local_source == "playout" else 0.08)
        self._feed_wall = self._direct_wall = None
        if numbered:
            self._client = net.Client(c.server, CUE_PORT, c.key, "nexus", c.station, self._joined,
                                      codec=c.codec, bitrate=c.bitrate)
        else:
            # the CUEs still come from the CUE Server; the audio does not
            if c.server.strip():
                self._client = net.Client(c.server, CUE_PORT, c.key, "nexus", c.station, self._joined, codec="")
            self._listen("input:" + c.input if c.feed == "input" else c.url, e.feed)
        if c.local and c.local_source == "playout":
            self._direct = net.Server(DIRECT_PORT, c.direct_key if c.direct_network else direct_key(), c.station,
                                      self._playout_in, "0.0.0.0" if c.direct_network else "127.0.0.1")
            if not self._direct.start():
                self.notice(tr("Direct link: %s") % self._direct.error)
        elif c.local:
            self._listen("input:" + c.local_input, e.direct)

    def _close_feeds(self) -> None:
        for x in [self._client, self._receiver, self._direct_conn] + self._live:
            if x is not None:
                x.close()
        if self._direct is not None:
            self._direct.stop()
        self._client = self._receiver = self._direct = self._direct_conn = None
        self._live = []

    def _listen(self, source: str, feed: Feed) -> None:
        s = _Tap(self.ffmpeg, source, feed)
        s.prepare()
        self._live.append(s)

    # ------------------------------------------------------------ what comes from the network

    def _joined(self, conn) -> None:
        conn.on_message = self._message
        if self.cfg.feed == "network":
            self.engine.feed.reset()
            if self._receiver is not None:
                self._receiver.close()
            self._receiver = net.AudioReceiver(self.ffmpeg, conn, lambda f, x: self.engine.feed.push(x, f))
        self.notice(tr("Connected to the CUE Server “%s”") % conn.peer.get("name", ""))

    def _playout_in(self, conn) -> None:
        """The local Playout has opened the direct link."""
        old, self._direct_conn = self._direct_conn, conn
        if old is not None:
            old.close()
        self.engine.direct.reset()
        receiver = net.AudioReceiver(self.ffmpeg, conn, lambda f, x: self.engine.direct.push(x, f))
        conn.on_close = lambda c: receiver.close()

        def message(c, d):
            if d.get("type") == "clock":
                self._direct_wall = float(d["wall"]) - c.offset
        conn.on_message = message
        self.notice(tr("Direct link open with the Playout “%s”") % conn.peer.get("name", ""))

    def _message(self, conn, d: dict) -> None:
        kind = d.get("type")
        if kind == "clock":
            self._feed_wall = float(d["wall"]) - conn.offset
        elif kind == "cue":
            self.cue(d, conn.offset)

    def cue(self, d: dict, offset: float = 0.0) -> None:
        """
        A CUE: {event: break | endbreak, id, kind: ads | local, frame, wall, duration, block}. `frame`
        is a sample of the network feed; `wall`, the time it was broadcast (on the server's clock).
        """
        c, e = self.cfg, self.engine
        if not self.on_air:
            return
        event, ident, what = d.get("event"), str(d.get("id", "")), "local" if d.get("kind") == "local" else "ads"
        numbered = c.feed == "network" and d.get("frame") is not None
        frame = d.get("frame") if numbered else None
        if not numbered and d.get("wall"):
            # late or not numbered: at its time plus the delay of the feed, and never before now
            t = float(d["wall"]) - offset + c.feed_delay_ms / 1000.0
            frame = max(e.m, e.frame_at(t))
        if event == "break":
            if (event, ident) in self._seen or not (c.local if what == "local" else c.ads):
                return
            self._seen.append((event, ident))
            wanted = config_module.codes(str(d.get("codes") or ""))
            mine = config_module.codes(c.codes) | config_module.codes(c.station.replace(",", " "))
            if what == "local" and wanted and EVERYONE not in wanted and not wanted & mine:
                return                                       # it is for other stations
            duration = float(d.get("duration") or 0.0)
            if what == "local" and c.local_source == "playout" and not self._link_alive():
                self.notice(tr("Local programming CUE ignored: the Playout is not on the direct link"))
                return
            reel = self.spots.build(duration) if what == "ads" else []
            if what == "ads" and not reel:
                self.notice(tr("Ad CUE ignored: there are no spots to play"))
                return
            gap = duration - sum(len(x) for _, x, _ in reel) / FS if what == "ads" and duration > 0 else 0.0
            if gap > 1.0:
                self.notice(tr("The local spots leave %.0f s of silence: add spots, or a filler folder") % gap)
            e.forget("back")
            self.break_ = {"id": ident, "what": what, "name": str(d.get("block") or ""), "duration": duration,
                           "t": None, "end": None}
            e.at(frame, numbered, "away", {"what": what, "reel": reel, "id": ident})
            if duration > 0:
                # the way back is already set, in case the rejoin CUE never arrives
                e.at(None if frame is None else frame + int(round(duration * FS)), numbered, "back", {"id": ident}) \
                    if frame is not None else self._back_later(duration, ident)
        elif event == "endbreak":
            if self.break_ is None or (event, ident) in self._seen:
                return
            self._seen.append((event, ident))
            e.forget("back")
            e.at(frame, numbered, "back", {"id": ident})

    def _back_later(self, seconds: float, ident: str) -> None:
        self.engine.at(self.engine.m + int(seconds * FS), False, "back", {"id": ident})

    def away_now(self, what: str = "ads", seconds: float = 0.0) -> None:
        """By hand, from the window."""
        self.cue({"event": "break", "id": "hand-%f" % time.time(), "kind": what, "duration": seconds,
                  "block": tr("By hand")})

    def back_now(self) -> None:
        self.engine.forget("back")
        self.engine.at(None, False, "back", {"id": "hand"})

    def _link_alive(self) -> bool:
        return self._direct_conn is not None and self._direct_conn.open and self.engine.direct._w is not None

    # ------------------------------------------------------------ every now and then

    def _align(self) -> None:
        """
        The local Playout runs by the clock, and the network feed arrives late. Its audio is held back
        just enough for both to be at the same minute and second: that is how a local program is joined at
        its first second.
        """
        e, c = self.engine, self.cfg
        if c.local_source != "playout" or self._direct_wall is None or not e.feed.running or not e.direct.running:
            return
        if e.what == "local":                                # not while it is on air
            return
        if c.feed == "network":
            if self._feed_wall is None:
                return
            t_network = self._feed_wall + e.feed._r / FS
        else:
            t_network = e.now() - c.feed_delay_ms / 1000.0
        t_local = self._direct_wall + e.direct._r / FS
        late = t_local - t_network                           # > 0: the local one is ahead
        if abs(late) > 0.004:
            d = e.direct
            with d._lock:
                want = d._r - late * FS
                if d._w is not None and d._first < want < d._w - 4096:
                    d._r = float(round(want))
                    d.cushion = (d._w - d._r) / FS
                    d._avg, d._fixing = None, 0.0
                elif want >= d._w - 4096:
                    d.cushion = 0.3

    def _loop(self) -> None:
        n = 0
        while not self._end.wait(0.1):
            n += 1
            try:
                self._happened()
                if n % 5 == 0 and self.on_air:
                    self._align()
                if n % 10 == 0:
                    self.spots.refresh()
                    self._watch()
                if n % 200 == 0:
                    self.rotation.save()
                    self.broadcast_log.flush()
            except Exception as e:
                self.error = "%s: %s" % (type(e).__name__, e)

    def _happened(self) -> None:
        e = self.engine
        while e.done:
            what, frame, data, spot = e.done.popleft()
            t = e.wall_at(frame)
            if what == "away":
                if self.break_:
                    self.break_["t"] = t
                    self.break_["end"] = t + self.break_["duration"] if self.break_["duration"] else None
                self.broadcast_log.write(t, "cue", N_("Break CUE"), remark=(self.break_ or {}).get("name", ""))
            elif what == "back":
                self.playing = None
                self.broadcast_log.write(t, "cue", N_("Endbreak CUE"), remark=(self.break_ or {}).get("name", ""))
                self.break_ = None
            else:
                self.playing = data
                self.spots.played(data, spot)
                self.broadcast_log.write(t, "spot" if spot else "filler", data.title or data.name(), data.artist,
                                         data.length, "", data.path)
            c = self._client
            if c is not None and what in ("away", "back"):
                c.send({"type": "did", "what": what, "id": data.get("id"), "wall": t})

    def _watch(self) -> None:
        """The network is lost: the fallback list, until it comes back."""
        e, c = self.engine, self.cfg
        if not self.on_air:
            return
        b = self.break_
        if b and b["end"] and e.where == LOCAL and time.time() > b["end"] + 3.0:
            # the network was lost in the middle of the break, so the sample it had to come back on never arrives
            self.back_now()
        if e.feed.running:
            if self._t_lost and e.fallback is not None:
                self.notice(tr("The network is back"))
            self._t_lost = 0.0
            e.fallback = None
            self._fallback = None
        else:
            self._t_lost = self._t_lost or time.monotonic()
            if c.fallback and e.fallback is None and time.monotonic() - self._t_lost > c.fallback_after:
                self._fallback = _Loop(self.ffmpeg, self.library, self.rotation, c.fallback, c.target_lufs)
                e.fallback = self._fallback.read
                self.notice(tr("The network has been lost: the fallback list goes on air"))
        if not e.alive() and not e.simulated:
            s = c.output
            try:
                e.open(s.api, s.device, s.latency_ms / 1000.0)
            except Exception as x:
                self.error = str(x)

    def act(self, d: dict) -> tuple:
        """An order from GIMEL Control."""
        what = d.get("action")
        if what == "start":
            return self.start()
        if what == "stop":
            self.stop()
        elif what == "away":
            self.away_now("local" if d.get("kind") == "local" else "ads", float(d.get("seconds") or 0))
        elif what == "back":
            self.back_now()
        else:
            return False, tr("unknown action")
        return True, ""

    def state(self) -> dict:
        e = self.engine
        l, r, _ = e.levels()
        self._vu = [max(l, self._vu[0] * 0.8), max(r, self._vu[1] * 0.8)]
        c = self._client
        away = e.where == LOCAL
        return {"program": "nexus", "station": self.cfg.station, "on_air": self.on_air, "vu": list(self._vu),
                "where": e.what if away else ("fallback" if e.fallback is not None else "network"),
                "network": e.feed.running, "level": e.feed.level(), "gaps": e.feed.gaps,
                "server": bool(c and c.connected), "server_error": c.error if c and not c.connected else "",
                "direct": self._link_alive(), "break": dict(self.break_) if self.break_ else None,
                "playing": (self.playing.title or self.playing.name()) if away and self.playing else "",
                "ready": sum(t.length for t, _ in self.spots._pcm.values()), "spots_error": self.spots.error,
                "notices": [{"t": t, "text": x} for t, x in self.notices], "error": self.error or e.error_cb,
                "output": list(e.device), "icecast": self.broadcasts.state(), "clock": time.time()}


class _Tap(LiveSource):
    """A card input or a stream, straight to a feed."""

    def __init__(self, ffmpeg: str, source: str, feed: Feed):
        super().__init__(ffmpeg, source, 1e9)
        self._feed = feed

    def _put(self, a: np.ndarray) -> None:
        self._feed.push(a)


class _Loop:
    """A list that plays and plays: what is heard while there is no network."""

    def __init__(self, ffmpeg: str, library: Library, rotation: Rotation, source: str, lufs: float):
        self._args = (ffmpeg, library, rotation, source, lufs)
        self._queue = deque()
        self._n = 0
        self._end = False
        threading.Thread(target=self._fill, daemon=True, name="fallback").start()

    def _fill(self) -> None:
        import weakref
        me = weakref.ref(self)                            # when nobody listens any more, the thread ends
        ffmpeg, library, rotation, source, lufs = self._args
        queue = self._queue
        del self
        from .program import decode
        while me() is not None:
            if sum(len(x) for x in list(queue)) > 60 * FS:
                time.sleep(0.5)
                continue
            found = library.list_files(source)
            t = None
            for p in rotation.queue(source, "shuffle", found, least=10)[:10] if found else []:
                t = library.track(p, urgent=True)
                if t is not None and not t.error:
                    break
                t = None
            if t is None:
                time.sleep(0.5)
                continue
            rotation.consume(source, "shuffle", t.path)
            try:
                queue.append(decode(ffmpeg, t.path, begin=t.cue_in, dur=t.length)
                             * np.float32(10.0 ** (t.gain_db(lufs) / 20.0)))
            except Exception:
                time.sleep(0.5)

    def read(self, n: int):
        if not self._queue:
            return None
        out = np.zeros((n, 2), dtype=np.float32)
        k = 0
        while k < n and self._queue:
            x = self._queue[0][self._n:self._n + n - k]
            out[k:k + len(x)] = x
            k += len(x)
            self._n += len(x)
            if self._n >= len(self._queue[0]):
                self._queue.popleft()
                self._n = 0
        return out


def direct_key() -> str:
    """
    The password of the direct link within one machine: nobody has to type it, and only the programs of this
    user can read it.
    """
    folder = paths.user_folder()
    path = os.path.join(folder, "direct.key")
    try:
        with open(path, "r", encoding="ascii") as fh:
            k = fh.read().strip()
        if k:
            return k
    except OSError:
        pass
    import secrets
    k = secrets.token_hex(24)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(k)
    return k
