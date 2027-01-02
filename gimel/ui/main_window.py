# -*- coding: utf-8 -*-
"""
Main window of GIMEL (PyQt6).

    menus      file, broadcast, view, language and help (with the update from GitHub)
    header     brand, station, on-air light and clock
    side       the pages, and save / discard the configuration changes
    centre     the chosen page
    footer     audio output, web panel, library analysis

The window knows nothing about audio: every tenth of a second it asks the core for a snapshot of the state and
draws it. The configuration pages work on a copy (self.cfg) that only reaches the core when Save is pressed.

Changing the language restarts nothing: what is on screen (menus, framework and pages) is built again with the
new texts, and the half-edited configuration stays where it was.
"""

import ctypes
import html
import os
import sys
import tempfile
import threading
import time
from datetime import datetime

from PyQt6.QtCore import QLibraryInfo, QLocale, QRectF, Qt, QTimer, QTranslator, QUrl
from PyQt6.QtGui import (QActionGroup, QColor, QDesktopServices, QIcon, QKeySequence, QPainter,
                         QPalette, QPen, QPixmap)
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLabel,
                             QMainWindow, QMenuBar, QMessageBox, QProgressDialog, QStackedWidget,
                             QTextBrowser, QVBoxLayout, QWidget)

from .. import NAME, REPOSITORY, __version__
from .. import updater
from .. import config as config_module
from .. import language
from .. import whats_new as news_module
from ..language import N_, tr
from . import style
from .aux_lists import AuxPage
from .presenter import PresenterScreen
from .music import MusicPage
from .pages import (NetworkPage, SettingsPage, CuePage, OnAirPage, RecordingsPage, LogPage,
                    SignalsPage, button, page_events, page_slots, page_icecast,
                    page_ads, restyle, icecast_text)
from .prerecord import PrerecordDialog, open_producer
from .widgets import Lamp, hms

DAYS = (N_("Monday"), N_("Tuesday"), N_("Wednesday"), N_("Thursday"), N_("Friday"), N_("Saturday"),
        N_("Sunday"))
MONTHS = (N_("January"), N_("February"), N_("March"), N_("April"), N_("May"), N_("June"),
          N_("July"), N_("August"), N_("September"), N_("October"), N_("November"),
          N_("December"))


