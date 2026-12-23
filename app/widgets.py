# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Gemeinsame Bedienelemente."""
from __future__ import annotations

from i18n import _

import os
import re
import subprocess
import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget


def reveal_in_finder(path: str):
    if not path or not os.path.exists(path):
        return
    if sys.platform == "darwin":
        subprocess.Popen(["open", path])
    elif sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", path])


_LOG_RE = re.compile(r"\s*\((?:komplette ausgabe|full output): ([^()]+?\.log)\)")


def show_status(label: QLabel, text: str):
    """Statuszeile setzen. Steht darin der Pfad eines Protokolls (»komplette ausgabe: …siril.log«),
    wird daraus ein Link zum Öffnen und einer zum Zeigen im Finder."""
    import html
    m = _LOG_RE.search(text)
    if not m:
        label.setTextFormat(Qt.AutoText)
        label.setText(text)
        return
    path = m.group(1).strip()
    plain = html.escape(text[:m.start()] + text[m.end():]).replace("\n", "<br>")
    label.setTextFormat(Qt.RichText)
    label.setTextInteractionFlags(Qt.TextBrowserInteraction)
    label.setOpenExternalLinks(False)
    if not label.property("_pathlinks"):
        label.linkActivated.connect(_open_link)
        label.setProperty("_pathlinks", True)
    from urllib.parse import quote
    q = quote(path)
    label.setText(f'{plain}<br><a href="open:{q}">{html.escape(_("protokoll öffnen"))}</a>'
                  f' &nbsp;·&nbsp; <a href="reveal:{q}">{html.escape(_("im finder zeigen"))}</a>')


def _open_link(href: str):
    from urllib.parse import unquote
    kind, _sep, p = href.partition(":")
    p = unquote(p)
    if kind == "open":
        reveal_in_finder(p)                            # öffnet die Datei mit dem Standardprogramm
    elif kind == "reveal" and os.path.exists(p):
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", p])
        elif sys.platform.startswith("win"):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
        else:
            reveal_in_finder(os.path.dirname(p))


class PathRow(QWidget):
    """Zeile mit Pfadfeld, »Wählen …« und »Im Finder«."""
    changed = Signal(str)

    def __init__(self, placeholder: str, mode: str = "folder", file_filter: str = "", parent=None,
                 stacked: bool = False):
        super().__init__(parent)
        self.mode = mode
        self.file_filter = file_filter
        if stacked:
            outer = QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.setSpacing(6)
            self.edit = QLineEdit()
            self.edit.setPlaceholderText(placeholder)
            self.edit.editingFinished.connect(lambda: self.changed.emit(self.path()))
            outer.addWidget(self.edit)
            row = QHBoxLayout()
            self.btn = QPushButton(_("wählen …"))
            self.btn.clicked.connect(self.choose)
            self.finder = QPushButton(_("im finder"))
            self.finder.clicked.connect(lambda: reveal_in_finder(self.path()))
            row.addWidget(self.btn)
            row.addWidget(self.finder)
            row.addStretch(1)
            outer.addLayout(row)
            return
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.editingFinished.connect(lambda: self.changed.emit(self.path()))
        self.btn = QPushButton(_("wählen …"))
        self.btn.clicked.connect(self.choose)
        self.finder = QPushButton(_("im finder"))
        self.finder.clicked.connect(lambda: reveal_in_finder(self.path()))
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.btn)
        lay.addWidget(self.finder)

    def path(self) -> str:
        return self.edit.text().strip()

    def set_path(self, p: str, emit: bool = True):
        self.edit.setText(p or "")
        if emit:
            self.changed.emit(self.path())

    def choose(self):
        start = self.path() if self.path() and os.path.exists(self.path()) else os.path.expanduser("~")
        if self.mode == "folder":
            p = QFileDialog.getExistingDirectory(self, _("Ordner wählen"), start)
        else:
            if os.path.isfile(start):
                start = os.path.dirname(start)
            p, _x = QFileDialog.getOpenFileName(self, _("Datei wählen"), start, self.file_filter)
        if p:
            self.set_path(p)


def hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setObjectName("hint")
    return lab


# ---------------------------------------------------------------------------------
# Schrittleiste (links in jeder Phase)
# ---------------------------------------------------------------------------------
from PySide6.QtCore import Qt as _Qt  # noqa: E402
from PySide6.QtWidgets import QButtonGroup, QFrame, QVBoxLayout  # noqa: E402

