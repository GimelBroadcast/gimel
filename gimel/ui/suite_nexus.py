# -*- coding: utf-8 -*-
"""The windows of GIMEL Nexus and GIMEL CUE Server: the two ends of a network."""

import time
from datetime import datetime

from PyQt6.QtWidgets import QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import config as config_module
from .. import schema_suite as S
from ..language import N_, tr
from ..schema import SCHEMA
from . import style
from .form import StationsField
from .pages import Card, button, icecast_text, restyle
from .suite import FormsPage, Lights, SuiteWindow, fill, list_page, run, table
from .widgets import ElidedLabel, VuMeter, hms, mmss

WHERE = {"network": (N_("NETWORK"), style.GREEN), "ads": (N_("LOCAL ADS"), style.RED),
         "local": (N_("LOCAL PROGRAMMING"), "#0ea5e9"), "fallback": (N_("FALLBACK: NO NETWORK"), "#fbbf24")}


class NexusAir(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(14)

        a = Card(N_("Now on air"))
        self.where = QLabel("—")
        self.where.setFont(style.text(26, True))
        a.box.addWidget(self.where)
        self.what = ElidedLabel(style.text(13), style.DIM)
        a.box.addWidget(self.what)
        self.count = QLabel("")
        self.count.setFont(style.mono(30, True))
        a.box.addWidget(self.count)
        self.vu = VuMeter()
        a.box.addWidget(self.vu)
        row = QGridLayout()
        self.b_air = button(tr("Start"), "green", self._air)
        self.b_ads = button(tr("Break: ads"), "", lambda: self._away("ads"))
        self.b_local = button(tr("Break: local"), "", lambda: self._away("local"))
        self.b_back = button(tr("Back to the network"), "accent", lambda: ctx.program.back_now())
        for i, b in enumerate((self.b_back, self.b_air, self.b_ads, self.b_local)):
            row.addWidget(b, i // 2, i % 2)
        a.box.addLayout(row)
        a.box.addStretch(1)
        top.addWidget(a, 3)

        b = Card(N_("Connections"))
        self.lights = Lights((("server", N_("CUE Server")), ("network", N_("Audio of the network")),
                              ("direct", N_("Direct link")), ("spots", N_("Local spots")), ("output", N_("Output")),
                              ("icecast", "Icecast")))
        b.box.addWidget(self.lights)
        b.box.addStretch(1)
        b.setMinimumWidth(400)
        top.addWidget(b, 2)
        root.addLayout(top)

        c = Card(N_("Today"))
        self.log = table((N_("Time"), N_("Type"), N_("Title"), N_("Note")), (90, 150, 320), 3)
        c.box.addWidget(self.log)
        root.addWidget(c, 1)
        self.notice = QLabel("")
        self.notice.setObjectName("notice")
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)
        self._on = None

    def _air(self) -> None:
        p = self.ctx.program
        if p.on_air:
            p.stop()
            return
        ok, text = p.start()
        if text:
            self.ctx.warn(text, not ok)

    def _away(self, what: str) -> None:
        self.ctx.program.away_now(what)

    def refresh(self, e: dict) -> None:
        on = e["on_air"]
        if on != self._on:
            self._on = on
            self.b_air.setText(tr("Stop") if on else tr("Start"))
            self.b_air.setProperty("category", "red" if on else "green")
            restyle(self.b_air)
        away = e["where"] in ("ads", "local")
        self.b_ads.setEnabled(on and not away)
        self.b_local.setEnabled(on and not away)
        self.b_back.setEnabled(on and away)
        text, color = WHERE[e["where"]] if on else (N_("STOPPED"), style.DIM)
        if on and e["where"] == "network" and not e["network"]:
            text, color = N_("NO NETWORK"), style.RED
        self.where.setText(tr(text))
        self.where.setStyleSheet("color: %s;" % color)
        b = e["break"] or {}
        self.what.set(" · ".join(x for x in (b.get("name", ""), e["playing"]) if x) if away else "")
        end = b.get("end")
        self.count.setText("-" + mmss(max(0.0, end - time.time())) if away and end else "")
        self.vu.set(e["vu"][0], e["vu"][1], False)
        c = self.ctx.program.cfg
        needs = bool(c.server.strip())
        self.lights.set("server", (e["server"] if on else None) if needs else None,
                        tr("connected") if e["server"] else (e["server_error"] or tr("not connected")) if needs else tr("not set up"))
        self.lights.set("network", e["network"] if on else None,
                        tr("arriving, %.1f s in hand") % e["level"] if e["network"] else tr("nothing arrives"))
        if c.local and c.local_source == "playout":
            self.lights.set("direct", e["direct"] or ("warn" if on else None),
                            tr("the Playout is ready") if e["direct"] else tr("the Playout is not connected"))
        else:
            self.lights.set("direct", None, tr("not used"))
        self.lights.set("spots", (e["ready"] > 0 or "warn") if c.ads else None,
                        e["spots_error"] or (tr("%d s ready to play") % e["ready"] if c.ads else tr("not used")))
        self.lights.set("output", on or None, "  ·  ".join(tr(x) for x in e["output"] if x).replace("Windows ", ""))
        ice = e["icecast"]
        self.lights.set("icecast", (all(x["state"] == "on_air" for x in ice) if ice else None),
                        icecast_text(ice) if ice else tr("not used"))
        rows = list(self.ctx.program.broadcast_log.last)[-200:][::-1]
        fill(self.log, [[hms(r["t"]), tr(config_kind(r["kind"])), tr(r["title"]), r["remark"]] for r in rows])
        last = [n for n in e["notices"] if time.time() - n["t"] < 120][-3:]
        self.notice.setText("\n".join([e["error"]] * bool(e["error"]) + ["%s  %s" % (hms(n["t"]), n["text"]) for n in last]))


def config_kind(kind: str) -> str:
    from ..broadcast_log import NAMES
    return NAMES.get(kind, kind)


class NexusWindow(SuiteWindow):
    NAME = "GIMEL Nexus"
    PAGES = (("air", N_("On air"), NexusAir),
             ("network", N_("Network"), lambda c: FormsPage(c, [(N_("Network"), S.NEXUS_FEED, lambda: c.cfg)])),
             ("breaks", N_("Breaks"), lambda c: FormsPage(c, [(N_("Breaks"), S.NEXUS_BREAKS, lambda: c.cfg)])),
             ("icecast", N_("Icecast"), list_page(N_("Icecast servers"), SCHEMA["icecast"], lambda c: c.icecast,
                                                  config_module.Icecast, lambda x: "%s %dk" % (x.format, x.bitrate))),
             ("settings", N_("Settings"), lambda c: FormsPage(c, [(N_("Audio output"), S.NEXUS_OUTPUT, lambda: c.cfg.output),
                                                                   (N_("Program"), S.NEXUS_GENERAL, lambda: c.cfg)])))

    def question(self) -> str:
        return tr("You are on air.\nQuit and stop the broadcast?") if self.program.on_air else ""


# ================================================================ CUE Server

class ServerPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(14)
        a = Card(N_("Connections"))
        self.lights = Lights((("server", N_("Server")), ("playout", N_("GIMEL Playout of the network")),
                              ("audio", N_("Audio")), ("break", N_("Break under way"))))
        a.box.addWidget(self.lights)
        a.box.addStretch(1)
        top.addWidget(a, 1)

        b = Card(N_("CUE by hand"))
        row = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.addItem(tr("Ads"), "ads")
        self.kind.addItem(tr("Local programming"), "local")
        self.seconds = QDoubleSpinBox()
        self.seconds.setRange(1, 86400)
        self.seconds.setDecimals(0)
        self.seconds.setValue(60)
        self.seconds.setSuffix(" s")
        self.codes = StationsField(lambda: [s.conn.peer.get("name", "") for s in ctx.program.stations])
        row.addWidget(self.kind, 1)
        row.addWidget(self.seconds)
        b.box.addLayout(row)
        b.box.addWidget(self.codes)
        self.kind.currentIndexChanged.connect(lambda: self.codes.setEnabled(self.kind.currentData() == "local"))
        self.codes.setEnabled(False)                # an ad CUE is for everyone
        row = QHBoxLayout()
        self.b_break = button(tr("Send break"), "red", self._break)
        self.b_back = button(tr("Send endbreak"), "green", lambda: ctx.program.by_hand("endbreak"))
        row.addWidget(self.b_break)
        row.addWidget(self.b_back)
        row.addStretch(1)
        b.box.addLayout(row)
        n = QLabel(tr("The stations cut on the next sample they receive."))
        n.setObjectName("help")
        b.box.addWidget(n)
        b.box.addStretch(1)
        top.addWidget(b, 1)
        root.addLayout(top)

        c = Card(N_("Local stations"))
        self.stations = table((N_("Station"), N_("Address"), N_("State"), N_("Last cut"), N_("Connected since"), N_("Network"),
                               N_("Lost")), (170, 110, 110, 130, 120, 140), 6)
        c.box.addWidget(self.stations)
        root.addWidget(c, 1)
        d = Card(N_("CUEs sent"))
        self.log = table((N_("Time"), "CUE", N_("Type"), N_("Length"), N_("For"), N_("Block"), N_("From"), N_("Stations")),
                         (80, 80, 140, 70, 120, 140, 130), 7)
        d.box.addWidget(self.log)
        root.addWidget(d, 1)

    def _break(self) -> None:
        self.ctx.program.by_hand("break", self.kind.currentData(), self.seconds.value(), self.codes.value())

    def refresh(self, e: dict) -> None:
        self.lights.set("server", not e["error"], e["error"] or tr("listening on port %d") % self.ctx.program.cfg.port)
        self.lights.set("playout", bool(e["playout"]) or None, e["playout"] or
                        tr("not connected") + ("  (%s)" % e["rejected"] if e["rejected"] else ""))
        self.lights.set("audio", e["audio"] or (False if e["playout"] else None), tr("arriving") if e["audio"] else tr("nothing arrives"))
        a = e["active"]
        self.lights.set("break", "warn" if a else None, "%s  %s" % (tr("Ads") if a["kind"] == "ads" else tr("Local programming"),
                                                                     mmss(max(0.0, a["wall"] + a["duration"] - time.time())))
                        if a else tr("no"))
        rows = []
        for s in e["stations"]:
            did = s["did"]
            rows.append([s["name"], s["address"], tr("broken away") if s["away"] else tr("on the network"),
                         "%s  %s" % (hms(did["wall"]), tr("left") if did["what"] == "away" else tr("came back")) if did else "—",
                         datetime.fromtimestamp(s["since"]).strftime("%d/%m %H:%M:%S"),
                         "%s · %d ms" % (("%s %.0f kbps" % (s["codec"], s["kbps"])) if s["codec"] else tr("CUEs only"), s["rtt"] * 1000),
                         str(s["lost"]) if s["lost"] else ""])
        fill(self.stations, rows, lambda i, j: style.RED if j == 2 and e["stations"][i]["away"] else None)
        fill(self.log, [[hms(x["t"]), x["event"], tr("Ads") if x["kind"] == "ads" else tr("Local programming"),
                         mmss(x["duration"]) if x["duration"] else "—", x["codes"] or ("ALL" if x["kind"] == "local" else ""), x["block"] or "", x["who"], str(x["n"])]
                        for x in e["log"]])


class CueServerWindow(SuiteWindow):
    NAME = "GIMEL CUE Server"
    PERIOD = 400
    LAMP = False
    PAGES = (("server", N_("Network"), ServerPage),
             ("settings", N_("Settings"), lambda c: FormsPage(c, [(N_("Server"), S.CUE_SERVER, lambda: c.cfg)])))

    def state(self) -> dict:
        e = self.program.state()
        return dict(e, on_air=bool(e["playout"] and e["audio"]))

    def question(self) -> str:
        return tr("There are %d stations connected.\nQuit and leave them without the network?") % len(self.program.stations) \
            if self.program.stations else ""


def launch_nexus(data: str) -> int:
    from ..nexus import Nexus
    return run(NexusWindow, Nexus(data), "nexus")


def launch_cue_server(data: str) -> int:
    from .. import language
    from ..cue_server import CueServer
    p = CueServer(data)
    language.set(p.cfg.language)
    p.start()
    return run(CueServerWindow, p, "cue-server")
