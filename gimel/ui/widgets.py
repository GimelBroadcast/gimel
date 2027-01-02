# -*- coding: utf-8 -*-
"""
The interface's own controls: what Qt does not have and makes this look like a playout system (the hour clock, the
rundown, the level meter) and the form fields (switch, days, path with browser).

Everything drawn by hand is redrawn only when it changes: the audio thread competes with this one for the
interpreter, and drawing too much takes time from it.
"""

import math
import os
import time
from datetime import datetime

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetrics, QLinearGradient, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QAbstractButton, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMenu,
                             QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from .. import paths
from ..language import tr
from . import style


def hms(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%H:%M:%S")


def mmss(s: float) -> str:
    s = max(0, int(round(s)))
    m = s // 60
    if m >= 60:
        return "%d:%02d:%02d" % (m // 60, m % 60, s % 60)
    return "%d:%02d" % (m, s % 60)


def duration(s: float) -> str:
    if not s:
        return ""
    return ("%.1f s" % s).replace(".", tr(".")) if s < 10 else mmss(s)


def length(s: float) -> str:
    h, m = int(s // 3600), int(round((s % 3600) / 60))
    return tr("%d h %d min") % (h, m) if h else tr("%d min") % m


# ---------------------------------------------------------------- forms

class Switch(QAbstractButton):
    """Yes/no box shaped like a switch."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(44, 24)

    def sizeHint(self) -> QSize:
        return QSize(44, 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        show_if = self.isChecked()
        p.setBrush(QColor(style.GREEN if show_if else "#2a323d"))
        p.drawRoundedRect(QRectF(0, 1, 44, 22), 11, 11)
        p.setBrush(QColor("#ffffff" if show_if else "#8b96a5"))
        p.drawEllipse(QRectF(23 if show_if else 3, 4, 16, 16))


class DayPicker(QWidget):
    changed = pyqtSignal()

    def __init__(self, names, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.buttons = []
        for n in names:
            b = QPushButton(n)
            b.setCheckable(True)
            b.setProperty("category", "day")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(self.changed)
            row.addWidget(b)
            self.buttons.append(b)
        row.addStretch(1)

    def set(self, days) -> None:
        for b, d in zip(self.buttons, days):
            b.setChecked(bool(d))

    def value(self) -> list:
        return [b.isChecked() for b in self.buttons]


class PathField(QWidget):
    """
    Path of a folder, a playlist or an audio file, with a browser and a summary of what is there.
    """

    changed = pyqtSignal(str)

    def __init__(self, mode: str = "any", summary=None, parent=None):
        super().__init__(parent)
        self.mode = mode
        self._summary = summary               # function path -> dict (Core.summary)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.edit = QLineEdit()
        self.edit.editingFinished.connect(self._pin)
        row.addWidget(self.edit, 1)
        b = QPushButton(tr("Browse…"))
        b.setProperty("category", "small")
        b.clicked.connect(self._browse)
        row.addWidget(b)
        self._button = b
        q = QPushButton("✕")
        q.setProperty("category", "small")
        q.setToolTip(tr("Remove"))
        q.clicked.connect(lambda: self._chosen(""))
        row.addWidget(q)
        box.addLayout(row)
        self.info = QLabel("")
        self.info.setObjectName("help")
        self.info.setVisible(False)
        box.addWidget(self.info)
        self._clock = QTimer(self)
        self._clock.setSingleShot(True)
        self._clock.timeout.connect(self._look)
        self._last = ""

    def set(self, path: str) -> None:
        self._last = path or ""
        self.edit.setText(self._last)
        self._look()

    def value(self) -> str:
        return self.edit.text().strip()

    def _pin(self) -> None:
        path = self.value()
        if path != self._last:
            self._last = path
            self.changed.emit(path)
            self._look()

    def _chosen(self, path: str) -> None:
        if path is None:
            return
        self.edit.setText(os.path.normpath(path) if path else "")
        self._pin()

    def _where(self) -> str:
        r = self.value()
        while r and not os.path.isdir(r):
            new = os.path.dirname(r)
            if new == r:
                return ""
            r = new
        return r

    def _browse(self) -> None:
        audio = tr("Audio (%s)") % " ".join("*" + e for e in paths.EXT_AUDIO)
        lists = tr("Playlists (%s)") % " ".join("*" + e for e in paths.EXT_PLAYLIST)

        def folder():
            r = QFileDialog.getExistingDirectory(self, tr("Choose a folder"), self._where())
            if r:
                self._chosen(r)

        def file(filter_text):
            r, _ = QFileDialog.getOpenFileName(self, tr("Choose a file"), self._where(), filter_text)
            if r:
                self._chosen(r)

        if self.mode == "file":
            file(audio)
        elif self.mode == "save":
            r, _ = QFileDialog.getSaveFileName(self, tr("Text file"), self._where() or self.value(),
                                               tr("Text (*.txt);;All files (*.*)"))
            if r:
                self._chosen(r)
        else:
            menu = QMenu(self)
            menu.addAction(tr("Folder…"), folder)
            menu.addAction(tr("Playlist (.m3u, .pls)…"), lambda: file(lists))
            if self.mode == "any":
                menu.addAction(tr("An audio file…"), lambda: file(audio))
            menu.exec(self._button.mapToGlobal(self._button.rect().bottomLeft()))

    def _look(self) -> None:
        path = self.value()
        if not path or self._summary is None or self.mode == "save":
            self.info.setVisible(False)
            return
        try:
            r = self._summary(path)
        except Exception:
            self.info.setVisible(False)
            return
        self.info.setVisible(True)
        if not r.get("exists"):
            self.info.setObjectName("bad")
            self.info.setText(tr("Does not exist"))
        elif self.mode == "file":                      # a single file: only report it if it fails
            self.info.setObjectName("bad")
            self.info.setText(tr("Cannot be read") if r.get("errors") else "")
            self.info.setVisible(bool(r.get("errors")))
            if r.get("reading") or (not r.get("analyzed") and not r.get("errors")):
                self._clock.start(2000)
        elif r.get("reading"):
            self.info.setObjectName("help")
            self.info.setText(tr("Reading…"))
            self._clock.start(1200)
        else:
            self.info.setObjectName("help")
            n, completed, bad_ones = r["files"], r["analyzed"], r["errors"]
            t = (tr("%d audio") if n == 1 else tr("%d audios")) % n
            if completed:
                t += " · " + length(r["seconds"])
            if completed < n - bad_ones:
                t += " · " + tr("analysing (%d of %d)") % (completed, n)
                self._clock.start(2500)
            if bad_ones:
                t += " · " + tr("%d unreadable") % bad_ones
            self.info.setText(t)
        self.info.style().unpolish(self.info)
        self.info.style().polish(self.info)


class ElidedLabel(QLabel):
    """One-line label that, if it does not fit, ends in an ellipsis."""

    def __init__(self, decoder, color: str = style.TEXT, parent=None):
        super().__init__(parent)
        self._text = ""
        self._decoder = decoder
        self._color = QColor(color)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(QFontMetrics(decoder).height() + 4)

    def set(self, text: str) -> None:
        if text != self._text:
            self._text = text
            self.setToolTip(text if len(text) > 40 else "")
            self.update()

    def minimumSizeHint(self) -> QSize:
        return QSize(10, self.height())

    def sizeHint(self) -> QSize:
        return QSize(200, self.height())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(self._color)
        p.setFont(self._decoder)
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                   QFontMetrics(self._decoder).elidedText(self._text, Qt.TextElideMode.ElideRight,
                                                          self.width()))


# ---------------------------------------------------------------- on air

class Lamp(QWidget):
    """The ON AIR light."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._show_if = False
        self.setFixedSize(150, 34)

    def set(self, show_if: bool) -> None:
        if show_if != self._show_if:
            self._show_if = show_if
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(4, 4, self.width() - 8, self.height() - 8)
        if self._show_if:
            for i, alpha in enumerate((28, 46, 70)):       # glow
                p.setPen(QPen(QColor(239, 68, 68, alpha), 8 - 2.5 * i))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r, 5, 5)
            p.setPen(QPen(QColor(style.RED), 1))
            p.setBrush(QColor("#991b1b"))
        else:
            p.setPen(QPen(QColor(style.BORDER), 1))
            p.setBrush(QColor("#20262e"))
        p.drawRoundedRect(r, 5, 5)
        p.setPen(QColor("#ffffff" if self._show_if else style.DIM))
        p.setFont(style.text(8.5, True, 1.6))
        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), tr("ON AIR") if self._show_if else tr("OFF AIR"))


