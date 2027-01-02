# -*- coding: utf-8 -*-
"""
A feed: live audio that someone pushes and the sound card pulls, each at its own pace.

Two clocks never run exactly alike (the network's playout and this card, or two cards), so sooner or
later the cushion empties or overflows. The feed watches how full it is and, when it strays, reads
very slightly faster or slower (0.05 %, inaudible) until it is centred again. The rest of the time it
hands over the samples as they came.

Each sample keeps its frame number, which is what lets a CUE be executed on the exact one.
"""

import threading

import numpy as np

FS = 48000


class Feed:
    SECONDS = 12            # what the ring can hold
    PACE = 0.0005           # how much faster or slower it reads while it is being centred

    def __init__(self, cushion: float, fs: int = FS):
        self.fs = fs
        self.cushion = float(cushion)
        self.running = False            # there is audio, and it is being handed over
        self.gaps = 0                   # times it ran dry
        self.peak = 0.0
        self._n = int(self.SECONDS * fs)
        self._ring = np.zeros((self._n, 2), dtype=np.float32)
        self._w = None                  # frame after the last one written
        self._first = 0                 # oldest frame that is good
        self._r = 0.0                   # frame to be read now
        self._avg = None
        self._fixing = 0.0
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._w = None
            self.running = False
            self._avg = None
            self._fixing = 0.0

    def push(self, x: np.ndarray, frame=None) -> None:
        """Audio has arrived. Without a frame number, it follows what there was."""
        with self._lock:
            if frame is None:
                frame = self._w if self._w is not None else 0
            if self._w is None or frame != self._w:
                if self._w is not None and self._w < frame < self._w + self.fs:
                    self._write(self._w, np.zeros((frame - self._w, 2), np.float32))    # a small hole: silence
                else:
                    self._first = self._w = frame          # another stream: start over from it
                    self.running = False
            self._write(frame, x)

    def _write(self, frame: int, x: np.ndarray) -> None:
        if len(x) > self._n:
            frame, x = frame + len(x) - self._n, x[-self._n:]
        i = frame % self._n
        k = min(len(x), self._n - i)
        self._ring[i:i + k] = x[:k]
        if k < len(x):
            self._ring[:len(x) - k] = x[k:]
        self._w = frame + len(x)
        self._first = max(self._first, self._w - self._n)

    def level(self) -> float:
        """Seconds waiting to be read."""
        with self._lock:
            return 0.0 if self._w is None or not self.running else max(0.0, (self._w - self._r) / self.fs)

    def _take(self, a: int, n: int) -> np.ndarray:
        i = a % self._n
        if i + n <= self._n:
            return self._ring[i:i + n]
        return np.concatenate([self._ring[i:], self._ring[:i + n - self._n]])

    def read(self, n: int) -> tuple:
        """
        (block of n x 2, frame number of its first sample or None if there is nothing, pace). Sample i
        of the block is frame first + i * pace. It never waits: if there is no audio, silence.
        """
        out = np.zeros((n, 2), dtype=np.float32)
        with self._lock:
            if self._w is None:
                return out, None, 1.0
            target = self.cushion * self.fs
            if not self.running:
                if self._w - self._first < target:
                    return out, None, 1.0
                self._r = float(self._w - int(target))
                self.running, self._avg, self._fixing = True, None, 0.0
            level = self._w - self._r
            self._avg = level if self._avg is None else self._avg + (level - self._avg) * 0.01
            error = self._avg - target
            if level > target * 2 + self.fs:                # far too late (the machine froze): catch up at once
                self._r = float(self._w - int(target))
                self._avg, self._fixing = None, 0.0
            elif self._fixing:
                if error * self._fixing <= 0:
                    self._fixing = 0.0
                    self._r = float(round(self._r))
            elif abs(error) > max(0.25 * target, 0.01 * self.fs):
                self._fixing = 1.0 if error > 0 else -1.0
            pace = 1.0 + self._fixing * self.PACE
            first = self._r
            need = int(n * pace) + 4
            if self._w - first < need:
                k = max(0, int(self._w - first) - 4)
                self.gaps += 1
                self.running = False                       # dry: wait until the cushion is full again
                if k:
                    out[:min(k, n)] = self._take(int(first), min(k, n))
                return out, int(first), 1.0
            if pace == 1.0:
                out[:] = self._take(int(first), n)
                self._r = first + n
            else:
                # Catmull-Rom between the four samples around each point
                t = first + np.arange(n) * pace
                i = np.floor(t).astype(np.int64)
                f = (t - i).astype(np.float32)[:, None]
                base = max(self._first, int(i[0]) - 1)
                s = self._take(base, int(i[-1]) + 3 - base)
                j = i - base
                p0, p1, p2, p3 = s[np.maximum(j - 1, 0)], s[j], s[j + 1], s[j + 2]
                out[:] = p1 + 0.5 * f * (p2 - p0 + f * (2 * p0 - 5 * p1 + 4 * p2 - p3 + f * (3 * (p1 - p2) + p3 - p0)))
                self._r = first + n * pace
            self.peak = max(self.peak, float(np.abs(out).max()))
            return out, first, pace
