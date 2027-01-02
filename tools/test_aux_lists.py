# -*- coding: utf-8 -*-
"""
Test of the aux lists, the cart wall and the level of the main broadcast, with the engine simulated (no card,
nothing heard) and synthetic audio.

A trick to measure: the "main broadcast" plays only on the LEFT channel and everything aux only on the RIGHT. That
way the mix shows separately how much the main one is ducked and when each aux comes in and goes out.

    python tools/test_aux_lists.py
"""

import os
import shutil
import sys
import tempfile
import time
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gimel import aux_lists as aux_module                   # noqa: E402
from gimel import paths                                     # noqa: E402
from gimel.aux_lists import Aux                             # noqa: E402
from gimel.library import Library                           # noqa: E402
from gimel.config import Config                             # noqa: E402
from gimel.cue import NowPlaying                            # noqa: E402
from gimel.sources import MemorySource                      # noqa: E402
from gimel.engine import MAIN_GROUP, SYSTEM, Engine, Voice  # noqa: E402

FS = 48000
B = Engine.B
LEVEL_MAIN = 0.25
LEVEL_AUX = 0.5


def write_tone(path: str, seconds: float, hz: float, level: float = LEVEL_AUX) -> None:
    """A tone on the right channel only, with a 20 ms rise and an abrupt end."""
    n = int(seconds * FS)
    t = np.arange(n) / FS
    x = level * np.sin(2 * np.pi * hz * t)
    x[:960] *= np.linspace(0, 1, 960)
    est = np.zeros((n, 2))
    est[:, 1] = x
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(FS)
        w.writeframes((est * 32767).astype("<i2").tobytes())


class FakePlayout:
    on_air = True
    current = None


class Bank:
    """Simulated engine + aux lists + a constant main broadcast on the left channel."""

    def __init__(self, data: str, bib):
        self.engine = Engine(FS, simulated=True, t0=1_700_000_000.0)
        self.peaks = []                                   # (frame, left peak, right peak) per block
        self.engine.probe = lambda f, buf: self.peaks.append((f, *np.abs(buf).max(axis=0)))
        main_air = np.zeros((FS * 600, 2), dtype=np.float32)
        main_air[:, 0] = LEVEL_MAIN
        self.main_voice = Voice(MemorySource(main_air), 0)
        self.engine.order("voice", self.main_voice)
        cfg = Config()
        self.title = NowPlaying(cfg.metadata)
        self.announcements = []
        self.title.extra = self.announcements.append
        self.playout = FakePlayout()
        self.aux = Aux(data, self.engine, bib, paths.find_ffmpeg(), cfg=lambda: cfg,
                       title=self.title, playout=self.playout)

    def run(self, seconds: float) -> None:
        for _ in range(int(seconds * FS / B)):
            self.aux.step()
            self.engine.advance()

    def action(self, **d):
        good, message = self.aux.action(d)
        assert good, message
        return message

    def segment(self, t0: float, t1: float):
        """Peaks (left, right) between two instants (s since the engine started)."""
        f0, f1 = t0 * FS, t1 * FS
        sel = [(l, r) for f, l, r in self.peaks if f0 <= f < f1]
        return np.array(sel) if sel else np.zeros((0, 2))

    def now(self) -> float:
        return self.engine.m / FS


FAILURES = []


def check(cond: bool, text: str) -> None:
    print(("  ok    " if cond else "  FAIL  ") + text)
    if not cond:
        FAILURES.append(text)


