# -*- coding: utf-8 -*-
"""
The window the other programs share: header, pages on the left, and Save / Discard for their settings. Each
program (gimel/ui/suite_*.py) only brings its pages and what is refreshed.
"""

import copy
import os
import sys

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QAbstractItemView, QButtonGroup, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMainWindow,
                             QMenuBar, QMessageBox, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import __version__, config as config_module
from .. import engine as engine_module
from .. import language, paths
from ..language import N_, tr
from ..schema import SCHEMA
from . import style
from .form import Form
from .main_window import Logo, create_app, icon, qt_language
from .pages import Card, ListPage, button, in_scroll, restyle
from .widgets import Lamp


class Tools:
    """What the forms ask the core for: cards, inputs and what there is in a folder."""

    def __init__(self, open_=lambda: False):
        self._open = open_

    @staticmethod
    def outputs() -> list:
        return engine_module.devices()

    @staticmethod
    def inputs() -> list:
        return engine_module.inputs()

    def refresh_outputs(self) -> list:
        return engine_module.devices(refresh=not self._open())

    @staticmethod
    def summary(path: str) -> dict:
        r = {"reading": False, "files": 0, "analyzed": 0, "errors": 0, "seconds": 0.0, "exists": os.path.exists(path)}
        if os.path.isfile(path):
            r["files"] = r["analyzed"] = 1
        elif os.path.isdir(path):
            for base, dirs, files in os.walk(path):
                r["files"] += sum(1 for f in files if paths.is_audio(f))
                if r["files"] > 5000:
                    break
            r["analyzed"] = r["files"]
        return r


class Context:
    def __init__(self, v, tools):
        self._v = v
        self.core = tools

    @property
    def cfg(self):
        return self._v.cfg

    def changed(self) -> None:
        self._v.mark(True)

    def warn(self, text: str, bad: bool = False) -> None:
        self._v.warn(text, bad)


