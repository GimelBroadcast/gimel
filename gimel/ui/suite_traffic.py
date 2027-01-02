# -*- coding: utf-8 -*-
"""The window of GIMEL Traffic."""

import csv
import os
import threading
from datetime import date, datetime, timedelta

from PyQt6.QtCore import QDate, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QDateEdit, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from .. import schema_suite as S
from .. import language, paths
from ..broadcast_log import BroadcastLog
from ..certificate import certificate_html
from ..language import N_, tr
from ..library import Library
from ..traffic import ORDER, Campaign, Traffic
from . import style
from .pages import Card, button
from .suite import FormsPage, SuiteWindow, fill, list_page, run, table
from .widgets import mmss


def day_field(d: date) -> QDateEdit:
    w = QDateEdit(QDate(d.year, d.month, d.day))
    w.setCalendarPopup(True)
    w.setDisplayFormat("dd/MM/yyyy")
    return w


class _Work:
    """Something that takes a while, in another thread, with its result back in the window's."""

    def __init__(self, parent):
        self._res = []
        self._then = None
        self._clock = QTimer(parent)
        self._clock.timeout.connect(self._look)
        self.busy = False

    def go(self, f, then) -> None:
        if self.busy:
            return
        self.busy, self._then = True, then

        def run_():
            try:
                self._res.append((f(), None))
            except Exception as e:
                self._res.append((None, e))
        threading.Thread(target=run_, daemon=True).start()
        self._clock.start(80)

    def _look(self) -> None:
        if self._res:
            self._clock.stop()
            self.busy = False
            self._then(*self._res.pop())


