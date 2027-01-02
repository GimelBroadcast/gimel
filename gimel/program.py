# -*- coding: utf-8 -*-
"""
Pre-recorded programs: .gpa files (GIMEL Program Audio).

A .gpa is a whole program in a single file: the audio that came out of rendering some hours of
GIMEL, what plays at each moment, and the voice tracks recorded over it with GIMEL Producer. On the
outside it is an uncompressed ZIP:

    program.json        the sheet: name, duration, elements, moments and mix settings
    audio/base.*        the program without voices (MP3, or FLAC if lossless was asked for)
    audio/mix.*         the program with the voices on (only if there are any): this is what goes on air
    voices/NNN.flac     each voice track as it was recorded, to be able to redo the mix

As it is not compressed, ffmpeg reads the audio straight from inside the file (subfile protocol):
for the rest of GIMEL a .gpa is just another audio file, good for a slot, an event, an aux list or
the preview.

    elements    [{t, kind, title, artist, dur, path}]              what plays, in order
    moments     [{id, t, dur, title, before, after, intro, voice}] where to talk
    voice       {file, dur, ofs, db} or None; ofs is the seconds from t at which it comes in

Files made by GIMEL 1.3 have the same things under Spanish names: they are translated when read
(gimel/legacy.py).
"""

import json
import os
import re
import struct
import subprocess
import tempfile
import time
import zipfile

import numpy as np

from .analysis import Track, _lufs, _weights_k
from . import legacy
from .language import tr
from .paths import EXT_PROGRAM, WITHOUT_WINDOW

FS = 48000
SHEET, OLD_SHEET = "program.json", "programa.json"   # OLD_SHEET: that of 1.3, in Spanish
VERSION = 2
MIX = {"duck_db": 10.0, "input": 0.35, "output": 0.8, "voice_lufs": -15.0, "process_voice": True}
CEILING = 0.985


class ProgramError(Exception):
    """Something to tell the user as it is."""


# ---------------------------------------------------------------- reading

def read_sheet(path: str) -> dict:
    try:
        with zipfile.ZipFile(path) as z:
            if SHEET in z.namelist():
                d = json.loads(z.read(SHEET).decode("utf-8"))
            else:
                d = legacy.program_sheet(json.loads(z.read(OLD_SHEET).decode("utf-8")))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        raise ProgramError(tr("Not a GIMEL programme, or damaged: %s") % e)
    if not isinstance(d, dict) or int(d.get("version", 0)) > VERSION:
        raise ProgramError(tr("This programme comes from a newer version of GIMEL."))
    return d


def _chunk(path: str, name: str):
    """(first byte, last + 1) of a ZIP entry, which must be uncompressed."""
    with zipfile.ZipFile(path) as z:
        e = z.getinfo(name)
        if e.compress_type != zipfile.ZIP_STORED:
            raise ProgramError(tr("The audio in this programme is compressed: it cannot be broadcast."))
        with open(path, "rb") as fh:
            fh.seek(e.header_offset)
            hdr = fh.read(30)
        n, m = struct.unpack("<HH", hdr[26:30])
    start = e.header_offset + 30 + n + m
    return start, start + e.file_size


def ffmpeg_input(path: str, what: str = "") -> str:
    """What ffmpeg needs in -i to read the audio of a .gpa. what: "" (what goes on air) | base."""
    d = read_sheet(path)
    name = d["base"] if what == "base" else (d.get("mix_audio") or d["base"])
    a, b = _chunk(path, name)
    return "subfile,,start,%d,end,%d,,:%s" % (a, b, os.path.abspath(path))


def track_from(path: str) -> Track:
    """
    The Track of a .gpa: its duration is in the sheet, and its volume is already even (left alone).
    """
    try:
        d = read_sheet(path)
        ffmpeg_input(path)
        dur = float(d["dur"])
        return Track(path=path, dur=dur, cue_in=0.0, cue_out=dur, title=str(d.get("name") or ""),
                     artist=str(d.get("station") or ""))
    except Exception as e:
        return Track(path=path, error=str(e)[:300])


