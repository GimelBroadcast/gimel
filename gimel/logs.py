# -*- coding: utf-8 -*-
"""
Imported logs: the music or the ads sent by a scheduling program (MusicMaster, Selector,
Powergold, the ad traffic one) instead of GIMEL's rotation.

Those programs export the day's log to a text file with one line per audio. Each does it
its own way and nearly all let you set up the columns, so no particular format is
expected here: from each line we take the TIME (HH:MM or HH:MM:SS, if it has one; if not,
the last one seen), the DATE (if it has one) and the AUDIO, which can be

    a full path              D:\\Music\\Artist - Title.mp3
    a file name              Artist - Title.mp3   (looked up in the audio folder)
    a cart number            004512               (the file whose name starts with it)

What is imported is left in a folder, one .m3u8 per hour (music) or per ad break (hour
and minute of the block):

    2026-11-24 14.m3u8          the music from 14 to 15
    2026-11-24 14-30.m3u8       the spots of the 14:30 block

A slot with the order "Imported log" and that folder as its source plays each hour's list,
in order (if there is none, it falls back to the general programming). An ad block with
the order "Imported log" does the same with its break. GIMEL still makes the hour fit: if
the log has more music than fits, the last songs do not come in; if it has less, the
general programming completes it.

The proof of play of what is imported comes from the broadcast log (see
gimel/certificate.py): each spot aired is there with its real time.
"""

import os
import re
from datetime import date, datetime

from .library import _natural
from .language import tr
from .paths import EXT_AUDIO, is_audio

_HOUR = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?![\d:])")
_DATES = (
    (re.compile(r"(?<!\d)(20\d\d)[-/.](\d\d?)[-/.](\d\d?)(?!\d)"), "amd"),
    (re.compile(r"(?<!\d)(\d\d?)[-/.](\d\d?)[-/.](20\d\d)(?!\d)"), "dma"),
)
_DATE_NAME = (
    (re.compile(r"(?<!\d)(20\d\d)(\d\d)(\d\d)(?!\d)"), "amd"),
    (re.compile(r"(?<!\d)(\d\d)(\d\d)(\d\d)(?!\d)"), "amd2"),      # YYMMDD
)
_EXT = "|".join(e.lstrip(".") for e in EXT_AUDIO)
_PATH = re.compile(r"((?:[A-Za-z]:|\\\\[^\\/;,\t|\"]+)[\\/][^;\t|\"]*?\.(?:%s))(?=$|[;,\t|\"\s])" % _EXT, re.I)
_NAME = re.compile(r"([^;\t|\"\\/]+?\.(?:%s))(?=$|[;,\t|\"])" % _EXT, re.I)
_CART = re.compile(r"(?<![\d:.\-/])(\d{3,8})(?![\d:.\-/])")


def hour_file_name(day: date, hour: int) -> str:
    return "%s %02d.m3u8" % (day.isoformat(), hour)


def break_file_name(day: date, hour: int, minute: int) -> str:
    return "%s %02d-%02d.m3u8" % (day.isoformat(), hour, minute)


def hour_file(folder: str, h0: float) -> str:
    """The imported log of the hour starting at h0, or "" if there is none."""
    d = datetime.fromtimestamp(h0 + 1)
    path = os.path.join(folder, hour_file_name(d.date(), d.hour))
    return path if os.path.isfile(path) else ""


def break_file(folder: str, h0: float, minute: int) -> str:
    d = datetime.fromtimestamp(h0 + 1)
    path = os.path.join(folder, break_file_name(d.date(), d.hour, minute))
    return path if os.path.isfile(path) else ""


def _date(text: str, patterns):
    for rx, shape in patterns:
        m = rx.search(text)
        if not m:
            continue
        try:
            a, b, c = (int(x) for x in m.groups())
            if shape == "amd":
                return date(a, b, c)
            if shape == "dma":
                return date(c, b, a)
            if shape == "amd2":
                return date(2000 + a, b, c)
        except ValueError:
            continue
    return None


class Carts:
    """The audio of a folder, by file name and by the number it starts with."""

    def __init__(self, folder: str):
        self.by_name = {}
        self.by_number = {}
        if not folder or not os.path.isdir(folder):
            return
        for root, _, files in os.walk(folder):
            for f in sorted(files, key=_natural):
                if not is_audio(f):
                    continue
                path = os.path.join(root, f)
                self.by_name.setdefault(f.lower(), path)
                m = re.match(r"\s*0*(\d+)", f)
                if m:
                    self.by_number.setdefault(m.group(1), path)

    def find(self, line: str) -> str:
        m = _PATH.search(line)
        if m:
            return os.path.normpath(m.group(1).strip())
        m = _NAME.search(line)
        if m:
            name = os.path.basename(m.group(1).strip())
            if name.lower() in self.by_name:
                return self.by_name[name.lower()]
        without_hours = _HOUR.sub(" ", line)
        for m in _CART.finditer(without_hours):
            r = self.by_number.get(m.group(1).lstrip("0") or "0")
            if r:
                return r
        return ""


def read(path: str, day_date=None, audio_folder: str = ""):
    """
    The entries of a log file: [(date, hour, minute, second, path)]. Also returns the
    lines that had an audio that was not found.
    """
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    day = day_date or _date(os.path.basename(path), _DATE_NAME) or date.today()
    cart = Carts(audio_folder)
    inputs, lost = [], []
    h = m = s = None
    for line in text.splitlines():
        l = line.strip()
        if not l or l.startswith("#"):
            continue
        f = _date(l, _DATES)
        if f is not None and day_date is None:
            day = f
        mh = _HOUR.search(l)
        if mh:
            h, m, s = int(mh.group(1)), int(mh.group(2)), int(mh.group(3) or 0)
        audio = cart.find(l)
        if not audio:
            if _NAME.search(l) or (_CART.search(_HOUR.sub(" ", l)) and audio_folder):
                lost.append(l)
            continue
        if h is None:
            lost.append(l)
            continue
        inputs.append((day, h, m, s, audio))
    return inputs, lost


def import_file(path: str, target: str, kind: str = "music", day_date=None, audio_folder: str = "") -> str:
    """
    Turn a log file into the lists per hour (music) or per break (ads) in `target`.
    Returns a summary to show. Raises if the file cannot be read or has nothing.
    """
    inputs, lost = read(path, day_date, audio_folder)
    if not inputs:
        raise ValueError(tr("That file has no line with a time and an audio file."))
    os.makedirs(target, exist_ok=True)
    groups = {}
    for day, h, m, s, audio in inputs:
        key = hour_file_name(day, h) if kind == "music" else break_file_name(day, h, m)
        groups.setdefault(key, []).append((h, m, s, audio))
    for name, rows in groups.items():
        lines = ["#EXTM3U", "# " + tr("Log imported from %s") % os.path.basename(path)]
        for h, m, s, audio in rows:
            lines.append("#GIMEL-HORA:%02d:%02d:%02d" % (h, m, s))
            lines.append(audio)
        tmp = os.path.join(target, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(tmp, os.path.join(target, name))
    missing = sum(1 for *_, a in inputs if not os.path.isfile(a))
    text = tr("%d audio files in %d lists (%s).") % (
        len(inputs), len(groups), tr("one per hour") if kind == "music" else tr("one per break"))
    if missing:
        text += " " + tr("%d are not on disk.") % missing
    if lost:
        text += " " + tr("%d lines without a recognizable audio file.") % len(lost)
    return text
