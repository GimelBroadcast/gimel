# -*- coding: utf-8 -*-
"""
Audio analysis: what has to be known about a file to make an hour fit.

From each file, decoding it whole just once with ffmpeg, we get:

    dur         real duration, counted in samples (an MP3 header can lie, and
                here a second of error is a second of silence before the time
                signal)
    cue_in      where it really starts to sound (leading silence is skipped)
    cue_out     where it stops sounding
    profile     how far from the end the level falls -3, -6 ... -36 dB below
                that of the song: this gives the mix point, where the next item
                can come in without stepping on it
    lufs        loudness (BS.1770), to even out the volume between files
    peak        sample peak, so that normalizing does not clip

The result is kept in SQLite; a file is only analyzed again if its size or date
changes.
"""

import json
import os
import re
import sqlite3
import subprocess
import threading
from dataclasses import dataclass

import numpy as np

from .paths import PRIORITY_LOWER, WITHOUT_WINDOW, is_program

VERSION = 2       # raising it forces the whole library to be analyzed again
FS = 24_000       # enough to measure levels, and twice as fast
WINDOW_LEN = 240  # 10 ms
SUB = 2400        # 100 ms: sub-block of the loudness measurement
THRESHOLDS = (-3.0, -6.0, -9.0, -12.0, -15.0, -18.0, -21.0, -24.0, -30.0, -36.0)
LEVEL_BEGINNING = 10 ** (-48 / 20)
LEVEL_FINAL = 10 ** (-50 / 20)


@dataclass(frozen=True)
class Track:
    path: str
    dur: float = 0.0
    cue_in: float = 0.0
    cue_out: float = 0.0
    profile: tuple = ()
    lufs: float = -70.0
    peak: float = 0.0
    artist: str = ""
    title: str = ""
    error: str = ""

    @property
    def length(self) -> float:
        """What plays, from cue_in to cue_out."""
        return max(0.0, self.cue_out - self.cue_in)

    def mix(self, threshold: float = -15.0, max_overlap: float = 8.0) -> float:
        """
        Point of the file (s) where the next item can start: the last time the
        level was 'threshold' dB from that of the song. One that ends abruptly
        gives practically cue_out; one that fades away, quite a bit earlier.
        """
        if not self.profile:
            return self.cue_out
        xs = THRESHOLDS[::-1]                               # increasing, for interp
        ys = self.profile[::-1]
        t = float(np.interp(threshold, xs, ys))
        t = min(t, self.cue_out)
        t = max(t, self.cue_out - max(0.0, max_overlap))
        return max(t, self.cue_in + min(5.0, self.length / 2.0))

    def name(self) -> str:
        if self.artist and self.title:
            return "%s - %s" % (self.artist, self.title)
        return self.title or os.path.splitext(os.path.basename(self.path))[0]

    def gain_db(self, target: float) -> float:
        """dB needed to bring it to 'target' LUFS without clipping."""
        if self.lufs <= -60.0:
            return 0.0
        g = target - self.lufs
        if self.peak > 1e-4:
            g = min(g, -20.0 * np.log10(self.peak) - 0.5)
        return float(max(-24.0, min(12.0, g)))


# ---------------------------------------------------------------- loudness

def _weights_k(n: int, fs: int) -> np.ndarray:
    """
    BS.1770 K-weighting applied in the frequency domain: |H(f)|^2 of the two
    filters of the standard, times Parseval's factor so that the sum over the
    bins of an n-point rfft is directly the mean power.
    """
    f = np.fft.rfftfreq(n, 1.0 / fs)
    w = 2.0 * np.pi * f / 48000.0                 # the standard gives the coefficients at 48 kHz
    z1 = np.exp(-1j * w)
    z2 = z1 * z1
    h1 = ((1.53512485958697 - 2.69169618940638 * z1 + 1.19839281085285 * z2)
          / (1.0 - 1.69065929318241 * z1 + 0.73248077421585 * z2))
    h2 = ((1.0 - 2.0 * z1 + z2)
          / (1.0 - 1.99004745483398 * z1 + 0.99007225036621 * z2))
    p = np.abs(h1 * h2) ** 2
    c = np.full(len(f), 2.0)
    c[0] = 1.0
    if n % 2 == 0:
        c[-1] = 1.0
    return (p * c / float(n) ** 2).astype(np.float32)


