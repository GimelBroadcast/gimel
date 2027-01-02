# -*- coding: utf-8 -*-
"""
GIMEL Producer: the separate program to talk over a pre-recorded one.

Open a .gpa (GIMEL makes it: File > Pre-record hours) or any audio file, the talk spots show up, and on each
one press Record: the end of the song plays in the headphones, you talk over the jingle and the voice stays in
place. When saved, the .gpa carries the finished mix and GIMEL puts it on air.

It shares nothing with the GIMEL that is broadcasting (neither card nor threads): you can record on the same
machine while the station is on air.
"""

import json
import os
import threading
import time

import numpy as np
from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (QApplication, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                             QListWidgetItem, QMainWindow, QMessageBox, QProgressDialog, QSplitter, QVBoxLayout,
                             QWidget)

from .. import __version__, paths, legacy
from .. import studio as studio_module
from .. import engine as engine_module
from ..language import tr
from ..program import FS, ProgramError, Program, safe_file_name
from . import style
from .form import Dropdown
from .pages import Card, button, restyle
from .widgets import Switch, mmss

TITLE = "GIMEL Producer"
BEFORE = 8.0  # s of program heard before the moment
AFTER = 25.0  # and shown after it


def clock(t: float) -> str:
    t = max(0.0, t)
    return "%d:%02d:%04.1f" % (t // 3600, t // 60 % 60, t % 60) if t >= 3600 else "%02d:%04.1f" % (t // 60, t % 60)


class Waveform(QWidget):
    """The stretch of program around a moment, with the voice track on top (it can be dragged)."""
    moved = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(200)
        self.start, self.dur = 0.0, 1.0
        self.base = self.voice = None
        self.spot_ = None
        self.ofs = 0.0
        self.playhead = None
        self._grab = None

    def set(self, start, dur, base, spot_, voice) -> None:
        self.start, self.dur, self.spot_ = start, max(1.0, dur), spot_
        self.base = None if base is None else np.abs(base).max(axis=1)
        self.voice = None if voice is None else np.abs(voice)
        self.ofs = spot_["voice"]["ofs"] if spot_ and spot_.get("voice") else 0.0
        self.update()

    def _x(self, t: float) -> float:
        return (t - self.start) / self.dur * self.width()

    @staticmethod
    def _peaks(x, n):
        if x is None or not len(x) or n < 1:
            return np.zeros(0)
        p = np.linspace(0, len(x), n + 1).astype(int)
        return np.maximum.reduceat(x, np.minimum(p[:-1], len(x) - 1))

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0d1014"))
        m = self.spot_
        if m is None:
            p.setPen(QColor(style.DIM))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), tr("Open a .gpa programme or an audio file "
                                                                          "to begin."))
            return
        a, b = self._x(m["t"]), self._x(m["t"] + m["dur"])
        p.fillRect(QRectF(a, 0, b - a, h), QColor(168, 85, 247, 46))
        p.setPen(QColor("#c9a2f7"))
        p.drawText(QRectF(a + 6, 4, max(60.0, b - a - 8), 18), 0, tr("TALK") + "  " + mmss(m["dur"]))
        if m.get("intro"):
            c = self._x(m["t"] + m["dur"] + m["intro"])
            p.fillRect(QRectF(b, 0, c - b, h), QColor(34, 197, 94, 34))
            p.setPen(QColor("#7ee2a3"))
            p.drawText(QRectF(b + 6, 4, 90, 18), 0, tr("INTRO"))
        middle = h * 0.42
        p.setPen(QPen(QColor("#3b6fb6"), 1))
        for i, v in enumerate(self._peaks(self.base, w)):
            y = float(v) * h * 0.34
            p.drawLine(i, int(middle - y), i, int(middle + y))
        if self.voice is not None and len(self.voice):
            x0 = self._x(m["t"] + self.ofs)
            an = max(2, int(len(self.voice) / FS / self.dur * w))
            y0 = h * 0.86
            p.fillRect(QRectF(x0, h * 0.73, an, h * 0.25), QColor(255, 176, 0, 42))
            p.setPen(QPen(QColor(style.ACCENT), 1))
            cap = max(0.05, float(self.voice.max()))
            for i, v in enumerate(self._peaks(self.voice, an)):
                y = float(v) / cap * h * 0.11
                p.drawLine(int(x0) + i, int(y0 - y), int(x0) + i, int(y0 + y))
        if self.playhead is not None:
            x = self._x(self.playhead)
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawLine(int(x), 0, int(x), h)

    def _in_voice(self, x: float) -> bool:
        if self.voice is None or self.spot_ is None:
            return False
        a = self._x(self.spot_["t"] + self.ofs)
        return a <= x <= a + len(self.voice) / FS / self.dur * self.width()

    def mousePressEvent(self, e):
        if self._in_voice(e.position().x()):
            self._grab = (e.position().x(), self.ofs)
            self.setCursor(Qt.CursorShape.SizeHorCursor)

    def mouseMoveEvent(self, e):
        if self._grab:
            self.ofs = self._grab[1] + (e.position().x() - self._grab[0]) / self.width() * self.dur
            self.update()

    def mouseReleaseEvent(self, _):
        if self._grab:
            moved = self.ofs != self._grab[1]
            self._grab = None
            self.unsetCursor()
            if moved:
                self.moved.emit(self.ofs)


