# -*- coding: utf-8 -*-
"""
Tests of what came with 1.4: the data of 1.3, categories and clocks, the network (CUE Server, Nexus, direct
link), CUEs inside a .gpa, alerts and the guard. It needs ffmpeg and no sound card, and takes a couple of minutes.

    python tools/test_v14.py
"""

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gimel import alerts, config as C, cue_server, guard, legacy, music, net, nexus, paths, program, updater   # noqa: E402
from gimel.analysis import Track                                       # noqa: E402
from gimel.broadcast_log import BroadcastLog                           # noqa: E402
from gimel.engine import Engine, WITHOUT_CARD                          # noqa: E402
from gimel.library import Library                                      # noqa: E402
from gimel.network import NetworkOut                                   # noqa: E402
from gimel.planner import Planner, PlanPass, Segment                   # noqa: E402
from gimel.playout import Playout                                      # noqa: E402
from gimel.rotation import Rotation                                    # noqa: E402

FFMPEG = paths.find_ffmpeg()
FS = 48000
failures = []


def check(ok, text: str) -> None:
    print("  %s %s" % ("ok   " if ok else "FAILS", text), flush=True)
    if not ok:
        failures.append(text)


def wait(cond, s: float = 30.0) -> bool:
    limit = time.monotonic() + s
    while not cond() and time.monotonic() < limit:
        time.sleep(0.02)
    return bool(cond())


def sound(path: str, expression: str, seconds: float) -> str:
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "aevalsrc=%s:s=48000:d=%s" % (expression, seconds),
                    "-ac", "2", path], check=True)
    return path


# ---------------------------------------------------------------- 1

def old_data(base: str) -> None:
    print("\n1. The data of 1.3")
    d = {"emisora": "Radio Uno", "idioma": "es", "franjas": [{"nombre": "Mañanas", "canciones": "/m", "orden": "pauta",
         "jingles_modo": "entre", "desde": 7, "hasta": 12}], "general": {"nombre": "Programación general",
         "canciones": "/g", "orden": "aleatorio"}, "senales": {"archivos": {"0": "/s/00.wav"}, "sincronia": "final"},
         "publicidad": [{"nombre": "Tarde", "contenido": "cunas", "sobrante": "relleno", "referencia": "silencio"}],
         "eventos": [{"nombre": "Boletín", "tipo": "enlace", "momento": "cambio", "entrada": "WASAPI|Line"}],
         "salida": {"api": "Sin tarjeta", "volumen_db": -3.0}, "cue": {"activo": True, "destinos": [
             {"tipo": "tcp", "destino": "1.2.3.4:5", "inicio": "salir {duracion}", "retorno": "CUE-IN"}]}}
    for name, x in (("config.json", d), ("marcas.json", {"/a.mp3": {"intro": 7.5}}),
                    ("rotacion.json", {"/m|aleatorio": {"ciclos": [["/m/1"]], "rec": ["/m/2"]},
                                       "#eventos": {"hechos": {"x": 1}}})):
        with open(os.path.join(base, name), "w", encoding="utf-8") as fh:
            json.dump(x, fh)
    done = legacy.upgrade(base)
    c = C.load(os.path.join(base, "config.json"))
    s, b, e = c.slots[0], c.ads[0], c.events[0]
    check("config.json" in done and c.station == "Radio Uno" and (s.name, s.songs, s.order, s.jingles_mode, s.begin) ==
          ("Mañanas", "/m", "rundown", "between", 7), "slots, with what they had")
    check((b.content, b.leftover, b.reference) == ("spots", "filler", "silence") and (e.kind, e.input) ==
          ("network", "WASAPI|Line") and c.signals.sync == "final", "blocks, events and signals")
    check(c.output.api == WITHOUT_CARD and c.cue.targets[0].beginning == "salir {duracion}"
          and c.cue.targets[0].rejoin == "endbreak", "the output and the CUE messages")
    from gimel.cue import compose
    check(compose("salir {duracion} {hora}", {"duration": "60", "time": "12:00"}) == "salir 60 12:00",
          "a message typed with the old variables still works")
    r = Rotation(os.path.join(base, "rotation.json"))
    check(r.e.get("/m|shuffle", {}).get("cycles") == [["/m/1"]] and "x" in r.e["#events"]["completed"], "the rotation")
    check(os.path.exists(os.path.join(base, "config-1.3.json")) and legacy.upgrade(base) == [],
          "the old configuration is kept, and it is only done once")
    with open(os.path.join(base, legacy.RESUME), "w") as fh:
        fh.write("%.3f" % time.time())
    check(updater.resume(base) and not updater.resume(base), "if 1.3 updated itself while on air, 1.4 goes back on air, once")
    check(legacy.options(["--web", "--emitir", "--puerto=8951", "--datos", "D:/x"]) ==
          ["--web", "--on-air", "--port=8951", "--data", "D:/x"], "the shortcuts with the options of 1.3 still work")


# ---------------------------------------------------------------- 2