MARKS = {"done": ("✓", "#7cc49a"), "active": ("●", "#e3a75c"), "open": ("○", "#9aa3af"),
         "skip": ("–", "#9aa3af"), "warn": ("!", "#e3a75c"), "soon": ("·", "#66707e")}


class StepButton(QPushButton):
    def __init__(self, title: str, subtitle: str = ""):
        super().__init__()
        self.setObjectName("step")
        self.setCheckable(True)
        self.setCursor(_Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(1)
        self.title = QLabel(title)
        self.sub = QLabel(subtitle)
        self.sub.setObjectName("hint")
        self.sub.setStyleSheet("font-size: 12px;")
        self.sub.setWordWrap(True)
        for w in (self.title, self.sub):
            w.setAttribute(_Qt.WA_TransparentForMouseEvents)
            lay.addWidget(w)
        self._title = title
        self.state = "open"
        self.set_state("open")

    def set_state(self, state: str):
        self.state = state
        mark, color = MARKS.get(state, MARKS["open"])
        self.title.setText(_("<span style=\"color:{0}\">{1}</span>&nbsp; {2}").format(color, mark, self._title))

    def set_subtitle(self, text: str):
        self.sub.setText(text)
        self.sub.setVisible(bool(text))

    def sizeHint(self):
        s = self.layout().sizeHint()
        return s.expandedTo(super().sizeHint())


class StepList(QFrame):
    selected = Signal(int)

    def __init__(self, heading: str, parent=None):
        super().__init__(parent)
        self.setObjectName("steps")
        self.setFixedWidth(260)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 16, 14, 16)
        self.lay.setSpacing(8)
        h = QLabel(" ".join(heading))
        h.setObjectName("gesperrt")
        self.lay.addWidget(h)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: list[StepButton] = []
        self.footer = QVBoxLayout()
        self.lay.addStretch(1)
        self.lay.addLayout(self.footer)

    def add_step(self, title: str, subtitle: str = "") -> StepButton:
        b = StepButton(title, subtitle)
        idx = len(self.buttons)
        self.buttons.append(b)
        self.group.addButton(b, idx)
        b.clicked.connect(lambda _x=False, i=idx: self.selected.emit(i))
        self.lay.insertWidget(1 + idx, b)
        return b

    def select(self, i: int, emit: bool = True):
        if 0 <= i < len(self.buttons):
            self.buttons[i].setChecked(True)
            if emit:
                self.selected.emit(i)

    def current(self) -> int:
        return self.group.checkedId()


class _Card(QPushButton):
    """Knopf, dessen Höhe sich nach dem (umbrechenden) Inhalt richtet."""
    def sizeHint(self):
        return self.layout().sizeHint().expandedTo(super().sizeHint())

    def minimumSizeHint(self):
        return self.layout().minimumSize()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self.layout().totalHeightForWidth(w)


class ChoiceCards(QWidget):
    """Zwei oder drei große Auswahlkarten statt Radio-Buttons. Gewählte Karte: goldener Rahmen und ✓."""
    changed = Signal(int)

    def __init__(self, options: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.cards = []
        for i, (title, sub) in enumerate(options):
            b = _Card()
            b.setObjectName("choice")
            b.setCheckable(True)
            b.setCursor(_Qt.PointingHandCursor)
            b.setMinimumHeight(74)
            v = QVBoxLayout(b)
            v.setContentsMargins(16, 10, 16, 10)
            v.setSpacing(3)
            t = QLabel(title)
            t.setObjectName("choiceTitle")
            s = QLabel(sub)
            s.setObjectName("hint")
            s.setWordWrap(True)
            for w in (t, s):
                w.setAttribute(_Qt.WA_TransparentForMouseEvents)
                v.addWidget(w)
            b.clicked.connect(lambda _x=False, i=i: self.set_index(i, emit=True))
            b._title, b._label = title, t
            lay.addWidget(b, 1)
            self.cards.append(b)
        self._index = -1
        self.set_index(0)

    def index(self) -> int:
        return self._index

    def set_index(self, i: int, emit: bool = False):
        self._index = i
        for k, b in enumerate(self.cards):
            b.setChecked(k == i)
            b._label.setText(("✓  " if k == i else "") + b._title)
        if emit:
            self.changed.emit(i)