class Overview(QWidget):
    """The whole program at a glance, with its moments. Click to go somewhere."""
    pressed = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(62)
        self.peaks = None
        self.prog = None
        self.t = None
        self.sel = None
        self.setToolTip(tr("Click on a point to play from there or to add a talk spot."))

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0d1014"))
        if self.prog is None:
            return
        d = self.prog.dur
        if self.peaks is not None and len(self.peaks):
            p.setPen(QColor("#2f4d75"))
            for i, v in enumerate(Waveform._peaks(self.peaks, w)):
                y = float(v) * h * 0.42
                p.drawLine(i, int(h / 2 - y), i, int(h / 2 + y))
        for q in self.prog.d.get("cues", []):             # the breaks: a band along the top
            p.fillRect(QRectF(q["t"] / d * w, 0, max(3.0, q["dur"] / d * w), 9), QColor(style.RED))
        for m in self.prog.moments:
            x = m["t"] / d * w
            color = QColor(style.ACCENT if m["id"] == self.sel else style.GREEN if m.get("voice") else "#a855f7")
            p.fillRect(QRectF(x - 1, 0, max(3.0, m["dur"] / d * w), h), color)
        if self.t is not None:
            p.setPen(QPen(QColor("#ffffff"), 1))
            x = int(self.t / d * w)
            p.drawLine(x, 0, x, h)

    def mousePressEvent(self, e):
        if self.prog is not None:
            self.pressed.emit(max(0.0, min(self.prog.dur, e.position().x() / self.width() * self.prog.dur)))