class Chip(QWidget):
    """Coloured label with the kind of audio."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._kind = ""
        self.setFixedSize(92, 22)

    def set(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_chip(p, QRectF(0, 1, self.width(), 20), self._kind or "silence",
                   "—" if not self._kind else None)


def paint_chip(p: QPainter, r: QRectF, kind: str, text=None, alpha: int = 255) -> None:
    c = style.color(kind)
    c.setAlpha(alpha)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(c)
    p.drawRoundedRect(r, 3, 3)
    ink = QColor("#111111" if kind in style.TEXT_DARK else "#ffffff")
    ink.setAlpha(alpha)
    p.setPen(ink)
    p.setFont(style.text(7.5, True, 0.6))
    p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), text or tr(style.NAME_KIND.get(kind, kind.upper())))


class ProgressStrip(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._f = 0.0
        self._kind = "song"
        self.setFixedHeight(16)

    def set(self, fraction: float, kind: str = "song") -> None:
        fraction = max(0.0, min(1.0, fraction))
        if abs(fraction - self._f) * max(1, self.width()) >= 0.5 or kind != self._kind:
            self._f = fraction
            self._kind = kind
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setPen(QPen(QColor(style.BORDER), 1))
        p.setBrush(QColor("#0b0d10"))
        p.drawRoundedRect(r, 7, 7)
        if self._f > 0.002:
            c = style.color(self._kind)
            g = QLinearGradient(0, 0, self.width(), 0)
            g.setColorAt(0.0, c.darker(125))
            g.setColorAt(1.0, c.lighter(125))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.setClipRect(QRectF(0, 0, self.width() * self._f, self.height()))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 6, 6)


class VuMeter(QWidget):
    """Two peak bars with a dB scale and a limiter light."""

    FLOOR = -48.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._db = [self.FLOOR, self.FLOOR]
        self._peak = [self.FLOOR, self.FLOOR]
        self._t_peak = [0.0, 0.0]
        self._lim = False
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set(self, left: float, right: float, limiting: bool) -> None:
        now = time.monotonic()
        changes = limiting != self._lim
        self._lim = limiting
        for i, v in enumerate((left, right)):
            db = max(self.FLOOR, 20.0 * math.log10(max(v, 1e-6)))
            if abs(db - self._db[i]) > 0.4:
                self._db[i] = db
                changes = True
            if db >= self._peak[i] or now - self._t_peak[i] > 1.5:
                if abs(db - self._peak[i]) > 0.4:
                    changes = True
                self._peak[i] = db
                self._t_peak[i] = now
        if changes:
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x0, x1 = 20.0, self.width() - 50.0
        width = max(10.0, x1 - x0)
        pos = lambda db: x0 + width * (max(self.FLOOR, min(0.0, db)) - self.FLOOR) / -self.FLOOR
        n = max(10, int(width // 6))
        for channel, y in enumerate((6.0, 26.0)):
            p.setPen(QColor(style.DIM))
            p.setFont(style.text(8, True))
            p.drawText(QRectF(0, y, 16, 14), int(Qt.AlignmentFlag.AlignCenter), "LR"[channel])
            p.setPen(Qt.PenStyle.NoPen)
            until = pos(self._db[channel])
            for k in range(n):
                sx = x0 + width * k / n
                db = self.FLOOR + (-self.FLOOR) * (k + 1) / n
                lit = sx < until - 0.5 and self._db[channel] > self.FLOOR
                if db > -3.0:
                    c = QColor("#ef4444")
                elif db > -12.0:
                    c = QColor("#eab308")
                else:
                    c = QColor("#22c55e")
                if not lit:
                    c = QColor("#1b2028")
                p.setBrush(c)
                p.drawRect(QRectF(sx, y, width / n - 1.5, 14))
            if self._peak[channel] > self.FLOOR + 1:
                p.setBrush(QColor("#ffffff"))
                p.drawRect(QRectF(pos(self._peak[channel]) - 1, y, 2, 14))
        p.setFont(style.text(7))
        p.setPen(QColor(style.DIM))
        for db in (-40, -30, -20, -12, -6, -3, 0):
            x = pos(db)
            p.drawText(QRectF(x - 14, 44, 28, 14), int(Qt.AlignmentFlag.AlignCenter), str(db))
        r = QRectF(self.width() - 42, 12, 40, 22)
        p.setPen(QPen(QColor(style.RED if self._lim else style.BORDER), 1))
        p.setBrush(QColor("#991b1b" if self._lim else "#14181d"))
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QColor("#ffffff" if self._lim else "#56606d"))
        p.setFont(style.text(7.5, True, 0.8))
        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), "LIM")


class HourClock(QWidget):
    """
    The current hour as a dial: each audio of the rundown takes its arc, in the colour of its kind, and the hand
    shows where the broadcast is. In the centre, what is left until the next anchor.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(260, 260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._h0 = 0.0
        self._rows = []
        self._signature = None
        self._now = 0.0
        self._count = ""
        self._caption = ""
        self._slot = ""

    def set(self, h0: float, rows: list, signature, now: float, count: str, caption: str,
            slot: str) -> None:
        changes = (signature != self._signature or count != self._count or caption != self._caption
                   or slot != self._slot or abs(now - self._now) >= 1.0)
        if not changes:
            return
        self._h0, self._rows, self._signature = h0, rows, signature
        self._now, self._count, self._caption, self._slot = now, count, caption, slot
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height()) - 30.0
        cx, cy = self.width() / 2.0, self.height() / 2.0
        thickness = max(14.0, side * 0.125)
        radio = side / 2.0 - thickness / 2.0
        ring = QRectF(cx - radio, cy - radio, 2 * radio, 2 * radio)

        p.setPen(QPen(QColor("#1b2028"), thickness))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(ring)

        def angle(t):                                    # degrees from twelve, clockwise
            return (t - self._h0) / 3600.0 * 360.0

        flat = QPen()
        flat.setCapStyle(Qt.PenCapStyle.FlatCap)
        flat.setWidthF(thickness)
        for f in self._rows:
            dur = f.get("dur") or 0.0
            if dur <= 0 or f["kind"] == "cue":
                continue
            a0 = angle(max(f["t"], self._h0))
            a1 = angle(min(f["t"] + dur, self._h0 + 3600.0))
            if a1 - a0 <= 0.05:
                continue
            c = style.color(f["kind"])
            if f["state"] == "end":
                c.setAlpha(70)
            elif f["state"] != "air":
                c.setAlpha(185)
            flat.setColor(c)
            p.setPen(flat)
            gap = 0.45 if a1 - a0 > 1.5 else 0.0        # a slit between one audio and the next
            p.drawArc(ring, int(round((90.0 - a0) * 16)), int(round(-(a1 - a0 - gap) * 16)))

        outer = radio + thickness / 2.0
        for f in self._rows:                             # CUEs, a dot on the outside
            if f["kind"] != "cue" or not (self._h0 <= f["t"] <= self._h0 + 3600):
                continue
            a = math.radians(angle(f["t"]))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(style.color("cue"))
            p.drawEllipse(QPointF(cx + math.sin(a) * (outer + 5), cy - math.cos(a) * (outer + 5)), 3, 3)

        p.setFont(style.text(7.5, True))
        for minute in range(0, 60, 5):
            a = math.radians(minute * 6.0)
            s, c_ = math.sin(a), -math.cos(a)
            inner = radio - thickness / 2.0
            p.setPen(QPen(QColor("#3a4452"), 1.4 if minute % 15 else 2.2))
            p.drawLine(QPointF(cx + s * (inner - 3), cy + c_ * (inner - 3)),
                       QPointF(cx + s * (inner - (7 if minute % 15 else 11)),
                               cy + c_ * (inner - (7 if minute % 15 else 11))))
            if minute % 15 == 0:
                p.setPen(QColor(style.DIM))
                d = inner - 22
                p.drawText(QRectF(cx + s * d - 12, cy + c_ * d - 8, 24, 16),
                           int(Qt.AlignmentFlag.AlignCenter), "%02d" % minute)

        if self._now and self._h0 <= self._now <= self._h0 + 3600.0:
            a = math.radians(angle(self._now))
            s, c_ = math.sin(a), -math.cos(a)
            inside, outside = radio - thickness / 2.0 - 4, outer + 3
            p.setPen(QPen(QColor("#ffffff"), 2.2))
            p.drawLine(QPointF(cx + s * inside, cy + c_ * inside), QPointF(cx + s * outside, cy + c_ * outside))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(style.ACCENT))
            peak_ = QPointF(cx + s * (outside + 1), cy + c_ * (outside + 1))
            width = 5.0
            p.drawPolygon(QPolygonF([
                peak_,
                QPointF(peak_.x() + s * 9 + c_ * width, peak_.y() + c_ * 9 - s * width),
                QPointF(peak_.x() + s * 9 - c_ * width, peak_.y() + c_ * 9 + s * width)]))

        p.setPen(QColor(style.TEXT))
        p.setFont(style.mono(max(14.0, side * 0.105), True))
        p.drawText(QRectF(cx - radio, cy - side * 0.10, 2 * radio, side * 0.17),
                   int(Qt.AlignmentFlag.AlignCenter), self._count)
        p.setPen(QColor(style.DIM))
        p.setFont(style.text(max(7.0, side * 0.026), True, 0.6))
        width_txt = 2.0 * (radio - thickness / 2.0) - 64.0     # what fits inside the ring, without stepping on the marks
        p.drawText(QRectF(cx - width_txt / 2, cy + side * 0.07, width_txt, side * 0.13),
                   int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                   self._caption.upper())
        if self._slot:
            p.setFont(style.text(max(7.0, side * 0.026)))
            p.drawText(QRectF(cx - width_txt / 2, cy - side * 0.155, width_txt, 18),
                       int(Qt.AlignmentFlag.AlignCenter),
                       QFontMetrics(p.font()).elidedText(self._slot, Qt.TextElideMode.ElideRight, int(width_txt)))