def clocks() -> None:
    print("\n2. Categories, clocks and rules")
    random.seed(1)
    tracks = {}
    for i in range(300):
        d = random.uniform(150, 290)
        t = Track(path="/m/%03d.mp3" % i, dur=d, cue_in=0, cue_out=d, title="t%d" % i, artist="a%d" % (i % 40))
        tracks[t.path] = t
    m = music.Music("")
    for name in ("70s", "80s", "90s"):
        m.add_category(name)
    for i, p in enumerate(list(tracks)[:280]):
        m.set([p], category=("70s", "80s", "90s")[i % 3])
    steps = ["80s", "90s", "80s", "70s"]
    m.set_clock("Hits", steps)
    plays = {}

    class Supplier:
        def queue(self, source, order="shuffle", a=0.0, b=0.0):
            return [tracks[p] for p in music.longest_ago(list(tracks), plays)] if source else []

        def cycle(self, *_):
            return []

        def pending(self, _):
            return False

        def track(self, p):
            return tracks.get(p)

        def rules(self):
            return music.Rules(m, dict(plays), 60, 6)

        def clock(self, name):
            return m.clock(name)
    c = C.Config()
    c.general.songs, c.general.order, c.general.clock = "G", "clock", "Hits"
    c.ads = [C.AdBlock(minute=30)]
    pl, seen, wrong, n, over, by_artist, by_song = Planner(c, Supplier()), [], 0, 0, [], {}, {}
    for h in range(48):
        ps = PlanPass(seen)
        k = 0
        for b in pl.plan_hour(datetime(2027, 1, 4).timestamp() + 3600 * h, pass_=ps).blocks:
            if isinstance(b, Segment):
                over.append(b.mismatch)
                for it in b.songs:
                    wrong += m.category(it.track.path) != steps[k % 4]
                    k, n = k + 1, n + 1
                    plays[music.key(it.track.path)] = (it.t_start, it.track.artist)
                    by_artist.setdefault(it.track.artist, []).append(it.t_start)
                    by_song.setdefault(it.track.path, []).append(it.t_start)
        seen = ps.seen[-600:]

    def least(d):
        return min(b - a for v in d.values() for a, b in zip(v, v[1:]))
    check(not wrong, "%d songs in 48 hours, all of them of the category the clock asks for" % n)
    check(min(over) > -0.1 and max(over) < 20, "and the hour still fits (at most %.1f s to spread)" % max(over))
    check(least(by_artist) > 55 * 60, "the same artist, %.0f min apart at least (60 asked for)" % (least(by_artist) / 60))
    check(least(by_song) > 5.9 * 3600, "the same song, %.1f h apart at least (6 asked for)" % (least(by_song) / 3600))
    check(music.decade(1984) == "80s" and music.decade(2003) == "2000s", "decades")


# ---------------------------------------------------------------- 3

def where(z, x, a: int, n: int = 4000) -> int:
    """How far into z the piece of x that starts at a is found."""
    t = x[a:a + n, 0]
    k = len(z) + n
    return int(np.argmax(np.fft.irfft(np.fft.rfft(z, k) * np.conj(np.fft.rfft(t, k)), k)))