class LevelMeter(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(12)
        self.v = 0.0

    def set(self, peak: float) -> None:
        self.v = max(peak, self.v * 0.82)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0d1014"))
        db = 20 * np.log10(max(self.v, 1e-5))
        x = max(0.0, min(1.0, (db + 54) / 54)) * self.width()
        p.fillRect(QRectF(0, 0, x, self.height()), QColor(style.RED if db > -2 else "#fbbf24" if db > -9 else style.GREEN))


class Producer(QMainWindow):
    def __init__(self, ffmpeg: str, data: str):
        super().__init__()
        self.ffmpeg = ffmpeg
        self.f_settings = os.path.join(data, "producer.json")
        self.prog = None
        self.est = studio_module.Studio()
        self.share = None                # this folder, open to other computers
        self.mode = ""  # "" | record | hear
        self._t0 = 0.0  # second of the program where what is playing starts
        self._sel = None
        self._busy = False
        self._free = 0.0                 # where the overview was clicked
        legacy.upgrade(data)
        try:
            with open(self.f_settings, "r", encoding="utf-8") as fh:
                self.aj = json.load(fh)
        except (OSError, ValueError):
            self.aj = {}
        self.setWindowTitle(TITLE)
        self.resize(1180, 780)
        self.setMinimumSize(960, 640)
        self._mount()
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tic)
        self._clock.start(40)
        if self.aj.get("share", {}).get("active"):
            from .producer_more import start_sharing
            start_sharing(self)
        self._load()

    # ------------------------------------------------------------ framework

    def _mount(self) -> None:
        center = QWidget()
        center.setObjectName("background")
        col = QVBoxLayout(center)
        col.setContentsMargins(16, 14, 16, 14)
        col.setSpacing(12)
        row = QHBoxLayout()
        brand = QLabel(TITLE.upper())
        brand.setFont(style.text(13, True, 2.0))
        brand.setStyleSheet("color: %s;" % style.ACCENT)
        row.addWidget(brand)
        self.l_name = QLabel("")
        self.l_name.setObjectName("dim")
        row.addSpacing(12)
        row.addWidget(self.l_name, 1)
        row.addWidget(button(tr("Open…"), "", self.open))
        self.b_others = button(tr("Other computers") + "  ▾", "", self._others)
        row.addWidget(self.b_others)
        self.b_save = button(tr("Keep"), "accent", self.save)
        self.b_how = button(tr("Save as…"), "", self.save_as)
        self.b_export = button(tr("Export to MP3 / WAV…"), "", self.export)
        for b in (self.b_save, self.b_how, self.b_export):
            row.addWidget(b)
        col.addLayout(row)
        self.strip = Overview()
        self.strip.pressed.connect(self._pressed)
        col.addWidget(self.strip)
        row = QHBoxLayout()
        self.l_free = QLabel("")
        self.l_free.setObjectName("help")
        row.addWidget(self.l_free, 1)
        self.b_start = button(tr("Play from here"), "small", lambda: self._hear_start(self._free))
        self.b_new = button(tr("Add a talk spot here"), "small", self._add)
        self.b_cues = button(tr("Breaks (CUE)…"), "small", self._breaks)
        row.addWidget(self.b_start)
        row.addWidget(self.b_new)
        row.addWidget(self.b_cues)
        col.addLayout(row)

        part = QSplitter(Qt.Orientation.Horizontal)
        part.setHandleWidth(12)
        left = Card(tr("Talk spots"))
        self.entries = QListWidget()
        self.entries.currentRowChanged.connect(self._choose)
        self.entries.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.entries.setTextElideMode(Qt.TextElideMode.ElideRight)
        left.box.addWidget(self.entries, 1)
        self.b_remove = button(tr("Remove this talk spot"), "small", self._remove_moment)
        left.box.addWidget(self.b_remove)
        part.addWidget(left)

        right = QWidget()
        d = QVBoxLayout(right)
        d.setContentsMargins(0, 0, 0, 0)
        d.setSpacing(12)
        t = Card("")
        self.l_between = QLabel("")
        self.l_between.setFont(style.text(11, True))
        self.l_between.setWordWrap(True)
        t.box.addWidget(self.l_between)
        self.l_count = QLabel("")
        self.l_count.setFont(style.mono(26, True))
        self.l_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.l_count.setFixedHeight(54)
        t.box.addWidget(self.l_count)
        self.waveform = Waveform()
        self.waveform.moved.connect(self._moved)
        t.box.addWidget(self.waveform, 1)
        f = QHBoxLayout()
        self.b_record = button(tr("●  Record"), "red", self.record)
        self.b_hear = button(tr("▶  Listen"), "green", self.hear)
        self.b_delete = button(tr("Delete voice track"), "", self._delete)
        self.b_prev = button("◀", "", lambda: self._go(-1))
        self.b_sig = button(tr("Next  ▶"), "", lambda: self._go(1))
        for b in (self.b_record, self.b_hear):
            b.setMinimumHeight(44)
            b.setMinimumWidth(140)
        for b in (self.b_record, self.b_hear, self.b_delete):
            f.addWidget(b)
        f.addStretch(1)
        f.addWidget(self.b_prev)
        f.addWidget(self.b_sig)
        t.box.addLayout(f)
        ay = QLabel(tr("Space: record and stop   ·   P: listen   ·   ↑ ↓: change talk spot   ·   "
                       "Drag the voice (in yellow) to move it"))
        ay.setObjectName("help")
        t.box.addWidget(ay)
        d.addWidget(t, 1)

        t = Card(tr("Microphone and mix"))
        f = QHBoxLayout()
        f.setSpacing(10)
        self.c_in, self.c_out = Dropdown(), Dropdown()
        for c, rotation in ((self.c_in, tr("Microphone")), (self.c_out, tr("Headphones"))):
            v = QVBoxLayout()
            e = QLabel(rotation)
            e.setObjectName("dim")
            c.setMinimumWidth(200)
            v.addWidget(e)
            v.addWidget(c)
            f.addLayout(v, 1)
        t.box.addLayout(f)
        self.level = LevelMeter()
        t.box.addWidget(self.level)
        f = QHBoxLayout()
        f.setSpacing(8)
        self.s_db = self._number(f, tr("This voice"), -20, 20, 1.0, "dB", self._changes_db)
        self.s_lower = self._number(f, tr("Duck the music"), 0, 40, 1.0, "dB", lambda v: self._mix("duck_db", v))
        self.s_lufs = self._number(f, tr("Voice level"), -30, -8, 0.5, "LUFS", lambda v: self._mix("voice_lufs", v))
        self.i_proc = Switch()
        self.i_proc.setToolTip(tr("Removes room rumble and compresses a little"))
        self.i_proc.toggled.connect(lambda v: self._mix("process_voice", bool(v)))
        f.addWidget(QLabel(tr("Clean up the voice")))
        f.addWidget(self.i_proc)
        f.addStretch(1)
        t.box.addLayout(f)
        d.addWidget(t)
        part.addWidget(right)
        part.setStretchFactor(1, 1)
        part.setSizes([330, 820])
        col.addWidget(part, 1)
        self.setCentralWidget(center)
        self._cards()
        for key_, what in (("Space", self.record), ("P", self.hear), ("Up", lambda: self._go(-1)),
                           ("Down", lambda: self._go(1)), (QKeySequence.StandardKey.Save, self.save),
                           (QKeySequence.StandardKey.Open, self.open)):
            QShortcut(QKeySequence(key_), self, activated=what)
        for b in self.findChildren(type(self.b_record)):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # so that the space bar records instead of pressing the last button
        self.entries.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    @staticmethod
    def _number(row, caption, a, b, step, suffix, on_change) -> QDoubleSpinBox:
        row.addWidget(QLabel(caption))
        w = QDoubleSpinBox()
        w.setRange(a, b)
        w.setSingleStep(step)
        w.setDecimals(1)
        w.setSuffix(" " + suffix)
        w.setFixedWidth(112)
        w.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        w.valueChanged.connect(lambda v: on_change(float(v)))
        row.addWidget(w)
        row.addSpacing(8)
        return w

    def _cards(self) -> None:
        for c, entries, key in ((self.c_in, engine_module.inputs(), "mic"), (self.c_out, engine_module.devices(), "headphones")):
            ops = [("", tr("System default"))]
            ops += [("%s|%s" % (x["api"], x["name"]), "%s  ·  %s" % (x["api"].replace("Windows ", ""), x["name"]))
                    for x in entries]
            c.set_options(ops, self.aj.get(key, ""))
            c.currentIndexChanged.connect(self._changes_card)
            c.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._changes_card()

    def _changes_card(self, *_) -> None:
        self._stop()
        self.aj["mic"], self.aj["headphones"] = self.c_in.currentData() or "", self.c_out.currentData() or ""
        self.est.input = tuple((self.aj["mic"] + "|").split("|")[:2])
        self.est.output = tuple((self.aj["headphones"] + "|").split("|")[:2])
        self.est.error = ""
        self._save_settings()

    def _save_settings(self) -> None:
        try:
            with open(self.f_settings, "w", encoding="utf-8") as fh:
                json.dump(self.aj, fh, ensure_ascii=False)
        except OSError:
            pass

    # ------------------------------------------------------------ slow things, in another thread

    def _in_thread(self, caption: str, func):
        """
        function(progress, cancelled) in another thread, with a progress bar if it takes long. None
        if it fails (and says so).
        """
        if self._busy:
            return None
        self._busy = True
        box, advance, outside = {}, [0.0], threading.Event()

        def job():
            try:
                box["good"] = func(lambda v: advance.__setitem__(0, v), outside.is_set)
            except Exception as e:
                box["bad"] = e
        h = threading.Thread(target=job, daemon=True)
        h.start()
        bar = None
        t0 = time.monotonic()
        try:
            while h.is_alive():
                if bar is None and time.monotonic() - t0 > 0.6:
                    bar = QProgressDialog(caption, tr("Cancel"), 0, 1000, self)
                    bar.setWindowTitle(TITLE)
                    bar.setWindowModality(Qt.WindowModality.WindowModal)
                    bar.setAutoClose(False)
                    bar.setAutoReset(False)
                    bar.setMinimumDuration(0)
                if bar is not None:
                    bar.setValue(int(advance[0] * 1000))
                    if bar.wasCanceled():
                        outside.set()
                QApplication.processEvents()
                time.sleep(0.01)
        finally:
            self._busy = False
            if bar is not None:
                bar.close()
        if "bad" in box:
            if not outside.is_set():
                QMessageBox.warning(self, TITLE, str(box["bad"]))
            return None
        return box.get("good")

    # ------------------------------------------------------------ files

    def _follow(self) -> bool:
        """If there are unsaved changes, ask. False: do not go on."""
        if self.prog is None or not self.prog.dirty:
            return True
        B = QMessageBox.StandardButton
        r = QMessageBox.question(self, TITLE, tr("There are unsaved voice tracks. Save them?"), B.Save | B.Discard | B.Cancel)
        if r == B.Save:
            return self.save()
        return r == B.Discard

    def open(self) -> None:
        if self._busy or not self._follow():
            return
        f, _ = QFileDialog.getOpenFileName(
            self, tr("Open a programme or an audio file"), self.aj.get("folder", ""),
            tr("GIMEL programmes and audio (%s)") % " ".join("*" + e for e in (".gpa",) + paths.EXT_AUDIO[:-1]))
        if f:
            self.open_path(f)

    def open_path(self, f: str) -> None:
        self._stop()
        if paths.is_program(f):
            p = self._in_thread(tr("Opening…"), lambda pr, c: Program.open(self.ffmpeg, f))
        else:
            p = self._in_thread(tr("Opening…"), lambda pr, c: Program.from_audio(self.ffmpeg, f))
        if p is None:
            return
        self.aj["folder"] = os.path.dirname(os.path.abspath(f))
        self._save_settings()
        self.prog = p
        self._free = 0.0
        self.strip.prog, self.strip.peaks, self.strip.t = p, None, None
        audio = p._audio

        def look():                                      # the picture of the whole program, without waiting for it
            try:
                x = decode_coarse(self.ffmpeg, audio)
            except Exception:
                return
            if self.prog is p:
                self.strip.peaks = x
        threading.Thread(target=look, daemon=True).start()
        self._load()

    def _others(self) -> None:
        from PyQt6.QtWidgets import QMenu
        from .producer_more import LetIn, Others
        if self._busy or self.mode == "record":
            return
        self._stop()
        m = QMenu(self)

        def go():
            d = Others(self)
            if d.exec() and d.path:
                self.prog = None
                self.open_path(d.path)
        m.addAction(tr("Programs on another computer…"), go)
        m.addAction(tr("Let others in…"), lambda: LetIn(self).exec())
        m.exec(self.b_others.mapToGlobal(self.b_others.rect().bottomLeft()))

    def _breaks(self) -> None:
        from .producer_more import Breaks
        if self.prog is not None and not self._busy and self.mode != "record":
            self._stop()
            Breaks(self).exec()
            self._title()
            self.strip.update()

    def save(self) -> bool:
        if self.prog is None or self._busy:
            return False
        self._stop()
        if not self.prog.path:
            return self.save_as()
        return self._save_in(self.prog.path)

    def save_as(self) -> bool:
        if self.prog is None or self._busy:
            return False
        self._stop()
        where = self.prog.path or os.path.join(self.aj.get("folder", ""), safe_file_name(self.prog.d["name"]) + ".gpa")
        f, _ = QFileDialog.getSaveFileName(self, tr("Save the programme"), where, tr("GIMEL programme (*.gpa)"))
        return bool(f) and self._save_in(f)

    def _save_in(self, path: str) -> bool:
        p = self.prog
        r = self._in_thread(tr("Mixing the voice tracks and saving…"),
                            lambda pr, c: (p.save(path, progress=pr, cancel=c), True)[1])
        self._title()
        return bool(r)

    def export(self) -> None:
        if self.prog is None or self._busy:
            return
        self._stop()
        f, filter_text = QFileDialog.getSaveFileName(
            self, tr("Export the programme with its voice tracks"),
            os.path.join(self.aj.get("folder", ""), safe_file_name(self.prog.d["name"])), "MP3 (*.mp3);;WAV (*.wav);;FLAC (*.flac)")
        if not f:
            return
        ext = os.path.splitext(f)[1].lower()
        if ext not in (".mp3", ".wav", ".flac"):
            ext = ".wav" if "wav" in filter_text else ".flac" if "flac" in filter_text else ".mp3"
            f += ext
        p = self.prog
        if self._in_thread(tr("Exporting…"), lambda pr, c: (p.export(f, ext[1:], 320, pr, c), True)[1]):
            QMessageBox.information(self, TITLE, tr("Exported to %s") % os.path.normpath(f))

    def closeEvent(self, e):
        if self._busy or not self._follow():
            e.ignore()
            return
        self.est.stop()
        if self.share is not None:
            self.share.close()
        e.accept()

    # ------------------------------------------------------------ moments

    def _title(self) -> None:
        p = self.prog
        self.setWindowTitle(TITLE + " " + __version__ + (("  —  %s%s" % (p.d["name"], " *" if p.dirty else "")) if p else ""))
        if p:
            self.l_name.setText("%s   ·   %s   ·   %s" % (p.d["name"], mmss(p.dur), tr("%d of %d recorded") % (
                p.recorded(), len(p.moments))))
        for b in (self.b_save, self.b_how, self.b_export, self.b_start, self.b_new, self.b_cues):
            b.setEnabled(p is not None)
        self.l_free.setText(tr("At %s") % clock(self._free) if p else "")

    def _load(self, sel: str = "") -> None:
        """The list of moments, with the given one selected (or the first not recorded)."""
        p = self.prog
        self.entries.blockSignals(True)
        self.entries.clear()
        row = 0
        if p is not None:
            pend = next((m["id"] for m in p.moments if not m.get("voice")), p.moments[0]["id"] if p.moments else "")
            for i, m in enumerate(p.moments):
                it = QListWidgetItem("%s  %s   (%s)\n%s → %s" % ("✔" if m.get("voice") else "○", clock(m["t"]), mmss(m["dur"]),
                                                              m["before"] or "…", m["after"] or "…"))
                if m.get("voice"):
                    it.setForeground(QColor("#7ee2a3"))
                self.entries.addItem(it)
                if m["id"] == (sel or pend):
                    row = i
            for w, k in ((self.s_lower, "duck_db"), (self.s_lufs, "voice_lufs")):
                w.blockSignals(True)
                w.setValue(p.d["mix"][k])
                w.blockSignals(False)
            self.i_proc.blockSignals(True)
            self.i_proc.setChecked(bool(p.d["mix"]["process_voice"]))
            self.i_proc.blockSignals(False)
        self.entries.blockSignals(False)
        if self.entries.count():
            self.entries.setCurrentRow(row)
        self._choose(row if self.entries.count() else -1)

    def _spot_(self):
        return next((m for m in self.prog.moments if m["id"] == self._sel), None) if self.prog else None

    def _choose(self, row: int) -> None:
        self._stop()
        p = self.prog
        m = p.moments[row] if p is not None and 0 <= row < len(p.moments) else None
        self._sel = m["id"] if m else None
        self.strip.sel = self._sel
        self.strip.update()
        self._paint()
        if m:
            self._free = m["t"]
        self._title()

    def _main_window(self, m):
        start = max(0.0, m["t"] - BEFORE)
        v = m.get("voice")
        end = m["t"] + m["dur"] + max(m.get("intro") or 0.0, 0.0) + AFTER / 2
        if v:
            start = min(start, max(0.0, m["t"] + v["ofs"] - 2))
            end = max(end, m["t"] + v["ofs"] + v["dur"] + 4)
        return start, min(self.prog.dur, end) - start

    def _paint(self) -> None:
        m = self._spot_()
        for b in (self.b_record, self.b_hear, self.b_remove, self.b_prev, self.b_sig):
            b.setEnabled(m is not None)
        self.b_delete.setEnabled(bool(m and m.get("voice")))
        self.s_db.setEnabled(bool(m and m.get("voice")))
        self.l_count.setText("")
        if m is None:
            self.l_between.setText(tr("This audio has no talk spots. Click on the strip above and add one.")
                                   if self.prog else "")
            self.waveform.set(0, 1, None, None, None)
            return
        self.l_between.setText("%s   →   %s   →   %s" % (m["before"] or "…", m["title"], m["after"] or "…"))
        self.s_db.blockSignals(True)
        self.s_db.setValue(m["voice"]["db"] if m.get("voice") else 0.0)
        self.s_db.blockSignals(False)
        start, dur = self._main_window(m)
        try:
            base = self.prog.base_chunk(start, dur)
        except ProgramError:
            base = None
        self.waveform.playhead = None
        self.waveform.set(start, dur, base, m, self.prog.voices.get(m["id"]))

    def _go(self, d: int) -> None:
        n = self.entries.currentRow() + d
        if 0 <= n < self.entries.count() and self.mode != "record":
            self.entries.setCurrentRow(n)

    def _pressed(self, t: float) -> None:
        near = next((i for i, m in enumerate(self.prog.moments)
                     if abs(m["t"] - t) < max(m["dur"], self.prog.dur / 250.0)), None)
        if near is not None and self.mode != "record":
            self.entries.setCurrentRow(near)
        self._free = t
        self.strip.t = t
        self.strip.update()
        self._title()

    def _add(self) -> None:
        if self.prog is not None and self.mode != "record":
            self._load(self.prog.add_moment(self._free)["id"])

    def _remove_moment(self) -> None:
        m = self._spot_()
        if m is None or self.mode == "record":
            return
        if m.get("voice") and QMessageBox.question(self, TITLE, tr("Remove this talk spot and its voice "
                                                                   "track?")) \
                != QMessageBox.StandardButton.Yes:
            return
        self._stop()
        self.prog.remove_moment(m["id"])
        self._load()

    # ------------------------------------------------------------ recording and listening

    def record(self) -> None:
        if self.mode == "record":
            self._stop()
            return
        m = self._spot_()
        if m is None or self._busy:
            return
        self._stop()
        p = self.prog
        t0 = max(0.0, m["t"] - BEFORE)
        x = self._in_thread(tr("Preparing…"), lambda pr, c: p.base_chunk(t0, min(p.dur - t0, BEFORE + m["dur"] + 180.0)))
        if x is None:
            return
        # in the headphones the music is already ducked at the talk spot, as it will sound
        k = int((m["t"] - t0) * FS)
        r = int(0.35 * FS)
        g = 10.0 ** (-abs(p.d["mix"]["duck_db"]) / 20.0)
        env = np.interp(np.arange(len(x)), (k - r, k), (1.0, g)).astype(np.float32)
        try:
            self.est.record(x * env[:, None])
        except Exception as e:
            QMessageBox.warning(self, TITLE, tr("Cannot record: %s") % e)
            return
        self._t0, self.mode = t0, "record"
        self._buttons()

    def hear(self) -> None:
        if self.mode == "hear":
            self._stop()
            return
        m = self._spot_()
        if m is None or self._busy or self.mode:
            return
        start, dur = self._main_window(m)
        self._play(start, dur)

    def _hear_start(self, t: float) -> None:
        if self.prog is not None and not self.mode and not self._busy:
            self._play(t, min(300.0, self.prog.dur - t))

    def _play(self, start: float, dur: float) -> None:
        p = self.prog
        x = self._in_thread(tr("Preparing…"), lambda pr, c: p.mix_chunk(start, dur))
        if x is None:
            return
        try:
            self.est.play(x)
        except Exception as e:
            QMessageBox.warning(self, TITLE, tr("Cannot play: %s") % e)
            return
        self._t0, self.mode = start, "hear"
        self._buttons()

    def _stop(self) -> None:
        mode, self.mode = self.mode, ""
        r = self.est.stop()
        if mode == "record":
            m = self._spot_()
            voice, removed = studio_module.trim(r[0]) if r is not None else (None, 0.0)
            if voice is None:
                QMessageBox.information(self, TITLE, tr("Nothing was heard on the microphone. "
                                                        "Check that the right one is selected."))
            elif m is not None:
                self.prog.set_voice(m["id"], voice, self._t0 + r[1] + removed - m["t"])
                self._load(m["id"])
        if mode:
            self.waveform.playhead = None
            self.waveform.update()
            self.strip.t = None
            self.strip.update()
            self.l_count.setText("")
            self._buttons()

    def _buttons(self) -> None:
        records, listening = self.mode == "record", self.mode == "hear"
        self.b_record.setText(tr("■  Stop") if records else tr("●  Record"))
        self.b_hear.setText(tr("■  Stop") if listening else tr("▶  Listen"))
        self.b_hear.setEnabled(not records and self._spot_() is not None)
        self.b_record.setEnabled(not listening and self._spot_() is not None)
        self.entries.setEnabled(not records)
        restyle(self.b_record)

    def _delete(self) -> None:
        m = self._spot_()
        if m is not None and m.get("voice") and not self.mode:
            self.prog.remove_voice(m["id"])
            self._load(m["id"])

    def _moved(self, ofs: float) -> None:
        m = self._spot_()
        if m is not None and m.get("voice"):
            m["voice"]["ofs"] = float(ofs)
            self.prog.dirty = True
            self._title()

    def _changes_db(self, v: float) -> None:
        m = self._spot_()
        if m is not None and m.get("voice"):
            m["voice"]["db"] = v
            self.prog.dirty = True
            self._title()

    def _mix(self, key: str, v) -> None:
        if self.prog is not None:
            self.prog.d["mix"][key] = v
            self.prog.dirty = True
            self._title()

    def _tic(self) -> None:
        self.level.set(self.est.level())
        if not self.mode:
            if self.prog is not None and not self._busy and not self.est.error:
                self.est.monitor_mic()                 # the level meter moves before recording
            if self.strip.peaks is not None:
                self.strip.update()
            return
        t = self._t0 + self.est.position()
        self.strip.t = t
        self.strip.update()
        self.waveform.playhead = t
        self.waveform.update()
        m = self._spot_()
        if self.mode == "record" and m is not None:
            end = m["t"] + m["dur"]
            intro = m.get("intro") or 0.0
            if t < m["t"]:
                text, color = tr("You talk in %s") % ("%.0f" % np.ceil(m["t"] - t)), "#fbbf24"
            elif t < end:
                text, color = tr("TALK   %s") % mmss(end - t), style.RED
            elif t < end + intro:
                text, color = tr("Vocals in %s") % mmss(end + intro - t), "#7ee2a3"
            else:
                text, color = tr("Over the song: +%s") % mmss(t - end - intro), "#f87171"
            self.l_count.setText(text)
            self.l_count.setStyleSheet("color: %s;" % color)
        if not self.est.playing():
            self._stop()


