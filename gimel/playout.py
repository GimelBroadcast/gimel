# -*- coding: utf-8 -*-
"""
Playout: takes the rundown to air.

The planner says WHAT plays and when; the engine knows how to put a voice on an
exact frame. The playout sits in between: a few tenths of a second before each change
(a crossing between songs, a time signal, a block) it works out the frame and hands
the engine the voices and the fades.

Two clocks live together here and each thing follows its own:

  - Within a segment, songs are CHAINED IN FRAMES: the next one comes in when the one
    playing reaches its mix point, to the sample.
  - Anchors follow the WALL CLOCK: the time signal starts on the frame that matches the
    top of the hour, whatever happens to the music.

As the sound card and the PC clock do not run exactly alike, before each crossing
whatever is left over or missing is spread again among the remaining songs (the
"refit"): the segment always ends right on its anchor.

Everything that changes the state happens in a single thread (`step`). The interface
leaves commands in a mailbox and reads a snapshot of the state; it never touches
anything.
"""

import os
import queue
import threading
import time
import traceback
from collections import deque
from datetime import datetime

from . import config as config_module
from . import cue as cue_module
from .sources import LiveSource, FFmpegSource, MemorySource
from .music import Rules, key as song_key, longest_ago
from .language import N_, tr
from .engine import SYSTEM, Voice
from .planner import (AIR, ERROR, END, PLAN, PREP, PROG, TOL_MISSING, AudioAnchor,
                      BlockAnchor, CrossingAnchor, Song, PlanPass, Planner, Request, Segment,
                      top_of_hour)
from .program import cues_of, elements_of
from .broadcast_log import CUT, BroadcastLog
from .paths import is_program

MAINS = ("song", "time_signal", "event", "spot", "filler", "ad_jingle", "network", "program")


