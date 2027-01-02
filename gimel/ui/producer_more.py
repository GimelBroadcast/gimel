# -*- coding: utf-8 -*-
"""Dialogs of GIMEL Producer: programs on other computers, and the breaks (CUE) a program carries."""

import os
import socket
from datetime import datetime

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                             QTableWidgetItem, QVBoxLayout)

from ..exchange import Remote, Share, Sharing
from ..language import N_, tr
from .pages import button
from .suite import fill, table
from .widgets import PathField, Switch, mmss


def clock(t: float) -> str:
    return "%d:%02d:%04.1f" % (int(t) // 3600, int(t) // 60 % 60, t % 60)


class Others(QDialog):
    """The programs of another computer: bring one, or send the one that is open."""

    def __init__(self, v):
        super().__init__(v)
        self.v = v
        self.path = ""                          # the program that was brought
        self._remote = None
        self.setWindowTitle(tr("Programs on another computer"))
        self.resize(820, 480)
        col = QVBoxLayout(self)
        n = QLabel(tr("That computer has to let you in: in GIMEL Playout, Settings > Programs from other computers; in GIMEL "
                      "Producer, Other computers > Let others in."))
        n.setObjectName("help")
        n.setWordWrap(True)
        col.addWidget(n)
        row = QHBoxLayout()
        self.address = QLineEdit(v.aj.get("remote", ""))
        self.address.setPlaceholderText(tr("Name or IP address"))
        self.key = QLineEdit(v.aj.get("remote_key", ""))
        self.key.setPlaceholderText(tr("Password"))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        row.addWidget(self.address, 2)
        row.addWidget(self.key, 1)
        row.addWidget(button(tr("Connect"), "accent", self.look))
        col.addLayout(row)
        self.list = table((N_("Program"), N_("Station"), N_("Length"), N_("Recorded"), N_("Size"), N_("Modified")),
                          (270, 130, 80, 90, 80), 5)
        self.list.doubleClicked.connect(self.bring)
        col.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.b_get = button(tr("Bring it and open it"), "green", self.bring)
        self.b_put = button(tr("Send the open program there"), "", self.send)
        row.addWidget(self.b_get)
        row.addWidget(self.b_put)
        row.addStretch(1)
        row.addWidget(button(tr("Close"), "", self.reject))
        col.addLayout(row)
        self._rows = []
        self._enable()

    def _enable(self) -> None:
        on = self._remote is not None and self._remote.conn.open
        self.b_get.setEnabled(on and bool(self._rows))
        self.b_put.setEnabled(on and self.v.prog is not None)

    def look(self) -> None:
        a, k = self.address.text().strip(), self.key.text()
        self.v.aj["remote"], self.v.aj["remote_key"] = a, k
        self.v._save_settings()
        if self._remote is not None:
            self._remote.close()
            self._remote = None

        def go(pr, c):
            r = Remote(a, k, socket.gethostname())
            return r, r.programs()
        x = self.v._in_thread(tr("Connecting…"), go)
        if x is not None:
            self._remote, self._rows = x
            self._paint()
        self._enable()

    def _paint(self) -> None:
        fill(self.list, [[r["name"], r["station"], mmss(r["dur"]), "%d / %d" % (r["recorded"], r["moments"]),
                          "%.0f MB" % (r["size"] / 1048576), datetime.fromtimestamp(r["t"]).strftime("%d/%m/%Y %H:%M")]
                         for r in self._rows])
        if self._rows and self.list.currentRow() < 0:
            self.list.selectRow(0)

    def bring(self, *_) -> None:
        i = self.list.currentRow()
        if self._remote is None or not 0 <= i < len(self._rows) or not self.v._follow():
            return
        name = self._rows[i]["name"]
        folder = self.v.aj.get("programs") or os.path.join(os.path.expanduser("~"), "GIMEL Producer")
        r = self._remote
        p = self.v._in_thread(tr("Bringing %s…") % name, lambda pr, c: r.get(name, folder, pr, c))
        if p:
            self.path = p
            self.accept()
        self._enable()

    def send(self) -> None:
        v = self.v
        if self._remote is None or v.prog is None or ((v.prog.dirty or not v.prog.path) and not v.save()):
            return
        r, path = self._remote, v.prog.path
        name = v._in_thread(tr("Sending %s…") % os.path.basename(path), lambda pr, c: r.put(path, pr, c))
        if name:
            QMessageBox.information(self, self.windowTitle(), tr("%s has been sent. The one there was is kept next to it, as .previous.gpa.")
                                    % name)
            self._rows = v._in_thread(tr("Connecting…"), lambda pr, c: r.programs()) or self._rows
            self._paint()
        self._enable()

    def done(self, r) -> None:
        if self._remote is not None:
            self._remote.close()
        super().done(r)


class LetIn(QDialog):
    """This Producer's folder, open to other Producers."""

    def __init__(self, v):
        super().__init__(v)
        self.setWindowTitle(tr("Let others in"))
        self.resize(560, 10)
        f = QFormLayout(self)
        s = Sharing(**v.aj.get("share", {}))
        n = QLabel(tr("From another computer, GIMEL Producer will see the programs in this folder and will be able to bring them and "
                      "send them back, for as long as this window is open. This computer is called %s.") % socket.gethostname())
        n.setObjectName("help")
        n.setWordWrap(True)
        f.addRow(n)
        on, folder, key = Switch(), PathField("folder"), QLineEdit(s.key)
        on.setChecked(s.active)
        folder.set(s.folder)
        key.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow(tr("Let them in"), on)
        f.addRow(tr("Folder of the programs"), folder)
        f.addRow(tr("Password"), key)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)

        def accept():
            v.aj["share"] = {"active": on.isChecked(), "folder": folder.edit.text().strip(), "key": key.text()}
            v._save_settings()
            error = start_sharing(v)
            if error:
                QMessageBox.warning(self, self.windowTitle(), error)
                return
            self.accept()
        bb.accepted.connect(accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


def start_sharing(v) -> str:
    if v.share is None:
        v.share = Share(lambda: "%s (GIMEL Producer)" % socket.gethostname())
    v.share.configure(Sharing(**v.aj.get("share", {})))
    return v.share.error


class Breaks(QDialog):
    """The breaks of the program: when it is broadcast, a break CUE goes out at each one, and the rejoin one at its end."""

    def __init__(self, v):
        super().__init__(v)
        self.v = v
        self.cues = [dict(q) for q in v.prog.d.get("cues", [])]
        self.setWindowTitle(tr("Breaks (CUE) of the program"))
        self.resize(640, 420)
        col = QVBoxLayout(self)
        n = QLabel(tr("When GIMEL Playout broadcasts this program, it sends the break CUE at each of these points and the endbreak one "
                      "when its length is over. The audio of the program is not changed."))
        n.setObjectName("help")
        n.setWordWrap(True)
        col.addWidget(n)
        self.list = table((N_("Starts at"), N_("Length"), N_("Name")), (130, 110), 2)
        self.list.setEditTriggers(self.list.EditTrigger.DoubleClicked)
        col.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Length")))
        self.dur = QDoubleSpinBox()
        self.dur.setRange(1, 7200)
        self.dur.setDecimals(1)
        self.dur.setValue(60)
        self.dur.setSuffix(" s")
        row.addWidget(self.dur)
        row.addWidget(button("+ " + tr("Add at %s") % clock(v._free), "small", self._add))
        row.addWidget(button(tr("Remove"), "small", self._remove))
        row.addWidget(button(tr("Listen from it"), "small", self._hear))
        row.addStretch(1)
        col.addLayout(row)
        h = QLabel(tr("Double click to change a value. Times are hours:minutes:seconds."))
        h.setObjectName("help")
        col.addWidget(h)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        col.addWidget(bb)
        self._paint()

    def _paint(self) -> None:
        self.cues.sort(key=lambda q: q["t"])
        self.list.setRowCount(0)
        for q in self.cues:
            i = self.list.rowCount()
            self.list.insertRow(i)
            for j, x in enumerate((clock(q["t"]), "%g" % q["dur"], q.get("name", ""))):
                it = QTableWidgetItem(x)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable)
                self.list.setItem(i, j, it)

    def _read(self) -> bool:
        res = []
        for i in range(self.list.rowCount()):
            a, b, c = (self.list.item(i, j).text().strip() for j in range(3))
            try:
                t = 0.0
                for x in a.replace(",", ".").split(":"):
                    t = t * 60 + float(x)
                d = float(b.replace(",", "."))
                if d <= 0 or not 0 <= t < self.v.prog.dur:
                    raise ValueError
            except ValueError:
                self.list.selectRow(i)
                QMessageBox.warning(self, self.windowTitle(), tr("That time or length is not valid."))
                return False
            res.append({"t": round(t, 3), "dur": round(d, 3), "name": c})
        self.cues = res
        return True

    def _add(self) -> None:
        if self._read():
            self.cues.append({"t": round(self.v._free, 3), "dur": self.dur.value(), "name": tr("Break")})
            self._paint()

    def _remove(self) -> None:
        i = self.list.currentRow()
        if i >= 0 and self._read():
            del self.cues[i]
            self._paint()

    def _hear(self) -> None:
        i = self.list.currentRow()
        if i >= 0 and self._read():
            self.v._hear_start(max(0.0, self.cues[i]["t"] - 3.0))

    def _ok(self) -> None:
        if not self._read():
            return
        self.cues.sort(key=lambda q: q["t"])
        if self.cues != self.v.prog.d.get("cues", []):
            self.v.prog.d["cues"] = self.cues
            self.v.prog.dirty = True
        self.accept()