def paint_logo(p: QPainter, r: QRectF) -> None:
    """The gimel: the letter the program is named after."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(style.ACCENT), max(1.5, r.width() * 0.045)))
    p.setBrush(QColor("#1b2028"))
    m = r.width() * 0.05
    p.drawRoundedRect(r.adjusted(m, m, -m, -m), r.width() * 0.2, r.width() * 0.2)
    p.setPen(QColor(style.ACCENT))
    f = style.text(1, True)
    f.setPixelSize(int(r.height() * 0.66))
    p.setFont(f)
    p.drawText(r.adjusted(0, -r.height() * 0.05, 0, 0), int(Qt.AlignmentFlag.AlignCenter), "ג")


def icon() -> QIcon:
    pm = QPixmap(256, 256)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    paint_logo(p, QRectF(0, 0, 256, 256))
    p.end()
    return QIcon(pm)


class Logo(QWidget):
    def __init__(self, side: int = 40):
        super().__init__()
        self.setFixedSize(side, side)

    def paintEvent(self, _):
        paint_logo(QPainter(self), QRectF(0, 0, self.width(), self.height()))


class Context:
    """What the pages need from the window."""

    def __init__(self, main_window, core, web):
        self._v = main_window
        self.core = core
        self.web = web

    @property
    def cfg(self):
        return self._v.cfg

    def changed(self) -> None:
        self._v.mark(True)

    def warn(self, text: str, bad: bool = False) -> None:
        self._v.warn(text, bad)


class MainWindow(QMainWindow):
    PAGES = (("broadcast", N_("On air")), ("aux_lists", N_("Aux lists and cart wall")),
             ("slots", N_("Time slots")), ("music", N_("Music")), ("signals", N_("Time signals")),
             ("ads", N_("Ads / break")), ("events", N_("Events")),
             ("recordings", N_("Recordings")),
             ("cue", N_("CUE and title")), ("network", N_("Network")), ("icecast", N_("Icecast")), ("settings", N_("Settings")),
             ("registro", N_("Log")))

    def __init__(self, core, web=None):
        super().__init__()
        self.core = core
        self.web = web
        self.cfg = core.config()
        self._source = core.cfg             # to know whether it was changed from the web panel
        self._dirty = False
        self._dark = False
        self._busy = False               # halfway through looking for or downloading an update
        self._without_questions = False  # just close: the update does it, and it has already asked
        self.presenter = None            # the presenter screen, when it is opened
        self.ctx = Context(self, core, web)
        self.setWindowTitle("%s %s" % (NAME, __version__))
        self.setWindowIcon(icon())
        self.resize(1340, 880)
        self.setMinimumSize(1080, 700)

        self._t_floating = QTimer(self)
        self._t_floating.setSingleShot(True)
        self._t_floating.timeout.connect(lambda: self.floating.setVisible(False))
        self._clock_ui = QTimer(self)
        self._clock_ui.timeout.connect(self._tic)
        self._mount()
        self._clock_ui.start(100)
        self._tic()

    # ------------------------------------------------------------ framework

    def _mount(self, page: int = 0) -> None:
        """
        The menus, the framework and the pages, with the texts of the current language. Called when opening and
        every time the language changes: what has to be kept (the half-edited configuration) lives in the window.
        """
        self._language = language.current()
        self._date = ""
        self._airs = None
        self.setLocale(QLocale())             # field numbers, as in that language
        self._menus()
        center = QWidget()
        center.setObjectName("background")
        root = QVBoxLayout(center)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header())
        middle = QHBoxLayout()
        middle.setSpacing(0)
        middle.addWidget(self._sidebar())
        self.stack = QStackedWidget()
        middle.addWidget(self.stack, 1)
        root.addLayout(middle, 1)
        root.addWidget(self._footer())

        # The configuration pages are built the first time they are opened: building them all at
        # start-up kept the window blank for several seconds.
        self._factories = {"aux_lists": AuxPage, "slots": page_slots,
                           "signals": SignalsPage, "ads": page_ads,
                           "events": page_events, "recordings": RecordingsPage,
                           "cue": CuePage, "network": NetworkPage, "music": MusicPage, "icecast": page_icecast, "settings": SettingsPage,
                           "registro": LogPage}
        self._mounted = {}     # name -> page
        self._by_load = set()  # built ones whose form has become outdated
        self.p_broadcast = OnAirPage(self.ctx)
        self.stack.addWidget(self.p_broadcast)
        for _ in self.PAGES[1:]:
            self.stack.addWidget(QWidget())

        self.floating = QLabel("", center)
        self.floating.setWordWrap(True)
        self.floating.setVisible(False)
        self.setCentralWidget(center)         # the previous one, if any, is destroyed with everything in it
        self._go(page)

    def _menus(self) -> None:
        bar = QMenuBar()

        m = bar.addMenu(tr("&File"))
        self.to_save = m.addAction(tr("&Save changes"), self.save)
        self.to_save.setShortcut(QKeySequence.StandardKey.Save)
        self.to_discard = m.addAction(tr("&Discard changes"), self.discard)
        m.addSeparator()
        m.addAction(tr("&Import configuration…"), self._import_file)
        m.addAction(tr("&Export configuration…"), self._export)
        m.addSeparator()
        m.addAction(tr("Import a &log (music or traffic)…"), self._import_log)
        m.addSeparator()
        m.addAction(tr("Pre-&record hours to a file…"), self._prerecord).setShortcut("Ctrl+R")
        m.addAction(tr("Open GIMEL &Producer (voice tracks)"), lambda: open_producer())
        m.addSeparator()
        m.addAction(tr("Open the data &folder"), self._open_data)
        m.addSeparator()
        m.addAction(tr("E&xit"), self.close).setShortcut("Ctrl+Q")

        m = bar.addMenu(tr("&Broadcast"))
        self.to_air = m.addAction(tr("&Go on air"), lambda: self.p_broadcast.toggle())
        m.addSeparator()
        self.to_skip = m.addAction(tr("&Skip song"), self.core.skip)
        self.to_next = m.addAction(tr("&Next (manual and live assist)"), self.core.skip)
        self.to_next.setShortcut("F8")
        self.to_hold = m.addAction(tr("S&top after this one (live assist)"), self.core.hold)
        self.to_hold.setShortcut("F9")
        for x in (self.to_next, self.to_hold):
            x.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)      # also from the presenter screen
            x.setEnabled(False)
        self.to_redo = m.addAction(tr("&Rebuild the schedule"), self.core.replan)

        m = bar.addMenu(tr("&View"))
        self.to_pages = QActionGroup(m)
        for i, (_, text) in enumerate(self.PAGES):
            # triggered sends a bool: without the first argument, it would land in i
            a = m.addAction(tr(text), lambda marked=False, i=i: self._go(i))
            a.setCheckable(True)
            if i < 10:
                a.setShortcut("Ctrl+%d" % ((i + 1) % 10))
            self.to_pages.addAction(a)
        m.addSeparator()
        a = m.addAction(tr("&Presenter screen"), self._open_presenter)
        a.setShortcut("F2")
        a = m.addAction(tr("Open the &web panel in the browser"), self._open_web)
        a.setEnabled(self.web is not None and bool(self.web.url))
        a = m.addAction(tr("&Full screen"), self._screen_complete)
        a.setCheckable(True)
        a.setChecked(self.isFullScreen())
        a.setShortcut("F11")

        m = bar.addMenu(tr("&Language"))
        group = QActionGroup(m)
        for code, name in language.LANGUAGES:
            a = m.addAction(name, lambda marked=False, c=code: self.core.set_language(c))
            a.setCheckable(True)
            a.setChecked(code == language.current())
            group.addAction(a)

        m = bar.addMenu(tr("&Help"))
        m.addAction(tr("Check for &updates…"), self._refresh)
        m.addAction(tr("GIMEL &page on GitHub"),
                    lambda: QDesktopServices.openUrl(QUrl("https://github.com/" + REPOSITORY)))
        m.addSeparator()
        m.addAction(tr("&About %s") % NAME, self._about)
        self.setMenuBar(bar)                # the previous one, if any, is destroyed

    def _header(self) -> QWidget:
        w = QWidget()
        w.setObjectName("header")
        w.setFixedHeight(68)
        f = QHBoxLayout(w)
        f.setContentsMargins(18, 0, 20, 0)
        f.setSpacing(14)
        f.addWidget(Logo(40))
        brand = QLabel(NAME.upper())
        brand.setFont(style.text(15, True, 4.0))
        brand.setStyleSheet("color: %s;" % style.ACCENT)
        f.addWidget(brand)
        self.station = QLabel("")
        self.station.setFont(style.text(12))
        self.station.setObjectName("dim")
        f.addWidget(self.station)
        f.addStretch(1)
        self.lamp = Lamp()
        f.addWidget(self.lamp)
        f.addSpacing(10)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.setContentsMargins(0, 6, 0, 6)
        self.clock = QLabel("--:--:--")
        self.clock.setFont(style.mono(24, True))
        self.clock.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.date = QLabel("")
        self.date.setObjectName("dim")
        self.date.setFont(style.text(8.5))
        self.date.setAlignment(Qt.AlignmentFlag.AlignRight)
        col.addWidget(self.clock)
        col.addWidget(self.date)
        f.addLayout(col)
        return w

    def _sidebar(self) -> QWidget:
        w = QWidget()
        w.setObjectName("sidebar")
        w.setFixedWidth(232)
        col = QVBoxLayout(w)
        col.setContentsMargins(0, 12, 0, 14)
        col.setSpacing(2)
        self.group = QButtonGroup(w)
        self.group.setExclusive(True)
        for i, (_, text) in enumerate(self.PAGES):
            b = button(tr(text), "nav")
            b.setCheckable(True)
            self.group.addButton(b, i)
            col.addWidget(b)
        self.group.idClicked.connect(self._page)
        col.addStretch(1)
        box = QVBoxLayout()
        box.setContentsMargins(14, 0, 14, 0)
        box.setSpacing(6)
        self.b_save = button(tr("Save changes"), "", self.save)
        self.b_save.setMinimumHeight(38)
        self.b_discard = button(tr("Discard"), "small", self.discard)
        box.addWidget(self.b_save)
        box.addWidget(self.b_discard)
        col.addLayout(box)
        self.mark(self._dirty)
        return w

    def _footer(self) -> QWidget:
        w = QWidget()
        w.setObjectName("footer")
        w.setFixedHeight(28)
        f = QHBoxLayout(w)
        f.setContentsMargins(14, 0, 14, 0)
        f.setSpacing(22)
        self.footer_output = QLabel("")
        self.footer_web = QLabel("")
        self.footer_web.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.footer_analysis = QLabel("")
        self.footer_breaks = QLabel("")
        f.addWidget(self.footer_output)
        f.addWidget(self.footer_web)
        f.addStretch(1)
        f.addWidget(self.footer_breaks)
        f.addWidget(self.footer_analysis)
        return w

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._dark and os.name == "nt":
            # dark title bar (here and not in __init__: the native window already exists)
            self._dark = True
            try:
                value = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()), 20, ctypes.byref(value), 4)
            except Exception:
                pass

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._place_floating()

    # ------------------------------------------------------------ pages and configuration

    def _go(self, i: int) -> None:
        """To a page without going through its side button (from the menu, or when building)."""
        self.group.button(i).setChecked(True)
        self._page(i)

    def _page(self, i: int) -> None:
        name = self.PAGES[i][0]
        if name != "broadcast":
            p = self._mounted.get(name)
            if p is None:
                p = self._factories[name](self.ctx)
                self._mounted[name] = p
                gap = self.stack.widget(i)
                self.stack.removeWidget(gap)
                gap.deleteLater()
                self.stack.insertWidget(i, p)
                self._by_load.add(name)
            if name in self._by_load or name == "registro":
                self._by_load.discard(name)
                p.load()
        self.stack.setCurrentIndex(i)
        self.to_pages.actions()[i].setChecked(True)

    def _reload(self) -> None:
        """The forms, linked again to self.cfg: the visible one, now; the rest, when opened."""
        self._by_load = set(self._mounted)
        self._page(self.stack.currentIndex())

    def mark(self, dirty: bool) -> None:
        if dirty == self._dirty and self.b_save.property("category") is not None:
            return
        self._dirty = dirty
        for x in (self.b_save, self.b_discard, self.to_save, self.to_discard):
            x.setEnabled(dirty)
        self.b_save.setProperty("category", "accent" if dirty else "")
        restyle(self.b_save)

    def save(self) -> None:
        focus = QApplication.focusWidget()
        if focus is not None:
            focus.clearFocus()                             # so that the field being typed counts as finished
        try:
            notice = self.core.save_config(self.cfg)
        except Exception as e:
            self.warn(tr("Could not save: %s") % e, True)
            return
        self.cfg = self.core.config()
        self._source = self.core.cfg
        self.mark(False)
        self._reload()
        self.warn(notice or tr("Configuration saved and applied."))

    def discard(self) -> None:
        self.cfg = self.core.config()
        self._source = self.core.cfg
        self.mark(False)
        self._reload()

    def warn(self, text: str, bad: bool = False) -> None:
        self.floating.setText(text)
        self.floating.setStyleSheet(
            "background: %s; border: 1px solid %s; border-radius: 8px; padding: 12px 16px; font-size: 10pt;"
            % ("#7f1d1d" if bad else style.PANEL2, style.RED if bad else style.ACCENT))
        self.floating.setVisible(True)
        self.floating.raise_()
        self._place_floating()
        self._t_floating.start(9000 if bad else 5000)

    def _place_floating(self) -> None:
        if not hasattr(self, "floating") or not self.floating.isVisible():
            return
        c = self.centralWidget()
        self.floating.setFixedWidth(min(520, c.width() - 60))
        self.floating.adjustSize()
        self.floating.move(c.width() - self.floating.width() - 24,
                           c.height() - self.floating.height() - 46)

    # ------------------------------------------------------------ menus

    def _import_file(self) -> None:
        """Another configuration comes in as unsaved changes: review it and save, or discard."""
        path, _ = QFileDialog.getOpenFileName(self, tr("Import configuration"), "",
                                              tr("Configuration (*.json);;All files (*.*)"))
        if not path:
            return
        try:
            new = config_module.import_file(path)
        except Exception as e:
            self.warn(tr("Could not import: %s") % e, True)
            return
        new.language = self.cfg.language
        self.cfg = new
        self.mark(True)
        self._reload()
        self.warn(tr("Configuration imported. Review it and press “Save changes” to apply it."))

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Export configuration"), "gimel-config.json",
                                              tr("Configuration (*.json);;All files (*.*)"))
        if not path:
            return
        try:
            config_module.save(self.cfg, path)
        except OSError as e:
            self.warn(tr("Could not export: %s") % e, True)
            return
        self.warn(tr("Configuration exported to %s") % os.path.normpath(path))

    def _open_data(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.core.data))

    def _prerecord(self) -> None:
        if self._dirty:
            self.warn(tr("Pre-recording uses the saved programming: unsaved changes do not count."))
        d = PrerecordDialog(self.core, self)
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        d.open()

    def _open_presenter(self) -> None:
        if self.presenter is None:
            self.presenter = PresenterScreen(self.windowIcon())
        self.presenter.show()
        self.presenter.raise_()
        self.presenter.activateWindow()

    def _import_log(self) -> None:
        """The day's log of a music or ad scheduler, into one list per hour or per break."""
        from PyQt6.QtWidgets import QComboBox, QDateEdit, QDialogButtonBox, QFormLayout, QLineEdit
        from PyQt6.QtCore import QDate
        from .widgets import PathField
        d = QDialog(self)
        d.setWindowTitle(tr("Import a log"))
        d.setMinimumWidth(640)
        f = QFormLayout(d)
        f.setSpacing(10)
        file = PathField("file")
        kind = QComboBox()
        kind.addItem(tr("Music: one list per hour"), "music")
        kind.addItem(tr("Traffic: one list per break (hour and minute of the block)"), "ads")
        target = PathField("folder")
        audios = PathField("folder")
        date = QDateEdit(QDate.currentDate())
        date.setCalendarPopup(True)
        date.setDisplayFormat("dd/MM/yyyy")
        use_date = QComboBox()
        use_date.addItem(tr("The one in the file (or its name)"), False)
        use_date.addItem(tr("This one:"), True)
        date_row = QWidget()
        ff = QHBoxLayout(date_row)
        ff.setContentsMargins(0, 0, 0, 0)
        ff.addWidget(use_date)
        ff.addWidget(date)
        ff.addStretch(1)
        f.addRow(tr("Exported file"), file)
        f.addRow(tr("It is"), kind)
        f.addRow(tr("Date"), date_row)
        f.addRow(tr("Put the lists in"), target)
        f.addRow(tr("Audio folder"), audios)
        remark = QLabel(tr("Almost any text export works (MusicMaster, Selector, Powergold, the "
                           "traffic system): from each line the time and the audio are taken, as a "
                           "path, a file name or a cart number (the file in the audio folder whose "
                           "name starts with it). Then set “Imported log” as the order of the time "
                           "slot or block, with that folder."))
        remark.setObjectName("help")
        remark.setWordWrap(True)
        f.addRow(remark)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        if not file.value() or not target.value():
            self.warn(tr("The file or the folder to put the lists in is missing."), True)
            return
        try:
            text = self.core.import_log(file.value(), target.value(), kind.currentData(),
                                        date.date().toString("yyyy-MM-dd") if use_date.currentData() else "",
                                        audios.value())
        except Exception as e:
            self.warn(tr("Could not import: %s") % e, True)
            return
        self.warn(tr("Log imported: %s") % text)

    def _open_web(self) -> None:
        QDesktopServices.openUrl(QUrl(self.web.url))

    def _screen_complete(self) -> None:
        self.setWindowState(self.windowState() ^ Qt.WindowState.WindowFullScreen)

    def _about(self) -> None:
        QMessageBox.about(self, tr("About %s") % NAME, "\n".join((
            "%s %s" % (NAME, __version__),
            tr("Radio playout by exact hourly rotations."),
            "",
            "https://github.com/" + REPOSITORY,
            "",
            tr("Data folder: %s") % self.core.data,
            "ffmpeg: %s" % (self.core.ffmpeg or tr("not found")))))

    # ------------------------------------------------------------ updating

    def _in_thread(self, func, on_wait=None):
        """
        Slow things (the network) go in another thread: the window stays alive and the audio does
        not even notice.
        """
        box = {}

        def job():
            try:
                box["good"] = func()
            except Exception as e:
                box["bad"] = e

        worker = threading.Thread(target=job, daemon=True, name="updater")
        worker.start()
        while worker.is_alive():
            if on_wait is not None:
                on_wait()
            QApplication.processEvents()
            time.sleep(0.02)
        if "bad" in box:
            raise box["bad"]
        return box.get("good")

    def _refresh(self) -> None:
        """
        Help > Check for updates: looks on GitHub and, if there is a new version, downloads and
        installs it.
        """
        if self._busy:
            return
        self._busy = True
        try:
            self._find_e_install()
        finally:
            self._busy = False

    def _find_e_install(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            v = self._in_thread(updater.last)
        except updater.Error as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, NAME, str(e))
            return
        QApplication.restoreOverrideCursor()
        if v is None:
            QMessageBox.information(self, NAME, tr("No version has been published yet.\nYou have %s.") % __version__)
            return
        if not updater.is_newer(v):
            QMessageBox.information(self, NAME, tr("You have the latest version (%s).") % __version__)
            return
        has = tr("There is a new version: %s (you have %s).") % (v.version, __version__)
        folder = updater.installed()
        if not folder or not v.installer:
            # a copy that was not installed (or runs from source) cannot be replaced by the
            # installer: show where it is
            r = QMessageBox.question(self, NAME, has + "\n\n" + tr("Open its download page?"))
            if r == QMessageBox.StandardButton.Yes:
                QDesktopServices.openUrl(QUrl(v.page))
            return
        if self._dirty:
            QMessageBox.information(self, NAME, has + "\n\n" + tr(
                "Before updating, save or discard your pending configuration changes."))
            return
        text = has + "\n\n" + tr("Download and install it now? GIMEL will close, Windows will ask "
                                 "for administrator permission and, when it is done, GIMEL will "
                                 "open again.")
        if self.core.playout.on_air:
            text += "\n\n" + tr("You are on air: the broadcast will stop while updating (about a "
                                "minute) and then resume by itself.")
        if QMessageBox.question(self, NAME, text) != QMessageBox.StandardButton.Yes:
            return
        installer = self._download(v)
        if not installer:
            return
        was_airing = self.core.playout.on_air
        try:
            updater.install(installer, folder)
        except updater.Error as e:
            QMessageBox.warning(self, NAME, str(e))
            return
        if was_airing:
            updater.mark_resume(self.core.data)
        self._without_questions = True                        # the installer waits for GIMEL to close
        self.close()

    def _download(self, v) -> str:
        """
        The installer of `v`, with its progress bar. Returns the path, or "" if cancelled or failed.
        """
        bar = QProgressDialog(tr("Downloading GIMEL %s…") % v.version, tr("Cancel"), 0, 1000, self)
        bar.setWindowTitle(NAME)
        bar.setWindowModality(Qt.WindowModality.WindowModal)
        bar.setMinimumDuration(0)
        bar.setAutoClose(False)
        bar.setAutoReset(False)
        bar.setValue(0)
        advance = [0.0]
        cancelled = threading.Event()

        def on_wait():                                 # Qt is only touched from this thread
            bar.setValue(int(advance[0] * 1000))
            if bar.wasCanceled():
                cancelled.set()

        try:
            return self._in_thread(lambda: updater.download(
                v, tempfile.gettempdir(), lambda f: advance.__setitem__(0, f), cancelled.is_set), on_wait)
        except updater.Cancelled:
            return ""
        except updater.Error as e:
            bar.close()
            QMessageBox.warning(self, NAME, str(e))
            return ""
        finally:
            bar.close()

    def whats_new(self) -> None:
        """
        Just updated: what the new version brings, just once. The window does not wait for it to be closed (open,
        not exec): if it has to go back on air when opening, none of this delays it.
        """
        pending_count = news_module.pending_count(self.core.data)
        if not pending_count:
            return
        d = QDialog(self)
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        d.setWindowTitle(tr("What's new in %s") % NAME)
        box = QVBoxLayout(d)
        box.setContentsMargins(22, 20, 22, 18)
        box.setSpacing(14)
        title = QLabel(tr("%s has been updated to version %s") % (NAME, __version__))
        title.setFont(style.text(13, True))
        box.addWidget(title)
        text = QTextBrowser()
        text.setHtml("".join(
            "<p style='color: %s; font-weight: 700;'>%s</p><ul>%s</ul>" % (
                style.ACCENT, tr("Version %s") % version,
                "".join("<li style='margin-bottom: 7px;'>%s</li>" % html.escape(tr(c)) for c in changes))
            for version, changes in pending_count))
        box.addWidget(text, 1)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(button(tr("Close"), "accent", d.accept))
        box.addLayout(footer)
        d.resize(600, 420)
        d.open()

    def _remount(self) -> None:
        """The language has changed (from the menu, from Settings or from the web panel)."""
        self.cfg.language = language.current()     # so that a later Save does not bring the old one back
        qt_language(QApplication.instance())
        self._mount(self.stack.currentIndex())

    # ------------------------------------------------------------ the tick

    def _tic(self) -> None:
        if language.current() != self._language and QApplication.activeModalWidget() is None and not self._busy:
            self._remount()                              # with a question open, once it is closed
        e = self.core.state()
        now = e["clock"]
        self.clock.setText(hms(now))
        d = datetime.fromtimestamp(now)
        date = tr("%(day)s, %(month)s %(n)d") % {"day": tr(DAYS[d.weekday()]), "n": d.day,
                                               "month": tr(MONTHS[d.month - 1])}
        if date != self._date:
            self._date = date
            self.date.setText(date)
        airs = bool(e.get("on_air"))
        self.lamp.set(airs)
        if airs != self._airs:
            self._airs = airs
            self.to_air.setText(tr("S&top broadcasting") if airs else tr("&Go on air"))
            self.to_skip.setEnabled(airs)
            self.to_redo.setEnabled(airs)
        self.to_next.setEnabled(airs and e.get("mode", "auto") != "auto")
        self.to_hold.setEnabled(airs and e.get("mode") == "assist")
        if self.station.text() != e.get("station", ""):
            self.station.setText(e.get("station", ""))
        current = self.stack.currentWidget()
        if current is self.p_broadcast:
            self.p_broadcast.refresh(e)
        elif current in (self._mounted.get("cue"), self._mounted.get("aux_lists"),
                         self._mounted.get("recordings"), self._mounted.get("settings"),
                         self._mounted.get("network")):
            current.refresh(e)
        if self.presenter is not None:
            self.presenter.refresh(e)
        streams = e.get("icecast") or []
        if current is self._mounted.get("icecast"):
            current.header.setText(icecast_text(streams, True) if streams
                                   else tr("The streams connect when you go on air."))
        output = "  ·  ".join(tr(x) for x in e.get("output", []) if x).replace("Windows ", "")
        if streams:
            output += "      Icecast → " + icecast_text(streams)
        self.footer_output.setText(tr("Output: ") + output)
        web = self.web
        self.footer_web.setText(tr("Web panel: %s") % web.url if web is not None and web.url else "")
        n = e.get("analyzing", 0)
        self.footer_analysis.setText(tr("Analysing the library: %d left") % n if n else "")
        breaks = e.get("breaks", 0)
        self.footer_breaks.setText(tr("Audio dropouts: %d") % breaks if breaks else "")
        if self.core.cfg is not self._source and not self._dirty:
            self.discard()                              # it was changed from the web panel

    def closeEvent(self, ev):
        if self._without_questions:
            self._clock_ui.stop()
            ev.accept()
            return
        if self.core.playout.on_air:
            r = QMessageBox.question(self, NAME, tr("You are on air.\nQuit and stop the broadcast?"))
            if r != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
        if self._dirty:
            r = QMessageBox.question(
                self, NAME, tr("There are unsaved configuration changes.\nSave them before quitting?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
            if r == QMessageBox.StandardButton.Cancel:
                ev.ignore()
                return
            if r == QMessageBox.StandardButton.Yes:
                self.save()
        self._clock_ui.stop()
        if self.presenter is not None:
            self.presenter.close()
        ev.accept()


def palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window, QColor(style.BACKGROUND))
    p.setColor(QPalette.ColorRole.WindowText, QColor(style.TEXT))
    p.setColor(QPalette.ColorRole.Base, QColor("#0d1014"))
    p.setColor(QPalette.ColorRole.AlternateBase, QColor(style.PANEL))
    p.setColor(QPalette.ColorRole.Text, QColor(style.TEXT))
    p.setColor(QPalette.ColorRole.Button, QColor(style.PANEL2))
    p.setColor(QPalette.ColorRole.ButtonText, QColor(style.TEXT))
    p.setColor(QPalette.ColorRole.ToolTipBase, QColor(style.PANEL2))
    p.setColor(QPalette.ColorRole.ToolTipText, QColor(style.TEXT))
    p.setColor(QPalette.ColorRole.Highlight, QColor("#3b82f6"))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor(style.DIM))
    return p


