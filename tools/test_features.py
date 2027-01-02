# -*- coding: utf-8 -*-
"""
Test of the live features other than the aux lists: silence detector, a list's own output, network join, imported
logs, proof of play, recordings with ingest, air logger, backup (mirror playout) and intro marks.

All without a card and without hearing anything (simulated engine, fake servers).

    python tools/test_features.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimel import config as C                                                   # noqa: E402
from gimel import logs, paths                                                   # noqa: E402
from gimel.certificate import certificate_html                                  # noqa: E402
from gimel.sources import LiveSource, MemorySource                              # noqa: E402
from gimel.recordings import Recordings                                         # noqa: E402
from gimel.marks import Marks                                                   # noqa: E402
from gimel.engine import Voice                                                  # noqa: E402
from gimel.planner import AudioAnchor, Planner, top_of_hour                     # noqa: E402
from gimel.broadcast_log import BroadcastLog                                    # noqa: E402
from gimel.backup import Backup                                                 # noqa: E402
from test_aux_lists import FS, LEVEL_AUX, Bank, check, write_tone, FAILURES  # noqa: E402

FFMPEG = paths.find_ffmpeg()


def wait(cond, seconds=20.0) -> bool:
    limit = time.monotonic() + seconds
    while not cond() and time.monotonic() < limit:
        time.sleep(0.05)
    return cond()


def duration_of(path: str) -> float:
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", path, "-f", "null", "-"], capture_output=True, text=True,
                       errors="replace")
    import re
    t = re.findall(r"time=(\d+):(\d+):([\d.]+)", r.stderr)
    if not t:
        return 0.0
    h, m, s = t[-1]
    return int(h) * 3600 + int(m) * 60 + float(s)


class EmptySupplier:
    def queue(self, *a, **k):
        return []

    def cycle(self, *a):
        return []

    def track(self, path):
        return None

    def pending(self, source):
        return False


def main() -> int:
    from gimel.library import Library
    base = tempfile.mkdtemp(prefix="gimel-func-")
    try:
        audios = os.path.join(base, "audios")
        emergency = os.path.join(base, "emergency")
        os.makedirs(audios)
        os.makedirs(emergency)
        for i in range(3):
            write_tone(os.path.join(emergency, "reserva %d.wav" % i), 6.0, 300 + 100 * i)
        length = os.path.join(audios, "largo.wav")
        write_tone(length, 10.0, 440)
        data = os.path.join(base, "datos")
        os.makedirs(data)
        bib = Library(data, FFMPEG)
        for r in [length] + [os.path.join(emergency, f) for f in os.listdir(emergency)]:
            bib.track(r, urgent=True)
        wait(lambda: bib.pending_count() == 0, 60)

        # ------------------------------------------------------------------ 1
        print("\n1. Silence detector: the main broadcast goes mute, the emergency list comes in, "
              "then withdraws")
        k = Bank(data, bib)
        cfg = C.Config()
        cfg.silence.active = True
        cfg.silence.seconds = 4.0
        cfg.silence.cycle = 2.0
        cfg.silence.source = emergency
        k.aux.cfg = lambda: cfg
        k.engine.commands.clear()  # away with the 600 s main broadcast of the bench (still in the queue)
        short = np.zeros((FS * 3, 2), dtype=np.float32)
        short[:, 0] = 0.25
        k.engine.order("voice", Voice(MemorySource(short), k.engine.m))
        k.run(6.0)
        check(not k.aux._emergency, "after 3 s of silence it does not trigger yet")
        k.run(2.5)
        check(k.aux._emergency, "after ~4 s of silence the emergency list comes in")
        check(k.segment(k.now() - 1.0, k.now())[:, 1].min() > 0.3 * LEVEL_AUX, "and it plays")
        cycle = np.zeros((FS * 30, 2), dtype=np.float32)
        cycle[:, 0] = 0.25
        k.engine.order("voice", Voice(MemorySource(cycle), k.engine.m))
        k.run(1.0)
        check(k.aux._emergency, "with the main broadcast back, it waits a little before withdrawing")
        k.run(5.0)                                     # 2 s of wait + 2 s of fade, and some slack
        check(not k.aux._emergency and k.segment(k.now() - 1.0, k.now())[:, 1].max() < 1e-4,
              "it fades away when the main broadcast is back")

        # ------------------------------------------------------------------ 2
        print("\n2. A list on its own card (desk channel): not on the broadcast")
        k = Bank(data, bib)
        k.playout.on_air = False
        k.action(action="add", entries=2, paths=[length])
        k.action(action="settings", entries=2, fields={"output": "Windows WASAPI|Mesa canal 3"})
        k.action(action="play", entries=2)
        own = k.aux._outputs["Windows WASAPI|Mesa canal 3"][0]
        peaks = []
        own.probe = lambda f, buf: peaks.append(np.abs(buf).max(axis=0))
        for _ in range(int(3.0 * FS / 1024)):
            k.aux.step()
            k.engine.advance()
            own.advance()
        check(max(p[1] for p in peaks[20:]) > 0.3 * LEVEL_AUX, "it plays on its card even off air")
        check(k.segment(0.0, k.now())[:, 1].max() < 1e-4, "and not on the broadcast's")

        # ------------------------------------------------------------------ 3
        print("\n3. Network join: the live feed does not get ahead and lasts exactly")
        ramp = os.path.join(audios, "rampa.wav")
        n = FS * 10
        import wave
        x = np.zeros((n, 2))
        x[:, 0] = x[:, 1] = np.linspace(0.0, 0.5, n)      # the level tells which second it is at
        with wave.open(ramp, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(FS)
            w.writeframes((x * 32767).astype("<i2").tobytes())
        f = LiveSource(FFMPEG, ramp, 3.0, FS)
        f.prepare()
        wait(lambda: f.received >= n, 10)
        first = f.read(1024, True)
        check(first[:, 0].mean() > 0.4,
              "prepared beforehand, the latest audio comes in (level %.2f of 0.5)" % first[:, 0].mean())
        total = len(first)
        while not f.exhausted:
            total += len(f.read(4096, False))
        f.close()
        check(total == 3 * FS, "it gives exactly 3 s (%d frames), even if the feed ends before" % total)
        cfg = C.Config()
        ev = C.Event(name="Informativo de la cadena", minute=30, kind="network",
                     network="http://cadena.example/directo", duration=600.0)
        cfg.events = [ev]
        h0 = top_of_hour(time.time()) + 3600
        plan = Planner(cfg, EmptySupplier()).plan_hour(h0, fill=False)
        a = next((b for b in plan.blocks if isinstance(b, AudioAnchor) and b.category == "event"), None)
        check(a is not None and abs(a.t - (h0 + 1800)) < 1e-6 and abs(a.dur - 600) < 1e-6
              and a.pieces[0].kind == "network" and a.pieces[0].plays == 600.0,
              "in the rundown: at half past, exactly 600 s, cut at the end")

        # ------------------------------------------------------------------ 4
        print("\n4. Imported logs (music per hour, ads per break)")
        carts = os.path.join(base, "carts")
        os.makedirs(carts)
        for name in ("004512 Cuna Ferreteria.wav", "004513 Cuna Panaderia.wav", "Artista - Cancion.wav"):
            write_tone(os.path.join(carts, name), 1.0, 500)
        today = date.today()
        export = os.path.join(base, "MM%s.TXT" % today.strftime("%Y%m%d"))
        with open(export, "w", encoding="cp1252") as fh:
            fh.write("; exportado por el planificador\n")
            fh.write("14:00:05;M;%s;Artista - Cancion;210\n" % os.path.join(carts, "Artista - Cancion.wav"))
            fh.write("14:03:35;M;Artista - Cancion.wav;Otra vez por nombre\n")
            fh.write("15:00:00|004512|CUNA FERRETERIA|20\n")
            fh.write("15:00:20|004513|CUNA PANADERIA|20\n")
            fh.write("15:00:40|999999|NO EXISTE|20\n")
        target = os.path.join(base, "logs")
        text = logs.import_file(export, target, "music", None, carts)
        hour14 = os.path.join(target, logs.hour_file_name(today, 14))
        hour15 = os.path.join(target, logs.hour_file_name(today, 15))
        from gimel.library import read_playlist
        check(os.path.isfile(hour14) and len(read_playlist(hour14)) == 2, "hour 14: two songs (%s)" % text)
        check(os.path.isfile(hour15) and [os.path.basename(r)[:6] for r in read_playlist(hour15)] == ["004512", "004513"],
              "hour 15: carts 004512 and 004513 by number")
        h14 = datetime.combine(today, datetime.min.time()).timestamp() + 14 * 3600
        fr = C.Slot(songs=target, order="rundown")
        r = Planner.slot_for_hour(fr, h14)
        check(r.songs == hour14 and r.order == "sequential", "a slot with logs plays the list of its "
                                                             "hour")
        check(Planner.slot_for_hour(fr, h14 + 5 * 3600).songs == "", "no log for that hour: empty (falls back "
                                                                     "to the general programming)")
        logs.import_file(export, target, "ads", None, carts)
        cutoff = os.path.join(target, logs.break_file_name(today, 15, 0))
        check(os.path.isfile(cutoff) and len(read_playlist(cutoff)) == 2, "ads: the 15:00 break with its two spots")

        # ------------------------------------------------------------------ 5
        print("\n5. Proof of play")
        reg = BroadcastLog(os.path.join(base, "registro"))
        yesterday = datetime.now() - timedelta(days=1)
        for i in range(3):
            reg.write(yesterday.timestamp() + i * 60, "spot", "Cuña Ferretería", "", 20.0, "", "004512.wav")
        reg.write(time.time(), "spot", "Cuña Panadería", "", 20.0, "", "004513.wav")
        reg.write(time.time(), "song", "Una canción", "Artist", 200.0, "", "c.mp3")
        h = certificate_html(reg, yesterday.date(), date.today(), "", "Radio Prueba")
        check(h.count("<tr><td>") == 4 + 2, "four plays and two spots in the summary (without "
                                            "the song)")
        h = certificate_html(reg, yesterday.date(), date.today(), "ferreter", "Radio Prueba")
        check("Panader" not in h and h.count("Cuña Ferretería") == 4, "filtered, only the hardware store")

        # ------------------------------------------------------------------ 6
        print("\n6. Scheduled recording of a correspondent, with ingest into an aux list")
        k = Bank(data, bib)
        cfg = C.Config()
        now = datetime.now()
        g = C.Recording(name="Corresponsal", hour=now.hour, minute=now.minute, second=0,
                        duration=(now.second + 4) / 60.0, decoder="url", url=length,
                        folder=os.path.join(base, "recordings"), entries=2)
        cfg.recordings = [g]
        gr = Recordings(FFMPEG, k.engine, lambda: cfg, k.aux, None)
        gr.step(time.time())
        check(len(gr.in_progress) == 1, "it starts by itself on time (opened halfway: it records "
                                        "what is left)")
        wait(lambda: (gr.step(time.time()) or not gr.in_progress), 20)
        done = gr.finished[-1] if gr.finished else None
        check(done is not None and not done[3] and os.path.getsize(done[2]) > 1024,
              "recorded file: %s" % (os.path.basename(done[2]) if done else "-"))
        check(len(k.aux.lists[1].elements) == 1 and k.aux.lists[1].elements[0].path == done[2],
              "and it went into aux list 2")
        gr.step(time.time())
        check(not gr.in_progress, "it is not repeated within the same hour")

        print("\n7. Air logger: what goes on air, one file per hour")
        cfg.recordings = []
        cfg.logger = C.Logger(active=True, folder=os.path.join(base, "logger"), bitrate=64)
        k.engine.is_open = lambda: True
        gr.step(time.time())
        check(gr.logger is not None, "it starts recording")
        k.engine.advance(int(3.0 * FS / 1024))
        file = gr.logger[1].target
        gr.close()
        d = duration_of(file)
        check(abs(d - 3.0) < 0.2, "%s with %.2f s (the 3 s that went out)" %
              (os.path.relpath(file, cfg.logger.folder), d))
        k.engine.taps.remove(gr._tap)

        # ------------------------------------------------------------------ 8
        print("\n8. Backup (mirror playout) against a fake main one")
        main_air = {"on_air": True, "alive": True, "config": C.to_dict(C.Config(station="Radio Principal"))}

        class Main(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if not main_air["alive"]:
                    self.connection.close()
                    return
                d = {"on_air": main_air["on_air"]} if self.path == "/api/state" else {"config": main_air["config"]}
                body = json.dumps(d).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Main)
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        class FakeCore:
            def __init__(self):
                self.cfg = C.Config(station="Backup")
                self.cfg.backup = C.Backup(active=True, main_air="127.0.0.1:%d" % srv.server_port, wait=3.0)
                self.playout = type("E", (), {"on_air": False})()
                self.broadcast_log = BroadcastLog("")
                self.saved = 0

            def start_up(self):
                self.playout.on_air = True
                return True, ""

            def stop(self):
                self.playout.on_air = False

            def save_config_dict(self, d):
                self.cfg = C.from_dict(C.Config, d)
                self.saved += 1

        nf = FakeCore()
        rs = Backup(nf)
        rs.step()
        check(rs.alive and not nf.playout.on_air, "the main one is on air: the backup waits")
        check(nf.cfg.station == "Radio Principal" and nf.cfg.backup.active,
              "and copies its programming (without touching its own backup configuration)")
        main_air["alive"] = False
        rs.step()
        check(not nf.playout.on_air, "the main one stops answering: it still waits")
        rs._t_ok -= 3.5
        rs.step()
        check(nf.playout.on_air and rs.takeover, "once the wait is over, it takes over")
        main_air["alive"] = True
        rs.step()
        check(not nf.playout.on_air and not rs.takeover, "the main one is back: the backup steps "
                                                         "aside")
        srv.shutdown()

        # ------------------------------------------------------------------ 9
        print("\n9. Intro marks")
        m = Marks(os.path.join(data, "marks.json"))
        m.set_intro(length, 7.34)
        check(abs(Marks(os.path.join(data, "marks.json")).intro(length) - 7.3) < 1e-9, "saved and read again")
        m.set_intro(length, 0)
        check(m.intro(length) == 0.0, "and removed")
        bib.close()
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("\n%s" % ("ALL GOOD" if not FAILURES else "%d FAILURES" % len(FAILURES)))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
