# -*- coding: utf-8 -*-
"""
Test of what came in version 1.3: the bugs fixed (imported logs, broadcast log, certificate, lists with repeats),
events with a margin, pre-recording to a file, .gpa programs with voice tracks, and putting them on air.

Without a card and without hearing anything: simulated engine and synthetic audio.

    python tools/test_v13.py
"""

import builtins
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gimel import config as C                                      # noqa: E402
from gimel import logs, program, render, paths                     # noqa: E402
from gimel.analysis import Track                                   # noqa: E402
from gimel.library import Library                                  # noqa: E402
from gimel.certificate import rows, certificate_html               # noqa: E402
from gimel.playout import Playout                                  # noqa: E402
from gimel.engine import Engine                                    # noqa: E402
from gimel.planner import BlockAnchor, PlanPass, Planner, Segment  # noqa: E402
from gimel.broadcast_log import BroadcastLog                       # noqa: E402
from gimel.rotation import Rotation                                # noqa: E402

FFMPEG = paths.find_ffmpeg()
FS = 48000
failures = []
DAY = date(2027, 1, 5)
H = datetime(2027, 1, 5, 14).timestamp()


def check(good, text) -> None:
    print("  %s %s" % ("ok   " if good else "FALLA", text))
    if not good:
        failures.append(text)


class Supplier:
    """A make-believe library, with the real rotation."""

    def __init__(self, folders: dict):
        self.c = folders
        self.p = {p.path: p for ps in folders.values() for p in ps}
        self.rotation = Rotation("")
        self.completed = set()

    def _paths(self, o):
        if o in self.c:
            return [p.path for p in self.c[o]]
        from gimel.library import read_playlist
        return read_playlist(o) if os.path.isfile(o) else []

    def queue(self, o, order="shuffle", a=0, b=0):
        r = self.rotation.queue(o, order, self._paths(o), artist=lambda x: self.p[x].artist) if o else []
        return [self.p[x] for x in r[:140]]

    def entries(self, o):
        return [self.p[x] for x in self._paths(o)]

    def rest_of_list(self, o):
        return [self.p[x] for x in self.rotation.rest(o, self._paths(o))]

    def cycle(self, o, order):
        return self.rotation.cycle(o, order)

    def track(self, r):
        return self.p.get(r)

    def pending(self, o):
        return False

    def floating_done(self, c):
        return c in self.completed


def audio(name, dur, artist=""):
    r = os.path.abspath(os.path.join(os.sep, "m", name + ".mp3"))
    return Track(path=r, dur=dur, cue_in=0, cue_out=dur, title=name, artist=artist)


def tone(path, dur, hz, vol=0.25):
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=%d:duration=%s:sample_rate=48000"
                    % (hz, dur), "-af", "volume=%f" % (vol * 8), "-ac", "2", path], check=True)


def level(x, hz) -> float:
    """Amplitude of a tone within a mono chunk."""
    t = np.arange(len(x)) / FS
    return float(abs(np.dot(x, np.exp(-2j * np.pi * hz * t))) * 2 / len(x))


def pieces(plan):
    return [(i.track.title, round(i.dur, 2)) for b in plan.blocks if isinstance(b, BlockAnchor) for i in b.content]


def songs(plan):
    return [c for t in plan.segments() for c in t.songs]


