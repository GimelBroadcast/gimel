# -*- coding: utf-8 -*-
"""
Aux lists, cart wall and preview: what a playout system like Dalet has next to
the main playlist to run a live show.

AUX LISTS. Four players, each with its own list, which play through the same
output as the broadcast (sound card and Icecast), on top of the rundown. Three
modes, the same as Dalet's:

    manual       every item has to be fired; when it ends, the list stops with
                 the next one already cued
    assist       segues one item after another up to a STOP POINT (set on the
                 item after which it has to stop); there it waits to be fired
    auto         segues everything, ignoring the stop points

Items segue at their mix point, as in the rundown. With loop on, the list goes
back to the top when it ends. "Next" is always the item marked as such (it can be
changed by hand: it is the one that comes in when firing or segueing).

While a list plays, the main broadcast can stay as it is (the list goes on top),
be ducked by some dB (to talk or play over it) or be muted. The main broadcast
NEVER stops: its hour keeps running underneath and, when the aux list ends, it
comes back exactly where it should be. That is why time signals, blocks and CUEs
stay in place whatever happens here.

CART WALL. Sixteen buttons with one audio each: a click fires it and another
click stops it. Several can play at once. Short ones are kept decoded in memory,
so they start instantly.

PREVIEW. Through another card, which is not on air: a whole file or its ending.

OWN OUTPUT. A list can play through its own card instead of the broadcast's: "one
player per desk channel". Then there is no need to be on air and the desk does
the mixing (ducking or muting the main broadcast still works, if wanted).

EMERGENCY. With the silence detector on (Settings), if the main broadcast goes
mute for longer than configured (and nothing from here is playing), a backup list
comes in by itself, looping; once the main broadcast has been back for a while,
it fades away.

All this is live operation, not programming: it applies immediately (it does not
wait for "Save changes") and saves itself in aux_lists.json, in the data folder.

Threads: the interfaces call the public methods, all of them under the lock. Its
own thread (`step`) reads the engine events, segues, and ducks or raises the main
broadcast. The audio thread touches nothing here: it receives voices and commands
through the engine queue and returns its events through `aux_events`.
"""

import itertools
import json
import os
import threading
import time
import traceback
from collections import deque

import numpy as np

from . import paths
from .library import _natural, read_playlist
from .sources import FFmpegSource, MemorySource
from .language import N_, tr
from .engine import WITHOUT_CARD, Engine, Voice

N_PLAYLISTS = 4
N_BUTTONS = 16
GROUP_CARTWALL = N_PLAYLISTS + 1               # voice group in the engine (lists use 1 to 4)
GROUP_EMERGENCY = N_PLAYLISTS + 2
WAIT_CLOSING_OUTPUT = 30.0                 # idle s after which a list's own card is released

MODES = ("manual", "assist", "auto")
WITH_MAIN = ("over", "duck", "mute")
NAME_MODE = {"manual": N_("Manual"), "assist": N_("Live assist"), "auto": N_("Automatic")}
NAME_MAIN = {"over": N_("Over the main playout"), "duck": N_("Duck the main playout"),
             "mute": N_("Mute the main playout")}
SHORT_MAIN = {"over": N_("Main: over"), "duck": N_("Main: duck"),
              "mute": N_("Main: mute")}

ADVANCE = 1.0   # s in advance with which a segued item is handed to the engine
STARTUP = 0.12  # s between pressing and sounding: what the engine needs to have it in time
FADE_STOP = 0.35
FADE_SKIP = 0.6
FADE_PAUSE = 0.12
FADE_BUTTON = 0.15
INPUT_RESUME = 0.06     # when resuming from pause: no click
MEMORY_MAX = 30.0       # buttons up to this many s: whole in memory
FINAL_PREVIEW = 12.0    # "preview the ending": the last so many s
WITHOUT_END = 1e7       # cue_out of a file not analyzed yet: as far as it goes
WAIT_CLOSING_PRE = 3.0  # s without previewing after which that card is released

_ids = itertools.count(1)


def _db(x: float) -> float:
    return 10.0 ** (x / 20.0)


def _num(v, default: float, lo: float, hi: float) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


class Element:
    """
    An item of an aux list. It has its own identity: moving it does not confuse it with another.
    """

    __slots__ = ("id", "path", "stop")

    def __init__(self, path: str, stop: bool = False):
        self.id = next(_ids)
        self.path = path
        self.stop = bool(stop)               # stop point: in assist mode, the list waits after this one


class Tap:
    """An item of a list or a button already handed to the engine."""

    __slots__ = ("voice", "decoder", "path", "track", "el", "ofs", "f_start", "t_start", "dur",
                 "advance", "started", "stopping", "chained", "engine")

    def __init__(self, voice, decoder, path, track, el, ofs, frame, t_start, dur, advance, engine=None):
        self.engine = engine                     # the broadcast's, or the one of the list's own card
        self.voice = voice
        self.decoder = decoder
        self.path = path
        self.track = track
        self.el = el          # Element (lists) or None (buttons, preview)
        self.ofs = ofs        # s of the audio that are skipped (resuming from pause)
        self.f_start = frame  # mix frame where it starts (the real one, once started)
        self.t_start = t_start
        self.dur = dur          # s it is going to play (None: not analyzed)
        self.advance = advance  # s after which the next one can come in
        self.started = False
        self.stopping = False
        self.chained = False                # what follows it has already been launched


class Playlist:
    def __init__(self, n: int):
        self.n = n                             # 1..4: also its voice group in the engine
        self.name = ""
        self.mode = "assist"
        self.loop = False
        self.main_air = "over"
        self.duck_db = 12.0
        self.gain_db = 0.0
        self.title = False  # announce what plays (RDS, Icecast) while it plays
        self.output = ""    # "" = with the broadcast; "API|name" = its own card
        self.elements = []
        self.sig = None                        # the Element that comes in when firing or segueing
        # running
        self.taps_ = []
        self.head = None     # the last Tap launched: the one in charge
        self.pause = None    # (Element, seconds already played)
        self.preload = None  # (element id, ofs, decoder) ready to go
        self.announced = False

    def visible(self) -> str:
        return self.name or tr("Aux %d") % self.n

    def level(self) -> float:
        """The level it leaves the main broadcast at while it plays."""
        if self.main_air == "mute":
            return 0.0
        if self.main_air == "duck":
            return _db(-abs(self.duck_db))
        return 1.0

    def index(self, el) -> int:
        try:
            return self.elements.index(el)
        except ValueError:
            return -1

    def behind_of(self, el):
        """The one after `el` in the list (when looping, after the last comes the first)."""
        i = self.index(el)
        if i < 0:
            return None
        if i + 1 < len(self.elements):
            return self.elements[i + 1]
        if self.loop and self.elements:
            return self.elements[0]
        return None

    def continues(self, el) -> bool:
        """Whether the next one segues after `el`, depending on the mode."""
        if self.mode == "auto":
            return True
        if self.mode == "assist":
            return not el.stop
        return False


