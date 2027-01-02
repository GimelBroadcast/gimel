# -*- coding: utf-8 -*-
"""
The pages of the window: the on-air one and the configuration ones.

The configuration ones work on a copy of the configuration (ctx.cfg) that the window saves or discards as a
whole; none touches the core on its own except to ask (what is in a folder, which cards there are).
"""

import copy
import os
import time
from datetime import datetime

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QPainter
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFrame, QGridLayout,
                             QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem,
                             QMenu, QMessageBox, QPushButton, QScrollArea, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from .. import config as config_module
from ..config import CUE_BREAK, CUE_ENDBREAK
from ..schema import SCHEMA, TEMPLATES_CUE
from ..language import N_, tr
from ..broadcast_log import NAMES as NAMES_BROADCAST_LOG
from . import style
from .form import Form
from .widgets import (ProgressStrip, PathField, Chip, ElidedLabel, RundownList, HourClock,
                      VuMeter, hms, mmss)


def button(text: str, category: str = "", on_press=None) -> QPushButton:
    b = QPushButton(text)
    if category:
        b.setProperty("category", category)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if on_press is not None:
        b.clicked.connect(on_press)
    return b


def restyle(w) -> None:
    """After changing a property the style depends on."""
    w.style().unpolish(w)
    w.style().polish(w)


