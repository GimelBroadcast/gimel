# -*- coding: utf-8 -*-
"""Colours, fonts and style sheet of the desktop interface."""

import os

from PyQt6.QtGui import QColor, QFont, QFontDatabase

from ..language import N_

BACKGROUND = "#0f1216"
PANEL = "#171b21"
PANEL2 = "#1e242c"
BORDER = "#2a323d"
TEXT = "#e6e9ee"
DIM = "#8b96a5"
ACCENT = "#ffb000"
GREEN = "#22c55e"
RED = "#ef4444"

# one colour per kind of audio: the same ones in the rundown, the hour clock and the web panel
COLOR_KIND = {
    "song": "#3b82f6", "jingle": "#a855f7", "time_signal": "#f59e0b", "event": "#14b8a6",
    "spot": "#ef4444", "filler": "#f97316", "ad_jingle": "#ec4899",
    "silence": "#4b5563", "cue": "#22d3ee", "network": "#84cc16", "program": "#0ea5e9",
}
NAME_KIND = {
    "song": N_("SONG"), "jingle": N_("JINGLE"), "time_signal": N_("SIGNAL"), "event": N_("EVENT"),
    "spot": N_("SPOT"), "filler": N_("FILLER"), "ad_jingle": N_("JINGLE"),
    "silence": N_("SILENCE"), "cue": N_("CUE"), "network": N_("NETWORK"),
    "program": N_("PROGRAMME"),
}
TEXT_DARK = ("time_signal", "cue")           # kinds whose colour needs dark lettering on top


def color(kind: str) -> QColor:
    return QColor(COLOR_KIND.get(kind, "#4b5563"))


_mono = None


def mono(points: float, bold: bool = False) -> QFont:
    """Fixed-width font for times and countdowns (so that digits do not jump about)."""
    global _mono
    if _mono is None:
        families = set(QFontDatabase.families())
        _mono = next((f for f in ("Cascadia Mono", "Consolas", "Courier New") if f in families),
                     "monospace")
    f = QFont(_mono)
    f.setPointSizeF(points)
    f.setBold(bold)
    return f


def text(points: float, bold: bool = False, spacing: float = 0.0) -> QFont:
    f = QFont("Segoe UI")
    f.setPointSizeF(points)
    f.setBold(bold)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


