# -*- coding: utf-8 -*-
"""
Pre-recording: what would go on air in some hours, to a file.

It is a make-believe broadcast: the same planner, playout and engine as on air, but with the engine
simulated (no card, at full speed) and with copies of the configuration and the rotation, so it is
neither heard nor uses up the station's songs. It comes out as:

    one         a single MP3, WAV or FLAC file
    hours       one file per hour
    program     a .gpa: the audio, what plays and the places to talk, ready to get voice tracks and go
                on air (gimel/program.py)

It must not get in the way of a real broadcast: the audio thread is Python, and another thread
calculating flat out would take time from it. That is why, from the window and the web panel, this
runs in ANOTHER PROCESS at low priority (`Job`), which reports its progress in a small JSON.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, fields
from datetime import datetime


from . import config as config_module
from . import paths
from .library import Library
from .playout import Playout
from .language import tr
from .marks import Marks
from .music import Music
from .engine import Engine
from .planner import BlockAnchor, CrossingAnchor, Segment
from .program import Encoder, ProgramError, Program, name_of, safe_file_name
from .rotation import Rotation

FORMATS = ("mp3", "wav", "flac")
FADE_FINAL = 3.0


@dataclass
class Options:
    date: str = ""  # YYYY-MM-DD ("" = today)
    hour: int = 0   # the hour it starts at
    hours: int = 1
    mode: str = "one"    # one | hours | program
    format: str = "mp3"  # mp3 | wav | flac (program: mp3 or flac)
    bitrate: int = 320
    output: str = ""                 # file (one, program) or folder (hours)
    name: str = ""
    signals: bool = False
    ads: bool = False
    events: bool = True
    talk: bool = True     # include the talk beds
    entries: bool = True  # leave a .txt with what plays next to it

    @classmethod
    def from_dict(cls, d: dict) -> "Options":
        o = cls()
        for f in fields(cls):
            if d.get(f.name) is not None:
                v = d[f.name]
                setattr(o, f.name, bool(v) if f.type in (bool, "bool") else int(v) if f.type in (int, "int") else str(v))
        o.validate()
        return o

    def validate(self) -> None:
        self.beginning()
        if not self.output.strip():
            raise ProgramError(tr("Choose where to save it."))
        if not 1 <= self.hours <= 24:
            raise ProgramError(tr("You can pre-record 1 to 24 hours at a time."))
        if self.mode not in ("one", "hours", "program") or self.format not in FORMATS:
            raise ProgramError(tr("unreadable command"))
        self.bitrate = min(320, max(64, self.bitrate))
        self.output = os.path.abspath(self.output.strip())
        if self.mode == "program" and self.format == "wav":
            self.format = "flac"
        ext = ".gpa" if self.mode == "program" else "." + self.format
        if self.mode != "hours" and not self.output.lower().endswith(ext):
            base, e = os.path.splitext(self.output)
            self.output = (base if e.lower() in (".mp3", ".wav", ".flac", ".gpa") else self.output) + ext

    def beginning(self) -> float:
        """The clock time (epoch) of the first top of the hour."""
        try:
            d = datetime.strptime(self.date, "%Y-%m-%d") if self.date else datetime.now()
            if not 0 <= self.hour <= 23:
                raise ValueError
        except ValueError:
            raise ProgramError(tr("Unreadable dates."))
        return d.replace(hour=self.hour, minute=0, second=0, microsecond=0).timestamp()


class _RenderPlayout(Playout):
    """The usual playout, between two tops of the hour and with nothing that notifies anyone."""

    def __init__(self, cfg, bib, rotation, engine, ffmpeg, soxr, h0: float, h1: float):
        super().__init__(cfg, bib, rotation, engine, ffmpeg, soxr)
        self.h0, self.h1 = h0, h1
        self.history = deque()
        self.plan.prerendering = True
        self.unattended = True            # nobody is there to press Next
        self.breaks = []                  # the clock time each hour starts at

    def _look_library(self) -> None:
        pass

    def _watch_floating(self) -> None:
        pass

    def _follow_program(self) -> None:
        pass

    def _finalize(self, plan) -> None:
        """
        In the last hour there is no next one to cross with: the music fades away and ends on the
        dot.
        """
        b = plan.blocks[-1] if plan.blocks else None
        if plan.h1 >= self.h1 - 1.0 and isinstance(b, Segment):
            b.end, b.end_kind = plan.h1, "fade"

    def _ensure_plans(self) -> None:
        if not self.plans:
            p = self.plan.plan_hour(self.h0, pass_=self._pass_(), fill=False)
            self.plans, self.ib = [p], 0
            self._finalize(p)
            self._refit()
            self._notices_plan(p)
            self.breaks.append(p.blocks[0].t if p.blocks else self.h0)
        elif len(self.plans) < 2 and self.plans[0].h1 < self.h1 - 1.0 \
                and self.engine.now() >= self.plans[0].h1 - 300.0:
            self._plan_next()
            self._finalize(self.plans[1])
            self._refit()
            self.breaks.append(self.plans[1].blocks[0].t if self.plans[1].blocks else self.plans[1].h0)


class Render:
    def __init__(self, ffmpeg: str, data: str, cfg=None):
        self.ffmpeg = ffmpeg
        self.data = data
        self.cfg = (cfg or config_module.load(os.path.join(data, "config.json"))).clone()
        self.notices = []
        self.files = []

    def make(self, o: Options, progress=None, cancel=None, bib=None) -> list:
        """Render and return the finished files. progress(phase, fraction, text)."""
        says = progress or (lambda *a: None)
        cfg = self.cfg
        cfg.signals.active = cfg.signals.active and o.signals
        if not o.ads:
            cfg.ads = []
        if not o.events:
            cfg.events = []
        for f in cfg.slots + [cfg.general]:
            if not o.talk:
                f.talk_source = ""
            if f.order == "program":                     # no program is made out of another: its hour, with music
                f.songs, f.order = "", "shuffle"
        h0 = o.beginning()
        h1 = h0 + 3600.0 * o.hours

        own = bib is None
        if own:
            bib = Library(self.data, self.ffmpeg)
        encoders = []
        tmp = ""
        try:
            self._analyze(bib, cfg, says, cancel)
            rotation = Rotation(os.path.join(self.data, "rotation.json"))
            rotation.e = copy.deepcopy(rotation.e)
            rotation.e.pop("#events", None)
            rotation.e.pop("#program", None)
            rotation.save = lambda: None                    # the station's is not touched
            engine = Engine(48000, simulated=True, t0=h0 - 4096 * Engine.B / 48000.0)
            engine.volume = 1.0
            e = _RenderPlayout(cfg, bib, rotation, engine, self.ffmpeg, paths.ffmpeg_has_soxr(self.ffmpeg), h0, h1)
            e.traffic_folder = os.path.join(self.data, "traffic")
            e.music = Music(os.path.join(self.data, "music.json"))
            e._start_up()
            e._ensure_plans()
            if not any(b.songs if isinstance(b, Segment) else b.pieces
                       for b in e.plans[0].blocks if not isinstance(b, CrossingAnchor)):
                raise ProgramError(tr("Nothing to pre-record: that hour has no songs."))

            fs, B = engine.fs, engine.B
            f_start = [engine.frame_at(e.breaks[0])]         # where each file starts
            f_end = engine.frame_at(h1)
            day = datetime.fromtimestamp(h0)
            name = o.name.strip() or cfg.station
            if o.mode == "program":
                tmp = tempfile.mkdtemp(prefix="gimel-render-")
                target = [os.path.join(tmp, "base." + o.format)]
            elif o.mode == "one":
                target = [o.output]
            else:
                target = [os.path.join(o.output, "%s %s %02dh.%s" % (
                    safe_file_name(name), datetime.fromtimestamp(h0 + 3600 * k + 1).strftime("%Y-%m-%d"),
                    datetime.fromtimestamp(h0 + 3600 * k + 1).hour, o.format)) for k in range(o.hours)]

            cod = Encoder(self.ffmpeg, target[0], o.format, o.bitrate, name)
            encoders.append(cod)
            done = []

            def tap(out):
                # what comes out now is the mix of one block ago (the limiter looks ahead)
                nonlocal cod
                a = engine.m - 2 * B
                x = out
                if a + B <= f_start[0] or a >= f_end:
                    return
                if a < f_start[0]:
                    x = x[f_start[0] - a:]
                    a = f_start[0]
                if a + len(x) > f_end:
                    x = x[:f_end - a]
                while o.mode == "hours" and len(done) + 1 < len(target) and len(e.breaks) > len(done) + 1:
                    c = engine.frame_at(e.breaks[len(done) + 1])
                    if c >= a + len(x):
                        break
                    k = max(0, c - a)
                    cod.set(x[:k])
                    done.append(cod)
                    cod = Encoder(self.ffmpeg, target[len(done)], o.format, o.bitrate, name)
                    encoders.append(cod)
                    x, a = x[k:], a + k
                cod.set(x)

            engine.tap = tap
            # the padding before the hour does not sound: skip it up to just before the first item
            engine.m = max(0, (f_start[0] - 5 * fs) // B * B)
            faded = False
            t_said = 0.0
            total = float(f_end - f_start[0])
            while engine.m < f_end + 2 * B:
                if cancel is not None and cancel():
                    raise ProgramError(tr("Cancelled."))
                e.step()
                if not faded and f_end - engine.m < int((FADE_FINAL + 1.0) * fs):
                    faded = True
                    cfg_f = e.cfg.signals.fade
                    e.cfg.signals.fade = FADE_FINAL
                    e._fade_out(f_end)
                    e.cfg.signals.fade = cfg_f
                engine.advance(4)
                if time.monotonic() - t_said > 0.3:
                    t_said = time.monotonic()
                    pos = max(0.0, (engine.m - f_start[0]) / total)
                    says("render", min(1.0, pos), datetime.fromtimestamp(engine.now()).strftime("%H:%M:%S"))
            for it in list(e.items.values()):             # whatever is left open
                if it.decoder is not None:
                    it.decoder.close()
            for p in e.plans:
                e._release_plan(p)
            for c in encoders:
                c.finish()
            self.notices = [x for _, x in e.notices]
            elements = self._elements(e, engine.wall_at(f_start[0]))
            cues = [{"t": round(x.t + x.o_cue1 - engine.wall_at(f_start[0]), 3), "dur": round(x.o_cue2 - x.o_cue1, 3),
                     "name": x.name} for x in e.history if isinstance(x, BlockAnchor) and x.cfg.cue]
            if o.mode == "program":
                says("save", 1.0, "")
                moments = self._moments(elements)
                for el in elements:
                    el.pop("talk", None)
                p = Program.from_audio(self.ffmpeg, target[0], "%s %s" % (name, day.strftime("%d/%m/%Y %H:%M")),
                                       cfg.station, elements, moments, total / fs)
                p.d["cues"] = [q for q in cues if 0.0 <= q["t"] < p.dur]
                p.save(o.output, o.format, o.bitrate)
                self.files = [p.path]
            else:
                self.files = target
                if o.entries:
                    self._write_playlist(elements, e.breaks, h0, target, o.mode)
            return self.files
        except BaseException:
            for c in encoders:
                c.cancel()
            raise
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
            if own:
                bib.close()

    def _analyze(self, bib, cfg, says, cancel) -> None:
        """
        With the library half analyzed another hour would come out: wait for it to be complete.
        """
        sources = config_module.sources(cfg)
        for x in sources:
            bib.list_files(x, wait=60.0)
        for x in sources:
            for r in bib.list_files(x) or []:
                bib.track(r, urgent=True)
        total = max(1, bib.pending_count())
        while bib.pending_count():
            if cancel is not None and cancel():
                raise ProgramError(tr("Cancelled."))
            remaining = bib.pending_count()
            total = max(total, remaining)
            says("analyze", 1.0 - remaining / total, str(remaining))
            time.sleep(0.2)

    @staticmethod
    def _elements(e, t0: float) -> list:
        res = []
        for it in e.history:
            if not hasattr(it, "track"):
                continue                                  # an ad block: its pieces are already there
            dur = it.track.length if it.kind == "jingle" else it.dur
            res.append({"t": round(max(0.0, it.t_start - t0), 3), "kind": it.kind,
                        "title": it.track.title or os.path.splitext(os.path.basename(it.track.path))[0],
                        "artist": it.track.artist, "dur": round(dur, 3), "path": it.track.path,
                        "talk": it.talk})
        return sorted(res, key=lambda x: x["t"])

    def _moments(self, elements: list) -> list:
        """
        The places to talk: the talk beds or, if the programming has none, all the jingles between songs.
        """
        marks = Marks(os.path.join(self.data, "marks.json"))
        places = [x for x in elements if x["talk"]] or [x for x in elements if x["kind"] == "jingle"]
        songs = [x for x in elements if x["kind"] == "song"]
        res = []
        for i, x in enumerate(places):
            before = next((c for c in reversed(songs) if c["t"] <= x["t"]), None)
            after = next((c for c in songs if c["t"] > x["t"]), None)
            res.append({"id": "%03d" % (i + 1), "t": x["t"], "dur": x["dur"], "title": x["title"],
                        "before": name_of(before), "after": name_of(after),
                        "intro": marks.intro(after["path"]) if after else 0.0, "voice": None})
        return res

    @staticmethod
    def _write_playlist(elements: list, breaks: list, h0: float, target: list, mode: str) -> None:
        """What plays, with its minute, in a .txt next to each file."""
        base = breaks[0]
        for k, f in enumerate(target):
            a = breaks[k] - base if mode == "hours" else 0.0
            b = breaks[k + 1] - base if mode == "hours" and k + 1 < len(breaks) else float("inf")
            with open(os.path.splitext(f)[0] + ".txt", "w", encoding="utf-8-sig") as fh:
                for x in elements:
                    if a <= x["t"] < b:
                        s = int(x["t"] - a)
                        fh.write("%d:%02d:%02d\t%s\n" % (s // 3600, s // 60 % 60, s % 60, name_of(x)))


# ---------------------------------------------------------------- in another process

def _write(path: str, d: dict) -> None:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass                                              # the window is reading it: next time


class Job:
    """A pre-recording in progress, seen from the window or the web panel."""

    def __init__(self, core, o: Options):
        self.o = o
        self.folder = tempfile.mkdtemp(prefix="gimel-job-")
        self.f_state = os.path.join(self.folder, "state.json")
        self.f_stop = os.path.join(self.folder, "stop")
        order = os.path.join(self.folder, "order.json")
        config_module.save(core.cfg, os.path.join(self.folder, "config.json"))
        _write(order, {"options": o.__dict__, "data": core.data, "config": os.path.join(self.folder, "config.json"),
                       "state": self.f_state, "stop": self.f_stop})
        program = [sys.executable] if getattr(sys, "frozen", False) else \
            [sys.executable, os.path.join(paths.root(), "main.py")]
        self.p = subprocess.Popen(program + ["--job", order], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=paths.WITHOUT_WINDOW | paths.PRIORITY_LOWER)
        self._d = {"phase": "commence", "portion": 0.0, "text": ""}

    def alive(self) -> bool:
        return self.p.poll() is None

    def cancel(self) -> None:
        if self.alive():
            try:
                open(self.f_stop, "w").close()
            except OSError:
                self.p.kill()

    def state(self) -> dict:
        """{phase: commence|analyze|render|save|good|bad, portion: 0..1, text, files, notices}"""
        alive = self.alive()
        if self.folder:
            try:
                with open(self.f_state, "r", encoding="utf-8") as fh:
                    self._d = json.load(fh)
            except (OSError, ValueError):
                pass
            if not alive:
                if self._d.get("phase") not in ("good", "bad"):
                    self._d = {"phase": "bad", "portion": 0.0, "text": tr("The pre-recording closed before "
                                                                          "finishing.")}
                shutil.rmtree(self.folder, ignore_errors=True)
                self.folder = ""
        return dict(self._d)


def from_command_line(a) -> int:
    """main.py --prerecord ... and main.py --job (what Job launches). 0 fine, 1 error."""
    from . import language
    ffmpeg = paths.find_ffmpeg()
    state = stop = ""
    try:
        if a.job:
            with open(a.job, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            state, stop = d["state"], d["stop"]
            data, cfg = d["data"], config_module.load(d["config"])
            language.set(cfg.language)
            o = Options.from_dict(d["options"])
        else:
            data = a.data or paths.data_folder()
            cfg = config_module.load(os.path.join(data, "config.json"))
            ext = os.path.splitext(a.prerecord)[1].lower().lstrip(".")
            o = Options.from_dict({"date": a.date, "hour": a.from_hour, "hours": a.hours, "output": a.prerecord,
                            "mode": "program" if ext == "gpa" else "hours" if a.per_hour else "one",
                            "format": ext if ext in FORMATS else "mp3", "signals": a.with_signals,
                            "ads": a.with_ads, "events": not a.no_events})
        if not ffmpeg:
            raise ProgramError(tr("ffmpeg cannot be found."))

        def progress(phase, portion, text):
            if state:
                _write(state, {"phase": phase, "portion": portion, "text": text})
            elif sys.stdout is not None:
                print("\r%-9s %5.1f %%  %s      " % (phase, portion * 100, text), end="", flush=True)

        r = Render(ffmpeg, data, cfg)
        files = r.make(o, progress, (lambda: os.path.exists(stop)) if stop else None)
        if state:
            _write(state, {"phase": "good", "portion": 1.0, "text": "", "files": files, "notices": r.notices})
        elif sys.stdout is not None:
            print("\n" + "\n".join(files + r.notices))
        return 0
    except Exception as e:
        if state:
            _write(state, {"phase": "bad", "portion": 0.0, "text": str(e) or e.__class__.__name__})
        elif sys.stdout is not None:
            print("\nERROR: %s" % e)
        return 1
