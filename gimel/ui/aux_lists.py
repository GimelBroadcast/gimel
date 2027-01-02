# -*- coding: utf-8 -*-
"""
Page of the aux lists, the cart wall and the preview (see gimel/aux_lists.py). Everything touched here
goes to the core at once: it is not configuration waiting for "Save changes", it is live operation.
"""

import os

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QGridLayout, QHBoxLayout,
                             QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                             QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from .. import aux_lists as aux_module
from .. import paths
from ..language import N_, tr
from . import style
from .pages import Card, button, in_scroll
from .widgets import ProgressStrip, ElidedLabel, hms, mmss

COLOR_AUX = "#a855f7"


def audio_filter() -> str:
    return "%s (%s);;%s (*.*)" % (tr("Audio"), " ".join("*" + e for e in paths.EXT_AUDIO), tr("All"))


def _combo(options, value, on_change) -> QComboBox:
    w = QComboBox()
    w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    w.setMinimumContentsLength(7)                 # let it shrink with the window instead of pushing
    for v, text in options:
        w.addItem(text, v)
    i = w.findData(value)
    w.setCurrentIndex(max(0, i))
    w.currentIndexChanged.connect(lambda _: on_change(w.currentData()))
    return w


def _set_combo(w: QComboBox, value) -> None:
    i = w.findData(value)
    if i >= 0 and i != w.currentIndex():
        w.blockSignals(True)
        w.setCurrentIndex(i)
        w.blockSignals(False)


def card_outputs(core) -> list:
    return [("%s|%s" % (s["api"], s["name"]), "%s  ·  %s" % (s["api"].replace("Windows ", ""), s["name"]))
            for s in core.outputs()]


# ================================================================ the list

class Delegado(QStyledItemDelegate):
    """
    A row: number, title and artist, intro, duration; and the marks of what is playing and what is
    next.
    """

    HEIGHT = 28

    def sizeHint(self, option, index) -> QSize:
        return QSize(100, self.HEIGHT)

    def paint(self, p: QPainter, option, index) -> None:
        d = index.data(Qt.ItemDataRole.UserRole) or {}
        r = QRectF(option.rect).adjusted(1, 1, -1, -1)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if d.get("playing"):
            background = QColor(COLOR_AUX)
            background.setAlpha(70)
        elif option.state & QStyle.StateFlag.State_Selected:
            background = QColor("#24303f")
        elif d.get("next_item"):
            background = QColor("#1f2a1f")
        else:
            background = None
        if background is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(background)
            p.drawRoundedRect(r, 4, 4)
        if d.get("next_item"):
            p.setPen(QPen(QColor(style.GREEN), 2))
            p.drawLine(int(r.left()) + 2, int(r.top()) + 4, int(r.left()) + 2, int(r.bottom()) - 4)
        dim = QColor(style.DIM)
        p.setFont(style.mono(8.5))
        p.setPen(QColor(COLOR_AUX) if d.get("playing") else dim)
        brand = "▶" if d.get("playing") else ("›" if d.get("next_item") else str(index.row() + 1))
        p.drawText(r.adjusted(6, 0, 0, 0).toRect().adjusted(0, 0, 0, 0),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), brand)
        right = 8
        p.setFont(style.mono(9))
        p.setPen(QColor(style.TEXT) if not d.get("pending") else dim)
        dur = mmss(d["dur"]) if d.get("dur") else ("…" if d.get("pending") else "—")
        p.drawText(r.adjusted(0, 0, -right, 0).toRect(),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), dur)
        right += 46
        if d.get("intro"):
            p.setFont(style.mono(8))
            p.setPen(QColor("#fbbf24"))
            p.drawText(r.adjusted(0, 0, -right, 0).toRect(),
                       int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), "i%.0f" % d["intro"])
            right += 30
        if d.get("stop"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(style.RED))
            p.drawRect(QRectF(r.right() - right - 10, r.center().y() - 4, 8, 8))
            right += 18
        text = r.adjusted(30, 0, -right, 0)
        p.setFont(style.text(9.5, bool(d.get("playing"))))
        p.setPen(QColor("#f87171") if d.get("error") else QColor(style.TEXT))
        fm = p.fontMetrics()
        title = d.get("title", "")
        if d.get("artist"):
            title += "  —  " + d["artist"]
        p.drawText(text.toRect(), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   fm.elidedText(title, Qt.TextElideMode.ElideRight, int(text.width())))
        p.restore()