def network(base: str) -> None:
    print("\n3. The network: Playout -> CUE Server -> Nexus, with nobody in between")
    spots = os.path.join(base, "spots")
    os.makedirs(spots)
    for i, s in enumerate((3, 2, 1)):
        sound(os.path.join(spots, "%d.wav" % i), "0.3", s)
    noise = np.random.default_rng(1).normal(0, 0.08, (FS * 60, 2)).astype(np.float32)
    local = np.random.default_rng(2).normal(0, 0.08, (FS * 60, 2)).astype(np.float32)

    class Player(Engine):
        """A Playout that plays noise, so that each sample can be recognised."""
        def __init__(self, x):
            super().__init__(FS)
            self.x, self.limiter = x, False

        def _mix_down(self):
            b = self.x[self.m % len(self.x):][:self.B]
            self._mix[:] = 0.0
            self._mix[:len(b)] = b
            self.m += self.B
            return self._mix

    srv = cue_server.CueServer(os.path.join(base, "srv"), cue_server.CueServerConfig(port=18970, key="secret", text=True,
                                                                                     text_port=18971, http_port=18972))
    check(srv.start(), "the CUE Server opens %s" % srv.error)
    try:
        net.connect("127.0.0.1", 18970, "wrong", "nexus", "X")
        check(False, "a wrong password gets in")
    except net.LinkError:
        check(True, "with a wrong password nobody gets in")

    def station(name, **k):
        c = nexus.NexusConfig(station=name, server="127.0.0.1:18970", key="secret", codec="pcm", cushion=0.8,
                              ads_source=spots, ads_order="sequential", output=C.Output(api=WITHOUT_CARD), **k)
        x = nexus.Nexus(os.path.join(base, name), c)
        x.heard = []
        x.engine.limiter = False
        x.engine.probe = lambda f, b: x.heard.append(b[:, 0].copy())
        return x
    nexus.DIRECT_PORT, keep = 18973, nexus.DIRECT_PORT
    from gimel import network as net_out
    net_out.DIRECT_PORT = 18973
    a, b = station("Madrid", codes="CENTRO"), station("Sevilla", codes="SUR")
    check(a.start()[0], "the first station starts")
    nexus.DIRECT_PORT = 18974
    check(b.start()[0], "the second one too")
    nexus.DIRECT_PORT = keep
    head, mine = Player(noise), Player(local)
    out, direct = NetworkOut(FFMPEG, head), NetworkOut(FFMPEG, mine)
    out.airing = lambda: True
    out.configure(C.Network(active=True, server="127.0.0.1:18970", key="secret", codec="pcm"), "Head")
    direct.configure(C.Network(direct=True), "Madrid local")
    head.open(WITHOUT_CARD)
    mine.open(WITHOUT_CARD)
    check(wait(lambda: a.engine.feed.running and b.engine.feed.running and a.state()["direct"]),
          "both hear the network, and the first one has its Playout on the direct link")
    check(wait(lambda: a.state()["ready"] >= 5.9), "and the spots ready in memory")
    time.sleep(2.0)
    f1 = head.m + 2 * FS + 321
    out.announce("ads", f1, f1 + 4 * FS, "Ads")
    time.sleep(8.5)
    f2 = head.m + 2 * FS + 77
    out.announce("local", f2, f2 + 4 * FS, "Local", "Toledo, madrid")
    time.sleep(8.5)
    za, zb = np.concatenate(a.heard), np.concatenate(b.heard)

    def cut(z, f, what):
        """The sample of z where frame f of the network should be, and whether it is the network there."""
        i = where(z, noise, f - 6000) + 6000
        before = np.abs(z[i - 400:i] - noise[f - 400:f, 0]).max()
        j = i + 4 * FS
        after = np.abs(z[j:j + 400] - noise[f + 4 * FS:f + 4 * FS + 400, 0]).max()
        return i, j, before < 1e-3 and after < 1e-3
    for name, z in (("Madrid", za), ("Sevilla", zb)):
        i, j, good = cut(z, f1, "ads")
        check(good, "%s: the network up to the very sample of the CUE, and again from the one of the rejoin" % name)
        check(z[i:j].min() > 0.05,
              "%s: in between, only spots, from the first sample to the last" % name)
    i, j, good = cut(za, f2, "local")
    k = where(za[i:j], local, int((mine.frame_at(head.wall_at(f2)) + 4000) % len(local)))
    check(good and abs(k - 4000) < FS // 20, "the one it is for, by its name, goes over to its Playout, at the same minute and second "
                                             "(%.0f ms away)" % abs((k - 4000) / 48.0))
    check(np.abs(za[i:j]).min() < 0.3 and np.abs(za[i:i + 400] - noise[f2:f2 + 400, 0]).max() > 0.02,
          "and the network is not heard underneath")
    i = where(zb, noise, f2 - 6000) + 6000
    check(np.abs(zb[i:i + 4 * FS] - noise[f2:f2 + 4 * FS, 0]).max() < 1e-3, "the one it is not for does not break away")
    kinds = [(r["kind"], r["title"]) for r in a.broadcast_log.last]
    check(kinds.count(("cue", "Break CUE")) == 2 and kinds.count(("cue", "Endbreak CUE")) == 2, "it is all in its log")
    srv.by_hand("break", "local", 2.0, "ALL")
    check(wait(lambda: a.engine.where == nexus.LOCAL, 4), "a CUE for everyone reaches whoever obeys, whatever its name")
    check(b.engine.where == nexus.NETWORK, "(the other one has no Playout to go over to, and stays on the network)")
    check(wait(lambda: a.engine.where == nexus.NETWORK, 5), "and it comes back")
    srv.by_hand("break", "local", 1.0, "sur, centro")
    check(wait(lambda: a.engine.where == nexus.LOCAL, 4), "and one for its group, too")
    wait(lambda: a.engine.where == nexus.NETWORK, 5)
    import socket
    with socket.create_connection(("127.0.0.1", 18971)) as s:
        s.sendall(b"break 2\n")
    check(wait(lambda: a.engine.where == nexus.LOCAL, 3) and wait(lambda: a.engine.where == nexus.NETWORK, 5),
          "a plain text CUE from another system: away, and back when its time is up")
    for x in (out, direct, a, b, srv):
        x.close()
    head.close()
    mine.close()


# ---------------------------------------------------------------- 4