_translator_qt = None


def qt_language(app: QApplication) -> None:
    """What Qt itself writes (the Yes / No of questions, the field menus) and its numbers."""
    global _translator_qt
    if _translator_qt is not None:
        app.removeTranslator(_translator_qt)
    code = language.current()
    QLocale.setDefault(QLocale(code))
    t = QTranslator(app)
    if t.load("qtbase_" + code, QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(t)
        _translator_qt = t
    else:
        _translator_qt = None


def create_app(data: str, who: str = "gimel.playout") -> QApplication:
    if os.name == "nt":
        try:                                              # its own icon in the taskbar
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(who)
        except Exception:
            pass
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(NAME)
    app.setDesktopFileName(who.replace(".", "-"))         # on Linux: its icon, and its place in the menu
    app.setStyle("Fusion")
    app.setPalette(palette())
    app.setFont(style.text(10))
    app.setStyleSheet(style.sheet_css(os.path.join(data, "ui")))
    app.setWindowIcon(icon())
    qt_language(app)
    return app


def launch(core, web=None, go_live: bool = False) -> int:
    """
    Open the window. If it has to start on air, that happens with the window already built: building it keeps the
    interpreter busy for a couple of seconds and the audio thread would miss its turn right at the start.
    """
    app = create_app(core.data)
    main_window = MainWindow(core, web)
    main_window.show()
    if go_live:
        QTimer.singleShot(700, main_window.p_broadcast.go_live)
    QTimer.singleShot(1500, main_window.whats_new)            # after going on air: going back on air comes first
    return app.exec()