class ListView(QListWidget):
    """
    The items of an aux list: reordered by dragging, and accepts audio dropped from the file
    manager.
    """

    released = pyqtSignal(list, int)  # paths, row where they are dropped
    moved = pyqtSignal(int, int)      # de, a

    def __init__(self):
        super().__init__()
        self.setItemDelegate(Delegado(self))
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setAcceptDrops(True)
        self.setMinimumHeight(86)
        self.setStyleSheet("QListWidget::item { padding: 0; border: none; }")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            paths_ = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
            it = self.itemAt(e.position().toPoint())
            self.released.emit(paths_, self.row(it) if it is not None else self.count())
            e.acceptProposedAction()
            return
        de = self.currentRow()
        it = self.itemAt(e.position().toPoint())
        a = self.row(it) if it is not None else self.count() - 1
        e.ignore()                                        # the core sets the order: it is redrawn from there
        if de >= 0 and a >= 0 and de != a:
            self.moved.emit(de, a)


class ListPanel(Card):
    def __init__(self, page, n: int):
        super().__init__("")
        self.page = page
        self.n = n
        self.est = {}
        self.elements = []
        self.box.setContentsMargins(14, 10, 14, 10)
        self.box.setSpacing(5)
        self.setMinimumHeight(330)
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.name = ElidedLabel(style.text(8.5, True, 1.4), COLOR_AUX)
        hdr.addWidget(self.name, 3)
        self.state = ElidedLabel(style.text(8.5), style.DIM)
        hdr.addWidget(self.state, 2)
        self.b_options = button(tr("Options") + "  ▾", "small", self._options)
        hdr.addWidget(self.b_options)
        self.box.addLayout(hdr)
        row = QHBoxLayout()
        self.title = ElidedLabel(style.text(12, True))
        row.addWidget(self.title, 1)
        self.left_ = QLabel("")
        self.left_.setFont(style.mono(15, True))
        row.addWidget(self.left_)
        self.box.addLayout(row)
        row = QHBoxLayout()
        self.artist = ElidedLabel(style.text(9), style.DIM)
        row.addWidget(self.artist, 1)
        self.intro = QLabel("")
        self.intro.setFont(style.mono(10, True))
        self.intro.setStyleSheet("color: #fbbf24;")
        row.addWidget(self.intro)
        row.addSpacing(8)
        self.va = QLabel("")
        self.va.setFont(style.mono(8.5))
        self.va.setObjectName("dim")
        row.addWidget(self.va)
        self.box.addLayout(row)
        self.bar = ProgressStrip()
        self.bar.setFixedHeight(7)
        self.box.addWidget(self.bar)
        controls = QHBoxLayout()
        controls.setSpacing(5)
        self.b_play = button("▶", "green", lambda: self._action("play"))
        self.b_play.setToolTip(tr("Play (or resume after pause)"))
        self.b_pause = button("❚❚", "", lambda: self._action("pause"))
        self.b_pause.setToolTip(tr("Pause"))
        self.b_stop = button("■", "", lambda: self._action("stop"))
        self.b_stop.setToolTip(tr("Stop"))
        self.b_sig = button("⏭", "", lambda: self._action("next_item"))
        self.b_sig.setToolTip(tr("Skip to next"))
        for b in (self.b_play, self.b_pause, self.b_stop, self.b_sig):
            b.setFixedHeight(30)
            b.setMinimumWidth(30)
            controls.addWidget(b, 1)
        self.box.addLayout(controls)
        settings = QHBoxLayout()
        settings.setSpacing(5)
        self.mode = _combo([(m, tr(aux_module.NAME_MODE[m])) for m in aux_module.MODES], "assist",
                           lambda v: self._fit(mode=v))
        self.mode.setToolTip(tr("Manual: each file is fired by hand. Live assist: segues up to a "
                                "stop point. Automatic: segues everything."))
        settings.addWidget(self.mode, 1)
        self.main_air = _combo([(m, tr(aux_module.SHORT_MAIN[m])) for m in aux_module.WITH_MAIN], "over",
                               lambda v: self._fit(main_air=v))
        self.main_air.setToolTip(tr("What happens to the main playout while this list plays. The "
                                    "main playout never stops: its hour keeps running underneath."))
        settings.addWidget(self.main_air, 1)
        self.box.addLayout(settings)
        self.entries = ListView()
        self.entries.itemDoubleClicked.connect(lambda it: self._action("play", index=self.entries.row(it)))
        self.entries.customContextMenuRequested.connect(self._menu)
        self.entries.released.connect(self._released)
        self.entries.moved.connect(lambda de, a: self._action("move", index=de, target=a))
        self.box.addWidget(self.entries, 1)
        footer = QHBoxLayout()
        footer.setSpacing(5)
        footer.addWidget(button("+ " + tr("Audio files…"), "small", self._add_files))
        footer.addWidget(button("+ " + tr("Folder or playlist…"), "small", self._add_folder))
        self.total = ElidedLabel(style.text(8.5), style.DIM)
        footer.addWidget(self.total, 1)
        self.box.addLayout(footer)

    # ------------------------------------------------------------ commands

    def _action(self, action: str, **d) -> None:
        self.page.action(dict(d, action=action, entries=self.n))

    def _fit(self, **fields) -> None:
        self._action("settings", fields=fields)

    def _add_files(self) -> None:
        r, _ = QFileDialog.getOpenFileNames(self, tr("Add audio files to %s") % self.est.get("visible", ""), "",
                                            audio_filter())
        if r:
            self._action("add", paths=r)

    def _add_folder(self) -> None:
        menu = QMenu(self)
        menu.addAction(tr("A folder…"), lambda: self._choose_folder())
        menu.addAction(tr("An .m3u / .pls playlist…"), lambda: self._choose_playlist())
        menu.exec(self.cursor().pos())

    def _choose_folder(self) -> None:
        c = QFileDialog.getExistingDirectory(self, tr("Audio folder"))
        if c:
            self._action("add", paths=[c])

    def _choose_playlist(self) -> None:
        r, _ = QFileDialog.getOpenFileName(self, tr("Playlist"), "", tr("Playlists (*.m3u *.m3u8 *.pls)"))
        if r:
            self._action("add", paths=[r])

    def _released(self, paths_: list, row: int) -> None:
        if paths_:
            self._action("add", paths=paths_, position=row)

    def _chosen(self) -> list:
        return sorted(self.entries.row(it) for it in self.entries.selectedItems())

    def _menu(self, pos) -> None:
        it = self.entries.itemAt(pos)
        menu = QMenu(self)
        if it is not None:
            i = self.entries.row(it)
            d = self.elements[i] if i < len(self.elements) else {}
            menu.addAction(tr("Play now"), lambda: self._action("play", index=i))
            menu.addAction(tr("Cue as next"), lambda: self._action("cue", index=i))
            a = menu.addAction(tr("Stop point after this one"), lambda: self._action("stop_point", index=i))
            a.setCheckable(True)
            a.setChecked(bool(d.get("stop")))
            menu.addSeparator()
            menu.addAction(tr("Preview"), lambda: self.page.action({"action": "preview", "entries": self.n,
                                                                           "index": i}))
            menu.addAction(tr("Preview the ending"), lambda: self.page.action(
                {"action": "preview", "entries": self.n, "index": i, "final": True}))
            menu.addAction(tr("Intro…"), lambda: self.page.manual_intro(d.get("path", ""), d.get("intro", 0.0)))
            menu.addSeparator()
            chosen = self._chosen() or [i]
            menu.addAction(tr("Remove from the list") + ("  (%d)" % len(chosen) if len(chosen) > 1 else ""),
                           lambda: self._action("remove", indices=chosen))
        else:
            menu.addAction(tr("Add audio files…"), self._add_files)
        menu.exec(self.entries.viewport().mapToGlobal(pos))

    def _options(self) -> None:
        e = self.est
        menu = QMenu(self)
        menu.addAction(tr("Rename…"), self._rename)
        a = menu.addAction(tr("Loop: start over at the end"), lambda: self._fit(loop=not e.get("loop")))
        a.setCheckable(True)
        a.setChecked(bool(e.get("loop")))
        a = menu.addAction(tr("Announce the title (RDS, Icecast) while playing"),
                           lambda: self._fit(title=not e.get("title")))
        a.setCheckable(True)
        a.setChecked(bool(e.get("title")))
        menu.addAction(tr("How much the main playout is ducked… (%g dB)") % e.get("duck_db", 12), self._duck)
        menu.addAction(tr("Volume of this list… (%+g dB)") % e.get("gain_db", 0), self._gain)
        sub = menu.addMenu(tr("Output"))
        group = []
        a = sub.addAction(tr("With the broadcast (same output and mix)"), lambda: self._fit(output=""))
        a.setCheckable(True)
        a.setChecked(not e.get("output"))
        group.append(a)
        sub.addSeparator()
        for value, text in card_outputs(self.page.ctx.core):
            a = sub.addAction(text, lambda v=value: self._fit(output=v))
            a.setCheckable(True)
            a.setChecked(e.get("output") == value)
        menu.addSeparator()
        menu.addAction(tr("Save the list as…"), self._save)
        menu.addAction(tr("Empty the list"), self._flush)
        menu.exec(self.b_options.mapToGlobal(self.b_options.rect().bottomLeft()))

    def _rename(self) -> None:
        t, ok = QInputDialog.getText(self, tr("Name"), tr("List name:"), text=self.est.get("name", ""))
        if ok:
            self._fit(name=t)

    def _duck(self) -> None:
        v, ok = QInputDialog.getDouble(self, tr("Duck the main playout"), tr("dB the main playout is ducked:"),
                                       float(self.est.get("duck_db", 12)), 0, 60, 1)
        if ok:
            self._fit(duck_db=v)

    def _gain(self) -> None:
        v, ok = QInputDialog.getDouble(self, tr("Volume"), tr("dB (on top of the normalized level):"),
                                       float(self.est.get("gain_db", 0)), -24, 12, 1)
        if ok:
            self._fit(gain_db=v)

    def _save(self) -> None:
        r, _ = QFileDialog.getSaveFileName(self, tr("Save the list"), (self.est.get("visible") or "entries") + ".m3u8",
                                           tr("Playlist (*.m3u8)"))
        if r:
            error = self.page.ctx.core.aux.save_list(self.n, r)
            self.page.ctx.warn(error or tr("List saved to %s") % os.path.normpath(r), bool(error))

    def _flush(self) -> None:
        if QMessageBox.question(self, tr("Clear"), tr("Remove all audio files from “%s”?") % self.est.get("visible", "")) \
                == QMessageBox.StandardButton.Yes:
            self._action("clear")

    # ------------------------------------------------------------ painting

    def refresh(self, e: dict, now: float) -> None:
        self.est = e
        self.name.set(e["visible"].upper())
        out = e.get("output")
        states = {"playing": tr("playing"), "pause": tr("paused"), "stopped": tr("stopped")}
        text = states.get(e["state"], "")
        if out:
            text += "   ·   " + tr("via %s") % out.split("|", 1)[-1]
        self.state.set(text)
        _set_combo(self.mode, e["mode"])
        _set_combo(self.main_air, e["main_air"])
        if "elements" in e:
            self._repopulate(e["elements"])
        self._marks(e)
        playing = e["state"] == "playing"
        self.b_play.setEnabled(e.get("ready", True))
        if e["state"] in ("playing", "pause"):
            self.title.set(e["what"])
            self.artist.set(e.get("who") or "")
            va = e["va"] if e["state"] == "pause" else max(0.0, now - e["t_start"])
            dur = e.get("dur") or 0.0
            self.bar.set(va / dur if dur else 0.0, "jingle")
            self.va.setText(mmss(va) + (" / " + mmss(dur) if dur else ""))
            self.left_.setText("-" + mmss(dur - va) if dur and playing else (tr("PAUSED") if not playing else ""))
            intro = e.get("intro") or 0.0
            self.intro.setText(tr("INTRO %s") % mmss(intro - va) if playing and intro > va else "")
        else:
            self.title.set(tr("Empty list") if not e["n_elements"] else
                           (tr("Next: %s") % self.elements[e["cursor"]]["title"]
                            if 0 <= e["cursor"] < len(self.elements) else tr("At the end of the list")))
            self.artist.set("")
            self.bar.set(0.0)
            self.va.setText("")
            self.left_.setText("")
            self.intro.setText("")
        parts = [tr("%d audios") % e["n_elements"]] if e["n_elements"] != 1 else [tr("1 audio file")]
        if e.get("total"):
            parts.append(mmss(e["total"]))
        if e.get("left_") is not None and playing:
            parts.append(tr("stops at %s") % hms(e["end"]))
        self.total.set("  ·  ".join(parts))

    def _repopulate(self, elements: list) -> None:
        self.elements = elements
        bar = self.entries.verticalScrollBar().value()
        chosen = set(self._chosen())
        self.entries.blockSignals(True)
        self.entries.clear()
        for i, d in enumerate(elements):
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, dict(d))
            it.setToolTip(d["path"])
            self.entries.addItem(it)
            if i in chosen:
                it.setSelected(True)
        self.entries.blockSignals(False)
        self.entries.verticalScrollBar().setValue(bar)

    def _marks(self, e: dict) -> None:
        playing = e["current"] if e["state"] == "playing" else -1
        for i in range(self.entries.count()):
            it = self.entries.item(i)
            d = it.data(Qt.ItemDataRole.UserRole)
            s, c = i == playing, i == e["cursor"]
            if d.get("playing") != s or d.get("next_item") != c:
                d = dict(d, playing=s, next_item=c)
                it.setData(Qt.ItemDataRole.UserRole, d)


