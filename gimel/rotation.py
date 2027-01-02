# -*- coding: utf-8 -*-
"""
Rotation: the order in which the audio of each folder or playlist comes out.

Shuffled, it is a deck of cards: each audio plays once per cycle, and none is repeated until all have
played. Cycles are shuffled in advance (there are always at least two ready) and kept on disk, so
closing the program does not restart the rotation and what is announced as "coming up" does not change
from one moment to the next.

The planner can take a song from deeper in the queue to make the hour fit; that only brings it forward,
it does not repeat it: it is removed from its cycle and the rest stay in place.

In sequential order the list is followed, remembering which position it was at (not just which audio: a
list can have the same one twice).
"""

import json
import os
import random
from collections import deque


class Rotation:
    def __init__(self, path_json: str):
        self.path = path_json
        self.e = {}
        self._sec = {}                    # key -> the sequential list, as it was last time
        self._dirty = False
        try:
            with open(path_json, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                self.e = d
        except Exception:
            self.e = {}

    @staticmethod
    def key(source: str, order: str) -> str:
        return os.path.normcase(os.path.abspath(source)) + "|" + order

    def _state(self, key: str) -> dict:
        st = self.e.get(key)
        if not isinstance(st, dict):
            st = self.e[key] = {}
        st.setdefault("cycles", [])
        st.setdefault("known", [])
        st.setdefault("rec", [])
        st.setdefault("last", "")
        return st

    def queue(self, source: str, order: str, paths: list, artist=None,
              separate: int = 3, least: int = 150) -> list:
        """The order in which the next audio will come out (with repeats if there are few)."""
        if not paths:
            return []
        key = self.key(source, order)
        st = self._state(key)
        if order == "sequential":
            self._sec[key] = list(paths)
            i = self._place_(st, paths) + 1
            cycle = paths[i:] + paths[:i]
            res = list(cycle)
            while len(res) < least:
                res += cycle
            return res

        joined = set(paths)
        if joined != set(st["known"]):
            known = set(st["known"])
            cycles = [[r for r in c if r in joined] for c in st["cycles"]]
            cycles = [c for c in cycles if c]
            for r in paths:                               # what is new enters every cycle
                if r not in known:
                    for c in cycles:
                        c.insert(random.randint(0, len(c)), r)
            st["cycles"] = cycles
            st["known"] = sorted(joined)
            self._dirty = True
        total = sum(len(c) for c in st["cycles"])
        while (total < least or len(st["cycles"]) < 2) and len(st["cycles"]) < 400:
            previous = [r for c in st["cycles"][-1:] for r in c] or st["rec"]
            c = self._shuffle(paths, previous, artist, separate)
            st["cycles"].append(c)
            total += len(c)
            self._dirty = True
        return [r for c in st["cycles"] for r in c]

    @staticmethod
    def _shuffle(paths: list, previous: list, artist, separate: int) -> list:
        """
        A new cycle. The last ones of the previous cycle cannot fall at the start of this one, and the same
        artist is kept apart if possible.
        """
        pend = list(paths)
        random.shuffle(pend)
        # the second half of the previous cycle does not fall in the first half of this one: between
        # two plays of the same audio there is at least half a folder
        k = len(paths) // 2
        avoid = set(previous[-k:]) if k else set()
        last = deque(maxlen=max(0, separate))
        if artist and separate > 0:
            for r in previous[-separate:]:
                last.append(artist(r))
        res = []
        while pend:
            chosen = None
            fallback = None
            for i, r in enumerate(pend[:40]):
                if len(res) < k and r in avoid:
                    continue
                if fallback is None:
                    fallback = i
                a = artist(r) if artist else ""
                if a and a in last:
                    continue
                chosen = i
                break
            if chosen is None:
                chosen = fallback if fallback is not None else 0
            r = pend.pop(chosen)
            res.append(r)
            if artist and separate > 0:
                last.append(artist(r))
        return res

    @staticmethod
    def _place_(st: dict, paths: list) -> int:
        """The position in the list of the last one played (-1: nothing yet)."""
        last, pos = st["last"], st.get("pos", -1)
        if not last:
            return -1
        if isinstance(pos, int) and 0 <= pos < len(paths) and paths[pos] == last:
            return pos
        try:
            return paths.index(last)                       # the list has changed: wherever it is now
        except ValueError:
            return -1

    def rest(self, source: str, paths: list) -> list:
        """What is left of a single-use list (an imported log): it does not start over."""
        key = self.key(source, "sequential")
        self._sec[key] = list(paths)
        return paths[self._place_(self._state(key), paths) + 1:]

    def consume(self, source: str, order: str, path: str) -> None:
        """This audio has now been on air."""
        key = self.key(source, order)
        st = self._state(key)
        if order == "sequential":
            paths = self._sec.get(key) or []
            i = self._place_(st, paths)
            st["pos"] = next((j % len(paths) for j in range(i + 1, i + 1 + len(paths))
                              if paths[j % len(paths)] == path), -1)
            st["last"] = path
        else:
            for c in st["cycles"] if order != "clock" else ():
                if path in c:
                    c.remove(path)
                    break
            st["cycles"] = [c for c in st["cycles"] if c]
        st["rec"].append(path)
        del st["rec"][:-300]
        self._dirty = True

    def cycle(self, source: str, order: str) -> list:
        """What is left to play of the current cycle (empty in sequential order)."""
        cycles = self._state(self.key(source, order))["cycles"]
        return list(cycles[0]) if cycles and order != "sequential" else []

    def recent(self, source: str, order: str) -> list:
        return list(self._state(self.key(source, order))["rec"])

    def save(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.e, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            self._dirty = True