def cues_of(path: str) -> list:
    """The breaks a program carries: [{"t", "dur", "name"}], from its first second."""
    try:
        return [q for q in read_sheet(path).get("cues", []) if isinstance(q, dict) and "t" in q and "dur" in q]
    except ProgramError:
        return []


def elements_of(path: str) -> list:
    try:
        return [e for e in read_sheet(path).get("elements", []) if isinstance(e, dict) and "t" in e]
    except ProgramError:
        return []


# ---------------------------------------------------------------- encoding

def codec(format: str, bitrate: int = 320) -> list:
    if format == "wav":
        return ["-c:a", "pcm_s16le", "-rf64", "auto"]     # a WAV over 4 GB does not fit in a normal RIFF
    if format == "flac":
        return ["-c:a", "flac", "-sample_fmt", "s16"]
    return ["-c:a", "libmp3lame", "-b:a", "%dk" % int(bitrate)]


class Encoder:
    """
    An audio file written by ffmpeg as it goes. It waits for as long as needed: not for live use.
    """

    def __init__(self, ffmpeg: str, target: str, format: str, bitrate: int = 320, title: str = "", channels: int = 2):
        self.target = target
        self.portion = target + ".parte"
        self.frames = 0
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        order = [ffmpeg, "-y", "-v", "error", "-f", "f32le", "-ar", str(FS), "-ac", str(channels), "-i", "pipe:0"]
        order += codec(format, bitrate)
        if title:
            order += ["-metadata", "title=" + title]
        order += ["-f", format, self.portion]
        self._err = tempfile.TemporaryFile()
        self._p = subprocess.Popen(order, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._err,
                                   creationflags=WITHOUT_WINDOW)

    def set(self, data: np.ndarray) -> None:
        try:
            self._p.stdin.write(np.ascontiguousarray(data, dtype="<f4").tobytes())
        except OSError:
            self.cancel()
            raise ProgramError(tr("Could not write %s: %s") % (self.target, self._reason()))
        self.frames += len(data)

    def _reason(self) -> str:
        try:
            self._err.seek(0)
            return self._err.read().decode("utf-8", "replace").strip()[-300:] or tr("ffmpeg stopped recording")
        except (OSError, ValueError):
            return ""

    def finish(self) -> None:
        try:
            self._p.stdin.close()
        except OSError:
            pass
        if self._p.wait(timeout=300):
            m = self._reason()
            self.cancel()
            raise ProgramError(tr("Could not write %s: %s") % (self.target, m))
        self._err.close()
        os.replace(self.portion, self.target)

    def cancel(self) -> None:
        try:
            self._p.kill()
            self._p.wait(timeout=5)
        except Exception:
            pass
        try:
            self._err.close()
            os.remove(self.portion)
        except OSError:
            pass


def decode(ffmpeg: str, input: str, begin: float = 0.0, dur: float = 0.0, filter_text: str = "",
           channels: int = 2) -> np.ndarray:
    """A chunk of audio, whole in memory (n x channels, float32, 48 kHz)."""
    order = [ffmpeg, "-v", "error", "-nostdin"]
    if begin > 0:
        order += ["-ss", "%.4f" % begin]
    order += ["-i", input, "-map", "0:a:0", "-vn"]
    if dur > 0:
        order += ["-t", "%.4f" % dur]
    if filter_text:
        order += ["-af", filter_text]
    order += ["-ac", str(channels), "-ar", str(FS), "-f", "f32le", "pipe:1"]
    r = subprocess.run(order, capture_output=True, stdin=subprocess.DEVNULL, creationflags=WITHOUT_WINDOW)
    if r.returncode and not r.stdout:
        raise ProgramError(r.stderr.decode("utf-8", "replace").strip()[-300:])
    n = len(r.stdout) // (4 * channels)
    return np.frombuffer(r.stdout, dtype="<f4", count=n * channels).reshape(-1, channels).copy()


