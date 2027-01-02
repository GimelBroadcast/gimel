# -*- coding: utf-8 -*-
"""Putting a song in the rundown by hand: a listener asks for it, and here it is found and put in."""

import os
from datetime import datetime

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout

from ..language import N_, tr
from .aux_lists import audio_filter
from .pages import button
from .suite import fill, table
from .widgets import mmss


class Finder(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.ctx = page.ctx
        self._before = ""
        self._found = []
        self.setWindowTitle(tr("Put a song in"))
        self.resize(820, 520)
        col = QVBoxLayout(self)
        self.text = QLineEdit()
        self.text.setPlaceholderText(tr("Title or artist"))
        self.text.setClearButtonEnabled(True)
        self._wait = QTimer(self, singleShot=True, interval=150, timeout=self.look)
        self.text.textEdited.connect(lambda: self._wait.start())
        col.addWidget(self.text)
        self.list = table((N_("Title"), N_("Artist"), N_("Length"), N_("Category"), N_("Last played")), (290, 200, 70, 90, 110), 0)
        self.list.doubleClicked.connect(lambda: self.put(self._main))
        self.list.itemSelectionChanged.connect(self._enable)
        col.addWidget(self.list, 1)
        self.says = QLabel("")
        self.says.setObjectName("help")
        self.says.setWordWrap(True)
        col.addWidget(self.says)
        row = QHBoxLayout()
        self.b_before = button("", "green", lambda: self.put("before"))
        self.b_next = button(tr("Play it next"), "green", lambda: self.put("next"))
        self.b_queue = button(tr("Add it to the queue"), "", lambda: self.put("queue"))
        self.b_queue.setToolTip(tr("After the songs that had already been asked for"))
        for b in (self.b_before, self.b_next, self.b_queue):
            b.setAutoDefault(False)
            row.addWidget(b)
        row.addStretch(1)
        b = button(tr("An audio from the disk…"), "", self._disk)
        b.setAutoDefault(False)
        row.addWidget(b)
        b = button(tr("Close"), "", self.close)
        b.setAutoDefault(False)
        row.addWidget(b)
        col.addLayout(row)
        self.text.returnPressed.connect(lambda: self.put(self._main))

    @property
    def _main(self) -> str:
        return "before" if self._before else "next"

    def ask(self, before: str = "") -> None:
        self._before = before
        self.b_before.setVisible(bool(before))
        if before:
            p = self.ctx.core.bib.known(before)
            self.b_before.setText(tr("Before “%s”") % ((p.title or p.name()) if p else os.path.basename(before))[:40])
        self.says.setText(tr("The rest of the hour is worked out again. If it does not fit before the next signal or block, it plays "
                             "right after it, whole."))
        self.look()
        self.show()
        self.raise_()
        self.activateWindow()
        self.text.setFocus()
        self.text.selectAll()

    def look(self) -> None:
        self._found = self.ctx.core.search(self.text.text())
        fill(self.list, [[x["title"], x["artist"], mmss(x["dur"]) if x["dur"] else "", x["category"],
                          datetime.fromtimestamp(x["last"]).strftime("%d/%m %H:%M") if x["last"] else ""] for x in self._found])
        if self._found:
            self.list.selectRow(0)
        self._enable()

    def _enable(self) -> None:
        for b in (self.b_before, self.b_next, self.b_queue):
            b.setEnabled(0 <= self.list.currentRow() < len(self._found))

    def put(self, where: str) -> None:
        i = self.list.currentRow()
        if 0 <= i < len(self._found):
            self._send(self._found[i]["path"], where, self._found[i]["title"])

    def _disk(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, tr("An audio from the disk…"), "", audio_filter())
        where = self._main
        for f in files if where == "before" else reversed(files):       # in the order they were chosen
            self._send(os.path.normpath(f), where, os.path.basename(f))

    def _send(self, path: str, where: str, title: str) -> None:
        good, message = self.ctx.core.request(path, where, self._before)
        self.says.setText((tr("In the rundown: %s") % title) if good else message)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self._found:
            n = self.list.currentRow() + (1 if ev.key() == Qt.Key.Key_Down else -1)
            self.list.selectRow(max(0, min(len(self._found) - 1, n)))
            return
        super().keyPressEvent(ev)
