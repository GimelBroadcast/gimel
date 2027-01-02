# -*- coding: utf-8 -*-
"""
GIMEL Monitor: it listens to the stations from outside, like one more listener, and warns when something is
wrong: the stream is down, there is silence, it is distorted or far too quiet, or the title has not changed
for hours.

It is meant for another machine, in another place: the one that broadcasts cannot warn that the power has
gone. It also keeps what was really heard (one MP3 per hour) and the history of every failure.
"""

import csv
import os
import re
import subprocess
import threading
import time
import typing
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from . import config as config_module
from . import paths
from .alerts import Alerts as Teller
from .config import Alerts
from .language import N_, tr
from .remote import Door

RATE = 24000
_TITLE = re.compile(r"StreamTitle\s*:\s*(.*)$")


@dataclass
class Target:
    name: str = N_("Station")
    active: bool = True
    url: str = ""
    down_after: float = 20.0         # s without the stream before warning
    silence_after: float = 30.0
    threshold_db: float = -50.0
    title_hours: float = 0.0         # the title without changing for this long; 0 = do not watch it
    quality: bool = True             # also warn about distortion and a very low level
    record: bool = False
    folder: str = ""
    days: int = 30


@dataclass
class MonitorConfig:
    targets: typing.List[Target] = field(default_factory=list)
    alerts: Alerts = field(default_factory=lambda: Alerts(active=True))
    control_key: str = ""
    language: str = "es"


STATES = {"": N_("connecting…"), "ok": N_("fine"), "down": N_("down"), "silence": N_("silence"),
          "low": N_("very low"), "clipping": N_("distorted"), "title": N_("stuck title")}


class Listener:
    """One station."""

    def __init__(self, ffmpeg: str, t: Target, tell: Teller, history):
        self.t = t
        self.state = ""
        self.title = ""
        self.vu = [0.0, 0.0]
        self.since = time.time()          # of the current state
        self.detail = ""
        self.level_db = -90.0             # average of the last few minutes
        self._ffmpeg = ffmpeg
        self._tell = tell
        self._history = history
        self._t_title = time.time()
        self._t_audio = self._t_sound = time.monotonic()
        self._levels = deque(maxlen=1200)     # one every 250 ms: 5 minutes
        self._clips = deque(maxlen=240)
        self._proc = None
        self._end = False
        threading.Thread(target=self._listen, daemon=True, name="monitor").start()

    def close(self) -> None:
        self._end = True
        p = self._proc
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass

    def _command(self) -> list:
        o = [self._ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-v", "verbose", "-user_agent", "GIMEL Monitor",
             "-rw_timeout", "15000000", "-i", self.t.url.strip(), "-map", "0:a:0", "-vn", "-ac", "2", "-ar", str(RATE),
             "-f", "f32le", "pipe:1"]
        if self.t.record and self.t.folder.strip():
            os.makedirs(self.t.folder, exist_ok=True)
            name = re.sub(r'[\\/:*?"<>|%]+', "_", self.t.name).strip() or "station"
            # one file per hour, cut by the clock. -n is no good: each connection opens its own
            o += ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-b:a", "64k", "-f", "segment", "-segment_time", "3600",
                  "-segment_atclocktime", "1", "-strftime", "1", "-reset_timestamps", "1",
                  os.path.join(self.t.folder, name + " %Y-%m-%d %H%M%S.mp3")]
        return o

    def _listen(self) -> None:
        wait = 1.0
        while not self._end:
            self.detail = ""
            try:
                p = self._proc = subprocess.Popen(self._command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                  stdin=subprocess.DEVNULL, creationflags=paths.WITHOUT_WINDOW)
            except OSError as e:
                self.detail = str(e)
                return
            threading.Thread(target=self._notes, args=(p,), daemon=True).start()
            n = RATE // 4 * 8
            heard = False
            while not self._end:
                b = p.stdout.read(n)
                if len(b) < n:
                    break
                heard, wait = True, 1.0
                self._measure(np.frombuffer(b, dtype="<f4").reshape(-1, 2))
            try:
                p.kill()
            except OSError:
                pass
            p.stdout.close()
            p.wait()
            if not self._end:
                time.sleep(wait)
                wait = 1.0 if heard else min(10.0, wait * 1.5)

    def _notes(self, p) -> None:
        for raw in p.stderr:
            line = raw.decode("utf-8", "replace").strip()
            m = _TITLE.search(line)
            if m:
                if m.group(1) != self.title:
                    self.title, self._t_title = m.group(1), time.time()
            elif re.search(r"(?i)error|refused|timed out|not found|failed|403|404", line) and "Metadata" not in line:
                self.detail = line[-160:]
        p.stderr.close()

    def _measure(self, x: np.ndarray) -> None:
        now = time.monotonic()
        self._t_audio = now
        peaks = np.abs(x).max(axis=0)
        self.vu = [float(peaks[0]), float(peaks[1])]
        rms = float(np.sqrt(np.mean(x * x)))
        db = 20 * np.log10(max(rms, 1e-5))
        if 20 * np.log10(max(float(peaks.max()), 1e-5)) > self.t.threshold_db:
            self._t_sound = now
        self._levels.append(db)
        # flat tops: runs of samples stuck at the ceiling
        top = np.abs(x[:, 0]) > 0.995
        self._clips.append(float(np.mean(top[1:] & top[:-1])))
        loud = [v for v in self._levels if v > -60]
        self.level_db = float(np.mean(loud)) if loud else -90.0

    def check(self) -> None:
        """Called every second."""
        t, now = self.t, time.monotonic()
        res = "ok"
        if now - self._t_audio > 3.0:
            self.vu = [0.0, 0.0]
            self._t_sound = now                           # the silence starts counting when it comes back
            res = "down" if now - self._t_audio >= t.down_after else self.state or ""
        elif now - self._t_sound >= t.silence_after:
            res = "silence"
        elif t.quality and len(self._levels) > 480 and self.level_db < -35.0:
            res = "low"
        elif t.quality and len(self._clips) >= 120 and np.mean(list(self._clips)[-120:]) > 0.02:
            res = "clipping"
        elif t.title_hours and self.title and time.time() - self._t_title > t.title_hours * 3600.0:
            res = "title"
        texts = {"down": tr("%s is down: nobody can hear it") % t.name, "silence": tr("%s is silent") % t.name,
                 "low": tr("%s is very low (%.0f dB)") % (t.name, self.level_db),
                 "clipping": tr("%s sounds distorted") % t.name,
                 "title": tr("The title of %s has not changed for %.0f h") % (t.name, t.title_hours)}
        for k, text in texts.items():
            if k == res:
                self._tell.problem(t.name + "|" + k, text)
            else:
                self._tell.ok(t.name + "|" + k)
        if res != self.state:
            self._history(t.name, self.state, res, self.since, self.detail)
            self.state, self.since = res, time.time()

    def clean(self) -> None:
        """Delete the recordings that are too old."""
        t = self.t
        if not t.record or not t.days or not os.path.isdir(t.folder):
            return
        name = re.sub(r'[\\/:*?"<>|%]+', "_", t.name).strip() or "station"
        for f in os.listdir(t.folder):
            p = os.path.join(t.folder, f)
            if re.fullmatch(re.escape(name) + r" \d{4}-\d\d-\d\d \d{6}\.mp3", f) and \
                    time.time() - os.path.getmtime(p) > t.days * 86400:
                try:
                    os.remove(p)
                except OSError:
                    pass


