# -*- coding: utf-8 -*-
"""
Planner: the rundown of an hour, fitted to the second.

An hour is made of ANCHORS and SEGMENTS:

    anchor    something that happens at an exact clock time: the time signal, an ad /
              break block, an event at a fixed minute
    segment   the music between two anchors

Each segment has to last exactly what there is between its two anchors, and it is fitted in
two steps:

 1. CHOOSING. Songs come out of the rotation in order, except the last two or three of the
    segment: those are picked, among the next ones in the queue, looking for the combination
    whose sum is closest from above to the gap left. With a normal library the surplus is
    under a second.

 2. TRIMMING. What is left over is spread evenly among the songs of the segment by bringing
    forward their crossing with the next one (with a cap per song). If there is still some
    left, the last one pays: the fade before the anchor cuts it.

Everything here is in seconds and clock times; the playout turns it into frames. Nothing is
random: the same rotation and the same times give the same plan, so planning again does not
shuffle what had already been announced.
"""

import copy
import itertools
import math
from collections import deque
from dataclasses import replace
from datetime import datetime

import numpy as np

from . import logs
from .analysis import Track
from .language import tr

PLAN, PREP, PROG, AIR, END, ERROR = "plan", "prep", "prog", "air", "end", "error"

TOL_MISSING = 3.0  # gap at the end of a segment not worth another song
MIN_BLOCK = 5.0    # a block with fewer seconds left than this does not go out
MIN_CHUNK = 8.0    # a cut spot that would play for less than this does not come in
FADE_SPOT = 1.0    # fade of a cut spot


def top_of_hour(t: float) -> float:
    """Start (epoch) of the local hour t falls in."""
    d = datetime.fromtimestamp(t)
    return float(round(t - (d.minute * 60 + d.second + d.microsecond / 1e6)))


class Item:
    """An item of the rundown and what the playout gets to know about it."""

    def __init__(self, kind: str, track, source: str = "", order: str = ""):
        self.kind = kind              # song | jingle | signal | event | spot | filler | ad_jingle
        self.track = track
        self.source = source          # the folder it comes from, to note it in its rotation
        self.order = order
        self.t_start = 0.0   # expected start time
        self.dur = 0.0       # how long it plays until the next one comes in
        self.f_start = None  # mix frame, once handed to the engine
        self.state = PLAN
        self.decoder = None
        self.voice = None
        self.remark = ""
        self.offset = 0.0       # pieces of an anchor: seconds from its start
        self.plays = None       # if it is cut: how long it plays (None = whole)
        self.fade = 0.0         # final fade when it is cut
        self.mode = ""          # in a crossing: over | between ("" = as the slot says)
        self.flot = None        # floating event: its key (so as not to play it twice)
        self.talk = False       # talk bed: a voice track goes on top
        self.continues = False  # program: it starts where the previous piece ends, with no seam
        self.program = None     # program: {"start": beginning of its slot}


class Song(Item):
    def __init__(self, track, advance: float, source: str = "", order: str = ""):
        super().__init__("song", track, source, order)
        self.advance = advance    # from its start to its natural mix point
        self.full = track.length  # whole, until it stops sounding
        self.trim = 0.0           # seconds its exit is brought forward
        self.jingle = None        # Item of the jingle in its outgoing crossing
        self.extra = 0.0          # time that jingle adds before the next song
        self.last = False
        self.skip = False            # it was skipped by hand
        self.request = None          # Request: somebody put it there by hand


class Request:
    """A song somebody has put in the rundown by hand, or has moved: it goes before whatever is chosen."""

    def __init__(self, path: str, asked: bool = True):
        self.path = path
        self.asked = asked          # asked for (True), or just moved from its place
        self.track = None           # once it is analyzed


class Segment:
    """Music between two anchors."""

    def __init__(self, start: float, end: float, end_kind: str, slot):
        self.start = start
        self.end = end
        self.end_kind = end_kind      # fade (the anchor cuts it) | crossing (it links with the next hour)
        self.slot = slot
        self.songs = []
        self.ic = 0             # how many are already handed to the engine
        self.f_base = None      # frame where the first one starts
        self.immediate = False  # start now (when going on air)
        self.mismatch = 0.0     # >0 left over (it is trimmed), <0 missing (silence at the end)
        self.retry = 0.0
        self.flot = {}                # floating events already placed (while choosing)


class AudioAnchor:
    """Time signal or event: at time t this plays, with the music already faded."""

    def __init__(self, category: str, t: float):
        self.category = category            # signal | event | program
        self.t = t
        self.pieces = []
        self.dur = 0.0                # until the music comes back
        self.name = ""

    def move(self, dt: float) -> None:
        self.t += dt


class CrossingAnchor:
    """
    Top of the hour with no signal: the last song of one hour crosses with the first of the other.
    """

    category = "crossing"
    dur = 0.0
    pieces = ()

    def __init__(self, t: float):
        self.t = t

    def move(self, dt: float) -> None:
        self.t += dt


class BlockAnchor:
    """
    Ad / break block. Everything is in seconds from t (when the opening silence starts and
    the music has to be already gone):

        t ........ opening silence ...... o_jingle ... o_content ......
        ...... content (EXACTLY n seconds) ...... o_end ... silence ...
        ... o_output (closing jingle) ... dur (the music comes back)

    The break CUE goes out at o_cue1 and the rejoin one at o_cue2.
    """

    category = "block"

    def __init__(self, cfg_block, t: float, jingle, outro_jingle, outro_dur: float):
        b = cfg_block
        self.cfg = b
        self.name = b.name
        self.t = t
        self.jingle = jingle                  # Item or None
        self.outro_jingle = outro_jingle
        self.outro_dur = outro_dur
        self.pieces = []
        self.content = []
        self.outside = []                       # spots of the imported log that do not fit
        self.n = float(b.duration)
        self.cut = False
        self._offsets()

    def _offsets(self) -> None:
        b = self.cfg
        j = self.jingle.track.length if self.jingle else 0.0
        self.o_jingle = max(0.0, b.silence_before)
        self.o_content = self.o_jingle + j
        self.o_end = self.o_content + self.n
        self.o_output = self.o_end + max(0.0, b.silence_after)
        self.dur = self.o_output + (self.outro_dur if self.outro_jingle else 0.0)
        self.o_cue1 = max(0.0, b.cue_after)
        self.o_cue2 = self.o_end + max(0.0, b.cue_rejoin_after)

    def fixed(self) -> float:
        """What the block takes up without counting the content."""
        return self.dur - self.n

    def shorten(self, n: float) -> None:
        self.n = n
        self.cut = True
        self._offsets()

    def move(self, dt: float) -> None:
        self.t += dt

    def mount(self, content: list) -> None:
        """Place all the pieces with their offset from t."""
        self.content = content
        self.pieces = []
        if self.jingle:
            self.jingle.offset = self.o_jingle
            self.pieces.append(self.jingle)
        for it in content:
            it.offset += self.o_content
            self.pieces.append(it)
        if self.outro_jingle:
            self.outro_jingle.offset = self.o_output
            self.pieces.append(self.outro_jingle)


