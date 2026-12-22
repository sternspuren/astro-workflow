# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase »holen«: Quellen, Prüfen & Entpacken, Erkennen & Zuordnen, Ablegen."""
from __future__ import annotations

import plat
from i18n import _, spaced

import dialogs
import hashlib
import os
import shutil
import time

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (QApplication, QDialog, QGridLayout, QMenu, QTableWidgetSelectionRange, QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QProgressBar, QPushButton,
                               QSizePolicy, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import bgqueue
import dedup
import ingest
import nas
from widgets import StepList, hint, reveal_in_finder
from workers import UnzipWorker, file_hash, human_size, remove_file

SKIP = "__skip__"
CALIB = "__calib__"


def _h(text: str, kind: str = "h1") -> QLabel:
    lab = QLabel(text)
    lab.setObjectName(kind)
    return lab


def _lead(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("lead")
    lab.setWordWrap(True)
    return lab


def _set_state(label: QLabel, text: str, state: str = ""):
    label.setText(text)
    label.setProperty("state", state)
    label.style().unpolish(label)
    label.style().polish(label)


# =================================================================================
# Hintergrundarbeiten
# =================================================================================
class ScanWorker(QObject):
    progress = Signal(int, int, str)
    finished = Signal(object, object)     # frames, other files

    def __init__(self, folders: list[str], night_hour: int, skip_paths: set[str]):
        super().__init__()
        self.folders = folders
        self.night_hour = night_hour
        self.skip = skip_paths
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        images, other = ingest.find_files([f for f in self.folders if f and os.path.isdir(f)])
        images = [p for p in images if p not in self.skip]
        other = [p for p in other if p not in self.skip and not p.lower().endswith(".zip")]
        frames = []
        n = len(images)
        for i, p in enumerate(images, 1):
            if self._cancel:
                break
            frames.append(ingest.describe(p, self.night_hour))
            if i % 10 == 0 or i == n:
                self.progress.emit(i, n, os.path.basename(p))
        self.finished.emit(frames, other)


class CheckWorker(QObject):
    finished = Signal()
    progress = Signal(int, int)

    def __init__(self, groups, rohdaten: str = "", exclude: list | None = None, night_hour: int = 12):
        super().__init__()
        self.groups = groups
        self.rohdaten, self.exclude, self.night_hour = rohdaten, exclude or [], night_hour

    def run(self):
        ingest.check_groups(self.groups)
        index = {}
        if self.rohdaten and nas.probe(self.rohdaten, timeout=4.0) == nas.OK:
            try:
                index = dedup.update_index(self.rohdaten, self.exclude, self.night_hour,
                                           lambda i, n: self.progress.emit(i, n))
            except Exception:
                index = {}
        dedup.mark_duplicates(self.groups, index)
        self.finished.emit()


class PlaceWorker(QObject):
    """Schritt 1 des Ablegens (im Vordergrund): alles, was schnell geht.

    * Quelle liegt auf dem Mac (entpacktes ZIP): sofort in den Arbeitsvorrat kopieren,
      der Upload in die Rohdaten läuft danach im Hintergrund.
    * Quelle liegt schon auf dem NAS, Rohdaten auf demselben Laufwerk: sofort in die Rohdaten
      verschieben (dauert nichts), das Herunterladen in den Arbeitsvorrat läuft im Hintergrund.
    * sonst: komplett im Hintergrund.
    Gelöscht wird hier nur bei einem echten Verschieben innerhalb des NAS.
    """
    progress = Signal(int, int, str)
    log = Signal(str)
    finished = Signal(dict)

    def __init__(self, jobs: list[tuple[str, str, bool, str | None]]):
        super().__init__()
        self.jobs = jobs               # (quelle, zielordner rohdaten, quelle danach entfernen, ordner arbeitsvorrat)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        res = {"placed": 0, "already": 0, "conflict": 0, "errors": 0, "bytes": 0, "cancelled": False,
               "local": 0, "local_errors": 0, "bg": [], "local_bytes": 0}
        n = len(self.jobs)
        for i, (src, dst_dir, remove_src, local_dir) in enumerate(self.jobs, 1):
            if self._cancel:
                res["cancelled"] = True
                self.log.emit(_("Ablegen abgebrochen – der Rest bleibt, wo er ist."))
                break
            name = os.path.basename(src)
            self.progress.emit(i - 1, n, name)
            try:
                if local_dir and ingest.same_device(src, local_dir):
                    try:
                        bgqueue.to_local(src, local_dir)
                        res["local"] += 1
                        res["local_bytes"] += os.path.getsize(src)
                    except Exception as e:
                        res["local_errors"] += 1
                        self.log.emit(_("Arbeitsvorrat: {0} nicht kopiert ({1}) – Rohdaten werden trotzdem abgelegt.").format(name, e))
                    res["bg"].append({"op": "up", "src": src, "dst_dir": dst_dir, "remove": remove_src,
                                      "local_dir": local_dir})
                elif remove_src and ingest.same_device(src, dst_dir):
                    size = os.path.getsize(src)
                    st = bgqueue.to_rohdaten(src, dst_dir, True)
                    if st == "conflict":
                        res["conflict"] += 1
                        self.log.emit(_("KONFLIKT – andere Datei gleichen Namens in den Rohdaten, Quelle bleibt: {0}").format(name))
                        continue
                    res["already" if st == "already" else "placed"] += 1
                    res["bytes"] += size
                    if local_dir:
                        res["bg"].append({"op": "down", "src": os.path.join(dst_dir, name), "local_dir": local_dir})
                else:
                    res["bg"].append({"op": "both" if local_dir else "up", "src": src, "dst_dir": dst_dir,
                                      "remove": remove_src, "local_dir": local_dir})
            except Exception as e:
                res["errors"] += 1
                self.log.emit(_("FEHLER bei {0}: {1}").format(name, e))
        self.progress.emit(n, n, "")
        self.finished.emit(res)


# =================================================================================
# Rückfrage vor dem Ablegen
# =================================================================================
class ConfirmDialog(dialogs.Dialog):
    """Rückfrage vor dem Ablegen: Ziele als Tabelle, Pfade einzeilig, Breite passt sich an."""

    def __init__(self, parent, title: str, summary: str, rows: list[tuple[str, str, str, str, str]],
                 note: str, ok_text: str):
        card = QFrame()
        card.setObjectName("card")
        g = QGridLayout(card)
        g.setContentsMargins(16, 12, 16, 12)
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(10)
        path_font = QFont(plat.mono_font())
        path_font.setStyleHint(QFont.Monospace)
        path_font.setPointSize(12)
        fm = QFontMetrics(path_font)
        screen = (parent.screen() if parent else QApplication.primaryScreen()).availableGeometry()
        max_path_w = int(screen.width() * 0.8) - 420
        widest = 0
        r = 0
        for name, where, path, size, warn in rows:
            n = QLabel(f"→ {name}")
            n.setStyleSheet("font-weight: 500;")
            w = QLabel(where)
            w.setObjectName("hint")
            p = QLabel()
            p.setFont(path_font)
            p.setTextInteractionFlags(Qt.TextSelectableByMouse)
            full = path.rstrip("/") + "/"
            shown = fm.elidedText(full, Qt.ElideMiddle, max_path_w)
            p.setText(shown)
            if shown != full:
                p.setToolTip(full)
            widest = max(widest, fm.horizontalAdvance(shown))
            sz = QLabel(size)
            sz.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            g.addWidget(n, r, 0)
            g.addWidget(w, r, 1)
            g.addWidget(p, r, 2)
            g.addWidget(sz, r, 3)
            r += 1
            if warn:
                wl = QLabel("⚠ " + warn)
                wl.setObjectName("status")
                wl.setProperty("state", "warn")
                g.addWidget(wl, r, 2, 1, 2)
                r += 1
        g.setColumnStretch(2, 1)
        super().__init__(parent, title, "", content=card, note=note,
                         buttons=[("abbrechen", "no"), (ok_text, "yes")])
        s = QLabel(summary)
        s.setStyleSheet("color: #e3a75c; font-size: 15px;")
        self.layout().insertWidget(1, s)
        self.setMinimumWidth(min(max(560, widest + 380), screen.width() - 40))
        self.adjustSize()

    def exec(self):
        return self.run() == "yes"


# =================================================================================
# Die Phase
# =================================================================================
class HolenPage(QWidget):
    sources_ready = Signal(object)

    def __init__(self, main):
        super().__init__()
        self._eingang = ([], [], [])        # zuletzt gelesener Stand des Eingangs
        self._eingang_state = ""
        self.sources_ready.connect(self._sources_ready)
        self.main = main
        self.extra: list[str] = []           # zusätzliche Ordner und ZIPs
        self.extracted: dict[str, str] = {}  # zip → entpackter Ordner
        self.frames = []
        self.other = []
        self.groups: list[ingest.Group] = []
        self.thread = None
        self.worker = None
        self._old_threads = []
        self.result_folders: list[str] = []
        self.setAcceptDrops(True)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.steps = StepList(_("holen"))
        self.s_src = self.steps.add_step(_("1 · quellen wählen"))
        self.s_zip = self.steps.add_step(_("2 · prüfen & entpacken"))
        self.s_scan = self.steps.add_step(_("3 · erkennen & zuordnen"))
        self.s_put = self.steps.add_step(_("4 · ablegen"))
        self.auto = QCheckBox(_("beim start eingang prüfen"))
        self.auto.setChecked(main.cfg.scan_on_start)
        self.auto.toggled.connect(lambda v: main.settings.setValue("rules/scan_on_start", v))
        self.auto.setStyleSheet("color: #9aa3af; font-size: 12px;")
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color: #222c38;")
        self.steps.footer.addWidget(line)
        self.reset_btn = QPushButton(_("↺  neu beginnen"))
        self.reset_btn.setToolTip(_("Alles aus dem letzten Import vergessen und mit einem leeren »holen« starten. "
                                  "Dateien in Eingang und Rohdaten bleiben unberührt."))
        self.reset_btn.clicked.connect(self.reset)
        self.steps.footer.addWidget(self.reset_btn)
        self.steps.footer.addWidget(self.auto)
        outer.addWidget(self.steps)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self.build_sources())
        self.stack.addWidget(self.build_unzip())
        self.stack.addWidget(self.build_assign())
        self.stack.addWidget(self.build_place())
        self.steps.selected.connect(self.go)
        self.steps.select(0)
        self.refresh_sources()

    # ------------------------------------------------------------------ Navigation
    def go(self, i: int):
        self.steps.select(i, emit=False)
        self.stack.setCurrentIndex(i)
        if i == 1:
            self.refresh_zips()
        elif i == 2 and not self.groups and not self.busy():
            self.start_scan()

    def reset(self):
        """Neuer Import: Anzeige leeren – an Dateien in Eingang und Rohdaten ändert sich nichts."""
        if self.busy():
            dialogs.info(self, _("läuft gerade"), _("Erst warten, bis Entpacken, Erkennen oder Ablegen fertig ist."))
            return
        has = self.extra or self.extracted or self.groups or self.result_list.count()
        if has and not dialogs.ask(self, _("neu beginnen"),
                                   _("Die Anzeige von »holen« wird geleert: zusätzliche Quellen, entpackte ZIPs, "
                                   "Zuordnungen und Ergebnisse."),
                                   note=_("Dateien im Eingang und in den Rohdaten bleiben, wie sie sind. Ein Ablegen, "
                                        "das noch im Hintergrund läuft, geht weiter. Entpackte Kopien von ZIPs werden "
                                        "gelöscht – die ZIP-Dateien selbst bleiben."), ok=_("neu beginnen")):
            return
        for _z, folder in self.extracted.items():
            shutil.rmtree(folder, ignore_errors=True)
        self.extra, self.extracted = [], {}
        self.frames, self.other, self.groups = [], [], []
        self.result_folders, self._light_dirs = [], []
        self._dup_skip, self._index_add = [], []
        for tbl in (self.table, self.zip_table):
            tbl.setRowCount(0)
        self.tree.clear()
        self.result_list.clear()
        for bar in (self.scan_bar, self.put_bar):
            bar.setValue(0)
            bar.setVisible(False)
        for lab in (self.scan_status, self.put_status, self.zip_status):
            lab.setText("")
        self.force_dups.setChecked(False)
        for s, sub in ((self.s_zip, ""), (self.s_scan, ""), (self.s_put, "")):
            s.set_state("open")
            s.set_subtitle(sub)
        self.put_btn.setEnabled(False)
        self.main.log(_("holen: neu begonnen."))
        self.main.reset_phases()
        self.refresh_sources()
        self.go(0)

    def busy(self) -> bool:
        return self.thread is not None and self.thread.isRunning()

    def _start(self, worker, on_finish):
        if self.thread is not None:
            self._old_threads.append((self.thread, self.worker))   # erst freigeben, wenn er wirklich endet
        self.thread = QThread()
        self.worker = worker
        worker.moveToThread(self.thread)
        self.thread.started.connect(worker.run)
        worker.finished.connect(on_finish)
        worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self._cleanup_thread)
        self.main.set_busy(True)
        self.thread.start()

    def _cleanup_thread(self):
        # Eine verspätete Fertig-Meldung eines früheren Vorgangs darf den gerade gestarteten
        # nicht abräumen: nur freigeben, was wirklich beendet ist.
        self._old_threads = [(t, w) for t, w in self._old_threads if not t.isFinished()]
        if self.thread is not None and not self.thread.isFinished() and not self.thread.wait(200):
            return
        self.main.set_busy(False)
        self.thread = None

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p and (os.path.isdir(p) or p.lower().endswith((".zip",) + ingest.IMAGE_EXT)) and p not in self.extra:
                self.extra.append(p)
        self.refresh_sources()

    # ------------------------------------------------------------------ 1 · Quellen
    def build_sources(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(14)
        v.addWidget(_h(_("quellen wählen")))
        v.addWidget(_lead(_("Neue Aufnahmen kommen aus dem überwachten Eingang auf dem NAS. Zusätzlich kannst du "
                          "ZIP-Dateien oder Ordner hierher ziehen.")))

        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(16, 14, 16, 14)
        top = QHBoxLayout()
        lab = QLabel(spaced(_("eingang")))
        lab.setObjectName("gesperrt")
        top.addWidget(lab)
        top.addStretch(1)
        self.in_state = QLabel("")
        self.in_state.setObjectName("status")
        top.addWidget(self.in_state)
        cv.addLayout(top)
        self.in_path = QLabel("")
        self.in_path.setStyleSheet("font-size: 15px;")
        cv.addWidget(self.in_path)
        self.in_count = QLabel("")
        self.in_count.setObjectName("hint")
        cv.addWidget(self.in_count)
        row = QHBoxLayout()
        for text, fn in ((_("neu einlesen"), self.refresh_sources), (_("im finder"), lambda: reveal_in_finder(self.main.cfg.eingang)),
                         (_("ändern …"), self.main.open_settings)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        cv.addLayout(row)
        v.addWidget(card)

        extra = QFrame()
        extra.setObjectName("cardDashed")
        ev = QVBoxLayout(extra)
        ev.setContentsMargins(16, 14, 16, 14)
        ev.addWidget(QLabel(_("weitere quellen")))
        ev.addWidget(hint(_("ZIP-Dateien (z. B. von Starfront), Ordner oder einzelne Dateien hierher ziehen.")))
        self.extra_list = QListWidget()
        self.extra_list.setMaximumHeight(140)
        ev.addWidget(self.extra_list)
        row2 = QHBoxLayout()
        b1 = QPushButton(_("+ zip-datei"))
        b1.clicked.connect(self.add_zip)
        b2 = QPushButton(_("+ ordner"))
        b2.clicked.connect(self.add_folder)
        b3 = QPushButton(_("entfernen"))
        b3.clicked.connect(self.remove_extra)
        for b in (b1, b2, b3):
            row2.addWidget(b)
        row2.addStretch(1)
        ev.addLayout(row2)
        v.addWidget(extra)

        v.addStretch(1)
        nav = QHBoxLayout()
        nav.addStretch(1)
        self.src_next = QPushButton(_("weiter: prüfen && entpacken →"))
        self.src_next.setObjectName("primary")
        self.src_next.clicked.connect(lambda: self.go(1))
        nav.addWidget(self.src_next)
        v.addLayout(nav)
        return w

    def add_zip(self):
        paths, _x = QFileDialog.getOpenFileNames(self, _("ZIP-Dateien wählen"), plat.std_dir("downloads"),
                                                _("ZIP-Archive (*.zip)"))
        for p in paths:
            if p not in self.extra:
                self.extra.append(p)
        self.refresh_sources()

    def add_folder(self):
        p = QFileDialog.getExistingDirectory(self, _("Ordner wählen"), os.path.expanduser("~"))
        if p and p not in self.extra:
            self.extra.append(p)
        self.refresh_sources()

    def remove_extra(self):
        for it in self.extra_list.selectedItems():
            p = it.data(Qt.UserRole)
            if p in self.extra:
                self.extra.remove(p)
        self.refresh_sources()

    def eingang_files(self):
        """Zuletzt gelesener Stand – liest selbst nie vom Netzlaufwerk."""
        return self._eingang

    @staticmethod
    def _read_eingang(e: str):
        images, other = ingest.find_files([e])
        zips = [p for p in other if p.lower().endswith(".zip")]
        other = [p for p in other if not p.lower().endswith(".zip")]
        size = 0
        for p in images + zips:
            try:
                size += os.path.getsize(p)
            except OSError:
                pass
        return images, zips, other, size

    def refresh_sources(self):
        """Eingang im Hintergrund lesen – ein hängendes NAS blockiert die Oberfläche nicht."""
        e = self.main.cfg.eingang
        self.in_path.setText(e or _("noch nicht festgelegt – bitte in den einstellungen wählen"))
        self._render_extra()
        if not e:
            _set_state(self.in_state, _("nicht festgelegt"), _("warn"))
            self.in_count.setText("")
            self._eingang = ([], [], [])
            self._after_sources()
            return
        _set_state(self.in_state, _("prüfe verbindung …"), "")
        self.in_count.setText("")
        self._probe_token = object()
        token = self._probe_token

        def work():
            state = nas.probe(e, timeout=4.0)
            if state != nas.OK:
                return token, state, None
            return token, state, self._read_eingang(e)
        nas.run_in_background(work, self.sources_ready)

    def _sources_ready(self, res):
        if isinstance(res, Exception):
            _set_state(self.in_state, _("fehler beim lesen"), _("error"))
            self.in_count.setText(str(res))
            return
        token, state, data = res
        if token is not getattr(self, "_probe_token", None):
            return                      # veraltete Antwort
        self._eingang_state = state
        if state != nas.OK:
            _set_state(self.in_state, _("nicht erreichbar") if state == nas.MISSING else _("antwortet nicht"), _("error"))
            self.in_count.setText(nas.text(state).capitalize() + _("\nZusätzliche Quellen (ZIP, Ordner) kannst du trotzdem nutzen."))
            self._eingang = ([], [], [])
        else:
            images, zips, other, size = data
            self._eingang = (images, zips, other)
            _set_state(self.in_state, _("✓ wird überwacht"), _("ok"))
            parts = [_("{0} bilder").format(len(images))]
            if zips:
                parts.append(_("{0} zip-dateien").format(len(zips)))
            if other:
                parts.append(_("{0} sonstige").format(len(other)))
            self.in_count.setText(" · ".join(parts) + f" · {human_size(size)}")
        self._after_sources()

    def _render_extra(self):
        self.extra_list.clear()
        for p in self.extra:
            it = QListWidgetItem((_("zip · ") if p.lower().endswith(".zip") else _("ordner · ") if os.path.isdir(p) else _("datei · "))
                                 + p)
            it.setData(Qt.UserRole, p)
            self.extra_list.addItem(it)

    def _after_sources(self):
        n_imgs = len(self.eingang_files()[0])
        self.s_src.set_subtitle(_("eingang: {0} bilder").format(n_imgs) + (_(" · {0} weitere").format(len(self.extra)) if self.extra else ""))
        self.s_src.set_state("done" if (n_imgs or self.extra) else "open")
        self.groups = []      # neu erkennen, wenn sich Quellen ändern
        self.s_scan.set_state("open")

    def all_zips(self) -> list[str]:
        return self.eingang_files()[1] + [p for p in self.extra if p.lower().endswith(".zip")]

    # ------------------------------------------------------------------ 2 · Entpacken
    def build_unzip(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(14)
        v.addWidget(_h(_("prüfen & entpacken")))
        v.addWidget(_lead(_("ZIP-Dateien werden in den Arbeitsordner entpackt. Dabei wird die Prüfsumme jeder Datei "
                          "kontrolliert – erst wenn hier alles grün ist, die Aufnahmen im Teleskop löschen.")))
        self.zip_table = QTableWidget(0, 3)
        self.zip_table.setHorizontalHeaderLabels([_("zip-datei"), _("größe"), _("zustand")])
        self.zip_table.verticalHeader().setVisible(False)
        self.zip_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.zip_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.zip_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.zip_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        v.addWidget(self.zip_table, 1)
        self.zip_bar = QProgressBar()
        self.zip_bar.setVisible(False)
        v.addWidget(self.zip_bar)
        self.zip_status = QLabel("")
        self.zip_status.setObjectName("status")
        v.addWidget(self.zip_status)
        nav = QHBoxLayout()
        self.zip_btn = QPushButton(_("entpacken && prüfen"))
        self.zip_btn.clicked.connect(self.start_unzip)
        nav.addWidget(self.zip_btn)
        nav.addStretch(1)
        nxt = QPushButton(_("weiter: erkennen && zuordnen →"))
        nxt.setObjectName("primary")
        nxt.clicked.connect(lambda: self.go(2))
        nav.addWidget(nxt)
        v.addLayout(nav)
        return w

    def refresh_zips(self):
        zips = self.all_zips()
        self.zip_table.setRowCount(len(zips))
        for r, z in enumerate(zips):
            self.zip_table.setItem(r, 0, QTableWidgetItem(os.path.basename(z)))
            self.zip_table.setItem(r, 1, QTableWidgetItem(human_size(os.path.getsize(z)) if os.path.exists(z) else "–"))
            state = _("✓ entpackt, prüfsummen ok") if z in self.extracted else _("○ noch nicht entpackt")
            self.zip_table.setItem(r, 2, QTableWidgetItem(state))
        todo = [z for z in zips if z not in self.extracted]
        self.zip_btn.setEnabled(bool(todo) and not self.busy())
        if not zips:
            _set_state(self.zip_status, _("Keine ZIP-Dateien – dieser Schritt entfällt."), "")
            self.s_zip.set_state("skip")
        elif not todo:
            _set_state(self.zip_status, _("✓ {0} ZIP-Dateien entpackt, alle Prüfsummen in Ordnung.").format(len(zips)), _("ok"))
            self.s_zip.set_state("done")
        self.s_zip.set_subtitle(_("{0} zip").format(len(zips)) if zips else _("keine zip-dateien"))

    def start_unzip(self):
        todo = [z for z in self.all_zips() if z not in self.extracted]
        if not todo:
            return
        self._zip_queue = todo
        self.zip_btn.setEnabled(False)
        self.zip_bar.setVisible(True)
        self._next_zip()

    def _next_zip(self):
        if not self._zip_queue:
            self.refresh_zips()
            self.groups = []
            return
        z = self._zip_queue.pop(0)
        dest = os.path.join(self.main.cfg.arbeit, "_entpackt", os.path.splitext(os.path.basename(z))[0])
        self.main.log(_("── Entpacken: {0}").format(z))
        self._cur_zip = (z, dest)
        w = UnzipWorker(z, dest, False)
        w.progress.connect(self._zip_progress)
        w.log.connect(self.main.log)
        self._start(w, self._zip_finished)

    def _zip_progress(self, i, n, name):
        self.zip_bar.setMaximum(max(n, 1))
        self.zip_bar.setValue(i)
        self.zip_status.setText(_("{0}: {1} von {2}").format(os.path.basename(self._cur_zip[0]), i, n))

    def _zip_finished(self, ok, folder):
        z, dest = self._cur_zip
        if ok:
            self.extracted[z] = dest
        else:
            _set_state(self.zip_status, _("✖ {0} ist beschädigt – Aufnahmen im Teleskop bitte noch nicht löschen. Details im Protokoll.").format(os.path.basename(z)), _("error"))
            self._zip_queue = []
        # nächste ZIP, sobald der Thread beendet ist
        if self.thread is not None:
            self.thread.finished.connect(self._next_zip)
        else:
            self._next_zip()

    # ------------------------------------------------------------------ 3 · Erkennen & zuordnen
    def build_assign(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        center = QWidget()
        v = QVBoxLayout(center)
        v.setContentsMargins(28, 22, 22, 22)
        v.setSpacing(12)
        v.addWidget(_h(_("erkennen & zuordnen")))
        v.addWidget(_lead(_("Die App liest den FITS-Kopf jeder Datei und bildet Gruppen. Du prüfst nur noch, ob die "
                          "Zuordnung stimmt. Mehrere Zeilen markieren (⇧ / ⌘) und eine davon umstellen – "
                          "dann gilt die Wahl für alle markierten.")))
        self.scan_bar = QProgressBar()
        self.scan_bar.setVisible(False)
        v.addWidget(self.scan_bar)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([_("objekt"), _("gerät"), _("nacht"), _("typ"), _("anzahl"), _("kommt zu · hinweis")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.setWordWrap(True)
        hh = self.table.horizontalHeader()
        for c, mode in enumerate([QHeaderView.ResizeToContents, QHeaderView.ResizeToContents,
                                  QHeaderView.ResizeToContents, QHeaderView.ResizeToContents,
                                  QHeaderView.ResizeToContents, QHeaderView.Stretch]):
            hh.setSectionResizeMode(c, mode)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.verticalHeader().setDefaultSectionSize(46)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.scan_status = QLabel("")
        self.scan_status.setObjectName("hint")
        row.addWidget(self.scan_status, 1)
        self.bulk_btn = QPushButton(_("markierte zuordnen …"))
        self.bulk_btn.setVisible(False)
        self.bulk_btn.clicked.connect(self._bulk_menu)
        row.addWidget(self.bulk_btn)
        rescan = QPushButton(_("neu erkennen"))
        rescan.clicked.connect(self.start_scan)
        row.addWidget(rescan)
        v.addLayout(row)
        h.addWidget(center, 1)

        side = QFrame()
        side.setObjectName("panel")
        side.setFixedWidth(360)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(20, 22, 20, 20)
        sv.setSpacing(10)
        lab = QLabel(spaced(_("vorschau")))
        lab.setObjectName("gesperrt")
        sv.addWidget(lab)
        sv.addWidget(_h(_("so wird abgelegt"), "h2"))
        self.space_label = QLabel("")
        self.space_label.setObjectName("hint")
        self.space_label.setWordWrap(True)
        sv.addWidget(self.space_label)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        sv.addWidget(self.tree, 1)
        sv.addWidget(QLabel(_("originale im eingang")))
        self.mode = QComboBox()
        self.mode.addItems([_("verschieben – eingang wird leer"), _("kopieren – eingang behalten")])
        self.mode.setCurrentIndex(self.main.settings.value("holen/mode", 0, int))
        sv.addWidget(self.mode)
        self.trash_zip = QCheckBox(_("zip-dateien danach in den papierkorb"))
        self.trash_zip.setChecked(self.main.settings.value("holen/trash_zip", True, bool))
        sv.addWidget(self.trash_zip)
        self.force_dups = QCheckBox(_("dubletten trotzdem ablegen"))
        self.force_dups.setToolTip(_("Bilder, die es schon in den Rohdaten gibt, trotzdem noch einmal ablegen"))
        self.force_dups.toggled.connect(self._force_toggled)
        self.workcopy = QCheckBox(_("objekte auch in den arbeitsvorrat kopieren"))
        self.workcopy.setChecked(self.main.settings.value("holen/workcopy", True, bool))
        self.workcopy.setToolTip(_("Lights und Flats der Objekte zusätzlich lokal auf den Mac kopieren, damit sichten "
                                 "und stacken ohne Netzwerk laufen. Darks und Bias bleiben in der Bibliothek."))
        self.workcopy.toggled.connect(lambda _v: self.update_tree())
        sv.addWidget(self.workcopy)
        sv.addWidget(self.force_dups)
        sv.addWidget(hint(_("Erinnerung: Aufnahmen im Seestar erst löschen, wenn hier alles grün ist.")))
        self.put_btn = QPushButton(_("ablegen →"))
        self.put_btn.setObjectName("primary")
        self.put_btn.clicked.connect(self.start_place)
        sv.addWidget(self.put_btn)
        h.addWidget(side)
        return w

    def scan_folders(self) -> list[str]:
        folders = []
        e = self.main.cfg.eingang
        if e and (self._eingang_state or nas.probe(e, timeout=4.0)) == nas.OK:
            folders.append(e)
        folders += [p for p in self.extra if os.path.isdir(p)]
        folders += list(self.extracted.values())
        return folders

    def start_scan(self):
        if self.busy():
            return
        folders = self.scan_folders()
        single_files = [p for p in self.extra if os.path.isfile(p) and p.lower().endswith(ingest.IMAGE_EXT)]
        if not folders and not single_files:
            if self.main.cfg.eingang and self._eingang_state in (nas.MISSING, nas.TIMEOUT):
                self.scan_status.setText(_("Eingang {0}. Du kannst ZIP-Dateien oder Ordner unter »quellen wählen« hinzufügen.").format(nas.text(self._eingang_state)))
            else:
                self.scan_status.setText(_("Keine Quellen – bitte Eingang in den Einstellungen festlegen oder Dateien hinzufügen."))
            return
        self.table.setRowCount(0)
        self.tree.clear()
        self.scan_bar.setVisible(True)
        self.scan_bar.setValue(0)
        self.scan_status.setText(_("Lese FITS-Köpfe …"))
        self.put_btn.setEnabled(False)
        self._single_files = single_files
        w = ScanWorker(folders, self.main.cfg.night_hour, set())
        w.progress.connect(self._scan_progress)
        self._start(w, self._scan_done)

    def _scan_progress(self, i, n, name):
        self.scan_bar.setMaximum(max(n, 1))
        self.scan_bar.setValue(i)
        self.scan_status.setText(_("Lese FITS-Köpfe … {0} von {1}").format(i, n))

    def _scan_done(self, frames, other):
        frames = list(frames) + [ingest.describe(p, self.main.cfg.night_hour) for p in self._single_files]
        self.frames, self.other = frames, list(other)
        self.groups = ingest.build_groups(frames)
        ingest.assign_targets(self.groups, self.main.cfg.rohdaten)
        self.scan_status.setText(_("Prüfe Kalibrierbilder …"))
        self.fill_table()
        # Kalibrierprüfung (liest Bilddaten) im Hintergrund, sobald der Scan-Thread fertig ist
        if self.thread is not None:
            self.thread.finished.connect(self._start_check)
        else:
            self._start_check()

    def _start_check(self):
        if not self.groups:
            self.scan_bar.setVisible(False)
            self._update_scan_summary()
            return
        cfg = self.main.cfg
        w = CheckWorker(self.groups, cfg.rohdaten, [cfg.eingang, cfg.arbeit] + list(self.extracted.values()),
                        cfg.night_hour)
        w.progress.connect(lambda i, n: self.scan_status.setText(
            _("Dublettenprüfung: erstes Verzeichnis der Rohdaten … {0} von {1} köpfen gelesen").format(i, n)))
        self._start(w, self._check_done)

    def _check_done(self):
        self.scan_bar.setVisible(False)
        for g in self.groups:                          # ganz vorhanden → nicht noch einmal ablegen
            if g.dups and len(g.dups) == g.count and g.target != SKIP:
                g.target = SKIP
                g.auto_skipped = True
        self.fill_table()
        self._update_scan_summary()

    def _update_scan_summary(self):
        n_files = sum(g.count for g in self.groups)
        n_hint = sum(1 for g in self.groups if g.hints)
        errs = [f for f in self.frames if f.error]
        txt = _("{0} gruppen · {1} bilder").format(len(self.groups), n_files)
        if n_hint:
            txt += _(" · {0} mit hinweis").format(n_hint)
        n_dup = sum(len(getattr(g, "dups", [])) for g in self.groups)
        if n_dup:
            txt += _(" · {0} schon in den rohdaten").format(n_dup)
            if n_dup == n_files:
                txt += _(" – nichts neues. rechts unten »eingang aufräumen →« räumt zip-dateien und dubletten weg.")
        if errs:
            txt += _(" · {0} nicht lesbar").format(len(errs))
        if self.other:
            txt += _(" · {0} sonstige dateien bleiben liegen").format(len(self.other))
        self.scan_status.setText(txt)
        self.s_scan.set_subtitle(_("{0} gruppen").format(len(self.groups)) + (_(" · {0} hinweise").format(n_hint) if n_hint else ""))
        self.s_scan.set_state("done" if self.groups else "open")
        new = any(g.target != SKIP for g in self.groups)
        only_dups = not new and any(getattr(g, "auto_skipped", False) for g in self.groups)
        self.put_btn.setText(_("eingang aufräumen →") if only_dups else _("ablegen →"))
        self.put_btn.setToolTip(_("Alles liegt schon in den Rohdaten: ZIP-Dateien in den Papierkorb, entpackte Kopien weg, "
                                  "bei »verschieben« auch die Originale im Eingang.") if only_dups else "")
        self.put_btn.setEnabled(new or only_dups)

    def _new_targets(self, known: dict) -> list[str]:
        """Projekte, die in diesem Import neu angelegt werden – in Reihenfolge des ersten Auftretens."""
        out = []
        for g in self.groups:
            if g.kind == "light" and g.target not in (SKIP, None, "") and g.target not in known.values() \
                    and g.target not in out:
                out.append(g.target)
        return out

    def _target_options(self, g: ingest.Group, known: dict, first_row: dict) -> list[tuple[str, str]]:
        if g.kind == "light":
            new = self._new_targets(known)
            nights = {t: len({x.night for x in self.groups if x.kind == "light" and x.target == t}) for t in new}
            opts = []
            def new_label(t):
                n = nights.get(t, 0)
                if first_row.get(t) is g or t != g.target:
                    return _("+ neues projekt {0}").format(t) + (_(" · {0} nächte").format(n) if n > 1 else "")
                return _("↳ {0} · gleiches neues projekt wie oben").format(t)
            if g.target and g.target != SKIP:
                opts.append((_("{0} · bestehend").format(g.target) if g.target in known.values() else new_label(g.target),
                             g.target))
            for t in new:
                if t != g.target:
                    opts.append((_("{0} · neu in diesem import").format(t), t))
            for name in sorted(known.values()):
                if name != g.target:
                    opts.append((_("{0} · bestehend").format(name), name))
            opts.append((_("anderer name …"), "__other__"))
            opts.append((_("nicht übernehmen"), SKIP))
            return opts
        if g.kind in ("dark", "bias", "flat", "flatdark"):
            return [("kalibrierung", CALIB), (_("nicht übernehmen"), SKIP)]
        return [(_("nicht übernehmen"), SKIP)]

    def fill_table(self):
        t = self.table
        sel = self._selected_groups()
        t.blockSignals(True)
        t.clearSelection()
        t.setRowCount(len(self.groups) + (1 if self.other else 0))
        known = ingest.existing_objects(self.main.cfg.rohdaten)
        first_row = {}
        for g in self.groups:
            if g.kind == "light" and g.target not in first_row:
                first_row[g.target] = g
        for r, g in enumerate(self.groups):
            obj = g.obj if g.kind == "light" else "–"
            items = [obj or "–", g.device, g.night_text(), g.type_text(), str(g.count)]
            for c, text in enumerate(items):
                it = QTableWidgetItem(text)
                if c == 1:
                    it.setToolTip(g.params_text())
                if c == 4:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                t.setItem(r, c, it)
            cell = QWidget()
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(6, 4, 6, 4)
            cl.setSpacing(2)
            combo = QComboBox()
            for label, val in self._target_options(g, known, first_row):
                combo.addItem(label, val)
            idx = combo.findData(g.target)
            combo.setCurrentIndex(max(0, idx))
            if g.kind == "light" and g.target not in known.values() and g.target != SKIP:
                if first_row.get(g.target) is g:
                    combo.setStyleSheet("color: #e3a75c; border-color: #e3a75c;")
                else:
                    combo.setStyleSheet("color: #c9a77a; border-color: #5a4a35;")
            combo.currentIndexChanged.connect(lambda _i, g=g, cb=combo: self.target_changed(g, cb))
            cl.addWidget(combo)
            notes = ([g.note] if g.note else []) + g.hints + self._dup_text(g)
            info = QLabel("\n".join(notes) if notes else g.params_text())
            info.setWordWrap(True)
            info.setStyleSheet(f"font-size: 12px; color: {'#e3a75c' if (g.hints or g.dups) else '#9aa3af'};")
            cl.addWidget(info)
            t.setCellWidget(r, 5, cell)
        if self.other:
            r = len(self.groups)
            exts = sorted({os.path.splitext(p)[1].lower() or _("ohne endung") for p in self.other})
            for c, text in enumerate(["?", "–", "–", _("sonstige · ") + ", ".join(exts[:4]), str(len(self.other))]):
                t.setItem(r, c, QTableWidgetItem(text))
            t.setItem(r, 5, QTableWidgetItem(_("bleibt liegen")))
        for r, g in enumerate(self.groups):
            lines = (1 if g.note else 0) + len(g.hints) + len(self._dup_text(g))
            t.setRowHeight(r, 62 if lines <= 1 else 62 + 18 * (lines - 1))
            if g in sel:
                t.selectRow(r) if len(sel) == 1 else t.setRangeSelected(
                    QTableWidgetSelectionRange(r, 0, r, t.columnCount() - 1), True)
        t.blockSignals(False)
        self._selection_changed()
        self.update_tree()

    def _force_toggled(self, on: bool):
        """Trotzdem ablegen: automatisch übersprungene Gruppen wieder ihrem Ziel zuordnen (und umgekehrt)."""
        for g in self.groups:
            if getattr(g, "auto_skipped", False):
                if on and g.target == SKIP:
                    ingest.assign_targets([g], self.main.cfg.rohdaten)
                elif not on and g.dups and len(g.dups) == g.count:
                    g.target = SKIP
        self.fill_table()
        self.put_btn.setEnabled(any(x.target != SKIP for x in self.groups))

    def _dup_text(self, g) -> list[str]:
        if not g.dups:
            return []
        where = sorted({os.path.dirname(w) if os.sep in w else w for _f, w in g.dups})
        place = where[0] + (f" (+{len(where) - 1})" if len(where) > 1 else "")
        force = self.force_dups.isChecked()
        if len(g.dups) == g.count:
            what = _("werden trotzdem abgelegt") if force else _("wird übersprungen")
            return [_("⚠ {0}schon vorhanden: {1} – {2}").format(_("alle {0} ").format(g.count) if g.count > 1 else '', place, what)]
        what = _("werden trotzdem abgelegt") if force else _("werden übersprungen")
        return [_("⚠ {0} von {1} schon vorhanden: {2} – {3}").format(len(g.dups), g.count, place, what)]

    # ---- Mehrfachauswahl ----------------------------------------------------------
    def _selected_groups(self) -> list:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.groups[r] for r in rows if r < len(self.groups)]

    def _selection_changed(self):
        lights = [g for g in self._selected_groups() if g.kind == "light"]
        self.bulk_btn.setVisible(len(lights) >= 2)
        self.bulk_btn.setText(_("{0} markierte zuordnen …").format(len(lights)))

    def _bulk_menu(self):
        lights = [g for g in self._selected_groups() if g.kind == "light"]
        if not lights:
            return
        known = ingest.existing_objects(self.main.cfg.rohdaten)
        m = QMenu(self)
        seen = []
        for g in lights:
            if g.target not in (SKIP, None, "") and g.target not in seen:
                seen.append(g.target)
        for t in seen + [x for x in self._new_targets(known) if x not in seen]:
            lab = _("{0} · bestehend").format(t) if t in known.values() else _("{0} · neues projekt").format(t)
            m.addAction(lab).setData(t)
        if known:
            m.addSeparator()
            for name in sorted(known.values()):
                if name not in seen:
                    m.addAction(_("{0} · bestehend").format(name)).setData(name)
        m.addSeparator()
        m.addAction(_("anderer name …")).setData("__other__")
        m.addAction(_("nicht übernehmen")).setData(SKIP)
        act = m.exec(self.bulk_btn.mapToGlobal(self.bulk_btn.rect().bottomLeft()))
        if act:
            self._apply_targets(lights, act.data())

    def _apply_targets(self, groups, val):
        if val == "__other__":
            name, ok = QInputDialog.getText(self, "Objektname", _("Name des Objekts (wird zum Ordnernamen):"),
                                            text=groups[0].obj)
            if not (ok and name.strip()):
                self.fill_table()
                return
            known = ingest.existing_objects(self.main.cfg.rohdaten)
            val = known.get(ingest.match_key(name), ingest.slug(name))
        for g in groups:
            if g.kind == "light":
                g.target = val
        self.fill_table()
        self.put_btn.setEnabled(any(x.target != SKIP for x in self.groups))

    def target_changed(self, g, combo):
        val = combo.currentData()
        sel = self._selected_groups()
        groups = [x for x in sel if x.kind == "light"] if (g in sel and len(sel) > 1) else [g]
        self._apply_targets(groups, val)

    def plan(self) -> list[tuple[ingest.Group, str]]:
        cfg = self.main.cfg
        calib = cfg.kalibrierung or os.path.join(cfg.rohdaten, ingest.CALIB_DIR)
        out = []
        for g in self.groups:
            d = ingest.destination(g, cfg.rohdaten, calib, self.groups)
            if d:
                out.append((g, d))
        return out

    def local_dir(self, dst_dir: str) -> str | None:
        """Gegenstück eines Objekt-Ordners in den Rohdaten im lokalen Arbeitsvorrat (sonst None)."""
        cfg = self.main.cfg
        if not (getattr(self, "workcopy", None) and self.workcopy.isChecked() and cfg.arbeit and cfg.rohdaten):
            return None
        objs = os.path.join(cfg.rohdaten, ingest.OBJECTS_DIR)
        rel = os.path.relpath(dst_dir, objs)
        if rel.startswith(".."):
            return None                                  # Darks/Bias → Kalibrier-Bibliothek, keine Kopie
        return os.path.join(cfg.arbeit, rel)

    def update_tree(self):
        self.tree.clear()
        archive = self.main.cfg.rohdaten
        if not archive:
            self.space_label.setText(_("Kein Rohdaten-Ordner festgelegt – bitte in den Einstellungen wählen."))
            return
        state = nas.probe(archive, timeout=2.0)
        if state != nas.OK:
            self.space_label.setText(_("Rohdaten {0}. Die Vorschau erscheint, sobald sie wieder erreichbar sind.").format(nas.text(state)))
            return
        known = set(ingest.existing_objects(archive).values())
        nodes = {}
        root_item = QTreeWidgetItem([os.path.basename(archive.rstrip("/")) or archive, ""])
        self.tree.addTopLevelItem(root_item)
        total = 0
        for g, d in self.plan():
            rel = os.path.relpath(d, archive)
            if rel.startswith(".."):
                rel = d
            parts = rel.split(os.sep)
            parent = root_item
            path = ""
            for i, part in enumerate(parts):
                path = os.path.join(path, part)
                if path not in nodes:
                    item = QTreeWidgetItem([part, ""])
                    if i == 1 and parts[0] == ingest.OBJECTS_DIR and part not in known:
                        item.setText(1, _("neu"))
                        item.setForeground(1, QColor("#e3a75c"))
                    parent.addChild(item)
                    nodes[path] = item
                parent = nodes[path]
            cnt = parent.text(1)
            n = (int(cnt) if cnt.isdigit() else 0) + g.count
            parent.setText(1, str(n))
            parent.setForeground(1, QColor("#9aa3af"))
            total += g.size
        self.tree.expandAll()
        free = ingest.free_space(archive)
        txt = _("rohdaten: {0} · {1} frei").format(human_size(total), human_size(free)) if free is not None \
            else _("rohdaten: {0}").format(human_size(total))
        if free is not None and free < total * 1.05:
            txt += _(" · ⚠ zu wenig platz!")
        local = sum(g.size for g, d in self.plan() if self.local_dir(d))
        if local:
            lfree = ingest.free_space(self.main.cfg.arbeit) or ingest.free_space(os.path.dirname(self.main.cfg.arbeit))
            txt += _("\narbeitsvorrat: {0}").format(human_size(local)) + (_(" · {0} frei").format(human_size(lfree)) if lfree else "")
            if lfree is not None and lfree < local * 1.05:
                txt += _(" · ⚠ zu wenig platz!")
        self.space_label.setText(txt)

    # ------------------------------------------------------------------ 4 · Ablegen
    def build_place(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(14)
        v.addWidget(_h(_("ablegen")))
        v.addWidget(_lead(_("Liegen Eingang und Rohdaten auf demselben NAS, wird direkt verschoben – das geht sofort. "
                          "Sonst wird jede Datei kopiert und per Prüfsumme mit dem Original verglichen.")))
        self.put_bar = QProgressBar()
        self.put_bar.setVisible(False)                # nur während des Ablegens
        v.addWidget(self.put_bar)
        self.put_status = QLabel("")
        self.put_status.setObjectName("status")
        self.put_status.setWordWrap(True)
        v.addWidget(self.put_status)
        self.result_head = _h(_("weiter in sichten"), "h2")
        v.addWidget(self.result_head)
        self.result_hint = hint(_("Die abgelegten Light-Ordner. Doppelklick oder »in sichten öffnen« übernimmt den Ordner "
                                  "in BlurXTerminator und Blink."))
        v.addWidget(self.result_hint)
        self.result_list = QListWidget()
        self.result_list.itemDoubleClicked.connect(self._open_result)
        v.addWidget(self.result_list, 1)
        self.result_spacer = QWidget()                 # hält die Knöpfe unten, wenn die Liste leer ist
        v.addWidget(self.result_spacer, 1)
        row = QHBoxLayout()
        self.cancel_put = QPushButton(_("abbrechen"))
        self.cancel_put.setEnabled(False)
        self.cancel_put.clicked.connect(self._cancel_worker)
        row.addWidget(self.cancel_put)
        row.addStretch(1)
        finder = QPushButton(_("rohdaten im finder"))
        finder.clicked.connect(lambda: reveal_in_finder(self.main.cfg.rohdaten))
        row.addWidget(finder)
        self.open_btn = QPushButton(_("in sichten öffnen →"))
        self.open_btn.setObjectName("primary")
        self.open_btn.clicked.connect(self.open_selected)
        row.addWidget(self.open_btn)
        v.addLayout(row)
        return w

    def fill_results(self):
        """Liste »weiter in sichten« – zeigt, ob eine Nacht schon vollständig im Arbeitsvorrat liegt."""
        cfg = self.main.cfg
        cur = self.result_list.currentRow()
        self.result_list.clear()
        for d in getattr(self, "_light_dirs", []):
            ld = self.local_dir(d)
            rel = os.path.relpath(d, os.path.join(cfg.rohdaten, ingest.OBJECTS_DIR))
            if ld:
                waiting = self.main.bg.pending_for_local(ld)
                n = len([x for x in os.listdir(ld) if x.lower().endswith(ingest.IMAGE_EXT)]) \
                    if os.path.isdir(ld) else 0
                where = _("arbeitsvorrat · lädt noch {0}").format(waiting) if waiting else _("arbeitsvorrat ✓")
                it = QListWidgetItem(_("{0}   ·   {1} lights   ·   {2}").format(rel, n, where))
                it.setData(Qt.UserRole, ld)
                it.setData(Qt.UserRole + 1, waiting)
                if waiting:
                    it.setForeground(QColor("#9aa3af"))
            else:
                it = QListWidgetItem(_("{0}   ·   rohdaten (nas)").format(rel))
                it.setData(Qt.UserRole, d)
                it.setData(Qt.UserRole + 1, 0)
            self.result_list.addItem(it)
        if self.result_list.count():
            self.result_list.setCurrentRow(max(0, min(cur, self.result_list.count() - 1)))
        # ohne neu abgelegte Nächte führt der Knopf einfach zu »sichten« (dort Projekt und Nacht wählen)
        self.open_btn.setText(_("in sichten öffnen →") if self.result_list.count() else _("weiter: sichten →"))
        self.result_list.setVisible(bool(self.result_list.count()))
        self.result_hint.setVisible(bool(self.result_list.count()))
        self.result_head.setVisible(bool(self.result_list.count()))
        self.result_spacer.setVisible(not self.result_list.count())

    def _open_result(self, it):
        if it is None:
            return
        waiting = it.data(Qt.UserRole + 1) or 0
        if waiting and not dialogs.ask(
                self, _("nacht lädt noch"), _("Für diese Nacht sind noch {0} Dateien unterwegs.").format(waiting),
                note=_("Fehlende Bilder erscheinen, wenn du den Ordner neu lädst."), ok=_("trotzdem öffnen")):
            return
        self.main.open_in_sichten(it.data(Qt.UserRole))

    def _cancel_worker(self):
        if self.worker is not None and hasattr(self.worker, "cancel"):
            self.worker.cancel()

    def open_selected(self):
        it = self.result_list.currentItem() or (self.result_list.item(0) if self.result_list.count() else None)
        if it is None:
            self.main.set_phase(1)
            return
        self._open_result(it)

    def start_place(self):
        cfg = self.main.cfg
        if not cfg.rohdaten:
            dialogs.warn(self, _("rohdaten fehlen"), _("Bitte zuerst in den Einstellungen den Rohdaten-Ordner festlegen."),
                         ok=_("einstellungen öffnen →"))
            self.main.open_settings()
            return
        state = nas.probe(cfg.rohdaten, timeout=4.0)
        if state != nas.OK:
            dialogs.warn(self, _("rohdaten ") + nas.text(state).split(" –")[0], cfg.rohdaten,
                         note=_("Es wurde nichts verändert. Bitte die Verbindung prüfen und erneut versuchen."))
            return
        plan = self.plan()
        self._last_plan = plan
        if not plan and not any(getattr(g, "auto_skipped", False) for g in self.groups):
            return
        move = self.mode.currentIndex() == 0
        self.main.settings.setValue("holen/mode", self.mode.currentIndex())
        self.main.settings.setValue("holen/trash_zip", self.trash_zip.isChecked())
        extracted_roots = list(self.extracted.values())
        jobs = []
        self._dup_skip, self._index_add = [], []
        force = self.force_dups.isChecked()
        for g, d in plan:
            dup = set() if force else {id(f) for f, _w in g.dups}
            for f in g.frames:
                is_temp = any(f.path.startswith(r + os.sep) for r in extracted_roots)
                remove = True if is_temp else (move and f.path.startswith(cfg.eingang + os.sep) if cfg.eingang else False)
                if id(f) in dup:
                    self._dup_skip.append((f.path, remove))
                    continue
                jobs.append((f.path, d, remove, self.local_dir(d)))
                self._index_add.append((os.path.join(d, f.name), dedup.fingerprint(f)))
        # ganz übersprungene Gruppen: ihre Dubletten aus Eingang/ZIP trotzdem aufräumen
        for g in self.groups:
            if g.target == SKIP and getattr(g, "auto_skipped", False) and not force:
                for f, _w in g.dups:
                    is_temp = any(f.path.startswith(r + os.sep) for r in extracted_roots)
                    rem = True if is_temp else (move and f.path.startswith(cfg.eingang + os.sep) if cfg.eingang else False)
                    self._dup_skip.append((f.path, rem))
        if not jobs and self._dup_skip:
            self._tidy_only(len(self._dup_skip))
            return
        self.main.settings.setValue("holen/workcopy", self.workcopy.isChecked())
        n_new = len({g.target for g, _x in plan if g.kind == "light"} - set(ingest.existing_objects(cfg.rohdaten).values()))
        total = sum(os.path.getsize(j[0]) for j in jobs)
        local = sum(os.path.getsize(j[0]) for j in jobs if j[3])
        rows = [("rohdaten", "nas", cfg.rohdaten, human_size(total), "")]
        if local:
            lfree = ingest.free_space(cfg.arbeit) or ingest.free_space(os.path.dirname(cfg.arbeit))
            warn = (_("nur {0} frei – die lokale Kopie wird nicht vollständig").format(human_size(lfree))
                    if lfree is not None and lfree < local * 1.05 else "")
            rows.append(("arbeitsvorrat", "mac", cfg.arbeit, human_size(local), warn))
        summary = _("{0} dateien · {1}").format(len(jobs), human_size(total)) + (_(" · {0} neue objekte").format(n_new) if n_new else "") \
            + (_(" · {0} dubletten übersprungen").format(len(self._dup_skip)) if self._dup_skip else "")
        note = (_("Die Originale im Eingang werden verschoben – der Eingang ist danach leer.") if move
                else _("Die Originale im Eingang bleiben erhalten."))
        if not ConfirmDialog(self, _("ablegen"), summary, rows, note, _("ablegen →")).exec():
            return
        self.go(3)
        self.put_bar.setMaximum(len(jobs))
        self.put_bar.setValue(0)
        self.put_bar.setVisible(True)
        _set_state(self.put_status, _("Lege ab …"), "")
        self.result_list.clear()
        self.cancel_put.setEnabled(True)
        self.main.log(_("── Ablegen: {0} Dateien nach {1}").format(len(jobs), cfg.rohdaten)
                      + (_(" + Kopie in den Arbeitsvorrat {0}").format(cfg.arbeit) if local else ""))
        self._light_dirs = sorted({d for g, d in plan if g.kind == "light"})
        self._t0 = time.time()
        w = PlaceWorker(jobs)
        w.progress.connect(self._put_progress)
        w.log.connect(self.main.log)
        self._start(w, self._place_done)

    @staticmethod
    def _remove_empty_dirs(root: str):
        """Leere Unterordner im Eingang entfernen – die erste Ebene (z. B. teleskop-1) bleibt stehen."""
        if not root or not os.path.isdir(root):
            return
        for dirpath, dirnames, filenames in os.walk(root, topdown=False):
            if os.path.dirname(dirpath) == root or dirpath == root:
                continue
            try:
                junk = os.path.join(dirpath, ".DS_Store")
                if os.path.isfile(junk) and len(os.listdir(dirpath)) == 1:
                    os.remove(junk)
                if not os.listdir(dirpath):
                    os.rmdir(dirpath)
            except OSError:
                pass

    def _put_progress(self, i, n, name):
        self.put_bar.setValue(i)
        self.put_status.setText(_("{0} von {1}: {2}").format(i, n, name))

    def _tidy_only(self, n: int):
        """Nichts Neues: nur den Eingang aufräumen – Dubletten, entpackte Kopien und ZIP-Dateien."""
        self._clean_dups()
        n_zip, n_left = 0, 0
        for z, folder in list(self.extracted.items()):
            shutil.rmtree(folder, ignore_errors=True)
            if self.trash_zip.isChecked() and os.path.exists(z):
                try:
                    parked = remove_file(z, "trash")
                    self.main.log(_("ZIP in den Papierkorb: {0}").format(os.path.basename(z)) if not parked else
                                  _("ZIP verschoben nach {0} (das Laufwerk hat keinen Papierkorb)").format(parked))
                    n_zip += 1
                except Exception as e:
                    n_left += 1
                    self.main.log(_("ZIP konnte nicht in den Papierkorb: {0}").format(e))
        self.extracted.clear()
        self.extra = [p for p in self.extra if os.path.exists(p)]
        self._remove_empty_dirs(self.main.cfg.eingang)
        self._light_dirs = []
        self.put_bar.setVisible(False)
        txt = _("✔ nichts neues – alle {0} bilder lagen schon in den rohdaten, eingang aufgeräumt").format(n)
        if n_zip:
            txt += _(" ({0} zip-dateien weggeräumt)").format(n_zip)
        if n_left:
            txt += _(" · {0} zip-dateien blieben liegen – siehe protokoll").format(n_left)
        self.main.log(txt)
        txt += "\n" + _("Hier ist nichts mehr zu tun – weiter geht es mit »weiter: sichten →« unten rechts.")
        _set_state(self.put_status, txt, _("ok") if not n_left else _("warn"))
        self.s_put.set_state("done")
        self.s_put.set_subtitle(_("eingang aufgeräumt"))
        self.groups = []
        self.s_scan.set_state("open")
        self.fill_results()
        self.refresh_sources()
        self._update_scan_summary()
        self.go(3)                                    # Ergebnis zeigen statt leerer Tabelle

    def _clean_dups(self):
        """Übersprungene Dubletten: entpackte Kopien weg, im Eingang (bei »verschieben«) in den Papierkorb."""
        n = 0
        for p, remove in getattr(self, "_dup_skip", []):
            if remove and os.path.exists(p):
                try:
                    remove_file(p, "trash")
                    n += 1
                except Exception as e:
                    self.main.log(_("Dublette nicht entfernt: {0} – {1}").format(os.path.basename(p), e))
        if n:
            self.main.log(_("{0} Dubletten aus Eingang/ZIP in den Papierkorb gelegt.").format(n))
        self._dup_skip = []

    def _place_done(self, r: dict):
        try:
            if self._index_add and not r.get("cancelled"):
                dedup.add(self.main.cfg.rohdaten, self._index_add)
        except Exception:
            pass
        if self._dup_skip:
            self.main.log(_("{0} Bilder lagen schon in den Rohdaten und wurden übersprungen.").format(len(self._dup_skip)))
        self._clean_dups()
        self.cancel_put.setEnabled(False)
        cfg = self.main.cfg
        bg = r.get("bg", [])
        ok = not (r["errors"] or r["conflict"] or r["cancelled"])
        parts = []
        if r.get("local"):
            parts.append(_("{0} im arbeitsvorrat ({1})").format(r['local'], human_size(r['local_bytes'])))
        if r["placed"]:
            parts.append(_("{0} in den rohdaten ({1})").format(r['placed'], human_size(r['bytes'])))
        if r["already"]:
            parts.append(_("{0} lagen schon in den rohdaten").format(r['already']))
        if r["conflict"]:
            parts.append(_("{0} konflikte").format(r['conflict']))
        if r["errors"]:
            parts.append(_("{0} fehler").format(r['errors']))
        if r.get("local_errors"):
            parts.append(_("{0} nicht im arbeitsvorrat").format(r['local_errors']))
        if bg:
            ups = sum(1 for t in bg if t["op"] in ("up", "both"))
            downs = sum(1 for t in bg if t["op"] in ("down", "both"))
            bits = ([_("{0} in die rohdaten").format(ups)] if ups else []) + ([_("{0} in den arbeitsvorrat").format(downs)] if downs else [])
            parts.append(_("im hintergrund: ") + " · ".join(bits))
        head = _("Abgebrochen") if r["cancelled"] else (_("Fertig") if ok else _("Fertig mit Hinweisen"))
        if ok and bg:
            head = _("Bereit zum Sichten")
        _set_state(self.put_status, _("{0}  {1} nach {2:.0f} s – ").format('✔' if ok else '✖', head, time.time() - self._t0)
                                    + ", ".join(parts), _("ok") if ok else _("error"))
        self.main.log(head + ": " + ", ".join(parts))
        zips = list(self.extracted.items())
        if bg:
            # ZIPs und entpackte Ordner erst aufräumen, wenn alles geprüft in den Rohdaten liegt
            cleanup = {"zips": zips if not r["cancelled"] else [], "trash_zip": self.trash_zip.isChecked(),
                       "eingang": cfg.eingang}
            self.main.bg.add(bg, cleanup, cfg.rohdaten, _("{0} dateien vom {1}").format(len(bg), time.strftime('%d.%m. %H:%M')))
            handed = {z for z, _x in zips}
            self.extracted.clear()
            self.extra = [p for p in self.extra if p not in handed and os.path.exists(p)]
        elif ok:
            for z, folder in zips:
                shutil.rmtree(folder, ignore_errors=True)
                if self.trash_zip.isChecked() and os.path.exists(z):
                    try:
                        parked = remove_file(z, "trash")
                        self.main.log(_("ZIP in den Papierkorb: {0}").format(os.path.basename(z)) if not parked else
                                      _("ZIP verschoben nach {0} (das Laufwerk hat keinen Papierkorb)").format(parked))
                    except Exception as e:
                        self.main.log(_("ZIP konnte nicht in den Papierkorb: {0}").format(e))
            self.extracted.clear()
            self.extra = [p for p in self.extra if os.path.exists(p)]
        self._remove_empty_dirs(cfg.eingang)
        self.fill_results()
        self.s_put.set_state("done" if ok else "warn")
        self.s_put.set_subtitle(_("rohdaten laufen im hintergrund") if bg else _("{0} dateien abgelegt").format(r['placed']))
        new_proj = next((g.target for g, _d in getattr(self, "_last_plan", []) if g.kind == "light"), "")
        if ok and new_proj:
            self.main.reset_phases(new_proj)             # sichten & co. zeigen gleich das neue Projekt
        self.groups = []
        self.s_scan.set_state("open")
        self.refresh_sources()
        self.main.notify(_("holen: ") + head, ", ".join(parts))