class Card(QFrame):
    def __init__(self, title: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(18, 14, 18, 16)
        self.box.setSpacing(8)
        self.caption = None
        if title:
            self.caption = QLabel(tr(title).upper())
            self.caption.setObjectName("caption")
            self.caption.setFont(style.text(8, True, 1.6))
            self.box.addWidget(self.caption)


def in_scroll(content: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setFrameShape(QFrame.Shape.NoFrame)
    s.setWidget(content)
    # after setWidget, which is what sets it: without this it paints the window background over the
    # card's
    content.setAutoFillBackground(False)
    s.viewport().setAutoFillBackground(False)
    return s


def schedule(x) -> str:
    return "%02d–%02d" % (x.begin, x.until)


# ================================================================ on air

class OnAirPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._t_user = 0.0
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)

        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        root.addWidget(self.error)

        top = QHBoxLayout()
        top.setSpacing(14)

        # ---- what is playing
        t = Card(N_("Now on air"))
        self.chip = Chip()
        t.box.addWidget(self.chip)
        self.title = ElidedLabel(style.text(23, True))
        t.box.addWidget(self.title)
        self.artist = ElidedLabel(style.text(13), style.DIM)
        t.box.addWidget(self.artist)
        t.box.addSpacing(6)
        self.bar = ProgressStrip()
        t.box.addWidget(self.bar)
        times = QHBoxLayout()
        self.va = QLabel("")
        self.va.setFont(style.mono(11))
        self.va.setObjectName("dim")
        self.intro = QLabel("")
        self.intro.setFont(style.mono(16, True))
        self.intro.setStyleSheet("color: #fbbf24;")
        self.intro.setToolTip(tr("Intro countdown: until the vocals come in"))
        self.left_ = QLabel("")
        self.left_.setFont(style.mono(24, True))
        times.addWidget(self.va, 0, Qt.AlignmentFlag.AlignTop)
        times.addStretch(1)
        times.addWidget(self.intro)
        times.addSpacing(18)
        times.addWidget(self.left_)
        t.box.addLayout(times)
        self.over = ElidedLabel(style.text(10.5, True), style.COLOR_KIND["jingle"])
        t.box.addWidget(self.over)
        self.after = ElidedLabel(style.text(10.5), style.DIM)
        t.box.addWidget(self.after)
        self.aux_lists = ElidedLabel(style.text(10.5, True), "#c084fc")
        t.box.addWidget(self.aux_lists)
        self.notice = ElidedLabel(style.text(9.5), "#fbbf24")
        t.box.addWidget(self.notice)
        t.box.addStretch(1)
        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.b_go_live = button(tr("▶  GO ON AIR"), "green", self.toggle)
        self.b_go_live.setMinimumWidth(170)
        self.b_go_live.setMinimumHeight(46)
        self.b_go_live.setFont(style.text(11.5, True, 1.0))
        self.b_skip = button("»  " + tr("Skip song"), "", lambda: ctx.core.skip())
        self.b_skip.setMinimumHeight(46)
        self.b_hold = button("", "", lambda: ctx.core.hold())
        self.b_hold.setMinimumHeight(46)
        self.b_hold.setVisible(False)
        self._way = None
        self.b_redo = button("↻  " + tr("Rebuild the schedule"), "small", lambda: ctx.core.replan())
        self.b_redo.setToolTip(tr("Plan the rest of the hour again, starting right now"))
        self.b_intro = button(tr("Mark intro"), "", self._mark_intro)
        self.b_intro.setMinimumHeight(46)
        self.b_intro.setToolTip(tr("Press it right when the vocals of the playing song come in: the"
                                   " end of its intro is noted, for the countdown"))
        controls.addWidget(self.b_go_live)
        controls.addWidget(self.b_skip)
        controls.addWidget(self.b_hold)
        controls.addWidget(self.b_intro)
        controls.addStretch(1)
        t.box.addLayout(controls)
        top.addWidget(t, 5)

        # ---- the hour
        t2 = Card(N_("The hour"))
        self.clock = HourClock()
        t2.box.addWidget(self.clock, 1)
        self.vu = VuMeter()
        t2.box.addWidget(self.vu)
        top.addWidget(t2, 3)
        root.addLayout(top, 5)

        # ---- the rundown
        t3 = Card(N_("This hour's schedule"))
        self.rotation_rundown = t3.caption
        row = QHBoxLayout()
        row.addWidget(button("+  " + tr("Put a song in…"), "small", self._put_in))
        self.b_up = button("▲", "small", lambda: self._edit("up"))
        self.b_down = button("▼", "small", lambda: self._edit("down"))
        self.b_out = button(tr("Take out"), "small", lambda: self._edit("out"))
        for b in (self.b_up, self.b_down, self.b_out):
            b.setEnabled(False)
            row.addWidget(b)
        self.pending = ElidedLabel(style.text(9.5), "#fbbf24")
        row.addWidget(self.pending, 1)
        row.addWidget(self.b_redo)
        t3.box.addLayout(row)
        self._finder = None
        self.entries = RundownList()
        self.entries.chosen.connect(self._chosen)
        self.entries.moved.connect(lambda path, before: ctx.core.playout.move(path, before=before))
        self.entries.menu.connect(self._menu)
        self.entries.dropped.connect(self._dropped)
        self.scroll = in_scroll(self.entries)
        self.scroll.verticalScrollBar().actionTriggered.connect(self._touched)
        t3.box.addWidget(self.scroll, 1)
        root.addWidget(t3, 6)
        self._on_air = None

    def _touched(self, *_):
        self._t_user = time.monotonic()

    # ---- the rundown, by hand

    def _chosen(self) -> None:
        for b in (self.b_up, self.b_down, self.b_out):
            b.setEnabled(bool(self.entries.selected))
        self._touched()

    def _edit(self, what: str) -> None:
        path, k = self.entries.selected, self.ctx.core.playout
        if path:
            self._touched()
            if what == "out":
                k.remove(path)
                self.entries.selected = ""
                self._chosen()
            else:
                k.move(path, -1 if what == "up" else 1)

    def _menu(self, pos) -> None:
        path, k = self.entries.selected, self.ctx.core.playout
        m = QMenu(self)
        m.addAction(tr("Play it next"), lambda: k.move(path, -999))
        m.addAction(tr("Put a song in before it…"), lambda: self._put_in(path))
        m.addSeparator()
        m.addAction(tr("Take out"), lambda: self._edit("out"))
        m.exec(pos)

    def _dropped(self, files: list, before: str) -> None:
        for f in files:
            good, message = self.ctx.core.request(os.path.normpath(f), "before", before)
            if not good:
                self.ctx.warn(message, True)

    def _put_in(self, before="") -> None:
        from .finder import Finder
        if self._finder is None:
            self._finder = Finder(self)
        self._finder.ask(before if isinstance(before, str) else "")

    def go_live(self) -> None:
        good, message = self.ctx.core.start_up()
        if message:
            self.ctx.warn(message, not good)

    def _mark_intro(self) -> None:
        good, message = self.ctx.core.mark_intro()
        self.ctx.warn(message, not good)

    def toggle(self) -> None:
        if self.ctx.core.playout.on_air:
            self.ctx.core.stop()
        else:
            self.go_live()

    def refresh(self, e: dict) -> None:
        airs = bool(e.get("on_air"))
        now = e["clock"]
        if e.get("error"):
            self.error.setText(e["error"])
        self.error.setVisible(bool(e.get("error")))

        if airs != self._on_air:
            self._on_air = airs
            self.b_go_live.setText(tr("■  STOP") if airs else tr("▶  GO ON AIR"))
            self.b_go_live.setProperty("category", "red" if airs else "green")
            restyle(self.b_go_live)
            self.b_skip.setEnabled(airs)
            self.b_redo.setEnabled(airs)
            self.b_intro.setEnabled(airs)

        way = (airs, e.get("mode", "auto"), e.get("waiting", False), e.get("stop_after", False))
        if way != self._way:
            self._way = way
            _, mode, waiting, stop = way
            self.b_skip.setText("»  " + tr("Skip song") if mode == "auto" else "▶  " + tr("Next") + "  (F8)")
            self.b_skip.setProperty("category", "accent" if waiting else "")
            self.b_hold.setVisible(airs and mode == "assist" and not waiting)
            self.b_hold.setText(tr("It will stop after this one") if stop else tr("Stop after this one") + "  (F9)")
            self.b_hold.setProperty("category", "accent" if stop else "")
            restyle(self.b_skip)
            restyle(self.b_hold)

        a = e.get("current")
        self.chip.set(a["kind"] if a else "")
        if a:
            self.title.set(a["title"])
            self.artist.set(a.get("artist") or "")
        else:
            self.title.set("…" if airs else tr("Off air"))
            self.artist.set("" if airs else tr("Below, the rotation that would air if you went "
                                               "on air now"))
        if a and airs and a["dur"] > 0:
            va = max(0.0, now - a["t"])
            self.bar.set(va / a["dur"], a["kind"])
            self.va.setText(mmss(min(va, a["dur"])))
            self.left_.setText("-" + mmss(a["dur"] - va))
            intro = a.get("intro") or 0.0
            self.intro.setText(tr("INTRO %s") % mmss(intro - va) if intro > va else "")
        else:
            self.bar.set(0.0)
            self.va.setText("")
            self.left_.setText("")
            self.intro.setText("")
        j = e.get("jingle")
        self.over.set("♪  " + tr("on top: ") + j["title"] if j else "")
        aux = e.get("aux") or []
        self.aux_lists.set("   ·   ".join(
            "%s: %s%s" % (x["name"], x["title"], ("  -" + mmss(x["left_"])) if x.get("left_") else "")
            for x in aux))

        rundown = e.get("rundown") or []
        sig = next((f for f in rundown if f["state"] in ("plan", "prep", "prog")
                    and f["kind"] not in ("silence", "cue", "jingle")), None)
        if sig:
            self.after.set(tr("Up next:   %s%s   ·   %s") % (
                sig["title"], "  —  " + sig["artist"] if sig.get("artist") else "", hms(sig["t"])))
        else:
            self.after.set("")
        notices = e.get("notices") or []
        if e.get("waiting"):
            self.notice.set(tr("WAITING: press Next (F8) for the next song"))
        elif e.get("output_notice"):
            self.notice.set(e["output_notice"])
        elif notices and time.time() - notices[-1]["t"] < 90:
            self.notice.set("%s   %s" % (hms(notices[-1]["t"]), notices[-1]["text"]))
        else:
            self.notice.set("")

        anchor = e.get("anchor")
        if airs and anchor:
            count = mmss(anchor["t"] - now)
            caption = tr("time signal") if anchor["category"] == "time_signal" else (anchor.get("name") or tr("block"))
        else:
            d = datetime.fromtimestamp(now)
            count = mmss(3600 - (d.minute * 60 + d.second))
            caption = tr("top of the hour")
        signature = tuple((round(f["t"]), f["kind"], f["title"], f["state"], f["remark"], round(f["dur"]))
                          for f in rundown)
        waits = e.get("requests") or []
        self.pending.set(tr("Waiting for a place: ") + ", ".join(waits) if waits else "")
        self.clock.set(e.get("h0", 0.0), rundown, signature, now, count, caption, e.get("slot", ""))
        vu = e.get("vu") or (0.0, 0.0)
        self.vu.set(vu[0], vu[1], bool(e.get("limiting")))
        if self.entries.set(rundown, signature):
            h0 = e.get("h0", 0.0)
            self.rotation_rundown.setText((tr("THIS HOUR'S SCHEDULE") if airs else tr("PLANNED ROTATION (OFF AIR)"))
                                          + "   ·   %s – %s" % (hms(h0)[:5], hms(h0 + 3600)[:5]))
            if time.monotonic() - self._t_user > 8.0:  # it follows what is playing, unless someone is looking at it
                y = self.entries.y_current()
                if y is not None:
                    self.scroll.verticalScrollBar().setValue(max(0, y - 2 * RundownList.HEIGHT))


# ================================================================ list + form

class ListRow(QWidget):
    """An entry of the list: name on the left, detail on the right."""

    def __init__(self):
        super().__init__()
        f = QHBoxLayout(self)
        f.setContentsMargins(2, 0, 2, 0)
        self.name = QLabel("")
        self.detail = QLabel("")
        self.detail.setObjectName("help")
        f.addWidget(self.name, 1)
        f.addWidget(self.detail)

    def set(self, name: str, detail: str, active: bool) -> None:
        self.name.setText(name or tr("(no name)"))
        decoder = QFont(self.name.font())
        decoder.setStrikeOut(not active)
        self.name.setFont(decoder)
        self.name.setStyleSheet("color: %s;" % (style.TEXT if active else style.DIM))
        self.detail.setText(detail)


class ListPage(QWidget):
    """
    List of things on the left (slots, blocks, events, servers) and the form of the chosen one on the right.
    """

    def __init__(self, ctx, title: str, schema: list, entries, new, detail, active,
                 fixed=None, remark: str = "", empty: str = "", header=None, footer=None,
                 on_change=None, embedded: bool = False):
        super().__init__()
        self.ctx = ctx
        self._entries = entries  # function -> the list of objects in ctx.cfg
        self._new = new          # function -> new object
        self._detail = detail
        self._active = active
        self._fixed = fixed                 # function -> fixed object that goes first (the general programming)
        self._on_change = on_change
        root = QHBoxLayout(self)
        root.setContentsMargins(*((0, 0, 0, 0) if embedded else (18, 16, 18, 16)))
        root.setSpacing(14)

        left = Card(title)
        left.setFixedWidth(300)
        self.lw = QListWidget()
        self.lw.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.lw.currentRowChanged.connect(self._choose)
        left.box.addWidget(self.lw, 1)
        buttons = QGridLayout()
        buttons.setSpacing(6)
        self.b_add = button("+ " + tr("Add"), "small", self._add)
        self.b_dup = button(tr("Duplicate"), "small", self._duplicate)
        self.b_up = button("▲", "small", lambda: self._move(-1))
        self.b_lower = button("▼", "small", lambda: self._move(1))
        self.b_removes = button(tr("Delete"), "small", self._remove)
        buttons.addWidget(self.b_add, 0, 0)
        buttons.addWidget(self.b_dup, 0, 1)
        buttons.addWidget(self.b_up, 0, 2)
        buttons.addWidget(self.b_lower, 0, 3)
        buttons.addWidget(self.b_removes, 1, 0, 1, 2)
        left.box.addLayout(buttons)
        if remark:
            n = QLabel(tr(remark))
            n.setObjectName("help")
            n.setWordWrap(True)
            left.box.addWidget(n)
        root.addWidget(left)

        right = Card()
        inside = QWidget()
        col = QVBoxLayout(inside)
        col.setContentsMargins(0, 0, 10, 0)
        self.header = header
        if header is not None:
            col.addWidget(header)
        self.form = Form(schema, ctx.core, lambda c: bool(c.get("slot_only")) and self._is_fixed())
        self.form.changed.connect(self._change)
        col.addWidget(self.form)
        if footer is not None:
            col.addWidget(footer)
        col.addStretch(1)
        self.empty = QLabel(tr(empty or N_("Nothing here yet. Press “Add”.")))
        self.empty.setObjectName("dim")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._inside = inside
        if embedded:
            right.box.addWidget(inside)
        else:
            right.box.addWidget(in_scroll(inside), 1)
        right.box.addWidget(self.empty)
        root.addWidget(right, 1)

    # the objects, with the fixed one (if any) in front
    def _show_all(self) -> list:
        items = list(self._entries())
        return ([self._fixed()] if self._fixed else []) + items

    def _is_fixed(self) -> bool:
        return self._fixed is not None and self.lw.currentRow() == 0

    def current(self):
        show_all = self._show_all()
        i = self.lw.currentRow()
        return show_all[i] if 0 <= i < len(show_all) else None

    def load(self, row=None) -> None:
        show_all = self._show_all()
        if row is None:
            row = max(0, self.lw.currentRow())
        self.lw.blockSignals(True)
        self.lw.clear()
        for i, obj in enumerate(show_all):
            it = QListWidgetItem()
            w = ListRow()
            self._paint_row(w, obj, self._fixed is not None and i == 0)
            it.setSizeHint(QSize(10, 42))                 # the style sheet padding takes 16
            self.lw.addItem(it)
            self.lw.setItemWidget(it, w)
        self.lw.blockSignals(False)
        row = min(row, len(show_all) - 1)
        self.lw.setCurrentRow(row)
        self._choose(row)

    def _paint_row(self, w: ListRow, obj, fixed: bool) -> None:
        if fixed:
            w.set(config_module.slot_name(obj.name), tr("the rest"), True)
        else:
            w.set(obj.name, self._detail(obj), bool(self._active(obj)))

    def _choose(self, row: int) -> None:
        obj = self.current()
        has = obj is not None
        self._inside.setVisible(has)
        self.empty.setVisible(not has)
        fixed = self._is_fixed()
        for b in (self.b_dup, self.b_up, self.b_lower, self.b_removes):
            b.setEnabled(has and not fixed)
        self.form.set(obj)
        if self._on_change is not None:
            self._on_change(obj)

    def _change(self) -> None:
        i = self.lw.currentRow()
        obj = self.current()
        if obj is not None:
            w = self.lw.itemWidget(self.lw.item(i))
            if w is not None:
                self._paint_row(w, obj, self._is_fixed())
        if self._on_change is not None:
            self._on_change(obj)
        self.ctx.changed()

    def _index(self) -> int:
        """Position of the chosen row within the real list (without the fixed one)."""
        return self.lw.currentRow() - (1 if self._fixed else 0)

    def _add(self) -> None:
        self._entries().append(self._new())
        self.ctx.changed()
        self.load(len(self._show_all()) - 1)

    def _duplicate(self) -> None:
        obj = self.current()
        if obj is None or self._is_fixed():
            return
        clone = copy.deepcopy(obj)
        clone.name = (clone.name or "") + " " + tr("(copy)")
        self._entries().insert(self._index() + 1, clone)
        self.ctx.changed()
        self.load(self.lw.currentRow() + 1)

    def _move(self, d: int) -> None:
        entries = self._entries()
        k = self._index()
        j = k + d
        if k < 0 or not 0 <= j < len(entries):
            return
        entries[k], entries[j] = entries[j], entries[k]
        self.ctx.changed()
        self.load(self.lw.currentRow() + d)

    def _remove(self) -> None:
        obj = self.current()
        if obj is None or self._is_fixed():
            return
        r = QMessageBox.question(self, tr("Delete"), tr("Delete “%s”?") % (obj.name or ""))
        if r != QMessageBox.StandardButton.Yes:
            return
        del self._entries()[self._index()]
        self.ctx.changed()
        self.load(max(0, self.lw.currentRow() - 1))


class BlockDiagram(QWidget):
    """The ad block, drawn: what goes after what, and how long it lasts."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.b = None
        self.setFixedHeight(46)

    def set(self, b) -> None:
        self.b = b
        self.update()

    def paintEvent(self, _):
        b = self.b
        if b is None:
            return
        fade = self.ctx.cfg.signals.fade
        chunks = [("song", tr("music"), tr("fades %g s") % fade)]
        if b.silence_before > 0:
            chunks.append(("silence", tr("silence %g s") % b.silence_before,
                           tr("CUE at %g s") % b.cue_after if b.cue else ""))
        if b.jingle:
            chunks.append(("ad_jingle", tr("jingle"), tr("intro")))
        if b.content == "filler":
            chunks.append(("filler", tr("filler"), tr("%g s exactly") % b.duration))
        else:
            chunks.append(("spot", tr("spots"), tr("%g s exactly") % b.duration))
        if b.silence_after > 0:
            chunks.append(("silence", tr("to black %g s") % b.silence_after,
                           tr("CUE at %g s") % b.cue_rejoin_after if b.cue else ""))
        if b.outro_jingle:
            chunks.append(("ad_jingle", tr("jingle"), tr("return")))
        chunks.append(("song", tr("music"), ""))
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = (self.width() - 3 * (len(chunks) - 1)) / len(chunks)
        for i, (kind, top, bottom) in enumerate(chunks):
            r = QRectF(i * (width + 3), 0, width, self.height() - 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(style.color(kind))
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor("#111111" if kind in style.TEXT_DARK else "#ffffff"))
            p.setFont(style.text(8.5, True))
            p.drawText(r.adjusted(2, 4, -2, -r.height() / 2), int(Qt.AlignmentFlag.AlignCenter), top)
            p.setFont(style.text(7.5))
            p.drawText(r.adjusted(2, r.height() / 2 - 2, -2, -4), int(Qt.AlignmentFlag.AlignCenter), bottom)


def page_slots(ctx) -> ListPage:
    return ListPage(
        ctx, N_("Programming"), SCHEMA["slot"], lambda: ctx.cfg.slots, config_module.Slot,
        schedule, lambda f: f.active, fixed=lambda: ctx.cfg.general,
        remark=N_("Each hour is built with the first time slot in the list that covers it; if none "
                  "does, with the general programming. The order matters: use ▲ and ▼."))


def page_ads(ctx) -> ListPage:
    schema = BlockDiagram(ctx)
    return ListPage(
        ctx, N_("Blocks"), SCHEMA["block"], lambda: ctx.cfg.ads, config_module.AdBlock,
        lambda b: "min %02d · %s" % (b.minute, schedule(b)), lambda b: b.active,
        remark=N_("A block is scheduled in every hour of its range. The music before and after it "
                  "adjusts itself so the hour still adds up."),
        empty=N_("There are no ad or break blocks. Press “Add”."),
        header=schema, on_change=schema.set)


def page_events(ctx) -> ListPage:
    return ListPage(
        ctx, N_("Events"), SCHEMA["event"], lambda: ctx.cfg.events,
        config_module.Event, lambda x: "min %02d%s · %s" % (
            x.minute, " ±%g" % x.margin if x.floating() else "", x.hours.strip() or schedule(x)),
        lambda x: x.active,
        remark=N_("An audio from a file or a folder, at the hours you choose. Exactly on its minute "
                  "(a bulletin, the half-hour signal: the music fades first) or with a margin: it "
                  "plays at the nearest song change, without cutting anything."),
        empty=N_("There are no events. Press “Add”."))


STATES_ICECAST = {"on_air": N_("streaming"), "connecting": N_("connecting…"),
                  "error": N_("no connection"), "stopped": N_("stopped")}


def icecast_text(streams: list, length: bool = False) -> str:
    """The state of the Icecast streams, in one line (or one per server)."""
    parts = []
    for f in streams:
        t = "%s: %s" % (f["name"], tr(STATES_ICECAST.get(f["state"], f["state"])))
        if f["state"] == "on_air":
            t += " (%s)" % mmss(f["seconds"])
        elif f.get("detail"):
            t += " — " + f["detail"]
        if length:
            t += "   ·   " + f["target"]
            if f.get("lost"):
                t += "   ·   " + tr("%d blocks lost to network congestion") % f["lost"]
        parts.append(t)
    return ("\n" if length else "   |   ").join(parts)


def page_icecast(ctx) -> ListPage:
    state = QLabel(tr("The streams connect when you go on air."))
    state.setObjectName("help")
    state.setWordWrap(True)
    return ListPage(
        ctx, N_("Icecast servers"), SCHEMA["icecast"], lambda: ctx.cfg.icecast, config_module.Icecast,
        lambda x: "%s %dk" % (x.format, x.bitrate), lambda x: x.active,
        remark=N_("The broadcast is sent to every active server, as well as to the sound card. To "
                  "broadcast through Icecast only, choose “No sound card” in Settings > Audio output."),
        empty=N_("There is no Icecast server. Press “Add”."), header=state)


# ================================================================ time signals

class SignalsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        inside = QWidget()
        col = QVBoxLayout(inside)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(14)

        t = Card(N_("Time signals"))
        self.form = Form(SCHEMA["signals"], ctx.core)
        self.form.changed.connect(ctx.changed)
        t.box.addWidget(self.form)
        col.addWidget(t)

        t2 = Card(N_("The audio for each hour"))
        row = QHBoxLayout()
        row.addWidget(button(tr("Fill from a folder…"), "small", self._fill_in))
        row.addWidget(button(tr("Clear"), "small", self._flush))
        remark = QLabel(tr("When filling, each audio goes to the hour of the number in its name "
                           "(07.mp3, hora_14.wav…)."))
        remark.setObjectName("help")
        row.addWidget(remark)
        row.addStretch(1)
        t2.box.addLayout(row)
        rej = QGridLayout()
        rej.setHorizontalSpacing(12)
        rej.setVerticalSpacing(6)
        self.fields = []
        for h in range(24):
            et = QLabel("%02d:00" % h)
            et.setFont(style.mono(10.5, True))
            rej.addWidget(et, h, 0, Qt.AlignmentFlag.AlignTop)
            c = PathField("file", ctx.core.summary)
            c.changed.connect(lambda path, h=h: self._set_(h, path))
            rej.addWidget(c, h, 1)
            self.fields.append(c)
        rej.setColumnStretch(1, 1)
        t2.box.addLayout(rej)
        col.addWidget(t2)
        col.addStretch(1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(in_scroll(inside))

    def load(self) -> None:
        s = self.ctx.cfg.signals
        self.form.set(s)
        for h, c in enumerate(self.fields):
            c.set(s.files.get(str(h), ""))

    def _set_(self, h: int, path: str) -> None:
        s = self.ctx.cfg.signals
        if path:
            s.files[str(h)] = path
        else:
            s.files.pop(str(h), None)
        self.ctx.changed()

    def _fill_in(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Folder with the time signals"))
        if not folder:
            return
        found = self.ctx.core.autosignals(folder)
        if not found:
            self.ctx.warn(tr("That folder has no audios with an hour number in their name."), True)
            return
        self.ctx.cfg.signals.files.update(found)
        self.ctx.changed()
        self.load()
        self.ctx.warn(tr("%d hours assigned by the number in each file name.") % len(found))

    def _flush(self) -> None:
        if QMessageBox.question(self, tr("Clear"), tr("Remove the audio from all 24 hours?")) \
                != QMessageBox.StandardButton.Yes:
            return
        self.ctx.cfg.signals.files.clear()
        self.ctx.changed()
        self.load()


# ================================================================ CUE and title

class CuePage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._kind_seen = {}
        inside = QWidget()
        col = QVBoxLayout(inside)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(14)

        t = Card(N_("Break and endbreak CUE"))
        self.form_cue = Form(SCHEMA["cue"], ctx.core)
        self.form_cue.changed.connect(ctx.changed)
        t.box.addWidget(self.form_cue)
        n = QLabel(tr("The break CUE is sent during the silence before each block and the endbreak "
                      "CUE during the closing silence (the seconds are set in each block). They go "
                      "to every active server below.") + " " +
                   tr("To test reception there is a sample server in tools/cue_receiver.py."))
        n.setObjectName("help")
        n.setWordWrap(True)
        t.box.addWidget(n)
        col.addWidget(t)

        footer = QWidget()
        fp = QHBoxLayout(footer)
        fp.setContentsMargins(0, 8, 0, 0)
        fp.addWidget(button(tr("Test: break"), "small", lambda: self._test("beginning")))
        fp.addWidget(button(tr("Test: endbreak"), "small", lambda: self._test("rejoin")))
        self.result = QLabel("")
        self.result.setObjectName("help")
        fp.addWidget(self.result, 1)
        self.targets = ListPage(
            ctx, N_("Servers"), SCHEMA["cue_target"], lambda: ctx.cfg.cue.targets,
            config_module.CueTarget, lambda d: d.kind, lambda d: d.active,
            empty=N_("There is no server to send the CUE to. Press “Add”."),
            footer=footer, on_change=self._kind, embedded=True)
        self.targets.setMinimumHeight(560)
        col.addWidget(self.targets)

        t3 = Card(N_("Now playing title"))
        self.form_meta = Form(SCHEMA["metadata"], ctx.core)
        self.form_meta.changed.connect(ctx.changed)
        t3.box.addWidget(self.form_meta)
        col.addWidget(t3)

        t4 = Card(N_("Last CUE sent"))
        self.sent = QLabel(tr("None yet."))
        self.sent.setObjectName("help")
        self.sent.setFont(style.mono(9))
        self.sent.setTextFormat(Qt.TextFormat.PlainText)
        self.sent.setWordWrap(True)
        t4.box.addWidget(self.sent)
        col.addWidget(t4)
        col.addStretch(1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(in_scroll(inside))

    def load(self) -> None:
        self._kind_seen = {}
        self.form_cue.set(self.ctx.cfg.cue)
        self.form_meta.set(self.ctx.cfg.metadata)
        self.targets.load()

    def _kind(self, d) -> None:
        """
        When changing the kind of a server, the target and messages of that kind are suggested.
        """
        if d is None:
            return
        before = self._kind_seen.get(id(d))
        self._kind_seen[id(d)] = d.kind
        if before is None or before == d.kind or d.kind not in TEMPLATES_CUE:
            return
        old_one, new = TEMPLATES_CUE.get(before), TEMPLATES_CUE[d.kind]
        if old_one is None or d.target == old_one[0]:
            d.target = new[0]
        if old_one is None or d.beginning == old_one[1]:
            d.beginning = new[1]
        if old_one is None or d.rejoin == old_one[2]:
            d.rejoin = new[2]
        QTimer.singleShot(0, lambda: self.targets.form.set(d))

    def _test(self, event: str) -> None:
        d = self.targets.current()
        if d is None:
            return
        self.result.setText(tr("Sending…"))
        self.result.repaint()
        r = self.ctx.core.test_cue(d, event)
        self.result.setObjectName("bad" if r.startswith("ERROR") else "help")
        restyle(self.result)
        self.result.setText(r)

    def refresh(self, e: dict) -> None:
        cues = e.get("cues") or []
        if not cues:
            return
        self.sent.setText("\n".join(
            "%s  %-9s  %-18s %s" % (hms(c["hour"]), CUE_BREAK if c["event"] == "beginning" else CUE_ENDBREAK,
                                    c["name"][:18], c["result"]) for c in reversed(cues)))


# ================================================================ settings

class SettingsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        inside = QWidget()
        col = QVBoxLayout(inside)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(14)
        self.forms = []
        for title, key, obj in ((N_("Station"), "system", lambda: ctx.cfg),
                                (N_("Audio output"), "output", lambda: ctx.cfg.output),
                                (N_("Mix"), "mix", lambda: ctx.cfg.mix),
                                (N_("Silence detector"), "silence", lambda: ctx.cfg.silence),
                                (N_("Backup (mirror playout)"), "backup", lambda: ctx.cfg.backup),
                                (N_("Programs from other computers"), "programs", lambda: ctx.cfg.programs),
                                (N_("Alerts"), "alerts", lambda: ctx.cfg.alerts),
                                (N_("Web panel"), "web", lambda: ctx.cfg.web)):
            t = Card(title)
            f = Form(SCHEMA[key], ctx.core)
            f.changed.connect(ctx.changed)
            t.box.addWidget(f)
            if key == "web":
                self.url = QLabel("")
                self.url.setObjectName("help")
                self.url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                t.box.addWidget(self.url)
            if key == "alerts":
                from .suite import add_alert_buttons
                add_alert_buttons(ctx, t.box, lambda f=f: f.set(ctx.cfg.alerts))
            if key == "programs":
                self.programs = QLabel("")
                self.programs.setObjectName("bad")
                t.box.addWidget(self.programs)
            if key == "backup":
                self.backup = QLabel("")
                self.backup.setObjectName("notice")
                self.backup.setWordWrap(True)
                t.box.addWidget(self.backup)
            col.addWidget(t)
            self.forms.append((f, obj))
        self.users = ListPage(ctx, N_("Users of the web panel"), SCHEMA["user"], lambda: ctx.cfg.web.users, config_module.User,
                              lambda u: {"view": tr("looks"), "operate": tr("operates")}.get(u.role, tr("everything")),
                              lambda u: u.active, embedded=True,
                              empty=N_("Only whoever knows the password above gets in. Press “Add” to give others their own."))
        self.users.setMinimumHeight(260)
        col.addWidget(self.users)
        col.addStretch(1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(in_scroll(inside))

    def load(self) -> None:
        for f, obj in self.forms:
            f.set(obj())
        self.users.load()
        web = self.ctx.web
        self.url.setText(tr("Right now: %s") % web.url if web is not None and web.url
                         else tr("The web panel is not running right now."))

    def refresh(self, e: dict) -> None:
        self.programs.setText(self.ctx.core.share.error)
        r = e.get("backup") or {}
        self.backup.setText(tr("Now: %s") % r["text"] if r.get("active") else "")


# ================================================================ network

class NetworkPage(QWidget):
    """This Playout as the head of a network, or as the local programming of a Nexus."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        inside = QWidget()
        col = QVBoxLayout(inside)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(14)
        t = Card(N_("Network"))
        self.form = Form(SCHEMA["network"], ctx.core)
        self.form.changed.connect(ctx.changed)
        t.box.addWidget(self.form)
        self.state = QLabel("")
        self.state.setObjectName("notice")
        self.state.setWordWrap(True)
        t.box.addWidget(self.state)
        col.addWidget(t)
        self.windows = ListPage(
            ctx, N_("Local programming"), SCHEMA["window"], lambda: ctx.cfg.network.windows, config_module.LocalWindow,
            lambda w: "min %02d · %g min%s" % (w.minute, w.duration, " · " + (w.codes.strip() or "ALL")),
            lambda w: w.active, embedded=True,
            remark=N_("At that time the local programming CUE is sent. Here nothing changes: this broadcast goes on for the stations "
                      "that do not break away."),
            empty=N_("There is no local programming. Press “Add”."))
        self.windows.setMinimumHeight(520)
        col.addWidget(self.windows)
        col.addStretch(1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(in_scroll(inside))

    def load(self) -> None:
        self.form.set(self.ctx.cfg.network)
        self.windows.load()

    def refresh(self, e: dict) -> None:
        self.state.setText(self.ctx.core.network.text())


# ================================================================ recordings

class RecordingsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        inside = QWidget()
        col = QVBoxLayout(inside)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(14)
        t = Card(N_("Recording now"))
        self.state = QLabel(tr("Nothing."))
        self.state.setObjectName("help")
        self.state.setWordWrap(True)
        self.state.setTextFormat(Qt.TextFormat.PlainText)
        t.box.addWidget(self.state)
        col.addWidget(t)
        self.entries = ListPage(
            ctx, N_("Scheduled recordings"), SCHEMA["recording"], lambda: ctx.cfg.recordings,
            lambda: config_module.new(config_module.Recording),
            lambda g: "%02d:%02d · %g min" % (g.hour, g.minute, g.duration), lambda g: g.active,
            remark=N_("Lines, correspondents or remotes to record at a set time. When finished, the "
                      "recording can go into an aux list by itself."),
            empty=N_("There are no scheduled recordings. Press “Add”."), embedded=True)
        self.entries.setMinimumHeight(560)
        col.addWidget(self.entries)
        t3 = Card(N_("Air logger"))
        self.form = Form(SCHEMA["logger"], ctx.core)
        self.form.changed.connect(ctx.changed)
        t3.box.addWidget(self.form)
        col.addWidget(t3)
        col.addStretch(1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(in_scroll(inside))

    def load(self) -> None:
        self.entries.load()
        self.form.set(self.ctx.cfg.logger)

    def refresh(self, _e=None) -> None:
        g = self.ctx.core.recordings.state()
        lines = ["●  %s  —  %s  (%s)" % (x["name"], os.path.basename(x["file"]), tr("%s left") % mmss(x["left_"]))
                 for x in g["in_progress"]]
        if g["logger"]:
            lines.append("●  %s  —  %s" % (tr("Air logger"), g["logger"]["file"]))
        for x in g["finished"][:5]:
            lines.append("%s  %s  —  %s%s" % (hms(x["t"]), x["name"], os.path.basename(x["file"]),
                                             ("   " + tr("ERROR: %s") % x["error"]) if x["error"] else ""))
        text = "\n".join(lines) or tr("Nothing.")
        if text != self.state.text():
            self.state.setText(text)


# ================================================================ log

class LogPage(QWidget):
    COLUMNS = (N_("Time"), N_("Type"), N_("Title"), N_("Artist"), N_("Seconds"), N_("Note"))

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        t = Card(N_("Broadcast log"))
        row = QHBoxLayout()
        self.day = QComboBox()
        self.day.setMinimumWidth(140)
        self.day.currentIndexChanged.connect(lambda _: self._read())
        row.addWidget(self.day)
        row.addWidget(button(tr("Refresh"), "small", self.load))
        row.addWidget(button(tr("Open the folder"), "small", self._open))
        row.addWidget(button(tr("Proof of play…"), "small", self._certificate))
        self.count = QLabel("")
        self.count.setObjectName("help")
        row.addWidget(self.count)
        row.addStretch(1)
        t.box.addLayout(row)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(x) for x in self.COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setShowGrid(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft)
        t.box.addWidget(self.table, 1)
        root.addWidget(t)

    def load(self) -> None:
        days = self.ctx.core.broadcast_log.days()
        chosen = self.day.currentText()
        self.day.blockSignals(True)
        self.day.clear()
        self.day.addItems(days)
        if chosen in days:
            self.day.setCurrentText(chosen)
        self.day.blockSignals(False)
        self._read()

    def _read(self) -> None:
        rows = self.ctx.core.broadcast_log.read(self.day.currentText()) if self.day.count() else []
        rows = list(reversed(rows))
        self.table.setRowCount(len(rows))
        for i, f in enumerate(rows):
            system = f.get("kind") == NAMES_BROADCAST_LOG["system"]
            for j, key in enumerate(("hour", "kind", "title", "artist", "seconds", "remark")):
                text = f.get(key, "")
                if key == "kind" or (key == "title" and system):
                    text = tr(text)                     # the file is always written in Spanish
                self.table.setItem(i, j, QTableWidgetItem(text))
        self.count.setText(tr("%d lines") % len(rows) if rows else tr("Nothing has been broadcast yet."))

    def _open(self) -> None:
        folder = self.ctx.core.broadcast_log.folder
        if folder and os.path.isdir(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _certificate(self) -> None:
        """The spots aired between two dates, as a page to print or save as PDF."""
        from PyQt6.QtWidgets import QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QLineEdit
        from PyQt6.QtCore import QDate
        d = QDialog(self)
        d.setWindowTitle(tr("Proof of play"))
        f = QFormLayout(d)
        today = QDate.currentDate()
        begin = QDateEdit(today.addDays(-today.day() + 1))
        until = QDateEdit(today)
        for w in (begin, until):
            w.setCalendarPopup(True)
            w.setDisplayFormat("dd/MM/yyyy")
        filter_text = QLineEdit()
        filter_text.setPlaceholderText(tr("advertiser or campaign (optional)"))
        f.addRow(tr("From"), begin)
        f.addRow(tr("To"), until)
        f.addRow(tr("Filter"), filter_text)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        a, b = begin.date().toString("yyyy-MM-dd"), until.date().toString("yyyy-MM-dd")
        path, _ = QFileDialog.getSaveFileName(self, tr("Save the proof of play"),
                                              "certificate %s %s.html" % (a, b), tr("Web page (*.html)"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self.ctx.core.certificate(a, b, filter_text.text()))
        except OSError as e:
            self.ctx.warn(tr("Could not save: %s") % e, True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
