# -*- coding: utf-8 -*-
"""
Generic form: draws the fields of a schema (gimel/schema.py) and links them to a configuration object.
Each change is written to the object at once; saving or discarding is up to the window.
"""

from PyQt6.QtCore import QDate, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QDateEdit, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel,
                             QLineEdit, QMenu, QPlainTextEdit, QPushButton, QSpinBox, QWidget)

from ..language import short_days, tr
from .widgets import PathField, Switch, DayPicker


class _NoWheel:
    """So that the mouse wheel, passing over while scrolling, does not change values."""

    def wheelEvent(self, e):
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()


class Whole(_NoWheel, QSpinBox):
    pass


class Decimal(_NoWheel, QDoubleSpinBox):
    pass


class Dropdown(_NoWheel, QComboBox):
    def set_options(self, options, value) -> None:
        self.blockSignals(True)
        self.clear()
        for v, text in options:
            self.addItem(text, v)
        i = self.findData(value)
        self.setCurrentIndex(i if i >= 0 else 0)
        self.blockSignals(False)


class StationsField(QWidget):
    """Who a CUE is for: names of stations or groups, typed or picked from the ones that are connected."""

    changed = pyqtSignal(str)

    def __init__(self, stations):
        super().__init__()
        self._stations = stations                  # function -> names
        f = QHBoxLayout(self)
        f.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("ALL")
        self.edit.textEdited.connect(self.changed.emit)
        b = QPushButton(tr("Pick…"))
        b.setProperty("category", "small")
        b.clicked.connect(self._pick)
        f.addWidget(self.edit, 1)
        f.addWidget(b)
        self._button = b

    def set(self, text: str) -> None:
        self.edit.setText(text or "")

    def value(self) -> str:
        return self.edit.text().strip()

    def _names(self) -> list:
        return [x.strip() for x in self.value().replace(";", ",").split(",") if x.strip()]

    def _pick(self) -> None:
        now = self._names()
        low = {x.upper() for x in now}
        m = QMenu(self)
        a = m.addAction("ALL", lambda: self._put([]))
        a.setCheckable(True)
        a.setChecked(not now or "ALL" in low)
        m.addSeparator()
        names = sorted(dict.fromkeys(list(self._stations()) + [x for x in now if x.upper() != "ALL"]))
        for n in names:
            a = m.addAction(n)
            a.setCheckable(True)
            a.setChecked(n.upper() in low)
            a.toggled.connect(lambda on, n=n: self._put([x for x in self._names() if x.upper() not in (n.upper(), "ALL")]
                                                        + [n] * on))
        if not names:
            m.addAction(tr("There is no station connected right now")).setEnabled(False)
        m.exec(self._button.mapToGlobal(self._button.rect().bottomLeft()))

    def _put(self, names: list) -> None:
        self.edit.setText(", ".join(names))
        self.changed.emit(self.value())


class DateField(QWidget):
    """A day that can be left empty. The value is YYYY-MM-DD, or ""."""

    changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        f = QHBoxLayout(self)
        f.setContentsMargins(0, 0, 0, 0)
        self.on = Switch()
        self.day = QDateEdit()
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("dd/MM/yyyy")
        self.day.setDate(QDate.currentDate())
        f.addWidget(self.on)
        f.addWidget(self.day)
        self.on.toggled.connect(self._say)
        self.day.dateChanged.connect(self._say)

    def set(self, text: str) -> None:
        self.blockSignals(True)
        d = QDate.fromString(text or "", "yyyy-MM-dd")
        self.on.setChecked(d.isValid())
        if d.isValid():
            self.day.setDate(d)
        self.day.setEnabled(d.isValid())
        self.blockSignals(False)

    def value(self) -> str:
        return self.day.date().toString("yyyy-MM-dd") if self.on.isChecked() else ""

    def _say(self, *_) -> None:
        self.day.setEnabled(self.on.isChecked())
        self.changed.emit(self.value())


