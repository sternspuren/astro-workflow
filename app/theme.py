# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Erscheinungsbild nach dem sternspuren.com-Design-System."""
from __future__ import annotations

from i18n import _

import os

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtCore import Qt

NACHT = "#0b1118"
NACHT_2 = "#121a24"
FOTO = "#05080c"
LINIE = "#222c38"
LINIE_STARK = "#66707e"
TEXT = "#f4eee2"
LEISE = "#9aa3af"
GOLD = "#e3a75c"
GOLD_HELL = "#f3d199"
OK = "#7cc49a"
FEHLER = "#f07a6a"

DISPLAY = "Michroma"
BODY = "Saira"

HERE = os.path.dirname(os.path.abspath(__file__))


def load_fonts() -> None:
    global DISPLAY, BODY
    folder = os.path.join(HERE, "fonts")
    fams = {}
    for name in ("Michroma-Regular.ttf", "Saira-Variable.ttf"):
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            fid = QFontDatabase.addApplicationFont(p)
            if fid >= 0:
                f = QFontDatabase.applicationFontFamilies(fid)
                if f:
                    fams[name] = f[0]
    DISPLAY = fams.get("Michroma-Regular.ttf", "Helvetica Neue")
    BODY = fams.get("Saira-Variable.ttf", "Helvetica Neue")


def display_font(px: int) -> QFont:
    f = QFont(DISPLAY)
    f.setPixelSize(px)
    return f


def palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.Window, QColor(NACHT))
    p.setColor(QPalette.WindowText, QColor(TEXT))
    p.setColor(QPalette.Base, QColor(NACHT_2))
    p.setColor(QPalette.AlternateBase, QColor("#0f161f"))
    p.setColor(QPalette.Text, QColor(TEXT))
    p.setColor(QPalette.Button, QColor(NACHT_2))
    p.setColor(QPalette.ButtonText, QColor(TEXT))
    p.setColor(QPalette.Highlight, QColor("#2a3a4f"))
    p.setColor(QPalette.HighlightedText, QColor(TEXT))
    p.setColor(QPalette.ToolTipBase, QColor(NACHT_2))
    p.setColor(QPalette.ToolTipText, QColor(TEXT))
    p.setColor(QPalette.PlaceholderText, QColor(LEISE))
    p.setColor(QPalette.Link, QColor(GOLD))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor("#5a636f"))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#5a636f"))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor("#5a636f"))
    return p


def _check_svg() -> str:
    """Häkchen für Checkboxen – einmal als kleine Datei abgelegt, damit das Stylesheet es nutzen kann."""
    import tempfile
    p = os.path.join(tempfile.gettempdir(), "astroworkflow_check.svg")
    if not os.path.exists(p):
        with open(p, "w") as fh:
            fh.write("<svg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 16 16'>"
                     "<path d='M3.5 8.5l3 3 6-7' fill='none' stroke='#0b1118' stroke-width='2.2' "
                     "stroke-linecap='round' stroke-linejoin='round'/></svg>")
    return p.replace("\\", "/")