def programs(base: str) -> None:
    print("\n4. CUEs inside a .gpa, and changing the configuration while it plays")
    progs, mus = os.path.join(base, "progs"), os.path.join(base, "mus")
    os.makedirs(progs)
    os.makedirs(mus)
    long = sound(os.path.join(base, "long.wav"), "0.2*sin(2*PI*(200+t/10)*t)", 1500)
    for i in range(6):
        sound(os.path.join(mus, "%d.wav" % i), "0.2*sin(2*PI*500*t)", 200 + 7 * i)
    p = program.Program.from_audio(FFMPEG, long, "Night", "Test")
    p.d["cues"] = [{"t": 300.0, "dur": 60.0, "name": "Ads 1"}, {"t": 900.0, "dur": 30.0, "name": "Ads 2"}]
    p.save(os.path.join(progs, "night.gpa"))
    cues = program.cues_of(os.path.join(progs, "night.gpa"))
    check([q["name"] for q in cues] == ["Ads 1", "Ads 2"], "saved and read again with its breaks")
    data = os.path.join(base, "data")
    os.makedirs(data)
    cfg = C.Config()
    cfg.general.songs = mus
    cfg.signals.active = False
    cfg.slots = [C.Slot(name="Night", begin=20, until=22, songs=progs, order="program")]
    lib = Library(data, FFMPEG)
    for o in C.sources(cfg):
        lib.list_files(o, wait=20)
    wait(lambda: lib.pending_count() == 0, 60)
    h20 = datetime(2027, 1, 5, 20).timestamp()
    engine = Engine(FS, simulated=True, t0=h20 - 30)
    e = Playout(cfg, lib, Rotation(""), engine, FFMPEG, broadcast_log=BroadcastLog(""))
    got = []

    class Net:
        def announce(self, kind, f1, f2, name, codes=""):
            got.append((kind, f1, f2, name))
    e.network = Net()
    heard = []
    engine.probe = lambda f, x: heard.append((f, x[:, 0].copy())) if h20 + 595 < engine.wall_at(f) < h20 + 610 else None
    e._start_up()

    def run(until):
        while engine.now() < until:
            e.step()
            engine.advance(3)
    run(h20 + 320)
    check(len(got) == 1 and abs(engine.wall_at(got[0][1]) - h20 - 300) < 0.05 and got[0][2] - got[0][1] == 60 * FS,
          "its first break is announced on its second")
    run(h20 + 600)
    new = cfg.clone()
    new.ads = [C.AdBlock(name="New", minute=12, source=mus, duration=20, jingle=False, silence_before=1, silence_after=1)]
    e.apply_config(new)
    run(h20 + 640)
    z = np.concatenate([x for _, x in heard])
    t = np.arange(len(z)) / FS + engine.wall_at(heard[0][0]) - h20
    # the phase of the tone tells whether a single sample is missing or repeated
    d2 = np.abs(np.diff(z, 2)).max()
    check(d2 < 0.001 and np.abs(z).max() < 0.21 and len(t) > 10 * FS, "the change of configuration is not heard: not one sample jumps")
    run(h20 + 735)
    check(e.current.kind == "spot", "and the block that was added plays in this same hour, with the .gpa on air")
    run(h20 + 1000)
    check(e.current.kind == "program" and len(got) == 3 and abs(engine.wall_at(got[2][1]) - h20 - 900 - 22) < 1.5,
          "then the program goes on, and its second break moves with it")
    e._stop()
    lib.close()


# ---------------------------------------------------------------- 5

def looking_after(base: str) -> None:
    print("\n5. Alerts and the guard")
    told = []
    keep, alerts.send = alerts.send, lambda c, title, text: told.append(title) or []
    a = alerts.Alerts(lambda: C.Alerts(active=True), lambda: "Test FM")
    a.problem("x", "Silence on air", 0.3)
    check(not told, "a hiccup does not warn")
    time.sleep(0.4)
    a.problem("x", "Silence on air", 0.3)
    a.problem("x", "Silence on air", 0.3)
    check(wait(lambda: len(told) == 1, 3) and "Test FM" in told[0], "if it lasts, one message, and just one")
    a.ok("x")
    check(wait(lambda: len(told) == 2, 3), "and another when it is over")
    alerts.send = keep
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    guard.BEAT = 0.1

    def beat(**k):
        with open(os.path.join(base, guard.FILE), "w", encoding="utf-8") as fh:
            json.dump(dict({"pid": p.pid, "t": time.time(), "on_air": True, "closed": False}, **k), fh)
    opened = []
    keep2, subprocess.Popen = subprocess.Popen, lambda *x, **k: opened.append(x[0])
    try:
        beat(closed=True)
        check(guard.watch(base) == 0 and not opened, "closed properly: the guard leaves too")
        beat()
        p.kill()
        p.wait()
        guard.watch(base)
        check(len(opened) == 1 and "--data" in opened[0] and os.path.exists(os.path.join(base, "resume_broadcast")),
              "dead on air: it opens it again, to go back on air")
    finally:
        subprocess.Popen = keep2
    d = cue_server.parse_text
    check(d("break 60")["duration"] == 60 and d("local 3600 MADRID, SUR")["codes"] == "MADRID, SUR"
          and d('{"evento":"endbreak"}')["event"] == "endbreak" and d("hello") is None, "plain text CUEs are understood")


# ---------------------------------------------------------------- 6