def decode_coarse(ffmpeg: str, input: str) -> np.ndarray:
    """The peaks of a whole audio file, 50 per second, to draw it."""
    import subprocess
    p = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-i", input, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "pipe:1"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=paths.WITHOUT_WINDOW | paths.PRIORITY_LOWER)
    res = []
    while True:
        b = p.stdout.read(160 * 2 * 500)
        if len(b) < 320:
            break
        x = np.abs(np.frombuffer(b, dtype="<i2", count=len(b) // 320 * 160).astype(np.float32)) / 32768.0
        res.append(x.reshape(-1, 160).max(axis=1))
    p.stdout.close()
    p.wait()
    return np.concatenate(res) if res else np.zeros(0)


def launch(path: str = "", data: str = "") -> int:
    from .. import config as config_module
    from .. import language
    from .main_window import create_app
    data = data or paths.data_folder()
    language.set(config_module.load(os.path.join(data, "config.json")).language)
    app = create_app(os.path.join(data, "producer"), "gimel.producer")
    ffmpeg = paths.find_ffmpeg()
    if not ffmpeg:
        QMessageBox.critical(None, TITLE, tr("ffmpeg cannot be found."))
        return 1
    v = Producer(ffmpeg, data)
    v.show()
    if path:
        QTimer.singleShot(200, lambda: v.open_path(path))
    return app.exec()
