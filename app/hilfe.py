# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hilfe: ein »?« in der Kopfzeile öffnet ein Fenster mit der Anleitung zur aktuellen Phase.

Die Texte liegen als einfache Markdown-Dateien in help/<sprache>/<phase>.md:
  # Überschrift der Phase
  Einleitung …
  ## 1 · erster Schritt          ← Abschnitt Nr. 1 gehört zum 1. Schritt links
  …
Das Fenster bleibt offen, folgt der Phase und dem gewählten Schritt und springt zum
passenden Abschnitt. Fehlt eine englische Datei, wird die deutsche gezeigt.
"""
from __future__ import annotations

import html
import os
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout

import i18n
import plat
import theme
from i18n import _

HERE = os.path.dirname(os.path.abspath(__file__))
TOPICS = ["holen", "sichten", "stacken", "bearbeiten", "teilen", "einstellungen"]


REPO = "https://github.com/sternspuren/astro-workflow"
SITE = "https://sternspuren.com"
# Erklärvideos je Phase: Zahl der Schritte, zu denen es schon einen Clip gibt (Schritt 1 … n).
VIDEOS = {"holen": 4, "sichten": 5, "stacken": 3, "bearbeiten": 11, "teilen": 5}


def help_file(topic: str) -> str:
    for lang in (i18n.lang(), "de"):
        p = os.path.join(HERE, "help", lang, f"{topic}.md")
        if os.path.isfile(p):
            return p
    return ""


def _inline(text: str) -> str:
    t = html.escape(text, quote=False)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", t)
    t = re.sub(r"`(.+?)`", rf"<span style='font-family:{plat.mono_font()}; color:{theme.GOLD_HELL};'>\1</span>", t)
    t = re.sub(r"\[(.+?)\]\((https?://[^)]+)\)", rf"<a href='\2' style='color:{theme.GOLD};'>\1</a>", t)
    return t


def video_url(topic: str, step: int) -> str:
    """Feste Kurzadresse auf sternspuren.com; die Webseite leitet zum passenden Clip weiter."""
    return f"{SITE}/aw/hilfe/{topic}/{step}?lang={i18n.lang()}"


def to_html(md: str, topic: str = "") -> tuple[str, int]:
    """Kleines Markdown → HTML (Überschriften, Absätze, Listen, fett/kursiv, Code, Links).
    Gibt außerdem die Zahl der Abschnitte (##) zurück; jeder bekommt den Anker s1, s2, …
    Gibt es zum Abschnitt ein Erklärvideo (VIDEOS), steht darunter ein Link dorthin."""
    out, para, items = [], [], []
    n = 0

    def flush():
        if para:
            out.append(f"<p>{_inline(' '.join(para))}</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{_inline(i)}</li>" for i in items) + "</ul>")
            items.clear()

    for raw in md.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush()
            continue
        if line.startswith("## "):
            flush()
            n += 1
            out.append(f"<a name='s{n}'></a><h2>{_inline(line[3:])}</h2>")
            if n <= VIDEOS.get(topic, 0):
                out.append(f"<p><a href='{video_url(topic, n)}' style='color:{theme.GOLD}; text-decoration:none;'>"
                           f"{html.escape(_('▶ video zu diesem schritt'))}</a></p>")
        elif line.startswith("# "):
            flush()
            out.append(f"<h1>{_inline(line[2:])}</h1>")
        elif line.startswith("### "):
            flush()
            out.append(f"<h3>{_inline(line[4:])}</h3>")
        elif re.match(r"^\s*[-•] ", line):
            if para:
                flush()
            items.append(re.sub(r"^\s*[-•] ", "", line))
        elif items and raw.startswith("  "):
            items[-1] += " " + line.strip()          # Fortsetzung eines Listenpunkts
        else:
            if items:
                flush()
            para.append(line.strip())
    flush()
    return "\n".join(out), n


CSS = f"""
h1 {{ font-family: '{theme.DISPLAY}'; font-size: 20px; font-weight: normal; color: {theme.TEXT}; margin-bottom: 6px; }}
h2 {{ font-family: '{theme.DISPLAY}'; font-size: 15px; font-weight: normal; color: {theme.GOLD}; margin-top: 22px; }}
h3 {{ font-size: 14px; font-weight: 600; color: {theme.GOLD_HELL}; margin-top: 12px; }}
p {{ font-size: 14px; line-height: 140%; color: {theme.TEXT}; }}
li {{ font-size: 14px; line-height: 125%; color: {theme.TEXT}; margin-bottom: 5px; }}
ul {{ margin-left: 0px; -qt-list-indent: 1; }}
"""


class HelpWindow(QDialog):
    """Nicht-modales Hilfefenster neben dem Hauptfenster."""

    def __init__(self, main, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.setWindowTitle(_("hilfe"))
        self.setModal(False)
        self.setWindowFlag(Qt.Tool, True)            # bleibt vor dem Hauptfenster, eigene Größe
        self.resize(480, 720)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 18, 22, 16)
        v.setSpacing(10)
        top = QHBoxLayout()
        self.title = QLabel("")
        self.title.setObjectName("gesperrt")
        top.addWidget(self.title)
        top.addStretch(1)
        self.follow = QPushButton(_("folgt dem schritt"))
        self.follow.setObjectName("toggle")
        self.follow.setCheckable(True)
        self.follow.setChecked(True)
        self.follow.setToolTip(_("Springt automatisch zum Abschnitt des gerade gewählten Schritts."))
        top.addWidget(self.follow)
        v.addLayout(top)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        self.view.document().setDefaultStyleSheet(CSS)
        self.view.setStyleSheet(f"QTextBrowser {{ background: {theme.NACHT_2}; border: 1px solid {theme.LINIE}; "
                                f"border-radius: 10px; padding: 10px 14px; }}")
        v.addWidget(self.view, 1)
        row = QHBoxLayout()
        hint = QLabel(_("F1 öffnet und schließt die Hilfe"))
        hint.setObjectName("hint")
        row.addWidget(hint)
        row.addStretch(1)
        close = QPushButton(_("schließen"))
        close.clicked.connect(self.close)
        row.addWidget(close)
        v.addLayout(row)
        self.topic = ""
        self.sections = 0
        sc = QShortcut(QKeySequence(Qt.Key_F1), self)
        sc.activated.connect(self.close)
        if geo := main.settings.value("ui/help_geometry"):
            self.restoreGeometry(geo)

    def show_topic(self, topic: str, step: int = -1, force: bool = False):
        """topic = Phase oder »einstellungen«, step = Index des Schritts links (0 = erster)."""
        if topic != self.topic:
            self.topic = topic
            path = help_file(topic)
            if path:
                with open(path, encoding="utf-8") as fh:
                    body, self.sections = to_html(fh.read(), topic)
            else:
                body, self.sections = f"<p>{_('Zu diesem Bereich gibt es noch keine Hilfe.')}</p>", 0
            self.view.setHtml(body)
            self.title.setText(i18n.spaced(_(topic)))
        if step >= 0 and step < self.sections and (force or self.follow.isChecked()):
            self.view.scrollToAnchor(f"s{step + 1}")
        elif step < 0 and force:
            self.view.verticalScrollBar().setValue(0)

    def closeEvent(self, e):
        self.main.settings.setValue("ui/help_geometry", self.saveGeometry())
        super().closeEvent(e)


def install_shortcuts(widget, toggle):
    """F1 in diesem Fenster öffnet/schließt die Hilfe."""
    sc = QShortcut(QKeySequence(Qt.Key_F1), widget)
    sc.setContext(Qt.WindowShortcut)
    sc.activated.connect(toggle)


# ---------------------------------------------------------------------------- Über


def _find(name: str) -> str:
    """LICENSE / THIRD-PARTY-LICENSES.md – in der fertigen App neben den Modulen, sonst im Projektordner."""
    for d in (HERE, os.path.dirname(HERE)):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return ""


def show_about(parent, version: str):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    import dialogs
    link = f"color:{theme.GOLD}; text-decoration:none;"
    txt = QLabel(
        _("Vom Rohbild zum fertigen Astrofoto.") + "<br><br>"
        + _("Freie Software unter der GNU General Public License v3 – du darfst sie nutzen, weitergeben und "
            "verändern. Sie wird ohne jede Gewähr bereitgestellt.") + "<br><br>"
        + f"<a href='{REPO}' style='{link}'>{_('Quellcode und Downloads auf GitHub')}</a><br>"
        + f"<a href='{SITE}' style='{link}'>sternspuren.com</a><br><br>"
        + f"<span style='color:{theme.LEISE};'>© 2026 Holger Cleve · "
        + _("Siril, GraXpert und RC-Astro sind eigenständige Programme ihrer Hersteller.") + "</span>")
    txt.setWordWrap(True)
    txt.setTextFormat(Qt.RichText)
    txt.setOpenExternalLinks(True)
    txt.setMinimumWidth(460)
    dlg = dialogs.Dialog(parent, _("astro workflow {0}").format(version), content=txt,
                         buttons=[(_("lizenzen …"), "lic"), (_("ok"), "ok")])
    if dlg.run() == "lic":
        p = _find("THIRD-PARTY-LICENSES.md") or _find("LICENSE")
        lic_dir = os.path.join(HERE, "licenses")
        target = lic_dir if os.path.isdir(lic_dir) else p
        if target:
            QDesktopServices.openUrl(QUrl.fromLocalFile(target))
        else:
            QDesktopServices.openUrl(QUrl(REPO + "/blob/main/THIRD-PARTY-LICENSES.md"))
