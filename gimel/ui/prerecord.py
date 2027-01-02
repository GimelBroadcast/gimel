# -*- coding: utf-8 -*-
"""
File > Pre-record hours: which hours, how and where to, and the progress bar meanwhile
(gimel/render.py).
"""

import os
import subprocess
import sys

from PyQt6.QtCore import QDate, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QComboBox, QDateEdit, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                             QLineEdit, QMessageBox, QProgressBar, QSpinBox, QVBoxLayout, QWidget)

from .. import NAME, paths
from ..language import tr
from ..program import safe_file_name
from .pages import button
from .widgets import Switch

PHASES = {"commence": "Preparing…", "analyze": "Analysing the library…", "render": "Pre-recording…",
          "save": "Saving the programme…"}


def open_producer(path: str = "") -> None:
    """Launch GIMEL Producer, which is another program."""
    if getattr(sys, "frozen", False):
        order = [os.path.join(paths.root(), "GIMEL Producer.exe" if os.name == "nt" else "gimel-producer")]
    else:
        order = [sys.executable, os.path.join(paths.root(), "producer.py")]
    subprocess.Popen(order + ([path] if path else []), cwd=paths.root())


class PrerecordDialog(QDialog):
    def __init__(self, core, parent=None):
        super().__init__(parent)
        self.core = core
        self.setWindowTitle(tr("Pre-record hours to a file"))
        self.setMinimumWidth(660)
        col = QVBoxLayout(self)
        col.setContentsMargins(22, 18, 22, 18)
        col.setSpacing(12)
        remark = QLabel(tr("Produces in a few minutes what would go on air in those hours, with the "
                           "saved programming: songs, jingles and events. Nothing is heard, and "
                           "neither the broadcast nor its rotation is affected."))
        remark.setObjectName("help")
        remark.setWordWrap(True)
        col.addWidget(remark)
        self.fields = QWidget()
        f = QFormLayout(self.fields)
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(10)
        self.mode = QComboBox()
        for v, t in (("program", tr("A .gpa programme, to add voice tracks and broadcast it")),
                     ("one", tr("A single audio file")), ("hours", tr("One audio file per hour"))):
            self.mode.addItem(t, v)
        self.format = QComboBox()
        self.name = QLineEdit(core.cfg.station)
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd/MM/yyyy")
        self.hour = QComboBox()
        for h in range(24):
            self.hour.addItem("%02d:00" % h, h)
        self.hour.setCurrentIndex(20)
        self.hours = QSpinBox()
        self.hours.setRange(1, 24)
        self.hours.setSuffix(" h")
        row = QWidget()
        x = QHBoxLayout(row)
        x.setContentsMargins(0, 0, 0, 0)
        for w in (self.date, QLabel(tr("from")), self.hour, QLabel(tr("for")), self.hours):
            x.addWidget(w)
        x.addStretch(1)
        f.addRow(tr("What to make"), self.mode)
        f.addRow(tr("Name"), self.name)
        f.addRow(tr("Programming of"), row)
        f.addRow(tr("Format"), self.format)
        self.signals, self.ads, self.events = Switch(), Switch(), Switch()
        self.events.setChecked(True)
        row = QWidget()
        x = QHBoxLayout(row)
        x.setContentsMargins(0, 0, 0, 0)
        for w, t in ((self.events, tr("Events")), (self.signals, tr("Time signals")), (self.ads, tr("Ads"))):
            x.addWidget(w)
            x.addWidget(QLabel(t))
            x.addSpacing(12)
        x.addStretch(1)
        f.addRow(tr("Include"), row)
        ay = QLabel(tr("If GIMEL is going to broadcast it, leave out time signals and ads: it adds "
                       "them live, on time."))
        ay.setObjectName("help")
        ay.setWordWrap(True)
        f.addRow("", ay)
        col.addWidget(self.fields)
        self.phase = QLabel("")
        self.phase.setWordWrap(True)
        col.addWidget(self.phase)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(10)
        self.bar.setVisible(False)
        col.addWidget(self.bar)
        footer = QHBoxLayout()
        self.b_open = button(tr("Record the voice tracks"), "green", lambda: open_producer(self.completed[0]))
        self.b_folder = button(tr("Open the folder"), "", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(os.path.dirname(self.completed[0]))))
        for b in (self.b_open, self.b_folder):
            b.setVisible(False)
            footer.addWidget(b)
        footer.addStretch(1)
        self.b_make = button(tr("Pre-record…"), "accent", self._make)
        self.b_close = button(tr("Close"), "", self._close)
        footer.addWidget(self.b_make)
        footer.addWidget(self.b_close)
        col.addLayout(footer)
        self.completed = [""]
        self.mode.currentIndexChanged.connect(self._formats)
        self._formats()
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._look)
        if core.render is not None and core.render.alive():
            self._running(True)                         # it was started before, or from the web panel

    def _formats(self) -> None:
        self.format.clear()
        ops = [("mp3", 320, "MP3 320 kbps"), ("mp3", 192, "MP3 192 kbps"), ("mp3", 128, "MP3 128 kbps")]
        without = [("flac", 0, tr("FLAC, lossless"))]
        if self.mode.currentData() != "program":
            without = [("wav", 0, tr("WAV, uncompressed"))] + without
        for f, b, t in ops + without:
            self.format.addItem(t, (f, b))

    def _make(self) -> None:
        mode = self.mode.currentData()
        format, bitrate = self.format.currentData()
        name = self.name.text().strip() or "GIMEL"
        d = self.date.date().toString("yyyy-MM-dd")
        h = self.hour.currentData()
        music = os.path.join(os.path.expanduser("~"), "Music")
        if mode == "hours":
            output = QFileDialog.getExistingDirectory(self, tr("Folder for the files"), music)
        else:
            ext = "gpa" if mode == "program" else format
            # the date goes in the name: that is how GIMEL knows which day it is for if there are
            # several in the folder
            output, _ = QFileDialog.getSaveFileName(
                self, tr("Keep"), os.path.join(music, "%s %s %02dh.%s" % (safe_file_name(name), d, h, ext)),
                "%s (*.%s)" % (ext.upper(), ext))
        if not output:
            return
        good, message = self.core.prerecord({
            "date": d, "hour": h, "hours": self.hours.value(), "mode": mode, "format": format,
            "bitrate": bitrate or 320, "output": output, "name": name, "signals": self.signals.isChecked(),
            "ads": self.ads.isChecked(), "events": self.events.isChecked()})
        if not good:
            QMessageBox.warning(self, NAME, message)
            return
        self._running(True)

    def _running(self, show_if: bool) -> None:
        self.fields.setEnabled(not show_if)
        self.b_make.setEnabled(not show_if)
        self.b_close.setText(tr("Cancel") if show_if else tr("Close"))
        if show_if:
            self.bar.setVisible(True)
            self.b_open.setVisible(False)
            self.b_folder.setVisible(False)
            self._clock.start(250)
        else:
            self._clock.stop()

    def _look(self) -> None:
        e = self.core.prerecord_state()
        phase = e.get("phase")
        if phase in PHASES:
            self.phase.setText("%s   %s" % (tr(PHASES[phase]), e.get("text", "") if phase == "render" else ""))
            self.bar.setValue(int(1000 * e.get("portion", 0.0)))
            return
        self._running(False)
        self.bar.setValue(1000 if phase == "good" else 0)
        if phase == "good":
            self.completed = e.get("files") or [""]
            self.phase.setText("\n".join([tr("Done:")] + [os.path.normpath(x) for x in self.completed] + e.get("notices", [])))
            self.b_folder.setVisible(True)
            self.b_open.setVisible(self.completed[0].lower().endswith(".gpa"))
        else:
            self.phase.setText(tr("Could not pre-record: %s") % e.get("text", ""))

    def _close(self) -> None:
        if self._clock.isActive():
            self.core.cancel_prerecord()
        else:
            self.accept()
