# -*- coding: utf-8 -*-
"""
Mixing engine and audio output.

All playout time is counted in MIX FRAMES: the engine keeps a counter `m` of frames
generated since it was born, and each voice (a song, a jingle, a spot...) knows on which
frame it starts and on which one it fades. That way a crossing or a time signal falls on
the exact sample, not "when the timer wakes up".

To know which clock time a frame belongs to, the card callback measures on every turn when
what it delivers will come out of the speaker, and that gives the frame <-> clock mapping
(frame_at / wall_at).

Only the audio thread touches the voices. The other threads leave commands in a queue
(`order`) and read what happened from another (`events`).

    commands  ("voice", Voice)
              ("fade", id, frame, n, exponent)
              ("duck", id, fa, fb, fc, fd, level)
              ("flush", frame, n)       fades what plays and removes what has not started
    events    ("beginning", id, frame)
              ("end", id, frame)

Each voice belongs to a GROUP:

    MAIN (0)        the rundown of the hour. An aux list can lower its level while it
                    plays (`main_`, with a ramp), without changing anything in its hour:
                    it keeps running underneath.
    SYSTEM (-1)     what must never be muted (the DTMF tones of a CUE).
    1, 2, ...       the aux lists, the cart wall: they play on top of the main group and
                    their events go to another queue (`aux_events`), which the playout
                    does not read.

With `simulated=True` there is no card: it is moved by hand with `advance()` and the clock
is exact. That is how whole hours of broadcast are tested in seconds.
"""

import itertools
import math
import threading
import time
import traceback
from collections import deque

import numpy as np

from .language import N_, tr

try:
    import sounddevice as sd
except Exception:                                         # no sound card, or the package is missing
    sd = None

CEILING = 0.985                 # the limiter lets nothing above this (-0.13 dBFS)

MAIN_GROUP, SYSTEM = 0, -1    # voice groups (aux ones go from 1 up)


class Voice:
    """An audio placed on the engine's timeline."""

    _ids = itertools.count(1)
    __slots__ = ("id", "decoder", "beginning", "gain", "fades", "duck",
                 "pos", "active", "group")

    def __init__(self, decoder, beginning: int, gain: float = 1.0, group: int = MAIN_GROUP):
        self.id = next(Voice._ids)
        self.decoder = decoder
        self.beginning = int(beginning)        # mix frame where it starts
        self.gain = float(gain)
        self.fades = []   # [(frame, n, exponent)]: they multiply
        self.duck = None  # (fa, fb, fc, fd, level)
        self.pos = 0      # frames already played
        self.active = False
        self.group = int(group)


