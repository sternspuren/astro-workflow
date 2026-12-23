# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase »sichten«: arbeitet auf einem Projekt im Arbeitsvorrat.

Oben: Projekt und Nacht (oder alle Nächte). Links die Schritte:
  1 kalibrierung prüfen · 2 grob aussortieren · 3 bxt auf subs · 4 messen & fein aussortieren ·
  5 weiter zu stacken
"""
from __future__ import annotations

from i18n import _
import plat

import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QProgressBar, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

import shutil
import time

import dialogs
import imaging
import nas
import siril
from workers import remove_file
from grob import GrobTab
from kalib import KalibTab
from widgets import StepList, show_status


def edit_projects(arbeit: str, sub: str) -> list[str]:
    """Projekte mit Unterordner »sub« (stacks / bearbeiten) – auch solche ohne Rohdaten, z. B. Mosaike."""
    if not arbeit or nas.probe(arbeit, timeout=2.0) != nas.OK:
        return []
    return [p for p in sorted(os.listdir(arbeit))
            if not p.startswith(("_", ".")) and os.path.isdir(os.path.join(arbeit, p, sub))]


def find_projects(arbeit: str) -> dict[str, list[tuple[str, str, int]]]:
    """objekt → [(lights-ordner, anzeigetext, anzahl)] aus dem Arbeitsvorrat."""
    out: dict[str, list] = {}
    if not arbeit or nas.probe(arbeit, timeout=2.0) != nas.OK:
        return out
    for obj in sorted(os.listdir(arbeit)):
        raw = os.path.join(arbeit, obj, "rohdaten")
        if obj.startswith(("_", ".")) or not os.path.isdir(raw):
            continue
        entries = []
        for night in sorted(os.listdir(raw)):
            nd = os.path.join(raw, night)
            if not os.path.isdir(nd):
                continue
            for sub in sorted(os.listdir(nd)):
                ld = os.path.join(nd, sub)
                if sub.startswith("lights_") and not sub.lower().endswith(("_bxt", "_siril", "_kal")) \
                        and os.path.isdir(ld):
                    n = len(imaging.list_images(ld))
                    date = night[:10]
                    dev = night[11:].replace("-", " ")
                    label = _("{0}.{1}.{2} · {3} · {4} lights · {5}").format(date[8:10], date[5:7], date[2:4], sub[7:], n, dev)
                    entries.append((ld, label, n))
        if entries:
            out[obj] = entries
    return out


STATE_MARK = {"neu": "●", "vorbereitet": "◐", "gesichtet": "✓", "gestackt": "✓✓"}


def night_state(ld: str) -> str:
    """neu → vorbereitet (kalibriert & bxt) → gesichtet (fein aussortiert) → gestackt."""
    bxt = ld + "_BXT"
    if not os.path.isfile(os.path.join(bxt, ".vorbereitet")):
        return "neu"
    if os.path.isfile(os.path.join(bxt, ".gestackt")):
        return "gestackt"
    if os.path.isfile(os.path.join(bxt, ".gesichtet")):
        return "gesichtet"
    return "vorbereitet"


class SichtenPage(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.projects: dict = {}
        self.bxt_queue: list[str] = []
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.steps = StepList(_("sichten"))
        self.s_kal = self.steps.add_step(_("1 · kalibrierung prüfen"), _("darks, flats, bias passend?"))
        self.s_grob = self.steps.add_step(_("2 · grob aussortieren"), _("wolken, strichspuren, doppelsterne"))
        self.s_bxt = self.steps.add_step(_("3 · kalibrieren & bxt"), _("siril kalibriert und debayert, bxt korrigiert"))
        self.s_blink = self.steps.add_step(_("4 · fein aussortieren"), _("messen nach bxt · blinken · schlechteste x %"))
        self.s_out = self.steps.add_step(_("5 · weiter zu stacken"), _("die vorbereiteten bilder stacken"))
        outer.addWidget(self.steps)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)

        # ---- Projektleiste ---------------------------------------------------
        bar = QFrame()
        bar.setObjectName("panel")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(24, 10, 24, 10)
        bl.setSpacing(10)
        bl.addWidget(QLabel(_("projekt")))
        self.proj = QComboBox()
        self.proj.setMinimumWidth(200)
        self.proj.activated.connect(lambda _i: setattr(self, "_blank", None) if not
                                    self.proj.currentText().startswith("– ") else None)
        self.proj.currentIndexChanged.connect(self._project_changed)
        bl.addWidget(self.proj)
        bl.addSpacing(12)
        bl.addWidget(QLabel(_("nacht")))
        self.night = QComboBox()
        self.night.setMinimumWidth(380)
        self.night.currentIndexChanged.connect(self._night_changed)
        bl.addWidget(self.night)
        reload_btn = QPushButton("↻")
        reload_btn.setToolTip(_("Arbeitsvorrat neu einlesen"))
        reload_btn.setFixedWidth(40)
        reload_btn.clicked.connect(self.reload)
        bl.addWidget(reload_btn)
        self.info = QLabel("")
        self.info.setObjectName("hint")
        bl.addWidget(self.info, 1)
        rv.addWidget(bar)

        # ---- Schritte -------------------------------------------------------
        self.stack = QStackedWidget()
        self.kalib = KalibTab(main)
        self.grob = GrobTab(main)
        self.kalib.summary.connect(lambda t, s: self._sum(self.s_kal, t, s))
        self.grob.summary.connect(lambda t, s: self._sum(self.s_grob, t, s))
        self.kalib.next_step.connect(lambda: self.go(1))
        self.grob.next_step.connect(lambda: self.go(2))
        self.stack.addWidget(self.kalib)
        self.stack.addWidget(self.grob)

        # ---- Schritt 3: kalibrieren & bxt ------------------------------------
        bxt_wrap = QWidget()
        bw = QVBoxLayout(bxt_wrap)
        bw.setContentsMargins(0, 0, 0, 0)
        bw.setSpacing(0)
        bw.addWidget(main.bxt_tab, 1)
        main.bxt_tab.start_btn.setVisible(False)          # gestartet wird über die Vorbereitung unten
        main.bxt_tab.cancel_btn.setVisible(False)
        main.bxt_tab.embedded = True                        # Fortschritt + Knöpfe nur unten in der Karte
        for w in (main.bxt_tab.bar, main.bxt_tab.status, main.bxt_tab.view_btn,
                  main.bxt_tab.next_btn, main.bxt_tab.count_label):
            w.setVisible(False)
        prep = QFrame()
        prep.setObjectName("card")
        pl = QVBoxLayout(prep)
        pl.setContentsMargins(16, 12, 16, 12)
        pl.setSpacing(8)
        self.prep_info = QLabel("")
        self.prep_info.setWordWrap(True)
        self.prep_info.setTextFormat(Qt.RichText)
        pl.addWidget(self.prep_info)
        self.prep_bar = QProgressBar()
        self.prep_bar.setVisible(False)
        pl.addWidget(self.prep_bar)
        self.prep_status = QLabel("")
        self.prep_status.setObjectName("hint")
        self.prep_status.setWordWrap(True)
        pl.addWidget(self.prep_status)
        row = QHBoxLayout()
        self.use_bxt = QCheckBox(_("danach blurxterminator anwenden"))
        self.use_bxt.setChecked(main.settings.value("prep/bxt", True, bool))
        self._check_rc()
        row.addWidget(self.use_bxt)
        row.addStretch(1)
        self.prep_cancel = QPushButton(_("abbrechen"))
        self.prep_cancel.setEnabled(False)
        self.prep_cancel.setVisible(False)                   # nur während eines Laufs
        self.prep_cancel.clicked.connect(self.prep_abort)
        row.addWidget(self.prep_cancel)
        self.prep_btn = QPushButton(_("kalibrieren && bxt starten →"))
        self.prep_btn.setObjectName("primary")
        self.prep_btn.clicked.connect(self.prep_start)
        row.addWidget(self.prep_btn)
        self.prep_next = QPushButton(_("weiter: fein aussortieren →"))
        self.prep_next.setObjectName("primary")
        self.prep_next.clicked.connect(lambda: self.go(3))
        self.prep_next.setVisible(False)
        row.addWidget(self.prep_next)
        pl.addLayout(row)
        pw = QWidget()
        pwl = QVBoxLayout(pw)
        pwl.setContentsMargins(24, 0, 24, 18)
        pwl.addWidget(prep)
        bw.addWidget(pw)
        self.stack.addWidget(bxt_wrap)
        self.prep_queue: list[str] = []
        self.prep_run = None
        self.prep_cur = None

        blink_wrap = QWidget()
        lw = QVBoxLayout(blink_wrap)
        lw.setContentsMargins(0, 0, 0, 0)
        lw.setSpacing(0)
        self.blink_hint = QLabel("")
        self.blink_hint.setObjectName("status")
        self.blink_hint.setProperty("state", "warn")
        self.blink_hint.setContentsMargins(24, 8, 24, 0)
        self.blink_hint.setWordWrap(True)
        lw.addWidget(self.blink_hint)
        lw.addWidget(main.viewer_tab, 1)
        self.stack.addWidget(blink_wrap)
        self.stack.addWidget(main.transfer_tab)
        for w in (main.bxt_tab, main.transfer_tab):
            w.layout().setContentsMargins(24, 18, 24, 18)
        rv.addWidget(self.stack, 1)
        outer.addWidget(right, 1)

        main.bxt_tab.ended.connect(self._prep_bxt_ended)
        main.bxt_tab.bar.valueChanged.connect(self._prep_bxt_progress)
        self.prep_stage = ""
        self.steps.selected.connect(self.go)
        self.reload()
        QTimer.singleShot(0, lambda: self.go(min(3, main.settings.value("ui/sichten_step2", 0, int))))

    # ---------------------------------------------------------------- Projekte
    def _has(self, project: str) -> bool:
        return project in find_projects(self.main.cfg.arbeit)

    def _check_rc(self):
        """Ohne rc-astro: Haken aus und grau, mit Hinweis – kalibriert wird trotzdem."""
        rc = self.main.settings.value("bxt/rc_path", "", str) or plat.find_rc_astro()
        ok = bool(rc) and os.path.isfile(rc)
        if ok and not self.use_bxt.isEnabled():
            self.use_bxt.setChecked(self.main.settings.value("prep/bxt", True, bool))
        self.use_bxt.setEnabled(ok)
        if not ok:
            self.use_bxt.setChecked(False)
        self.use_bxt.setToolTip("" if ok else _("rc-astro ist nicht installiert – es wird nur kalibriert."))
        self.use_bxt.setText(_("danach blurxterminator anwenden") if ok
                             else _("blurxterminator: rc-astro nicht installiert"))

    def showEvent(self, e):
        super().showEvent(e)
        self._check_rc()

    def reset_view(self, project: str = ""):
        """Nach »neu beginnen« in holen: Meldungen und Ansichten vom letzten Durchgang wegräumen."""
        if self.prep_cur is not None:
            return                                     # es läuft gerade etwas – nicht dazwischenfunken
        self.prep_status.setText("")
        self.grob.status.setText("")
        self.kalib.status.setText("")
        v = self.main.viewer_tab
        if v.folder_row.path():
            v.folder_row.set_path("")
        if hasattr(v, "fin_status"):
            v.fin_status.setText("")
        for s in (self.s_kal, self.s_grob, self.s_bxt, self.s_blink, self.s_out):
            s.set_state("open")
        if project:
            self.main.settings.setValue("sichten/project", project)
        self._blank = None if (project and self._has(project)) else \
            (_("– {0}: noch nicht da –").format(project) if project else _("– projekt wählen –"))
        self.proj.blockSignals(True)
        self.proj.clear()
        if project and not self._blank:
            self.proj.addItem(project)
        self.proj.blockSignals(False)
        self.reload()
        self.go(0)

    def reload(self):
        cur_p = self.proj.currentText() or self.main.settings.value("sichten/project", "", str)
        cur_n = self.night.currentData() or self.main.settings.value("sichten/night", "", str)
        self.projects = find_projects(self.main.cfg.arbeit)
        self.proj.blockSignals(True)
        self.proj.clear()
        for obj, entries in self.projects.items():
            self.proj.addItem(obj)
        if not self.projects:
            self.proj.addItem(_("– arbeitsvorrat ist leer –"))
        i = self.proj.findText(cur_p)
        self.proj.setCurrentIndex(max(0, i))
        self.proj.blockSignals(False)
        if getattr(self, "_blank", None):                  # nach »neu beginnen«: noch kein Projekt gewählt
            self.proj.blockSignals(True)
            self.proj.insertItem(0, self._blank)
            self.proj.setCurrentIndex(0)
            self.proj.blockSignals(False)
        self._project_changed(keep_night=cur_n)

    def _project_changed(self, *_a, keep_night: str = ""):
        entries = self.projects.get(self.proj.currentText(), [])
        self.night.blockSignals(True)
        self.night.clear()
        if entries:
            total = sum(n for _x, _x, n in entries)
            new = sum(1 for ld, _x, _x in entries if night_state(ld) == "neu")
            self.night.addItem(_("alle nächte ({0}) · {1} lights").format(len(entries), total)
                               + (_(" · {0} neu").format(new) if new and new < len(entries) else ""), "")
            for ld, label, _n in entries:
                st = night_state(ld)
                self.night.addItem(f"{STATE_MARK[st]}  {label} · {_(st)}", ld)
        i = self.night.findData(keep_night) if keep_night else -1
        self.night.setCurrentIndex(max(0, i) if i >= 0 else (1 if len(entries) == 1 else 0))
        self.night.blockSignals(False)
        self._night_changed()

    def selected_dirs(self) -> list[str]:
        d = self.night.currentData()
        if d:
            return [d]
        return [ld for ld, _x, _x in self.projects.get(self.proj.currentText(), [])]

    def single(self) -> str:
        return self.night.currentData() or ""

    def _night_changed(self, *_a):
        dirs = self.selected_dirs()
        self.main.settings.setValue("sichten/project", self.proj.currentText())
        self.main.settings.setValue("sichten/night", self.single())
        n = sum(len(imaging.list_images(d)) for d in dirs)
        self.info.setText(_("{0} {1} · {2} lights").format(len(dirs), _('nacht') if len(dirs) == 1 else _('nächte'), n) if dirs else
                          _("Erst in »holen« Aufnahmen in den Arbeitsvorrat legen."))
        for s in (self.s_kal, self.s_grob, self.s_bxt, self.s_blink, self.s_out):
            s.set_state("open")
        if dirs and all(os.path.isfile(os.path.join(d + "_BXT", ".vorbereitet")) for d in dirs):
            self.s_bxt.set_state("done")
        self.kalib.set_dirs(dirs)
        if len(dirs) > 1:                                # bei »alle nächte« nur die neuen grob aussortieren
            new = [d for d in dirs if night_state(d) == "neu"]
            self.grob.empty_text = _("Keine neuen Nächte – alle sind schon kalibriert und mit BXT bearbeitet.")
            self.grob.set_dirs(new)
        else:
            self.grob.empty_text = ""
            self.grob.set_dirs(dirs)
        self._apply_tools()

    def _apply_tools(self):
        dirs = self.selected_dirs()
        single = self.single()
        bxt = self.main.bxt_tab
        if dirs:
            bxt.set_source(dirs[0])
        self._prep_preview()
        if single:
            out = single + "_BXT"
            if os.path.isdir(out):
                self.main.transfer_tab.set_from_bxt(single, out)
        self._blink_target()
        if self.stack.currentIndex() == 3:                 # Projekt/Nacht gewechselt, während Blink offen ist
            self._load_blink()

    def _blink_target(self):
        single = self.single()
        if not single:
            self.blink_hint.setText(_("Blinken geht je Nacht – oben eine Nacht wählen, so wird die Qualität innerhalb einer Nacht "
                                    "verglichen. Rechts unter »Abschluss« steht, was in allen Nächten vorgemerkt ist."))
            self.blink_hint.setVisible(bool(self.selected_dirs()))
            return
        has_bxt = os.path.isdir(single + "_BXT") and imaging.list_images(single + "_BXT")
        self.blink_hint.setText("" if has_bxt else _("Für diese Nacht gibt es noch keinen BXT-Ordner – du blinkst die "
                                "unbearbeiteten Bilder."))
        self.blink_hint.setVisible(not has_bxt)

    def _blink_folder(self, d: str) -> str:
        return d + "_BXT" if (os.path.isdir(d + "_BXT") and imaging.list_images(d + "_BXT")) else d

    def _load_blink(self):
        single = self.single()
        v = self.main.viewer_tab
        v.project_folders = []
        for d in self.projects.get(self.proj.currentText(), []):
            d = d[0]
            night = os.path.basename(os.path.dirname(d))[:10]
            v.project_folders.append((f"{night[8:10]}.{night[5:7]}. · {os.path.basename(d)[7:]}",
                                      self._blink_folder(d)))
        v.update_finish()
        if not single:                                   # mehrere/keine Nacht: nichts Fremdes stehen lassen
            if v.folder_row.path():
                v.folder_row.set_path("")
            return
        target = self._blink_folder(single)
        if v.folder_row.path() != target:
            v.folder_row.set_path(target)

    # ---------------------------------------------------------------- kalibrieren & bxt
    def _prep_preview(self):
        """Was passiert mit welcher Nacht? (vor dem Start)"""
        if self.prep_run is not None or self.main.bxt_tab.proc is not None:
            return
        cfg = self.main.cfg
        rows = []
        dirs = self.selected_dirs()
        some_new = any(night_state(d) == "neu" for d in dirs)
        for d in dirs:
            src = siril.calibration_sources(d, cfg.kalibrierung, cfg.night_hour)
            n = len(src["lights"])
            night = os.path.basename(os.path.dirname(d))[:10]
            label = _("{0}.{1}. · {2} · {3} lights").format(night[8:10], night[5:7], os.path.basename(d)[7:], n)
            if src["seestar"]:
                what = _("debayern (seestar)")
            else:
                parts = [(_("darks ✓") if src["darks"] else "<span style='color:#e3a75c'>" + _("ohne darks") + "</span>"),
                         (_("flats ✓") if src["flats"] else "<span style='color:#e3a75c'>" + _("ohne flats") + "</span>")]
                if src["flats"]:
                    parts.append(_("flat-darks ✓") if src["flatdarks"] else (_("bias ✓") if src["bias"] else
                                 "<span style='color:#e3a75c'>" + _("ohne flat-darks/bias") + "</span>"))
                if src["cfa"]:
                    parts.append(_("debayern"))
                what = " · ".join(parts)
            done = (" · <span style='color:#7cc49a'>" + _("schon vorbereitet")
                    + (_(" – wird übersprungen") if some_new else "") + "</span>") if night_state(d) != "neu" else \
                " · <span style='color:#e3a75c'>" + _("neu") + "</span>"
            rows.append(f"<b>{label}</b> – {what}{done}")
        self.prep_info.setText("<br>".join(rows) if rows else _("Keine Nacht gewählt."))
        self.prep_btn.setEnabled(bool(rows))
        self._prep_buttons(bool(rows) and all(_("schon vorbereitet") in r for r in rows))

    def _prep_buttons(self, done: bool):
        """Nur ein Hauptknopf: vorher »starten«, wenn alles vorbereitet ist »weiter«."""
        self.prep_btn.setText(_("nochmal kalibrieren") if done else _("kalibrieren && bxt starten →"))
        self.prep_btn.setObjectName("" if done else "primary")
        self.prep_btn.style().unpolish(self.prep_btn)
        self.prep_btn.style().polish(self.prep_btn)
        self.prep_next.setVisible(done)

    def prep_start(self):
        dirs = self.selected_dirs()
        if not dirs:
            return
        exe = self.main.settings.value("siril/path", "", str) or siril.find_siril()
        if not exe or not os.path.isfile(exe):
            if dialogs.ask(self, _("siril nicht gefunden"), _("Für das Kalibrieren und Debayern wird Siril gebraucht."),
                           ok=_("einstellungen öffnen →")):
                self.main.open_settings()
            return
        if self.use_bxt.isChecked():
            rc = self.main.bxt_tab.rc_row.path()
            if not rc or not os.path.isfile(rc):
                key = dialogs.choose(self, _("rc-astro nicht gefunden"),
                                     _("Für BlurXTerminator wird rc-astro gebraucht. Ohne wird nur kalibriert – "
                                       "das reicht zum Stacken völlig."),
                                     [(_("einstellungen öffnen"), "settings"), (_("ohne bxt weiter →"), "go")])
                if key != "go":
                    if key == "settings":
                        self.main.open_settings()
                    return
                self.use_bxt.setChecked(False)
        old = [d for d in dirs if os.path.isdir(d + "_BXT") and not os.path.isfile(os.path.join(d + "_BXT", ".vorbereitet"))]
        redo = [d for d in dirs if os.path.isfile(os.path.join(d + "_BXT", ".vorbereitet"))]
        if len(redo) < len(dirs):                        # es gibt Neues: nur das, Fertiges bleibt unberührt
            dirs = [d for d in dirs if d not in redo]
            redo = []
        if old and not dialogs.ask(
                self, _("alte bxt-ergebnisse ersetzen"),
                _("Für {0} {1} es BXT-Bilder aus der Zeit, als BXT noch vor dem Kalibrieren lief. Sie werden ersetzt.").format(len(old), _('Nacht gibt') if len(old) == 1 else _('Nächte gibt')),
                note=_("Die alten BXT-Ordner kommen in den Papierkorb. Deine Entscheidungen beim fein Aussortieren "
                "gehen dabei verloren – grob Aussortiertes bleibt draußen."), ok=_("ersetzen")):
            return
        if redo and not dialogs.ask(self, _("noch einmal vorbereiten"),
                                    _("{0} {1} schon kalibriert und mit BXT bearbeitet. Noch einmal?").format(len(redo), _('Nacht ist') if len(redo) == 1 else _('Nächte sind')), ok=_("noch einmal")):
            dirs = [d for d in dirs if d not in redo]
            if not dirs:
                return
        for d in old + redo:
            if d in dirs:
                try:
                    remove_file(d + "_BXT", "trash")
                except Exception as e:
                    self.main.log(_("Alter BXT-Ordner nicht in den Papierkorb: {0}").format(e))
        if self.use_bxt.isEnabled():
            self.main.settings.setValue("prep/bxt", self.use_bxt.isChecked())
        self.main.bxt_tab.save_settings()
        self.prep_exe = exe
        self.prep_queue = list(dirs)
        self.prep_ok = 0
        # ein Paket: Gesamtfortschritt über alle Nächte (Siril + BXT je Bild)
        self.prep_counts = {d: len(imaging.list_images(d)) for d in dirs}
        self.prep_per = 2 if self.use_bxt.isChecked() else 1
        self.prep_total = max(1, sum(self.prep_counts.values()) * self.prep_per)
        self.prep_base = 0
        self.prep_nr = 0
        self.prep_n = len(dirs)
        self.prep_t0 = time.time()
        self.prep_bar.setRange(0, self.prep_total)
        self.prep_bar.setValue(0)
        self.prep_bar.setVisible(True)
        self.prep_next.setVisible(False)
        self.prep_btn.setEnabled(False)
        self.prep_cancel.setEnabled(True)
        self.prep_cancel.setVisible(True)
        self.main.set_busy(True)
        self.main.log(_("── Kalibrieren{0}: {1} {2}").format(_(' & BXT') if self.use_bxt.isChecked() else '', len(dirs), 'Nacht' if len(dirs) == 1 else _('Nächte')))
        self._prep_next()

    def _prep_next(self):
        if not self.prep_queue:
            self._prep_finish()
            return
        d = self.prep_queue.pop(0)
        self.prep_cur = d
        self.prep_nr += 1
        cfg = self.main.cfg
        src = siril.calibration_sources(d, cfg.kalibrierung, cfg.night_hour)
        self.prep_src = src
        self.prep_work = d + "_siril"
        self.prep_kal = d + "_kal"
        shutil.rmtree(self.prep_work, ignore_errors=True)
        shutil.rmtree(self.prep_kal, ignore_errors=True)
        nothing = not (src["seestar"] or src["cfa"] or src["darks"] or src["flats"])
        name = os.path.basename(os.path.dirname(d))[:10] + " · " + os.path.basename(d)[7:]
        if nothing:
            self.main.log(_("{0}: nichts zu kalibrieren – BXT direkt auf den Lights.").format(name))
            self.prep_kal = d
            self._prep_after_siril(True, "")
            return
        self.prep_stage = _("siril kalibriert")
        self._prep_show(0)
        self.prep_run = siril.SirilRun(self.prep_exe, siril.prep_script(src, self.prep_work), self.prep_work, self)
        self.prep_run.line.connect(self._prep_line)
        self.prep_run.progress.connect(self._prep_progress)
        self.prep_run.finished.connect(self._prep_after_siril)
        self.prep_run.start()

    def _prep_line(self, s):
        pass                                            # Details stehen in siril.log

    def _prep_progress(self, v):
        if v >= 0:
            self._prep_show(self.prep_counts.get(self.prep_cur, 0) * min(v, 100) / 100.0)

    def _prep_bxt_progress(self, v):
        if self.prep_cur is not None and self.prep_stage == "bxt":
            self._prep_show(self.prep_counts.get(self.prep_cur, 0) + v)

    def _prep_show(self, within: float):
        """within = erledigte Einheiten in der laufenden Nacht (Siril-Bilder, dann BXT-Bilder)."""
        done = self.prep_base + within
        self.prep_bar.setValue(int(done))
        d = self.prep_cur or ""
        night = os.path.basename(os.path.dirname(d))[:10]
        label = f"{night[8:10]}.{night[5:7]}. · {os.path.basename(d)[7:]}"
        pct = 100.0 * done / self.prep_total
        el = time.time() - self.prep_t0
        eta = ""
        if done >= 1 and el > 10:
            rest = el / done * (self.prep_total - done)
            eta = _(" · noch etwa {0} min").format(max(1, round(rest / 60))) if rest >= 60 else _(" · gleich fertig")
        n = self.prep_counts.get(d, 0)
        step = _("bxt · bild {0} von {1}").format(min(int(within) - n + 1, n), n) if self.prep_stage == "bxt" else \
            _("{0} · {1} bilder").format(self.prep_stage, n)
        self.prep_status.setText(_("nacht {0} von {1} ({2}) · {3} · insgesamt {4:.0f} %{5}").format(self.prep_nr, self.prep_n, label, step, pct, eta))


    def _prep_after_siril(self, ok, msg):
        self.prep_run = None
        d = self.prep_cur
        if not ok:
            self.main.log(_("Siril-Fehler bei {0}: {1}").format(d, msg))
            show_status(self.prep_status, _("✖ siril: {0}").format(msg))
            self.prep_queue = []
            self._prep_finish(failed=True)
            return
        if self.prep_kal != d:
            pattern = "light_*.fit" if self.prep_src["seestar"] else "pp_light_*.fit"
            n = siril.rename_by_date(os.path.join(self.prep_work, pattern), self.prep_src["lights"], self.prep_kal)
            shutil.rmtree(self.prep_work, ignore_errors=True)
            self.main.log(_("{0} Bilder kalibriert: {1}").format(n, self.prep_kal))
        if self.use_bxt.isChecked():
            self.prep_stage = "bxt"
            self._prep_show(self.prep_counts.get(d, 0))
            self.main.bxt_tab.set_source(self.prep_kal, d + "_BXT")
            self.main.bxt_tab.start()
        else:
            self._prep_bxt_ended(True, direct=True)

    def _prep_bxt_ended(self, ok, direct=False):
        d = self.prep_cur
        if d is None:
            return
        out = d + "_BXT"
        if direct and self.prep_kal != d:
            os.replace(self.prep_kal, out)
        elif self.prep_kal != d and ok:
            shutil.rmtree(self.prep_kal, ignore_errors=True)
        if ok or direct:
            try:
                open(os.path.join(out, ".vorbereitet"), "w").write("kalibriert" + (" + bxt" if not direct else ""))
            except OSError:
                pass
            self.prep_ok += 1
        self.prep_base += self.prep_counts.get(d, 0) * self.prep_per
        if self.main.bxt_tab.cancelled:
            self.prep_queue = []
        if not ok and not direct:
            self.prep_queue = []
            self._prep_finish(failed=True)
            return
        QTimer.singleShot(300, self._prep_next)

    def prep_abort(self):
        self.prep_queue = []
        if self.prep_run is not None:
            self.prep_run.cancel()
        elif self.main.bxt_tab.proc is not None:
            self.main.bxt_tab.cancel()

    def _prep_finish(self, failed=False):
        self.prep_cur = None
        self.prep_bar.setVisible(False)
        mins = (time.time() - getattr(self, "prep_t0", time.time())) / 60
        self.prep_btn.setEnabled(True)
        self.prep_cancel.setEnabled(False)
        self.prep_cancel.setVisible(False)
        self.main.set_busy(False)
        txt = _("{0} {1} vorbereitet").format(self.prep_ok, _('nacht') if self.prep_ok == 1 else _('nächte'))
        if failed:
            txt = _("✖ abgebrochen – ") + txt
        else:
            txt = _("✔ fertig nach {0} min – ").format(max(1, round(mins))) + txt + _(" – weiter mit »fein aussortieren«")
            self.s_bxt.set_state("done")
        self.prep_status.setText(txt)
        self.main.notify(_("kalibrieren & bxt"), txt.lstrip("✔✖ "))
        self.prep_run = None
        self._prep_preview()                    # zeigt »schon vorbereitet« und schaltet auf »weiter«
        self.main.log(txt)
        self.main.notify(_("kalibrieren & bxt"), txt)
        self._apply_tools()

    # ---------------------------------------------------------------- Navigation
    def _sum(self, step, text, state):
        step.set_subtitle(text)
        step.set_state(state)

    def go(self, i: int):
        if i == 4:                                      # stacken nimmt die vorbereiteten Bilder direkt
            self.steps.select(self.stack.currentIndex(), emit=False)
            self._load_blink()                          # Vormerkungen aller Nächte kennen
            self.main.viewer_tab.go_stack()             # vorgemerkte vorher in den Papierkorb
            return
        self.steps.select(i, emit=False)
        self.stack.setCurrentIndex(i)
        self.main.settings.setValue("ui/sichten_step2", i)
        if i == 3:
            self._blink_target()
            self._load_blink()

    def open_folder(self, folder: str):
        """Aus »holen«: Projekt und Nacht passend zum Ordner wählen."""
        self.reload()
        for obj, entries in self.projects.items():
            for ld, _x, _x in entries:
                if os.path.realpath(ld) == os.path.realpath(folder):
                    self.proj.setCurrentIndex(self.proj.findText(obj))
                    self.night.setCurrentIndex(self.night.findData(ld))
                    return True
        return False