class HourPlan:
    def __init__(self, h0: float, slot):
        self.h0 = h0
        self.h1 = h0 + 3600.0
        self.slot = slot
        self.blocks = []
        self.incomplete = False       # something was still to be analyzed: better redo it
        self.notices = []
        self.program = None          # where the program is when the hour ends: (start, path, second)

    def segments(self):
        return [b for b in self.blocks if isinstance(b, Segment)]


_COMB = {}


def _combinations(w: int, k: int) -> np.ndarray:
    c = _COMB.get((w, k))
    if c is None:
        c = np.array(list(itertools.combinations(range(w), k)), dtype=np.int16)
        _COMB[(w, k)] = c
    return c


def distribute(excess: float, caps: list):
    """
    Spread 'excess' seconds evenly without going over anyone's cap. Returns (what each one
    gets, what did not fit).
    """
    n = len(caps)
    rec = [0.0] * n
    free = [i for i in range(n) if caps[i] > 1e-6]
    rest = max(0.0, excess)
    while rest > 1e-9 and free:
        portion = rest / len(free)
        full = [i for i in free if caps[i] - rec[i] <= portion]
        if not full:
            for i in free:
                rec[i] += portion
            return rec, 0.0
        for i in full:
            rest -= caps[i] - rec[i]
            rec[i] = caps[i]
        free = [i for i in free if i not in full]
    return rec, max(0.0, rest)


class PlanPass:
    """
    What gets committed along a planning pass, which can span several segments and two hours.
    It is needed because the rotation only discounts an audio when it PLAYS: what is in the
    rundown but has not gone out is still in the queue and, without this, would be chosen again.
    """

    def __init__(self, seen=(), jingle_count: int = 0, last_jingle: str = ""):
        self.seen = list(seen)            # what was played and what is already planned, in order
        self.planned = []                 # songs and filler in the rundown that have not played yet
        self.taken = []                   # jingles and pieces in the rundown that have not played yet
        self.jingle_count = jingle_count  # crossings since the last jingle
        self.last_jingle = last_jingle
        self.talk_count = 0  # crossings since the last talk bed
        self.flot = set()    # floating events already in the rundown
        self.program = None  # where the previous hour leaves the program
        self.rules = None    # music.Rules, if there are rules or clocks
        self.requests = []   # what was put by hand and has not been handed to the engine, in order
        self.n_req = 0       # how many of them already have their place
        self.longest = 0.0   # the longest segment there is: what does not fit there, fits nowhere

    def brand(self):
        return (len(self.seen), len(self.planned), len(self.taken), self.jingle_count,
                self.last_jingle, self.talk_count, set(self.flot), len(self.rules.log) if self.rules else 0, self.n_req)

    def rewind(self, m) -> None:
        del self.seen[m[0]:], self.planned[m[1]:], self.taken[m[2]:]
        self.jingle_count, self.last_jingle, self.talk_count, self.flot = m[3], m[4], m[5], set(m[6])
        self.n_req = m[8]
        if self.rules is not None:
            self.rules.rewind(m[7])