def stylesheet() -> str:
    return f"""
QWidget {{ font-family: "{BODY}"; font-size: 14px; color: {TEXT}; }}
QMainWindow, QStackedWidget > QWidget {{ background: {NACHT}; }}
QToolTip {{ background: {NACHT_2}; color: {TEXT}; border: 1px solid {LINIE}; padding: 6px; }}

QWidget#header {{ background: {NACHT_2}; border-bottom: 1px solid {LINIE}; }}
QLabel#appname, QPushButton#appname {{ font-family: "{DISPLAY}"; font-size: 14px; }}
QPushButton#appname {{ background: transparent; border: 0; padding: 4px 2px; color: {TEXT}; }}
QPushButton#appname:hover {{ color: {GOLD}; }}
QPushButton#phase {{ background: transparent; border: 0; border-bottom: 2px solid transparent;
    padding: 16px 12px 14px; color: {LEISE}; border-radius: 0; }}
QPushButton#phase:hover {{ color: {TEXT}; }}
QPushButton#phase:checked {{ color: {TEXT}; border-bottom: 2px solid {GOLD}; }}
QLabel#sep {{ color: {LINIE_STARK}; }}

QLabel#h1 {{ font-family: "{DISPLAY}"; font-size: 22px; }}
QLabel#h2 {{ font-family: "{DISPLAY}"; font-size: 16px; }}
QLabel#lead {{ font-size: 15px; font-weight: 300; }}
QLabel#hint, QLabel#leise {{ color: {LEISE}; }}
QLabel#gesperrt {{ color: {LEISE}; font-size: 11px; letter-spacing: 4px; }}
QLabel#status {{ padding: 4px 0; }}
QLabel#status[state="ok"] {{ color: {OK}; }}
QLabel#status[state="error"] {{ color: {FEHLER}; }}
QLabel#status[state="warn"] {{ color: {GOLD}; }}
QLabel#caption {{ color: {TEXT}; padding: 4px; }}

QFrame#card {{ background: {NACHT_2}; border: 1px solid {LINIE}; border-radius: 8px; }}
QFrame#cardDashed {{ background: transparent; border: 1px dashed {LINIE_STARK}; border-radius: 8px; }}
QFrame#panel {{ background: {NACHT}; border-left: 1px solid {LINIE}; }}
QFrame#steps {{ background: {NACHT}; border-right: 1px solid {LINIE}; }}

QPushButton {{ padding: 7px 14px; border-radius: 8px; background: transparent;
    border: 1px solid {LINIE_STARK}; color: {TEXT}; }}
QPushButton:hover {{ border-color: {TEXT}; }}
QPushButton:disabled {{ color: #5a636f; border-color: {LINIE}; }}
QPushButton#primary {{ background: {GOLD}; border: 0; color: {NACHT}; font-weight: 600; padding: 9px 16px; }}
QPushButton#primary:hover {{ background: {GOLD_HELL}; }}
QPushButton#primary:disabled {{ background: #3a3326; color: #7d7466; }}

QPushButton#step {{ text-align: left; padding: 9px 12px; border: 1px solid {LINIE}; border-radius: 8px;
    color: {LEISE}; background: transparent; }}
QPushButton#step:hover {{ color: {TEXT}; }}
QPushButton#step:checked {{ background: {NACHT_2}; border: 1px solid {GOLD}; color: {TEXT}; }}
QPushButton#choice {{ text-align: left; background: transparent; border: 1px solid {LINIE}; border-radius: 10px; }}
QPushButton#choice:hover {{ border-color: {LEISE}; }}
QPushButton#choice:checked {{ background: {NACHT_2}; border: 2px solid {GOLD}; }}
QLabel#choiceTitle {{ font-size: 15px; font-weight: 500; color: {TEXT}; }}
QPushButton#choice:checked QLabel#choiceTitle {{ color: {GOLD}; }}

QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{ padding: 5px 8px; border-radius: 4px; background: {NACHT};
    border: 1px solid {LINIE_STARK}; selection-background-color: #2a3a4f; }}
QComboBox QAbstractItemView {{ background: {NACHT_2}; border: 1px solid {LINIE}; selection-background-color: #2a3a4f; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1.5px solid {LINIE_STARK}; border-radius: 4px;
    background: {NACHT}; }}
QCheckBox::indicator:hover {{ border-color: {GOLD}; }}
QCheckBox::indicator:checked {{ background: {GOLD}; border-color: {GOLD}; image: url("{_check_svg()}"); }}
QRadioButton::indicator {{ width: 16px; height: 16px; }}
QPushButton#toggle {{ text-align: left; padding: 7px 12px; border: 1px solid {LINIE_STARK}; border-radius: 8px;
    background: transparent; color: {LEISE}; }}
QPushButton#toggle:hover {{ border-color: {GOLD}; color: {TEXT}; }}
QPushButton#toggle:checked {{ border: 2px solid {GOLD}; color: {GOLD}; background: {NACHT_2}; }}

QGroupBox {{ border: 1px solid {LINIE}; border-radius: 8px; margin-top: 16px; padding: 12px 10px 10px 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {LEISE}; }}

QTabBar::tab {{ padding: 8px 16px; background: transparent; color: {LEISE}; border: 0;
    border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {GOLD}; }}

QTableWidget, QTreeWidget, QListWidget {{ background: {NACHT}; border: 1px solid {LINIE}; border-radius: 8px;
    gridline-color: {LINIE}; alternate-background-color: #0f161f; }}
QTableWidget::item, QTreeWidget::item {{ padding: 4px; }}
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {{ background: #2a3a4f; color: {TEXT}; }}
QHeaderView::section {{ background: {NACHT_2}; color: {LEISE}; border: 0; border-bottom: 1px solid {LINIE};
    padding: 6px 8px; }}

QPlainTextEdit#log {{ font-family: Menlo, Monaco, monospace; font-size: 11px; background: {FOTO}; color: {LEISE};
    border: 0; border-top: 1px solid {LINIE}; }}
QProgressBar {{ border: 1px solid {LINIE}; border-radius: 4px; text-align: center; height: 14px;
    background: {NACHT}; color: {TEXT}; font-size: 11px; }}
QProgressBar::chunk {{ background: {GOLD}; border-radius: 3px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {LINIE}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: {LINIE}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QSplitter::handle {{ background: {LINIE}; }}
"""
