# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""sichten · 2 – grob aussortieren.

Misst die unbearbeiteten Lights und schlägt nur klare Fälle vor: Wolken, (fast) keine Sterne,
Strichspuren und Doppelsterne. Leicht verformte Sterne bleiben drin – die rettet oft BXT.
Die Messwerte landen im gemeinsamen Zwischenspeicher; Blink vergleicht später damit
(»durch BXT gerettet«).
"""
from __future__ import annotations

from i18n import _

import dialogs
import math
import os
import shutil
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QProgressBar, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

import imaging
from blink import ImageView
from workers import remove_file

TRAIL_ELONG = 1.6
DOUBLE_PEAK = 0.25       # Zweitmaximum im gemittelten Stern: an echten Nächten 0,01–0,12 bei sauberen,
                         # 0,39–0,57 bei doppelten Bildern (Seestar S30 Pro, Propus 18.12.26)
CLOUD_STARS = 0.5          # weniger als 50 % der üblichen Sternzahl …
EMPTY_STARS = 0.2          # … oder weniger als 20 % → fast leer


def classify(items: list[dict]) -> None:
    """Setzt it['grob'] = Grund (oder '') – relativ zu den anderen Bildern desselben Ordners."""
    by_dir: dict[str, list[dict]] = {}
    for it in items:
        by_dir.setdefault(os.path.dirname(it["path"]), []).append(it)
    for group in by_dir.values():
        ok = [it for it in group if it.get("stats")]
        stars = [it["stats"].get("stars") or 0 for it in ok]
        bgs = [it["stats"].get("background") or 0 for it in ok]
        med_s = float(np.median(stars)) if stars else 0
        med_b = float(np.median(bgs)) if bgs else 0
        mad_b = float(np.median([abs(b - med_b) for b in bgs])) * 1.4826 if bgs else 0
        for it in group:
            st = it.get("stats")
            it["grob"] = ""
            if not st:
                continue
            el = st.get("elong")
            el = float("nan") if el is None else el
            n = st.get("stars") or 0
            if med_s >= 20 and n < EMPTY_STARS * med_s:
                it["grob"] = _("fast keine sterne")
            elif med_s >= 20 and n < CLOUD_STARS * med_s:
                bright = (st.get("background") or 0) > med_b + 3 * max(mad_b, 1e-4)
                it["grob"] = _("wolken / dunst") if bright else _("wenig sterne")
            elif (st.get("double") or 0) >= DOUBLE_PEAK:
                it["grob"] = _("doppelsterne")          # auch bei runder Gesamtform (Paare nebeneinander)
            elif not math.isnan(el) and el > TRAIL_ELONG and (st.get("trail") or 0) >= 2.0:
                it["grob"] = _("strichspur")


class _MeasureWorker(QObject):
    measured = Signal(str, object)
    finished = Signal()

    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self._stop = False

    def stop(self):
        self._stop = True

    def _one(self, p):
        if self._stop:
            return
        try:
            img = imaging.load_image(p)
            st = imaging.measure_stars(img)
            st["date"] = str(img.header.get("DATE-OBS", ""))
        except Exception as e:
            st = e
        if not self._stop:
            self.measured.emit(p, st)

    def run(self):
        workers = max(1, min(4, (os.cpu_count() or 2) - 1))
        with ThreadPoolExecutor(workers) as ex:
            list(ex.map(self._one, self.paths))
        self.finished.emit()


class GrobTab(QWidget):
    summary = Signal(str, str)
    next_step = Signal()

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.dirs: list[str] = []
        self.items: list[dict] = []
        self.thread = None
        self.worker = None
        self.last_moved: list[tuple[str, str]] = []
        self._old = []
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Horizontal)
        h.addWidget(split)

        left = QWidget()
        v = QVBoxLayout(left)
        v.setContentsMargins(28, 22, 18, 22)
        v.setSpacing(12)
        t = QLabel(_("grob aussortieren"))
        t.setObjectName("h1")
        v.addWidget(t)
        lead = QLabel(_("Nur klare Fälle, noch vor BXT: Wolken, fast keine Sterne, Strichspuren, Doppelsterne. "
                      "Leicht verformte Sterne bleiben drin – die korrigiert BXT oft. Haken entfernen = behalten. "
                      "Aussortierte kommen in den Papierkorb."))
        lead.setObjectName("lead")
        lead.setWordWrap(True)
        v.addWidget(lead)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        v.addWidget(self.bar)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["", _("nacht · filter"), _("datei"), _("grund"), _("sterne"), _("form")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for c, m in enumerate([QHeaderView.ResizeToContents, QHeaderView.ResizeToContents, QHeaderView.Stretch,
                               QHeaderView.ResizeToContents, QHeaderView.ResizeToContents,
                               QHeaderView.ResizeToContents]):
            hh.setSectionResizeMode(c, m)
        self.table.itemSelectionChanged.connect(self.preview)
        v.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        self.go_btn = QPushButton(_("markierte in den papierkorb"))
        self.go_btn.clicked.connect(self.reject)
        row.addWidget(self.go_btn)
        nxt = QPushButton(_("weiter: bxt →"))
        nxt.setObjectName("primary")
        nxt.clicked.connect(self.next_step.emit)
        row.addWidget(nxt)
        v.addLayout(row)
        split.addWidget(left)

        right = QFrame()
        right.setObjectName("panel")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(12, 12, 12, 12)
        self.view = ImageView()
        rv.addWidget(self.view, 1)
        self.caption = QLabel("")
        self.caption.setObjectName("hint")
        self.caption.setWordWrap(True)
        rv.addWidget(self.caption)
        split.addWidget(right)
        split.setSizes([700, 600])

    # ------------------------------------------------------------------------
    def set_dirs(self, dirs: list[str]):
        self.stop()
        self.dirs = list(dirs)
        self.items = []
        self.table.setRowCount(0)
        self.view.set_pixmap(QPixmap())
        self.caption.setText("")
        self.status.setText(getattr(self, "empty_text", "") if not dirs else "")
        if self.isVisible():
            self.start()

    def showEvent(self, e):
        super().showEvent(e)
        if self.dirs and not self.items and self.thread is None:
            self.start()

    def stop(self):
        if self.worker is not None:
            self.worker.stop()
        if self.thread is not None:
            self.thread.quit()
            if not self.thread.wait(5000):
                self._old.append((self.thread, self.worker))     # am Leben halten, bis er wirklich endet
            else:
                self._old.append((self.thread, self.worker))     # Fertig-Meldung kommt evtl. noch
        self.thread = self.worker = None

    def start(self):
        if self.thread is not None or not self.dirs:
            return
        cache = self.main.viewer_tab.stats_cache
        self.items = []
        todo = []
        for d in self.dirs:
            for p in imaging.list_images(d):
                it = {"path": p, "name": os.path.basename(p), "stats": None, "grob": ""}
                st = cache.get(p)
                if st:
                    it["stats"] = st
                else:
                    todo.append(p)
                self.items.append(it)
        self.by_path = {it["path"]: it for it in self.items}
        self.todo_n = len(todo)
        self.done_n = 0
        if not todo:
            self._finish()
            return
        self.bar.setVisible(True)
        self.bar.setMaximum(len(todo))
        self.bar.setValue(0)
        self.status.setText(_("Messe {0} Bilder …").format(len(todo)))
        self.thread = QThread()
        self.worker = _MeasureWorker(todo)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.measured.connect(self._measured)
        self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self._thread_done)
        self.thread.start()

    def _measured(self, path, st):
        it = self.by_path.get(path)
        if it is None:
            return                                  # Messung aus einem früheren Lauf
        self.done_n += 1
        self.bar.setValue(self.done_n)
        self.status.setText(_("Messe Sterne … {0} von {1}").format(self.done_n, self.todo_n))
        if it is None or isinstance(st, Exception):
            if isinstance(st, Exception):
                self.main.log(_("Nicht messbar: {0} – {1}").format(path, st))
            return
        it["stats"] = st
        self.main.viewer_tab.stats_cache.put(path, st)

    def _thread_done(self):
        self._old = [(t, w) for t, w in self._old if not t.isFinished()]
        if self.thread is None or (not self.thread.isFinished() and not self.thread.wait(200)):
            return                                  # Meldung eines abgebrochenen, früheren Laufs
        self.thread = self.worker = None
        self.main.viewer_tab.stats_cache.save()
        self._finish()

    def _finish(self):
        self.bar.setVisible(False)
        classify(self.items)
        self.fill()

    def fill(self):
        flagged = [it for it in self.items if it.get("grob")]
        self.table.setRowCount(len(flagged))
        for r, it in enumerate(flagged):
            cb = QCheckBox()
            cb.setChecked(it.get("check", True))
            cb.toggled.connect(lambda v, it=it: it.__setitem__("check", v))
            it["check"] = cb.isChecked()
            box = QWidget()
            bl = QHBoxLayout(box)
            bl.setContentsMargins(8, 0, 4, 0)
            bl.addWidget(cb)
            self.table.setCellWidget(r, 0, box)
            d = os.path.dirname(it["path"])
            night = os.path.basename(os.path.dirname(d))[:10]
            flt = os.path.basename(d).replace("lights_", "")
            st = it["stats"]
            el = st.get("elong")
            vals = [f"{night[8:10]}.{night[5:7]}. · {flt}", it["name"], it["grob"], str(st.get("stars") or 0),
                    "–" if el is None or (isinstance(el, float) and math.isnan(el)) else f"{el:.2f}".replace(".", ",")]
            for c, txt in enumerate(vals, 1):
                cell = QTableWidgetItem(txt)
                cell.setData(Qt.UserRole, it["path"])
                if c == 3:
                    cell.setForeground(QColor("#e3a75c"))
                self.table.setItem(r, c, cell)
        n = len(self.items)
        self.status.setText(_("{0} bilder gemessen · {1} klare fälle").format(n, len(flagged)) if n else _("Keine Lights gewählt."))
        self.go_btn.setEnabled(bool(flagged))
        self.summary.emit(_("{0} vorschläge · {1} bilder").format(len(flagged), n) if n else "", _("warn") if flagged else _("done"))
        if flagged:
            self.table.selectRow(0)

    def preview(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            return
        p = self.table.item(rows[0], 2).data(Qt.UserRole)
        try:
            img = imaging.load_image(p)
        except Exception as e:
            self.caption.setText(_("nicht lesbar: {0}").format(e))
            return
        c0, m = imaging.stf_params(img.median, img.mad)
        data = imaging.stretch_to_uint8(img.mono, c0, m)
        hgt, w = data.shape
        self.view.set_pixmap(QPixmap.fromImage(QImage(data.data, w, hgt, w, QImage.Format_Grayscale8).copy()))
        it = self.by_path[p]
        st = it["stats"]
        self.caption.setText(_("{0} · {1} · {2} sterne · fwhm {3:.2f} px").format(it['name'], it['grob'], st.get('stars'), st.get('fwhm', 0)).replace(".", ","))

    def reject(self):
        chosen = [it for it in self.items if it.get("grob") and it.get("check", True)]
        if not chosen:
            return
        if not dialogs.ask(self, _("grob aussortieren"),
                           _("{0} Bilder kommen in den Papierkorb.").format(len(chosen)),
                           note=_("Die Originale liegen weiterhin unverändert in den Rohdaten auf dem NAS. Welche Bilder "
                           "aus welchem Grund aussortiert wurden, steht danach in »aussortiert.txt« im Ordner."),
                           ok=_("{0} in den papierkorb").format(len(chosen))):
            return
        done = set()
        for it in chosen:
            try:
                with open(os.path.join(os.path.dirname(it["path"]), "aussortiert.txt"), "a", encoding="utf-8") as fh:
                    fh.write(f"{it['name']}\tgrob: {it['grob']}\n")
            except OSError:
                pass
            try:
                remove_file(it["path"], "trash")
                done.add(it["path"])
            except Exception as e:
                self.main.log(_("Nicht in den Papierkorb: {0} – {1}").format(it['path'], e))
        self.main.log(_("grob aussortiert: {0} Bilder in den Papierkorb.").format(len(done)))
        self.items = [it for it in self.items if it["path"] not in done]
        self.by_path = {it["path"]: it for it in self.items}
        self.fill()
        self.status.setText(self.status.text() + _(" · {0} in den papierkorb").format(len(done)))