class RundownList(QWidget):
    """
    The rundown of the hour, drawn by hand: a strip of colour per kind, and the one playing
    highlighted.
    """

    HEIGHT = 34
    chosen = pyqtSignal()
    moved = pyqtSignal(str, str)         # a song, and the one it goes before ("" = the end)
    menu = pyqtSignal(object)
    dropped = pyqtSignal(list, str)      # files, and the song they go before

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._signature = None
        self.selected = ""       # path of the song to come that is chosen
        self._drag = None        # (path, y where it was pressed)
        self._drop = None        # row before which what is being dragged would go
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.HEIGHT)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    # ---- choosing, moving and removing what is still to come

    def _row_at(self, y: float) -> int:
        return max(0, min(len(self._rows), int(y // self.HEIGHT)))

    def _before(self, y: float) -> str:
        """Path of the first song to come from that height on ("" = at the end)."""
        for f in self._rows[self._row_at(y + self.HEIGHT / 2):]:
            if f.get("edit"):
                return f["path"]
        return ""

    def mousePressEvent(self, ev):
        i = self._row_at(ev.position().y())
        f = self._rows[i] if i < len(self._rows) else {}
        self.selected = f["path"] if f.get("edit") else ""
        self._drag = (self.selected, ev.position().y()) if self.selected and ev.button() == Qt.MouseButton.LeftButton else None
        self.chosen.emit()
        self.update()

    def mouseMoveEvent(self, ev):
        if self._drag and abs(ev.position().y() - self._drag[1]) > 8:
            self._drop = self._row_at(ev.position().y() + self.HEIGHT / 2)
            self.update()

    def mouseReleaseEvent(self, ev):
        drag, drop, self._drag, self._drop = self._drag, self._drop, None, None
        if drag and drop is not None:
            before = self._before(ev.position().y())
            if before != drag[0]:
                self.moved.emit(drag[0], before)
        self.update()

    def contextMenuEvent(self, ev):
        if self.selected:
            self.menu.emit(ev.globalPos())

    def dragEnterEvent(self, ev):
        if any(u.isLocalFile() for u in ev.mimeData().urls()):
            ev.acceptProposedAction()

    def dragMoveEvent(self, ev):
        self._drop = self._row_at(ev.position().y() + self.HEIGHT / 2)
        self.update()
        ev.acceptProposedAction()

    def dragLeaveEvent(self, ev):
        self._drop = None
        self.update()

    def dropEvent(self, ev):
        self._drop = None
        self.update()
        self.dropped.emit([u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()], self._before(ev.position().y()))
        ev.acceptProposedAction()

    def set(self, rows: list, signature) -> bool:
        """Returns whether anything has changed."""
        if signature == self._signature:
            return False
        self._rows = rows
        self._signature = signature
        if self.selected and not any(f.get("edit") and f["path"] == self.selected for f in rows):
            self.selected = ""                            # it is playing already
            self.chosen.emit()
        self.setFixedHeight(max(1, len(rows)) * self.HEIGHT)
        self.update()
        return True

    def y_current(self):
        for i, f in enumerate(self._rows):
            if f["state"] == "air":
                return i * self.HEIGHT
        for i, f in enumerate(self._rows):
            if f["state"] != "end":
                return i * self.HEIGHT
        return None

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width()
        height = self.HEIGHT
        f_hour, f_title, f_remark = style.mono(10), style.text(10.5, True), style.text(9)
        f_artist = style.text(10)
        w_remark = int(min(310, width * 0.27))
        x_dur = width - w_remark - 78
        x_title = 204
        if not self._rows:
            p.setPen(QColor(style.DIM))
            p.setFont(style.text(10))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter),
                       tr("No schedule yet: choose the songs folder in Time slots."))
            return
        first = max(0, ev.rect().top() // height)
        last = min(len(self._rows) - 1, ev.rect().bottom() // height)
        for i in range(first, last + 1):
            f = self._rows[i]
            y = i * height
            air = f["state"] == "air"
            pass_ = f["state"] == "end"
            alpha = 105 if pass_ else 255
            if air:
                p.fillRect(QRectF(0, y, width, height), QColor("#1d2a40"))
            elif self.selected and f.get("edit") and f["path"] == self.selected:
                p.fillRect(QRectF(0, y, width, height), QColor("#2a2f38"))
            p.fillRect(QRectF(0, y + 2, 4, height - 4),
                       QColor(style.ACCENT) if air else style.color(f["kind"]).darker(100 if not pass_ else 220))
            p.setPen(QPen(QColor("#20262e"), 1))
            p.drawLine(QPointF(0, y + height - 0.5), QPointF(width, y + height - 0.5))

            ink = QColor(style.TEXT)
            ink.setAlpha(alpha)
            dim = QColor(style.DIM)
            dim.setAlpha(alpha)
            p.setPen(ink)
            p.setFont(f_hour)
            p.drawText(QRectF(16, y, 84, height), int(Qt.AlignmentFlag.AlignVCenter), hms(f["t"]))
            paint_chip(p, QRectF(108, y + 7, 82, height - 14), f["kind"], None, alpha)

            p.setFont(f_title)
            fm = QFontMetrics(f_title)
            gap = max(40, x_dur - x_title - 12)
            title = fm.elidedText(f["title"], Qt.TextElideMode.ElideRight, gap)
            p.setPen(ink)
            p.drawText(QRectF(x_title, y, gap, height), int(Qt.AlignmentFlag.AlignVCenter), title)
            used = fm.horizontalAdvance(title)
            if f.get("artist") and gap - used > 60:
                p.setFont(f_artist)
                p.setPen(dim)
                fa = QFontMetrics(f_artist)
                p.drawText(QRectF(x_title + used + 10, y, gap - used - 10, height),
                           int(Qt.AlignmentFlag.AlignVCenter),
                           fa.elidedText("— " + f["artist"], Qt.TextElideMode.ElideRight, gap - used - 10))
            p.setFont(f_hour)
            p.setPen(ink)
            p.drawText(QRectF(x_dur, y, 66, height),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), duration(f["dur"]))
            if f.get("remark"):
                p.setFont(f_remark)
                p.setPen(dim)
                p.drawText(QRectF(width - w_remark, y, w_remark - 10, height), int(Qt.AlignmentFlag.AlignVCenter),
                           QFontMetrics(f_remark).elidedText(f["remark"], Qt.TextElideMode.ElideRight, w_remark - 10))
        if self._drop is not None:
            p.fillRect(QRectF(0, self._drop * height - 2, width, 3), QColor(style.ACCENT))