def traffic_(base: str) -> None:
    print("\n6. Traffic: campaigns shared out among the breaks")
    from datetime import date, timedelta
    from gimel import traffic
    os.makedirs(os.path.join(base, "s"))
    for name, s in (("bank1", 20), ("bank2", 20), ("shop", 15), ("bar", 10), ("last", 10)):
        sound(os.path.join(base, "s", name + ".wav"), "0.1*sin(2*PI*300*t)", s)
    cfg = C.Config()
    cfg.ads = [C.AdBlock(name="Ads", minute=m, duration=60, order="traffic") for m in (20, 50)]
    C.save(cfg, os.path.join(base, "config.json"))
    lib = Library(base, FFMPEG)
    t = traffic.Traffic(base, lib)

    def camp(name, **k):
        return traffic.Campaign(name=name, advertiser=name, source=os.path.join(base, "s", name + ".wav"), **k)
    c = traffic.TrafficConfig(campaigns=[camp("bank1", sector="bank", plays=12), camp("bank2", sector="Bank", plays=12),
                                         camp("shop", plays=48), camp("bar", begin=20, until=2, plays=6),
                                         camp("last", plays=6, position="last"), camp("gone", plays=3)])
    t.save_config(c)
    day = date.today() + timedelta(days=1)
    breaks, out = t.plan(day)
    n = {}
    for b in breaks:
        for x in b.items:
            n.setdefault(x[0].name, []).append(b.hour)
    check(len(breaks) == 48 and {k: len(v) for k, v in n.items()} == {"bank1": 12, "bank2": 12, "shop": 48, "bar": 6, "last": 6},
          "each one with the plays it asked for")
    check(all(b.used <= 60.05 for b in breaks) and not any({"bank1", "bank2"} <= {x[0].name for x in b.items} for b in breaks),
          "no break goes over, and the two banks never meet")
    check(all(h >= 20 or h < 2 for h in n["bar"]) and max(b - a for a, b in zip(sorted(n["bank1"]), sorted(n["bank1"])[1:])) <= 3,
          "at their hours, and well spread over the day")
    check(all(b.items[-1][0].name == "last" for b in breaks if any(x[0].name == "last" for x in b.items)),
          "the one that asked for the last place has it")
    check([(x[0].name, x[1]) for x in out] == [("gone", 3)], "and the one whose spot is missing is reported")
    t.write(2)
    from gimel import logs
    f = logs.break_file(t.folder, datetime(day.year, day.month, day.day, 10).timestamp(), 20)
    from gimel.library import read_playlist
    check(f and read_playlist(f) == [x[1] for b in breaks if (b.hour, b.minute) == (10, 20) for x in b.items],
          "the Playout finds the list of each break")
    log = BroadcastLog(os.path.join(base, "log"))
    when = datetime(day.year, day.month, day.day, 9).timestamp()
    for k in range(3):
        log.write(when + k * 60, "spot", "Shop", "", 15.0, "", os.path.join(base, "s", "shop.wav"))
    r = {x["campaign"]: x for x in t.report(log, day, day)}
    check(r["shop"]["due"] == 48 and r["shop"]["aired"] == 3 and r["bank1"]["aired"] == 0, "the report: what was due and what was aired")
    lib.close()


# ---------------------------------------------------------------- 7

def link_and_monitor(base: str) -> None:
    print("\n7. Link, Monitor and Control")
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from gimel import control, link, monitor, remote
    dull = C.Output(api=WITHOUT_CARD)
    tone_ = sound(os.path.join(base, "t.wav"), "0.3*sin(2*PI*700*t)", 60)
    a = link.Link(os.path.join(base, "a"), link.LinkConfig(name="Studio", role="wait", port=18980, key="k", input="-",
                                                           output=dull, live=True))
    b = link.Link(os.path.join(base, "b"), link.LinkConfig(name="Remote", address="127.0.0.1", port=18980, key="k",
                                                           url=tone_, output=dull))
    for x in (a, b):
        x.engine.limiter = False
    check(a.start()[0] and b.start()[0], "the two ends start")
    got = []
    a.engine.probe = None
    a.engine.taps.append(lambda x: got.append(x[:, 0].copy()))
    check(wait(lambda: a.engine.feed.running, 15), "they find each other")
    time.sleep(2)
    z = np.concatenate(got[-60:])
    f = np.argmax(np.abs(np.fft.rfft(z * np.hanning(len(z))))) * FS / len(z)
    check(abs(f - 700) < 3 and 0.1 < np.abs(z).max() < 0.35, "what goes in at one end comes out at the other (%.0f Hz)" % f)
    r = subprocess.run([FFMPEG, "-v", "error", "-i", "http://127.0.0.1:%d/live.wav" % link.LIVE_PORT, "-t", "1", "-f", "s16le",
                        "-"], capture_output=True, timeout=30)
    check(len(r.stdout) >= FS * 4 * 0.9 and np.abs(np.frombuffer(r.stdout, "<i2")).max() > 2000, "and the Playout can take it")
    a.close()
    b.close()

    mute = {"on": False, "down": False}
    mp3 = os.path.join(base, "t.mp3")
    subprocess.run([FFMPEG, "-v", "error", "-i", tone_, "-t", "1", "-b:a", "64k", mp3], check=True)
    quiet = os.path.join(base, "q.mp3")
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1", "-b:a", "64k", quiet],
                   check=True)
    with open(mp3, "rb") as fh, open(quiet, "rb") as fq:
        parts = {False: fh.read(), True: fq.read()}

    class Radio(BaseHTTPRequestHandler):
        def do_GET(self):
            if mute["down"]:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.end_headers()
            try:
                while not mute["down"]:
                    self.wfile.write(parts[mute["on"]])
                    time.sleep(0.9)
            except OSError:
                pass

        def log_message(self, *_):
            pass
    radio = ThreadingHTTPServer(("127.0.0.1", 18981), Radio)
    radio.daemon_threads = True
    threading.Thread(target=radio.serve_forever, daemon=True).start()
    told = []
    keep, alerts.send = alerts.send, lambda c, title, text: told.append(title) or []
    remote.PORTS["monitor"] = 18982
    m = monitor.Monitor(os.path.join(base, "m"), monitor.MonitorConfig(control_key="ck", targets=[monitor.Target(
        name="My radio", url="http://127.0.0.1:18981/", down_after=4, silence_after=3, quality=False)]))
    check(wait(lambda: m.listeners[0].state == "ok", 20), "the Monitor hears the station")
    c = control.Control(os.path.join(base, "c"), control.ControlConfig(machines=[control.Machine(
        name="Mon", kind="monitor", address="127.0.0.1:18982", key="ck")]))
    check(wait(lambda: c.machines[0].alive and c.machines[0].state["targets"][0]["state"] == "ok", 10),
          "and Control sees the Monitor")
    mute["on"] = True
    check(wait(lambda: m.listeners[0].state == "silence", 20) and wait(lambda: any("silent" in x for x in told), 5),
          "silence: it warns")
    mute["on"] = False
    check(wait(lambda: m.listeners[0].state == "ok", 20), "the sound is back")
    mute["down"] = True
    check(wait(lambda: m.listeners[0].state == "down", 30) and wait(lambda: any("down" in x for x in told), 5),
          "the stream is down: it warns")
    check([x["state"] for x in m.events] == ["silence"], "and it keeps the history")
    c.close()
    m.close()
    radio.shutdown()
    alerts.send = keep