class Playout:
    ADVANCE = 2.0        # s in advance with which a crossing is handed to the engine
    MARGIN_ANCHOR = 1.5  # s added to the previous fade to hand over an anchor
    PREPARE = 25.0       # s in advance with which a decoder is started
    LOOK = 10.0          # how often (s) we look whether folders and playlists have changed

    def __init__(self, cfg, bib, rotation, engine, ffmpeg: str, soxr: bool = False,
                 broadcast_log=None, cues=None, title=None):
        self.cfg = cfg.clone()
        self.bib = bib
        self.rotation = rotation
        self.engine = engine
        self.ffmpeg = ffmpeg
        self.soxr = soxr
        self.broadcast_log = broadcast_log or BroadcastLog("")
        self.cues = cues
        self.title = title
        self.plan = Planner(self.cfg, self)
        self.network = None              # set by the core: CUE Server and direct link (gimel/network.py)
        self.traffic_folder = ""         # set by the core: the lists of GIMEL Traffic
        self.turns = 0                   # how many times the thread has gone round: the guard looks at it
        self.music = None                # set by the core: categories, clocks and rules (gimel/music.py)
        self.reopen = None               # set by the core: reopens the card if it drops

        self.on_air = False
        self.plans = []         # the current hour and, near its end, the next one
        self.preview_text = []  # stopped: the rundown that would play if we went on air now
        self._t_preview = 0.0
        self.ib = 0             # current block of plans[0]
        self.items = {}         # voice id -> Item
        self.playing = []       # music in the engine that an anchor will have to silence
        self.jingle_count = 0   # song changes since the last jingle
        self.last_jingle = ""   # so as not to play the same one twice in a row
        self.talk_count = 0     # song changes since the last talk bed
        self.f_busy = 0         # frame until which whatever the anchors have launched is playing
        self._f_program = None  # where the last piece of the program ends: the next one is glued to it
        self._prog = None       # what is being announced of the program that is playing
        self._t_flot = 0.0
        self._start_broadcast = 0.0
        self.current = None
        self.current_jingle = None
        self.played = deque(maxlen=600)  # last songs aired, to avoid repeats
        self.history = deque(maxlen=400)
        self.notices = deque(maxlen=40)
        self.vetoed = {}                 # path -> until when it is not counted on
        self.mailbox = queue.Queue()
        self._worker = None
        self.unattended = False          # nobody is there (backup, pre-recording): every slot is automatic
        self.waiting = False             # holding the next song until somebody presses Next
        self.stop_after = False          # live assist: hold when the one playing ends
        self._go = False                 # Next has been pressed: the next change is let through
        self._t_wait = 0.0
        self.requests = []               # songs put in the rundown by hand, or moved (planner.Request)
        self._t_asked = 0.0
        self._unknown = 0                # how many of them are still being analyzed
        self._exit_ = False
        self._skips = engine.skips
        self._t_redo = 0.0
        self._t_save = 0.0
        self._t_snapshot = 0.0
        self._t_reopen = 0.0
        self._t_look = 0.0
        self._changes = bib.changes       # how far library changes have been taken into account
        self._snapshot ={"on_air": False, "rundown": [], "notices": []}
        for st in rotation.e.values():         # what was played before closing counts too
            if isinstance(st, dict):
                self.played.extend(st.get("rec", [])[-60:])

    # ============================================================ supplier

    def queue(self, source: str, order: str = "shuffle", min_dur: float = 0.0,
              max_dur: float = 0.0) -> list:
        """Tracks already analyzed from a source, in rotation order."""
        if not source:
            return []
        paths = self.bib.list_files(source)
        if not paths:
            return []
        deep = 400
        if order == "clock":                     # a category may be far down the queue
            deep = 5000
            queued = longest_ago(paths, self.rotation.e.get("#plays", {}))
        else:
            queued = self.rotation.queue(source, order, paths, artist=self._artist,
                                         separate=self.cfg.mix.artist_separation)
        now = time.monotonic()
        res = []
        requested = 0
        for r in queued[:deep]:
            p = self.bib.track(r, urgent=requested < 12)
            if p is None:
                requested += 1
                if order == "sequential":
                    break                                 # without skipping the order
                continue
            if p.error or p.length <= 0.2 or self.vetoed.get(r, 0.0) > now:
                continue
            if min_dur and p.length < min_dur:
                continue
            if max_dur and p.length > max_dur:
                continue
            res.append(p)
            if len(res) >= (140 if deep == 400 else 2000):
                break
        return res

    def entries(self, source: str) -> list:
        """The audio in a list, in order and just once, regardless of the rotation."""
        return self._known(self.bib.list_files(source) or [])

    def rules(self):
        """The rules of the music for a planning pass, or None if there are none and no clocks either."""
        mz = self.cfg.mix
        clocks = self.cfg.general.order == "clock" or any(f.order == "clock" for f in self.cfg.slots)
        if self.music is None or not (mz.artist_minutes > 0 or mz.title_hours > 0 or clocks or self.music.limited()):
            return None
        plays = {k: tuple(v) for k, v in self.rotation.e.get("#plays", {}).items()}
        return Rules(self.music, plays, mz.artist_minutes, mz.title_hours)

    def clock(self, name: str) -> list:
        return self.music.clock(name) if self.music is not None else []

    def _record_play(self, it) -> None:
        """When each song played, for the rules and the clocks. Three days are enough."""
        if self.music is None:
            return
        d = self.rotation.e.setdefault("#plays", {})
        d[song_key(it.track.path)] = [round(it.t_start, 1), self.music.artist(it.track)]
        if len(d) > 3000:
            for k in sorted(d, key=lambda k: d[k][0])[:500]:
                del d[k]

    def rest_of_list(self, source: str) -> list:
        """What is left to play from an imported log."""
        return self._known(self.rotation.rest(source, self.bib.list_files(source) or []))

    def _known(self, paths: list) -> list:
        now = time.monotonic()
        res = []
        for r in paths:
            p = self.bib.track(r, urgent=True)
            if p is None:
                break                                     # without skipping the order
            if not p.error and p.length > 0.2 and self.vetoed.get(r, 0.0) <= now:
                res.append(p)
        return res

    def floating_done(self, key: str) -> bool:
        return key in self.rotation.e.get("#events", {}).get("completed", {})

    def _record_floating(self, key: str) -> None:
        """
        It is kept on disk: if the program reopens within the margin, the event is not repeated.
        """
        completed = self.rotation.e.setdefault("#events", {}).setdefault("completed", {})
        completed[key] = self.engine.now()
        for k in [k for k, t in completed.items() if self.engine.now() - t > 2 * 86400.0]:
            del completed[k]
        self.rotation._dirty = True

    def program_in_progress(self, start: float):
        """
        {path, pos, t}: the program of the slot that began at `start` and where it was at time t.
        """
        d = self.rotation.e.get("#program")
        return d if isinstance(d, dict) and abs(float(d.get("start", 0.0)) - start) < 1.0 else None

    def cycle(self, source: str, order: str) -> list:
        return self.rotation.cycle(source, order) if source else []

    def track(self, path: str):
        return self.bib.track(path, urgent=True)

    def pending(self, source: str) -> bool:
        return self.bib.pending(source)

    def _artist(self, path: str) -> str:
        p = self.bib.known(path)
        return p.artist.lower() if p is not None else ""

    # ============================================================ interface (any thread)

    def start_up(self) -> None:
        self.mailbox.put(("start_up",))

    def stop(self) -> None:
        self.mailbox.put(("stop",))

    def skip(self) -> None:
        self.mailbox.put(("skip",))

    def hold(self) -> None:
        """Live assist: stop after the song that is playing (or not, if it was asked for already)."""
        self.mailbox.put(("hold",))

    def request(self, path: str, where: str = "next", before: str = "") -> None:
        """Put a song in the rundown: where = next | queue (after the other requests) | before (the one in `before`)."""
        self.mailbox.put(("request", path, where, before))

    def move(self, path: str, step: int = 0, before=None) -> None:
        """Move a song that is still to come: `step` places, or to just before another one ("" = to the end)."""
        self.mailbox.put(("move", path, step, before))

    def remove(self, path: str) -> None:
        """Take a song that is still to come out of the rundown."""
        self.mailbox.put(("remove", path))

    def replan(self) -> None:
        self.mailbox.put(("replan",))

    def apply_config(self, cfg) -> None:
        self.mailbox.put(("config", cfg.clone()))

    def time_on_air(self) -> float:
        return self.engine.now() - self._start_broadcast if self.on_air else 0.0

    def snapshot(self) -> dict:
        return self._snapshot

    def start_thread(self) -> None:
        if self._worker is None:
            self._exit_ = False
            self._worker = threading.Thread(target=self._loop, daemon=True, name="playout")
            self._worker.start()

    def stop_thread(self) -> None:
        self._exit_ = True
        h, self._worker = self._worker, None
        if h is not None:
            h.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._exit_:
            self.turns += 1
            try:
                self.step()
            except Exception:
                self._notice(tr("Internal error: ") + traceback.format_exc(limit=3).strip().splitlines()[-1])
                traceback.print_exc()
                time.sleep(0.2)
            time.sleep(0.03)

    # ============================================================ the step

    def step(self) -> None:
        self._commands()
        self._events()
        now = time.monotonic()
        if now - self._t_look > self.LOOK:
            self._t_look = now
            self._look_library()
        if self.on_air:
            self._watch()
            self._follow_program()
            self._ensure_plans()
            if self._unknown and now - self._t_asked > 0.5:
                self._t_asked, n = now, self._unknown
                self._resolve()
                if self._unknown != n:
                    self._changed_by_hand()
            self._schedule_event()
            self._prepare()
        elif now - self._t_preview > 4.0:
            self._t_preview = now
            self._view_preview()
        if now - self._t_snapshot > 0.2:
            self._t_snapshot = now
            self._snapshot = self._take_snapshot()
        if now - self._t_save > 20.0:
            self._t_save = now
            self.rotation.save()
            self.broadcast_log.flush()

    def _notice(self, text: str) -> None:
        if self.notices and self.notices[-1][1] == text:
            return
        self.notices.append((time.time(), text))

    def _commands(self) -> None:
        while True:
            try:
                o = self.mailbox.get_nowait()
            except queue.Empty:
                return
            if o[0] == "start_up":
                self._start_up()
            elif o[0] == "stop":
                self._stop()
            elif o[0] == "skip":
                self._next()
            elif o[0] == "hold":
                self._hold()
            elif o[0] in ("request", "move", "remove"):
                getattr(self, "_" + o[0])(*o[1:])
            elif o[0] == "replan":
                if self.on_air:
                    self._replan()
            elif o[0] == "config":
                self.cfg = o[1]
                self.plan.cfg = self.cfg
                if self.cues is not None:
                    self.cues.configure(self.cfg.cue)
                if self.title is not None:
                    self.title.configure(self.cfg.metadata)
                if self.on_air:
                    self._let_go_program()
                    self._replan()
                self._t_preview = 0.0

    def _look_library(self) -> None:
        """
        Folders and playlists can change while the program runs. The library is
        asked to look at them again (it does so once a minute at most) and, if
        audio has come in or gone, what is left of the rundown is chosen again:
        new files enter their rotation and missing ones leave it without getting
        to fail on air.
        """
        for o in config_module.sources(self.cfg):
            self.bib.list_files(o)
        changes = self.bib.changes
        if changes == self._changes:
            return
        if self.on_air and self.plans:
            if self._on_drop():
                return                                    # not with an audio change about to happen: later
            self._refit()
        self._changes = changes

    def _on_drop(self) -> bool:
        """
        Whether the next item of the rundown is about to come in: swapping it now would leave no
        time to decode another.
        """
        now = self.engine.now()
        for _, t in self._upcoming():
            return t - now < self.PREPARE + 5.0
        return False

    def _view_preview(self) -> None:
        """
        Stopped: the rotation for what is left of the hour, as if we went on air
        right now. It is redone every few seconds (the clock runs and the library
        may still be being analyzed); as choosing has no randomness, the list does
        not dance: it just gets shorter at the end.
        """
        now = time.time()
        pass_ = self._pass_()
        plans = [self.plan.plan_hour(top_of_hour(now), begin=now + 0.25, pass_=pass_)]
        if now >= plans[0].h1 - 300.0:
            pass_.program = plans[0].program
            plans.append(self.plan.plan_hour(plans[0].h1, pass_=pass_))
        self.preview_text = plans

    def _pass_(self) -> PlanPass:
        pass_ = PlanPass(self.played, self.jingle_count, self.last_jingle)
        pass_.talk_count = self.talk_count
        self._resolve()
        pass_.requests = [q for q in self.requests if q.track is not None]
        return pass_

    def _start_up(self) -> None:
        if self.on_air:
            return
        self.f_busy = 0
        self._f_program = None
        self._prog = None
        self.waiting = self.stop_after = self._go = False
        self._start_broadcast = self.engine.now()
        self.on_air = True
        self.preview_text = []
        self.plans = []
        self.ib = 0
        self.jingle_count = 0
        self.current = None
        self.current_jingle = None
        self._skips = self.engine.skips
        self._changes = self.bib.changes                  # the rundown is made now, with what there is
        self.broadcast_log.write(self.engine.now(), "system", N_("Broadcast started"))

    def _stop(self) -> None:
        if not self.on_air:
            return
        self.on_air = self.unattended = False
        self.waiting = self.stop_after = self._go = False
        fs = self.engine.fs
        self.engine.order("flush", self.engine.m, int(0.4 * fs))
        for plan in self.plans:
            self._release_plan(plan)
        self.plans = []
        self.ib = 0
        self.playing = []
        self.current = None
        self.current_jingle = None
        self.rotation.save()
        self.broadcast_log.write(self.engine.now(), "system", N_("Broadcast stopped"))

    # ============================================================ manual and live assist

    def _mode(self, b) -> str:
        """The mode of a segment: auto | assist | manual."""
        return "auto" if self.unattended or not isinstance(b, Segment) else b.slot.mode

    def _holds(self, b) -> bool:
        """Whether the next song of this segment has to wait for somebody to press Next."""
        mode = self._mode(b)
        return not self._go and (mode == "manual" or (mode == "assist" and self.stop_after))

    def _wait(self, b: Segment) -> bool:
        """
        The change of song is here and it is held: what was playing runs to its end and the rest of the rundown
        moves ahead of the clock. It always stays a few seconds away, so the next song is ready in memory.
        """
        engine, fs = self.engine, self.engine.fs
        self.waiting = True
        engine.f_sound = max(engine.f_sound, engine.m)     # it is silent on purpose: the silence detector does not count it
        f = engine.m + int((self.ADVANCE + 1.0) * fs)
        if b.ic > 0:
            hdr = b.songs[b.ic - 1]
            hdr.advance = hdr.full = max(0.05, (f - hdr.f_start) / float(fs))
            hdr.trim = 0.0
        else:
            b.f_base = f
            b.immediate = False
        if time.monotonic() - self._t_wait > 5.0:          # there is less hour left: other songs may fit better
            self._t_wait = time.monotonic()
            self._refit()
        else:
            self._fit(b, fill_in=False)
        return False

    def _next(self) -> None:
        """Next: in automatic it is a skip; waiting, it lets the next song in right now."""
        b = self._block()
        if not self.on_air:
            return
        if self._mode(b) != "auto":
            self._go = True
            self.stop_after = False
        if not self.waiting:
            self._skip()
            return
        self.waiting = False
        f = self.engine.m + int(0.15 * self.engine.fs)
        if b.ic > 0:
            hdr = b.songs[b.ic - 1]
            hdr.advance = hdr.full = max(0.05, (f - hdr.f_start) / float(self.engine.fs))
            hdr.trim = 0.0
        else:
            b.f_base = f
        self._refit()
        if b.ic >= len(b.songs):
            self._notice(tr("There is no time for another song before what comes next"))

    def _hold(self) -> None:
        b = self._block()
        if not self.on_air or self._mode(b) != "assist":
            return
        if self.waiting:
            self._next()
        else:
            self.stop_after = not self.stop_after
            self._go = False

    # ============================================================ the rundown, edited by hand

    def _resolve(self) -> None:
        """The tracks of what was put by hand: a file nobody had analyzed takes a second or two."""
        for q in list(self.requests):
            if q.track is None or q.track.error:
                q.track = self.bib.track(q.path, urgent=True)
                if q.track is not None and (q.track.error or q.track.length <= 0.2):
                    self._notice(tr("Cannot play %s") % q.track.name())
                    self.requests.remove(q)
        self._unknown = sum(1 for q in self.requests if q.track is None)

    def _to_come(self) -> list:
        """The songs that can still be changed, in order."""
        plans, ib = (self.plans, self.ib) if self.on_air else (self.preview_text, 0)
        return [c for ip, plan in enumerate(plans) for b in plan.blocks[(ib if ip == 0 else 0):] if isinstance(b, Segment)
                for c in b.songs[b.ic:] if c.state in (PLAN, PREP)]

    def _fix(self, songs: list, n: int) -> None:
        """Nail down the order of the first n songs to come; whatever else was put by hand goes after them."""
        before = [c.request or Request(c.track.path, False) for c in songs[:n]]
        for q, c in zip(before, songs):
            q.track = c.track
        self.requests = before + [q for q in self.requests if q not in before]

    def _changed_by_hand(self) -> None:
        if self.on_air and self.plans:
            self._refit()
        self._t_preview = self._t_snapshot = 0.0

    def _about_to_cross(self) -> bool:
        """The next song is so close that there is no time to open another one in its place."""
        b = self._block() if self.on_air else None
        if self.waiting or not isinstance(b, Segment) or b.ic == 0 or b.ic >= len(b.songs):
            return False
        return b.songs[b.ic].t_start - self.engine.now() < self.ADVANCE + 2.0

    def _request(self, path: str, where: str = "next", before: str = "") -> None:
        songs = self._to_come()
        q = Request(path)
        self.requests = [x for x in self.requests if x.path != path]
        songs = [c for c in songs if c.track.path != path]
        if where == "before":
            i = next((i for i, c in enumerate(songs) if c.track.path == before), len(songs))
        elif where == "queue":
            i = -1
        else:
            i = 0
        if i == 0 and songs and self._about_to_cross():
            i = 1
        if i < 0:
            self.requests.append(q)
        else:
            self._fix(songs, i)
            self.requests.insert(i, q)
        self.vetoed.pop(path, None)
        self._changed_by_hand()
        if q.track is None and q in self.requests:
            self._resolve()

    def _move(self, path: str, step: int = 0, before=None) -> None:
        songs = self._to_come()
        i = next((i for i, c in enumerate(songs) if c.track.path == path), None)
        if i is None or (i <= 1 and self._about_to_cross() and (i == 0 or step < 0 or before == songs[0].track.path)):
            return
        c = songs.pop(i)
        if before is None:
            j = max(0, min(len(songs), i + step))
        else:
            j = next((k for k, x in enumerate(songs) if x.track.path == before), len(songs))
        songs.insert(j, c)
        self._fix(songs, max(i, j) + 1)
        self._changed_by_hand()

    def _remove(self, path: str) -> None:
        songs = self._to_come()
        c = next((c for c in songs if c.track.path == path), None)
        if c is None or (c is songs[0] and self._about_to_cross()):
            self.requests = [q for q in self.requests if q.path != path or (c is not None and q is c.request)]
            return
        if c.request is None or not c.request.asked:
            self.vetoed[path] = time.monotonic() + 3600.0      # not in the next hour, then
        self.requests = [q for q in self.requests if q.path != path]
        self._changed_by_hand()

    # ============================================================ plans

    def _block(self):
        """The rundown block the cursor is at (None if there is no more plan yet)."""
        while self.plans:
            p = self.plans[0]
            if self.ib < len(p.blocks):
                return p.blocks[self.ib]
            if len(self.plans) < 2:
                return None
            self.plans.pop(0)                            # change of hour
            self.ib = 0
        return None

    def _next_block(self):
        if not self.plans:
            return None
        p = self.plans[0]
        if self.ib + 1 < len(p.blocks):
            return p.blocks[self.ib + 1]
        if len(self.plans) > 1 and self.plans[1].blocks:
            return self.plans[1].blocks[0]
        return None

    def _ensure_plans(self) -> None:
        now = self.engine.now()
        if not self.plans:
            self.plans = [self.plan.plan_hour(top_of_hour(now), begin=now + 0.25,
                                              fill=False)]
            self.ib = 0
            self._refit()
            self._notices_plan(self.plans[0])
        if len(self.plans) < 2 and now >= self.plans[-1].h1 - 300.0:
            self._plan_next()
        if now - self._t_redo > 3.0 and any(p.incomplete for p in self.plans):
            # something was not analyzed when it was planned: try again
            self._t_redo = now
            if self.plans[0].incomplete:
                self._replan()
            elif len(self.plans) > 1:
                self._plan_next()

    def _plan_next(self) -> None:
        current = self.plans[0]
        for old_one in self.plans[1:]:
            self._release_plan(old_one)
        pass_ = self._pass_anchors([current])
        pass_.program = current.program
        new = self.plan.plan_hour(current.h1, pass_=pass_, fill=False)
        self.plans[1:] = [new]
        # the last segment of this hour ends where the next one starts
        if current.blocks and new.blocks and isinstance(current.blocks[-1], Segment):
            last, first = current.blocks[-1], new.blocks[0]
            kind = "crossing" if isinstance(first, CrossingAnchor) else "fade"
            if abs(last.end - first.t) > 1e-3 or last.end_kind != kind:
                last.end, last.end_kind = first.t, kind
                self._refit()
                self._notices_plan(new)
                return
        self._refit(only_next=True)
        self._notices_plan(new)

    def _notices_plan(self, plan) -> None:
        for a in plan.notices:
            self._notice(a)

    @staticmethod
    def _pass_anchors(plans, states=(PLAN, PREP, PROG)) -> PlanPass:
        """
        Pass to plan the anchors of an hour. Music in `plans` that has not played
        yet is still in its queue: without counting it, the filler of a new block
        would repeat that of another one still to come. Same with the jingles.
        """
        pass_ = PlanPass()
        for plan in plans:
            for b in plan.blocks:
                for it in (b.songs if isinstance(b, Segment) else b.pieces):
                    if it.kind in ("song", "filler") and it.state in states:
                        pass_.planned.append(it.track.path)
                    elif it.kind in ("jingle", "ad_jingle") and it.state in states:
                        pass_.taken.append(it.track.path)
                    j = getattr(it, "jingle", None)       # the one in the outgoing crossing of a song
                    if j is not None and j.state in states:
                        pass_.taken.append(j.track.path)
        return pass_

    def _set_hour(self, b: Segment) -> None:
        """Turn the starting point of a segment, which is kept in frames, into clock time."""
        if b.ic > 0:
            hdr = b.songs[b.ic - 1]
            hdr.t_start = self.engine.wall_at(hdr.f_start)
        elif b.f_base is not None:
            b.start = self.engine.wall_at(b.f_base)
        elif b.immediate:
            b.start = self.engine.now() + 0.3

    def _refit(self, only_next: bool = False) -> None:
        """
        Choose songs again for everything not yet handed to the engine, from here
        on and in order, so that nothing is repeated.
        """
        pass_ = self._pass_()
        pass_.longest = max([b.end - b.start for plan in self.plans for b in plan.blocks if isinstance(b, Segment)] or [0.0])
        # what has already played is discounted from its rotation; what is in the rundown but has
        # not played is not: it is noted here so that it is not chosen again
        for plan in self.plans:
            for b in plan.blocks:
                if not isinstance(b, Segment):
                    for it in b.pieces:
                        if it.state not in (PLAN, PREP, PROG):
                            continue
                        if it.kind in ("jingle", "ad_jingle"):
                            pass_.taken.append(it.track.path)
                        elif it.kind == "filler":
                            pass_.planned.append(it.track.path)  # in case it comes from the songs folder
        for ip, plan in enumerate(self.plans):
            for b in plan.blocks[(self.ib if ip == 0 else 0):]:
                if not isinstance(b, Segment):
                    continue
                for c in b.songs[:max(0, b.ic - 1)]:
                    if c.jingle is not None and c.jingle.state == PROG:
                        # the one in the crossing just handed to the engine, which has not started
                        # yet
                        pass_.taken.append(c.jingle.track.path)
                        pass_.last_jingle = c.jingle.track.path
                if only_next and ip == 0:            # this hour stays as it is
                    rules = self.plan._rules(pass_)
                    for c in b.songs:
                        if rules is not None:
                            rules.note(c.track, c.t_start)
                        pass_.seen.append(c.track.path)
                        if c.state in (PLAN, PREP, PROG):
                            pass_.planned.append(c.track.path)
                        if c.request is not None and c.state in (PLAN, PREP):
                            pass_.n_req += 1
                    for c in b.songs[max(0, b.ic - 1):-1]:    # the crossings it has left
                        if c.jingle is not None:
                            pass_.taken.append(c.jingle.track.path)
                            pass_.jingle_count, pass_.last_jingle = 0, c.jingle.track.path
                            pass_.talk_count = 0 if c.jingle.talk else pass_.talk_count + 1
                            if c.jingle.flot:
                                pass_.flot.add(c.jingle.flot)
                        else:
                            pass_.jingle_count += 1
                            pass_.talk_count += 1
                    continue
                for c in b.songs[:b.ic]:
                    pass_.seen.append(c.track.path)
                    if c.state in (PLAN, PREP, PROG):
                        pass_.planned.append(c.track.path)
                self._set_hour(b)
                self.plan.choose(b, pass_)
                self._fit(b, fill_in=False)
                b.retry = self.engine.now()

    def _fit(self, b: Segment, fill_in: bool = True) -> None:
        """The refit: spreads what is left over among the remaining songs of the segment."""
        self._set_hour(b)
        cap = None
        if b.ic > 0:
            hdr = b.songs[b.ic - 1]
            cap = max(0.0, hdr.t_start + hdr.advance - (self.engine.now() + 0.3))
        self.plan.fit(b, cap)
        while self.plan.last_is_surplus(b):
            self.plan.fit(b, cap)
        self.plan.schedule(b)
        if fill_in and b.mismatch < -TOL_MISSING:
            now = self.engine.now()
            if now - b.retry > 2.0:                 # music is missing: get more
                b.retry = now
                self._refit()

    def _release_item(self, it) -> None:
        if it is not None and it.decoder is not None and it.state in (PLAN, PREP):
            it.decoder.close()
            it.decoder = None
            it.state = PLAN

    def _release_plan(self, plan) -> None:
        """Close the decoders of whatever was prepared and is no longer going to play."""
        for b in plan.blocks:
            if isinstance(b, Segment):
                for c in b.songs:
                    self._release_item(c)
                    self._release_item(c.jingle)
            else:
                for it in b.pieces:
                    self._release_item(it)

    def _release_rest(self, b: Segment) -> None:
        """
        The anchor is here: whatever was not handed over from this segment does not come in any
        more.
        """
        for c in b.songs[b.ic:]:
            self._release_item(c)
            self._release_item(c.jingle)
        del b.songs[b.ic:]
        if b.ic > 0:
            hdr = b.songs[b.ic - 1]
            self._release_item(hdr.jingle)
            hdr.jingle = None
            hdr.extra = 0.0

    def _let_go_program(self) -> None:
        """
        The configuration has changed in the middle of a .gpa, whose piece may last for hours: it is cut two
        seconds from now and goes on from that very sample, as another piece. Nothing is heard, and from there
        on the hour is planned with what has changed.
        """
        it, fs = self.current, self.engine.fs
        if it is None or it.program is None or it.state != AIR or it.voice is None or self._f_program is None:
            return
        b = self._block()
        if isinstance(b, Segment) and b.ic > 0:
            return
        f = self.engine.m + int(self.ADVANCE * fs)
        if self._f_program - f < 5 * fs:
            return                                        # it is about to end anyway
        self.engine.order("fade", it.voice.id, f - 1, 1, 1.0)
        it.going_out = True
        pos = it.track.cue_in + (f - it.f_start) / float(fs)
        self.rotation.e["#program"] = {"start": it.program["start"], "path": it.track.path, "pos": pos,
                                       "t": self.engine.wall_at(f)}
        self._f_program = self.f_busy = f
        if isinstance(b, Segment):
            b.f_base = f

    def _replan(self) -> None:
        """
        Redo the rundown from now on (the configuration changed, or the clock
        jumped). What is already in the engine runs its course.
        """
        b = self._block()
        hdr = None
        base = None
        if isinstance(b, Segment):
            if b.ic > 0:
                hdr = b.songs[b.ic - 1]
            elif b.f_base is not None:
                base = b.f_base                           # an anchor is playing: it is respected
        begin = self.engine.now() + 0.25
        if base is None and hdr is None and self.f_busy > self.engine.m:
            base = self.f_busy                         # an anchor is playing and another one follows: it is respected too
        if base is not None:
            begin = max(begin, self.engine.wall_at(base))
        pass_ = self._pass_anchors(self.plans, (PROG,))    # of the old plan, only what is already in the engine will play
        for plan in self.plans:
            self._release_plan(plan)
        plan = self.plan.plan_hour(top_of_hour(begin), begin=begin, pass_=pass_, fill=False)
        if plan.blocks and isinstance(plan.blocks[0], Segment):
            t = plan.blocks[0]
            if hdr is not None:
                t.songs = [hdr]
                t.ic = 1
                t.f_base = hdr.f_start
                t.immediate = False
            elif base is not None:
                t.f_base = base
                t.immediate = False
        self.plans = [plan]
        self.ib = 0
        self._refit()
        self._notices_plan(plan)

    # ============================================================ handing over to the engine

    def _gain(self, it) -> float:
        mz = self.cfg.mix
        db = it.track.gain_db(mz.target_lufs) if mz.normalize else 0.0
        if it.kind in ("song", "filler"):
            db += mz.songs_gain
        elif it.kind in ("jingle", "ad_jingle"):
            db += mz.jingles_gain
        elif it.kind == "spot":
            db += mz.spots_gain
        else:
            db += mz.signals_gain
        return 10.0 ** (db / 20.0)

    def _prepare_item(self, it) -> None:
        if it.decoder is not None:
            return
        p = it.track
        if it.kind == "network":                          # the network's live feed: see LiveSource
            it.decoder = LiveSource(self.ffmpeg, p.path, p.length, self.engine.fs)
        else:
            it.decoder = FFmpegSource(self.ffmpeg, p.path, p.cue_in, p.cue_out, self.engine.fs, self.soxr)
        it.decoder.prepare()
        if it.state == PLAN:
            it.state = PREP

    def _launch(self, it, frame: int, music: bool = False) -> None:
        self._prepare_item(it)
        fs = self.engine.fs
        v = Voice(it.decoder, frame, self._gain(it))
        it.voice = v
        it.f_start = frame
        it.t_start = self.engine.wall_at(frame)
        it.state = PROG
        self.items[v.id] = it
        if getattr(it, "request", None) in self.requests:
            self.requests.remove(it.request)
        self.engine.order("voice", v)
        if it.plays is not None:                          # a piece that is cut: fade at the end
            n = max(1, int(round(it.fade * fs)))
            self.engine.order("fade", v.id, frame + int(round(it.plays * fs)) - n, n, 1.5)
        if music:
            self.playing.append(it)

    def _fade_output(self, c, f_out: int) -> None:
        """Fade the outgoing song from its crossing point."""
        if c.voice is None or getattr(c, "going_out", False):
            return
        mz = self.cfg.mix
        fs = self.engine.fs
        p = c.track
        remaining = p.length - (f_out - c.f_start) / float(fs)   # audio it has left when it reaches the crossing
        if remaining <= 0.02:
            return
        queue = max(0.0, p.length - self.plan.advance(p)) if c.kind == "song" else remaining
        if remaining <= queue + 0.05:
            dur, exp = remaining, 1.0                         # natural ending: just go along with it
        else:
            dur, exp = min(remaining, max(mz.crossfade, queue)), 2.0
        c.going_out = True
        self.engine.order("fade", c.voice.id, f_out, int(dur * fs), exp)

    def _fade_out(self, frame: int) -> None:
        """Before an anchor: whatever plays goes down and reaches silence exactly at `frame`."""
        fs = self.engine.fs
        fade = max(0.05, self.cfg.signals.fade)
        for it in self.playing:
            if it.voice is None:
                continue
            natural_end = it.f_start + int(round(it.track.length * fs))
            if natural_end <= frame:
                continue                                # it ends by itself before
            cutoff = (natural_end - frame) / float(fs)  # what is taken from it
            dur = min(fade, max(0.03, 4.0 * cutoff))    # if it is a tiny bit, so is the fade
            n = int(dur * fs)
            self.engine.order("fade", it.voice.id, frame - n, n, 1.6)
            it.going_out = True
            if isinstance(it, Song) and cutoff > 0.3:
                it.remark = tr("cut %.1f s early") % cutoff

    def _av_anchor(self, b: Segment) -> int:
        fs = self.engine.fs
        if b.end_kind == "fade":
            return int((max(0.0, self.cfg.signals.fade) + self.MARGIN_ANCHOR) * fs)
        return int(self.ADVANCE * fs)

    def _base_next(self, frame: int) -> None:
        """Music comes back at `frame`: the next segment is told so."""
        sig = self._next_block()
        if isinstance(sig, Segment):
            sig.f_base = frame
            sig.start = self.engine.wall_at(frame)
            sig.immediate = False

    def _schedule_event(self) -> None:
        for _ in range(200):
            b = self._block()
            if b is None:
                return
            if isinstance(b, Segment):
                continues = self._schedule_segment(b)
            elif isinstance(b, CrossingAnchor):
                continues = self._schedule_crossing(b)
            elif isinstance(b, BlockAnchor):
                continues = self._schedule_block(b)
            else:
                continues = self._schedule_audio(b)
            if not continues:
                return

    def _schedule_segment(self, b: Segment) -> bool:
        engine = self.engine
        fs = engine.fs
        m = engine.m
        av = int(self.ADVANCE * fs)
        if engine.frame_at(b.end) - m <= self._av_anchor(b):
            self._release_rest(b)                         # the anchor is here: it silences whatever is playing
            self.waiting = False
            self.ib += 1
            return True

        if self._mode(b) == "auto":
            self.stop_after = self._go = False
        if not self._holds(b):
            self.waiting = False
        elif b.ic > 0 or not b.immediate:                 # on going on air, the first one plays without waiting
            if not self.waiting:
                if b.ic > 0:
                    hdr = b.songs[b.ic - 1]
                    f = hdr.f_start + int(round(hdr.advance * fs))
                    self._fit(b)
                else:
                    f = b.f_base if b.f_base is not None else engine.frame_at(b.start)
                if f - m > av:
                    return False
                self._t_wait = time.monotonic()
            return self._wait(b)

        if b.ic == 0:                                     # --- the first one of the segment
            if not b.songs:
                now = engine.now()
                if now - b.retry > 1.0:
                    b.retry = now
                    self._refit()
                    if not b.songs and b.end - now > TOL_MISSING:
                        fr = b.slot
                        if self.bib.pending(fr.songs) or self.bib.pending_count():
                            self._notice(tr("Analysing the library: the music will start shortly"))
                        else:
                            self._notice(tr("There are no songs to play in “%s”: check its folder or"
                                            " playlist")
                                         % config_module.slot_name(fr.name))
                if not b.songs:
                    return False
            c = b.songs[0]
            self._prepare_item(c)
            if c.decoder.error:
                self._source_broken(c)
                return True
            in_bulk = b.f_base is None and b.immediate
            if b.f_base is not None:
                frame = b.f_base
            elif b.immediate:
                if not c.decoder.entries() and not engine.simulated:
                    return False                          # no audio decoded yet
                frame = m + int(0.2 * fs)
            else:
                frame = engine.frame_at(b.start)
            if frame - m > av:
                return False
            frame = max(frame, m + 64)
            self._launch(c, frame, music=True)
            self._go = False
            b.f_base = frame
            b.ic = 1
            if in_bulk:
                self._refit()                        # now that it is known when it really started
            else:
                self._fit(b)
            return True

        hdr = b.songs[b.ic - 1]
        self._fit(b)
        if b.ic >= len(b.songs):
            return False                                  # it is the last one: wait for the anchor
        f_out = hdr.f_start + int(round((hdr.advance - hdr.trim) * fs))
        if f_out - m > av:
            return False
        sig = b.songs[b.ic]
        self._prepare_item(sig)
        if sig.decoder.error:
            self._source_broken(sig)
            return True
        self._transition(b, hdr, sig, max(f_out, m + 64))
        self._go = False
        b.ic += 1
        self._fit(b)
        return True

    def _transition(self, b: Segment, hdr: Song, sig: Song, f_out: int) -> None:
        """
        The crossing: `head` goes out, `following` comes in, with the jingle on top if there is one.
        """
        mz = self.cfg.mix
        fs = self.engine.fs
        if hdr.skip:
            hdr.going_out = True                           # the skip already faded it
        else:
            self._fade_output(hdr, f_out)
        j = hdr.jingle
        if j is not None:
            self._prepare_item(j)
            if j.decoder.error:
                self._notice(tr("Cannot play the jingle %s") % j.track.name())
                self.vetoed[j.track.path] = time.monotonic() + 600.0
                j = None
        f_sig = f_out
        if j is not None:
            self._launch(j, f_out, music=True)
            if j.flot:
                self._record_floating(j.flot)
            f_sig = f_out + int(round(hdr.extra * fs))
            self.jingle_count = 0
            self.talk_count = 0 if j.talk else self.talk_count + 1
        else:
            self.jingle_count += 1
            self.talk_count += 1
        self._launch(sig, f_sig, music=True)
        if j is not None and (j.mode or b.slot.jingles_mode) != "between" and mz.jingle_ducking_db > 0.05:
            # the song comes in under the jingle and rises when it ends
            f_end = f_out + int(round(j.track.length * fs))
            ramp = int(0.7 * fs)
            if f_end - f_sig > ramp:
                level = 10.0 ** (-mz.jingle_ducking_db / 20.0)
                self.engine.order("duck", sig.voice.id, f_sig, f_sig + 1, f_end - ramp, f_end, level)

    def _schedule_crossing(self, a: CrossingAnchor) -> bool:
        """
        Top of the hour with no signal: the one playing crosses with the first of the new hour.
        """
        engine = self.engine
        frame = engine.frame_at(a.t)
        if frame - engine.m > int(self.ADVANCE * engine.fs):
            return False
        frame = max(frame, engine.m + 64)
        sig = self._next_block()
        if self._holds(sig) and sig.ic == 0:              # nothing comes in by itself: the one playing goes on into the new hour
            song = next((it for it in reversed(self.playing) if isinstance(it, Song) and it.state == AIR), None)
            if song is not None:
                sig.songs.insert(0, song)
                sig.ic, sig.f_base, sig.immediate = 1, song.f_start, False
                self.ib += 1
                self._refit()
                return True
        for it in self.playing:
            if isinstance(it, Song):
                self._fade_output(it, frame)
        self._base_next(frame)
        self.ib += 1
        return True

    def _schedule_audio(self, a: AudioAnchor) -> bool:
        """Time signal or event: the music fades and the audio starts on its exact frame."""
        engine = self.engine
        fs = engine.fs
        frame = engine.frame_at(a.t)
        before = int((max(0.0, self.cfg.signals.fade) + self.MARGIN_ANCHOR) * fs)
        if frame - engine.m > before:
            return False
        continues = bool(a.pieces) and a.pieces[0].continues
        if continues and self._f_program is not None and abs(frame - self._f_program) < fs // 2:
            frame = self._f_program                      # the program goes on: to the sample, with no seam
        late = (engine.m - frame) / float(fs)
        frame = max(frame, engine.m + 64)
        self._fade_out(frame)
        if late > (0.3 if a.category == "time_signal" else 30.0):
            # a time signal off its time is worse than none (it happens when going on air just when
            # it should already be playing)
            self._notice(tr("%s skipped: it was %.1f s late") % (a.name or tr("Signal"), late))
            for it in a.pieces:
                self._release_item(it)
            self._base_next(frame)
            self.ib += 1
            return True
        for it in a.pieces:
            self._launch(it, frame + int(round(it.offset * fs)))
        end = frame + int(round(a.dur * fs))
        if continues:
            end = frame + a.pieces[0].decoder.total
            self._f_program = end
        self._base_next(end)
        self.f_busy = end
        self.ib += 1
        return True

    def _schedule_block(self, a: BlockAnchor) -> bool:
        """A whole ad / break block: silences, jingle, content and CUEs."""
        engine = self.engine
        fs = engine.fs
        frame = engine.frame_at(a.t)                       # the opening silence starts here
        before = int((max(0.0, self.cfg.signals.fade) + self.MARGIN_ANCHOR) * fs)
        if frame - engine.m > before:
            return False
        frame = max(frame, engine.m + 64)
        a.t = engine.wall_at(frame)
        self._fade_out(frame)
        for it in a.pieces:
            self._prepare_item(it)
            if it.decoder.error:
                self._notice(tr("Cannot play %s") % it.track.name())
                it.state = ERROR
                continue
            self._launch(it, frame + int(round(it.offset * fs)))
        self.f_busy = frame + int(round(a.dur * fs))
        self._base_next(self.f_busy)
        self.history.append(a)
        for p in a.outside:                                 # from the imported log, and it did not fit: put it on record
            self.broadcast_log.write(a.t, "spot_not_aired", p.title or p.name(), p.artist, 0.0, "no cabe", p.path)
        if a.cfg.cue:
            fs_ = float(fs)
            self._cues(frame + int(round(a.o_cue1 * fs_)), frame + int(round(a.o_cue2 * fs_)), a.name,
                       float(a.n), float(a.cfg.silence_after))
        self.ib += 1
        return True

    def _cues(self, f1: int, f2: int, name: str, content: float, silence: float) -> None:
        """The break and rejoin CUEs of a block (or of a program that carries them): frames f1 and f2."""
        engine = self.engine
        fs = engine.fs
        if self.network is not None:
            self.network.announce("ads", f1, f2, name)
        if not self.cfg.cue.active:
            return
        lead = self.cfg.cue.lead_ms / 1000.0
        t1, t2 = engine.wall_at(f1), engine.wall_at(f2)
        common = dict(station=self.cfg.station, block=name, duration=float(t2 - t1),
                      content=content, silence=silence)
        d1 = cue_module.variables(config_module.CUE_BREAK, t1, **common)
        d2 = cue_module.variables(config_module.CUE_ENDBREAK, t2, **common)
        if self.cues is not None:
            self.cues.schedule_event(t1 - lead, "beginning", d1)
            self.cues.schedule_event(t2 - lead, "rejoin", d2)
        for d in self.cfg.cue.targets:                   # DTMF tones go inside the audio
            if d.active and d.kind == "dtmf":
                for f, template, data in ((f1, d.beginning, d1), (f2, d.rejoin, d2)):
                    tones = cue_module.dtmf_tones(cue_module.compose(template, data), fs)
                    if len(tones):
                        # SYSTEM: an aux list that mutes the main broadcast does not swallow them
                        self.engine.order("voice", Voice(MemorySource(tones),
                                                         f - int(round(lead * fs)), group=SYSTEM))

    # ============================================================ what goes on happening

    def _events(self) -> None:
        ev = self.engine.events
        while True:
            try:
                kind, vid, f = ev.popleft()
            except IndexError:
                return
            it = self.items.get(vid)
            if it is None:
                continue
            if kind == "beginning":
                if abs(f - it.f_start) > 480:               # it started late: its chain moves with it
                    it.f_start = f
                it.t_start = self.engine.wall_at(f)
                it.state = AIR
                self._on_air_now(it)
            else:
                del self.items[vid]
                self._finished(it, f)

    def _on_air_now(self, it) -> None:
        p = it.track
        if it.source:
            self.rotation.consume(it.source, it.order, p.path)
        if it.kind in ("song", "filler"):             # filler can come from the songs folder
            self.played.append(p.path)
            if it.kind == "song":
                self._record_play(it)
        self.history.append(it)
        if it.kind in MAINS:
            self.current = it
        else:
            self.current_jingle = it
            self.last_jingle = p.path
        remark = it.remark
        if it.kind == "spot" and it.plays is not None and it.plays < p.length - 0.05:
            remark = CUT                                # always the same in the log: the certificate reads it
        self.broadcast_log.write(it.t_start, it.kind, p.title or p.name(), p.artist,
                                 it.dur, remark, p.path)
        if is_program(p.path):
            self._prog = {"it": it, "elements": elements_of(p.path), "i": None, "cues": cues_of(p.path), "sent": set()}
            if it.program is not None:
                self.rotation.e["#program"] = {"start": it.program["start"], "path": p.path, "pos": p.cue_in, "t": it.t_start}
                self.rotation._dirty = True
        if self.title is not None:
            self.title.announce(it.kind, p.title or p.name(), p.artist, self.cfg.station)

    def _finished(self, it, f: int) -> None:
        never = it.state != AIR
        it.state = ERROR if never else END
        if it.decoder is not None:
            it.decoder.close()
        if it in self.playing:
            self.playing.remove(it)
        if it is self.current_jingle:
            self.current_jingle = None
        if it.kind == "spot" and not never:
            played = (f - it.f_start) / float(self.engine.fs)
            due = it.plays if it.plays is not None else it.track.length
            if played < due - 0.5:                      # the broadcast was stopped, or the file was damaged
                self.broadcast_log.write(self.engine.wall_at(f), "spot_interrupted", it.track.title or it.track.name(),
                                         it.track.artist, played, "interrupted", it.track.path)
        if never and self.on_air:
            self._notice(tr("Could not play %s") % it.track.name())
            self.vetoed[it.track.path] = time.monotonic() + 600.0
        b = self._block() if self.on_air else None
        if isinstance(b, Segment) and b.ic > 0 and b.songs[b.ic - 1] is it and not self.waiting:
            fs = self.engine.fs
            expected = it.f_start + int(round((it.advance - it.trim) * fs))
            if expected - f > fs:
                # it ended before its analysis said (file changed or damaged): the next one comes in
                # now
                played = max(0.05, (f - it.f_start) / float(fs))
                it.advance = it.full = played
                it.trim = 0.0
                self._refit()

    def _source_broken(self, it) -> None:
        """An item of the rundown that cannot be decoded: out, and choose another."""
        self._notice(tr("Cannot play %s") % it.track.name())
        self.vetoed[it.track.path] = time.monotonic() + 600.0
        self._release_item(it)
        it.state = ERROR
        for plan in self.plans:
            for b in plan.blocks:
                if isinstance(b, Segment):
                    if it in b.songs[b.ic:]:
                        b.songs.remove(it)
                    for c in b.songs:
                        if c.jingle is it:
                            c.jingle = None
                            c.extra = 0.0
        self._refit()

    def _skip(self) -> None:
        """Manual skip: the song playing fades now and the next one comes in."""
        b = self._block()
        if not self.on_air or not isinstance(b, Segment) or b.ic == 0:
            return
        hdr = b.songs[b.ic - 1]
        if hdr.state != AIR or hdr.skip:
            return
        fs = self.engine.fs
        frame = self.engine.m + int(0.3 * fs)
        played = (frame - hdr.f_start) / float(fs)
        if hdr.advance - hdr.trim - played < self.ADVANCE + 0.5:
            return                                        # it was already going out
        self._release_item(hdr.jingle)
        hdr.jingle = None
        hdr.extra = 0.0
        hdr.advance = hdr.full = max(0.05, played)
        hdr.trim = 0.0
        hdr.skip = True
        hdr.dur = played
        self.engine.order("fade", hdr.voice.id, frame,
                          int(max(0.1, self.cfg.mix.skip_fade) * fs), 1.5)
        self._refit()

    def _follow_program(self) -> None:
        """While a pre-recorded program plays, its contents go out to the title and the log."""
        g = self._prog
        if g is None:
            return
        it = g["it"]
        if it.state != AIR:
            self._prog = None
            return
        pos = it.track.cue_in + self.engine.now() - it.t_start
        for i, q in enumerate(g["cues"]):                 # the breaks it carries: a few seconds ahead
            t = q["t"]
            if i in g["sent"] or not max(pos - 1.0, it.track.cue_in) <= t < min(pos + 5.0, it.track.cue_out):
                continue
            g["sent"].add(i)
            f = it.f_start + int(round((t - it.track.cue_in) * self.engine.fs))
            self._cues(f, f + int(round(q["dur"] * self.engine.fs)), q.get("name") or it.track.name(), q["dur"], 0.0)
        el = g["elements"]
        if g["i"] is None:                                # whatever had already started counts as the last one
            g["i"] = max(0, sum(1 for e in el if e["t"] <= it.track.cue_in + 0.2) - 1)
        while g["i"] < len(el) and el[g["i"]]["t"] <= pos:
            e = el[g["i"]]
            g["i"] += 1
            if e["kind"] in ("program", "silence"):
                continue
            # within a pre-recorded program, a spot is still an aired spot
            self.broadcast_log.write(it.t_start + max(0.0, e["t"] - it.track.cue_in), e["kind"], e["title"], e["artist"],
                                     e["dur"], "en " + (it.track.title or it.track.name()), e.get("path", ""))
            if self.title is not None:
                self.title.announce(e["kind"], e["title"], e["artist"], self.cfg.station)

    def _watch_floating(self) -> None:
        """An event with a margin that found nowhere to go: let it be known."""
        now = self.engine.now()
        placed = {c.jingle.flot for plan in self.plans for b in plan.blocks if isinstance(b, Segment)
                  for c in b.songs if c.jingle is not None and c.jingle.flot}
        for e in self.cfg.events:
            if not (e.active and e.valid() and e.floating()):
                continue
            m = max(60.0, e.margin * 60.0)
            h = top_of_hour(now - m - 600.0)
            while h <= now:
                t = h + e.offset()
                key = "%s|%s|%d" % (e.name, e.source, int(t))
                d = datetime.fromtimestamp(h + 1)
                if (self._start_broadcast <= t and m < now - t < m + 600.0 and e.covers(d.weekday(), d.hour)
                        and self.cfg.slot_at(d).events and key not in placed and not self.floating_done(key)):
                    self._record_floating(key)
                    self._notice(tr("\"%s\" did not play: there was no song change to put it in") % e.name)
                    self.broadcast_log.write(now, "system", e.name, remark="evento no emitido")
                h += 3600.0

    def _watch(self) -> None:
        if time.monotonic() - self._t_flot > 5.0:
            self._t_flot = time.monotonic()
            self._watch_floating()
        engine = self.engine
        if engine.simulated:
            return
        if engine.skips != self._skips:                  # the clock jumped
            self._skips = engine.skips
            self._notice(tr("The clock has jumped: rebuilding the schedule"))
            self._replan()
        if engine.is_open() and not engine.alive():
            now = time.monotonic()
            if now - self._t_reopen > 6.0 and self.reopen is not None:
                self._t_reopen = now
                self._notice(tr("The audio output is not responding: trying to reopen it"))
                try:
                    self.reopen()
                except Exception as e:
                    self._notice(tr("Could not reopen the output: %s") % e)

    # ============================================================ preparing

    def _upcoming(self):
        """The upcoming items, in order, with their expected time."""
        for ip, plan in enumerate(self.plans):
            for b in plan.blocks[(self.ib if ip == 0 else 0):]:
                if isinstance(b, Segment):
                    if b.ic > 0:
                        hdr = b.songs[b.ic - 1]
                        if hdr.jingle is not None:
                            yield hdr.jingle, hdr.t_start + hdr.dur
                    for c in b.songs[b.ic:]:
                        yield c, c.t_start
                        if c.jingle is not None:
                            yield c.jingle, c.t_start + c.dur
                else:
                    for it in b.pieces:
                        yield it, b.t + it.offset

    def _prepare(self) -> None:
        """Start the decoders of whatever is about to play, in good time."""
        now = self.engine.now()
        n = 0
        for it, t in self._upcoming():
            if t - now > self.PREPARE and n >= 3:
                break
            n += 1
            if it.state == PLAN and it.decoder is None:
                self._prepare_item(it)
            elif (it.state == PREP and it.decoder is not None and it.decoder.error
                  and it.kind in ("song", "jingle")):
                self._source_broken(it)
                return
            if n >= 14:
                break

    # ============================================================ snapshot for the interface

    @staticmethod
    def _row(it) -> dict:
        p = it.track
        remark = it.remark
        if it.talk:
            remark = tr("talk bed")
        if isinstance(it, Song):
            if it.request is not None and it.request.asked:
                remark = (remark + " · " if remark else "") + tr("request")
            if it.skip:
                remark = tr("skipped")
            elif not remark and it.trim > 0.25:
                remark = (tr("will be cut %.1f s early") if it.last else tr("transition %.1f s early")) % it.trim
            if it.jingle is not None and not it.jingle.flot and not it.jingle.talk:
                remark = (remark + " · " if remark else "") + tr("jingle over the transition")
        return {"t": it.t_start, "kind": it.kind, "title": p.title or p.name(),
                "artist": p.artist, "dur": it.dur, "state": it.state, "remark": remark, "path": p.path}

    @staticmethod
    def _rows_block(a: BlockAnchor, now: float) -> list:
        """What is not audio in a block: silences and CUEs."""
        def row(offset, kind, title, dur=0.0):
            t = a.t + offset
            state = END if t + dur <= now else (AIR if t <= now else PLAN)
            return {"t": t, "kind": kind, "title": title, "artist": "", "dur": dur,
                    "state": state, "remark": a.name}
        rows = []
        if a.o_jingle > 0.01:
            rows.append(row(0.0, "silence", tr("Silence"), a.o_jingle))
        if a.cfg.cue:
            rows.append(row(a.o_cue1, "cue", tr("Break CUE")))
            rows.append(row(a.o_cue2, "cue", tr("Endbreak CUE")))
        if a.o_output - a.o_end > 0.01:
            rows.append(row(a.o_end, "silence", tr("Silence"), a.o_output - a.o_end))
        return rows

    def _take_snapshot(self) -> dict:
        engine = self.engine
        now = engine.now() if self.on_air else time.time()
        snapshot = {"on_air": self.on_air, "now": now, "rundown": [], "current": None,
                    "jingle": None, "anchor": None, "slot": "", "h0": top_of_hour(now),
                    "notices": [{"t": t, "text": x} for t, x in self.notices],
                    "analyzing": self.bib.pending_count(), "dry": engine.dry,
                    "breaks": engine.breaks,
                    "cues": list(self.cues.sent)[-6:] if self.cues is not None else []}
        plans = self.plans if self.on_air else self.preview_text
        ib = self.ib if self.on_air else 0
        h0 = plans[0].h0 if plans else snapshot["h0"]
        snapshot["h0"] = h0
        snapshot["h1"] = h0 + 3600.0
        snapshot["slot"] = config_module.slot_name(plans[0].slot.name) if plans else ""
        rows = []
        if self.on_air:
            for x in self.history:
                if isinstance(x, BlockAnchor):
                    if x.t + x.dur >= h0 - 1.0:
                        rows += self._rows_block(x, now)
                elif x.t_start >= h0 - 30.0 and (x.kind != "jingle" or x.talk):
                    rows.append(self._row(x))
        anchor = None
        for ip, plan in enumerate(plans):
            for b in plan.blocks[(ib if ip == 0 else 0):]:
                if isinstance(b, Segment):
                    for c in b.songs:
                        if c.state in (PLAN, PREP, PROG):
                            rows.append(dict(self._row(c), edit=c.state != PROG))
                        j = c.jingle                      # events with a margin and talk beds, on their own line
                        if j is not None and (j.flot or j.talk) and j.state in (PLAN, PREP, PROG):
                            rows.append(self._row(j))
                    continue
                if anchor is None and not isinstance(b, CrossingAnchor):
                    anchor = {"t": b.t, "category": b.category, "name": getattr(b, "name", "")}
                if isinstance(b, BlockAnchor):
                    rows += self._rows_block(b, now)
                for it in b.pieces:
                    if it.state in (PLAN, PREP, PROG):
                        f = self._row(it)
                        f["t"] = b.t + it.offset
                        rows.append(f)
        rows.sort(key=lambda f: f["t"])
        snapshot["rundown"] = rows
        snapshot["anchor"] = anchor
        b = plans[0].blocks[ib] if plans and ib < len(plans[0].blocks) else None
        snapshot["mode"] = self._mode(b) if isinstance(b, Segment) else ("auto" if self.unattended or not plans else plans[0].slot.mode)
        snapshot["waiting"] = self.waiting
        placed = {id(c.request) for plan in plans for b in plan.blocks if isinstance(b, Segment) for c in b.songs}
        snapshot["requests"] = [q.track.title or q.track.name() if q.track else os.path.basename(q.path)
                                for q in self.requests if q.asked and id(q) not in placed]     # asked for, and with no place yet
        snapshot["stop_after"] = self.stop_after
        if not self.on_air:
            return snapshot
        if self.current is not None:
            a = self._row(self.current)
            a["playing"] = self.current.state == AIR
            if self.waiting and isinstance(self.current, Song) and not self.current.skip:
                a["dur"] = self.current.track.length      # the one in the rundown grows with the wait
            snapshot["current"] = a
        if self.current_jingle is not None and self.current_jingle.state == AIR:
            snapshot["jingle"] = self._row(self.current_jingle)
        return snapshot