_WEIGHTS = _weights_k(SUB, FS)


def _lufs(z: np.ndarray) -> float:
    """Integrated loudness with the two gates of the standard. z: K power per 100 ms sub-block."""
    if len(z) < 4:
        m = float(z.mean()) if len(z) else 0.0
        return -0.691 + 10.0 * np.log10(m) if m > 1e-12 else -70.0
    c = np.cumsum(np.concatenate(([0.0], z.astype(np.float64))))
    blocks = (c[4:] - c[:-4]) / 4.0                      # 400 ms, 75 % overlap
    alive = blocks[blocks > 10 ** ((-70.0 + 0.691) / 10.0)]
    if not len(alive):
        return -70.0
    relative = alive.mean() * 0.1                         # -10 LU
    alive = alive[alive > relative]
    if not len(alive):
        return -70.0
    return float(-0.691 + 10.0 * np.log10(alive.mean()))


# ---------------------------------------------------------------- tags

_RE_LABEL = re.compile(r"^\s{4,}([A-Za-z_][\w\- ]*?)\s*:\s(.*)$")


def _tags(text: str):
    """Title and artist from ffmpeg's dump of the input."""
    title = artist = ""
    inside = False
    for line in text.splitlines():
        if line.startswith("Input #0"):
            inside = True
            continue
        if line.startswith(("Output #0", "Stream mapping")):
            break
        if not inside:
            continue
        m = _RE_LABEL.match(line)
        if not m:
            continue
        key, value = m.group(1).strip().lower(), m.group(2).strip()
        if key == "title" and not title:
            title = value
        elif key == "artist" and not artist:
            artist = value
    return title, artist


def _del_name(path: str):
    """'Artist - Title.mp3' when the file has no tags."""
    base = os.path.splitext(os.path.basename(path))[0]
    if " - " in base:
        a, t = base.split(" - ", 1)
        a = re.sub(r"^\d+[\s.\-_]+", "", a).strip()       # leading track number
        return t.strip(), a
    return base, ""


# ---------------------------------------------------------------- analysis