# ---------------------------------------------------------------- 8

def exchange_(base: str) -> None:
    print("\n8. Producer: a program goes to another computer and comes back")
    from gimel import exchange
    exchange.PORT = 18990
    studio, home = os.path.join(base, "studio"), os.path.join(base, "home")
    os.makedirs(studio)
    wav = sound(os.path.join(base, "b.wav"), "0.2*sin(2*PI*400*t)", 30)
    p = program.Program.from_audio(FFMPEG, wav, "Night", "Test", moments=[{"id": "001", "t": 5.0, "dur": 6.0, "voice": None}])
    p.save(os.path.join(studio, "night.gpa"))
    s = exchange.Share(lambda: "Studio")
    arrived = []
    s.on_program = lambda path, who: arrived.append((os.path.basename(path), who))
    s.configure(exchange.Sharing(active=True, folder=studio, key="abc"))
    r = exchange.Remote("127.0.0.1", "abc", "Home")
    x = r.programs()
    check([(q["name"], q["moments"], q["recorded"]) for q in x] == [("night.gpa", 1, 0)], "the other computer sees the program")
    path = r.get("night.gpa", home)
    q = program.Program.open(FFMPEG, path)
    check(abs(q.dur - 30) < 0.01, "and brings it over")
    q.set_voice("001", 0.3 * np.sin(np.arange(FS * 3) / 20.0).astype(np.float32), 0.0)
    q.save()
    r.put(path)
    back = exchange.programs_in(studio)
    check(back[0]["recorded"] == 1 and arrived == [("night.gpa", "Home")] and
          os.path.exists(os.path.join(studio, "night.previous.gpa")), "it comes back with its voice track, and the old one is kept")
    for bad in ("../x.gpa", "x.exe"):
        try:
            fake = os.path.join(base, os.path.basename(bad))
            shutil.copy(path, fake)
            exchange._send_file(r.conn, fake, "put") if bad.endswith("exe") else r.conn.send({"type": "get", "name": bad})
            r._wait(("nothing",), 5)
            check(False, "%s gets through" % bad)
        except net.LinkError as e:
            check("program" in str(e), "it will not touch %s (%s)" % (bad, e))
    r.close()
    s.close()


# ---------------------------------------------------------------- 9