class FormsPage(QWidget):
    """A page with several forms, each in its card: [(title, schema, function -> object)]."""

    def __init__(self, ctx, parts):
        super().__init__()
        inside = QWidget()
        col = QVBoxLayout(inside)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(14)
        self.forms = []
        for title, schema, obj in parts:
            card = Card(title)
            f = Form(schema, ctx.core)
            f.changed.connect(ctx.changed)
            card.box.addWidget(f)
            col.addWidget(card)
            self.forms.append((f, obj))
        self.col = col
        col.addStretch(1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(in_scroll(inside))

    def load(self) -> None:
        for f, obj in self.forms:
            f.set(obj())


class AlertsPage(FormsPage):
    """Where the alerts go, with a button to try them out."""

    def __init__(self, ctx, what=True):
        skip = () if what else ("silence", "silence_seconds", "icecast", "output", "off_air")
        schema = [x for x in SCHEMA["alerts"] if x["key"] not in skip and not (skip and x.get("only_playout"))]
        super().__init__(ctx, [(N_("Alerts"), schema, lambda: ctx.cfg.alerts)])
        self.ctx = ctx
        add_alert_buttons(ctx, self.forms[0][0].parentWidget().box, self.load)


def add_alert_buttons(ctx, box, reload) -> None:
    """Find the Telegram chat, and send a test message."""
    import threading
    from .. import alerts
    row = QHBoxLayout()
    result = QLabel("")
    result.setObjectName("help")
    result.setWordWrap(True)
    answer = []

    def later(f):
        result.setText(tr("Sending…"))

        def go():
            try:
                answer.append(f())
            except Exception as e:
                answer.append((False, str(e)))
        threading.Thread(target=go, daemon=True).start()
        clock.start(150)

    def look():
        if not answer:
            return
        clock.stop()
        ok, text = answer.pop()
        result.setObjectName("help" if ok else "bad")
        restyle(result)
        result.setText(text)

    def find():
        cfg = ctx.cfg.alerts

        def f():
            chat = alerts.find_chat(cfg.telegram_token)
            if not chat:
                return False, tr("Nobody has written to the bot yet: send it any message from your phone and press again.")
            cfg.telegram_chat = chat
            QTimer.singleShot(0, clock, lambda: (ctx.changed(), reload()))
            return True, tr("Found: %s") % chat
        later(f)

    def test():
        cfg = copy.deepcopy(ctx.cfg.alerts)

        def f():
            errors = alerts.send(cfg, "GIMEL", tr("This is a test: the alerts work."))
            if not (cfg.telegram_chat.strip() or cfg.mail_to.strip()):
                return False, tr("There is nowhere to send them: fill in Telegram or the email.")
            return not errors, "\n".join(errors) or tr("Sent. Look at your phone or your mailbox.")
        later(f)
    clock = QTimer(result)
    clock.timeout.connect(look)
    row.addWidget(button(tr("Find my chat"), "small", find))
    row.addWidget(button(tr("Send a test"), "small", test))
    row.addWidget(result, 1)
    box.addLayout(row)


def table(headers, widths=(), stretch: int = -1) -> QTableWidget:
    w = QTableWidget(0, len(headers))
    w.setHorizontalHeaderLabels([tr(x) for x in headers])
    w.verticalHeader().setVisible(False)
    w.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    w.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    w.setShowGrid(False)
    w.setWordWrap(False)
    h = w.horizontalHeader()
    h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    for i, x in enumerate(widths):
        w.setColumnWidth(i, x)
    if stretch >= 0:
        h.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    return w


def fill(w: QTableWidget, rows: list, colors=None) -> None:
    """rows: lists of texts. It only touches what has changed, so that the selection and the scroll stay."""
    if w.rowCount() != len(rows):
        w.setRowCount(len(rows))
    for i, r in enumerate(rows):
        for j, x in enumerate(r):
            it = w.item(i, j)
            if it is None:
                it = QTableWidgetItem()
                w.setItem(i, j, it)
            if it.text() != x:
                it.setText(x)
            color = colors(i, j) if colors is not None else None
            it.setForeground(style.QColor(color or style.TEXT))


class Lights(QWidget):
    """A grid of things and their state, with a coloured dot."""

    def __init__(self, names):
        super().__init__()
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(7)
        g.setColumnStretch(2, 1)
        self._rows = {}
        for i, (key, text) in enumerate(names):
            dot, name, value = QLabel("●"), QLabel(tr(text)), QLabel("")
            name.setObjectName("dim")
            value.setWordWrap(True)
            g.addWidget(dot, i, 0, Qt.AlignmentFlag.AlignTop)
            g.addWidget(name, i, 1, Qt.AlignmentFlag.AlignTop)
            g.addWidget(value, i, 2)
            self._rows[key] = (dot, value)

    def set(self, key: str, ok, text: str) -> None:
        """ok: True green, False red, None grey, "warn" amber."""
        dot, value = self._rows[key]
        c = {True: style.GREEN, False: style.RED, "warn": "#fbbf24"}.get(ok, "#4b5563")
        css = "color: %s;" % c
        if dot.styleSheet() != css:
            dot.setStyleSheet(css)
        if value.text() != text:
            value.setText(text)


class SuiteWindow(QMainWindow):
    NAME = "GIMEL"
    PAGES = ()               # (key, title, function(ctx) -> page with load() and, perhaps, refresh(state))
    PERIOD = 200
    LAMP = True              # the ON AIR light: only in the ones that put something on air

    def __init__(self, program):
        super().__init__()
        self.program = program
        self.cfg = copy.deepcopy(program.cfg)
        self._dirty = False
        self._language = ""
        self.ctx = Context(self, Tools(self._is_open))
        self.ctx.program = program
        self.setWindowIcon(icon())
        self.setWindowTitle("%s %s" % (self.NAME, __version__))
        self.resize(1180, 780)
        self.setMinimumSize(940, 600)
        self._t_floating = QTimer(self)
        self._t_floating.setSingleShot(True)
        self._t_floating.timeout.connect(lambda: self.floating.setVisible(False))
        self._mount()
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tic)
        self._clock.start(self.PERIOD)
        self._tic()

    def _is_open(self) -> bool:
        e = getattr(self.program, "engine", None)
        return e is not None and e.is_open()

    def _mount(self, page: int = 0) -> None:
        self._language = language.current()
        bar = QMenuBar()
        m = bar.addMenu(tr("&File"))
        self.to_save = m.addAction(tr("&Save changes"), self.save)
        self.to_save.setShortcut("Ctrl+S")
        self.to_discard = m.addAction(tr("&Discard changes"), self.discard)
        m.addSeparator()
        m.addAction(tr("E&xit"), self.close)
        m = bar.addMenu(tr("&Language"))
        for code, name in language.LANGUAGES:
            a = m.addAction(name, lambda marked=False, c=code: self._set_language(c))
            a.setCheckable(True)
            a.setChecked(code == language.current())
        m = bar.addMenu(tr("&Help"))
        m.addAction(tr("&About %s") % self.NAME, self._about)
        self.setMenuBar(bar)

        center = QWidget()
        center.setObjectName("background")
        root = QVBoxLayout(center)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QWidget()
        header.setObjectName("header")
        header.setFixedHeight(62)
        f = QHBoxLayout(header)
        f.setContentsMargins(18, 0, 18, 0)
        f.setSpacing(14)
        f.addWidget(Logo(36))
        brand = QLabel(self.NAME.upper())
        brand.setFont(style.text(14, True, 3.0))
        brand.setStyleSheet("color: %s;" % style.ACCENT)
        f.addWidget(brand)
        self.station = QLabel("")
        self.station.setObjectName("dim")
        self.station.setFont(style.text(12))
        f.addWidget(self.station)
        f.addStretch(1)
        self.lamp = Lamp()
        f.addWidget(self.lamp)
        self.lamp.setVisible(self.LAMP)
        root.addWidget(header)

        middle = QHBoxLayout()
        middle.setSpacing(0)
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(208)
        col = QVBoxLayout(side)
        col.setContentsMargins(0, 12, 0, 14)
        col.setSpacing(2)
        self.group = QButtonGroup(side)
        self.stack = QStackedWidget()
        self.pages = []
        for i, (key, title, make) in enumerate(self.PAGES):
            b = button(tr(title), "nav")
            b.setCheckable(True)
            self.group.addButton(b, i)
            col.addWidget(b)
            p = make(self.ctx)
            self.pages.append(p)
            self.stack.addWidget(p)
        self.group.idClicked.connect(self._page)
        col.addStretch(1)
        box = QVBoxLayout()
        box.setContentsMargins(14, 0, 14, 0)
        self.b_save = button(tr("Save changes"), "", self.save)
        self.b_discard = button(tr("Discard"), "small", self.discard)
        box.addWidget(self.b_save)
        box.addWidget(self.b_discard)
        col.addLayout(box)
        middle.addWidget(side)
        middle.addWidget(self.stack, 1)
        root.addLayout(middle, 1)
        self.floating = QLabel("", center)
        self.floating.setWordWrap(True)
        self.floating.setVisible(False)
        self.setCentralWidget(center)
        self._load()
        self.mark(self._dirty)
        self.group.button(page).setChecked(True)
        self._page(page)

    def _load(self) -> None:
        for p in self.pages:
            if hasattr(p, "load"):
                p.load()

    def _page(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        p = self.pages[i]
        if hasattr(p, "shown"):
            p.shown()

    def _set_language(self, code: str) -> None:
        self.cfg.language = language.set(code)
        self.program.cfg.language = code
        config_module.save(self.program.cfg, self.program.path_cfg)
        self._remount()

    def _remount(self) -> None:
        from PyQt6.QtWidgets import QApplication
        qt_language(QApplication.instance())
        self._mount(self.stack.currentIndex())

    def mark(self, dirty: bool) -> None:
        self._dirty = dirty
        for x in (self.b_save, self.b_discard, self.to_save, self.to_discard):
            x.setEnabled(dirty)
        want = "accent" if dirty else ""
        if self.b_save.property("category") != want:
            self.b_save.setProperty("category", want)
            restyle(self.b_save)

    def save(self) -> None:
        w = self.focusWidget()
        if w is not None:
            w.clearFocus()
        try:
            notice = self.program.save_config(copy.deepcopy(self.cfg))
        except Exception as e:
            self.warn(tr("Could not save: %s") % e, True)
            return
        self.mark(False)
        if language.current() != self.cfg.language:
            self.cfg.language = language.set(self.cfg.language)
            self._remount()
        self.warn(notice or tr("Configuration saved and applied."), bool(notice))

    def discard(self) -> None:
        self.cfg = copy.deepcopy(self.program.cfg)
        self.mark(False)
        self._load()

    def warn(self, text: str, bad: bool = False) -> None:
        self.floating.setText(text)
        self.floating.setStyleSheet(
            "background: %s; border: 1px solid %s; border-radius: 8px; padding: 12px 16px; font-size: 10pt;"
            % ("#7f1d1d" if bad else style.PANEL2, style.RED if bad else style.ACCENT))
        c = self.centralWidget()
        self.floating.setFixedWidth(min(520, c.width() - 60))
        self.floating.adjustSize()
        self.floating.move(c.width() - self.floating.width() - 24, c.height() - self.floating.height() - 30)
        self.floating.setVisible(True)
        self.floating.raise_()
        self._t_floating.start(9000 if bad else 5000)

    def _about(self) -> None:
        QMessageBox.about(self, self.NAME, "<b>%s %s</b><br>%s<br><br>%s" % (
            self.NAME, __version__, tr("Part of GIMEL."), tr("Free software, under the GNU GPL version 3.")))

    # ------------------------------------------------------------ state

    def state(self) -> dict:
        return self.program.state()

    def _tic(self) -> None:
        e = self.state()
        name = e.get("station", "")
        if self.station.text() != name:
            self.station.setText(name)
        self.lamp.set(bool(e.get("on_air")))
        p = self.pages[self.stack.currentIndex()]
        if hasattr(p, "refresh"):
            p.refresh(e)

    def question(self) -> str:
        """What is asked before quitting ("" = nothing)."""
        return ""

    def closeEvent(self, ev) -> None:
        q = self.question()
        if q and QMessageBox.question(self, self.NAME, q) != QMessageBox.StandardButton.Yes:
            ev.ignore()
            return
        if self._dirty:
            b = QMessageBox.StandardButton
            r = QMessageBox.question(self, self.NAME, tr("There are unsaved configuration changes.\nSave them before quitting?"),
                                     b.Yes | b.No | b.Cancel)
            if r == b.Cancel:
                ev.ignore()
                return
            if r == b.Yes:
                self.save()
        self._clock.stop()
        ev.accept()


def list_page(title, schema, entries, new, detail, **more):
    """Shorthand for a ListPage inside SuiteWindow.PAGES."""
    return lambda ctx: ListPage(ctx, title, schema, lambda: entries(ctx.cfg), new, detail, lambda x: x.active, **more)


def run(window, program, who: str) -> int:
    """Open the window of a program and stay there until it is closed."""
    language.set(program.cfg.language)
    app = create_app(os.path.join(paths.user_folder(), "ui-" + who), "gimel." + who)
    v = window(program)
    v.show()
    if getattr(program.cfg, "auto_start", False) and hasattr(program, "start"):
        def go():
            ok, text = program.start()
            if text:
                v.warn(text, not ok)
        QTimer.singleShot(400, go)
    try:
        return app.exec()
    finally:
        program.close()
        sys.stdout.flush() if sys.stdout else None
