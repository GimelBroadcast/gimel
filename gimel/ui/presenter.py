# -*- coding: utf-8 -*-
"""
Presenter screen: a separate window, for the studio monitor, with what has to be watched live and nothing
else. The time, what is playing and how long it has left, the intro countdown (until the vocals come in), what
is left until the next fixed item (the signal, a block, a network join), what comes next and what is playing in
the aux lists. F11 makes it full screen.

It asks the core for nothing: the main window passes it the same snapshot it draws (otherwise, the level meter
there would miss peaks).
"""

from datetime import datetime

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import NAME
from ..language import tr
from . import style
from .widgets import ProgressStrip, Chip, ElidedLabel, Lamp, hms, mmss

AMBER = "#fbbf24"


def _lbl(points: float, bold: bool = False, color: str = style.TEXT, mono: bool = False) -> QLabel:
    w = QLabel("")
    w.setFont(style.mono(points, bold) if mono else style.text(points, bold))
    w.setStyleSheet("color: %s;" % color)
    return w


class PresenterScreen(QWidget):
    def __init__(self, icon=None):
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle("%s · %s" % (NAME, tr("Presenter screen")))
        if icon is not None:
            self.setWindowIcon(icon)
        self.setObjectName("background")
        self.setStyleSheet("QWidget#background { background: #0b0d10; }")
        self.resize(1280, 720)
        QShortcut(QKeySequence("F11"), self, lambda: self.setWindowState(
            self.windowState() ^ Qt.WindowState.WindowFullScreen))
        QShortcut(QKeySequence("Esc"), self, lambda: self.setWindowState(
            self.windowState() & ~Qt.WindowState.WindowFullScreen))

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 26, 36, 26)
        root.setSpacing(10)

        top = QHBoxLayout()
        self.station = _lbl(16, True, style.ACCENT)
        top.addWidget(self.station)
        top.addStretch(1)
        self.lamp = Lamp()
        top.addWidget(self.lamp)
        top.addSpacing(26)
        self.clock = _lbl(54, True, mono=True)
        top.addWidget(self.clock)
        root.addLayout(top)
        self.date = _lbl(13, False, style.DIM)
        self.date.setAlignment(Qt.AlignmentFlag.AlignRight)
        root.addWidget(self.date)
        root.addSpacing(10)

        self.chip = Chip()
        root.addWidget(self.chip)
        self.title = ElidedLabel(style.text(38, True))
        root.addWidget(self.title)
        self.artist = ElidedLabel(style.text(22), style.DIM)
        root.addWidget(self.artist)
        self.bar = ProgressStrip()
        self.bar.setFixedHeight(22)
        root.addWidget(self.bar)

        counts = QHBoxLayout()
        counts.setSpacing(40)
        col = QVBoxLayout()
        col.addWidget(_caption(tr("REMAINING")))
        self.left_ = _lbl(96, True, mono=True)
        col.addWidget(self.left_)
        counts.addLayout(col)
        col = QVBoxLayout()
        self.r_intro = _caption(tr("INTRO"))
        col.addWidget(self.r_intro)
        self.intro = _lbl(96, True, AMBER, mono=True)
        col.addWidget(self.intro)
        counts.addLayout(col)
        counts.addStretch(1)
        col = QVBoxLayout()
        self.r_anchor = _caption("")
        self.r_anchor.setAlignment(Qt.AlignmentFlag.AlignRight)
        col.addWidget(self.r_anchor)
        self.anchor = _lbl(60, True, mono=True)
        self.anchor.setAlignment(Qt.AlignmentFlag.AlignRight)
        col.addWidget(self.anchor)
        counts.addLayout(col)
        root.addLayout(counts)

        root.addStretch(1)
        self.next_item = ElidedLabel(style.text(18), style.TEXT)
        root.addWidget(self.next_item)
        self.aux = QLabel("")
        self.aux.setFont(style.text(15, True))
        self.aux.setStyleSheet("color: #c084fc;")
        root.addWidget(self.aux)
        self.waiting = QLabel("")
        self.waiting.setFont(style.text(22, True))
        self.waiting.setStyleSheet("color: %s;" % AMBER)
        root.insertWidget(root.indexOf(self.next_item), self.waiting)
        self.alarm = QLabel("")
        self.alarm.setFont(style.text(16, True))
        self.alarm.setStyleSheet("color: #ffffff; background: #7f1d1d; border: 1px solid #ef4444; "
                                 "border-radius: 8px; padding: 10px 16px;")
        self.alarm.setVisible(False)
        root.addWidget(self.alarm)

    def refresh(self, e: dict) -> None:
        if not self.isVisible():
            return
        now = e["clock"]
        self.clock.setText(hms(now))
        d = datetime.fromtimestamp(now)
        self.date.setText(d.strftime("%d/%m/%Y"))
        self.station.setText(e.get("station", ""))
        airs = bool(e.get("on_air"))
        self.lamp.set(airs)
        a = e.get("current")
        self.chip.set(a["kind"] if a else "")
        if a and airs:
            va = max(0.0, now - a["t"])
            self.title.set(a["title"])
            self.artist.set(a.get("artist") or "")
            self.bar.set(va / a["dur"] if a["dur"] else 0.0, a["kind"])
            self.left_.setText(mmss(a["dur"] - va))
            intro = a.get("intro") or 0.0
            has = intro > va
            self.intro.setText(mmss(intro - va) if has else "")
            self.r_intro.setVisible(has)
        else:
            self.title.set(tr("Off air") if not airs else "…")
            self.artist.set("")
            self.bar.set(0.0)
            self.left_.setText("--:--")
            self.intro.setText("")
            self.r_intro.setVisible(False)
        an = e.get("anchor")
        if airs and an:
            self.r_anchor.setText((tr("TIME SIGNAL") if an["category"] == "time_signal" else (an.get("name") or tr("BLOCK")).upper()))
            self.anchor.setText(mmss(an["t"] - now))
        else:
            self.r_anchor.setText(tr("TOP OF THE HOUR"))
            self.anchor.setText(mmss(3600 - (d.minute * 60 + d.second)))
        sig = e.get("next_item")
        self.next_item.set(tr("Next:  %s%s   ·   %s") % (sig["title"], "  —  " + sig["artist"] if sig.get("artist") else "",
                                                             hms(sig["t"])) if sig and airs else "")
        aux = e.get("aux") or []
        self.aux.setText("    ".join("%s: %s%s" % (x["name"], x["title"], ("  -" + mmss(x["left_"])) if x.get("left_") else "")
                                   for x in aux if not x.get("emergency")))
        self.waiting.setText(tr("WAITING: press Next (F8) for the next song") if e.get("waiting") else
                             tr("It will stop after this one") if e.get("stop_after") else "")
        alarms = []
        if any(x.get("emergency") for x in aux):
            alarms.append(tr("EMERGENCY LIST ON AIR"))
        r = e.get("backup") or {}
        if r.get("takeover"):
            alarms.append(tr("THIS IS THE BACKUP AND IT IS ON AIR"))
        if e.get("error"):
            alarms.append(e["error"])
        self.alarm.setText("   ·   ".join(alarms))
        self.alarm.setVisible(bool(alarms))


def _caption(text: str) -> QLabel:
    w = QLabel(text)
    w.setFont(style.text(11, True, 2.0))
    w.setStyleSheet("color: %s;" % style.DIM)
    return w