def by_hand(base: str) -> None:
    print("\n9. Slots in manual and live assist")
    mus = os.path.join(base, "mus")
    os.makedirs(mus)
    os.makedirs(os.path.join(base, "data"))
    for i in range(14):
        sound(os.path.join(mus, "s%02d.wav" % i), "0.2*sin(2*PI*%d*t)" % (300 + 20 * i), 100 + 3 * i)
    signal = sound(os.path.join(base, "signal.wav"), "0.2*sin(2*PI*1000*t)", 6)
    cfg = C.Config()
    cfg.general.songs = mus
    cfg.signals.generic = signal
    cfg.slots = [C.Slot(name="Hand", begin=18, until=19, songs=mus, mode="manual"),
                 C.Slot(name="Assist", begin=19, until=20, songs=mus, mode="assist"),
                 C.Slot(name="Hand 2", begin=21, until=23, songs=mus, mode="manual", time_signal=False)]
    cfg.ads = [C.AdBlock(name="Ads", begin=18, until=19, minute=30, source=mus, content="filler", filler_source=mus, duration=30,
                         jingle=False, silence_before=1, silence_after=1)]
    lib = Library(os.path.join(base, "data"), FFMPEG)
    for o in C.sources(cfg):
        lib.list_files(o, wait=20)
    wait(lambda: lib.pending_count() == 0, 60)
    h = datetime(2027, 1, 5, 18).timestamp()
    engine = Engine(FS, simulated=True, t0=h + 60)
    e = Playout(cfg, lib, Rotation(""), engine, FFMPEG, broadcast_log=BroadcastLog(""))
    loud = []                                             # (time, whether it sounds)
    engine.probe = lambda f, x: loud.append((engine.wall_at(f), float(np.abs(x).max()) > 0.01))

    def run(until):
        while engine.now() < until:
            e.step()
            engine.advance(3)

    def songs():
        return [x for x in e.history if getattr(x, "kind", "") == "song"]

    def sounds(a, b):
        z = [y for t, y in loud if a <= t < b]
        return sum(z) / max(1, len(z))
    e._start_up()
    run(h + 90)
    first = songs()[0]
    check(len(songs()) == 1 and e._take_snapshot()["mode"] == "manual", "manual: on going on air, the first song plays")
    run(h + 300)
    end = first.t_start + first.track.length
    check(len(songs()) == 1 and e.waiting and sounds(end - 3, end - 0.5) == 1 and sounds(end + 0.5, h + 300) == 0,
          "it plays to its very end and then it waits")
    check((engine.m - engine.f_sound) / FS < 1, "and the silence detector does not count that silence")
    t = engine.now()
    e.skip()
    run(t + 5)
    check(len(songs()) == 2 and 0 < songs()[1].t_start - t < 0.6 and not e.waiting, "Next: the next one comes in at once (%.2f s)"
          % (songs()[1].t_start - t))
    run(t + 30)
    t = engine.now()
    e.skip()
    run(t + 10)
    check(len(songs()) == 3 and songs()[2].t_start - t < 1.5, "Next in the middle of a song goes over to the following one")
    e.apply_config(cfg)
    run(h + 1000)
    check(len(songs()) == 3 and e.waiting, "and waits again, also after saving the configuration")
    e.apply_config(cfg)
    run(h + 1030)
    check(len(songs()) == 3 and e.waiting, "saving while it waits does not let anything in")
    run(h + 1900)
    block = [x for x in e.history if type(x).__name__ == "BlockAnchor"]
    check(len(block) == 1 and abs(block[0].t + 1 - h - 1800) < 1.1 and len(songs()) == 3 and e.waiting,
          "the ads go out at their time, and after them it keeps waiting")
    e.skip()
    run(h + 1910)
    check(len(songs()) == 4, "until somebody presses Next")
    run(h + 3620)
    sig = [x for x in e.history if getattr(x, "kind", "") == "time_signal"]
    check(len(sig) == 1 and abs(sig[0].t_start - h - 3600) < 0.01, "the time signal, on the hour")
    n = len(songs())
    run(h + 4200)
    check(len(songs()) - n >= 4 and sounds(h + 3610, h + 4200) > 0.99, "live assist: it goes on by itself")
    e.hold()
    run(h + 4202)
    check(e.stop_after, "asked to stop after this one")
    n = len(songs())
    run(h + 4500)
    check(len(songs()) == n and e.waiting, "it stops when it ends")
    e.skip()
    n = len(songs())
    run(h + 4900)
    check(len(songs()) >= n + 3 and not e.stop_after, "and with Next it goes on by itself again")
    e.hold()
    run(h + 7190)
    check(e.waiting, "(stopped again)")
    run(h + 7800)
    check(sounds(h + 7207, h + 7800) > 0.99, "a slot in automatic starts again by itself, whoever was there")
    run(h + 11200)
    check(e.waiting and sounds(h + 11100, h + 11200) == 0, "into a manual hour with no signal, it waits after the last song")
    run(h + 14390)
    e.skip()
    run(h + 14540)
    last = songs()[-1]
    end = last.t_start + last.track.length
    check(h + 14390 < last.t_start < h + 14391 and sounds(h + 14391, end - 0.5) == 1 and sounds(end + 0.5, h + 14540) == 0 and e.waiting,
          "and a song that is playing at the top of the hour is not cut")
    e.unattended = True
    run(h + 14900)
    check(sounds(h + 14545, h + 14900) > 0.98, "with nobody there (the backup), it does not wait")
    e._stop()
    lib.close()
    C.save(cfg, os.path.join(base, "data", "config.json"))
    out = os.path.join(base, "hour.mp3")
    main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
    r = subprocess.run([sys.executable, main_py, "--data", os.path.join(base, "data"), "--prerecord", out, "--date", "2027-01-05",
                        "--from-hour", "18"], capture_output=True, text=True)
    check(r.returncode == 0 and abs(measure(out) - 3600) < 0.5, "a manual hour can be pre-recorded from the command line, whole")


# ---------------------------------------------------------------- 10