class Engine:
    B = 1024                  # frames per block (21 ms at 48 kHz)

    def __init__(self, fs: int = 48000, simulated: bool = False, t0: float = 0.0):
        self.fs = int(fs)
        self.simulated = simulated
        self.blocking = simulated  # in simulation we wait for ffmpeg
        self.m = 0                 # mix frames generated
        self.voices = []           # audio thread only
        self.commands = deque()
        self.events = deque()
        self.events_aux = deque()  # those of voices with group > 0 (aux lists)
        self.main_air = 1.0        # level the main group has to go to (0..1)
        self.duck_s = 0.25         # how long it takes to go down to that level
        self.rise_s = 0.8          # and to come back up
        self._g_main = 1.0         # level of the main group at the end of the last block
        self.silence_threshold = 10 ** (-45 / 20)
        self.f_sound = 0  # last block in which the main group (before ducking) sounded
        self.taps = []    # more listeners of the output (logger, air recordings)
        self.volume = 1.0
        self.limiter = True
        self.mute = False
        self.delay = 0.0   # delay of the chain after the card (s)
        self.probe = None  # tests: probe(frame, mix_block)

        B = self.B
        self._mix = np.zeros((B, 2), dtype=np.float32)
        self._mix_aux = np.zeros((B, 2), dtype=np.float32)  # what does not go down with the main group
        self._a = np.zeros((B, 2), dtype=np.float32)        # block held back by the limiter
        self._b = np.zeros((B, 2), dtype=np.float32)
        self._out = np.zeros((B, 2), dtype=np.float32)
        self._idx = np.arange(B, dtype=np.float64)
        self._ramp = ((np.arange(B, dtype=np.float32) + 1.0) / B)[:, None]
        self._g = 1.0                             # limiter gain at the end of the last block
        self._t_prev = 1.0                        # the one the held block needs
        self._loose = (B / float(self.fs)) / 0.8  # recovery: ~0.8 s
        self._rest = np.zeros((0, 2), dtype=np.float32)

        self._peak = [0.0, 0.0]
        self._reduction = 1.0
        self.dry = 0    # blocks in which a voice had no audio ready
        self.breaks = 0  # times the card ran out of data
        self.skips = 0   # times the clock jumped
        self.error_cb = ""
        self.t_last_cb = 0.0

        self._stream = None
        self._channels = 2
        self._lat = 0.1
        self.device = ("", "")
        self.tap = None                # function(output block): this is how Icecast listens
        self._pacemaker_thread = None  # "no card" output: a thread that acts as the card
        self._end_pacemaker = False
        self._off = t0 if simulated else time.time()
        self._restart_clock()

    # ------------------------------------------------------------ clock

    def frame_at(self, t: float) -> int:
        """Mix frame that goes on air at clock time t."""
        return int(round((t - self._off - self.delay) * self.fs))

    def wall_at(self, frame: int) -> float:
        """Clock time at which the mix frame goes on air."""
        return self._off + self.delay + frame / float(self.fs)

    def now(self) -> float:
        """Clock time of the next frame to be generated."""
        return self.wall_at(self.m)

    DISCARD = 3              # start-up measurements that are no good

    def _restart_clock(self) -> None:
        self._nmed = 0
        self._min = math.inf
        self._win_ = []
        self._by_win = max(1, int(0.5 * self.fs / self.B))

    def _measure(self, med: float) -> None:
        """
        med: clock time of frame 0 according to this callback. Measurements can only
        be late (the callback waits its turn, it never gets ahead; in WASAPI and
        DirectSound they wander up to 10-20 ms upwards), so the good one is the
        minimum of the last two seconds.

        The first calls after opening the card are no good: its buffer is still empty
        and the latency they report is not the real one (measured: the first one is
        off by exactly one whole latency).
        """
        self._nmed += 1
        n = self._nmed - self.DISCARD
        if n <= 0:
            return
        if med < self._min:
            self._min = med
        if not self._win_:
            self._off = self._min                         # still settling: the best so far
        if n % self._by_win == 0:
            settled = bool(self._win_)
            self._win_.append(self._min)
            del self._win_[:-4]
            self._min = math.inf
            new = min(self._win_)
            if settled and abs(new - self._off) > 0.5:
                self.skips += 1                          # the PC clock jumped
                self._win_ = [self._win_[-1]]
                new = self._win_[0]
            self._off = new

    # ------------------------------------------------------------ commands

    def order(self, *o) -> None:
        self.commands.append(o)

    def _commands(self) -> None:
        while True:
            try:
                o = self.commands.popleft()
            except IndexError:
                return
            kind = o[0]
            if kind == "voice":
                self.voices.append(o[1])
            elif kind == "fade":
                _, vid, f, n, ex = o
                for v in self.voices:
                    if v.id == vid:
                        v.fades.append((int(f), max(1, int(n)), float(ex)))
                        break
            elif kind == "duck":
                _, vid, fa, fb, fc, fd, niv = o
                fb = max(fb, fa + 1)
                fc = max(fc, fb + 1)
                fd = max(fd, fc + 1)
                for v in self.voices:
                    if v.id == vid:
                        v.duck = (int(fa), int(fb), int(fc), int(fd), float(niv))
                        break
            elif kind == "flush":
                _, f, n = o
                remaining = []
                for v in self.voices:
                    if v.active or v.beginning < f:
                        v.fades.append((int(f), max(1, int(n)), 1.0))
                        remaining.append(v)
                    else:
                        self._event("end", v, self.m)
                self.voices = remaining

    def _event(self, kind: str, v: Voice, frame: int) -> None:
        (self.events_aux if v.group > 0 else self.events).append((kind, v.id, frame))

    def _main_level(self, buf: np.ndarray) -> None:
        """The main group at the level it is asked for, with a linear ramp from block to block."""
        g0, obj = self._g_main, min(1.0, max(0.0, float(self.main_air)))
        if g0 == obj:
            if g0 != 1.0:
                buf *= np.float32(g0)
            return
        t = self.duck_s if obj < g0 else self.rise_s
        step = self.B / (self.fs * max(0.01, t))
        g1 = max(obj, g0 - step) if obj < g0 else min(obj, g0 + step)
        buf *= np.float32(g0) + np.float32(g1 - g0) * self._ramp
        self._g_main = g1

    # ------------------------------------------------------------ mixing

    def _gain(self, v: Voice, f0: int, k: int):
        g = None
        for fi, n, ex in v.fades:
            if f0 + k <= fi:
                continue
            x = (self._idx[:k] + (f0 - fi)) * (1.0 / n)
            np.clip(x, 0.0, 1.0, out=x)
            c = 1.0 - x
            if ex != 1.0:
                c = c ** ex
            g = c if g is None else g * c
        d = v.duck
        if d is not None and f0 < d[3] and f0 + k > d[0]:
            fa, fb, fc, fd, niv = d
            t = self._idx[:k] + (f0 - fa)
            c = np.interp(t, (0.0, fb - fa, fc - fa, fd - fa), (1.0, niv, niv, 1.0))
            g = c if g is None else g * c
        if g is None:
            return v.gain
        return (g * v.gain).astype(np.float32)

    def _mix_down(self) -> np.ndarray:
        B = self.B
        m0 = self.m
        m1 = m0 + B
        self._commands()
        main_air = self._mix
        main_air.fill(0.0)
        aux = self._mix_aux
        aux_running = False
        alive = []
        for v in self.voices:
            if v.beginning >= m1:
                alive.append(v)
                continue
            if v.group == MAIN_GROUP:
                buf = main_air
            else:
                buf = aux
                if not aux_running:
                    aux_running = True
                    aux.fill(0.0)
            a = v.beginning - m0 if v.beginning > m0 else 0
            f0 = m0 + a
            cnt = B - a
            end = False
            for fi, n, _ in v.fades:                   # it ends where its first fade ends
                cap = fi + n
                if cap <= f0:
                    cnt = 0
                    end = True
                elif cap < f0 + cnt:
                    cnt = cap - f0
                    end = True
            k = 0
            if cnt > 0:
                d = v.decoder.read(cnt, self.blocking)
                k = len(d)
                if k:
                    if not v.active:
                        v.active = True
                        self._event("beginning", v, f0)
                    g = self._gain(v, f0, k)
                    if isinstance(g, float):
                        if g == 1.0:
                            buf[a:a + k] += d
                        else:
                            buf[a:a + k] += d * np.float32(g)
                    else:
                        buf[a:a + k] += d * g[:, None]
                    v.pos += k
                if k < cnt:
                    if v.decoder.exhausted:
                        end = True
                    elif not end:                         # still decoding: wait
                        self.dry += 1
            if end:
                self._event("end", v, f0 + k)
            else:
                alive.append(v)
        self.voices = alive
        if float(np.abs(main_air).max()) > self.silence_threshold:
            self.f_sound = m0                            # for the silence detector
        self._main_level(main_air)
        if aux_running:
            main_air += aux
        if self.probe is not None:
            self.probe(m0, main_air)
        self.m = m1
        return main_air

    def _block(self) -> np.ndarray:
        """
        One output block. The limiter looks one block ahead: what goes out now is the
        PREVIOUS mix, with the gain already going down if the one just mixed brings a
        peak. That is why the output runs B frames behind the mix (and the clock
        discounts it).
        """
        mix = self._mix_down()
        new, old_one = self._b, self._a
        np.multiply(mix, np.float32(self.volume), out=new)
        peak = float(np.abs(new).max())
        t_new = 1.0 if peak <= CEILING or not self.limiter else CEILING / peak
        g0 = self._g
        obj = min(self._t_prev, t_new)
        g1 = obj if obj < g0 else min(obj, g0 + self._loose)
        out = self._out
        if g0 == 1.0 and g1 == 1.0:
            out[:] = old_one
        else:
            np.multiply(old_one, np.float32(g0) + np.float32(g1 - g0) * self._ramp, out=out)
        if not self.limiter:
            np.clip(out, -1.0, 1.0, out=out)
        self._g = g1
        self._t_prev = t_new
        self._a, self._b = new, old_one
        p = np.abs(out).max(axis=0)
        if p[0] > self._peak[0]:
            self._peak[0] = float(p[0])
        if p[1] > self._peak[1]:
            self._peak[1] = float(p[1])
        if g1 < self._reduction:
            self._reduction = g1
        tap = self.tap
        if tap is not None:
            tap(out)
        for t in self.taps:
            try:
                t(out)
            except Exception:
                pass                                      # a broken recording does not stop the broadcast
        return out

    def levels(self):
        """(left peak, right peak, lowest limiter gain) since it was last asked."""
        l, r = self._peak
        red = self._reduction
        self._peak = [0.0, 0.0]
        self._reduction = 1.0
        return l, r, red

    def advance(self, blocks: int = 1) -> None:
        """Simulation: generate blocks without a card."""
        for _ in range(blocks):
            self._block()

    # ------------------------------------------------------------ card

    def _cb(self, output, frames, tinfo, state) -> None:
        try:
            now = time.time()
            self.t_last_cb = time.monotonic()
            if state and state.output_underflow:
                self.breaks += 1
            lat = tinfo.outputBufferDacTime - tinfo.currentTime
            if not 0.001 < lat < 2.0:                     # DirectSound does not report it
                lat = self._lat
            B = self.B
            r = len(self._rest)
            self._measure(now + lat - (self.m - B - r) / float(self.fs))
            n = 0
            if r:
                k = min(frames, r)
                self._flush_to(output, 0, self._rest[:k])
                self._rest = self._rest[k:]
                n = k
            while n < frames:
                blo = self._block()
                k = min(frames - n, B)
                self._flush_to(output, n, blo[:k])
                if k < B:
                    self._rest = blo[k:].copy()
                n += k
            if self.mute:
                output.fill(0.0)
        except Exception:
            output.fill(0.0)
            if not self.error_cb:
                self.error_cb = traceback.format_exc()

    def _flush_to(self, output, n: int, chunk: np.ndarray) -> None:
        if self._channels >= 2:
            output[n:n + len(chunk), :2] = chunk
            if self._channels > 2:
                output[n:n + len(chunk), 2:] = 0.0
        else:
            output[n:n + len(chunk), 0] = chunk.mean(axis=1)

    def open(self, api: str = "", name: str = "", latency: float = 0.12) -> str:
        """
        Open the output. Returns a notice if the requested card was not found and
        another one was used; raises if none can be opened.
        """
        if api == WITHOUT_CARD:
            self.close()
            self._restart_clock()
            self._rest = self._rest[:0]
            self._lat = 0.0
            self._off = time.time() - (self.m - self.B) / float(self.fs)
            self._end_pacemaker = False
            self.t_last_cb = time.monotonic()
            self._pacemaker_thread = threading.Thread(target=self._pacemaker, daemon=True,
                                                      name="pacemaker")
            self._pacemaker_thread.start()
            self.device = (WITHOUT_CARD, N_("Icecast only"))
            return ""
        if sd is None:
            raise RuntimeError(tr("the sounddevice package is missing (pip install sounddevice)"))
        self.close()
        notice = ""
        d = find_device(api, name)
        if d is None:
            raise RuntimeError(tr("there is no audio output"))
        if name and d["name"] != name:
            notice = tr("Output “%s” is not available: broadcasting through “%s”.") % (name, d["name"])
        extra = None
        if "WASAPI" in d["api"]:
            # let Windows convert the sample rate: the engine always runs at 48 kHz
            extra = sd.WasapiSettings(auto_convert=True)
        self._channels = 2 if d["channels"] >= 2 else 1
        self._restart_clock()
        self._rest = self._rest[:0]
        stream = sd.OutputStream(samplerate=self.fs, blocksize=self.B,
                                 device=d["index"], channels=self._channels,
                                 dtype="float32", latency=latency,
                                 callback=self._cb, extra_settings=extra)
        self._lat = float(stream.latency) if stream.latency else float(latency)
        self.t_last_cb = time.monotonic()
        stream.start()
        if self._nmed <= self.DISCARD:
            # until there are measurements: with the card buffer empty, the first audio comes out
            # almost at once
            self._off = time.time() + 0.02 - (self.m - self.B) / float(self.fs)
        self._stream = stream
        self.device = (d["api"], d["name"])
        return notice

    def _pacemaker(self) -> None:
        """
        Output without a card: this thread generates the blocks at the pace of the PC
        clock, as a sound card would. The audio goes to no speaker; it is taken by
        whoever listens on `tap` (Icecast).
        """
        fs, B = float(self.fs), self.B
        t0, m0 = time.perf_counter(), self.m
        while not self._end_pacemaker:
            missing = t0 + (self.m - m0 + B) / fs - time.perf_counter()
            if missing > 0:
                time.sleep(missing)
            elif missing < -2.0:
                # the machine was frozen for a while: no rushing to catch up
                t0, m0 = time.perf_counter(), self.m
            self.t_last_cb = time.monotonic()
            try:
                self._measure(time.time() - (self.m - B) / fs)
                self._block()
            except Exception:
                if not self.error_cb:
                    self.error_cb = traceback.format_exc()
                time.sleep(0.1)

    def close(self) -> None:
        h = self._pacemaker_thread
        if h is not None:
            self._end_pacemaker = True
            self._pacemaker_thread = None
            h.join(timeout=1.0)
        f = self._stream
        self._stream = None
        if f is not None:
            try:
                f.abort()
                f.close()
            except Exception:
                pass

    def is_open(self) -> bool:
        return self._stream is not None or self._pacemaker_thread is not None

    def alive(self) -> bool:
        """The card keeps asking for audio (if it is unplugged, it stops doing so)."""
        h = self._pacemaker_thread
        if h is not None:
            return h.is_alive()
        f = self._stream
        if f is None:
            return False
        try:
            if not f.active:
                return False
        except Exception:
            return False
        # with some slack: a hiccup of the program itself (interpreter busy) is not a dead card
        return time.monotonic() - self.t_last_cb < 3.0

    def latency(self) -> float:
        return self._lat