# ================================================================ cart wall

class CartButton(QWidget):
    def __init__(self, page, i: int):
        super().__init__()
        self.page = page
        self.i = i
        self.d = {}
        self.va = 0.0
        self.setMinimumSize(70, 58)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def set(self, d: dict, now: float) -> None:
        va = max(0.0, now - d["t_start"]) if d.get("playing") else 0.0
        if d != self.d or abs(va - self.va) > 0.15:
            self.d, self.va = d, va
            self.setToolTip(d.get("path") or tr("No audio: right click to assign one, or drop a file here"))
            self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            if self.d.get("path"):
                self.page.action({"action": "fire", "button": self.i})
            else:
                self._assign()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.page.action({"action": "assign", "button": self.i, "path": urls[0]})

    def _assign(self) -> None:
        r, _ = QFileDialog.getOpenFileName(self, tr("Audio for button %d") % (self.i + 1), "", audio_filter())
        if r:
            self.page.action({"action": "assign", "button": self.i, "path": r})

    def _menu(self, pos) -> None:
        menu = QMenu(self)
        menu.addAction(tr("Assign an audio file…"), self._assign)
        if self.d.get("path"):
            menu.addAction(tr("Change the label…"), self._label)
            a = menu.addAction(tr("Looped (a music bed)"), lambda: self.page.action(
                {"action": "button", "button": self.i, "fields": {"loop": not self.d.get("loop")}}))
            a.setCheckable(True)
            a.setChecked(bool(self.d.get("loop")))
            menu.addAction(tr("Preview"), lambda: self.page.action({"action": "preview", "button": self.i}))
            menu.addSeparator()
            menu.addAction(tr("Remove the audio"), lambda: self.page.action({"action": "assign", "button": self.i,
                                                                               "path": ""}))
        menu.exec(self.mapToGlobal(pos))

    def _label(self) -> None:
        t, ok = QInputDialog.getText(self, tr("Label"), tr("Button text:"),
                                     text=self.d.get("label", "") if self.d.get("own") else "")
        if ok:
            self.page.action({"action": "button", "button": self.i, "fields": {"label": t}})

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        d = self.d
        playing = d.get("playing")
        if not d.get("path"):
            p.setPen(QPen(QColor(style.BORDER), 1, Qt.PenStyle.DashLine))
            p.setBrush(QColor("#12161b"))
        else:
            p.setPen(QPen(QColor(COLOR_AUX if playing else "#3b3150"), 1.5))
            p.setBrush(QColor("#2a1f3d" if not playing else "#3d2a5c"))
        p.drawRoundedRect(r, 6, 6)
        if playing and d.get("dur"):
            f = min(1.0, self.va / d["dur"])
            p.setPen(Qt.PenStyle.NoPen)
            c = QColor(COLOR_AUX)
            c.setAlpha(110)
            p.setBrush(c)
            p.setClipRect(QRectF(0, 0, self.width() * f, self.height()))
            p.drawRoundedRect(r, 6, 6)
            p.setClipping(False)
        p.setPen(QColor(style.DIM))
        p.setFont(style.mono(7.5))
        p.drawText(r.adjusted(6, 3, -6, -3), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                   str(self.i + 1) + ("  ∞" if d.get("loop") else ""))
        if d.get("path"):
            p.setPen(QColor("#ffffff"))
            p.setFont(style.text(8.5, True))
            p.drawText(r.adjusted(5, 12, -5, -12), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                       d.get("label", ""))
            if d.get("dur"):
                p.setPen(QColor("#ffffff" if playing else style.DIM))
                p.setFont(style.mono(7.5, bool(playing)))
                t = ("-" + mmss(d["dur"] - self.va)) if playing else mmss(d["dur"])
                p.drawText(r.adjusted(6, 3, -6, -3), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom), t)