def main() -> int:
    ffmpeg = paths.find_ffmpeg()
    if not ffmpeg:
        print("ffmpeg is needed in the PATH.")
        return 2
    base = tempfile.mkdtemp(prefix="gimel-aux-")
    try:
        audios = os.path.join(base, "audios")
        os.makedirs(audios)
        a = os.path.join(audios, "01 A.wav")
        b = os.path.join(audios, "02 B.wav")
        c = os.path.join(audios, "03 C.wav")
        length = os.path.join(audios, "04 largo.wav")
        short = os.path.join(audios, "05 corto.wav")
        write_tone(a, 4.0, 440)
        write_tone(b, 4.0, 660)
        write_tone(c, 3.0, 880)
        write_tone(length, 10.0, 330)
        write_tone(short, 1.5, 990)
        data = os.path.join(base, "datos")
        os.makedirs(data)
        bib = Library(data, ffmpeg)
        for r in (a, b, c, length, short):
            bib.track(r, urgent=True)
        limit = time.monotonic() + 60
        while any(bib.known(r) is None for r in (a, b, c, length, short)) and time.monotonic() < limit:
            time.sleep(0.05)
        print("Analysis: A %.2f s, B %.2f s, C %.2f s" % tuple(bib.known(r).length for r in (a, b, c)))

        # ------------------------------------------------------------------ 1
        print("\n1. Auto, ducking the main broadcast 12 dB: A, B and C in a row")
        k = Bank(data, bib)
        k.action(action="add", entries=0, paths=[a, b, c])
        k.action(action="settings", entries=0, fields={"mode": "auto", "main_air": "duck",
                                                       "duck_db": 12, "title": True})
        k.run(1.0)
        before = k.segment(0.3, 1.0)
        check(abs(before[:, 0].max() - LEVEL_MAIN) < 1e-3 and before[:, 1].max() < 1e-4,
              "before: the main broadcast at full level and nothing on the right")
        t_play = k.now()
        k.action(action="play", entries=0)
        k.run(13.0)
        playing = k.segment(t_play + 0.3, t_play + 10.6)
        check(playing[:, 1].min() > 0.3 * LEVEL_AUX,
              "the three in a row, no gap (lowest peak per block %.3f)" % playing[:, 1].min())
        duck = LEVEL_MAIN * 10 ** (-12 / 20)
        during = k.segment(t_play + 0.6, t_play + 10.0)
        check(np.allclose(during[:, 0], duck, atol=2e-3),
              "the main broadcast, 12 dB down while it plays (%.4f, expected %.4f)" % (during[:, 0].mean(), duck))
        beginning = next(f for f, l, r in k.peaks if r > 0.01 and f >= t_play * FS) / FS - t_play
        check(abs(beginning - aux_module.STARTUP) < B / FS + 0.03,
              "it comes in %.0f ms after pressing" % (beginning * 1000))
        aux_end = max(f for f, l, r in k.peaks if r > 0.01) / FS
        check(abs((aux_end - t_play) - (aux_module.STARTUP + 11.0)) < 0.15,
              "it ends at %.2f s (A+B+C = 11 s)" % (aux_end - t_play - aux_module.STARTUP))
        after = k.segment(aux_end + 1.2, aux_end + 2.0)
        check(abs(after[:, 0].min() - LEVEL_MAIN) < 1e-3, "after: the main broadcast comes back at "
                                                          "full level")
        L = k.aux.lists[0]
        check(L.head is None and not L.taps_, "the list is left stopped")
        check(k.main_voice.pos == k.engine.m, "the main broadcast did not stop for a single frame")
        check(any("A" in x for x in k.announcements) and k.title.held is False,
              "title announced and released (%s)" % k.announcements)

        # ------------------------------------------------------------------ 2
        print("\n2. Assist with a stop point after B; muting the main broadcast")
        k = Bank(data, bib)
        k.action(action="add", entries=1, paths=[a, b, c])
        k.action(action="settings", entries=1, fields={"mode": "assist", "main_air": "mute"})
        k.action(action="stop_point", entries=1, index=1)
        k.run(0.5)
        t_play = k.now()
        k.action(action="play", entries=1)
        k.run(10.0)
        L = k.aux.lists[1]
        inside = k.segment(t_play + 0.5, t_play + 7.8)
        check(inside[:, 0].max() < 1e-3, "the main broadcast, mute while A and B play")
        check(inside[:, 1].min() > 0.3 * LEVEL_AUX, "A and B in a row")
        stopped = k.segment(t_play + 9.2, t_play + 10.0)
        check(stopped[:, 1].max() < 1e-4 and L.head is None, "it stops after B (stop point)")
        check(L.sig is L.elements[2], "and leaves C as next")
        check(abs(stopped[:, 0].min() - LEVEL_MAIN) < 1e-3, "the main broadcast is back")
        state = k.aux.state()["lists"][1]
        check(state["state"] == "stopped" and state["cursor"] == 2, "the snapshot says the same")
        k.action(action="play", entries=1)
        k.run(4.0)
        check(k.segment(k.now() - 3.0, k.now() - 1.0)[:, 1].min() > 0.3 * LEVEL_AUX,
              "pressing again plays C")

        # ------------------------------------------------------------------ 3
        print("\n3. Manual, pause and resume")
        k = Bank(data, bib)
        k.action(action="add", entries=2, paths=[length, a])
        k.action(action="settings", entries=2, fields={"mode": "manual"})
        k.run(0.5)
        k.action(action="play", entries=2)
        k.run(3.0)
        k.action(action="pause", entries=2)
        k.run(2.0)
        L = k.aux.lists[2]
        check(L.pause is not None and abs(L.pause[1] - (3.0 - aux_module.STARTUP)) < 0.1,
              "paused at %.2f s" % (L.pause[1] if L.pause else -1))
        check(k.segment(k.now() - 1.5, k.now())[:, 1].max() < 1e-4, "paused, it does not sound")
        t_continues = k.now()
        k.action(action="pause", entries=2)
        k.run(9.0)
        rest = [f for f, l, r in k.peaks if r > 0.01 and f >= t_continues * FS]
        played = (max(rest) - min(rest)) / FS
        check(abs(played - (10.0 - L_pause_s(3.0))) < 0.15,
              "it carries on where it was: %.2f s more" % played)
        check(L.head is None and L.sig is L.elements[1], "manual: it stops at the end, with A cued")

        # ------------------------------------------------------------------ 4
        print("\n4. Cart wall: two buttons at once, stop by pressing again, loop")
        k = Bank(data, bib)
        k.action(action="assign", button=0, path=short)
        k.action(action="assign", button=1, path=a)
        k.action(action="button", button=1, fields={"loop": True})
        limit = time.monotonic() + 10
        while not (k.aux.buttons[0].memory is not None and k.aux.buttons[1].memory is not None) \
                and time.monotonic() < limit:
            k.aux.step()
            time.sleep(0.05)
        check(k.aux.buttons[0].memory is not None, "the short button, already in memory")
        k.action(action="fire", button=0)
        k.action(action="fire", button=1)
        k.run(1.0)
        check(sum(1 for b in k.aux.buttons if b.head is not None) == 2, "both play")
        k.run(8.0)
        check(k.aux.buttons[1].head is not None, "the looping one goes on (3rd round)")
        check(k.segment(k.now() - 7.5, k.now())[:, 1].min() > 0.3 * LEVEL_AUX,
              "the loop leaves no gaps between rounds")
        k.action(action="fire", button=1)
        k.run(1.0)
        check(k.aux.buttons[1].head is None and k.segment(k.now() - 0.5, k.now())[:, 1].max() < 1e-4,
              "pressing again stops it")

        # ------------------------------------------------------------------ 5
        print("\n5. The SYSTEM group (the CUE DTMF tones) is never muted")
        k = Bank(data, bib)
        tone = np.zeros((FS * 5, 2), dtype=np.float32)
        tone[:, 0] = 0.1
        k.engine.order("voice", Voice(MemorySource(tone), k.engine.m + 10, group=SYSTEM))
        k.action(action="add", entries=3, paths=[length])
        k.action(action="settings", entries=3, fields={"main_air": "mute"})
        k.action(action="play", entries=3)
        k.run(2.0)
        check(abs(k.segment(1.0, 2.0)[:, 0].mean() - 0.1) < 2e-3,
              "with the main broadcast muted, DTMF stays at its level")
        k.action(action="stop_all")
        k.run(1.5)
        check(k.aux.lists[3].head is None and k.engine.main_air == 1.0, "stop everything")

        # ------------------------------------------------------------------ 6
        print("\n6. Off air it does not play, and when going off air it is paused")
        k = Bank(data, bib)
        k.action(action="add", entries=0, paths=[length])
        k.playout.on_air = False
        good, message = k.aux.action({"action": "play", "entries": 0})
        check(not good and message, "stopped: it warns instead of playing")
        k.playout.on_air = True
        k.action(action="play", entries=0)
        k.run(4.0)
        k.playout.on_air = False
        k.run(1.0)
        L = k.aux.lists[0]
        check(L.head is None and L.pause is not None and abs(L.pause[1] - 3.9) < 0.2,
              "when going off air: paused at %.1f s" % (L.pause[1] if L.pause else -1))

        # ------------------------------------------------------------------ 7
        print("\n7. Saved and read again")
        k = Bank(data, bib)
        k.action(action="add", entries=0, paths=[a, b])
        k.action(action="settings", entries=0, fields={"name": "Programme", "mode": "manual", "loop": True})
        k.action(action="stop_point", entries=0, index=0)
        k.action(action="assign", button=5, path=c, label="Efecto")
        k.aux.close()
        k2 = Bank(data, bib)
        L = k2.aux.lists[0]
        check(L.name == "Programme" and L.mode == "manual" and L.loop and len(L.elements) == 2
              and L.elements[0].stop, "the list, with its settings and its stop point")
        check(k2.aux.buttons[5].path == c and k2.aux.buttons[5].label == "Efecto", "the button")
        e = k2.aux.state()
        check(e["lists"][0]["total"] > 7.9 and "elements" in e["lists"][0], "the full snapshot")
        check("elements" not in k2.aux.state(e["version"])["lists"][0],
              "with no changes, the snapshot does not repeat the items")
        bib.close()
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("\n%s" % ("ALL GOOD" if not FAILURES else "%d FAILURES" % len(FAILURES)))
    return 1 if FAILURES else 0


def L_pause_s(pressed_a: float) -> float:
    """What had already played when paused (it was pressed `pressed_at` s after firing)."""
    return pressed_a - aux_module.STARTUP


if __name__ == "__main__":
    sys.exit(main())