def apply_filter(ffmpeg: str, x: np.ndarray, filter_text: str) -> np.ndarray:
    """Run a voice track (mono) through an ffmpeg filter and return it with the same length."""
    p = subprocess.run([ffmpeg, "-v", "error", "-f", "f32le", "-ar", str(FS), "-ac", "1", "-i", "pipe:0",
                        "-af", filter_text, "-ac", "1", "-ar", str(FS), "-f", "f32le", "pipe:1"],
                       input=np.ascontiguousarray(x, dtype="<f4").tobytes(), capture_output=True,
                       creationflags=WITHOUT_WINDOW)
    y = np.frombuffer(p.stdout, dtype="<f4").copy()
    if p.returncode or not len(y):
        return x
    return y[:len(x)] if len(y) >= len(x) else np.concatenate([y, np.zeros(len(x) - len(y), np.float32)])


PROCESS_VOICE = "highpass=f=80,acompressor=threshold=-24dB:ratio=3:attack=8:release=180:makeup=1"


def loudness(x: np.ndarray) -> float:
    """LUFS of a mono voice track (it will sound on both channels)."""
    n = FS // 10
    nb = len(x) // n
    if not nb:
        return -70.0
    esp = np.fft.rfft(x[:nb * n].reshape(nb, n), axis=1)
    z = ((esp.real ** 2 + esp.imag ** 2) * _weights_k(n, FS)[None, :]).sum(axis=1) * 2.0
    return _lufs(z)


# ---------------------------------------------------------------- the program