def requests_(base: str) -> None:
    print("\n10. The rundown, edited by hand while on air")
    mus, out = os.path.join(base, "mus"), os.path.join(base, "out")
    for d in (mus, out, os.path.join(base, "data")):
        os.makedirs(d)
    for i in range(30):
        sound(os.path.join(mus, "s%02d.wav" % i), "0.2*sin(2*PI*%d*t)" % (300 + 20 * i), 150 + 5 * i)
    asked = sound(os.path.join(out, "asked.wav"), "0.2*sin(2*PI*700*t)", 200)
    long_one = sound(os.path.join(out, "long.wav"), "0.2*sin(2*PI*800*t)", 1000)
    huge = sound(os.path.join(out, "huge.wav"), "0.2*sin(2*PI*900*t)", 2500)
    signal = sound(os.path.join(base, "signal.wav"), "0.2*sin(2*PI*1000*t)", 6)
    cfg = C.Config()
    cfg.general.songs = mus
    cfg.signals.generic = signal
    cfg.ads = [C.AdBlock(name="Ads", minute=30, source=mus, content="filler", filler_source=mus, duration=30, jingle=False,
                         silence_before=1, silence_after=1)]
    lib = Library(os.path.join(base, "data"), FFMPEG)
    for o in C.sources(cfg):
        lib.list_files(o, wait=20)
    wait(lambda: lib.pending_count() == 0, 60)
    h = datetime(2027, 1, 5, 18).timestamp()
    engine = Engine(FS, simulated=True, t0=h + 60)
    e = Playout(cfg, lib, Rotation(""), engine, FFMPEG, broadcast_log=BroadcastLog(""))
    loud = []
    engine.probe = lambda f, x: loud.append((engine.wall_at(f), float(np.abs(x).max()) > 0.01))

    def run(until):
        while engine.now() < until:
            e.step()
            engine.advance(3)

    def come():
        return [os.path.basename(c.track.path) for c in e._to_come()]

    def played(path):
        return [x for x in e.history if getattr(x, "track", None) is not None and x.track.path == path]
    e._start_up()
    run(h + 100)
    before = come()
    e.request(asked)
    e.step()
    check(come()[0] == before[0], "a file nobody had analysed does not stop anything")
    wait(lambda: lib.known(asked) is not None, 20)
    time.sleep(0.6)
    run(h + 102)
    e.step()
    check(come()[0] == "asked.wav" and come()[1] == before[0], "and as soon as it is known, it goes the next one")
    a, b, c = come()[1:4]
    e.move(os.path.join(mus, c), -1)
    e.step()
    check(come()[:4] == ["asked.wav", a, c, b], "one is moved up")
    e.remove(os.path.join(mus, a))
    e.step()
    check(come()[:3] == ["asked.wav", c, b] and a not in come(), "one is taken out, and it does not come back in this hour")
    e.move(os.path.join(mus, b), before=asked)
    e.step()
    check(come()[:3] == [b, "asked.wav", c], "one is dragged to another place")
    rows = e._take_snapshot()["rundown"]
    check(any(r.get("edit") and r["remark"].startswith("request") or "petici" in r["remark"] for r in rows), "the rundown says which one was asked for")
    block = h + 1800 - 1
    run(h + 1200)
    got = [os.path.basename(x.track.path) for x in e.history if getattr(x, "kind", "") == "song"]
    check(got[1:4] == [b, "asked.wav", c], "and they go on air in that order")
    x = played(asked)[0]
    check(abs(x.dur - x.track.length) < 21 and not x.remark.startswith("cut"), "the request, whole")
    lib.track(long_one, urgent=True), lib.track(huge, urgent=True)
    wait(lambda: lib.known(long_one) is not None and lib.known(huge) is not None, 30)
    e.request(long_one)
    run(h + 1205)
    check(next(c for c in e._to_come() if c.track.path == long_one).t_start > h + 1800, "one that does not fit before the ads goes after them")
    run(h + 1900)
    ads = [x for x in e.history if type(x).__name__ == "BlockAnchor"]
    check(len(ads) == 1 and abs(ads[0].t - block) < 1.5, "the ads go out at their time")
    check(len(played(long_one)) == 1 and 0 < played(long_one)[0].t_start - h - 1800 < 40, "and right after them, it plays")
    run(h + 3300)
    e.request(huge, "queue")
    run(h + 3620)
    sig = [x for x in e.history if getattr(x, "kind", "") == "time_signal"]
    check(len(sig) == 1 and abs(sig[0].t_start - h - 3600) < 0.01, "the time signal, on the hour")
    check(len(played(huge)) == 1 and played(huge)[0].t_start - h - 3600 < 10,
          "one that is longer than any gap goes at the beginning of one")
    z = [y for t, y in loud if h + 65 <= t < h + 1795]
    check(sum(z) / len(z) > 0.995, "and not a hole was heard in all that")
    check(not e.requests, "nothing is left pending")
    e._stop()
    k = e.plan
    e.request(asked)
    e.step()
    e._t_preview = 0
    e.step()
    check(come()[0] == "asked.wav" and k is e.plan, "it can also be prepared before going on air")
    lib.close()


def measure(path: str) -> float:
    import re
    t = subprocess.run([FFMPEG, "-i", path, "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr
    x = re.findall(r"time=(\d+):(\d+):([\d.]+)", t)
    return int(x[-1][0]) * 3600 + int(x[-1][1]) * 60 + float(x[-1][2]) if x else 0.0


def main() -> int:
    base = tempfile.mkdtemp(prefix="gimel-v14-")
    try:
        only = sys.argv[1:]
        for i, f in enumerate((old_data, lambda b: clocks(), network, programs, looking_after, traffic_, link_and_monitor, exchange_, by_hand, requests_)):
            if only and str(i + 1) not in only:
                continue
            d = os.path.join(base, str(i))
            os.makedirs(d)
            f(d)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("\n" + ("ALL GOOD" if not failures else "%d FAILED:\n  %s" % (len(failures), "\n  ".join(failures))))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
