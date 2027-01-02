# -*- coding: utf-8 -*-
"""
Audio sources for the mixing engine.

FFmpegSource decodes a file with an ffmpeg process of its own and leaves it in a queue
of blocks. One process per file has two advantages for a station that cannot go silent:
any format ffmpeg understands will do, and a corrupt file only takes down its own
ffmpeg, never the broadcast.

Two threads touch each source and neither steps on the other: the reader only adds to the
queue and counts what is produced; the audio thread only takes out and counts what is
consumed.
"""

import os
import subprocess
import threading
import time
from collections import deque

import numpy as np

from .paths import WITHOUT_WINDOW, is_program

EMPTY = np.zeros((0, 2), dtype=np.float32)


class FFmpegSource:
    BLOCK = 8192    # frames per read of the pipe
    CUSHION = 10.0  # seconds decoded ahead, at most

    def __init__(self, ffmpeg: str, path: str, cue_in: float, cue_out: float,
                 fs: int = 48000, soxr: bool = False):
        self.ffmpeg = ffmpeg
        self.path = path
        self.fs = fs
        self.soxr = soxr
        self._skip = max(0, int(round(cue_in * fs)))
        self.total = max(0, int(round((cue_out - cue_in) * fs)))   # frames it is going to give
        self._until = cue_out
        self._max = int(self.CUSHION * fs)
        self._queue = deque()
        self._hdr = None             # half-consumed block
        self._ic = 0
        self.produced = 0
        self.consumed = 0
        self.read_done = False
        self.error = ""
        self._close = False
        self._proc = None
        self._worker = None

    # ------------------------------------------------ reader side

    def prepare(self) -> None:
        """Start ffmpeg and begin to fill the cushion."""
        if self._worker is not None:
            return
        self._worker = threading.Thread(target=self._read, daemon=True,
                                        name="decoder")
        self._worker.start()

    def _read(self) -> None:
        before, input, until = [], self.path, self._until
        if is_program(self.path):
            # a .gpa can last for hours: go straight to the point, without decoding what comes
            # before
            from .program import ffmpeg_input
            try:
                input = ffmpeg_input(self.path)
            except Exception as e:
                self.error = str(e) or "unreadable program"
                self.read_done = True
                return
            s = self._skip / float(self.fs)
            if s > 20.0:
                ss = float(int(s - 5.0))
                before = ["-ss", "%.3f" % ss]
                self._skip -= int(round(ss * self.fs))
                until -= ss
        order = [self.ffmpeg, "-v", "error", "-nostdin"] + before + ["-i", input,
                 "-map", "0:a:0", "-vn", "-sn", "-dn",
                 "-t", "%.3f" % (until + 0.5)]
        if self.soxr:
            order += ["-af", "aresample=%d:resampler=soxr:precision=24" % self.fs]
        order += ["-ac", "2", "-ar", str(self.fs), "-f", "f32le", "pipe:1"]
        try:
            # stderr is thrown away: a damaged file can spit out endless warnings and, with its pipe
            # full and nobody reading it, ffmpeg would stall
            self._proc = subprocess.Popen(
                order, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, creationflags=WITHOUT_WINDOW)
        except OSError as e:
            self.error = "could not start ffmpeg: %s" % e
            self.read_done = True
            return
        output = self._proc.stdout
        skip = self._skip
        remaining = self.total
        rest = b""
        try:
            while remaining > 0 and not self._close:
                while self.produced - self.consumed >= self._max and not self._close:
                    time.sleep(0.02)
                b = output.read(self.BLOCK * 8)
                if not b:
                    break
                if rest:
                    b = rest + b
                excess_ = len(b) % 8
                rest = b[len(b) - excess_:] if excess_ else b""
                a = np.frombuffer(b, dtype="<f4", count=(len(b) - excess_) // 4).reshape(-1, 2)
                if skip:
                    k = min(skip, len(a))
                    a = a[k:]
                    skip -= k
                    if not len(a):
                        continue
                if len(a) > remaining:
                    a = a[:remaining]
                remaining -= len(a)
                self._queue.append(a)
                self.produced += len(a)
        except Exception as e:                            # broken pipe when closing, etc.
            if not self._close:
                self.error = str(e)
        finally:
            if (self.produced == 0 and self.total > 0 and not self._close
                    and not self.error):
                self.error = "could not be decoded"
            self.read_done = True
            self._kill()
            try:
                output.close()
                self._proc.wait(timeout=2)
            except Exception:
                pass

    def _kill(self) -> None:
        # just kill it: the pipe is closed by the reader thread, which is the one reading it
        p = self._proc
        if p is None:
            return
        try:
            if p.poll() is None:
                p.kill()
        except Exception:
            pass

    # ------------------------------------------------ consumer side

    def entries(self) -> bool:
        """There is enough audio to start with no risk of running dry."""
        return self.read_done or self.produced >= min(self.total, self.fs)

    @property
    def exhausted(self) -> bool:
        return (self.read_done and not self._queue
                and (self._hdr is None or self._ic >= len(self._hdr)))

    def read(self, n: int, lock: bool = False) -> np.ndarray:
        """
        Up to n frames (n x 2, float32). Returns fewer if no more is decoded yet, or
        if it is over. With blocking (simulation, where the clock runs faster than
        ffmpeg) it waits for them.
        """
        if self._worker is None:                            # nobody prepared it: it prepares itself
            self.prepare()
        if lock:
            limit = time.monotonic() + 30.0
            while (self.produced - self.consumed < n and not self.read_done
                   and time.monotonic() < limit):
                time.sleep(0.0005)
        output = None
        k = 0
        while k < n:
            if self._hdr is None or self._ic >= len(self._hdr):
                try:
                    self._hdr = self._queue.popleft()
                except IndexError:
                    self._hdr = None
                    break
                self._ic = 0
            take = min(n - k, len(self._hdr) - self._ic)
            chunk = self._hdr[self._ic:self._ic + take]
            self._ic += take
            if output is None:
                if take == n:                            # normal case: no copying
                    self.consumed += n
                    return chunk
                output = np.empty((n, 2), dtype=np.float32)
            output[k:k + take] = chunk
            k += take
        self.consumed += k
        return EMPTY if output is None else output[:k]

    def close(self) -> None:
        self._close = True
        self._kill()


class LiveSource:
    """
    LIVE audio for an exact time: the network's stream (network join) or whatever
    comes in through a card. Three differences from a file:

      - It never gets ahead: only the last second of what arrives is kept, so when it
        goes on air you hear what is happening now and not a while ago (even if it was
        prepared long in advance).
      - It never runs dry: if the stream stalls or drops, silence goes out (and it
        reconnects), and the hour still fits to the frame.
      - It lasts exactly `seconds`, whatever comes.

    source: a URL (or anything ffmpeg can open) or "input:API|name".
    """

    CUSHION = 1.0  # s ahead that are kept when going on air
    CEILING = 3.0  # s ahead, at most, once on air (clocks that do not run alike)

    def __init__(self, ffmpeg: str, source: str, seconds: float, fs: int = 48000):
        self.ffmpeg = ffmpeg
        self.source = source
        self.fs = fs
        self.total = max(0, int(round(seconds * fs)))
        self.consumed = 0
        self.received = 0
        self.error = ""
        self.read_done = False
        self._queue = deque()
        self._n = 0                  # frames in the queue
        self._lock = threading.Lock()
        self._close = False
        self._started = False
        self._proc = None
        self._stream = None
        self._worker = None

    def prepare(self) -> None:
        if self._worker is not None:
            return
        self._worker = threading.Thread(target=self._read, daemon=True, name="live")
        self._worker.start()

    def _put(self, a: np.ndarray) -> None:
        with self._lock:
            self._queue.append(a)
            self._n += len(a)
            self.received += len(a)
            cap = int((self.CEILING if self._started else self.CUSHION * 4) * self.fs)
            while self._n > cap and len(self._queue) > 1:
                self._n -= len(self._queue.popleft())

    def _read(self) -> None:
        if self.source.startswith("input:"):
            self._de_card(self.source[len("input:"):])
            return
        while not self._close and self.consumed < self.total:
            order = [self.ffmpeg, "-v", "error", "-nostdin"]
            if self.source.lower().startswith(("http://", "https://")):
                order += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
            elif os.path.isfile(self.source):
                order += ["-re"]                          # a file, in the place of a feed: at the pace it is heard
            order += ["-i", self.source, "-vn", "-ac", "2", "-ar", str(self.fs), "-f", "f32le", "pipe:1"]
            try:
                self._proc = subprocess.Popen(order, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                              stdin=subprocess.DEVNULL, creationflags=WITHOUT_WINDOW)
            except OSError as e:
                self.error = "could not start ffmpeg: %s" % e
                return
            rest = b""
            output = self._proc.stdout
            try:
                while not self._close:
                    b = output.read(4096 * 8)
                    if not b:
                        break
                    if rest:
                        b = rest + b
                    excess_ = len(b) % 8
                    rest = b[len(b) - excess_:] if excess_ else b""
                    self._put(np.frombuffer(b, dtype="<f4", count=(len(b) - excess_) // 4).reshape(-1, 2))
            except Exception as e:
                self.error = str(e)
            finally:
                self._kill()
            if not self._close:
                self.error = self.error or "the live feed was cut"
                time.sleep(2.0)                           # and keep trying for as long as it lasts

    def _de_card(self, who: str) -> None:
        try:
            import sounddevice as sd
            from .engine import find_input
            api, _, name = who.partition("|")
            d = find_input(api, name)
            if d is None:
                self.error = "there is no audio input"
                return
            channels = 2 if d["channels"] >= 2 else 1

            def cb(data, frames, tinfo, state):
                a = np.array(data, dtype=np.float32)
                if channels == 1:
                    a = np.repeat(a, 2, axis=1)
                self._put(a[:, :2])

            self._stream = sd.InputStream(samplerate=self.fs, device=d["index"], channels=channels,
                                          dtype="float32", blocksize=1024, callback=cb)
            self._stream.start()
        except Exception as e:
            self.error = str(e)

    def _kill(self) -> None:
        p = self._proc
        if p is not None:
            try:
                if p.poll() is None:
                    p.kill()
            except Exception:
                pass

    def entries(self) -> bool:
        return True                  # if there is nothing, silence goes out: it never makes anyone wait

    @property
    def exhausted(self) -> bool:
        return self.consumed >= self.total

    def read(self, n: int, lock: bool = False) -> np.ndarray:
        if self._worker is None:
            self.prepare()
        n = min(n, self.total - self.consumed)
        if n <= 0:
            return EMPTY
        if lock and not self._started:               # simulation: let something arrive
            limit = time.monotonic() + 10.0
            while self.received < self.fs * self.CUSHION and time.monotonic() < limit and not self.error:
                time.sleep(0.005)
        output = np.zeros((n, 2), dtype=np.float32)
        with self._lock:
            if not self._started:
                self._started = True
                cap = int(self.CUSHION * self.fs)
                while self._n > cap and len(self._queue) > 1:
                    self._n -= len(self._queue.popleft())
            k = 0
            while k < n and self._queue:
                a = self._queue[0]
                take = min(n - k, len(a))
                output[k:k + take] = a[:take]
                k += take
                if take == len(a):
                    self._queue.popleft()
                else:
                    self._queue[0] = a[take:]
                self._n -= take
        self.consumed += n
        return output

    def close(self) -> None:
        self._close = True
        self._kill()
        f = self._stream
        self._stream = None
        if f is not None:
            try:
                f.abort()
                f.close()
            except Exception:
                pass


class MemorySource:
    """Audio already synthesized (the DTMF tones of a CUE)."""

    def __init__(self, data: np.ndarray):
        self._d = np.ascontiguousarray(data, dtype=np.float32)
        self._i = 0
        self.total = len(self._d)
        self.error = ""
        self.read_done = True

    def prepare(self) -> None:
        pass

    def entries(self) -> bool:
        return True

    @property
    def exhausted(self) -> bool:
        return self._i >= len(self._d)

    def read(self, n: int, lock: bool = False) -> np.ndarray:
        chunk = self._d[self._i:self._i + n]
        self._i += len(chunk)
        return chunk

    def close(self) -> None:
        pass