def analyze(ffmpeg: str, path: str, low_priority: bool = True) -> Track:
    """Decode the whole file and return its Track (with .error if that failed)."""
    if is_program(path):
        from .program import track_from                    # its sheet says it all: no need to listen to the whole thing
        return track_from(path)
    order = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-i", path,
             "-map", "0:a:0", "-vn", "-sn", "-dn",
             "-ac", "2", "-ar", str(FS), "-f", "s16le", "pipe:1"]
    try:
        proc = subprocess.Popen(
            order, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            creationflags=WITHOUT_WINDOW | (PRIORITY_LOWER if low_priority else 0))
    except OSError as e:
        return Track(path=path, error="could not start ffmpeg: %s" % e)

    # stderr is drained separately: if its pipe fills up, ffmpeg stalls
    errors = []
    worker = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)
    worker.start()

    peaks, half, zs = [], [], []
    total = 0
    pend = np.zeros((0, 2), dtype=np.float32)
    rest = b""
    try:
        while True:
            b = proc.stdout.read(FS * 4)                  # 1 s of audio
            if not b:
                break
            if rest:
                b = rest + b
            excess_ = len(b) % 4
            rest = b[len(b) - excess_:] if excess_ else b""
            x = np.frombuffer(b, dtype="<i2", count=(len(b) - excess_) // 2)
            x = x.reshape(-1, 2).astype(np.float32) * (1.0 / 32768.0)
            total += len(x)
            if len(pend):
                x = np.concatenate([pend, x])
            nb = len(x) // SUB
            if nb:
                chunk = x[:nb * SUB]
                v = chunk.reshape(nb * (SUB // WINDOW_LEN), WINDOW_LEN, 2)
                peaks.append(np.abs(v).max(axis=(1, 2)))
                half.append((v * v).mean(axis=(1, 2)))
                esp = np.fft.rfft(chunk.reshape(nb, SUB, 2), axis=1)
                pot = esp.real ** 2 + esp.imag ** 2
                zs.append((pot * _WEIGHTS[None, :, None]).sum(axis=(1, 2)))
            pend = x[nb * SUB:]
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        worker.join(timeout=5)

    text = (errors[0] if errors else b"").decode("utf-8", "replace")
    if total == 0:
        reason = [l for l in text.splitlines() if l.strip()]
        return Track(path=path, error=(reason[-1].strip() if reason else "no audio")[:300])

    if len(pend):                                         # the final bit, shorter than 100 ms
        missing = (-len(pend)) % WINDOW_LEN
        if missing:
            pend = np.concatenate([pend, np.zeros((missing, 2), dtype=np.float32)])
        v = pend.reshape(-1, WINDOW_LEN, 2)
        peaks.append(np.abs(v).max(axis=(1, 2)))
        half.append((v * v).mean(axis=(1, 2)))

    peaks = np.concatenate(peaks)
    half = np.concatenate(half)
    z = np.concatenate(zs) if zs else np.zeros(0, dtype=np.float32)
    dur = total / float(FS)
    step = WINDOW_LEN / float(FS)

    title, artist = _tags(text)
    if not title:
        title, a2 = _del_name(path)
        artist = artist or a2

    plays = np.flatnonzero(peaks > LEVEL_BEGINNING)
    if not len(plays):                                    # silent file
        return Track(path=path, dur=dur, cue_in=0.0, cue_out=dur,
                     profile=tuple(dur for _ in THRESHOLDS), lufs=-70.0, peak=0.0,
                     artist=artist, title=title)
    cue_in = max(0.0, plays[0] * step - step)
    ends = np.flatnonzero(peaks > LEVEL_FINAL)
    cue_out = min(dur, (ends[-1] + 1) * step + 0.04)

    # level smoothed over 300 ms and, as a reference, that of the loud passages
    n_suave = 30
    suave = np.convolve(half, np.ones(n_suave) / n_suave, mode="same")
    db = 10.0 * np.log10(np.maximum(suave, 1e-10))
    i0, i1 = int(cue_in / step), max(int(cue_in / step) + 1, int(cue_out / step))
    ref = float(np.percentile(db[i0:i1], 90))
    profile = []
    for u in THRESHOLDS:
        over_ = np.flatnonzero(db >= ref + u)
        t = (over_[-1] + 1) * step if len(over_) else cue_out
        profile.append(float(min(max(t, cue_in), cue_out)))

    return Track(path=path, dur=dur, cue_in=float(cue_in), cue_out=float(cue_out),
                 profile=tuple(profile), lufs=_lufs(z), peak=float(peaks.max()),
                 artist=artist, title=title)


# ---------------------------------------------------------------- cache

class AnalysisCache:
    """Finished analyses, in SQLite. Loaded whole into memory when opened."""

    def __init__(self, path_db: str):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path_db, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS tracks ("
                         "path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, "
                         "version INTEGER, data TEXT)")
        self._db.commit()
        self.mem = {}                 # path -> (size, date, Track)
        for path, size, date, version, data in self._db.execute(
                "SELECT path, size, mtime, version, data FROM tracks"):
            if version != VERSION:
                continue
            try:
                d = json.loads(data)
                d["profile"] = tuple(d.get("profile", ()))
                self.mem[path] = (size, date, Track(path=path, **d))
            except Exception:
                continue

    def find(self, path: str, size: int, date: int):
        e = self.mem.get(path)
        if e is not None and e[0] == size and e[1] == date:
            return e[2]
        return None

    def save(self, p: Track, size: int, date: int) -> None:
        d = {"dur": p.dur, "cue_in": p.cue_in, "cue_out": p.cue_out,
             "profile": list(p.profile), "lufs": p.lufs, "peak": p.peak,
             "artist": p.artist, "title": p.title, "error": p.error}
        self.mem[p.path] = (size, date, p)
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO tracks VALUES (?,?,?,?,?)",
                             (p.path, size, date, VERSION, json.dumps(d, ensure_ascii=False)))
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._db.close()
            except Exception:
                pass
