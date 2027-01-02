# -*- coding: utf-8 -*-
"""
Recordings: what comes in (lines, correspondents, feeds) and what goes out.

SCHEDULED RECORDINGS. Each has its days, its starting time and its duration, and
records from:

    url       a stream (a correspondent's, another station's)
    input     a card input (a line, a telephone hybrid)
    antenna   what goes on air

When finished, the file can go into an aux list by itself (ingest): the recorded feed is
ready to be fired. If the program is opened halfway through a recording, it records
what is left.

AIR LOGGER. Records what goes on air non-stop, one file per hour in one folder per day
(folder/YYYY-MM-DD/HH.mp3), and deletes whatever is older than the days to keep. It is
the proof of what was aired.

What goes on air is heard through the engine `taps` (like Icecast): the audio thread
just copies the block to a queue and never waits for ffmpeg.
"""

import os
import queue
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta

import numpy as np

from .language import N_, tr
from .paths import WITHOUT_WINDOW


def _clean(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "recording"


class Recorder:
    """A file written by ffmpeg as it goes: from what it gets through `put`, or from a URL."""

    def __init__(self, ffmpeg: str, target: str, format: str = "mp3", bitrate: int = 128,
                 fs: int = 48000, url: str = "", seconds: float = 0.0):
        self.ffmpeg = ffmpeg
        self.target = target
        self.format = format
        self.bitrate = int(bitrate)
        self.fs = fs
        self.url = url
        self.seconds = seconds
        self.error = ""
        self.lost = 0
        self._proc = None
        self._queue = queue.Queue(maxsize=400)             # ~8 s of 1024-frame blocks
        self._worker = None
        self.began = time.time()

    def _codec(self) -> list:
        if self.format == "wav":
            return ["-c:a", "pcm_s16le"]
        return ["-c:a", "libmp3lame", "-b:a", "%dk" % self.bitrate]

    def start(self) -> None:
        os.makedirs(os.path.dirname(self.target) or ".", exist_ok=True)
        if self.url:
            order = [self.ffmpeg, "-y", "-v", "error", "-nostdin"]
            if self.url.lower().startswith(("http://", "https://")):
                order += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
            order += ["-i", self.url]
            if self.seconds:
                order += ["-t", "%.1f" % self.seconds]
            order += ["-vn", "-ac", "2"] + self._codec() + [self.target]
            input = subprocess.DEVNULL
        else:
            order = [self.ffmpeg, "-y", "-v", "error", "-f", "f32le", "-ar", str(self.fs), "-ac", "2",
                     "-i", "pipe:0"] + self._codec() + [self.target]
            input = subprocess.PIPE
        try:
            self._proc = subprocess.Popen(order, stdin=input, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, creationflags=WITHOUT_WINDOW)
        except OSError as e:
            self.error = str(e)
            return
        if not self.url:
            self._worker = threading.Thread(target=self._write, daemon=True, name="recorder")
            self._worker.start()

    def set(self, data: bytes) -> None:
        """From the audio thread: it never waits."""
        try:
            self._queue.put_nowait(data)
        except queue.Full:
            self.lost += 1

    def _write(self) -> None:
        p = self._proc
        while True:
            d = self._queue.get()
            if d is None:
                break
            try:
                p.stdin.write(d)
            except (OSError, ValueError):
                self.error = self.error or tr("ffmpeg stopped recording")
                break
        try:
            p.stdin.close()
        except Exception:
            pass

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self, wait: float = 5.0) -> None:
        p = self._proc
        if p is None:
            return
        if self.url:
            try:
                p.terminate()                             # ffmpeg closes the file when it gets it
            except Exception:
                pass
        else:
            self._queue.put(None)
            if self._worker is not None:
                self._worker.join(timeout=wait)
        try:
            p.wait(timeout=wait)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass


class _Input:
    """A card input that feeds a Recorder."""

    def __init__(self, who: str, recorder: Recorder, fs: int):
        self.stream = None
        try:
            import sounddevice as sd
            from .engine import find_input
            api, _, name = who.partition("|")
            d = find_input(api, name)
            if d is None:
                recorder.error = tr("there is no audio input")
                return
            channels = 2 if d["channels"] >= 2 else 1

            def cb(data, frames, tinfo, state):
                a = np.asarray(data, dtype=np.float32)
                if channels == 1:
                    a = np.repeat(a, 2, axis=1)
                recorder.set(np.ascontiguousarray(a[:, :2]).tobytes())

            self.stream = sd.InputStream(samplerate=fs, device=d["index"], channels=channels,
                                         dtype="float32", blocksize=1024, callback=cb)
            self.stream.start()
        except Exception as e:
            recorder.error = str(e)

    def close(self) -> None:
        f, self.stream = self.stream, None
        if f is not None:
            try:
                f.abort()
                f.close()
            except Exception:
                pass


class Recordings:
    def __init__(self, ffmpeg: str, engine, cfg, aux=None, broadcast_log=None):
        self.ffmpeg = ffmpeg
        self.engine = engine
        self.cfg = cfg                         # function -> Config
        self.aux = aux
        self.broadcast_log = broadcast_log
        self.in_progress = {}  # key -> (Recording, Recorder, _Input | None, end)
        self.done = set()      # keys already recorded (not repeated when the thread reopens)
        self.finished = []     # (time, name, file, error) for display
        self.logger = None     # (top of the hour, Recorder)
        self._t_purge = 0.0
        self._lock = threading.Lock()
        self._exit_ = False
        self._worker = None
        engine.taps.append(self._tap)

    # ------------------------------------------------------------ thread

    def start_thread(self) -> None:
        if self._worker is None:
            self._worker = threading.Thread(target=self._loop, daemon=True, name="recordings")
            self._worker.start()

    def close(self) -> None:
        self._exit_ = True
        with self._lock:
            for key in list(self.in_progress):
                self._finish(key, cut=True)
            if self.logger is not None:
                self.logger[1].stop()
                self.logger = None

    def _loop(self) -> None:
        while not self._exit_:
            try:
                self.step(time.time())
            except Exception:
                import traceback
                traceback.print_exc()
            time.sleep(1.0)

    def _tap(self, block) -> None:
        """Called by the audio thread with each output block."""
        if not self.in_progress and self.logger is None:
            return
        data = block.tobytes()
        lg = self.logger
        if lg is not None:
            lg[1].set(data)
        for g, gr, inp, end in list(self.in_progress.values()):
            if g.decoder == "antenna":
                gr.set(data)

    # ------------------------------------------------------------ the step

    def step(self, now: float) -> None:
        c = self.cfg() if callable(self.cfg) else self.cfg
        with self._lock:
            self._scheduled(c, now)
            self._logger(c, now)

    @staticmethod
    def _starts(g, now: float):
        """
        The starts of `g` that may be running now (today's and, if it crosses midnight,
        yesterday's).
        """
        today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        for day in (today - timedelta(days=1), today):
            if not g.days[day.weekday()]:
                continue
            t0 = (day + timedelta(hours=g.hour, minutes=g.minute, seconds=g.second)).timestamp()
            yield t0

    def _scheduled(self, c, now: float) -> None:
        for key, (g, gr, inp, end) in list(self.in_progress.items()):
            if now >= end or (gr.url and not gr.alive()):
                self._finish(key)
        for i, g in enumerate(getattr(c, "recordings", []) or []):
            if not g.active or g.duration <= 0 or not g.folder:
                continue
            if g.decoder == "url" and not g.url:
                continue
            for t0 in self._starts(g, now):
                end = t0 + g.duration * 60.0
                key = "%d|%s|%d" % (i, g.name, int(t0))
                if t0 <= now < end - 2.0 and key not in self.in_progress and key not in self.done:
                    self._commence(key, g, t0, end, now)

    def _commence(self, key: str, g, t0: float, end: float, now: float) -> None:
        d = datetime.fromtimestamp(t0)
        name = "%s %s.%s" % (_clean(g.name), d.strftime("%Y-%m-%d %H-%M"), "wav" if g.format == "wav" else "mp3")
        target = os.path.join(g.folder, name)
        if os.path.exists(target):                       # reopened halfway: what is left, in another file
            target = target[:-4] + datetime.fromtimestamp(now).strftime(" (%H-%M-%S)") + target[-4:]
        gr = Recorder(self.ffmpeg, target, g.format, g.bitrate, self.engine.fs,
                      url=g.url if g.decoder == "url" else "", seconds=end - now if g.decoder == "url" else 0.0)
        gr.start()
        inp = _Input(g.input, gr, self.engine.fs) if g.decoder == "input" else None
        self.in_progress[key] = (g, gr, inp, end)
        if self.broadcast_log is not None:
            self.broadcast_log.write(now, "system", N_("A recording starts"), remark=g.name, file=target)

    def _finish(self, key: str, cut: bool = False) -> None:
        g, gr, inp, end = self.in_progress.pop(key)
        self.done.add(key)
        if inp is not None:
            inp.close()
        gr.stop()
        good = os.path.isfile(gr.target) and os.path.getsize(gr.target) > 1024
        error = gr.error or ("" if good else tr("no audio arrived"))
        self.finished.append((time.time(), g.name, gr.target, error))
        del self.finished[:-20]
        if self.broadcast_log is not None:
            self.broadcast_log.write(time.time(), "system",
                                     N_("Recording cut short") if cut else N_("Recording finished"),
                                     remark=g.name + (" — " + error if error else ""), file=gr.target)
        if good and not cut and g.entries and self.aux is not None:
            self.aux.action({"action": "add", "entries": int(g.entries) - 1, "paths": [gr.target]})

    def _logger(self, c, now: float) -> None:
        lg = getattr(c, "logger", None)
        wants = lg is not None and lg.active and lg.folder and self.engine.is_open()
        if not wants:
            if self.logger is not None:
                self.logger[1].stop()
                self.logger = None
            return
        d = datetime.fromtimestamp(now)
        hour = d.replace(minute=0, second=0, microsecond=0)
        if self.logger is not None and self.logger[0] == hour:
            return
        old_one = self.logger
        folder = os.path.join(lg.folder, hour.strftime("%Y-%m-%d"))
        target = os.path.join(folder, hour.strftime("%H") + ".mp3")
        n = 2
        while os.path.exists(target):                    # the program was reopened within this hour
            target = os.path.join(folder, "%s (%d).mp3" % (hour.strftime("%H"), n))
            n += 1
        gr = Recorder(self.ffmpeg, target, "mp3", lg.bitrate, self.engine.fs)
        gr.start()
        self.logger = (hour, gr)                           # the new one first: not a single block is lost
        if old_one is not None:
            threading.Thread(target=old_one[1].stop, daemon=True, name="logger").start()
        if now - self._t_purge > 3600.0:
            self._t_purge = now
            self._purge(lg, d)

    @staticmethod
    def _purge(lg, now: datetime) -> None:
        if lg.days <= 0:
            return
        limit = (now - timedelta(days=int(lg.days))).strftime("%Y-%m-%d")
        try:
            for name in os.listdir(lg.folder):
                if re.fullmatch(r"\d{4}-\d\d-\d\d", name) and name < limit:
                    shutil.rmtree(os.path.join(lg.folder, name), ignore_errors=True)
        except OSError:
            pass

    # ------------------------------------------------------------ state

    def state(self) -> dict:
        now = time.time()
        with self._lock:
            progress = [{"name": g.name, "file": gr.target, "left_": max(0.0, end - now),
                         "error": gr.error} for g, gr, inp, end in self.in_progress.values()]
            lg = self.logger
            return {"in_progress": progress,
                    "logger": {"file": lg[1].target, "error": lg[1].error} if lg else None,
                    "finished": [{"t": t, "name": n, "file": f, "error": e}
                                 for t, n, f, e in reversed(self.finished)]}