class Button:
    def __init__(self, i: int):
        self.i = i
        self.path = ""
        self.label = ""
        self.loop = False
        self.taps_ = []
        self.head = None
        self.memory = None                    # the whole audio already decoded (short ones)
        self.mem_path = ""
        self.loading = False


class Aux:
    def __init__(self, data: str, engine, bib, ffmpeg: str, soxr: bool = False, cfg=None,
                 broadcast_log=None, title=None, playout=None):
        self.path = os.path.join(data, "aux_lists.json") if data else ""
        self.engine = engine
        self.bib = bib
        self.ffmpeg = ffmpeg
        self.soxr = soxr
        self.cfg = cfg                         # function -> the current Config (it changes when saved)
        self.broadcast_log = broadcast_log
        self.title = title
        self.playout = playout
        self.marks = None                     # the marked intros (gimel/marks.py), set by the core
        self.lists = [Playlist(n + 1) for n in range(N_PLAYLISTS)]
        self.emergency = Playlist(GROUP_EMERGENCY)  # the silence detector's backup list (not shown like the others)
        self.emergency.name = N_("Emergency")
        self.emergency.mode = "auto"
        self.emergency.loop = True
        self._emergency = False  # the backup list is on air
        self._f_returns = None   # frame since which the main broadcast sounds again
        self._f_start = 0        # frame from which silence is counted (when going on air)
        self._ready_before = False
        self._outputs = {}                         # "API|name" -> [Engine, last use]
        self.buttons = [Button(i) for i in range(N_BUTTONS)]
        self.b_main = "over"
        self.b_duck_db = 12.0
        self.b_gain_db = 0.0
        self.pre_api = ""
        self.pre_device = ""
        self.pre = None                        # preview Engine (another card), on demand
        self.pre_tap = None
        self._t_pre_free = 0.0
        self.version = 1                       # goes up when something shown about the lists changes
        self.notices = deque(maxlen=20)
        self._tracks = {}                      # path -> Track already analyzed
        self._requested = set()
        self._t_tracks = 0.0
        self._by_voice = {}                     # voice id -> (List | Button, Tap)
        self._lock = threading.RLock()
        self._dirty = False
        self._t_dirty = 0.0
        self._worker = None
        self._exit_ = False
        self._load()

    # ============================================================ thread

    def start_thread(self) -> None:
        if self._worker is None:
            self._exit_ = False
            self._worker = threading.Thread(target=self._loop, daemon=True, name="aux_lists")
            self._worker.start()

    def _loop(self) -> None:
        while not self._exit_:
            try:
                self.step()
            except Exception:
                traceback.print_exc()
                time.sleep(0.2)
            time.sleep(0.02)

    def close(self) -> None:
        self._exit_ = True
        h, self._worker = self._worker, None
        if h is not None:
            h.join(timeout=1.0)
        with self._lock:
            self._restart(everything=True)
            for L in self.everything_():
                self._release_preload(L)
            if self.pre is not None:
                self.pre.close()
            for m, _ in self._outputs.values():
                m.close()
            self._save()

    def everything_(self) -> list:
        return self.lists + [self.emergency]

    def step(self) -> None:
        with self._lock:
            self._events()
            ready = self.ready()
            if ready and not self._ready_before:
                self._f_start = self.engine.m               # silence is counted from the moment we are on air
            self._ready_before = ready
            for L in self.everything_():
                if self._ready_playlist(L):
                    self._chain(L)
            if ready:
                for b in self.buttons:
                    self._repeat(b)
            elif any(t.engine is self.engine for _, t in self._by_voice.values()):
                self._restart()                  # no longer on air: whatever went with the broadcast is over
            for L in self.everything_():
                self._preload(L)
            self._watch_silence(ready)
            self._level()
            self._step_preview()
            self._step_outputs()
            now = time.monotonic()
            if now - self._t_tracks > 1.5:
                self._t_tracks = now
                self._look_tracks()
            if self._dirty and now - self._t_dirty > 1.0:
                self._save()

    def ready(self) -> bool:
        """Whether it can play: we are on air (aux lists go out wherever the broadcast does)."""
        if self.playout is not None and not self.playout.on_air:
            return False
        return self.engine.simulated or self.engine.is_open()

    def _ready_playlist(self, L: Playlist) -> bool:
        return True if L.output else self.ready()

    def _engine_de(self, L: Playlist):
        """
        The engine a list plays through: the broadcast's, or that of its card, opened on demand.
        """
        if not L.output:
            return self.engine
        e = self._outputs.get(L.output)
        if e is None:
            e = [Engine(self.engine.fs, simulated=self.engine.simulated, t0=self.engine.now()), 0.0]
            self._outputs[L.output] = e
        m = e[0]
        e[1] = time.monotonic()
        if not m.simulated and not m.is_open():
            api, _, name = L.output.partition("|")
            m.open(api, name, 0.15)
        return m

    def _step_outputs(self) -> None:
        """Own cards that have been idle for a while are released."""
        if not self._outputs:
            return
        now = time.monotonic()
        used = {L.output for L in self.everything_() if L.taps_}
        for key, e in self._outputs.items():
            if key in used:
                e[1] = now
            elif e[0].is_open() and now - e[1] > WAIT_CLOSING_OUTPUT:
                e[0].close()

    def _watch_silence(self, ready: bool) -> None:
        """Silence detector: if the main broadcast goes mute, the emergency list comes in."""
        c = self.cfg() if callable(self.cfg) else self.cfg
        s = getattr(c, "silence", None)
        E = self.emergency
        if s is None or not s.active or not ready:
            if self._emergency and (s is None or not s.active):
                self._stop_playlist(E, 2.0)
                self._emergency = False
            return
        engine = self.engine
        fs = engine.fs
        engine.silence_threshold = _db(s.threshold_db)
        mute = (engine.m - max(engine.f_sound, self._f_start)) / float(fs)
        if not self._emergency:
            others = any(not t.stopping for L in self.lists for t in L.taps_) or \
                any(not t.stopping for b in self.buttons for t in b.taps_)
            if mute < max(2.0, s.seconds) or others or not s.source:
                return
            paths_e = self.expand([s.source])
            if not paths_e:
                return
            if s.order == "shuffle":
                import random
                random.Random(time.time()).shuffle(paths_e)
            E.elements = [Element(r) for r in paths_e]
            for r in paths_e[:20]:
                self._request(r)
            if self._launch(E, E.elements[0]) is None:
                return
            self._emergency = True
            self._f_returns = None
            text = tr("The broadcast has been silent for %d s: the emergency list goes on air") % round(mute)
            self._notice(text)
            if self.broadcast_log is not None:
                self.broadcast_log.write(time.time(), "system", N_("Silence on air: the emergency list goes "
                                                                   "on air"))
            return
        if mute < 1.0:                                    # the main broadcast sounds again
            if self._f_returns is None:
                self._f_returns = engine.m
            elif (engine.m - self._f_returns) / float(fs) >= s.cycle:
                self._stop_playlist(E, 2.0)
                self._emergency = False
                self._notice(tr("The broadcast is back: the emergency list is taken off"))
                if self.broadcast_log is not None:
                    self.broadcast_log.write(time.time(), "system", N_("The broadcast is back: the emergency "
                                                                       "list is taken off"))
        else:
            self._f_returns = None
        if self._emergency and E.head is None and not E.taps_ and E.elements:
            self._launch(E, E.sig or E.elements[0])     # the emergency list never stops by itself

    # ============================================================ audio files

    def _track(self, path: str):
        p = self._tracks.get(path)
        if p is None and self.bib is not None:
            p = self.bib.known(path)
            if p is not None:
                self._tracks[path] = p
        return p

    def _request(self, path: str) -> None:
        """Request the analysis (or take it from the cache) of a file that has just come in."""
        if path in self._tracks or path in self._requested or self.bib is None:
            return
        self._requested.add(path)
        p = self.bib.track(path, urgent=True)
        if p is not None:
            self._tracks[path] = p

    def _look_tracks(self) -> None:
        new = False
        for path in self._paths():
            if path not in self._tracks:
                self._request(path)
                if self._track(path) is not None:
                    new = True
        if new:
            self.version += 1
        for b in self.buttons:
            self._load_memory(b)

    def _paths(self):
        for L in self.lists:
            for el in L.elements:
                yield el.path
        for b in self.buttons:
            if b.path:
                yield b.path

    def _mix(self):
        c = self.cfg() if callable(self.cfg) else self.cfg
        return getattr(c, "mix", None)

    def _gain(self, track, extra_db: float) -> float:
        db = extra_db
        mz = self._mix()
        if track is not None and not track.error and mz is not None and mz.normalize:
            db += track.gain_db(mz.target_lufs)
        return _db(db)

    def _advance(self, track) -> float:
        """Seconds from the start of the audio after which the next one can come in."""
        if track.length > 20.0:
            mz = self._mix()
            threshold, overlap = (mz.threshold, mz.max_overlap) if mz is not None else (-15.0, 8.0)
        else:
            threshold, overlap = -24.0, 1.5                   # a jingle, an effect: almost at the end
        return max(0.1, track.mix(threshold, overlap) - track.cue_in)

    def _decoder(self, path: str, ofs: float, track):
        if track is not None and not track.error:
            ci, co = track.cue_in + ofs, track.cue_out
        else:
            ci, co = ofs, WITHOUT_END
        f = FFmpegSource(self.ffmpeg, path, ci, co, self.engine.fs, self.soxr)
        f.prepare()
        return f

    def _tap_(self, engine, decoder, path, track, el, ofs, frame, gain, group, input=0.0):
        """Hand an audio to the engine and return its Tap."""
        fs = engine.fs
        v = Voice(decoder, frame, gain, group)
        if input > 0:
            n = max(1, int(input * fs))
            v.duck = (frame - 2, frame - 1, frame, frame + n, 0.0)   # rises from zero: fade-in
        dur = advance = None
        if track is not None and not track.error:
            dur = max(0.05, track.length - ofs)
            advance = max(0.05, min(dur, self._advance(track) - ofs))
        t = Tap(v, decoder, path, track, el, ofs, frame, engine.wall_at(frame), dur, advance, engine)
        engine.order("voice", v)
        return t

    def _fade(self, t: Tap, seconds: float) -> None:
        if t.stopping:
            return
        t.stopping = True
        m = t.engine or self.engine
        fs = m.fs
        m.order("fade", t.voice.id, m.m + int(0.01 * fs), int(seconds * fs), 1.5)

    def _notice(self, text: str) -> None:
        self.notices.append((time.time(), text))

    # ============================================================ lists: running

    def _launch(self, L: Playlist, el: Element, ofs: float = 0.0, frame=None, input: float = 0.0):
        track = self._track(el.path)
        if track is not None and track.error:
            self._notice(tr("Cannot play %s") % os.path.basename(el.path))
            return None
        try:
            engine = self._engine_de(L)
        except Exception as e:
            self._notice(tr("Cannot open the output of “%s”: %s") % (L.visible(), e))
            return None
        if frame is None:
            frame = engine.m + int(STARTUP * engine.fs)
        decoder = self._take_preload(L, el, ofs)
        if decoder is None:
            decoder = self._decoder(el.path, ofs, track)
        t = self._tap_(engine, decoder, el.path, track, el, ofs, frame,
                       self._gain(track, L.gain_db), L.n, input)
        self._by_voice[t.voice.id] = (L, t)
        L.taps_.append(t)
        L.head = t
        L.pause = None
        L.sig = L.behind_of(el)
        return t

    def _chain(self, L: Playlist) -> None:
        """The mix point of the one playing is coming: the next one goes in, to the frame."""
        c = L.head
        if c is None or c.chained or c.stopping or c.advance is None:
            return
        if not L.continues(c.el) or L.sig is None:
            return
        m = c.engine
        fs = m.fs
        f_mix = c.f_start + int(round(c.advance * fs))
        if f_mix - m.m > ADVANCE * fs:
            return
        if L.output and m is not self._outputs.get(L.output, [None])[0]:
            return                                        # its output was changed: the next one, when fired
        c.chained = True
        self._launch(L, L.sig, frame=max(f_mix, m.m + 64))

    def _end_playlist(self, L: Playlist, t: Tap) -> None:
        if t in L.taps_:
            L.taps_.remove(t)
        if L.head is t:
            # it ended with nothing coming in behind: either it was not due, or nobody knew when
            # (not analyzed), or it was shorter than its analysis said
            if (not t.stopping and not t.chained and t.el is not None and L.continues(t.el)
                    and L.sig is not None and self._ready_playlist(L)):
                self._launch(L, L.sig)
            else:
                L.head = None
        if not L.taps_ and L.announced:
            L.announced = False
            self._release_title()

    def _preload(self, L: Playlist) -> None:
        """Whatever will play when fired (or segued) is already being decoded."""
        if not self._ready_playlist(L) or (L is self.emergency and not self._emergency):
            self._release_preload(L)
            return
        if L.pause is not None:
            el, ofs = L.pause
        elif L.sig is not None:
            el, ofs = L.sig, 0.0
        else:
            self._release_preload(L)
            return
        if L.preload is not None and L.preload[0] == el.id and abs(L.preload[1] - ofs) < 1e-3:
            return
        track = self._track(el.path)
        if track is not None and track.error:
            self._release_preload(L)
            return
        self._release_preload(L)
        L.preload = (el.id, ofs, self._decoder(el.path, ofs, track))

    @staticmethod
    def _release_preload(L: Playlist) -> None:
        if L.preload is not None:
            L.preload[2].close()
            L.preload = None

    def _take_preload(self, L: Playlist, el: Element, ofs: float):
        p = L.preload
        if p is not None and p[0] == el.id and abs(p[1] - ofs) < 1e-3 and not p[2].error:
            L.preload = None
            return p[2]
        return None

    def _stop_playlist(self, L: Playlist, seconds: float = FADE_STOP) -> None:
        for t in L.taps_:
            self._fade(t, seconds)
        L.head = None

    # ============================================================ cart wall: running

    def _launch_button(self, b: Button, frame=None):
        track = self._track(b.path)
        if track is not None and track.error:
            self._notice(tr("Cannot play %s") % os.path.basename(b.path))
            return None
        engine = self.engine
        if frame is None:
            frame = engine.m + int(STARTUP * engine.fs)
        if b.memory is not None and b.mem_path == b.path:
            decoder = MemorySource(b.memory)
        else:
            decoder = self._decoder(b.path, 0.0, track)
        t = self._tap_(engine, decoder, b.path, track, None, 0.0, frame,
                       self._gain(track, self.b_gain_db), GROUP_CARTWALL)
        self._by_voice[t.voice.id] = (b, t)
        b.taps_.append(t)
        b.head = t
        return t

    def _repeat(self, b: Button) -> None:
        """Looping button: the next cycle comes in right where this one ends."""
        c = b.head
        if not b.loop or c is None or c.chained or c.stopping or c.dur is None:
            return
        fs = self.engine.fs
        f_end = c.f_start + int(round(c.dur * fs))
        if f_end - self.engine.m > ADVANCE * fs:
            return
        c.chained = True
        self._launch_button(b, max(f_end, self.engine.m + 64))

    def _end_button(self, b: Button, t: Tap) -> None:
        if t in b.taps_:
            b.taps_.remove(t)
        if b.head is t:
            if b.loop and not t.stopping and not t.chained and t.started and self.ready():
                self._launch_button(b)
            else:
                b.head = None

    def _load_memory(self, b: Button) -> None:
        """Short buttons are decoded whole in another thread: then they start instantly."""
        if not b.path or b.loading or b.mem_path == b.path or not self.ffmpeg:
            return
        p = self._track(b.path)
        if p is None or p.error or p.length > MEMORY_MAX:
            return
        b.loading = True
        path = b.path
        threading.Thread(target=self._decode_button, args=(b, path, p), daemon=True,
                         name="cartwall").start()

    def _decode_button(self, b: Button, path: str, p) -> None:
        data = None
        try:
            f = FFmpegSource(self.ffmpeg, path, p.cue_in, p.cue_out, self.engine.fs, self.soxr)
            f.prepare()
            chunks = []
            limit = time.monotonic() + 60.0
            while not f.exhausted and time.monotonic() < limit:
                d = f.read(self.engine.fs, True)
                if len(d):
                    chunks.append(np.array(d, dtype=np.float32))
            f.close()
            if chunks and not f.error:
                data = np.ascontiguousarray(np.concatenate(chunks))
        except Exception:
            data = None
        with self._lock:
            b.loading = False
            if b.path == path:
                b.memory = data
                b.mem_path = path                  # even if it failed: no endless retries

    # ============================================================ events and level

    def _events(self) -> None:
        for m in [self.engine] + [e[0] for e in self._outputs.values()]:
            self._events_de(m)

    def _events_de(self, engine) -> None:
        ev = engine.events_aux
        while True:
            try:
                kind, vid, f = ev.popleft()
            except IndexError:
                return
            d = self._by_voice.get(vid)
            if d is None:
                continue
            owner, t = d
            if kind == "beginning":
                t.f_start = f
                t.t_start = engine.wall_at(f)
                t.started = True
                self._on_air_now(owner, t)
                continue
            del self._by_voice[vid]
            t.decoder.close()
            if not t.started and not t.stopping:
                self._notice(tr("Could not play %s") % os.path.basename(t.path))
            if isinstance(owner, Playlist):
                self._end_playlist(owner, t)
            else:
                self._end_button(owner, t)

    def _on_air_now(self, owner, t: Tap) -> None:
        p = t.track
        title = (p.title or p.name()) if p is not None else os.path.splitext(os.path.basename(t.path))[0]
        artist = p.artist if p is not None else ""
        entries = isinstance(owner, Playlist)
        if self.broadcast_log is not None:
            if owner is self.emergency:
                kind, remark = "emergency", ""
            elif entries:
                kind, remark = "aux_list", owner.visible()
            else:
                kind, remark = "cartwall", tr("Button %d") % (owner.i + 1)
            self.broadcast_log.write(t.t_start, kind, title, artist, t.dur or 0.0, remark, t.path)
        if entries and owner.title and self.title is not None and t.ofs == 0.0:
            c = self.cfg() if callable(self.cfg) else self.cfg
            self.title.held = True
            self.title.announce("song", title, artist, getattr(c, "station", ""), aux=True)
            owner.announced = True

    def _release_title(self) -> None:
        """No list with the title is playing any more: the main broadcast's title comes back."""
        if self.title is None or any(L.announced for L in self.lists):
            return
        if not self.title.release() and self.playout is not None:
            a = getattr(self.playout, "current", None)
            if a is not None and getattr(a, "state", "") == "air":
                c = self.cfg() if callable(self.cfg) else self.cfg
                self.title.announce(a.kind, a.track.title or a.track.name(), a.track.artist,
                                    getattr(c, "station", ""))

    def _level(self) -> None:
        """The main broadcast, at the lowest level asked for by whatever is playing here."""
        level = 1.0
        for L in self.lists:
            if any(not t.stopping for t in L.taps_):
                level = min(level, L.level())
        if any(not t.stopping for b in self.buttons for t in b.taps_):
            level = min(level, self._level_cartwall())
        self.engine.main_air = level

    def _level_cartwall(self) -> float:
        if self.b_main == "mute":
            return 0.0
        if self.b_main == "duck":
            return _db(-abs(self.b_duck_db))
        return 1.0

    def _restart(self, everything: bool = False) -> None:
        """
        We are off air: whatever was playing with the broadcast is over (lists
        with their own card go on, except when closing the program).
        """
        for vid, (owner, t) in list(self._by_voice.items()):
            if everything or t.engine is self.engine:
                self._fade(t, FADE_STOP)
                t.decoder.close()
                del self._by_voice[vid]
        for L in self.everything_():
            c = L.head
            if not (everything or (c is not None and c.engine is self.engine) or (c is None and not L.output)):
                continue
            if c is not None and c.started and c.dur is not None and L is not self.emergency:
                # so that it can carry on where it was
                va = max(0.0, (c.engine.m - c.f_start) / float(c.engine.fs))
                if va < c.dur - 1.0:
                    L.pause = (c.el, c.ofs + va)
                    L.sig = c.el if c.el in L.elements else L.sig
            L.taps_ = []
            L.head = None
            L.announced = False
        self._emergency = False
        for b in self.buttons:
            b.taps_ = []
            b.head = None
        self._release_title()
        self.engine.main_air = 1.0

    # ============================================================ preview

    def _step_preview(self) -> None:
        pre = self.pre
        if pre is None:
            return
        ev = pre.events
        while True:
            try:
                kind, vid, f = ev.popleft()
            except IndexError:
                break
            t = self.pre_tap
            if t is None or t.voice.id != vid:
                continue
            if kind == "beginning":
                t.f_start = f
                t.t_start = pre.wall_at(f)
                t.started = True
            else:
                t.decoder.close()
                self.pre_tap = None
                self._t_pre_free = time.monotonic()
        if self.pre_tap is None and pre.is_open() and \
                time.monotonic() - self._t_pre_free > WAIT_CLOSING_PRE and not pre.simulated:
            pre.close()

    def _stop_pre(self) -> None:
        t = self.pre_tap
        if t is not None and self.pre is not None:
            fs = self.pre.fs
            self.pre.order("fade", t.voice.id, self.pre.m + int(0.01 * fs), int(0.08 * fs), 1.0)
            self.pre_tap = None
            self._t_pre_free = time.monotonic()

    # ============================================================ commands (any thread)

    def action(self, d: dict):
        """
        Single entry point for both interfaces. `d` carries "action" and its
        data; returns (ok, message).
        """
        if not isinstance(d, dict):
            return False, tr("unreadable command")
        name = str(d.get("action", ""))
        f = getattr(self, "_do_" + name, None)
        if f is None:
            return False, tr("unknown action")
        with self._lock:
            try:
                r = f(d)
            except (KeyError, IndexError, TypeError, ValueError) as e:
                return False, tr("unreadable command") + " (%s)" % e
        if r is None:
            return True, ""
        if isinstance(r, str):
            return False, r
        return r

    def _entries(self, d: dict) -> Playlist:
        n = int(d["entries"])
        if not 0 <= n < N_PLAYLISTS:
            raise IndexError("entries")
        return self.lists[n]

    @staticmethod
    def _element(L: Playlist, d: dict, key: str = "index") -> Element:
        i = int(d[key])
        if not 0 <= i < len(L.elements):
            raise IndexError(key)
        return L.elements[i]

    def _button(self, d: dict) -> Button:
        i = int(d["button"])
        if not 0 <= i < N_BUTTONS:
            raise IndexError("button")
        return self.buttons[i]

    def _changed(self, content: bool = True) -> None:
        self._dirty = True
        self._t_dirty = time.monotonic()
        if content:
            self.version += 1

    NOT_AIRS = N_("The aux lists and the cart wall play through the broadcast output: go on air "
                  "first.")

    # --- list transport

    def _do_play(self, d):
        L = self._entries(d)
        if not self._ready_playlist(L):
            return tr(self.NOT_AIRS)
        if d.get("index") is not None:
            el = self._element(L, d)
            if L.head is not None:
                self._stop_playlist(L, FADE_SKIP)
            self._launch(L, el)
            self._changed(False)
            return None
        if L.head is not None:
            return None                                   # already playing
        if L.pause is not None and L.pause[0] in L.elements:
            el, ofs = L.pause
            self._launch(L, el, ofs, input=INPUT_RESUME)
            return None
        el = L.sig if L.sig in L.elements else (L.elements[0] if L.elements else None)
        if el is None:
            return tr("The list is empty.")
        self._launch(L, el)
        self._changed(False)
        return None

    def _do_pause(self, d):
        """Pause and, if it was already paused, carry on where it was."""
        L = self._entries(d)
        c = L.head
        if c is None:
            if L.pause is not None:
                return self._do_play({"entries": d["entries"]})
            return None
        m = c.engine
        va = max(0.0, (m.m - c.f_start) / float(m.fs)) if c.started else 0.0
        self._stop_playlist(L, FADE_PAUSE)
        L.pause = (c.el, c.ofs + va)
        if c.el in L.elements:
            L.sig = c.el
        return None

    def _do_stop(self, d):
        L = self._entries(d)
        self._stop_playlist(L)
        L.pause = None
        return None

    def _do_next_item(self, d):
        """Jump to the next one now, with a short fade."""
        L = self._entries(d)
        if not self._ready_playlist(L):
            return tr(self.NOT_AIRS)
        L.pause = None
        sig = L.sig
        self._stop_playlist(L, FADE_SKIP)
        if sig is not None and sig in L.elements:
            self._launch(L, sig)
        return None

    def _do_cue(self, d):
        """Mark the one that comes in when firing or segueing."""
        L = self._entries(d)
        L.sig = self._element(L, d)
        L.pause = None
        self._changed(False)
        return None

    def _do_stop_point(self, d):
        """Set or clear the stop point of an item."""
        L = self._entries(d)
        el = self._element(L, d)
        el.stop = (not el.stop) if d.get("value") is None else bool(d["value"])
        self._changed()
        return None

    # --- list content

    @staticmethod
    def expand(given_paths) -> list:
        """Files, folders (with subfolders) and .m3u/.pls playlists: the audio in them, in order."""
        res = []
        for r in given_paths:
            r = str(r).strip().strip('"')
            if not r:
                continue
            if os.path.isdir(r):
                found = []
                for root, folders, files in os.walk(r):
                    folders.sort(key=_natural)
                    found += [os.path.join(root, f) for f in files if paths.is_audio(f)]
                res += sorted(found, key=_natural)
            elif paths.is_playlist(r) and os.path.isfile(r):
                try:
                    res += read_playlist(r)
                except OSError:
                    pass
            elif paths.is_audio(r) and os.path.isfile(r):
                res.append(os.path.normpath(r))
        return res

    def _do_add(self, d):
        L = self._entries(d)
        new = self.expand(d.get("paths") or [])
        if not new:
            return tr("There is no audio there to add.")
        pos = d.get("position")
        pos = len(L.elements) if pos is None else max(0, min(len(L.elements), int(pos)))
        els = [Element(r) for r in new]
        L.elements[pos:pos] = els
        if L.sig is None and L.head is None and L.pause is None:
            L.sig = els[0]
        elif L.sig is None and L.head is not None:
            L.sig = L.behind_of(L.head.el)              # the one playing was the last: now there is more
        for r in new:
            self._request(r)
        self._changed()
        return True, tr("%d audio files added.") % len(els) if len(els) != 1 else ""

    def _do_remove(self, d):
        L = self._entries(d)
        remove = sorted({int(i) for i in (d.get("indices") or []) if 0 <= int(i) < len(L.elements)},
                        reverse=True)
        pos_sig = L.index(L.sig) if L.sig is not None else -1
        for i in remove:
            el = L.elements[i]
            del L.elements[i]
            if L.pause is not None and L.pause[0] is el:
                L.pause = None
        if L.sig is not None and L.sig not in L.elements:
            # the next one was removed: the one left in its place takes over
            pos = pos_sig - sum(1 for i in remove if i < pos_sig)
            if pos < len(L.elements):
                L.sig = L.elements[pos]
            else:
                L.sig = L.elements[0] if L.loop and L.elements else None
        self._changed()
        return None

    def _do_move(self, d):
        L = self._entries(d)
        el = self._element(L, d)
        target = max(0, min(len(L.elements) - 1, int(d["target"])))
        L.elements.remove(el)
        L.elements.insert(target, el)                   # the one marked as next stays so
        self._changed()
        return None

    def _do_clear(self, d):
        L = self._entries(d)
        L.elements = []
        L.sig = None
        L.pause = None
        self._changed()
        return None

    def _do_settings(self, d):
        L = self._entries(d)
        c = d.get("fields") or {}
        if "name" in c:
            L.name = str(c["name"]).strip()[:60]
        if c.get("mode") in MODES:
            L.mode = c["mode"]
        if "loop" in c:
            L.loop = bool(c["loop"])
            if L.head is not None and L.sig is None:
                L.sig = L.behind_of(L.head.el)
        if c.get("main_air") in WITH_MAIN:
            L.main_air = c["main_air"]
        if "duck_db" in c:
            L.duck_db = _num(c["duck_db"], L.duck_db, 0.0, 60.0)
        if "gain_db" in c:
            L.gain_db = _num(c["gain_db"], L.gain_db, -24.0, 12.0)
        if "title" in c:
            L.title = bool(c["title"])
            if not L.title and L.announced:
                L.announced = False
                self._release_title()
        if "output" in c:
            L.output = str(c["output"] or "")             # what is already playing carries on where it was
            self._release_preload(L)
        self._changed()
        return None

    def save_list(self, n: int, path: str) -> str:
        """Write aux list n as .m3u8. Returns an error, or "". (Desktop window only.)"""
        with self._lock:
            L = self.lists[n]
            lines = ["#EXTM3U"]
            for el in L.elements:
                p = self._track(el.path)
                if p is not None and not p.error:
                    lines.append("#EXTINF:%d,%s" % (round(p.length), p.name()))
                lines.append(el.path)
        try:
            with open(path, "w", encoding="utf-8", newline="\r\n") as fh:
                fh.write("\n".join(lines) + "\n")
        except OSError as e:
            return str(e)
        return ""

    # --- cart wall

    def _do_fire(self, d):
        """Press a button: if it is not playing, it goes; if it is, it stops."""
        b = self._button(d)
        if b.head is not None and not b.head.stopping:
            for t in b.taps_:
                self._fade(t, FADE_BUTTON)
            b.head = None
            return None
        if not b.path:
            return tr("That button has no audio.")
        if not self.ready():
            return tr(self.NOT_AIRS)
        self._launch_button(b)
        return None

    def _do_assign(self, d):
        b = self._button(d)
        path = str(d.get("path") or "")
        if path and not (paths.is_audio(path) and os.path.isfile(path)):
            return tr("That is not an audio file.")
        b.path = os.path.normpath(path) if path else ""
        if "label" in d:
            b.label = str(d.get("label") or "").strip()[:40]
        elif not path:
            b.label = ""
        b.memory = None
        b.mem_path = ""
        if b.path:
            self._request(b.path)
            self._load_memory(b)
        self._changed()
        return None

    def _do_button(self, d):
        b = self._button(d)
        c = d.get("fields") or {}
        if "label" in c:
            b.label = str(c["label"] or "").strip()[:40]
        if "loop" in c:
            b.loop = bool(c["loop"])
        self._changed()
        return None

    def _do_cartwall(self, d):
        c = d.get("fields") or {}
        if c.get("main_air") in WITH_MAIN:
            self.b_main = c["main_air"]
        if "duck_db" in c:
            self.b_duck_db = _num(c["duck_db"], self.b_duck_db, 0.0, 60.0)
        if "gain_db" in c:
            self.b_gain_db = _num(c["gain_db"], self.b_gain_db, -24.0, 12.0)
        self._changed()
        return None

    def _do_stop_cartwall(self, d):
        for b in self.buttons:
            for t in b.taps_:
                self._fade(t, FADE_BUTTON)
            b.head = None
        return None

    def _do_stop_all(self, d):
        for L in self.lists:
            self._stop_playlist(L)
            L.pause = None
        self._do_stop_cartwall(d)
        return None

    # --- preview

    def _do_preview(self, d):
        if d.get("path"):
            path = str(d["path"])
        elif d.get("button") is not None:
            path = self._button(d).path
        else:
            path = self._element(self._entries(d), d).path
        if not path or not os.path.isfile(path):
            return tr("That is not an audio file.")
        if not self.ffmpeg:
            return tr("ffmpeg cannot be found.")
        if self.pre is None:
            self.pre = Engine(48000)
        pre = self.pre
        if not pre.is_open():
            try:
                pre.open(self.pre_api, self.pre_device, 0.15)
            except Exception as e:
                return tr("Cannot open the preview sound card: %s") % e
        self._stop_pre()
        track = self._track(path)
        self._request(path)
        ofs = 0.0
        if d.get("final") and track is not None and not track.error:
            ofs = max(0.0, track.length - FINAL_PREVIEW)
        decoder = self._decoder(path, ofs, track)
        self.pre_tap = self._tap_(pre, decoder, path, track, None, ofs, pre.m + int(0.08 * pre.fs),
                                  self._gain(track, 0.0), 0)
        return None

    def _do_stop_preview(self, d):
        self._stop_pre()
        return None

    def _do_preview_device(self, d):
        self.pre_api = str(d.get("api") or "")
        self.pre_device = str(d.get("device") or "")
        self._stop_pre()
        if self.pre is not None and self.pre.is_open():
            self.pre.close()
        self._changed(False)
        return None

    # ============================================================ snapshot for the interfaces

    def _text(self, path: str):
        p = self._track(path)
        if p is None or p.error:
            return os.path.splitext(os.path.basename(path))[0], "", p
        return p.title or os.path.splitext(os.path.basename(path))[0], p.artist, p

    def _intro(self, path: str) -> float:
        return self.marks.intro(path) if self.marks is not None else 0.0

    def _left_(self, L: Playlist, now: float):
        """
        Backtiming: how long until the list stops by itself (mode, stop point or
        end), counting the crossings. None: unknown (files not analyzed) or it
        is not going to stop (auto with loop).
        """
        c = L.head
        if c is None or c.dur is None:
            return None
        va = max(0.0, now - c.t_start)
        if c.stopping:
            return None
        if c.chained or not L.continues(c.el) or L.sig is None:
            return max(0.0, c.dur - va) if not c.chained else None
        total = c.advance - va
        el, seen = L.sig, set()
        while el is not None:
            if el.id in seen:
                return None
            seen.add(el.id)
            p = self._track(el.path)
            if p is None or p.error:
                return None
            nxt = L.behind_of(el)
            if L.continues(el) and nxt is not None:
                total += self._advance(p)
                el = nxt
            else:
                total += p.length
                break
        return max(0.0, total)

    def state(self, version: int = -1) -> dict:
        """
        What the interfaces show. List items are only included if they have changed since `version`.
        """
        with self._lock:
            ready = self.ready()
            now = self.engine.now() if ready else time.time()
            lists = []
            for L in self.lists:
                c = L.head
                now_l = c.engine.now() if c is not None else now
                snapshot = {"n": L.n, "name": L.name, "visible": L.visible(), "mode": L.mode,
                            "loop": L.loop, "main_air": L.main_air, "duck_db": L.duck_db,
                            "gain_db": L.gain_db, "title": L.title, "output": L.output,
                            "ready": self._ready_playlist(L),
                            "cursor": L.index(L.sig) if L.sig is not None else -1,
                            "state": "stopped", "current": -1, "t_start": 0.0, "dur": 0.0, "va": 0.0,
                            "what": "", "who": "", "left_": None, "end": None,
                            "total": 0.0, "n_elements": len(L.elements)}
                if c is not None:
                    title, artist, _ = self._text(c.path)
                    snapshot.update(state="playing", current=L.index(c.el), t_start=c.t_start,
                                    dur=c.dur or 0.0, va=max(0.0, now_l - c.t_start), what=title, who=artist,
                                    path=c.path, ofs=c.ofs, intro=max(0.0, self._intro(c.path) - c.ofs))
                    r = self._left_(L, now_l)
                    if r is not None:
                        snapshot["left_"] = r
                        snapshot["end"] = time.time() + r
                elif L.pause is not None:
                    el, pos = L.pause
                    title, artist, p = self._text(el.path)
                    snapshot.update(state="pause", current=L.index(el), va=pos, what=title, who=artist,
                                    dur=(p.length if p is not None and not p.error else 0.0))
                total = 0.0
                elements = []
                for el in L.elements:
                    title, artist, p = self._text(el.path)
                    dur = p.length if p is not None and not p.error else 0.0
                    total += dur
                    if version != self.version:
                        elements.append({"path": el.path, "title": title, "artist": artist,
                                         "dur": dur, "stop": el.stop, "pending": p is None,
                                         "error": bool(p is not None and p.error),
                                         "intro": self._intro(el.path)})
                snapshot["total"] = total
                if version != self.version:
                    snapshot["elements"] = elements
                lists.append(snapshot)
            buttons = []
            for b in self.buttons:
                c = b.head
                title, _, p = self._text(b.path) if b.path else ("", "", None)
                buttons.append({"path": b.path, "label": b.label or title, "own": bool(b.label),
                                "loop": b.loop, "dur": p.length if p is not None and not p.error else 0.0,
                                "playing": c is not None and not c.stopping,
                                "t_start": c.t_start if c is not None else 0.0,
                                "va": max(0.0, now - c.t_start) if c is not None else 0.0,
                                "entries": b.memory is not None and b.mem_path == b.path})
            pre = {"api": self.pre_api, "device": self.pre_device, "playing": False,
                   "what": "", "va": 0.0, "dur": 0.0, "same": self._same_card()}
            t = self.pre_tap
            if t is not None:
                pre.update(playing=True, what=self._text(t.path)[0], dur=(t.dur or 0.0) ,
                           va=max(0.0, time.time() - t.t_start) if t.started else 0.0, ofs=t.ofs)
            notices = [{"t": tt, "text": x} for tt, x in self.notices if time.time() - tt < 60.0]
            E = self.emergency
            emergency = {"active": self._emergency, "what": self._text(E.head.path)[0] if E.head else ""}
            return {"version": self.version, "ready": ready, "now": now, "lists": lists,
                    "emergency": emergency,
                    "cartwall": {"main_air": self.b_main, "duck_db": self.b_duck_db,
                                 "gain_db": self.b_gain_db, "buttons": buttons},
                    "preview": pre, "notices": notices, "main_level": self.engine.main_air}

    def _same_card(self) -> bool:
        """The preview uses the same card as the broadcast: it would be heard on air."""
        c = self.cfg() if callable(self.cfg) else self.cfg
        s = getattr(c, "output", None)
        if s is None or s.api == WITHOUT_CARD:
            return False
        return (self.pre_device or "") == (s.device or "") and \
            (not self.pre_device or (self.pre_api or s.api) == s.api)

    def summary(self) -> list:
        """For the on-air page: what is playing now in the aux lists and the cart wall."""
        with self._lock:
            if not self._by_voice:
                return []
            res = []
            for L in self.everything_():
                c = L.head
                if c is None:
                    continue
                res.append({"name": tr(L.visible()), "title": self._text(c.path)[0],
                            "left_": (c.dur - max(0.0, c.engine.now() - c.t_start)) if c.dur else None,
                            "main_air": L.main_air, "emergency": L is self.emergency})
            n = sum(1 for b in self.buttons if b.head is not None and not b.head.stopping)
            if n:
                res.append({"name": tr("Cart wall"), "title": tr("%d buttons playing") % n if n > 1
                            else next(self._text(b.path)[0] for b in self.buttons
                                      if b.head is not None and not b.head.stopping),
                            "left_": None, "main_air": self.b_main})
            return res

    # ============================================================ disk

    def _to_dict(self) -> dict:
        return {
            "lists": [{"name": L.name, "mode": L.mode, "loop": L.loop, "main_air": L.main_air,
                       "duck_db": L.duck_db, "gain_db": L.gain_db, "title": L.title,
                       "output": L.output,
                       "next_item": L.index(L.sig) if L.sig is not None else -1,
                       "elements": [{"path": el.path, "stop": el.stop} for el in L.elements]}
                      for L in self.lists],
            "cartwall": {"main_air": self.b_main, "duck_db": self.b_duck_db,
                         "gain_db": self.b_gain_db,
                         "buttons": [{"path": b.path, "label": b.label, "loop": b.loop}
                                     for b in self.buttons]},
            "preview": {"api": self.pre_api, "device": self.pre_device},
        }

    def _load(self) -> None:
        if not self.path:
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except FileNotFoundError:
            return
        except Exception:
            try:                                          # broken: set it aside and start from scratch
                os.replace(self.path, self.path + ".broken")
            except OSError:
                pass
            return
        for L, x in zip(self.lists, d.get("lists") or []):
            if not isinstance(x, dict):
                continue
            L.name = str(x.get("name") or "")[:60]
            L.mode = x.get("mode") if x.get("mode") in MODES else L.mode
            L.loop = bool(x.get("loop"))
            L.main_air = x.get("main_air") if x.get("main_air") in WITH_MAIN else L.main_air
            L.duck_db = _num(x.get("duck_db"), L.duck_db, 0.0, 60.0)
            L.gain_db = _num(x.get("gain_db"), L.gain_db, -24.0, 12.0)
            L.title = bool(x.get("title"))
            L.output = str(x.get("output") or "")
            L.elements = [Element(str(e.get("path", "")), bool(e.get("stop")))
                          for e in (x.get("elements") or []) if isinstance(e, dict) and e.get("path")]
            i = x.get("next_item", -1)
            if isinstance(i, int) and 0 <= i < len(L.elements):
                L.sig = L.elements[i]
            elif L.elements:
                L.sig = L.elements[0]
        bt = d.get("cartwall") or {}
        self.b_main = bt.get("main_air") if bt.get("main_air") in WITH_MAIN else self.b_main
        self.b_duck_db = _num(bt.get("duck_db"), self.b_duck_db, 0.0, 60.0)
        self.b_gain_db = _num(bt.get("gain_db"), self.b_gain_db, -24.0, 12.0)
        for b, x in zip(self.buttons, bt.get("buttons") or []):
            if isinstance(x, dict):
                b.path = str(x.get("path") or "")
                b.label = str(x.get("label") or "")[:40]
                b.loop = bool(x.get("loop"))
        pre = d.get("preview") or {}
        self.pre_api = str(pre.get("api") or "")
        self.pre_device = str(pre.get("device") or "")
        for r in self._paths():
            self._request(r)

    def _save(self) -> None:
        self._dirty = False
        if not self.path:
            return
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._to_dict(), fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            self._dirty = True                            # disk full, read-only folder: later
            self._t_dirty = time.monotonic() + 30.0