class DayPage(QWidget):
    """What plays in each break of a day, and what is left out."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)
        c = Card(N_("Breaks of the day"))
        row = QHBoxLayout()
        self.day = day_field(date.today())
        self.day.dateChanged.connect(self.shown)
        row.addWidget(button("◀", "small", lambda: self.day.setDate(self.day.date().addDays(-1))))
        row.addWidget(self.day)
        row.addWidget(button("▶", "small", lambda: self.day.setDate(self.day.date().addDays(1))))
        self.sum = QLabel("")
        self.sum.setObjectName("dim")
        row.addSpacing(12)
        row.addWidget(self.sum, 1)
        self.b_write = button(tr("Send to the Playout"), "accent", self._write)
        row.addWidget(self.b_write)
        c.box.addLayout(row)
        self.table = table((N_("Time"), N_("Block"), N_("Filled"), N_("Spots")), (80, 170, 130), 3)
        c.box.addWidget(self.table)
        self.empty = QLabel(tr("The Playout has no blocks for Traffic that day. In GIMEL Playout, on the Ads / break page, choose "
                               "“GIMEL Traffic” as the spot order of each block."))
        self.empty.setObjectName("dim")
        self.empty.setWordWrap(True)
        c.box.addWidget(self.empty)
        root.addWidget(c, 3)
        d = Card(N_("What does not fit"))
        self.out = table((N_("Campaign"), N_("Plays left out"), N_("Why")), (260, 130), 2)
        d.box.addWidget(self.out)
        root.addWidget(d, 1)
        self._work = _Work(self)
        self._again = False

    def load(self) -> None:
        pass

    def shown(self, *_) -> None:
        if self._work.busy:
            self._again = True
            return
        q = self.day.date()
        d = date(q.year(), q.month(), q.day())
        self.sum.setText(tr("Working it out…"))
        t = self.ctx.program
        self._work.go(lambda: t.plan(d), self._show)

    def _show(self, r, error) -> None:
        if self._again:
            self._again = False
            self.shown()
            return
        if error is not None:
            self.sum.setText(str(error))
            return
        breaks, out = r
        self.empty.setVisible(not breaks)
        self.table.setVisible(bool(breaks))
        fill(self.table, [[datetime.fromtimestamp(b.t).strftime("%H:%M:%S"), b.name, "%s / %s" % (mmss(b.used), mmss(b.length)),
                           "   ·   ".join(x[0].name for x in b.items)] for b in breaks],
             lambda i, j: style.DIM if not breaks[i].items else ("#fbbf24" if j == 2 and breaks[i].used < breaks[i].length - 5 else None))
        fill(self.out, [[c.name, str(n), why] for c, n, why in out])
        n = sum(len(b.items) for b in breaks)
        total = sum(b.length for b in breaks)
        self.sum.setText(tr("%d plays in %d breaks, %d %% full") % (n, len(breaks), 100 * sum(b.used for b in breaks) / total)
                         if breaks else "")

    def _write(self) -> None:
        if self.ctx._v._dirty:
            self.ctx._v.save()
        t = self.ctx.program
        self._work.go(t.write, lambda r, e: self.ctx.warn(
            str(e) if e else tr("The next 7 days are ready. The Playout does this by itself every day, and when something changes."),
            e is not None))


class ReportPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        c = Card(N_("What was due and what was aired"))
        row = QHBoxLayout()
        today = date.today()
        self.begin, self.until = day_field(today.replace(day=1)), day_field(today)
        self.who = QLineEdit()
        self.who.setPlaceholderText(tr("advertiser or campaign (optional)"))
        for w in (QLabel(tr("From")), self.begin, QLabel(tr("To")), self.until, self.who):
            row.addWidget(w)
        row.addWidget(button(tr("See"), "accent", self._see))
        row.addWidget(button(tr("Save as CSV…"), "small", self._csv))
        row.addWidget(button(tr("Proof of play…"), "small", self._certificate))
        c.box.addLayout(row)
        self.table = table((N_("Campaign"), N_("Advertiser"), N_("Due"), N_("Aired"), N_("Cut"), N_("Missing"), N_("Time on air")),
                           (230, 200, 80, 80, 80, 80), 6)
        c.box.addWidget(self.table)
        root.addWidget(c)
        self._work = _Work(self)
        self._rows = []

    def load(self) -> None:
        pass

    def _dates(self) -> tuple:
        a, b = (date(q.year(), q.month(), q.day()) for q in (self.begin.date(), self.until.date()))
        return min(a, b), max(a, b)

    def _log(self) -> BroadcastLog:
        return BroadcastLog(os.path.join(self.ctx.program.data, "registro"))

    def _see(self) -> None:
        a, b = self._dates()
        t, log = self.ctx.program, self._log()
        self._work.go(lambda: t.report(log, a, b), self._show)

    def _show(self, rows, error) -> None:
        if error is not None:
            self.ctx.warn(str(error), True)
            return
        who = self.who.text().strip().lower()
        self._rows = [[r["campaign"], r["advertiser"], str(r["due"]), str(r["aired"]), str(r["cut"]),
                       str(max(0, r["due"] - r["aired"])), mmss(r["seconds"])] for r in rows
                      if who in (r["campaign"] + " " + r["advertiser"]).lower()]
        fill(self.table, self._rows, lambda i, j: style.RED if j == 5 and self._rows[i][5] != "0" else None)

    def _csv(self) -> None:
        if not self._rows:
            self._see()
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Save as CSV…"), "traffic.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                    w = csv.writer(fh, delimiter=";")
                    w.writerow([self.table.horizontalHeaderItem(i).text() for i in range(7)])
                    w.writerows(self._rows)
            except OSError as e:
                self.ctx.warn(tr("Could not save: %s") % e, True)

    def _certificate(self) -> None:
        a, b = self._dates()
        path, _ = QFileDialog.getSaveFileName(self, tr("Save the proof of play"), "certificate %s %s.html" % (a, b),
                                              tr("Web page (*.html)"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(certificate_html(self._log(), a, b, self.who.text(), self.ctx.program.playout_config().station))
        except OSError as e:
            self.ctx.warn(tr("Could not save: %s") % e, True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def _dates(c: Campaign) -> str:
    def short(s):
        return "/".join(reversed(s.split("-")[1:])) if s else "…"
    return ("%s – %s" % (short(c.first), short(c.last)) if c.first or c.last else "") + "  %d/%s" % (c.plays, tr("day"))


class TrafficWindow(SuiteWindow):
    NAME = "GIMEL Traffic"
    PERIOD = 1000
    LAMP = False
    PAGES = (("day", N_("Day by day"), DayPage),
             ("campaigns", N_("Campaigns"), list_page(N_("Campaigns"), S.CAMPAIGN, lambda c: c.campaigns, Campaign, _dates)),
             ("report", N_("Report"), ReportPage),
             ("settings", N_("Settings"), lambda c: FormsPage(c, [(N_("Program"), S.CONTROL_GENERAL, lambda: c.cfg)])))

    def state(self) -> dict:
        today = date.today()
        on = sum(1 for c in self.program.cfg.campaigns if c.on(today))
        soon = sum(1 for c in self.program.cfg.campaigns if c.active and c.last and
                   today.isoformat() <= c.last <= (today + timedelta(days=7)).isoformat())
        return {"station": tr("%d campaigns on today") % on + ("  ·  " + tr("%d end this week") % soon if soon else ""),
                "on_air": any(b.order == ORDER for b in self._blocks())}

    def _blocks(self) -> list:
        # the Playout's configuration, read again only when it changes
        path = os.path.join(self.program.data, "config.json")
        try:
            t = os.path.getmtime(path)
        except OSError:
            return []
        if getattr(self, "_seen", None) != t:
            self._seen, self._ads = t, self.program.playout_config().ads
        return self._ads


def launch(data: str) -> int:
    folder = os.path.join(data, "traffic")
    os.makedirs(folder, exist_ok=True)
    lib = Library(folder, paths.find_ffmpeg())
    t = Traffic(data, lib)
    language.set(t.cfg.language)
    t.close = lib.close
    return run(TrafficWindow, t, "traffic")
