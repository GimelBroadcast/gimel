# -*- coding: utf-8 -*-
"""
The Music page: every song of the station with its category, and the clocks. What is changed here applies at once
(it does not go through "Save changes"): it is not configuration but the record of the music (gimel/music.py).
"""

import threading
from datetime import datetime

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressBar, QTableView, QTabWidget,
                             QVBoxLayout, QWidget)

from ..language import N_, tr
from ..music import ANY, key
from . import style
from .form import DateField
from .pages import Card, button
from .widgets import mmss

COLUMNS = (N_("Title"), N_("Artist"), N_("Year"), N_("Category"), N_("Length"), N_("Last played"), N_("Dates"))


class Songs(QAbstractTableModel):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.rows = []                  # [path, title, artist, seconds]

    def rowCount(self, _=QModelIndex()) -> int:
        return len(self.rows)

    def columnCount(self, _=QModelIndex()) -> int:
        return len(COLUMNS)

    def headerData(self, i, way, role=Qt.ItemDataRole.DisplayRole):
        if way == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return tr(COLUMNS[i])
        return None

    def value(self, r: list, j: int):
        d = self.page.music.songs.get(key(r[0]), {})
        if j == 0:
            return d.get("title") or r[1]
        if j == 1:
            return d.get("artist") or r[2]
        if j == 2:
            return int(d.get("year") or 0)
        if j == 3:
            return d.get("category", "")
        if j == 4:
            return r[3]
        if j == 5:
            return self.page.plays.get(key(r[0]), (0.0,))[0]
        return tr("off") if d.get("off") else " – ".join((d.get("from", "") or "…", d.get("until", "") or "…")) \
            if d.get("from") or d.get("until") else ""

    def data(self, ix, role=Qt.ItemDataRole.DisplayRole):
        r, j = self.rows[ix.row()], ix.column()
        if role == Qt.ItemDataRole.UserRole:
            v = self.value(r, j)
            return v.lower() if isinstance(v, str) else v
        if role == Qt.ItemDataRole.DisplayRole:
            v = self.value(r, j)
            if j == 2:
                return str(v) if v else ""
            if j == 3:
                return v or "—"
            if j == 4:
                return mmss(v) if v else "…"
            if j == 5:
                return datetime.fromtimestamp(v).strftime("%d/%m %H:%M") if v else ""
            return v
        if role == Qt.ItemDataRole.ForegroundRole:
            d = self.page.music.songs.get(key(r[0]), {})
            if d.get("off"):
                return QColor("#56606d")
            if j == 3:
                return QColor(self.page.music.color(d.get("category", "")) or style.DIM)
        if role == Qt.ItemDataRole.ToolTipRole:
            return r[0]
        return None


class Filter(QSortFilterProxyModel):
    text, category = "", None

    def filterAcceptsRow(self, i, _) -> bool:
        m = self.sourceModel()
        r = m.rows[i]
        if self.category is not None and m.value(r, 3) != self.category:
            return False
        return not self.text or self.text in ("%s %s %s" % (m.value(r, 0), m.value(r, 1), r[0])).lower()


class MusicPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.music = ctx.core.music
        self.plays = {}
        self._seen = None
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.addTab(self._songs(), tr("Songs"))
        tabs.addTab(self._clocks(), tr("Clocks"))
        root.addWidget(tabs)
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tic)
        self._clock.start(1500)

    # ------------------------------------------------------------ songs

    def _songs(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 12, 0, 0)
        h.setSpacing(14)
        left = Card(N_("Categories"))
        left.setFixedWidth(264)
        self.cats = QListWidget()
        self.cats.currentRowChanged.connect(self._filter)
        left.box.addWidget(self.cats, 1)
        row = QHBoxLayout()
        row.addWidget(button("+ " + tr("New"), "small", self._new_category))
        row.addWidget(button(tr("Rename"), "small", self._rename_category))
        row.addWidget(button("✕", "small", self._remove_category))
        left.box.addLayout(row)
        h.addWidget(left)

        right = Card(N_("Songs"))
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search by title, artist or folder"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.search, 1)
        self.b_decades = button(tr("Propose decades from the tags"), "small", self._decades)
        row.addWidget(self.b_decades)
        right.box.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)
        right.box.addWidget(self.bar)
        self.model = Songs(self)
        self.proxy = Filter()
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole)
        t = self.table = QTableView()
        t.setModel(self.proxy)
        t.setSortingEnabled(True)
        t.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(26)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for j, x in enumerate((260, 190, 60, 110, 70, 100, 120)):
            t.setColumnWidth(j, x)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        t.customContextMenuRequested.connect(self._menu)
        t.selectionModel().selectionChanged.connect(self._selection)
        right.box.addWidget(t, 1)
        row = QHBoxLayout()
        self.count = QLabel("")
        self.count.setObjectName("dim")
        row.addWidget(self.count, 1)
        row.addWidget(QLabel(tr("The selected ones, to")))
        self.to = QComboBox()
        self.to.setMinimumWidth(140)
        row.addWidget(self.to)
        self.b_to = button(tr("Put them"), "accent", lambda: self._put(self.to.currentData()))
        row.addWidget(self.b_to)
        self.b_more = button(tr("More…"), "", lambda: self._menu(None))
        row.addWidget(self.b_more)
        right.box.addLayout(row)
        n = QLabel(tr("No file is moved or changed. Songs without a category go on playing like before. Select several with Ctrl "
                      "or Shift, or all of them with Ctrl+A."))
        n.setObjectName("help")
        n.setWordWrap(True)
        right.box.addWidget(n)
        h.addWidget(right, 1)
        self._cancel = False
        self._progress = None
        return w

    def load(self) -> None:
        self._paint_categories()
        self._read()
        self._paint_clocks()

    def _sources(self) -> list:
        c = self.ctx.core.cfg
        return [f.songs for f in [c.general] + c.slots if f.songs and f.order in ("shuffle", "sequential", "clock")]

    def _read(self) -> None:
        bib = self.ctx.core.bib
        paths = dict.fromkeys(p for s in self._sources() for p in bib.list_files(s) or [] if not p.lower().endswith(".gpa"))
        rows = []
        for p in paths:
            t = bib.known(p)
            rows.append([p, (t.title or t.name()) if t is not None else p.replace("\\", "/").rsplit("/", 1)[-1],
                         t.artist if t is not None else "", t.length if t is not None else 0.0])
        self.plays = dict(self.ctx.core.rotation.e.get("#plays", {}))
        seen = (rows, self.music.version)
        if seen != self._seen:
            chosen = set(self._chosen())
            self._seen = seen
            self.model.beginResetModel()
            self.model.rows = rows
            self.model.endResetModel()
            if chosen:
                self._choose(chosen)
            self._count_categories()
        self._selection()

    def _tic(self) -> None:
        if not self.isVisible():
            return
        if self._progress is not None:
            n, total, done = self._progress
            self.bar.setMaximum(max(1, total))
            self.bar.setValue(n)
            if done is not None:
                self._progress = None
                self.bar.setVisible(False)
                self.b_decades.setText(tr("Propose decades from the tags"))
                self.ctx.warn(tr("%d songs classified by their year. The ones without a year in their tags stay as they were.") % done)
                self._paint_categories()
                self._paint_clocks()
        self._read()

    def _choose(self, paths: set) -> None:
        from PyQt6.QtCore import QItemSelection, QItemSelectionModel
        s = QItemSelection()
        for i, r in enumerate(self.model.rows):
            if r[0] in paths:
                ix = self.proxy.mapFromSource(self.model.index(i, 0))
                if ix.isValid():
                    s.select(ix, ix)
        self.table.selectionModel().select(s, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)

    def _chosen(self) -> list:
        return [self.model.rows[self.proxy.mapToSource(ix).row()][0] for ix in self.table.selectionModel().selectedRows()]

    def _selection(self, *_) -> None:
        n = len(self.table.selectionModel().selectedRows())
        self.b_to.setEnabled(n > 0)
        self.b_more.setEnabled(n > 0)
        self.count.setText(tr("%d selected of %d") % (n, self.proxy.rowCount()) if n else tr("%d songs") % self.proxy.rowCount())

    def _filter(self, *_) -> None:
        it = self.cats.currentItem()
        self.proxy.text = self.search.text().strip().lower()
        self.proxy.category = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        self.proxy.invalidateFilter()
        self._selection()

    def _paint_categories(self) -> None:
        row = max(0, self.cats.currentRow())
        self.cats.blockSignals(True)
        self.cats.clear()
        for text, value, color in [(tr("All the songs"), None, style.TEXT)] + \
                [(c["name"], c["name"], c.get("color", style.TEXT)) for c in self.music.categories] + \
                [(tr("No category"), "", style.DIM)]:
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, value)
            it.setData(Qt.ItemDataRole.UserRole + 1, text)
            it.setForeground(QColor(color))
            self.cats.addItem(it)
        self.cats.blockSignals(False)
        self.cats.setCurrentRow(min(row, self.cats.count() - 1))
        self.to.clear()
        for c in self.music.categories:
            self.to.addItem(c["name"], c["name"])
        self.to.addItem(tr("No category"), "")
        self._count_categories()

    def _count_categories(self) -> None:
        n = {}
        for r in self.model.rows:
            c = self.music.songs.get(key(r[0]), {}).get("category", "")
            n[c] = n.get(c, 0) + 1
        for i in range(self.cats.count()):
            it = self.cats.item(i)
            v = it.data(Qt.ItemDataRole.UserRole)
            it.setText("%s   (%d)" % (it.data(Qt.ItemDataRole.UserRole + 1), len(self.model.rows) if v is None else n.get(v, 0)))

    def _new_category(self) -> None:
        name, ok = QInputDialog.getText(self, tr("New category"), tr("Name:"))
        if ok and name.strip():
            self.music.add_category(name)
            self._paint_categories()

    def _rename_category(self) -> None:
        it = self.cats.currentItem()
        old = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        if not old:
            return
        name, ok = QInputDialog.getText(self, tr("Rename"), tr("Name:"), text=old)
        if ok and name.strip() != old and self.music.rename_category(old, name):
            self._paint_categories()
            self._paint_clocks()
            self._changed()

    def _remove_category(self) -> None:
        it = self.cats.currentItem()
        name = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        if name and QMessageBox.question(self, tr("Delete"), tr("Delete “%s”? Its songs are left without a category.") % name) == \
                QMessageBox.StandardButton.Yes:
            self.music.remove_category(name)
            self._paint_categories()
            self._paint_clocks()
            self._changed()

    def _changed(self) -> None:
        """The rundown is made again with what has changed."""
        self._read()
        c = self.ctx.core.cfg
        if any(f.order == "clock" for f in [c.general] + c.slots) or self.music.limited():
            self.ctx.core.replan()

    def _set(self, **fields) -> None:
        self.music.set(self._chosen(), **fields)
        self._changed()

    def _put(self, category) -> None:
        self._set(category=category or "")

    def _menu(self, pos) -> None:
        paths = self._chosen()
        if not paths:
            return
        m = QMenu(self)
        for c in self.music.categories:
            m.addAction(tr("To “%s”") % c["name"], lambda n=c["name"]: self._put(n))
        m.addAction(tr("Without a category"), lambda: self._put(""))
        m.addSeparator()
        m.addAction(tr("Year…"), self._year)
        if len(paths) == 1:
            m.addAction(tr("Title…"), lambda: self._text("title", tr("Title")))
        m.addAction(tr("Artist…"), lambda: self._text("artist", tr("Artist")))
        m.addAction(tr("Only between two dates…"), self._dates)
        m.addSeparator()
        if all(self.music.get(p).get("off") for p in paths):
            m.addAction(tr("Let it play again"), lambda: self._set(off=False))
        else:
            m.addAction(tr("Do not play it"), lambda: self._set(off=True))
        m.addAction(tr("Listen to it"), lambda: self.ctx.core.aux.action({"action": "preview", "path": paths[0]}))
        m.exec(self.table.viewport().mapToGlobal(pos) if pos is not None
               else self.b_more.mapToGlobal(self.b_more.rect().topLeft()))

    def _year(self) -> None:
        y, ok = QInputDialog.getInt(self, tr("Year"), tr("Year (0 = unknown):"),
                                    int(self.music.get(self._chosen()[0]).get("year") or 1985), 0, 2100)
        if ok:
            self._set(year=y)

    def _text(self, field: str, caption: str) -> None:
        r = next(x for x in self.model.rows if x[0] == self._chosen()[0])
        v, ok = QInputDialog.getText(self, caption, tr("Empty: the one in its tags."),
                                     text=self.model.value(r, 0 if field == "title" else 1))
        if ok:
            self._set(**{field: v.strip()})

    def _dates(self) -> None:
        from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout
        d = QDialog(self)
        d.setWindowTitle(tr("Only between two dates…").rstrip("…"))
        f = QFormLayout(d)
        now = self.music.get(self._chosen()[0])
        a, b = DateField(), DateField()
        a.set(now.get("from", ""))
        b.set(now.get("until", ""))
        f.addRow(tr("From the day"), a)
        f.addRow(tr("To the day"), b)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec() == QDialog.DialogCode.Accepted:
            self._set(**{"from": a.value(), "until": b.value()})

    def _decades(self) -> None:
        if self._progress is not None:
            self._cancel = True
            return
        self._cancel = False
        self._progress = (0, len(self.model.rows), None)
        self.bar.setVisible(True)
        self.b_decades.setText(tr("Cancel"))
        paths = [r[0] for r in self.model.rows]

        def go():
            n = self.music.propose_decades(self.ctx.core.ffmpeg, paths, lambda i, t: setattr(self, "_progress", (i, t, None)),
                                           lambda: self._cancel)
            self._progress = (len(paths), len(paths), n)
        threading.Thread(target=go, daemon=True).start()

    # ------------------------------------------------------------ clocks

    def _clocks(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 12, 0, 0)
        h.setSpacing(14)
        left = Card(N_("Clocks"))
        left.setFixedWidth(260)
        self.names = QListWidget()
        self.names.currentRowChanged.connect(lambda _: self._paint_steps())
        left.box.addWidget(self.names, 1)
        row = QHBoxLayout()
        row.addWidget(button("+ " + tr("New"), "small", self._new_clock))
        row.addWidget(button(tr("Duplicate"), "small", self._copy_clock))
        row.addWidget(button("✕", "small", self._remove_clock))
        left.box.addLayout(row)
        h.addWidget(left)
        right = Card(N_("The hour, song by song"))
        self.steps = QListWidget()
        self.steps.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.steps.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.steps.model().rowsMoved.connect(lambda *_: self._save_steps())
        right.box.addWidget(self.steps, 1)
        self.adds = QHBoxLayout()
        right.box.addLayout(self.adds)
        row = QHBoxLayout()
        row.addWidget(button(tr("Remove the selected ones"), "small", self._remove_steps))
        row.addStretch(1)
        right.box.addLayout(row)
        n = QLabel(tr("Press a category to add it to the end, and drag to change the order. On the hour it starts from the top; if the "
                      "hour has more songs than steps, it goes round again. To use it: Time slots > Order > Clock."))
        n.setObjectName("help")
        n.setWordWrap(True)
        right.box.addWidget(n)
        h.addWidget(right, 1)
        return w

    def _name(self) -> str:
        it = self.names.currentItem()
        return it.text() if it is not None else ""

    def _paint_clocks(self, choose: str = "") -> None:
        now = choose or self._name()
        self.names.blockSignals(True)
        self.names.clear()
        self.names.addItems(sorted(self.music.clocks))
        found = self.names.findItems(now, Qt.MatchFlag.MatchExactly)
        self.names.setCurrentRow(self.names.row(found[0]) if found else 0)
        self.names.blockSignals(False)
        while self.adds.count():
            x = self.adds.takeAt(0).widget()
            if x is not None:
                x.deleteLater()
        for c in self.music.categories:
            b = button("+ " + c["name"], "small", lambda _=False, n=c["name"]: self._add_step(n))
            b.setStyleSheet("color: %s;" % c.get("color", style.TEXT))
            self.adds.addWidget(b)
        self.adds.addWidget(button("+ " + tr("Any song"), "small", lambda: self._add_step(ANY)))
        self.adds.addStretch(1)
        self._paint_steps()

    def _paint_steps(self) -> None:
        self.steps.clear()
        for x in self.music.clock(self._name()):
            self._step(x)

    def _step(self, x: str) -> None:
        it = QListWidgetItem(x or tr("Any song"))
        it.setData(Qt.ItemDataRole.UserRole, x)
        it.setForeground(QColor(self.music.color(x) or style.DIM))
        self.steps.addItem(it)

    def _save_steps(self) -> None:
        if self._name():
            self.music.set_clock(self._name(), [self.steps.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.steps.count())])
            self._changed()

    def _add_step(self, x: str) -> None:
        if not self._name():
            self._new_clock()
            if not self._name():
                return
        self._step(x)
        self._save_steps()

    def _remove_steps(self) -> None:
        for it in self.steps.selectedItems():
            self.steps.takeItem(self.steps.row(it))
        self._save_steps()

    def _new_clock(self, *_, steps=()) -> None:
        name, ok = QInputDialog.getText(self, tr("New clock"), tr("Name:"))
        name = name.strip()
        if ok and name and name not in self.music.clocks:
            self.music.set_clock(name, steps)
            self._paint_clocks(name)

    def _copy_clock(self) -> None:
        if self._name():
            self._new_clock(steps=self.music.clock(self._name()))

    def _remove_clock(self) -> None:
        n = self._name()
        if n and QMessageBox.question(self, tr("Delete"), tr("Delete “%s”?") % n) == QMessageBox.StandardButton.Yes:
            self.music.set_clock(n, None)
            self._paint_clocks()
            self._changed()
