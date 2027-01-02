# -*- coding: utf-8 -*-
"""
The audio side of GIMEL Producer: listening to a stretch of the program and recording
the microphone while it plays, knowing which point of the program each sample belongs
to.

They are two separate streams (headphones and microphone are usually different cards).
For each block, PortAudio says when it goes out through the headphones and when it came
in through the microphone, on the same clock: the difference gives the exact offset,
with no latency to measure or type in. The first blocks are no good (the card buffer is
still empty and they report a latency that is not real), so all of them are measured and
the median of the rest is taken.
"""

from collections import deque

import numpy as np

from .language import tr
from .engine import find_device, find_input
from .program import FS

try:
    import sounddevice as sd
except Exception:                                         # no sound card, or the package is missing
    sd = None

MAXIMUM = 600.0                # s of a voice track, at most


def _extra(api: str):
    return sd.WasapiSettings(auto_convert=True) if "WASAPI" in api else None


class Studio:
    def __init__(self):
        self.input = ("", "")           # (api, name); empty = the default one
        self.output = ("", "")
        self.error = ""
        self._x = np.zeros((0, 2), np.float32)
        self._i = 0
        self._out = self._in = None
        self._chunks = []
        self._dacs, self._adcs = deque(maxlen=4000), deque(maxlen=4000)   # time of sample 0, according to each block
        self._n_in = 0
        self._max = 0
        self.peak = 0.0                   # of the microphone, since it was last asked

    # ------------------------------------------------------------ callbacks

    def _goes_out(self, data, n, tinfo, state) -> None:
        lat = tinfo.outputBufferDacTime - tinfo.currentTime
        if not 0.0005 < lat < 4.0:                        # DirectSound does not report it
            lat = float(self._out.latency) if self._out is not None else 0.1
        self._dacs.append(tinfo.currentTime + lat - self._i / FS)
        x = self._x[self._i:self._i + n]
        data.fill(0.0)
        k = data.shape[1]
        if k >= 2:
            data[:len(x), :2] = x
        else:
            data[:len(x), 0] = x.mean(axis=1)
        self._i += n

    def _enters(self, data, n, tinfo, state) -> None:
        lat = tinfo.currentTime - tinfo.inputBufferAdcTime
        if not 0.0005 < lat < 4.0:
            lat = float(self._in.latency) if self._in is not None else 0.05
        self._adcs.append(tinfo.currentTime - lat - self._n_in / FS)
        self._n_in += n
        m = np.array(data, dtype=np.float32).mean(axis=1)
        self.peak = max(self.peak, float(np.abs(m).max()) if n else 0.0)
        if self._max:
            self._chunks.append(m)
            self._max = max(0, self._max - n)

    # ------------------------------------------------------------ controls

    def _open_output(self) -> None:
        d = find_device(*self.output)
        if d is None:
            raise RuntimeError(tr("there is no audio output"))
        self._dacs.clear()
        self._out = sd.OutputStream(samplerate=FS, device=d["index"], channels=min(2, d["channels"]), dtype="float32",
                                    latency="low", callback=self._goes_out, extra_settings=_extra(d["api"]))

    def _open_input(self) -> None:
        d = find_input(*self.input)
        if d is None:
            raise RuntimeError(tr("there is no microphone or audio input"))
        self._adcs.clear()
        self._n_in = 0
        self._in = sd.InputStream(samplerate=FS, device=d["index"], channels=min(2, d["channels"]), dtype="float32",
                                  latency="low", callback=self._enters, extra_settings=_extra(d["api"]))

    def play(self, x: np.ndarray) -> None:
        self.stop()
        self._has()
        self._x, self._i = np.asarray(x, np.float32), 0
        self._open_output()
        self._out.start()

    def record(self, x: np.ndarray) -> None:
        """x plays in the headphones and the microphone is recorded."""
        self.stop()
        self._has()
        self._x, self._i = np.asarray(x, np.float32), 0
        self._chunks, self._max = [], int(MAXIMUM * FS)
        try:
            self._open_input()
            self._open_output()
            self._in.start()
            self._out.start()
        except Exception:
            self.stop()
            raise

    def monitor_mic(self) -> None:
        """Just for the level meter: the microphone is heard without recording."""
        if self._in is None and sd is not None:
            self._max = 0
            try:
                self._open_input()
                self._in.start()
            except Exception as e:
                self.error = str(e)
                self._in = None

    @staticmethod
    def _has() -> None:
        if sd is None:
            raise RuntimeError(tr("the sounddevice package is missing (pip install sounddevice)"))

    @staticmethod
    def _zero(measures):
        m = list(measures)
        if not m:
            return None
        return float(np.median(m[min(len(m) // 2, 20):]))

    def position(self) -> float:
        """Seconds of what is playing that have already come out of the headphones."""
        t0 = self._zero(self._dacs)
        if self._out is None or t0 is None:
            return 0.0
        try:
            return max(0.0, min(len(self._x) / FS, float(self._out.time) - t0))
        except Exception:
            return self._i / FS

    def playing(self) -> bool:
        return self._out is not None and self._i < len(self._x) + FS // 2

    def level(self) -> float:
        p, self.peak = self.peak, 0.0
        return p

    def stop(self):
        """
        Stop everything. Returns (voice, second) if it was recording: the voice in
        mono and the second of what was playing its first sample belongs to.
        """
        was_recording = self._max > 0 or bool(self._chunks)
        for f in (self._in, self._out):
            if f is not None:
                try:
                    f.stop()
                    f.close()
                except Exception:
                    pass
        self._in = self._out = None
        chunks, self._chunks, self._max = self._chunks, [], 0
        goes_out, enters = self._zero(self._dacs), self._zero(self._adcs)
        if not was_recording or not chunks or goes_out is None or enters is None:
            return None
        return np.concatenate(chunks), enters - goes_out


def trim(x: np.ndarray, margin: float = 0.15):
    """
    Remove the silence before and after talking, leaving a margin. Returns (voice,
    seconds removed at the front), or (None, 0) if nothing was said.
    """
    n = FS // 50                                          # 20 ms windows
    nb = len(x) // n
    if nb < 5:
        return None, 0.0
    r = np.sqrt((x[:nb * n].reshape(nb, n).astype(np.float64) ** 2).mean(axis=1))
    height = float(np.percentile(r, 97))
    floor = float(np.percentile(r, 10))
    if height < 10 ** (-60 / 20.0):
        return None, 0.0
    cutoff = max(height * 10 ** (-32 / 20.0), min(floor * 2.5, height * 0.3))
    has = r > cutoff
    has = has & (np.convolve(has, np.ones(5), "same") >= 3)   # a lone click is not a voice
    alive = np.flatnonzero(has)
    if not len(alive):
        return None, 0.0
    m = int(margin * FS)
    a = max(0, int(alive[0]) * n - m)
    b = min(len(x), (int(alive[-1]) + 1) * n + 2 * m)
    return x[a:b].copy(), a / FS
