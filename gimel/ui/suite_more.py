# -*- coding: utf-8 -*-
"""The windows of GIMEL Link, GIMEL Monitor and GIMEL Control."""

import time
from datetime import datetime

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout, QWidget

from .. import schema_suite as S
from ..language import N_, tr
from . import style
from .pages import Card, button, in_scroll, restyle
from .suite import AlertsPage, FormsPage, SuiteWindow, fill, list_page, run, table
from .suite_nexus import WHERE
from .widgets import ElidedLabel, VuMeter, hms, mmss


def long_time(s: float) -> str:
    s = int(max(0, s))
    if s < 3600:
        return tr("%d min %02d s") % (s // 60, s % 60)
    if s < 86400:
        return tr("%d h %02d min") % (s // 3600, s // 60 % 60)
    return tr("%d days %d h") % (s // 86400, s // 3600 % 24)


# ================================================================ Link

class LinkPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)
        a = Card(N_("Connection"))
        self.state = QLabel("—")
        self.state.setFont(style.text(24, True))
        a.box.addWidget(self.state)
        self.detail = QLabel("")
        self.detail.setObjectName("dim")
        self.detail.setWordWrap(True)
        a.box.addWidget(self.detail)
        row = QHBoxLayout()
        self.b_go = button(tr("Connect"), "green", self._go)
        self.b_mute = button(tr("Mute what is sent"), "", self._mute)
        row.addWidget(self.b_go)
        row.addWidget(self.b_mute)
        row.addStretch(1)
        a.box.addLayout(row)
        root.addWidget(a)
        two = QHBoxLayout()
        two.setSpacing(14)
        for name, title in (("out", N_("What is sent")), ("inp", N_("What arrives"))):
            c = Card(title)
            vu, text = VuMeter(), QLabel("")
            text.setObjectName("help")
            text.setWordWrap(True)
            c.box.addWidget(vu)
            c.box.addWidget(text)
            c.box.addStretch(1)
            setattr(self, "vu_" + name, vu)
            setattr(self, "t_" + name, text)
            two.addWidget(c)
        root.addLayout(two)
        self.notice = QLabel("")
        self.notice.setObjectName("help")
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)
        root.addStretch(1)
        self._on = None

    def _go(self) -> None:
        p = self.ctx.program
        if p.running:
            p.stop()
            return
        ok, text = p.start()
        if text:
            self.ctx.warn(text, not ok)

    def _mute(self) -> None:
        p = self.ctx.program
        p.muted = not p.muted
        self.b_mute.setProperty("category", "red" if p.muted else "")
        self.b_mute.setText(tr("Muted: press to be heard") if p.muted else tr("Mute what is sent"))
        restyle(self.b_mute)

    def refresh(self, e: dict) -> None:
        if e["on_air"] != self._on:
            self._on = e["on_air"]
            self.b_go.setText(tr("Disconnect") if self._on else tr("Connect"))
            self.b_go.setProperty("category", "red" if self._on else "green")
            restyle(self.b_go)
        waiting = self.ctx.program.cfg.role == "wait"
        text, color = (tr("CONNECTED"), style.GREEN) if e["connected"] else \
            (tr("WAITING TO BE CALLED") if waiting else tr("CALLING…"), "#fbbf24") if e["on_air"] else (tr("STOPPED"), style.DIM)
        self.state.setText(text)
        self.state.setStyleSheet("color: %s;" % color)
        self.detail.setText(tr("With %s · %d ms there and back") % (e["peer"], e["rtt"] * 1000) if e["connected"]
                            else e["error"] if e["on_air"] else "")
        self.vu_out.set(e["vu_in"][0], e["vu_in"][1], False)
        self.vu_inp.set(e["vu"][0], e["vu"][1], False)
        self.t_out.setText(e["input_error"] or (tr("Muted") if e["muted"] else ""))
        self.t_inp.setText((tr("Delay: %.2f s") % e["delay"] + ("   ·   " + tr("dropouts: %d") % e["gaps"] if e["gaps"] > 1 else ""))
                           if e["hearing"] else tr("nothing arrives"))
        self.notice.setText("\n".join("%s  %s" % (hms(n["t"]), n["text"]) for n in e["notices"][-5:][::-1]))


class LinkWindow(SuiteWindow):
    NAME = "GIMEL Link"
    PERIOD = 80
    PAGES = (("link", N_("Connection"), LinkPage),
             ("settings", N_("Settings"), lambda c: FormsPage(c, [(N_("Link"), S.LINK, lambda: c.cfg),
                                                                   (N_("Audio output"), S.LINK_OUTPUT, lambda: c.cfg.output)])))

    def question(self) -> str:
        return tr("The link is open.\nQuit and close it?") if self.program.running else ""


# ================================================================ Monitor

STATE_COLOR = {"ok": style.GREEN, "": "#fbbf24", "title": "#fbbf24", "low": "#fbbf24", "clipping": "#fbbf24"}


class MonitorPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)
        self.box = QGridLayout()
        self.box.setSpacing(14)
        root.addLayout(self.box)
        self.empty = QLabel(tr("There are no stations to listen to. Add one on the Stations page."))
        self.empty.setObjectName("dim")
        root.addWidget(self.empty)
        c = Card(N_("What has happened"))
        self.log = table((N_("Day"), N_("Time"), N_("Station"), N_("What"), N_("It lasted"), N_("Detail")),
                         (90, 90, 200, 130, 120), 5)
        c.box.addWidget(self.log)
        root.addWidget(c, 1)
        self._cards = []

    def refresh(self, e: dict) -> None:
        from ..monitor import STATES
        rows = e["targets"]
        names = [r["name"] for r in rows]
        if names != [c[0] for c in self._cards]:
            for x in self._cards:
                x[1].setParent(None)
                x[1].deleteLater()
            self._cards = []
            for i, n in enumerate(names):
                card = Card()
                name, state = QLabel(n), QLabel("")
                name.setFont(style.text(12, True))
                state.setFont(style.text(16, True))
                title, vu = ElidedLabel(style.text(10), style.DIM), VuMeter()
                for w in (name, state, title, vu):
                    card.box.addWidget(w)
                self.box.addWidget(card, i // 3, i % 3)
                self._cards.append((n, card, state, title, vu))
        self.empty.setVisible(not rows)
        for r, (_, _, state, title, vu) in zip(rows, self._cards):
            s = tr(STATES.get(r["state"], r["state"])).upper()
            state.setText("%s  ·  %s" % (s, long_time(time.time() - r["since"])))
            state.setStyleSheet("color: %s;" % STATE_COLOR.get(r["state"], style.RED))
            title.set(r["detail"] if r["state"] in ("down", "") and r["detail"] else r["title"])
            vu.set(r["vu"][0], r["vu"][1], False)
        from ..monitor import STATES as names_
        fill(self.log, [[datetime.fromtimestamp(x["t"]).strftime("%d/%m/%Y"), hms(x["t"]), x["name"],
                         tr(names_.get(x["state"], x["state"])), long_time(x["seconds"]), x["detail"]] for x in e["events"]])


def _target(*_):
    from ..monitor import Target
    return Target()


class MonitorWindow(SuiteWindow):
    NAME = "GIMEL Monitor"
    PERIOD = 250
    LAMP = False
    PAGES = (("now", N_("Right now"), MonitorPage),
             ("targets", N_("Stations"), list_page(N_("Stations"), S.MONITOR_TARGET, lambda c: c.targets, _target,
                                                    lambda x: tr("recording") if x.record else "")),
             ("alerts", N_("Alerts"), lambda c: AlertsPage(c, False)),
             ("settings", N_("Settings"), lambda c: FormsPage(c, [(N_("Program"), S.MONITOR_GENERAL, lambda: c.cfg)])))

    def state(self) -> dict:
        e = self.program.state()
        return dict(e, on_air=bool(e["targets"]) and all(x["state"] == "ok" for x in e["targets"]))

    def question(self) -> str:
        return tr("If you close it, nobody will be listening.\nQuit?") if self.program.listeners else ""


# ================================================================ Control

class MachineCard(Card):
    def __init__(self, page, w):
        super().__init__()
        self.w = w
        self.page = page
        row = QHBoxLayout()
        self.name = QLabel(w.m.name)
        self.name.setFont(style.text(13, True))
        row.addWidget(self.name)
        row.addStretch(1)
        kind = QLabel(dict(S.KINDS).get(w.m.kind, ""))
        kind.setObjectName("help")
        row.addWidget(kind)
        self.box.addLayout(row)
        self.state = QLabel("")
        self.state.setFont(style.text(15, True))
        self.box.addWidget(self.state)
        self.line = ElidedLabel(style.text(12), style.TEXT)
        self.box.addWidget(self.line)
        self.more = QLabel("")
        self.more.setObjectName("dim")
        self.more.setWordWrap(True)
        self.box.addWidget(self.more)
        self.vu = VuMeter()
        self.vu.setVisible(w.m.kind in ("playout", "nexus", "link"))
        self.box.addWidget(self.vu)
        row = QHBoxLayout()
        self.buttons = []
        for text, category, action, ask in {
                "playout": ((N_("Go on air"), "green", "start_up", False), (N_("Skip"), "", "skip", False),
                            (N_("Stop"), "red", "stop", True)),
                "nexus": (("Start", "green", "start", False), ("Break: ads", "", "away", True),
                          ("Back to the network", "", "back", False), ("Stop", "red", "stop", True)),
                "link": (("Connect", "green", "start", False), ("Disconnect", "red", "stop", True)),
                "cue_server": (("Send endbreak", "green", "endbreak", True),)}.get(w.m.kind, ()):
            b = button(tr(text), "small" if category == "" else category,
                       lambda _=False, a=action, t=text, q=ask: self._do(a, t, q))
            self.buttons.append((b, action))
            row.addWidget(b)
        if w.m.kind == "playout":
            row.addWidget(button(tr("Open its panel"), "small", lambda: QDesktopServices.openUrl(QUrl(w.url()))))
        row.addStretch(1)
        self.box.addLayout(row)
        self.box.addStretch(1)

    def _do(self, action: str, text: str, ask: bool) -> None:
        if ask and QMessageBox.question(self, "GIMEL Control", "%s: %s" % (self.w.m.name, tr(text) + "?")) != \
                QMessageBox.StandardButton.Yes:
            return
        import threading

        def go():
            self.page.answers.append((self.w.m.name,) + tuple(self.w.do(action)))
        threading.Thread(target=go, daemon=True).start()

    def refresh(self) -> None:
        w, e = self.w, self.w.state
        kind = w.m.kind
        for b, a in self.buttons:
            b.setEnabled(w.alive)
        if not w.alive:
            self.state.setText(tr("DOES NOT ANSWER") if w.error else tr("CONNECTING…"))
            self.state.setStyleSheet("color: %s;" % (style.RED if w.error else "#fbbf24"))
            self.line.set("")
            self.more.setText(w.error)
            self.vu.set(0.0, 0.0, False)
            return
        on = bool(e.get("on_air"))
        text, color, line, more = (tr("ON AIR"), style.GREEN, "", "") if on else (tr("STOPPED"), style.DIM, "", "")
        if kind == "playout":
            a = e.get("current") or {}
            if on and a:
                line = a.get("title", "") + (" — " + a["artist"] if a.get("artist") else "")
                more = tr("%s left") % mmss(max(0.0, a["t"] + a["dur"] - e.get("clock", 0)))
            sig = e.get("next_item") or {}
            if sig:
                more += ("   ·   " if more else "") + tr("Next: %s") % sig.get("title", "")
            bad = [x["text"] for x in e.get("alerts", [])] + ([e["error"]] if e.get("error") else [])
            if bad:
                color, more = style.RED, "\n".join(bad)
        elif kind == "nexus":
            if on:
                text, color = WHERE.get(e.get("where"), WHERE["network"])
                text = tr(text)
                if e.get("where") == "network" and not e.get("network"):
                    text, color = tr("NO NETWORK"), style.RED
            line = e.get("playing", "")
            more = e.get("error", "") or ("" if e.get("server") else e.get("server_error", ""))
        elif kind == "cue_server":
            text, color = (tr("WORKING"), style.GREEN) if e.get("audio") else (tr("NO PLAYOUT"), "#fbbf24")
            away = sum(1 for s in e.get("stations", []) if s["away"])
            line = tr("%d local stations") % len(e.get("stations", [])) + (", " + tr("%d broken away") % away if away else "")
            more = e.get("error", "")
        elif kind == "link":
            text, color = (tr("CONNECTED"), style.GREEN) if e.get("connected") else \
                (tr("WAITING"), "#fbbf24") if on else (tr("STOPPED"), style.DIM)
            line, more = e.get("peer", ""), e.get("error", "")
        elif kind == "monitor":
            bad = [x for x in e.get("targets", []) if x["state"] not in ("ok", "")]
            text, color = (tr("ALL FINE"), style.GREEN) if not bad else (tr("%d WITH PROBLEMS") % len(bad), style.RED)
            line = ", ".join(x["name"] for x in bad or e.get("targets", []))
        self.state.setText(text)
        self.state.setStyleSheet("color: %s;" % color)
        self.line.set(line)
        self.more.setText(more)
        vu = e.get("vu") or [0.0, 0.0]
        self.vu.set(vu[0], vu[1], bool(e.get("limiting")))


class ControlPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.answers = []
        inside = QWidget()
        self.grid = QGridLayout(inside)
        self.grid.setContentsMargins(18, 16, 18, 16)
        self.grid.setSpacing(14)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.empty = QLabel(tr("There are no machines. Add them on the Machines page."))
        self.empty.setObjectName("dim")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.empty)
        root.addWidget(in_scroll(inside), 1)
        self.cards = []

    def refresh(self, _) -> None:
        ms = self.ctx.program.machines
        if [c.w for c in self.cards] != ms:
            for c in self.cards:
                c.setParent(None)
                c.deleteLater()
            self.cards = [MachineCard(self, w) for w in ms]
            for i, c in enumerate(self.cards):
                self.grid.addWidget(c, i // 2, i % 2)
        self.empty.setVisible(not ms)
        for c in self.cards:
            c.refresh()
        while self.answers:
            name, ok, text = self.answers.pop(0)
            if text or not ok:
                self.ctx.warn("%s: %s" % (name, text or tr("it could not be done")), not ok)


def _machine(*_):
    from ..control import Machine
    return Machine()


class ControlWindow(SuiteWindow):
    NAME = "GIMEL Control"
    PERIOD = 300
    LAMP = False
    PAGES = (("all", N_("All of them"), ControlPage),
             ("machines", N_("Machines"), list_page(N_("Machines"), S.MACHINE, lambda c: c.machines, _machine,
                                                     lambda x: dict(S.KINDS).get(x.kind, "").replace("GIMEL ", ""))),
             ("alerts", N_("Alerts"), lambda c: AlertsPage(c, False)),
             ("settings", N_("Settings"), lambda c: FormsPage(c, [(N_("Program"), S.CONTROL_GENERAL, lambda: c.cfg)])))

    def state(self) -> dict:
        ms = self.program.machines
        return {"station": "", "on_air": bool(ms) and all(m.alive for m in ms)}


def launch_link(data: str) -> int:
    from ..link import Link
    return run(LinkWindow, Link(data), "link")


def launch_monitor(data: str) -> int:
    from ..monitor import Monitor
    return run(MonitorWindow, Monitor(data), "monitor")


def launch_control(data: str) -> int:
    from ..control import Control
    return run(ControlWindow, Control(data), "control")
