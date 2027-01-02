# -*- coding: utf-8 -*-
"""
What is known about each song beyond its audio: its category, its year, and when it may play.

Nothing is moved or written in the files: it all lives in music.json, in the data folder. A song nobody
has classified goes on playing like before, in any place of the rotation.

    categories   "80s", "90s", "Hits", "Slow"... whatever the station needs
    clocks       the pattern of an hour: 80s, 90s, Hits, 80s... A time slot that uses a clock looks for a
                 song of each category in that order (gimel/planner.py), starting over on the hour. An hour
                 with more songs than the clock has steps goes round again
    rules        minutes between two songs by the same artist, hours before a song comes back

Rules and clocks are an order of preference, not a wall: if nothing meets them (a category with three
songs), what breaks them the least goes on air. Silence is never the answer.
"""

import json
import os
import re
import subprocess
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

from .paths import PRIORITY_LOWER, WITHOUT_WINDOW

ANY = ""                     # a step of a clock that takes any song
COLORS = ("#3b82f6", "#a855f7", "#f59e0b", "#14b8a6", "#ef4444", "#84cc16", "#ec4899", "#0ea5e9", "#f97316", "#64748b")
FIELDS = ("category", "year", "artist", "title", "off", "from", "until")
_YEAR = re.compile(r"(?<!\d)(19[3-9]\d|20[0-4]\d)(?!\d)")
_TAG = re.compile(r"^\s+(date|year|TYER|TDRC|TDOR|originaldate|ORIGINALYEAR|WM/Year)\s*:\s*(.+)$", re.I)


def key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