class Program:
    """A .gpa open for work: it is changed in memory and saved all at once."""

    def __init__(self, ffmpeg: str):
        self.ffmpeg = ffmpeg
        self.path = ""                    # the .gpa on disk ("" if not saved yet)
        self.d = {"version": VERSION, "name": "", "station": "", "dur": 0.0, "elements": [], "moments": [], "cues": [],
                  "mix": dict(MIX)}
        self.voices = {}  # moment id -> mono np.ndarray, as it was recorded
        self._done = {}   # id -> (key, voice already processed and at its level)
        self._audio = ""  # what ffmpeg is given to hear the base
        self._loose = ""  # a base that is not inside a .gpa yet
        self.dirty = False

    # ------------------------------------------------------------ opening and creating

    @classmethod
    def open(cls, ffmpeg: str, path: str) -> "Program":
        p = cls(ffmpeg)
        p.d = read_sheet(path)
        p.d["mix"] = dict(MIX, **(p.d.get("mix") or {}))
        p.path = os.path.abspath(path)
        p._audio = ffmpeg_input(path, "base")
        with zipfile.ZipFile(path) as z:
            for m in p.moments:
                v = m.get("voice")
                if v:
                    fd, tmp = tempfile.mkstemp(suffix=".flac")
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(z.read(v["file"]))
                        p.voices[m["id"]] = decode(ffmpeg, tmp, channels=1)[:, 0]
                    except KeyError:
                        m["voice"] = None
                    finally:
                        os.remove(tmp)
        return p

    @classmethod
    def from_audio(cls, ffmpeg: str, audio: str, name: str = "", station: str = "", elements=(), moments=(),
                   dur: float = 0.0) -> "Program":
        """A new program over any audio file (an MP3, a WAV...)."""
        p = cls(ffmpeg)
        if not dur:
            dur = duration(ffmpeg, audio)
        if dur < 1.0:
            raise ProgramError(tr("That audio cannot be read."))
        p.d.update(name=name or os.path.splitext(os.path.basename(audio))[0], station=station, dur=dur,
                   elements=list(elements), moments=[dict(m) for m in moments],
                   created=time.strftime("%Y-%m-%d %H:%M:%S"))
        p._audio = p._loose = os.path.abspath(audio)
        p.dirty = True
        return p

    @property
    def moments(self) -> list:
        return self.d["moments"]

    @property
    def dur(self) -> float:
        return float(self.d["dur"])

    def moment(self, id_: str) -> dict:
        return next(m for m in self.moments if m["id"] == id_)

    # ------------------------------------------------------------ moments and voices

    def add_moment(self, t: float, dur: float = 15.0) -> dict:
        """A talk spot added by hand."""
        n = 1 + max([int(m["id"]) for m in self.moments if str(m["id"]).isdigit()] or [0])
        songs = [e for e in self.d["elements"] if e["kind"] == "song"]
        before = next((e for e in reversed(songs) if e["t"] <= t), None)
        after = next((e for e in songs if e["t"] > t), None)
        m = {"id": "%03d" % n, "t": round(float(t), 3), "dur": float(dur), "title": tr("Added by hand"),
             "before": name_of(before), "after": name_of(after), "intro": 0.0, "voice": None, "manual": True}
        self.moments.append(m)
        self.moments.sort(key=lambda x: x["t"])
        self.dirty = True
        return m

    def remove_moment(self, id_: str) -> None:
        self.d["moments"] = [m for m in self.moments if m["id"] != id_]
        self.voices.pop(id_, None)
        self.dirty = True

    def set_voice(self, id_: str, x: np.ndarray, ofs: float = 0.0, db: float = 0.0) -> None:
        """The voice track of a moment (mono, 48 kHz). Replaces any previous one."""
        x = np.asarray(x, dtype=np.float32)
        if x.ndim == 2:
            x = x.mean(axis=1)
        m = self.moment(id_)
        m["voice"] = {"file": "voices/%s.flac" % id_, "dur": len(x) / FS, "ofs": float(ofs), "db": float(db)}
        self.voices[id_] = x
        self._done.pop(id_, None)
        self.dirty = True

    def remove_voice(self, id_: str) -> None:
        self.moment(id_)["voice"] = None
        self.voices.pop(id_, None)
        self.dirty = True

    def recorded(self) -> int:
        return sum(1 for m in self.moments if m.get("voice"))

    def ready_voice(self, id_: str) -> np.ndarray:
        """The voice track as it is going to sound: processed, at its level and with soft edges."""
        mz, v = self.d["mix"], self.moment(id_)["voice"]
        key = (mz["process_voice"], mz["voice_lufs"], v["db"])
        h = self._done.get(id_)
        if h is None or h[0] != key:
            x = self.voices[id_]
            if mz["process_voice"]:
                x = apply_filter(self.ffmpeg, x, PROCESS_VOICE)
            l = loudness(x)
            g = min(30.0, mz["voice_lufs"] - l) if l > -60.0 else 0.0
            x = x * np.float32(10.0 ** ((g + v["db"]) / 20.0))
            n = min(len(x) // 2, FS // 100)
            if n:
                r = np.linspace(0.0, 1.0, n, dtype=np.float32)
                x = x.copy()
                x[:n] *= r
                x[-n:] *= r[::-1]
            self._done[id_] = h = (key, x)
        return h[1]

    # ------------------------------------------------------------ mixing

    def _voices(self) -> list:
        """[(frame where it comes in, audio)] of all the voice tracks."""
        res = []
        for m in self.moments:
            if m.get("voice") and m["id"] in self.voices:
                f = int(round((m["t"] + m["voice"]["ofs"]) * FS))
                x = self.ready_voice(m["id"])
                if f < 0:
                    x, f = x[-f:], 0
                res.append((f, x))
        return res

    def mix_down(self, f0: int, base: np.ndarray, voices: list) -> np.ndarray:
        """A chunk of the base (starting at frame f0) with the voice tracks on top, not limited."""
        mz = self.d["mix"]
        n = len(base)
        out = np.array(base, dtype=np.float32)
        g = np.ones(n, dtype=np.float32)
        level = 10.0 ** (-abs(mz["duck_db"]) / 20.0)
        inp, out_len = max(1, int(mz["input"] * FS)), max(1, int(mz["output"] * FS))
        for f, x in voices:
            a, b = f - inp, f + len(x) + out_len
            if b <= f0 or a >= f0 + n:
                continue
            t = np.arange(f0, f0 + n)
            g = np.minimum(g, np.interp(t, (a, f, f + len(x), b), (1.0, level, level, 1.0)).astype(np.float32))
        out *= g[:, None]
        for f, x in voices:
            i, j = max(f, f0), min(f + len(x), f0 + n)
            if j > i:
                out[i - f0:j - f0] += x[i - f:j - f][:, None]
        return out

    def mix_chunk(self, begin: float, dur: float) -> np.ndarray:
        """A chunk of the program as it is going to sound, for the preview."""
        begin = max(0.0, begin)
        x = self.base_chunk(begin, dur)
        return np.clip(self.mix_down(int(round(begin * FS)), x, self._voices()), -CEILING, CEILING)

    def base_chunk(self, begin: float, dur: float) -> np.ndarray:
        return decode(self.ffmpeg, self._audio, max(0.0, begin), dur)

    def export(self, target: str, format: str = "mp3", bitrate: int = 320, progress=None, cancel=None) -> None:
        """The whole program, with its voice tracks, to an audio file."""
        voices = self._voices()
        total = int(round(self.dur * FS))
        cod = Encoder(self.ffmpeg, target, format, bitrate, self.d["name"])
        order = [self.ffmpeg, "-v", "error", "-nostdin", "-i", self._audio, "-map", "0:a:0", "-vn",
                 "-ac", "2", "-ar", str(FS), "-f", "f32le", "pipe:1"]
        p = subprocess.Popen(order, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             creationflags=WITHOUT_WINDOW)
        lim = Limiter()
        f = 0
        try:
            while f < total:
                if cancel is not None and cancel():
                    raise ProgramError(tr("Cancelled."))
                n = min(FS, total - f)
                b = p.stdout.read(n * 8)
                x = np.frombuffer(b, dtype="<f4", count=(len(b) // 8) * 2).reshape(-1, 2)
                if len(x) < n:                            # the base ends a hair early: silence up to the end
                    x = np.concatenate([x, np.zeros((n - len(x), 2), np.float32)])
                y = lim.feed(self.mix_down(f, x, voices))
                if len(y):
                    cod.set(y)
                f += n
                if progress is not None:
                    progress(f / total)
            y = lim.rest()
            if len(y):
                cod.set(y)
        except BaseException:
            cod.cancel()
            raise
        finally:
            p.kill()
            p.stdout.close()
            p.wait()
        cod.finish()

    # ------------------------------------------------------------ saving

    def save(self, path: str = "", format: str = "", bitrate: int = 320, progress=None, cancel=None) -> None:
        """
        Write the .gpa (with the mix done, if there are voice tracks) next to the old one and swap them
        only when it is complete.
        """
        path = os.path.abspath(path or self.path)
        if not path.lower().endswith(EXT_PROGRAM):
            path += EXT_PROGRAM
        os.makedirs(os.path.dirname(path), exist_ok=True)
        d = json.loads(json.dumps(self.d))
        base = self.d.get("base", "") if not self._loose else "audio/base" + _ext_base(self._loose)
        format = format or ("flac" if base.endswith((".flac", ".wav")) else "mp3")
        tmpdir = tempfile.mkdtemp(prefix="gimel-gpa-", dir=os.path.dirname(path))
        tmp = os.path.join(tmpdir, "new.zip")
        try:
            mix = ""
            if self.recorded():
                mix = os.path.join(tmpdir, "mix." + format)
                self.export(mix, format, bitrate, progress, cancel)
            d["base"] = base
            d["mix_audio"] = "audio/mix." + format if mix else ""
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
                z.writestr(SHEET, json.dumps(d, ensure_ascii=False, indent=1))
                if self._loose:
                    z.write(self._loose, base)
                else:
                    with zipfile.ZipFile(self.path) as old_one, old_one.open(base) as a, \
                            z.open(zipfile.ZipInfo(base), "w", force_zip64=True) as b:
                        while True:
                            x = a.read(1 << 20)
                            if not x:
                                break
                            b.write(x)
                if mix:
                    z.write(mix, d["mix_audio"])
                for m in d["moments"]:
                    if m.get("voice"):
                        f = os.path.join(tmpdir, m["id"] + ".flac")
                        c = Encoder(self.ffmpeg, f, "flac", channels=1)
                        c.set(np.clip(self.voices[m["id"]], -1.0, 1.0)[:, None])
                        c.finish()
                        z.write(f, m["voice"]["file"])
            try:
                os.replace(tmp, path)
            except PermissionError:
                raise ProgramError(tr("%s cannot be replaced: it is in use (is it on air?). Save "
                                      "it under another name.") % os.path.basename(path))
        finally:
            for f in os.listdir(tmpdir):
                try:
                    os.remove(os.path.join(tmpdir, f))
                except OSError:
                    pass
            try:
                os.rmdir(tmpdir)
            except OSError:
                pass
        self.d = d
        self.path = path
        self._loose = ""
        self._audio = ffmpeg_input(path, "base")
        self.dirty = False


class Limiter:
    """Looks one block ahead and goes down before the peak arrives, like the engine's."""
    B = 1024

    def __init__(self):
        self._pend = np.zeros((0, 2), dtype=np.float32)
        self._old_one = None
        self._g = 1.0
        self._loose = (self.B / FS) / 0.8

    def _need(self, x) -> float:
        p = float(np.abs(x).max()) if len(x) else 0.0
        return 1.0 if p <= CEILING else CEILING / p

    def _one(self, x, sig) -> np.ndarray:
        obj = min(self._need(x), self._need(sig))
        g1 = obj if obj < self._g else min(obj, self._g + self._loose)
        y = x * np.linspace(self._g, g1, len(x), dtype=np.float32)[:, None] if min(self._g, g1) < 1.0 else x
        self._g = g1
        return np.clip(y, -CEILING, CEILING)

    def feed(self, x: np.ndarray) -> np.ndarray:
        x = np.concatenate([self._pend, x])
        out = []
        k = 0
        while k + self.B <= len(x):
            b = x[k:k + self.B]
            if self._old_one is not None:
                out.append(self._one(self._old_one, b))
            self._old_one = b
            k += self.B
        self._pend = x[k:].copy()
        return np.concatenate(out) if out else np.zeros((0, 2), dtype=np.float32)

    def rest(self) -> np.ndarray:
        out = []
        if self._old_one is not None:
            out.append(self._one(self._old_one, self._pend))
        if len(self._pend):
            out.append(self._one(self._pend, self._pend))
        return np.concatenate(out) if out else np.zeros((0, 2), dtype=np.float32)


def _ext_base(path: str) -> str:
    return os.path.splitext(path)[1].lower() or ".mp3"


def name_of(e) -> str:
    if not e:
        return ""
    return "%s - %s" % (e["artist"], e["title"]) if e.get("artist") else e.get("title", "")


def duration(ffmpeg: str, path: str) -> float:
    """How long an audio file really lasts, by decoding it."""
    p = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-vn", "-ac", "1",
                          "-ar", str(FS), "-f", "s16le", "pipe:1"], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=WITHOUT_WINDOW)
    n = 0
    while True:
        b = p.stdout.read(1 << 20)
        if not b:
            break
        n += len(b)
    p.stdout.close()
    p.wait()
    return n / 2.0 / FS


def safe_file_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or "program"
