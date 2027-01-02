# -*- coding: utf-8 -*-
"""
Broadcast log: one line for each audio that goes on air, with its real time. One CSV file per day in
the "registro" folder (it backs up the proof of play). The last lines are also kept in memory for
the interface.
"""

import csv
import io
import os
import threading
from collections import deque
from datetime import datetime

from .language import N_
from .locales.es import TEXTS as SPANISH

FIELDS = ("date", "hour", "kind", "title", "artist", "seconds", "remark", "file")
HEADER_ES = ("fecha", "hora", "tipo", "titulo", "artista", "segundos", "nota", "fichero")

# The file is always written in Spanish, whatever the language of the program: nobody could filter a
# log with its kinds in two languages, and the files of previous versions are like that. In memory
# the columns have English names, and the interfaces translate the kind when showing it.
NAMES = {"song": N_("Song"), "jingle": N_("Jingle"), "time_signal": N_("Time signal"),
         "event": N_("Event"), "spot": N_("Spot"), "filler": N_("Filler"),
         "ad_jingle": N_("Block jingle"), "cue": N_("CUE"), "silence": N_("Silence"),
         "system": N_("System"), "aux_list": N_("Aux"), "cartwall": N_("Cart wall"),
         "network": N_("Network join"), "emergency": N_("Emergency"),
         "program": N_("Programme"), "spot_not_aired": N_("Spot not aired"), "spot_interrupted": N_("Interrupted spot")}

CUT = "cut"            # remark of a spot whose ending was cut
PENDING = ".pendiente"  # YYYY-MM-DD.pendiente: what could not be written to that day's .csv


_REMARKS = {CUT: "cortada"}
_KINDS_ES = {SPANISH.get(v, v): v for v in NAMES.values()}
_TITLES_ES = {v: k for k, v in SPANISH.items()}


def _to_file(kind: str, title: str, remark: str) -> tuple:
    """What goes to the .csv: the kind, the title of the system lines and the fixed remarks, in Spanish."""
    name = NAMES.get(kind, kind)
    return SPANISH.get(name, name), SPANISH.get(title, title) if kind == "system" else title, _REMARKS.get(remark, remark)


def _from_file(row: dict) -> dict:
    """A line of the .csv with the keys in FIELDS and its kind in English."""
    d = {k: row.get(es) or "" for k, es in zip(FIELDS, HEADER_ES)}
    d["kind"] = _KINDS_ES.get(d["kind"], d["kind"])
    if d["kind"] == NAMES["system"]:
        d["title"] = _TITLES_ES.get(d["title"], d["title"])
    return d


class BroadcastLog:
    def __init__(self, folder: str = ""):
        self.folder = folder
        self.last = deque(maxlen=500)
        self._lock = threading.Lock()
        self._pend = {}               # file -> lines not written yet
        if folder:
            os.makedirs(folder, exist_ok=True)

    def write(self, when: float, kind: str, title: str = "", artist: str = "",
              seconds: float = 0.0, remark: str = "", file: str = "") -> None:
        d = datetime.fromtimestamp(when)
        kind_es, title_es, remark_es = _to_file(kind, title, remark)
        row = (d.strftime("%Y-%m-%d"), d.strftime("%H:%M:%S.") + "%03d" % (d.microsecond // 1000),
               kind_es, title_es, artist, "%.1f" % seconds, remark_es, file)
        self.last.append({"t": when, "kind": kind, "title": title, "artist": artist,
                          "dur": seconds, "remark": remark})
        if not self.folder:
            return
        path = os.path.join(self.folder, d.strftime("%Y-%m-%d") + ".csv")
        with self._lock:
            # if the .csv is open in Excel it cannot be written: the line waits in memory and in a
            # file next to it, and goes in as soon as possible. None is lost
            self._pend.setdefault(path, self._read_pending(path)).append(row)
            if not self._flush_to(path):
                self._note_pending(path, row)

    @staticmethod
    def _beside(path: str) -> str:
        return path[:-4] + PENDING

    def _read_pending(self, path: str) -> list:
        try:
            with open(self._beside(path), "r", encoding="utf-8", newline="") as fh:
                return [tuple(f) for f in csv.reader(fh, delimiter=";") if len(f) == len(HEADER_ES)]
        except OSError:
            return []

    def _note_pending(self, path: str, row) -> None:
        try:
            with open(self._beside(path), "a", encoding="utf-8", newline="") as fh:
                csv.writer(fh, delimiter=";").writerow(row)
        except OSError:
            pass                                          # disk full: memory still has it, and the broadcast goes on

    def _flush_to(self, path: str) -> bool:
        """A day's pending lines, to its .csv. False if that is not possible."""
        rows = self._pend.get(path) or []
        try:
            new = not os.path.exists(path) or not os.path.getsize(path)
            out = io.StringIO()
            w = csv.writer(out, delimiter=";")
            if new:
                w.writerow(HEADER_ES)
            w.writerows(rows)
            with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as fh:
                fh.write(out.getvalue())                  # in one go: either everything goes in or nothing does
        except OSError:
            return False
        self._pend.pop(path, None)
        try:
            os.remove(self._beside(path))
        except OSError:
            pass
        return True

    def flush(self) -> None:
        """Try again what could not be written. Called by the playout every few seconds."""
        if not self.folder:
            return
        with self._lock:
            try:
                for f in os.listdir(self.folder):        # also what a previous session left
                    if f.endswith(PENDING):
                        path = os.path.join(self.folder, f[:-len(PENDING)] + ".csv")
                        if path not in self._pend:
                            self._pend[path] = self._read_pending(path)
            except OSError:
                pass
            for path in list(self._pend):
                self._flush_to(path)

    def days(self) -> list:
        """Dates (YYYY-MM-DD) with a log, most recent first."""
        if not self.folder:
            return []
        try:
            return sorted((f[:-4] for f in os.listdir(self.folder) if f.endswith(".csv")),
                          reverse=True)
        except OSError:
            return []

    def read(self, date: str, limit: int = 5000) -> list:
        """The lines of a day, as dicts with the keys in FIELDS."""
        if not self.folder or not date.replace("-", "").isdigit():
            return []
        path = os.path.join(self.folder, date + ".csv")
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh, delimiter=";"))
        except OSError:
            rows = []
        with self._lock:
            wait = self._pend.get(path) or self._read_pending(path)
            rows += [dict(zip(HEADER_ES, f)) for f in wait]
        return [_from_file(f) for f in rows[-limit:]]
