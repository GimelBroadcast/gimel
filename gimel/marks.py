# -*- coding: utf-8 -*-
"""
Intro marks: up to which second of each song one can talk before the vocals come in.

There is no reliable way of knowing it from the audio, so it is marked by hand: pressing
"Mark intro" just as the vocals come in, with the song on air or in preview, or typing
the seconds. They are kept in marks.json and apply to the whole program: the on-air page,
the aux lists and the presenter screen show the intro countdown.
"""

import json
import os
import threading


class Marks:
    def __init__(self, path: str = ""):
        self.path = path
        self._d = {}
        self._lock = threading.Lock()
        if path:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    d = json.load(fh)
                if isinstance(d, dict):
                    self._d = {str(k): v for k, v in d.items() if isinstance(v, dict)}
            except (OSError, ValueError):
                pass

    @staticmethod
    def _key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path)) if path and "://" not in path else path

    def intro(self, path: str) -> float:
        """Seconds of intro (from the start of what plays), or 0 if not marked."""
        if not path:
            return 0.0
        m = self._d.get(self._key(path))
        try:
            return float(m.get("intro", 0.0)) if m else 0.0
        except (TypeError, ValueError):
            return 0.0

    def set_intro(self, path: str, seconds: float) -> None:
        seconds = max(0.0, round(float(seconds), 1))
        with self._lock:
            k = self._key(path)
            if seconds <= 0.05:
                self._d.get(k, {}).pop("intro", None)
                if k in self._d and not self._d[k]:
                    del self._d[k]
            else:
                self._d.setdefault(k, {})["intro"] = seconds
            self._save()

    def _save(self) -> None:
        if not self.path:
            return
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._d, fh, ensure_ascii=False, indent=0)
            os.replace(tmp, self.path)
        except OSError:
            pass