class Monitor:
    def __init__(self, data: str, cfg: MonitorConfig = None):
        self.data = data
        os.makedirs(data, exist_ok=True)
        self.path_cfg = os.path.join(data, "monitor.json")
        self.cfg = cfg or config_module.load_as(MonitorConfig, self.path_cfg)
        self.ffmpeg = paths.find_ffmpeg()
        self.tell = Teller(lambda: self.cfg.alerts, lambda: "GIMEL Monitor")
        self.listeners = []
        self.events = deque(maxlen=300)
        self._end = threading.Event()
        self._load_history()
        self.door = Door("monitor", lambda: "GIMEL Monitor", self.state, lambda d: (False, tr("unknown action")))
        self._apply()
        threading.Thread(target=self._loop, daemon=True, name="monitor-loop").start()

    def _apply(self) -> None:
        keep = []
        for t in self.cfg.targets:
            if not (t.active and t.url.strip()) or not self.ffmpeg:
                continue
            old = next((x for x in self.listeners if x.t == t and x not in keep), None)
            keep.append(old or Listener(self.ffmpeg, t, self.tell, self._note))
        for x in self.listeners:
            if x not in keep:
                x.close()
        self.listeners = keep
        self.door.open(self.cfg.control_key)

    def save_config(self, cfg: MonitorConfig) -> str:
        self.cfg = cfg
        config_module.save(cfg, self.path_cfg)
        self._apply()
        return self.door.error

    def close(self) -> None:
        self._end.set()
        self.door.close()
        for x in self.listeners:
            x.close()

    # ------------------------------------------------------------ history

    def _file(self) -> str:
        return os.path.join(self.data, "monitor-history.csv")

    def _load_history(self) -> None:
        try:
            with open(self._file(), "r", encoding="utf-8", newline="") as fh:
                for r in list(csv.reader(fh))[-300:]:
                    if len(r) == 5:
                        self.events.appendleft({"t": float(r[0]), "name": r[1], "state": r[2], "seconds": float(r[3]),
                                                "detail": r[4]})
        except (OSError, ValueError):
            pass

    def _note(self, name: str, old: str, new: str, since: float, detail: str) -> None:
        """A failure is put on record when it is over, with how long it lasted."""
        if old in ("", "ok"):
            return
        e = {"t": since, "name": name, "state": old, "seconds": time.time() - since, "detail": detail}
        self.events.appendleft(e)
        try:
            with open(self._file(), "a", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow(["%.0f" % e["t"], name, old, "%.0f" % e["seconds"], detail])
        except OSError:
            pass

    def _loop(self) -> None:
        n = 0
        while not self._end.wait(1.0):
            n += 1
            for x in list(self.listeners):
                try:
                    x.check()
                    if n % 3600 == 10:
                        x.clean()
                except Exception:
                    pass

    def state(self) -> dict:
        rows = [{"name": x.t.name, "state": x.state, "since": x.since, "title": x.title, "vu": list(x.vu),
                 "level": x.level_db, "detail": x.detail} for x in list(self.listeners)]
        return {"program": "monitor", "station": "GIMEL Monitor", "on_air": bool(rows),
                "targets": rows, "events": list(self.events)[:100], "clock": time.time(),
                "error": "" if self.ffmpeg else tr("ffmpeg cannot be found."),
                "alerts": [{"t": t, "text": x, "errors": e} for t, x, e in self.tell.sent]}