class Music:
    def __init__(self, path: str = ""):
        self.path = path
        self.categories = []             # [{"name", "color"}]
        self.clocks = {}                 # name -> [category, category...]
        self.songs = {}                  # key -> {category, year...}: only what somebody has filled in
        self.version = 0
        self._lock = threading.RLock()
        self._dirty = False
        try:
            with open(path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            self.categories = [c for c in d.get("categories", []) if isinstance(c, dict) and c.get("name")]
            self.clocks = {str(k): [str(x) for x in v] for k, v in d.get("clocks", {}).items() if isinstance(v, list)}
            self.songs = {k: v for k, v in d.get("songs", {}).items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            pass

    def save(self) -> None:
        with self._lock:
            if not self.path or not self._dirty:
                return
            d = {"categories": self.categories, "clocks": self.clocks, "songs": self.songs}
            try:
                with open(self.path + ".tmp", "w", encoding="utf-8") as fh:
                    json.dump(d, fh, ensure_ascii=False, indent=0)
                os.replace(self.path + ".tmp", self.path)
                self._dirty = False
            except OSError:
                pass

    def _changed(self) -> None:
        self._dirty = True
        self.version += 1

    # ------------------------------------------------------------ songs

    def get(self, path: str) -> dict:
        return self.songs.get(key(path), {})

    def set(self, paths: list, **fields) -> None:
        """Change those fields of many songs at once. An empty value clears the field."""
        with self._lock:
            for p in paths:
                k = key(p)
                d = self.songs.setdefault(k, {})
                for f, v in fields.items():
                    if f in FIELDS:
                        if v in ("", None, False, 0):
                            d.pop(f, None)
                        else:
                            d[f] = v
                if not d:
                    del self.songs[k]
            self._changed()
            self.save()

    def category(self, path: str) -> str:
        return self.songs.get(key(path), {}).get("category", "")

    def artist(self, track) -> str:
        return (self.songs.get(key(track.path), {}).get("artist") or track.artist or "").strip().lower()

    def limited(self) -> bool:
        """Whether any song has dates or is switched off."""
        return any(d.get("off") or d.get("from") or d.get("until") for d in self.songs.values())

    def may_play(self, path: str, t: float) -> bool:
        """Whether the song is allowed that day: not switched off and within its dates."""
        d = self.songs.get(key(path))
        if not d:
            return True
        if d.get("off"):
            return False
        if d.get("from") or d.get("until"):
            day = time.strftime("%Y-%m-%d", time.localtime(t))
            return (d.get("from") or "") <= day <= (d.get("until") or "9999")
        return True

    # ------------------------------------------------------------ categories and clocks

    def add_category(self, name: str, color: str = "") -> bool:
        name = name.strip()
        with self._lock:
            if not name or any(c["name"] == name for c in self.categories):
                return False
            self.categories.append({"name": name, "color": color or COLORS[len(self.categories) % len(COLORS)]})
            self._changed()
            self.save()
        return True

    def rename_category(self, old: str, new: str) -> bool:
        new = new.strip()
        with self._lock:
            if not new or any(c["name"] == new for c in self.categories):
                return False
            for c in self.categories:
                if c["name"] == old:
                    c["name"] = new
            for d in self.songs.values():
                if d.get("category") == old:
                    d["category"] = new
            for k, steps in self.clocks.items():
                self.clocks[k] = [new if x == old else x for x in steps]
            self._changed()
            self.save()
        return True

    def remove_category(self, name: str) -> None:
        with self._lock:
            self.categories = [c for c in self.categories if c["name"] != name]
            for k in list(self.songs):
                if self.songs[k].get("category") == name:
                    del self.songs[k]["category"]
                    if not self.songs[k]:
                        del self.songs[k]
            self.clocks = {k: [x for x in v if x != name] for k, v in self.clocks.items()}
            self._changed()
            self.save()

    def color(self, name: str) -> str:
        return next((c.get("color", "") for c in self.categories if c["name"] == name), "")

    def set_clock(self, name: str, steps) -> None:
        """Without steps (None), it is deleted."""
        with self._lock:
            if steps is None:
                self.clocks.pop(name, None)
            else:
                self.clocks[name] = list(steps)
            self._changed()
            self.save()

    def clock(self, name: str) -> list:
        """The steps of a clock, without the categories that no longer exist."""
        names = {c["name"] for c in self.categories}
        return [x for x in self.clocks.get(name, ()) if x == ANY or x in names]

    # ------------------------------------------------------------ proposing categories

    def propose_decades(self, ffmpeg: str, tracks: list, progress=None, cancel=None) -> int:
        """
        Put the songs without a category in that of their decade, by the year in their tags. Returns how
        many. Whatever has a category already is not touched, and what has no year stays as it was.
        """
        pend = [p for p in tracks if not self.category(p)]
        done, n = 0, 0

        def one(p):
            if cancel is not None and cancel():
                return p, None
            return p, self.get(p).get("year") or year_of(ffmpeg, p)
        found = {}
        with ThreadPoolExecutor(3) as ex:
            for p, y in ex.map(one, pend):
                n += 1
                if y:
                    found[p] = int(y)
                if progress is not None:
                    progress(n, len(pend))
        with self._lock:
            for p, y in found.items():
                name = decade(y)
                if not any(c["name"] == name for c in self.categories):
                    self.categories.append({"name": name, "color": COLORS[len(self.categories) % len(COLORS)]})
                d = self.songs.setdefault(key(p), {})
                d["year"], d["category"] = y, name
                done += 1
            self._changed()
            self.save()
        return done


def longest_ago(paths: list, plays: dict) -> list:
    """
    The songs with the one that has gone longest without playing first. It is the order of a clock: each
    category wears out at its own pace, so a shuffled cycle of the whole folder is no use. The order is
    stirred a little so that a category does not always come out in the same sequence.
    """
    ks = {p: key(p) for p in paths}
    times = {p: plays[k][0] for p, k in ks.items() if k in plays}
    span = (max(times.values()) - min(times.values())) if len(times) > 1 else 0.0
    first = min(times.values(), default=0.0)

    def rank(p):
        t = times.get(p)
        h = zlib.crc32(("%s|%s" % (ks[p], t)).encode("utf-8", "replace")) / 4294967296.0
        return (0, h) if t is None else (1, t - first + 0.15 * span * h)
    return sorted(paths, key=rank)


def decade(year: int) -> str:
    """1984 -> "80s", 2003 -> "2000s": the same in every language."""
    d = int(year) // 10 * 10
    return "%ds" % (d % 100) if d < 2000 else "%ds" % d


def year_of(ffmpeg: str, path: str) -> int:
    """
    The year in the tags of a file (0 if there is none). Of several, the earliest: that of a compilation is
    that of the compilation, and the original one, if it is there, comes before.
    """
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-i", path], capture_output=True, timeout=20,
                           stdin=subprocess.DEVNULL, creationflags=WITHOUT_WINDOW | PRIORITY_LOWER)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    years = []
    for line in r.stderr.decode("utf-8", "replace").splitlines():
        m = _TAG.match(line)
        y = _YEAR.search(m.group(2)) if m else None
        if y:
            years.append(int(y.group(1)))
    return min(years) if years else 0


class Rules:
    """
    The rules for one pass of the planner: when each song and each artist plays, counting what has been on
    air and what is being placed.
    """

    def __init__(self, music: Music, plays: dict, artist_minutes: float, title_hours: float):
        self.music = music
        self._title = max(0.0, title_hours) * 3600.0
        self._artist = max(0.0, artist_minutes) * 60.0
        self.by_artist = artist_minutes > 0
        self._plays = plays                # key -> (time, artist): what has been on air
        self.log = []                      # what has been placed in this pass: (key, artist, time)
        self._when = {}
        self._artists = {}
        for k, (t, a) in plays.items():
            if a:
                self._artists.setdefault(a, []).append(t)

    def note(self, track, t: float) -> None:
        k, a = key(track.path), self.music.artist(track)
        self.log.append((k, a, t))
        self._when.setdefault(k, []).append(t)
        if a:
            self._artists.setdefault(a, []).append(t)

    def rewind(self, n: int) -> None:
        """Forget what was placed after the first n."""
        while len(self.log) > n:
            k, a, t = self.log.pop()
            self._when[k].remove(t)
            if a:
                self._artists[a].remove(t)

    def count(self, begin: float, end: float) -> int:
        """How many songs play in that stretch: this is how a clock knows which step it is on."""
        return len({(k, round(t / 20.0)) for k, _, t in self.log if begin - 1.0 <= t < end - 0.5}
                   | {(k, round(t / 20.0)) for k, (t, _) in self._plays.items() if begin - 1.0 <= t < end - 0.5})

    def broken(self, track, t: float) -> float:
        """0 if the song can play at that time; the more, the worse."""
        res = 0.0
        if not self.music.may_play(track.path, t):
            return 1000.0
        if self._title:
            k = key(track.path)
            times = list(self._when.get(k, ()))
            if k in self._plays:
                times.append(self._plays[k][0])
            for x in times:
                res += max(0.0, 1.0 - abs(t - x) / self._title)
        if self._artist:
            for x in self._artists.get(self.music.artist(track), ()):
                res += max(0.0, 1.0 - abs(t - x) / self._artist)
        return res