class Planner:
    MARGIN = 0.4       # surplus aimed at: trimming half a second beats falling short
    WINDOW_LEN = 48    # songs in the queue among which the end of a segment is picked
    LAMBDA = 0.02      # what it "costs", in seconds, to take a song from one place further back
    PENA_CYCLE = 45.0  # and what it costs to repeat one before all have played

    def __init__(self, cfg, supplier):
        self.cfg = cfg
        self.supplier = supplier
        self.prerendering = False          # rendering: talk beds always come in

    def _entries(self, source: str) -> list:
        """The audio in a list, in order and just once (no rotation)."""
        f = getattr(self.supplier, "entries", None)
        return f(source) if f is not None and source else []

    # ------------------------------------------------------------ pieces

    def advance(self, p) -> float:
        mz = self.cfg.mix
        return max(0.1, p.mix(mz.threshold, mz.max_overlap) - p.cue_in)

    def new_song(self, p, slot) -> Song:
        return Song(p, self.advance(p), slot.songs, slot.order)

    @staticmethod
    def short_advance(p, threshold: float = -24.0, overlap: float = 1.5) -> float:
        """A jingle or a signal: the next item comes in almost at its end."""
        return max(0.05, p.mix(threshold, overlap) - p.cue_in)

    def jingle_extra(self, slot, pj) -> float:
        """Time between one song going out and the next coming in because of the jingle."""
        if pj is None:
            return 0.0
        if slot.jingles_mode == "between":
            return self.short_advance(pj)
        return max(0.0, pj.length - self.cfg.mix.jingle_overlap)

    def _first(self, source: str, order: str, taken):
        """The next audio of a rotation that is not already committed in the plan."""
        queue = self.supplier.queue(source, order) if source else []
        free = self._without_plan(queue, taken)
        return free[0] if free else (queue[0] if queue else None)

    @staticmethod
    def _without_plan(queue: list, planned: list) -> list:
        """The queue without what is spoken for: each planned audio takes its next play."""
        if not planned:
            return list(queue)
        remove = {}
        for r in planned:
            remove[r] = remove.get(r, 0) + 1
        free = []
        for p in queue:
            if remove.get(p.path, 0) > 0:
                remove[p.path] -= 1
            else:
                free.append(p)
        return free

    # ------------------------------------------------------------ anchors

    def signal_at(self, h: float):
        """(time the audio starts, Track or None, still to be analyzed) of the signal of hour h."""
        cfg = self.cfg
        moment = datetime.fromtimestamp(h + 1)
        slot = cfg.slot_at(moment)
        if not (cfg.signals.active and slot.time_signal):
            return h, None, False
        path = cfg.signals.file_for(moment.hour)
        if not path:
            return h, None, False
        p = self.supplier.track(path)
        if p is None:
            return h, None, True
        if p.error or p.length <= 0.05:
            return h, None, False
        s = cfg.signals
        if s.sync == "final":
            lead = p.length
        elif s.sync == "second":
            lead = min(max(0.0, s.second - p.cue_in), p.length)
        else:
            lead = 0.0
        return h - lead, p, False

    def _anchor_signal(self, t: float, p, slot, taken) -> AudioAnchor:
        a = AudioAnchor("time_signal", t)
        a.name = tr("Time signal")
        it = Item("time_signal", p)
        a.pieces.append(it)
        a.dur = self.short_advance(p)
        if slot.jingle_after_signal and slot.jingles_source:
            pj = self._first(slot.jingles_source, slot.jingles_order, taken)
            if pj is not None:
                j = Item("jingle", pj, slot.jingles_source, slot.jingles_order)
                j.offset = a.dur
                a.pieces.append(j)
                a.dur += self.short_advance(pj)
                taken.append(pj.path)
        return a

    def _anchor_network(self, h0: float, ev):
        """
        Network join: at its time, the broadcast joins the network's live feed (a stream or a
        card input) and carries it for exactly `duration`.
        """
        source = ev.network.strip() or ("input:" + ev.input)
        p = Track(path=source, dur=ev.duration, cue_in=0.0, cue_out=float(ev.duration), title=ev.name)
        a = AudioAnchor("event", h0 + ev.offset())
        a.name = ev.name
        it = Item("network", p)
        it.plays = float(ev.duration)                     # and not one frame more, whether the feed stalls or not
        it.fade = min(0.5, it.plays / 4.0)
        it.dur = it.plays
        a.pieces.append(it)
        a.dur = it.plays
        return a

    def _anchor_event(self, h0: float, ev, taken, plan):
        if ev.kind == "network":
            return self._anchor_network(h0, ev)
        p = self._first(ev.source, ev.order, taken)
        if p is None:
            plan.incomplete |= self.supplier.pending(ev.source)
            return None
        taken.append(p.path)
        a = AudioAnchor("event", h0 + ev.offset())
        a.name = ev.name
        a.pieces.append(Item("event", p, ev.source, ev.order))
        a.dur = self.short_advance(p)
        return a

    def _anchor_block(self, h0: float, b, slot, taken, plan):
        jingle = output = None
        outro_dur = 0.0
        if b.jingle:
            # its own, if it has one; if not, one of the slot's, in the slot's order
            source = b.jingle_source or slot.jingles_source
            order = "shuffle" if b.jingle_source else slot.jingles_order
            pj = self._first(source, order, taken)
            if pj is not None:
                jingle = Item("ad_jingle", pj, source, order)
                taken.append(pj.path)
            elif source:
                plan.incomplete |= self.supplier.pending(source)
        if b.outro_jingle:
            source = b.outro_jingle_source or slot.jingles_source
            order = "shuffle" if b.outro_jingle_source else slot.jingles_order
            pj = self._first(source, order, taken)
            if pj is not None:
                output = Item("ad_jingle", pj, source, order)
                outro_dur = self.short_advance(pj)
                taken.append(pj.path)
        a = BlockAnchor(b, 0.0, jingle, output, outro_dur)
        scheduled = h0 + b.offset()
        if b.reference == "silence":
            a.t = scheduled
        elif b.reference == "content":
            a.t = scheduled - a.o_content
        else:
            a.t = scheduled - a.o_jingle
        return a

    def _spots_length(self, b, n: float, plan) -> float:
        """How long the spots this block is going to have last (up to n seconds)."""
        if b.order in ("rundown", "traffic"):
            folder = getattr(self.supplier, "traffic_folder", "") if b.order == "traffic" else b.source
            source = logs.break_file(folder, plan.h0, b.minute) if folder else ""
            plan.incomplete |= bool(source) and self.supplier.pending(source)
            t = 0.0
            for p in self._entries(source):
                if t + p.length <= n + 0.05:
                    t += p.length
            return t
        queue = self.supplier.queue(b.source, b.order) if b.source else []
        plan.incomplete |= bool(b.source) and not queue and self.supplier.pending(b.source)
        if b.order == "sequential" and queue:
            queue = queue[:len(self._entries(b.source)) or len({p.path for p in queue})]
        return sum(p.length for p in self._choose_spots(queue, n, b.order))

    def _content(self, b, n: float, plan, pass_: "PlanPass") -> list:
        """The pieces of a block's content, with their offset from where the content starts."""
        if b.order in ("rundown", "traffic"):
            # imported ads, or those of GIMEL Traffic: the spots of this break, in order
            b = copy.copy(b)
            if b.order == "traffic":
                b.source = getattr(self.supplier, "traffic_folder", "")
            b.source = logs.break_file(b.source, plan.h0, b.minute) if b.source else ""
            if not b.source:
                plan.notices.append(tr("“%s”: there is no imported log for this break") % b.name)
            return self._content_rundown(b, n, plan, pass_)
        if b.content == "filler":
            pieces = self._filler(b.filler_source, 0.0, n, pass_)
            if not pieces and b.filler_source:
                plan.incomplete |= self.supplier.pending(b.filler_source)
            return pieces
        queue = self.supplier.queue(b.source, b.order) if b.source else []
        if not queue and b.source:
            plan.incomplete |= self.supplier.pending(b.source)
        if b.order == "sequential" and queue:
            queue = queue[:len(self._entries(b.source)) or len({p.path for p in queue})]   # one cycle: no repeats
        chosen = self._choose_spots(queue, n, b.order)
        sum_ = sum(p.length for p in chosen)
        gap = n - sum_
        pieces = []
        pause = 0.0
        if 0.05 < gap < 3.0 and chosen:               # it is spread as short breathers between spots
            pause = gap / len(chosen)
            gap = 0.0
        t = 0.0
        for p in chosen:
            it = Item("spot", p, b.source, b.order)
            it.offset = t
            it.dur = p.length
            pieces.append(it)
            t += p.length + pause
        if gap > 0.05:
            t = sum_
            if b.leftover == "cut" and queue and gap >= MIN_CHUNK:
                # more spots, repeating if needed; the last one is cut when time is up
                used = {p.path for p in chosen}
                rest = [p for p in queue if p.path not in used] or list(queue)
                i = 0
                while n - t > 0.05 and i < 200:
                    p = rest[i % len(rest)]
                    i += 1
                    it = Item("spot", p, b.source, b.order)
                    it.offset = t
                    if p.length <= n - t + 0.05:
                        it.dur = p.length
                        t += p.length
                    else:
                        it.plays = n - t
                        it.dur = it.plays
                        it.fade = min(FADE_SPOT, it.plays)
                        it.remark = tr("cut")
                        t = n
                    pieces.append(it)
            elif b.leftover == "filler" and b.filler_source:
                pieces += self._filler(b.filler_source, t, n - t, pass_)
            # if not, whatever is missing up to the exact duration stays silent
        return pieces

    def _content_rundown(self, b, n: float, plan, pass_: "PlanPass") -> list:
        """
        The spots of an imported break: those the log asks for, whole, in order and just once.
        None is repeated to fill up, none is cut: one that does not fit does not go out, and a
        notice is given (and it is put on record).
        """
        entries = self._entries(b.source)
        if b.source:
            plan.incomplete |= self.supplier.pending(b.source)
        pieces, t, outside = [], 0.0, []
        for p in entries:
            if t + p.length > n + 0.05:
                outside.append(p)
                continue
            it = Item("spot", p)
            it.offset, it.dur = t, p.length
            pieces.append(it)
            t += p.length
        gap = n - t
        if 0.05 < gap < 3.0 and pieces:
            for i, it in enumerate(pieces):
                it.offset += i * gap / len(pieces)
        elif gap > 0.05 and b.filler_source and b.leftover != "silence":
            pieces += self._filler(b.filler_source, t, gap, pass_)

        if outside:
            plan.notices.append(tr("\"%s\": these do not fit in %.0f s and will not play: %s") % (
                b.name, n, ", ".join(p.name() for p in outside)))
        self._outside = outside
        return pieces

    @staticmethod
    def _choose_spots(queue: list, n: float, order: str) -> list:
        """The spots that best fill n seconds without going over."""
        if not queue:
            return []
        if order == "sequential":
            res, t = [], 0.0
            for p in queue:
                if t + p.length > n + 0.05:
                    break
                res.append(p)
                t += p.length
            return res
        seen, cands = set(), []
        for p in queue:
            if p.path not in seen:
                seen.add(p.path)
                cands.append(p)
            if len(cands) >= 16:
                break
        # all the possible sums (2^16 at most): the largest that does not go over and, if equal, the
        # one that uses the first in the queue
        sums = np.zeros(1)
        placed = np.zeros(1)
        for i, p in enumerate(cands):
            sums = np.concatenate([sums, sums + p.length])
            placed = np.concatenate([placed, placed + i + 1])
        valid = sums <= n + 0.05
        best = sums[valid].max()
        tie = valid & (sums >= best - 0.05)
        j = int(np.flatnonzero(tie)[np.argmin(placed[tie])])
        return [p for i, p in enumerate(cands) if j >> i & 1]

    def _filler(self, source: str, begin: float, n: float, pass_: "PlanPass") -> list:
        """
        Filler music covering n seconds and ending in a fade. It comes out of its own shuffle from
        where the previous block left off: what another block of the rundown already has is not
        taken again, even if it has not played yet.
        """
        queue = self.supplier.queue(source, "shuffle") if source else []
        pieces = []
        if not queue or n <= 0.05:
            return pieces
        queue = self._without_plan(queue, pass_.planned) or queue
        t = 0.0
        for i in range(40):
            p = queue[i % len(queue)]
            pass_.planned.append(p.path)
            it = Item("filler", p, source, "shuffle")
            it.offset = begin + t
            if t + p.length >= n:
                it.plays = n - t
                it.dur = it.plays
                it.fade = min(max(0.05, self.cfg.signals.fade), it.plays)
                pieces.append(it)
                break
            it.dur = self.advance(p)
            pieces.append(it)
            t += it.dur
        return pieces

    # ------------------------------------------------------------ the hour

    def plan_hour(self, h0: float, begin=None, pass_=None, fill: bool = True) -> HourPlan:
        """
        The rundown of the hour starting at h0. With `begin`, only what is left from that clock
        time is planned (when going on air or planning again): what came before does not exist and
        the music starts right away.
        """
        cfg = self.cfg
        moment = datetime.fromtimestamp(h0 + 1)
        slot = self.slot_for_hour(cfg.slot_at(moment), h0)
        day, hour = moment.weekday(), moment.hour
        plan = HourPlan(h0, slot)
        pass_ = PlanPass() if pass_ is None else pass_
        taken = pass_.taken

        t_end, p_end, missing = self.signal_at(plan.h1)
        plan.incomplete |= missing
        end_kind = "fade" if p_end is not None else "crossing"

        anchors = []
        if begin is None:
            t_s, p_s, missing = self.signal_at(h0)
            plan.incomplete |= missing
            if p_s is not None:
                anchors.append(self._anchor_signal(t_s, p_s, slot, taken))
            else:
                anchors.append(CrossingAnchor(h0))
        if slot.events:
            for ev in cfg.events:
                if ev.valid() and not ev.floating() and ev.covers(day, hour):
                    a = self._anchor_event(h0, ev, taken, plan)
                    if a is not None:
                        anchors.append(a)
        if slot.ads:
            for b in cfg.ads:
                if b.covers(day, hour):
                    anchors.append(self._anchor_block(h0, b, slot, taken, plan))
        first = anchors[0] if begin is None else None
        anchors.sort(key=lambda a: (a is not first, a.t))

        prog = self._program(plan, slot, begin, pass_)
        cursor = begin
        for a in anchors:
            if a is first:
                plan.blocks.append(a)
                cursor = a.t + a.dur
                continue
            if a.t < cursor - 1e-6:
                if begin is not None and a.t < begin:
                    continue          # already past, or halfway through
                a.move(cursor - a.t)  # it steps on the previous one: it goes behind
            if isinstance(a, BlockAnchor):
                if a.cfg.leftover == "shorten" and a.cfg.content == "spots":
                    n = self._spots_length(a.cfg, a.n, plan)
                    if n < 1.0:
                        if not plan.incomplete:
                            plan.notices.append(tr("“%s”: it has no spots, so it does not go out") % a.name)
                        continue
                    a.shorten(min(a.n, n))
                fits = t_end - a.t - a.fixed()
                if fits < min(MIN_BLOCK, a.n):
                    plan.notices.append(tr("“%s” does not fit before the next hour") % a.name)
                    continue
                if fits < a.n - 1e-6:
                    a.shorten(fits)
                    plan.notices.append(tr("“%s” shortened to %.0f s: it does not fit whole") % (a.name, fits))
                self._outside = []
                a.mount(self._content(a.cfg, a.n, plan, pass_))
                a.outside = self._outside                     # spots of the imported log that did not fit
            elif a.t + a.dur > t_end + 1e-6:
                plan.notices.append(tr("“%s” does not fit before the next hour") % a.name)
                continue
            if a.t - cursor >= 1.0:
                self._gap(plan, cursor, a.t, "fade", slot, prog)
            plan.blocks.append(a)
            cursor = a.t + a.dur
        if t_end - cursor >= 1.0:
            self._gap(plan, cursor, t_end, end_kind, slot, prog)
        if prog is not None:
            plan.program = (prog["start"], prog["track"].path, prog["pos"])
        if begin is not None and plan.blocks and isinstance(plan.blocks[0], Segment):
            plan.blocks[0].immediate = True

        self.schedule_anchors(plan)
        if fill:
            self.fill_plan(plan, pass_)
        return plan

    # ------------------------------------------------------------ pre-recorded programs

    def slot_beginning(self, h0: float) -> float:
        """What time the slot that applies at h0 began (a day before, at most)."""
        f = self.cfg.slot_at(datetime.fromtimestamp(h0 + 1))
        h = h0
        for _ in range(23):
            if self.cfg.slot_at(datetime.fromtimestamp(h - 3600.0 + 1)) is not f:
                break
            h -= 3600.0
        return h

    def _program(self, plan, slot, begin, pass_):
        """
        A slot with a pre-recorded program (.gpa): which one is due and at which second. The most
        reliable is where the previous hour left it; if not, what was being played (GIMEL was
        reopened halfway); and if not, what the clock says since the slot began.
        """
        if slot.order != "program" or not slot.songs:
            return None
        start = self.slot_beginning(plan.h0)
        t = plan.h0 if begin is None else begin
        path, pos = "", max(0.0, t - start)
        if pass_.program and abs(pass_.program[0] - start) < 1.0:
            _, path, pos = pass_.program
        else:
            f = getattr(self.supplier, "program_in_progress", None)
            d = f(start) if f is not None else None
            if d:
                path, pos = d["path"], max(0.0, d["pos"] + t - d["t"])
        queue = [p for p in self.supplier.queue(slot.songs, "sequential") if p.path.lower().endswith(".gpa")]
        p = self.supplier.track(path) if path else None
        if p is None or p.error:
            day = datetime.fromtimestamp(start + 1).strftime("%Y-%m-%d")
            p = next((x for x in queue if day in x.path.replace("\\", "/").rsplit("/", 1)[-1]), None) \
                or (queue[0] if queue else None)
        if p is None:
            pend = self.supplier.pending(slot.songs)
            plan.incomplete |= pend
            if not pend:
                plan.notices.append(tr("\"%s\": there is no .gpa programme to broadcast") % slot.name)
            return None
        return {"track": p, "pos": pos, "start": start, "source": slot.songs, "first": True}

    def _gap(self, plan, start: float, end: float, end_kind: str, slot, prog) -> None:
        """
        What goes between two anchors: the program, if there is one with something left; if not (or
        for what is missing), music.
        """
        if prog is not None:
            p = prog["track"]
            remaining = p.length - prog["pos"]
            n = min(end - start, remaining)
            if remaining >= 1.0 and n >= 1.0:
                a = AudioAnchor("program", start)
                a.name = p.name()
                chunk = replace(p, cue_in=prog["pos"], cue_out=prog["pos"] + n)
                it = Item("program", chunk, prog["source"] if prog["first"] else "", "sequential")
                it.dur = n
                it.program = {"start": prog["start"]}
                short = remaining - n > 0.05
                if short and end_kind == "fade":       # an anchor follows: it steps aside, and then carries on
                    it.plays = n
                    it.fade = min(0.4, n / 4.0)
                it.continues = True
                a.pieces.append(it)
                a.dur = n
                plan.blocks.append(a)
                prog["pos"] += n
                prog["first"] = False
                start += n
                if end - start < 1.0:
                    return
        if slot.order == "program":                    # it is over: music from the general programming
            slot = copy.copy(slot)
            slot.songs, slot.order = "", "shuffle"
        plan.blocks.append(Segment(start, end, end_kind, slot))

    @staticmethod
    def slot_for_hour(slot, h0: float):
        """
        A slot with imported logs plays each hour's list, in order (gimel/logs.py). If that hour has
        none, it is left with no songs of its own and falls back to the general programming.
        """
        if slot.order != "rundown":
            return slot
        f = copy.copy(slot)
        f.songs = logs.hour_file(slot.songs, h0) if slot.songs else ""
        f.order = "sequential"
        f.imported = True  # just once, never starting over: whatever is missing comes from the general programming
        return f

    @staticmethod
    def schedule_anchors(plan: HourPlan) -> None:
        """Set the expected time of the pieces of the anchors."""
        for a in plan.blocks:
            if isinstance(a, Segment):
                continue
            for it in a.pieces:
                it.t_start = a.t + it.offset
                if not it.dur:
                    it.dur = it.plays if it.plays is not None else it.track.length

    def fill_plan(self, plan: HourPlan, pass_: "PlanPass") -> None:
        """Choose songs for all the segments of a plan that has not started yet."""
        for b in plan.blocks:
            if isinstance(b, Segment):
                self.choose(b, pass_)
                self.fit(b)
                while self.last_is_surplus(b):
                    self.fit(b)
                self.schedule(b)

    # ------------------------------------------------------------ choosing

    def _floating(self, segment: Segment, pass_: "PlanPass") -> list:
        """
        The floating events due in this segment: [(event, time, key)]. They are those with their time
        within the segment, plus the ones that fell just before (on a signal or a block) and are still
        within their margin.
        """
        evs = [e for e in self.cfg.events if e.active and e.valid() and e.floating()]
        if not evs:
            return []
        done = getattr(self.supplier, "floating_done", None)
        res = []
        h = top_of_hour(segment.start - max(e.margin for e in evs) * 60.0)
        while h < segment.end:
            m = datetime.fromtimestamp(h + 1)
            if self.cfg.slot_at(m).events:
                for e in evs:
                    t = h + e.offset()
                    key = "%s|%s|%d" % (e.name, e.source, int(t))
                    if (segment.start - e.margin * 60.0 <= t < segment.end and e.covers(m.weekday(), m.hour)
                            and key not in pass_.flot and not (done is not None and done(key))):
                        res.append((e, t, key))
            h += 3600.0
        return sorted(res, key=lambda x: x[1])

    def event_extra(self, ev, p) -> float:
        """What a floating event adds between one song and the next."""
        if ev.placement == "over":
            return max(0.0, p.length - self.cfg.mix.jingle_overlap)
        return self.short_advance(p)

    def _place(self, segment: Segment, flot: list, pass_: "PlanPass"):
        """
        Put each event in the crossing that suits it best. Returns the ones that found a place and the
        seconds of the jingles they pushed out.
        """
        cs = segment.songs[max(0, segment.ic - 1):]
        t = cs[0].t_start if cs and segment.ic > 0 else segment.start
        crossings = []
        for c in cs[:-1]:
            t += c.advance
            crossings.append((t, c))
            t += c.extra
        placed, removed = [], 0.0
        for ev, hour, key, p in flot:
            m = max(0.0, ev.margin) * 60.0

            def cost(x):
                d = x[0] - hour
                outside = d < -m or d > m or (ev.side == "after" and d < -1.0)
                return (outside, abs(d))
            free = [x for x in crossings if x[1].jingle is None or x[1].jingle.flot is None]
            if not free:
                continue
            _, c = min(free, key=cost)
            old_one = segment.flot.get(key)
            if old_one is not None and old_one.track.path == p.path and old_one.state in (PLAN, PREP):
                it = old_one
            else:
                it = Item("event", p, ev.source, ev.order)
                it.flot, it.mode = key, ev.placement
            if c.jingle is not None:
                removed += c.extra
                self._close_item(c.jingle)
                if c.jingle.track.path in pass_.taken:
                    pass_.taken.remove(c.jingle.track.path)
            c.jingle = it
            c.extra = self.event_extra(ev, p)
            pass_.taken.append(p.path)
            pass_.flot.add(key)
            placed.append((ev, hour, key, p))
        return placed, removed

    @staticmethod
    def _close_item(it) -> None:
        if it is not None and it.decoder is not None and it.state in (PLAN, PREP):
            it.decoder.close()
            it.decoder = None
            it.state = PLAN

    def choose(self, segment: Segment, pass_: "PlanPass") -> None:
        """
        Songs for what is left of the segment, and the floating events that fall in it. Their length is
        discounted before choosing, so the hour fits whichever crossing they land on.
        """
        flot = []
        for ev, hour, key in self._floating(segment, pass_):
            p = self._first(ev.source, ev.order, pass_.taken + [x[3].path for x in flot])
            if p is not None:
                flot.append((ev, hour, key, p))
        before = {c.jingle.flot: c.jingle for c in segment.songs if c.jingle is not None and c.jingle.flot}
        segment.flot = before
        if not flot:
            self._choose(segment, pass_, 0.0)
        removed, brand = 0.0, pass_.brand()
        for attempt in range(5 if flot else 0):
            pass_.rewind(brand)
            self._choose(segment, pass_, sum(self.event_extra(e, p) for e, _, _, p in flot) - removed)
            placed, q = self._place(segment, flot, pass_)
            if len(placed) < len(flot) and attempt < 4:  # not enough crossings for all: redo it with those that fit
                flot, removed = placed, 0.0
                continue
            if abs(q - removed) < 0.5:
                break
            removed = q
        alive = {id(c.jingle) for c in segment.songs if c.jingle is not None}
        for it in before.values():
            if id(it) not in alive:
                self._close_item(it)
        segment.flot = {}

    def _choose(self, segment: Segment, pass_: "PlanPass", reserved: float) -> None:
        """
        Songs for what is left of the segment. What is already handed to the engine (the first
        segment.ic) is not touched; the rest is replaced. `pass_` carries what is committed so far (see
        PlanPass) and whatever is chosen is added to it.
        """
        seen, planned, taken = pass_.seen, pass_.planned, pass_.taken
        fr = segment.slot
        fade = segment.end_kind == "fade"
        fixed = segment.songs[:segment.ic]
        old = {c.track.path: c for c in segment.songs[segment.ic:]}
        hdr = fixed[-1] if fixed else None
        t0 = hdr.t_start if hdr is not None else segment.start
        available = segment.end - t0

        fr_c = fr                                         # the slot the songs come from
        general = self.cfg.general
        imported = getattr(fr, "imported", False) and hasattr(self.supplier, "rest_of_list")

        def without_programs(queue):                          # a .gpa lasts for hours: it is not a song
            return [p for p in queue if not p.path.lower().endswith(".gpa")]

        def from_general():
            if fr is general or not general.songs or general.order in ("rundown", "program"):
                return []
            return without_programs(self.supplier.queue(general.songs, general.order, general.min_dur, general.max_dur))

        rules = self._rules(pass_)
        if rules is not None:
            for c in fixed:
                rules.note(c.track, c.t_start)

        if imported:
            cands = self.supplier.rest_of_list(fr.songs) if fr.songs else []
        else:
            cands = without_programs(self.supplier.queue(fr.songs, fr.order, fr.min_dur, fr.max_dur)) \
                if fr.songs else []
        if not cands and fr is not general:
            # the slot's folder is empty or missing: better the general one than silence
            cands = from_general()
            if cands:
                fr_c, imported = general, False
            elif imported and fr.songs:              # not even a general one: better the log again than silence
                cands, imported = self.supplier.queue(fr.songs, "sequential"), False
        jq = []
        if fr.jingles and fr.jingles_source:
            # jingles come out of their rotation just like songs: in the order of the shuffle (or
            # the list), and each one already in the rundown takes its next play. That way all of
            # them play before any comes back.
            show_all = self.supplier.queue(fr.jingles_source, fr.jingles_order)
            jq = self._without_plan(show_all, taken) or show_all
        every = max(1, int(fr.jingles_every))
        # talk beds: every so many crossings they take the place of the normal jingle
        hq = []
        if fr.talk_source and (self.prerendering or fr.talk_on_air):
            show_all = self.supplier.queue(fr.talk_source, fr.talk_order)
            hq = self._without_plan(show_all, taken) or show_all
        talk_beds = {p.path for p in hq}
        every_h = max(1, int(fr.talk_every))

        def due(est):
            """
            Whether the next crossing gets a jingle. est = (crossings since the last one, pointer, last
            jingle, crossings since the last talk bed, its pointer).
            """
            count_now, ptr, previous, ch, ph = est
            ch += 1
            if hq and ch >= every_h:
                pj = hq[ph % len(hq)]
                return pj, (0, ptr, pj.path, 0, ph + 1)
            if not jq:
                return None, (count_now, ptr, previous, ch, ph)
            count_now += 1
            if count_now < every:
                return None, (count_now, ptr, previous, ch, ph)
            pj = jq[ptr % len(jq)]
            if pj.path == previous and len(jq) > 1:         # not the same one twice in a row
                ptr += 1
                pj = jq[ptr % len(jq)]
            return pj, (0, ptr + 1, pj.path, ch, ph)

        def extra_of(pj) -> float:
            if pj is not None and pj.path in talk_beds:
                return self.short_advance(pj)              # a talk bed always goes between song and song
            return self.jingle_extra(fr, pj)

        def set_jingle(c, pj):
            old_one = c.jingle
            if old_one is not None and old_one.flot is None and (pj is None or old_one.track.path != pj.path):
                self._close_item(old_one)
            if pj is None:
                c.jingle = None
                c.extra = 0.0
                return
            if old_one is None or old_one.flot or old_one.track.path != pj.path or old_one.state not in (PLAN, PREP):
                if pj.path in talk_beds:
                    c.jingle = Item("jingle", pj, fr.talk_source, fr.talk_order)
                    c.jingle.talk, c.jingle.mode = True, "between"
                else:
                    c.jingle = Item("jingle", pj, fr.jingles_source, fr.jingles_order)
            c.extra = extra_of(pj)

        def song(p):
            c = old.pop(p.path, None)                  # if it was already prepared, use it
            if c is None:
                c = self.new_song(p, fr_c)
            c.trim = 0.0
            if c.request is not None:
                c.request, c.source = None, fr_c.songs
            return c

        def prepare_queue():
            own = {p.path for p in cands}
            distinct = len(own)
            # with a clock, the one that has gone longest without playing comes first: no need to keep them apart
            sep = 0 if distinct <= 1 or fr_c.order == "clock" else min(distinct - 1, max(1, distinct // 2))
            recent = deque([r for r in seen + [c.track.path for c in new] if r in own][-sep:],
                           maxlen=sep) if sep else ()
            sequential = fr_c.order == "sequential"
            pend = self._without_plan(cands, planned + [c.track.path for c in new])
            by_hand = {q.path for q in pass_.requests[pass_.n_req:]}
            if by_hand:
                pend = [p for p in pend if p.path not in by_hand]
            in_cycle = set() if sequential else set(self.supplier.cycle(fr_c.songs, fr_c.order))
            in_cycle.difference_update(planned)
            return sep, recent, sequential, pend, in_cycle

        steps = self._steps(fr_c)

        # a song does not come back until `sep` different ones have gone by: half a folder (with
        # just one, sep = 0 and it simply repeats). `pend` is the queue without what is spoken for,
        # and `in_cycle` what has not played yet in this cycle of the rotation, which goes first
        new = []
        sep, recent, sequential, pend, in_cycle = prepare_queue()
        if imported and not pend:
            general_ = from_general()
            if general_:
                cands, fr_c, imported = general_, general, False
                sep, recent, sequential, pend, in_cycle = prepare_queue()
        est = (pass_.jingle_count, 0, pass_.last_jingle, pass_.talk_count, 0)
        acc = 0.0                                         # from t0 to the start of the next song
        preview_text = hdr

        if hdr is not None:
            last = hdr.full if fade else hdr.advance
            if last + TOL_MISSING > available or not (pend or pass_.requests[pass_.n_req:]):
                set_jingle(hdr, None)                   # the head fills the segment: it is the last one
                segment.songs = fixed
                self._release(old)
                return
            pj, est = due(est)
            set_jingle(hdr, pj)
            acc = hdr.advance + hdr.extra + reserved
        elif available < TOL_MISSING:
            segment.songs = fixed
            self._release(old)
            return
        else:
            acc = reserved

        while pass_.n_req < len(pass_.requests):          # what was put by hand comes first, in its order
            q = pass_.requests[pass_.n_req]
            rest = available - acc
            if q.track.length > rest and not (hdr is None and not new and q.track.length > pass_.longest):
                break                                     # it would be cut: after the anchor, whole
            pass_.n_req += 1
            c = song(q.track)
            c.request = q
            # in order, it would take the list to where that song is
            c.source = "" if fr_c.order in ("sequential", "rundown") or imported else fr_c.songs
            if sep:
                recent.append(q.path)
            in_cycle.discard(q.path)
            if rules is not None:
                rules.note(q.track, t0 + acc)
            new.append(c)
            preview_text = c
            if acc + (c.full if fade else c.advance) >= available - TOL_MISSING:
                acc = available
                break
            pj, est = due(est)
            set_jingle(c, pj)
            acc += c.advance + c.extra

        for _ in range(400):
            rest = available - acc
            if rest < TOL_MISSING:
                break
            if sequential:
                if not pend and imported:
                    imported = False  # the log is over: what is missing comes from the general programming
                    cands = from_general()
                    if cands:
                        fr_c = general
                        sep, recent, sequential, pend, in_cycle = prepare_queue()
                        continue
                    pend = list(self.supplier.queue(fr.songs, "sequential"))      # no general programming: another round
                if not pend:
                    break
                c = song(pend.pop(0))
                new.append(c)
                last = c.full if fade else c.advance
                if acc + last >= available + self.MARGIN:
                    break                                 # this closes the segment
                pj, est = due(est)
                set_jingle(c, pj)
                acc += c.advance + c.extra
                preview_text = c
                continue

            if rules is not None or steps:
                n_done = self._by_rules(rules, steps, segment, fixed, new, pend, recent, rest, t0 + acc, fade,
                                        due, extra_of, est, preview_text)
                body, tracks = n_done
                if not tracks:
                    break
                for j, p in enumerate(tracks):
                    pend.remove(p)
                    in_cycle.discard(p.path)
                    if sep:
                        recent.append(p.path)
                    c = song(p)
                    if rules is not None:
                        rules.note(p, t0 + acc)
                    new.append(c)
                    preview_text = c
                    if body or j < len(tracks) - 1:
                        pj, est = due(est)
                        set_jingle(c, pj)
                        acc += c.advance + c.extra
                if body:
                    continue
                last = c.full if fade else c.advance
                if acc + last >= available - TOL_MISSING:
                    break                                 # segment covered
                pj, est = due(est)
                set_jingle(c, pj)
                acc += c.advance + c.extra
                continue

            main_window, ya = [], set()
            for i, p in enumerate(pend):
                if p.path in ya or p.path in recent:
                    continue
                ya.add(p.path)
                main_window.append((i, p))
                if len(main_window) >= self.WINDOW_LEN:
                    break
            if not main_window:
                break
            media = sum(self.advance(p) for _, p in main_window[:12]) / min(12, len(main_window))
            if rest > 3.3 * media and len(main_window) > 4:
                i, p = main_window[0]                         # body of the segment: whichever is due
                pend.pop(i)
                in_cycle.discard(p.path)
                if sep:
                    recent.append(p.path)
                c = song(p)
                pj, est = due(est)
                set_jingle(c, pj)
                acc += c.advance + c.extra
                new.append(c)
                preview_text = c
                continue

            def extras_of(k, e=est):                      # jingles of the final k-1 crossings
                total = 0.0
                for _ in range(k - 1):
                    pj, e = due(e)
                    total += extra_of(pj)
                return total

            outside = [p.path not in in_cycle for _, p in main_window]
            idx, excess_ = self._best_final(rest, [p for _, p in main_window], fade, extras_of,
                                            preview_text.track.artist.lower() if preview_text else "",
                                            None if all(outside) else outside)
            chosen = [main_window[j] for j in idx]
            for n_, (i, p) in enumerate(chosen):
                c = song(p)
                in_cycle.discard(p.path)
                if sep:
                    recent.append(p.path)
                new.append(c)
                if n_ < len(chosen) - 1 or excess_ < -TOL_MISSING:
                    pj, est = due(est)
                    set_jingle(c, pj)
                    acc += c.advance + c.extra
                preview_text = c
            for i in sorted((i for i, _ in chosen), reverse=True):
                pend.pop(i)
            if excess_ >= -TOL_MISSING:
                break                                     # segment covered

        if new:
            set_jingle(new[-1], None)
        elif hdr is not None:
            set_jingle(hdr, None)
        segment.songs = fixed + new
        self._release(old)
        for c in new:
            seen.append(c.track.path)
            planned.append(c.track.path)
        # the jingle counter is left as the crossings that really exist leave it (all but the last
        # have one)
        count_now, latest, ch = pass_.jingle_count, pass_.last_jingle, pass_.talk_count
        for c in (([hdr] if hdr is not None else []) + new)[:-1]:
            if c.jingle is not None:
                taken.append(c.jingle.track.path)
                count_now, latest = 0, c.jingle.track.path
                ch = 0 if c.jingle.talk else ch + 1
            else:
                count_now += 1
                ch += 1
        pass_.jingle_count, pass_.last_jingle, pass_.talk_count = count_now, latest, ch

    # ------------------------------------------------------------ by categories and rules

    def _rules(self, pass_: "PlanPass"):
        f = getattr(self.supplier, "rules", None)
        if pass_.rules is None and f is not None:
            pass_.rules = f()
        return pass_.rules

    def _steps(self, slot) -> list:
        f = getattr(self.supplier, "clock", None)
        return f(slot.clock) if slot.order == "clock" and f is not None else []

    def _by_rules(self, rules, steps, segment, fixed, new, pend, recent, rest, t, fade, due, extra_of, est, previous):
        """
        What comes next in a segment with a clock or with rules. Returns (body, tracks): one track while
        there is a lot left to fill, or the 1 to 4 that best close the segment.
        """
        begin = min(segment.start, fixed[0].t_start) if fixed else segment.start
        pos = (rules.count(top_of_hour(begin + 0.5), begin) if rules is not None else 0) + len(fixed) + len(new)
        music = rules.music if rules is not None else None
        before = previous.track.artist.lower() if previous else ""

        def wanted(j):
            return steps[(pos + j) % len(steps)] if steps else ""

        def candidates(j, when, n, out=()):
            """The n best for step j: first the ones that meet everything, in the order of the rotation."""
            cat, good, rest_ = wanted(j), [], []
            seen = set(out)
            for i, p in enumerate(pend):
                if p.path in seen:
                    continue
                seen.add(p.path)
                off = 0.0
                if cat and music is not None and music.category(p.path) != cat:
                    off = 50.0                            # better another category than silence
                if p.path in recent:
                    off += 5.0
                off += rules.broken(p, when) if rules is not None else 0.0
                (rest_ if off else good).append((off, i, p))
                if len(good) >= n:
                    break
            if len(good) < n:
                good += sorted(rest_, key=lambda x: x[:2])[:n - len(good)]
            return good

        some = candidates(0, t, 12)
        if not some:
            return False, []
        media = sum(self.advance(p) for _, _, p in some) / len(some)
        if rest > 3.3 * media and len(pend) > 4:
            return True, [next((p for off, _, p in some if not off and (not p.artist or p.artist.lower() != before)),
                               some[0][2])]
        blocks, out, e, extra = [some], {p.path for _, _, p in some}, est, [0.0]
        for j in range(1, 4):
            b = candidates(j, t + media * j, 12, out)
            if not b:
                break
            out |= {p.path for _, _, p in b}
            blocks.append(b)
            pj, e = due(e)
            extra.append(extra[-1] + extra_of(pj))
        A = [np.array([self.advance(p) for _, _, p in b]) for b in blocks]
        U = [np.array([p.length for _, _, p in b]) for b in blocks] if fade else A
        C = [np.array([60.0 * off + 30.0 * (off > 0) for off, _, _ in b]) + self.LAMBDA * np.arange(len(b)) for b in blocks]
        m, best = self.MARGIN, (math.inf, [0])
        for k in range(1, len(blocks) + 1):
            g = np.meshgrid(*[np.arange(len(b)) for b in blocks[:k]], indexing="ij")
            idx = [x.ravel() for x in g]
            E = sum(A[i][idx[i]] for i in range(k - 1)) + U[k - 1][idx[k - 1]] + extra[k - 1] - rest
            cost = np.where(E >= m, E - m, np.where(E >= 0.0, 3.0 * (m - E), 1000.0 - E))
            cost = cost + sum(C[i][idx[i]] for i in range(k))
            for j in np.argsort(cost)[:12]:
                comb = [int(x[j]) for x in idx]
                arts = [before] + [blocks[i][c][2].artist.lower() for i, c in enumerate(comb)]
                clash = sum(20.0 for a, b in zip(arts, arts[1:]) if a and a == b)
                if rules is not None and rules.by_artist:
                    named = [a for a in arts if a]
                    clash += 30.0 * (len(named) - len(set(named)))
                if cost[j] + clash < best[0]:
                    best = (float(cost[j]) + clash, comb)
        return False, [blocks[i][c][2] for i, c in enumerate(best[1])]

    @staticmethod
    def _release(old: dict) -> None:
        """Close the decoders of the songs that are no longer in the plan."""
        for c in old.values():
            for it in (c, c.jingle):
                if it is not None and it.decoder is not None and it.state in (PLAN, PREP):
                    it.decoder.close()
                    it.decoder = None
                    it.state = PLAN

    def _best_final(self, rest: float, tracks: list, fade: bool, extras_of,
                    art_previous: str, outside=None):
        """
        The combination of 1 to 4 songs (in queue order) that best fills `rest` seconds. Returns (indexes
        in `tracks`, surplus).

        `outside` marks those already played in this cycle of the rotation: using them means repeating
        before all have played, and it only pays off if the alternative is to wreck a song (PENA_CYCLE
        seconds of surplus).
        """
        W = len(tracks)
        A = np.array([self.advance(p) for p in tracks])
        U = np.array([p.length for p in tracks]) if fade else A
        artes = [p.artist.lower() for p in tracks]
        pena = np.array(outside, dtype=np.float64) * self.PENA_CYCLE if outside is not None else None
        m = self.MARGIN
        best = (math.inf, [0], 0.0)
        for k in range(1, 5):
            if k > W:
                break
            idx = _combinations(min(W, 48 if k <= 3 else 30), k)
            T = U[idx[:, -1]] + extras_of(k)
            if k > 1:
                T = T + A[idx[:, :-1]].sum(axis=1)
            E = T - rest
            cost = np.where(E >= m, E - m, np.where(E >= 0.0, 3.0 * (m - E), 1000.0 - E))
            cost = cost + self.LAMBDA * idx.sum(axis=1)
            if pena is not None:
                cost = cost + pena[idx].sum(axis=1)
            n = min(12, len(cost))
            near = np.argpartition(cost, n - 1)[:n]
            near = near[np.argsort(cost[near])]
            chosen = None
            for j in near:
                comb = idx[j]
                previous = art_previous
                clashes = False
                for i in comb:
                    if artes[i] and artes[i] == previous:
                        clashes = True
                        break
                    previous = artes[i]
                if not clashes:
                    chosen = j
                    break
            if chosen is None:
                chosen = near[0]
            if cost[chosen] < best[0]:
                best = (float(cost[chosen]), [int(i) for i in idx[chosen]], float(E[chosen]))
        return best[1], best[2]

    # ------------------------------------------------------------ trimming

    def fit(self, segment: Segment, head_cap=None) -> float:
        """
        Spread what is left over among the songs that can still be trimmed (from the last one handed to
        the engine onwards). Returns the mismatch: >0 there was some left over (already spread), <0 it
        falls short (there will be silence at the end).
        """
        mz = self.cfg.mix
        k = max(0, segment.ic - 1)
        cs = segment.songs[k:]
        for c in segment.songs:
            c.last = False
        if not cs:
            segment.mismatch = -(segment.end - segment.start)
            return segment.mismatch
        cs[-1].last = True
        t0 = cs[0].t_start if segment.ic > 0 else segment.start
        available = segment.end - t0
        nats = [c.advance for c in cs]
        if segment.end_kind == "fade":
            nats[-1] = cs[-1].full
        excess = sum(nats) + sum(c.extra for c in cs[:-1]) - available
        for c in cs:
            c.trim = 0.0
        segment.mismatch = excess
        if excess <= 0:
            return excess
        caps = [min(mz.max_trim, max(0.0, c.advance - mz.min_play)) for c in cs[:-1]]
        if caps and head_cap is not None:
            caps[0] = max(0.0, min(caps[0], head_cap))
        rec, rest = distribute(excess, caps)
        for c, r in zip(cs[:-1], rec):
            c.trim = r
        cs[-1].trim = rest
        return excess

    def last_is_surplus(self, segment: Segment) -> bool:
        """
        If the last song of the segment was going to play for so little that it is better not to put it
        in, remove it (as long as that leaves no gap).
        """
        mz = self.cfg.mix
        k = max(0, segment.ic - 1)
        cs = segment.songs[k:]
        if len(cs) < 2 or len(segment.songs) - 1 < segment.ic:
            return False
        if cs[-2].jingle is not None and cs[-2].jingle.flot:
            return False                                  # an event goes in its crossing
        last = cs[-1]
        nat = last.full if segment.end_kind == "fade" else last.advance
        if nat - last.trim >= mz.min_play:
            return False
        prev = cs[-2]
        t0 = cs[0].t_start if segment.ic > 0 else segment.start
        without = (sum(c.advance for c in cs[:-2]) + sum(c.extra for c in cs[:-2])
                   + (prev.full if segment.end_kind == "fade" else prev.advance))
        if without - (segment.end - t0) < -0.5:
            return False                                  # removing it would leave silence
        segment.songs.pop()
        self._release({last.track.path: last})
        j = prev.jingle                                    # the crossing that is no longer going to exist
        if j is not None and j.decoder is not None and j.state in (PLAN, PREP):
            j.decoder.close()
        prev.jingle = None
        prev.extra = 0.0
        return True

    def schedule(self, segment: Segment) -> None:
        """Expected start and duration of each song that has not started yet."""
        k = max(0, segment.ic - 1)
        cs = segment.songs[k:]
        if not cs:
            return
        t = cs[0].t_start if segment.ic > 0 else segment.start
        for c in cs:
            c.t_start = t
            if c.last:
                nat = c.full if segment.end_kind == "fade" else c.advance
                c.dur = max(0.0, min(nat - c.trim, segment.end - t))
            else:
                c.dur = c.advance - c.trim
                if c.jingle is not None:
                    c.jingle.t_start = t + c.dur
                    c.jingle.dur = c.jingle.track.length
                t += c.dur + c.extra