# Careful, two things that must not come back to this sheet: - font-family or font-size in a general
# rule: a style sheet overrules setFont(), and the clock and the countdowns would stop being big. -
# rules with the universal selector (*) or descendants (A > B > C): Qt checks them against every
# control and building a form becomes terribly slow. The text colour goes in the palette
# (main_window.palette).
QSS = """
QMainWindow, QWidget#background { background: %(BACKGROUND)s; }
QMenuBar { background: %(PANEL)s; border-bottom: 1px solid %(BORDER)s; padding: 2px 6px; }
QMenuBar::item { background: transparent; padding: 5px 11px; border-radius: 4px; }
QMenuBar::item:selected, QMenuBar::item:pressed { background: #2f3a48; }
QWidget#header { background: #161a20; border-bottom: 1px solid %(BORDER)s; }
QWidget#sidebar { background: %(PANEL)s; border-right: 1px solid %(BORDER)s; }
QWidget#footer { background: %(PANEL)s; border-top: 1px solid %(BORDER)s; }
QWidget#footer QLabel { color: %(DIM)s; font-size: 9pt; }
QFrame#card { background: %(PANEL)s; border: 1px solid %(BORDER)s; border-radius: 8px; }
QLabel { background: transparent; }
QLabel#caption { color: %(DIM)s; font-size: 8pt; font-weight: 700; }
QLabel#section { color: %(ACCENT)s; font-size: 8pt; font-weight: 700; padding-top: 10px;
                 border-bottom: 1px solid %(BORDER)s; padding-bottom: 4px; }
QLabel#help { color: %(DIM)s; font-size: 9pt; }
QLabel#dim { color: %(DIM)s; }
QLabel#bad { color: #f87171; font-size: 9pt; }
QLabel#notice { color: #fbbf24; font-size: 9pt; }
QLabel#error { background: #7f1d1d; border: 1px solid %(RED)s; border-radius: 6px; padding: 8px 12px; }

QPushButton { background: %(PANEL2)s; border: 1px solid %(BORDER)s; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { border-color: #4b5766; }
QPushButton:pressed { background: #151a20; }
QPushButton:disabled { color: #56606d; border-color: #222830; }
QPushButton[category="green"] { background: #14532d; border-color: %(GREEN)s; font-weight: 700; }
QPushButton[category="green"]:hover { background: #166534; }
QPushButton[category="red"] { background: #7f1d1d; border-color: %(RED)s; font-weight: 700; }
QPushButton[category="red"]:hover { background: #991b1b; }
QPushButton[category="control"] { font-size: 11pt; padding: 10px 20px; }
QPushButton[category="accent"] { background: %(ACCENT)s; color: #111; border-color: %(ACCENT)s; font-weight: 700; }
QPushButton[category="accent"]:disabled { background: %(PANEL2)s; color: #56606d; border-color: #222830; }
QPushButton[category="green"]:disabled, QPushButton[category="red"]:disabled { background: %(PANEL2)s; border-color: #222830; }
QPushButton[category="small"] { padding: 4px 10px; font-size: 9pt; }
QPushButton[category="nav"] { background: transparent; border: none; border-left: 3px solid transparent;
                           border-radius: 0; text-align: left; padding: 11px 18px; color: %(DIM)s; font-size: 10.5pt; }
QPushButton[category="nav"]:hover { color: %(TEXT)s; background: #1b2027; }
QPushButton[category="nav"]:checked { color: %(TEXT)s; background: %(PANEL2)s; border-left: 3px solid %(ACCENT)s; font-weight: 600; }
QPushButton[category="day"] { padding: 0; min-width: 30px; max-width: 30px; min-height: 28px; max-height: 28px;
                           background: #0d1014; color: %(DIM)s; }
QPushButton[category="day"]:checked { background: %(ACCENT)s; color: #111; border-color: %(ACCENT)s; font-weight: 700; }

QLineEdit, QPlainTextEdit, QTextBrowser, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #0d1014; border: 1px solid %(BORDER)s; border-radius: 5px; padding: 5px 8px;
    selection-background-color: #3b82f6; }
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: %(ACCENT)s; }
QPlainTextEdit { font-family: "Cascadia Mono", Consolas; font-size: 9pt; }
QComboBox { padding-right: 26px; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url(%(ICONS)s/arrow-down.png); width: 10px; height: 6px; margin-right: 8px; }
QComboBox QAbstractItemView { background: %(PANEL2)s; border: 1px solid %(BORDER)s; selection-background-color: #2f3a48; outline: none; }
QSpinBox, QDoubleSpinBox { padding-right: 20px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 20px; border: none; margin-top: 3px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 20px; border: none; margin-bottom: 3px; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url(%(ICONS)s/arrow-up.png); width: 10px; height: 6px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url(%(ICONS)s/arrow-down.png); width: 10px; height: 6px; }

QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { padding: 8px 10px; border-radius: 6px; border: 1px solid transparent; }
QListWidget::item:hover { background: %(PANEL2)s; }
QListWidget::item:selected { background: %(PANEL2)s; border: 1px solid %(ACCENT)s; color: %(TEXT)s; }

QTableWidget { background: transparent; border: none; gridline-color: #20262e; outline: none; }
QTableWidget::item { padding: 4px 8px; border-bottom: 1px solid #20262e; }
QTableWidget::item:selected { background: #24303f; }
QHeaderView::section { background: transparent; border: none; border-bottom: 1px solid %(BORDER)s;
                       color: %(DIM)s; font-size: 8pt; font-weight: 700; padding: 6px 8px; }

QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background: #2f3844; border-radius: 4px; min-height: 30px; margin: 2px; }
QScrollBar::handle:vertical:hover { background: #3d4857; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 12px; }
QScrollBar::handle:horizontal { background: #2f3844; border-radius: 4px; min-width: 30px; margin: 2px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }

QProgressBar { background: #0d1014; border: 1px solid %(BORDER)s; border-radius: 4px; }
QProgressBar::chunk { background: %(ACCENT)s; border-radius: 3px; }
QSplitter::handle { background: transparent; width: 12px; }
QDateEdit { background: #0d1014; border: 1px solid %(BORDER)s; border-radius: 5px; padding: 5px 8px; }
QToolTip { background: %(PANEL2)s; color: %(TEXT)s; border: 1px solid %(BORDER)s; padding: 5px; }
QMenu { background: %(PANEL2)s; border: 1px solid %(BORDER)s; padding: 4px; }
QMenu::item { padding: 6px 26px; border-radius: 4px; }
QMenu::item:selected { background: #2f3a48; }
QMenu::item:disabled { color: #56606d; }
QMenu::separator { height: 1px; background: %(BORDER)s; margin: 4px 8px; }
QMenu::indicator { width: 8px; height: 8px; left: 9px; border-radius: 4px; }
QMenu::indicator:checked { background: %(ACCENT)s; }
QMessageBox, QDialog { background: %(PANEL)s; }
"""


def sheet_css(icon_folder: str) -> str:
    """The style sheet, with the arrows of dropdowns and spin boxes already drawn on disk."""
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QPainter, QPixmap, QPolygonF

    os.makedirs(icon_folder, exist_ok=True)
    for name, points in (("arrow-down", ((1, 1), (19, 1), (10, 11))), ("arrow-up", ((1, 11), (19, 11), (10, 1)))):
        pm = QPixmap(20, 12)                              # at double size: it looks fine on high-density screens
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(DIM))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
        p.end()
        pm.save(os.path.join(icon_folder, name + ".png"))
    return QSS % {"BACKGROUND": BACKGROUND, "PANEL": PANEL, "PANEL2": PANEL2, "BORDER": BORDER, "TEXT": TEXT,
                  "DIM": DIM, "ACCENT": ACCENT, "GREEN": GREEN, "RED": RED,
                  "ICONS": icon_folder.replace("\\", "/")}
