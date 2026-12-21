# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Einheitliche Dialoge im Stil der App (sternspuren): Überschrift, Text, eigene Knöpfe.

Benutzung:
    dialogs.ask(parent, "aussortieren", "3 Bilder … verschieben?", ok="aussortieren")  → True/False
    dialogs.info(parent, "fertig", "…")
    dialogs.warn(parent, "rohdaten nicht erreichbar", "…")

install() leitet außerdem QMessageBox.question/information/warning/critical auf diese Dialoge um,
damit auch ältere und künftige Aufrufe automatisch gleich aussehen.
"""
from __future__ import annotations

from i18n import _

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

GOLD, ROT = "#e3a75c", "#f07a6a"


class Dialog(QDialog):
    """Grundgerüst: Überschrift · Text · (optional) eigener Inhalt · Hinweis · Knöpfe."""

    def __init__(self, parent, heading: str, text: str = "", *, content: QWidget | None = None,
                 note: str = "", buttons: list[tuple[str, str]] | None = None, tone: str = ""):
        super().__init__(parent)
        self.setWindowTitle(_("Astro Workflow"))
        self.setModal(True)
        self.result_key = ""
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 22)
        v.setSpacing(14)
        h = QLabel(heading)
        h.setObjectName("h1")
        h.setWordWrap(True)
        if tone:
            h.setStyleSheet(f"color: {GOLD if tone == 'warn' else ROT};")
        v.addWidget(h)
        if text:
            t = QLabel(text)
            t.setWordWrap(True)
            t.setTextInteractionFlags(Qt.TextSelectableByMouse)
            t.setStyleSheet("font-size: 15px; line-height: 150%;")
            t.setMinimumWidth(460)
            v.addWidget(t)
        if content is not None:
            v.addWidget(content)
        if note:
            n = QLabel(note)
            n.setObjectName("hint")
            n.setWordWrap(True)
            v.addWidget(n)
        row = QHBoxLayout()
        row.addStretch(1)
        buttons = buttons or [("ok", "ok")]
        for i, (label, key) in enumerate(buttons):
            b = QPushButton(label)
            primary = i == len(buttons) - 1
            if primary:
                b.setObjectName("primary")
                b.setDefault(True)
                b.setAutoDefault(True)
            else:
                b.setAutoDefault(False)
            b.clicked.connect(lambda _x=False, k=key: self._done(k))
            row.addWidget(b)
        v.addLayout(row)
        self._cancel_key = buttons[0][1] if len(buttons) > 1 else buttons[0][1]
        scr = (parent.screen() if parent is not None else QApplication.primaryScreen()).availableGeometry()
        self.setMaximumWidth(int(scr.width() * 0.8))
        self.setMinimumWidth(min(560, scr.width() - 40))
        self.adjustSize()

    def _done(self, key: str):
        self.result_key = key
        self.accept()

    def reject(self):                       # Esc / Fenster schließen = erster Knopf (abbrechen)
        self.result_key = self._cancel_key
        super().reject()

    def run(self) -> str:
        QDialog.exec(self)
        return self.result_key


# ---------------------------------------------------------------------------------
def ask(parent, heading: str, text: str = "", ok: str = "", cancel: str = "", note: str = "",
        content: QWidget | None = None, tone: str = "") -> bool:
    return Dialog(parent, heading, text, content=content, note=note,
                  buttons=[(cancel or _("abbrechen"), "no"), (ok or _("ja"), "yes")], tone=tone).run() == "yes"


def choose(parent, heading: str, text: str, buttons: list[tuple[str, str]], note: str = "") -> str:
    """Abbrechen plus eigene Knöpfe (der letzte ist der Hauptknopf). Gibt den Schlüssel zurück, abbrechen = ""."""
    return Dialog(parent, heading, text, note=note, buttons=[(_("abbrechen"), "")] + buttons).run()


def info(parent, heading: str, text: str = "", ok: str = "", note: str = "") -> None:
    Dialog(parent, heading, text, note=note, buttons=[(ok or _("ok"), "ok")]).run()


def warn(parent, heading: str, text: str = "", ok: str = "", note: str = "") -> None:
    Dialog(parent, heading, text, note=note, buttons=[(ok or _("ok"), "ok")], tone="warn").run()


# ---------------------------------------------------------------------------------
# Umleitung der QMessageBox-Kurzaufrufe
# ---------------------------------------------------------------------------------
def _split(text: str, fallback: str) -> tuple[str, str]:
    """Kurzer erster Absatz wird zur Überschrift, der Rest zum Text."""
    text = (text or "").strip()
    first, _x, rest = text.partition("\n\n")
    if first and len(first) <= 70 and "\n" not in first and rest:
        return first, rest
    return fallback, text


def _question(parent, title, text, buttons=None, default=None):
    heading, body = _split(text, _("rückfrage"))
    return QMessageBox.Yes if ask(parent, heading, body, ok=_("ja"), cancel=_("nein")) else QMessageBox.No


def _information(parent, title, text, buttons=None, default=None):
    heading, body = _split(text, "hinweis")
    info(parent, heading, body)
    return QMessageBox.Ok


def _warning(parent, title, text, buttons=None, default=None):
    heading, body = _split(text, "achtung")
    warn(parent, heading, body)
    return QMessageBox.Ok


def install():
    QMessageBox.question = staticmethod(_question)
    QMessageBox.information = staticmethod(_information)
    QMessageBox.warning = staticmethod(_warning)
    QMessageBox.critical = staticmethod(_warning)