def planning(base) -> None:
    random.seed(7)
    general = [audio("gen%03d" % i, random.uniform(150, 290), "art%d" % (i % 60)) for i in range(200)]
    ferre, pana = audio("ferreteria", 20), audio("panaderia", 20)
    log = [audio("log%d" % i, 200) for i in range(5)]
    jing = [audio("jin%d" % i, 8) for i in range(6)]
    esp = [audio("especial%d" % i, 25) for i in range(3)]
    filler = [audio("filler", 300)]
    folders = {"GEN": general, "SPOTS": [ferre, pana], "LOG": log, "JIN": jing, "ESP": esp, "REL": filler}

    def write(name, ps):
        with open(os.path.join(base, name), "w", encoding="utf-8") as fh:
            fh.write("\n".join(p.path for p in ps))

    print("\n1. Imported ad log: each spot whole and just once")
    write(logs.break_file_name(DAY, 14, 30), [ferre, pana])
    for leftover in ("cut", "silence", "filler"):
        cfg = C.Config()
        cfg.general.songs = "GEN"
        cfg.ads = [C.AdBlock(source=base, order="rundown", leftover=leftover, duration=60, jingle=False,
                             filler_source="REL" if leftover == "filler" else "")]
        plan = Planner(cfg, Supplier(folders)).plan_hour(H)
        ps = pieces(plan)
        check([x for x in ps if x[0] != "filler"] == [("ferreteria", 20), ("panaderia", 20)],
              "2 x 20 s en 60 s (%s): %s" % (leftover, ps))
        cfg.ads[0].duration = 30
        plan = Planner(cfg, Supplier(folders)).plan_hour(H)
        b = next(b for b in plan.blocks if isinstance(b, BlockAnchor))
        check(pieces(plan)[0] == ("ferreteria", 20) and [p.title for p in b.outside] == ["panaderia"]
              and any("panaderia" in a for a in plan.notices), "the second does not fit in 30 s: it is "
                                                               "not cut, and a notice is given")
    cfg.ads[0] = C.AdBlock(source="SPOTS", order="sequential", leftover="silence", duration=60, jingle=False)
    check(len(pieces(Planner(cfg, Supplier(folders)).plan_hour(H))) == 2,
          "a sequential folder set to \"silence\" does not repeat within the block either")

    print("\n2. Music log shorter than the hour: completed with the general programming")
    write(logs.hour_file_name(DAY, 14), log)
    cfg = C.Config()
    cfg.general.songs = "GEN"
    cfg.slots = [C.Slot(songs=base, order="rundown")]
    supplier = Supplier(folders)
    plan = Planner(cfg, supplier).plan_hour(H)
    n = [c.track.title for c in songs(plan)]
    check(n[:5] == ["log%d" % i for i in range(5)] and all(x.startswith("gen") for x in n[5:]) and len(n) > 10,
          "the 5 in the log and then the general programming: %s…" % ", ".join(n[:7]))
    check(abs(plan.segments()[0].mismatch) < 40 and plan.segments()[0].mismatch > -0.5, "and the hour fits (%.1f s left over to "
                                                                                        "spread)"
          % plan.segments()[0].mismatch)
    for p in log[:3]:
        supplier.rotation.consume(logs.hour_file(base, H), "sequential", p.path)
    n = [c.track.title for c in songs(Planner(cfg, supplier).plan_hour(H, begin=H + 620))]
    check(n[:2] == ["log3", "log4"] and "log0" not in n, "halfway through it carries on where it "
                                                         "was: %s…" % ", ".join(n[:4]))
    cfg.general.songs = ""
    check(len(songs(Planner(cfg, Supplier(folders)).plan_hour(H))) > 10, "no general programming: better to repeat"
                                                                         " than silence")

    print("\n3. A sequential list with a repeated audio does not get stuck")
    f = os.path.join(base, "x.m3u8")
    write("x.m3u8", [log[0], log[1], log[0], log[2], log[3]])
    s, goes_out = Supplier(folders), []
    for _ in range(11):
        p = s.queue(f, "sequential")[0]
        goes_out.append(p.title[-1])
        s.rotation.consume(f, "sequential", p.path)
    check("".join(goes_out) == "01023010230"[:11], "it plays 0 1 0 2 3 and round again: %s" % " ".join(goes_out))

    print("\n4. Events with a margin: at the nearest song change")
    check(C.parse_hours("9, 13, 17-20") == {9, 13, 17, 18, 19, 20} and C.parse_hours("22-2") == {22, 23, 0, 1, 2},
          "separate hours are understood")
    worst, loses, mismatches = 0.0, 0, []
    for seed in range(40):
        random.seed(seed)
        cfg = C.Config()
        cfg.general.songs = "GEN"
        cfg.general.jingles, cfg.general.jingles_source, cfg.general.jingles_mode = True, "JIN", ("between", "over")[seed % 2]
        cfg.events = [C.Event(name="Esp", source="ESP", minute=20, moment="change", margin=5,
                              placement=("between", "over")[seed // 2 % 2])]
        pass_ = PlanPass()
        plan = Planner(cfg, Supplier(folders)).plan_hour(H, pass_=pass_)
        ev = [(c, c.jingle) for c in songs(plan) if c.jingle is not None and c.jingle.flot]
        if len(ev) != 1:
            loses += 1
            continue
        worst = max(worst, abs(ev[0][1].t_start - (H + 1200)))
        t = plan.segments()[0]
        end = t.songs[-1].t_start + t.songs[-1].dur
        mismatches.append(abs(end - t.end))
        gaps = [b.t_start - (a.t_start + a.dur + a.extra) for a, b in zip(t.songs, t.songs[1:])]
        mismatches.append(max(abs(x) for x in gaps))
    check(loses == 0, "in 40 different hours it always plays, and just once")
    check(worst <= 300, "never more than 5 min from its time (worst, %.0f s)" % worst)
    check(max(mismatches) < 1.0, "and the hour still fits (worst, %.2f s)" % max(mismatches))
    cfg.events[0].side = "after"
    late = []
    for seed in range(20):
        random.seed(100 + seed)
        plan = Planner(cfg, Supplier(folders)).plan_hour(H)
        late += [c.jingle.t_start - H - 1200 for c in songs(plan) if c.jingle is not None and c.jingle.flot]
    check(len(late) == 20 and min(late) > -25, "\"only after\": never before its time (%.0f to "
                                               "%.0f s)" % (min(late), max(late)))
    cfg.events[0].hours = "13"
    check(not [c for c in songs(Planner(cfg, Supplier(folders)).plan_hour(H)) if c.jingle and c.jingle.flot],
          "outside its hours it does not play")


def broadcast_log(base) -> None:
    print("\n5. Log with the file locked (Excel), and certificate")
    r = BroadcastLog(os.path.join(base, "reg"))
    r.write(H, "spot", "before", seconds=20, file="a")
    open = builtins.open

    def locked(f, *a, **k):
        if str(f).endswith(".csv") and a and a[0] == "a":
            raise PermissionError(13, "en uso")
        return open(f, *a, **k)
    builtins.open = locked
    try:
        r.write(H + 60, "spot", "con-excel-1", seconds=20, file="b")
        r.write(H + 90, "spot", "con-excel-2", seconds=20, file="c")
        check(len(r.read("2027-01-05")) == 3, "with the file locked, pending lines are already "
                                              "visible")
    finally:
        builtins.open = open
    r2 = BroadcastLog(os.path.join(base, "reg"))              # the program was closed without being able to write it
    r2.flush()
    r2.write(H + 120, "spot", "cut", seconds=9, remark="cut", file="d")
    r2.write(H + 180, "spot", "stop_point", seconds=20, file="e")
    r2.write(H + 190, "spot_interrupted", "stop_point", seconds=7, remark="interrupted", file="e")
    r2.write(H + 200, "spot_not_aired", "no-cabe", remark="no cabe", file="f")
    titles = [f["title"] for f in BroadcastLog(os.path.join(base, "reg")).read("2027-01-05")]
    check(titles[:4] == ["before", "con-excel-1", "con-excel-2", "cut"], "not one line is lost, and in order")
    check(not [f for f in os.listdir(os.path.join(base, "reg")) if not f.endswith(".csv")], "and nothing is left behind")
    est = {f["title"]: (f["state"], f["seconds"]) for f in rows(r2, DAY, DAY)}
    check(est["cut"][0] == "cut" and est["stop_point"] == ("interrupted", "7.0") and est["before"][0] == "",
          "the certificate tells complete, cut and interrupted plays")
    h = certificate_html(r2, DAY, DAY)
    check("Complete plays: 3" in h and "incomplete: 2" in h and "no-cabe" in h, "and counts 3 complete, 2 incomplete and "
                                                                                "1 not aired")


def wait(cond, s=120.0) -> bool:
    limit = time.monotonic() + s
    while not cond() and time.monotonic() < limit:
        time.sleep(0.05)
    return cond()


def prerecorded(base) -> None:
    print("\n6. Pre-recording hours to a file")
    for d in ("mus", "jin", "hab", "esp", "datos", "out", "progs"):
        os.makedirs(os.path.join(base, d))
    random.seed(3)
    for i in range(45):
        tone(os.path.join(base, "mus", "Art%d - Tema %02d.mp3" % (i % 20, i)), round(random.uniform(150, 260), 1), 300 + 10 * i)
    for i in range(3):
        tone(os.path.join(base, "jin", "jingle %d.wav" % i), 5, 2000 + 100 * i)
        tone(os.path.join(base, "hab", "hablar %d.wav" % i), 20, 3000 + 100 * i)
    tone(os.path.join(base, "esp", "especial.wav"), 12, 5000)
    data = os.path.join(base, "datos")
    cfg = C.Config()
    cfg.station = "Prueba FM"
    g = cfg.general
    g.songs, g.jingles, g.jingles_source = os.path.join(base, "mus"), True, os.path.join(base, "jin")
    g.talk_source, g.talk_every = os.path.join(base, "hab"), 3
    cfg.events = [C.Event(name="Especial", source=os.path.join(base, "esp"), minute=20, moment="change")]
    C.save(cfg, os.path.join(data, "config.json"))

    def make(**k):
        t = time.monotonic()
        r = render.Render(FFMPEG, data)
        f = r.make(render.Options.from_dict(dict({"date": "2027-01-05", "hour": 20, "hours": 1}, **k)))
        print("        (%.0f s) %s" % (time.monotonic() - t, r.notices or ""))
        return f

    f, = make(output=os.path.join(base, "out", "programa.wav"), format="wav")
    x = program.decode(FFMPEG, f, channels=1)[:, 0]
    check(len(x) == 3600 * FS, "one hour in WAV: exactly 3600 s (%d samples)" % len(x))
    m = np.abs(x[:len(x) // 480 * 480].reshape(-1, 480)).max(axis=1)
    mute = np.flatnonzero(m[:-320] < 0.004)
    check(len(mute) == 0, "not a single gap up to the final fade (%d silent windows)" % len(mute))
    check(m[0] > 0.05 and m[:200].min() > 0.05, "it sounds from the very first sample")
    txt = open(os.path.join(base, "out", "programa.txt"), encoding="utf-8-sig").read()
    check("especial" in txt and txt.count("hablar") >= 3, "and leaves the list of what plays next "
                                                        "to it, with the event")
    check(not os.path.exists(os.path.join(data, "rotation.json")), "without using up the station's rotation")

    fs_ = make(output=os.path.join(base, "out"), mode="hours", hours=2, format="mp3", bitrate=128, name="Noche")
    ds = [program.duration(FFMPEG, f) for f in fs_]
    check([os.path.basename(f) for f in fs_] == ["Noche 2027-01-05 20h.mp3", "Noche 2027-01-05 21h.mp3"]
          and abs(sum(ds) - 7200) < 0.2 and abs(ds[0] - 3600) < 0.2, "two hours in two MP3s: %.2f and %.2f s" % tuple(ds))

    print("\n7. .gpa program and voice tracks on top")
    gpa = os.path.join(base, "progs", "Noche 2027-01-05.gpa")
    f, = make(output=gpa, mode="program", name="Noche")
    p = program.Program.open(FFMPEG, f)
    check(abs(p.dur - 3600) < 0.01 and len(p.moments) >= 3 and all("hablar" in m["title"] for m in p.moments),
          "%d talk spots, on the talk beds" % len(p.moments))
    m = p.moments[1]
    check(bool(m["before"] and m["after"]), "each one knows what it goes between: %s → %s" % (m["before"], m["after"]))
    voice = (0.1 * np.sin(2 * np.pi * 800 * np.arange(6 * FS) / FS)).astype(np.float32)
    p.set_voice(m["id"], voice, ofs=2.0)
    hz = 3000 + 100 * int(m["title"][-1])
    before = p.base_chunk(m["t"] + 4, 2)[:, 0]
    inside = p.mix_chunk(m["t"] + 4, 2)[:, 0]
    check(level(inside, 800) > 0.1, "the voice sounds (%.2f)" % level(inside, 800))
    lower = 20 * np.log10(level(before, hz) / max(1e-9, level(inside, hz)))
    check(abs(lower - 10) < 0.7, "and the bed is ducked %.1f dB (10 asked for)" % lower)
    p.save()
    q = program.Program.open(FFMPEG, f)
    check(q.recorded() == 1 and len(q.voices[m["id"]]) == len(voice), "saved and opened again with its voice "
                                                                      "track")
    pi = program.track_from(f)
    check(not pi.error and abs(pi.length - 3600) < 0.01, "GIMEL sees it as a %.0f s audio" % pi.length)
    from gimel.sources import FFmpegSource
    a = m["t"] + 4
    fu = FFmpegSource(FFMPEG, f, a, a + 2)
    y = np.concatenate([fu.read(FS, True).copy() for _ in range(2)])[:, 0]
    check(level(y, 800) > 0.1, "and playing it from minute %.0f the voice is in place" % (a / 60))
    z = program.decode(FFMPEG, program.ffmpeg_input(f), channels=1)[:, 0][int(a * FS):int(a * FS) + 2 * FS]
    k = np.fft.irfft(np.fft.rfft(y[:FS], 2 * FS) * np.conj(np.fft.rfft(z[:FS], 2 * FS)))
    d = int(np.argmax(k))
    d = d - 2 * FS if d > FS else d
    check(abs(d) <= 2, "to the sample (shift: %d)" % d)
    q.export(os.path.join(base, "out", "with voice.mp3"), "mp3", 128)
    check(abs(program.duration(FFMPEG, os.path.join(base, "out", "with voice.mp3")) - 3600) < 0.1, "and exported to MP3")

    print("\n8. The program on air in its slot, with signals and ads in the middle")
    tone(os.path.join(base, "out", "pitos.wav"), 3, 6000)
    os.makedirs(os.path.join(base, "cun"))
    tone(os.path.join(base, "cun", "spot.wav"), 20, 7000)
    cfg.events = []
    cfg.signals.generic = os.path.join(base, "out", "pitos.wav")
    cfg.ads = [C.AdBlock(source=os.path.join(base, "cun"), duration=20, jingle=False, silence_before=1, silence_after=1)]
    cfg.slots = [C.Slot(name="Noche", begin=20, until=22, songs=os.path.join(base, "progs"), order="program")]
    bib = Library(data, FFMPEG)
    for o in C.sources(cfg):
        bib.list_files(o, wait=20)
    wait(lambda: bib.pending_count() == 0)
    h20 = datetime(2027, 1, 5, 20).timestamp()
    engine = Engine(FS, simulated=True, t0=h20 - 60)
    reg = BroadcastLog(os.path.join(base, "reg2"))
    rotation = Rotation(os.path.join(data, "rotation.json"))
    e = Playout(cfg, bib, rotation, engine, FFMPEG, broadcast_log=reg)
    caught = []
    zone = {"n": None}

    def probe(f, mix):
        t = engine.wall_at(f) - h20
        if zone["n"] is not None and zone["n"][0] <= t < zone["n"][1]:
            caught.append(mix[:, 0].copy())
    engine.probe = probe
    e._start_up()

    def run(until):
        while engine.now() < until:
            e.step()
            engine.advance(3)
    run(h20 + 60)
    check(e.current is not None and e.current.kind == "program", "at 20:00, after the pips, the program "
                                                                 "comes in")
    # reopen halfway: it has to carry on where it was
    run(h20 + 900)
    pos = e.current.track.cue_in + engine.now() - e.current.t_start
    rotation.save()
    e2 = Playout(cfg, bib, Rotation(os.path.join(data, "rotation.json")), Engine(FS, simulated=True, t0=engine.now() + 5), FFMPEG)
    e2._start_up()
    e2._ensure_plans()
    it = next(i for b in e2.plans[0].blocks if not isinstance(b, Segment) for i in b.pieces)
    check(abs(it.track.cue_in - pos - 5) < 0.5, "if GIMEL is reopened halfway, it carries on at"
                                                " the right minute (%.1f s)" % it.track.cue_in)
    run(h20 + 1700)
    e._replan()                                     # as when saving the configuration
    run(h20 + 1860)
    rows_ = [(f["hour"], f["kind"], f["title"], f["remark"]) for f in reg.read("2027-01-05")]
    check(sum(1 for f in rows_ if f[1] == "Spot" and f[2] == "spot") == 1, "at half past, the ads")
    check(e.current.kind == "program" and abs(e.current.track.cue_in - (1799 - 3.0)) < 5,
          "and the program comes back where it was (%.1f s), losing nothing" % e.current.track.cue_in)
    check(sum(1 for f in rows_ if f[1] == "Song" and "en Noche" in f[3]) >= 7,
          "the songs inside go to the log")
    run(h20 + 3700)
    n = [f["title"] for f in reg.read("2027-01-05") if f["kind"] == "Programme"]
    check(e.current.kind in ("program", "song") and len(n) >= 3, "it crosses the hour and goes on (%d "
                                                                 "pieces)" % len(n))
    run(h20 + 3900)
    check(e.current.kind == "song" and e.current.state == "air", "and when it ends, music from the general"
                                                                 " programming")
    e._stop()
    bib.close()


def main() -> int:
    base = tempfile.mkdtemp(prefix="gimel-v13-")
    try:
        os.makedirs(os.path.join(base, "p"))
        planning(os.path.join(base, "p"))
        broadcast_log(base)
        prerecorded(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("\n" + ("ALL GOOD" if not failures else "%d FAILED:\n  %s" % (len(failures), "\n  ".join(failures))))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