class Form(QWidget):
    changed = pyqtSignal()

    def __init__(self, fields: list, core, skip_=None, parent=None):
        super().__init__(parent)
        self.fields = fields
        self.core = core
        self.skip_ = skip_                  # function field -> bool: fields that are not shown
        self.obj = None
        # fields others depend on to be shown: when they change, everything is redrawn
        self._lead_ = {c["show_if"][0] for c in fields if c.get("show_if")}
        if any(c["kind"] == "output" for c in fields):
            self._lead_.add("api")
        self._grid_view = QGridLayout(self)
        self._grid_view.setContentsMargins(0, 0, 0, 0)
        self._grid_view.setHorizontalSpacing(16)
        self._grid_view.setVerticalSpacing(7)
        self._grid_view.setColumnMinimumWidth(0, 270)
        self._grid_view.setColumnStretch(1, 1)

    def set(self, obj) -> None:
        self.obj = obj
        self._build()

    def _flush(self) -> None:
        while self._grid_view.count():
            it = self._grid_view.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _build(self) -> None:
        self._flush()
        obj = self.obj
        if obj is None:
            return
        row = 0
        for c in self.fields:
            if self.skip_ is not None and self.skip_(c):
                continue
            show_if = c.get("show_if")
            if show_if and getattr(obj, show_if[0]) not in show_if[1]:
                continue
            if c["kind"] == "title":
                rotation = QLabel(tr(c["label"]).upper())
                rotation.setObjectName("section")
                self._grid_view.addWidget(rotation, row, 0, 1, 2)
                row += 1
                continue
            et = QLabel(tr(c["label"]))
            et.setWordWrap(True)
            et.setContentsMargins(0, 6, 0, 0)             # level with the text of the control
            self._grid_view.addWidget(et, row, 0, Qt.AlignmentFlag.AlignTop)
            self._grid_view.addWidget(self._control(c, obj), row, 1)
            row += 1
            if c.get("help"):
                ay = QLabel(tr(c["help"]))
                ay.setObjectName("help")
                ay.setWordWrap(True)
                self._grid_view.addWidget(ay, row, 1)
                row += 1
        self._grid_view.setRowStretch(row, 1)

    def _write(self, key: str, value) -> None:
        setattr(self.obj, key, value)
        self.changed.emit()
        if key in self._lead_:
            QTimer.singleShot(0, self._build)         # outside the handler of the control itself

    @staticmethod
    def _with_gap(*widgets) -> QWidget:
        """Small controls, stuck to the left instead of stretched."""
        box = QWidget()
        f = QHBoxLayout(box)
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(8)
        for w in widgets:
            f.addWidget(w)
        f.addStretch(1)
        return box

    def _control(self, c: dict, obj) -> QWidget:
        key, kind = c["key"], c["kind"]
        v = getattr(obj, key)
        if kind == "bool":
            w = Switch()
            w.setChecked(bool(v))
            w.toggled.connect(lambda x, k=key: self._write(k, bool(x)))
            return self._with_gap(w)
        if kind in ("whole", "decimal"):
            if kind == "whole":
                w = Whole()
                w.setRange(int(c.get("min", 0)), int(c.get("max", 999999)))
                w.setSingleStep(int(c.get("step", 1)))
                w.setValue(int(v))
                w.valueChanged.connect(lambda x, k=key: self._write(k, int(x)))
            else:
                w = Decimal()
                w.setDecimals(int(c.get("decimals", 1)))
                w.setRange(float(c.get("min", 0)), float(c.get("max", 999999)))
                w.setSingleStep(float(c.get("step", 0.1)))
                w.setValue(float(v))
                w.valueChanged.connect(lambda x, k=key: self._write(k, float(x)))
            w.setFixedWidth(110)
            w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            if c.get("suffix"):
                s = QLabel(tr(c["suffix"]))
                s.setObjectName("dim")
                return self._with_gap(w, s)
            return self._with_gap(w)
        if kind in ("option", "hour", "end_hour"):
            if kind == "hour":
                options = [(i, "%02d:00" % i) for i in range(24)]
            elif kind == "end_hour":
                options = [(i, "%02d:00" % i) for i in range(1, 25)]
            else:
                options = [(value, tr(text)) for value, text in c["options"]]
            w = Dropdown()
            w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            w.set_options(options, v)
            w.currentIndexChanged.connect(lambda _, k=key, w=w: self._write(k, w.currentData()))
            return self._with_gap(w)
        if kind == "clock":                               # the clocks there are on the Music page
            music = getattr(self.core, "music", None)
            names = sorted(music.clocks) if music is not None else []
            w = Dropdown()
            w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            w.setMinimumWidth(220)
            w.set_options([("", "—")] + [(x, x) for x in names] + ([(v, v)] if v and v not in names else []), v)
            w.currentIndexChanged.connect(lambda _, k=key, w=w: self._write(k, w.currentData()))
            return self._with_gap(w)
        if kind == "stations":
            w = StationsField(getattr(self.core, "stations", lambda: []))
            w.set(v)
            w.changed.connect(lambda x, k=key: self._write(k, x))
            return w
        if kind == "date":
            w = DateField()
            w.set(v)
            w.changed.connect(lambda x, k=key: self._write(k, x))
            return self._with_gap(w)
        if kind == "days":
            w = DayPicker(short_days())
            w.set(v)
            w.changed.connect(lambda k=key, w=w: self._write(k, w.value()))
            return w
        if kind == "source":
            w = PathField(c.get("mode", "any"), self.core.summary)
            w.set(v)
            w.changed.connect(lambda x, k=key: self._write(k, x))
            return w
        if kind == "output":
            return self._output(key, obj, v)
        if kind == "input":
            return self._input(key, v)
        if kind == "paragraph":
            w = QPlainTextEdit()
            w.setPlainText(v)
            w.setFixedHeight(76)
            w.setTabChangesFocus(True)
            w.textChanged.connect(lambda k=key, w=w: self._write(k, w.toPlainText()))
            return w
        w = QLineEdit(str(v))
        if kind == "key":
            w.setEchoMode(QLineEdit.EchoMode.Password)
        w.textEdited.connect(lambda x, k=key: self._write(k, x))
        return w

    def _input(self, key: str, v) -> QWidget:
        """Dropdown with the audio inputs of all the APIs: the value is "API|name"."""
        options = [("", tr("System default"))]
        seen = set()
        for e in self.core.inputs():
            value = "%s|%s" % (e["api"], e["name"])
            seen.add(value)
            options.append((value, "%s  ·  %s" % (e["api"].replace("Windows ", ""), e["name"])))
        if v and v not in seen:
            options.append((v, v.replace("|", "  ·  ") + "   " + tr("(not available)")))
        w = Dropdown()
        w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        w.setMinimumWidth(340)
        w.set_options(options, v)
        w.currentIndexChanged.connect(lambda _, k=key, w=w: self._write(k, w.currentData()))
        return self._with_gap(w)

    def _output(self, key: str, obj, v) -> QWidget:
        """Dropdown with the cards of the chosen audio system."""
        api = getattr(obj, "api", "")
        outputs = [s for s in self.core.outputs() if s["api"] == api]
        options = [("", tr("System default"))]
        options += [(s["name"], s["name"] + ("   " + tr("(default)") if s["default"] else ""))
                    for s in outputs]
        if v and all(s["name"] != v for s in outputs):
            options.append((v, v + "   " + tr("(not available)")))
        w = Dropdown()
        w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        w.setMinimumWidth(340)
        w.set_options(options, v)
        w.currentIndexChanged.connect(lambda _, k=key, w=w: self._write(k, w.currentData()))
        b = QPushButton(tr("Refresh"))
        b.setProperty("category", "small")
        b.setToolTip(tr("Look again for sound cards (while off air)"))

        def refresh():
            self.core.refresh_outputs()
            QTimer.singleShot(0, self._build)

        b.clicked.connect(refresh)
        return self._with_gap(w, b)