# ================================================================ the page

class AuxPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._version = -1
        root = QHBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)

        lists = QWidget()
        grid_view = QGridLayout(lists)
        grid_view.setContentsMargins(0, 0, 0, 0)
        grid_view.setSpacing(14)
        self.panels = []
        for n in range(aux_module.N_PLAYLISTS):
            p = ListPanel(self, n)
            grid_view.addWidget(p, n // 2, n % 2)
            self.panels.append(p)
        root.addWidget(in_scroll(lists), 1)          # in a small window, better to scroll than to overlap

        right = QVBoxLayout()
        right.setSpacing(14)
        self.b_all = button("■  " + tr("STOP ALL"), "red", lambda: self.action({"action": "stop_all"}))
        self.b_all.setMinimumHeight(40)
        self.b_all.setToolTip(tr("Stops the four lists and the cart wall (the main playout goes on)"))
        right.addWidget(self.b_all)
        self.notice = QLabel("")
        self.notice.setObjectName("notice")
        self.notice.setWordWrap(True)
        self.notice.setVisible(False)
        right.addWidget(self.notice)

        t = Card(N_("Cart wall"))
        box = QGridLayout()
        box.setSpacing(6)
        self.buttons = []
        for i in range(aux_module.N_BUTTONS):
            b = CartButton(self, i)
            box.addWidget(b, i // 4, i % 4)
            self.buttons.append(b)
        t.box.addLayout(box)
        row = QHBoxLayout()
        self.b_main = _combo([(m, tr(aux_module.SHORT_MAIN[m])) for m in aux_module.WITH_MAIN], "over",
                             lambda v: self.action({"action": "cartwall", "fields": {"main_air": v}}))
        row.addWidget(self.b_main, 1)
        row.addWidget(button(tr("Stop cart wall"), "small", lambda: self.action({"action": "stop_cartwall"})))
        t.box.addLayout(row)
        n = QLabel(tr("Click: fire or stop. Right click: assign, label, loop. You can also drop "
                      "files on it."))
        n.setObjectName("help")
        n.setWordWrap(True)
        t.box.addWidget(n)
        right.addWidget(t)

        t2 = Card(N_("Preview"))
        self.pre_card = QComboBox()
        self.pre_card.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pre_card.currentIndexChanged.connect(self._pre_card)
        self.pre_card.setToolTip(tr("Sound card used for preview (the headphones one, not the "
                                    "on-air one)"))
        self.pre_card.setMinimumContentsLength(18)
        self.pre_card.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        t2.box.addWidget(self.pre_card)
        self.pre_same = QLabel(tr("Careful: it is the same sound card as the broadcast, the "
                                  "preview would be heard on air."))
        self.pre_same.setObjectName("bad")
        self.pre_same.setWordWrap(True)
        t2.box.addWidget(self.pre_same)
        self.pre_what = ElidedLabel(style.text(10, True))
        t2.box.addWidget(self.pre_what)
        self.pre_bar = ProgressStrip()
        self.pre_bar.setFixedHeight(8)
        t2.box.addWidget(self.pre_bar)
        row = QHBoxLayout()
        self.pre_t = QLabel("")
        self.pre_t.setFont(style.mono(9))
        self.pre_t.setObjectName("dim")
        row.addWidget(self.pre_t, 1)
        b = button(tr("Mark intro here"), "small", self._intro_pre)
        b.setToolTip(tr("Press it right when the vocals come in: the end of the intro is noted"))
        row.addWidget(b)
        row.addWidget(button("■", "small", lambda: self.action({"action": "stop_preview"})))
        t2.box.addLayout(row)
        right.addWidget(t2)
        right.addStretch(1)
        side = QWidget()
        side.setLayout(right)
        side.setFixedWidth(340)
        root.addWidget(side)
        self._load_cards()

    def load(self) -> None:
        self._version = -1
        self._load_cards()

    def _load_cards(self) -> None:
        e = self.ctx.core.aux.state(-2)["preview"]
        current = "%s|%s" % (e["api"], e["device"]) if e["device"] else ""
        self.pre_card.blockSignals(True)
        self.pre_card.clear()
        self.pre_card.addItem(tr("System default"), "")
        for value, text in card_outputs(self.ctx.core):
            self.pre_card.addItem(text, value)
        i = self.pre_card.findData(current)
        self.pre_card.setCurrentIndex(max(0, i))
        self.pre_card.blockSignals(False)

    def _pre_card(self, _) -> None:
        v = self.pre_card.currentData() or ""
        api, _, name = v.partition("|")
        self.action({"action": "preview_device", "api": api, "device": name})

    def _intro_pre(self) -> None:
        good, message = self.ctx.core.mark_preview_intro()
        self.ctx.warn(message, not good)

    def manual_intro(self, path: str, current: float) -> None:
        v, ok = QInputDialog.getDouble(self, tr("Intro"), tr("Intro seconds (0 = no mark):"),
                                       float(current or 0), 0, 600, 1)
        if ok and path:
            good, message = self.ctx.core.mark_intro(path, v)
            self.ctx.warn(message, not good)

    def action(self, d: dict) -> None:
        good, message = self.ctx.core.aux.action(d)
        if message:
            self.ctx.warn(message, not good)
        self.refresh()

    def refresh(self, _e=None) -> None:
        aux = self.ctx.core.aux
        e = aux.state(self._version)
        self._version = e["version"]
        import time
        now = time.time()
        for p, est in zip(self.panels, e["lists"]):
            p.refresh(est, now)
        for b, est in zip(self.buttons, e["cartwall"]["buttons"]):
            b.set(est, now)
        _set_combo(self.b_main, e["cartwall"]["main_air"])
        pre = e["preview"]
        self.pre_same.setVisible(bool(pre.get("same")))
        if pre["playing"]:
            self.pre_what.set(pre["what"])
            ofs = pre.get("ofs", 0.0)
            self.pre_bar.set(pre["va"] / pre["dur"] if pre["dur"] else 0.0, "jingle")
            self.pre_t.setText(mmss(ofs + pre["va"]) + (" / " + mmss(ofs + pre["dur"]) if pre["dur"] else ""))
        else:
            self.pre_what.set(tr("Nothing in preview"))
            self.pre_bar.set(0.0)
            self.pre_t.setText("")
        texts = []
        if not e["ready"]:
            texts.append(tr("Not on air: the lists that play with the broadcast and the cart wall "
                            "wait for it to start. Lists with their own sound card work anyway."))
        if e["emergency"]["active"]:
            texts.append(tr("EMERGENCY LIST ON AIR: the main broadcast is silent."))
        texts += [x["text"] for x in e["notices"][-2:]]
        self.notice.setText("\n".join(texts))
        self.notice.setVisible(bool(texts))