# ---------------------------------------------------------------- cards

APIS = ("Windows WASAPI", "Windows DirectSound", "MME")
WITHOUT_CARD = N_("No sound card")   # "audio system" that is none: Icecast only


def devices(refresh: bool = False) -> list:
    """
    Audio outputs: [{api, name, index, channels, default}]. WDM-KS is left out: it
    demands an exact format and only brings trouble. With `refresh`, Windows is asked
    again (only possible while off air).
    """
    if sd is None:
        return []
    if refresh:
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass
    try:
        apis = sd.query_hostapis()
        show_all = sd.query_devices()
    except Exception:
        return []
    res = []
    for i, d in enumerate(show_all):
        if d["max_output_channels"] <= 0:
            continue
        a = apis[d["hostapi"]]
        if "WDM" in a["name"]:
            continue
        res.append({"api": a["name"], "name": d["name"], "index": i,
                    "channels": int(d["max_output_channels"]),
                    "default": a["default_output_device"] == i})
    return res


def inputs() -> list:
    """Audio inputs (lines, microphones, receivers): [{api, name, index, channels, default}]."""
    if sd is None:
        return []
    try:
        apis = sd.query_hostapis()
        show_all = sd.query_devices()
    except Exception:
        return []
    res = []
    for i, d in enumerate(show_all):
        if d["max_input_channels"] <= 0:
            continue
        a = apis[d["hostapi"]]
        if "WDM" in a["name"]:
            continue
        res.append({"api": a["name"], "name": d["name"], "index": i,
                    "channels": int(d["max_input_channels"]),
                    "default": a["default_input_device"] == i})
    return res


def find_input(api: str, name: str):
    """Like find_device, for inputs."""
    entries = inputs()
    if not entries:
        return None
    for d in entries:
        if d["name"] == name and (not api or d["api"] == api):
            return d
    for d in entries:
        if d["name"] == name:
            return d
    for pref in ([api] if api else []) + list(APIS):
        for d in entries:
            if d["api"] == pref and d["default"]:
                return d
    return entries[0]


def find_device(api: str, name: str):
    """
    The card by name (PortAudio indexes move every time something is plugged in). If it
    is not there: the same one in another API, that API's default, or whatever there is.
    """
    entries = devices()
    if not entries:
        return None
    if name:
        for d in entries:
            if d["api"] == api and d["name"] == name:
                return d
        for d in entries:
            if d["name"] == name:
                return d
    for d in entries:
        if d["api"] == api and d["default"]:
            return d
    for pref in APIS:
        for d in entries:
            if d["api"] == pref and d["default"]:
                return d
    return entries[0]
