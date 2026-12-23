# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase »stacken«: vorbereitete (kalibrierte, BXT-) Bilder mit Siril ausrichten und stacken.

Je Filter entsteht ein Stack in <projekt>/stacks/. Die Nächte werden gemeinsam gestackt.
"""
from __future__ import annotations

import plat
from i18n import _, spaced

import os
import shutil
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QFileDialog, QCheckBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QProgressBar, QPushButton, QSplitter, QVBoxLayout, QWidget, QComboBox)

import dialogs
import imaging
import siril
from blink import ImageView
from sichten import find_projects
from widgets import ChoiceCards, StepList, reveal_in_finder, show_status


def fmt_dur(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec} s" if sec < 60 else _("{0}:{1:02d} min").format(sec // 60, sec % 60)


def fmt_live(sec: float) -> str:
    m = int(round(sec / 60))
    return _("{0} h {1:02d} min").format(m // 60, m % 60) if m >= 60 else f"{m} min"


def short(night: str) -> str:
    return f"{night[8:10]}.{night[5:7]}." if len(night) >= 10 else night


def stack_facts(path: str) -> tuple[int, float]:
    """Anzahl gestackter Bilder und Gesamtbelichtung aus dem Siril-Kopf (STACKCNT, LIVETIME)."""
    try:
        from astropy.io import fits
        h = fits.getheader(path)
        return int(h.get("STACKCNT", 0) or 0), float(h.get("LIVETIME", 0) or 0)
    except Exception:
        return 0, 0.0


def _read_stack(src: str):
    """Stack lesen: (h, w) oder (h, w, 3), Werte 0–1, Zeilen von oben (FITS zählt von unten)."""
    from astropy.io import fits
    import numpy as np
    data = np.asarray(fits.getdata(src), dtype=np.float32)
    if data.ndim == 3:
        data = np.moveaxis(data, 0, -1)                 # (3, h, w) → (h, w, 3)
    data = np.nan_to_num(data)
    if float(data.max()) > 1.5:                         # 16-bit-Werte statt 0–1
        data = data / 65535.0
    return np.flipud(np.clip(data, 0.0, 1.0))


def stretched_rgb(data):
    """Auto-Stretch je Farbkanal → uint8 (h, w, 3), zusammenhängend im Speicher."""
    import numpy as np
    chans = [data[..., c] for c in range(data.shape[2])] if data.ndim == 3 else [data]
    out = []
    for ch in chans:
        med = float(np.median(ch))
        mad = float(np.median(np.abs(ch - med)))
        c0, m = imaging.stf_params(med, mad)
        out.append(imaging.stretch_to_uint8(np.ascontiguousarray(ch), c0, m))
    return np.ascontiguousarray(np.stack(out * (3 if len(out) == 1 else 1), axis=-1))


def export_stack(src: str, dst: str, stretch: bool = True) -> None:
    """FITS kopieren, TIFF 16 bit linear oder JPG mit Auto-Stretch je Farbkanal."""
    if dst.lower().endswith(".fit"):
        shutil.copy2(src, dst)
        return
    import numpy as np
    data = _read_stack(src)
    if dst.lower().endswith((".tif", ".tiff")):
        import tifffile
        tifffile.imwrite(dst, (data * 65535.0 + 0.5).astype(np.uint16), photometric="rgb" if data.ndim == 3 else None)
        return
    if not stretch:                                     # schon gestreckt: direkt als 8 bit
        rgb = data if data.ndim == 3 else np.stack([data] * 3, axis=-1)
        rgb = np.ascontiguousarray((rgb * 255 + 0.5).astype(np.uint8))
    else:
        rgb = stretched_rgb(data)
    h, w, _x = rgb.shape
    img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888)
    if not img.save(dst, "JPG", 92):
        raise OSError(_("JPG konnte nicht geschrieben werden"))


def ready_dir(lights_dir: str) -> str:
    d = lights_dir + "_BXT"
    return d if os.path.isdir(d) and imaging.list_images(d) else ""


class StackPage(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.projects = {}
        self.run = None
        self.jobs = []
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.steps = StepList(_("stacken"))
        self.s_sel = self.steps.add_step(_("1 · nächte wählen"), "")
        self.s_run = self.steps.add_step(_("2 · stacken"), _("siril richtet aus und stackt"))
        self.s_res = self.steps.add_step(_("3 · ergebnis"), _("stacks des projekts"))
        self.steps.selected.connect(self._step_clicked)
        self.steps.select(0, emit=False)
        outer.addWidget(self.steps)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        v = QVBoxLayout(left)
        v.setContentsMargins(28, 22, 18, 22)
        v.setSpacing(12)
        h = QLabel(_("stacken"))
        h.setObjectName("h1")
        v.addWidget(h)
        lead = QLabel(_("Siril richtet die vorbereiteten Bilder aus und rechnet sie zusammen – je Filter ein Stack, "
                      "alle gewählten Nächte gemeinsam. Grundlage sind die Bilder nach »kalibrieren & bxt« und "
                      "»fein aussortieren«."))
        lead.setObjectName("lead")
        lead.setWordWrap(True)
        v.addWidget(lead)
        pr = QHBoxLayout()
        pr.addWidget(QLabel(_("projekt")))
        self.proj = QComboBox()
        self.proj.setMinimumWidth(220)
        self.proj.activated.connect(lambda _i: setattr(self, "_blank", None) if not
                                    self.proj.currentText().startswith("– ") else None)
        self.proj.currentIndexChanged.connect(self.fill_nights)
        pr.addWidget(self.proj)
        reload_btn = QPushButton("↻")
        reload_btn.setFixedWidth(40)
        reload_btn.clicked.connect(self.reload)
        pr.addWidget(reload_btn)
        pr.addStretch(1)
        v.addLayout(pr)
        self.nights = QListWidget()
        self.nights.itemChanged.connect(lambda _i: self.update_summary())
        v.addWidget(self.nights, 1)

        v.addWidget(QLabel(_("gewichtung")))
        self.weight = ChoiceCards([(_("nach sternqualität"), _("schärfere bilder zählen mehr")),
                                   (_("alle gleich"), _("jedes bild zählt gleich viel"))])
        self.weight.set_index(main.settings.value("stack/weight", 0, int))
        v.addWidget(self.weight)
        v.addWidget(QLabel(_("bildausschnitt")))
        self.framing = ChoiceCards([(_("gemeinsamer bereich"), _("saubere ränder")),
                                    (_("ganze fläche"), _("ränder rauschiger"))])
        self.framing.set_index(main.settings.value("stack/framing", 0, int))
        v.addWidget(self.framing)

        self.summary = QLabel("")
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        v.addWidget(self.summary)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        v.addWidget(self.bar)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        row = QHBoxLayout()
        self.cancel_btn = QPushButton(_("abbrechen"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        self.start_btn = QPushButton(_("stacken →"))
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start)
        row.addWidget(self.start_btn)
        self.edit_btn = QPushButton(_("weiter: bearbeiten →"))
        self.edit_btn.setObjectName("primary")
        self.edit_btn.clicked.connect(lambda: self.main.set_phase(3))
        self.edit_btn.setVisible(False)
        row.addWidget(self.edit_btn)
        v.addLayout(row)
        split.addWidget(left)

        right = QFrame()
        right.setObjectName("panel")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(12, 12, 12, 12)
        lab = QLabel(spaced(_("stacks")))
        lab.setObjectName("gesperrt")
        rv.addWidget(lab)
        self.results = QListWidget()
        self.results.setMaximumHeight(160)
        self.results.currentItemChanged.connect(lambda it, _p: self.show_stack(it))
        rv.addWidget(self.results)
        self.view = ImageView()
        rv.addWidget(self.view, 1)
        self.caption = QLabel("")
        self.caption.setObjectName("hint")
        self.caption.setWordWrap(True)
        rv.addWidget(self.caption)
        fr = QHBoxLayout()
        fr.addStretch(1)
        save = QPushButton(_("speichern unter …"))
        save.clicked.connect(self.save_as)
        fr.addWidget(save)
        finder = QPushButton(_("im finder"))
        finder.clicked.connect(self.reveal)
        fr.addWidget(finder)
        rv.addLayout(fr)
        split.addWidget(right)
        split.setSizes([620, 620])
        outer.addWidget(split, 1)
        self.reload()

    # ------------------------------------------------------------------------
    def _has(self, project: str) -> bool:
        return project in find_projects(self.main.cfg.arbeit)

    def reset_view(self, project: str = ""):
        if self.run is not None:
            return
        self.status.setText("")
        self.caption.setText("")
        for s in (self.s_sel, self.s_run, self.s_res):
            s.set_state("open")
        if project:
            self.main.settings.setValue("sichten/project", project)
        self._blank = None if (project and self._has(project)) else \
            (_("– {0}: noch nicht vorbereitet –").format(project) if project else _("– projekt wählen –"))
        self.proj.blockSignals(True)
        self.proj.clear()
        if project and not self._blank:
            self.proj.addItem(project)
        self.proj.blockSignals(False)
        self.reload()

    def reload(self):
        cur = self.proj.currentText() or self.main.settings.value("sichten/project", "", str)
        self.projects = find_projects(self.main.cfg.arbeit)
        self.proj.blockSignals(True)
        self.proj.clear()
        for obj in self.projects:
            self.proj.addItem(obj)
        if not self.projects:
            self.proj.addItem(_("– arbeitsvorrat ist leer –"))
        self.proj.setCurrentIndex(max(0, self.proj.findText(cur)))
        self.proj.blockSignals(False)
        if getattr(self, "_blank", None):                  # nach »neu beginnen«: noch kein Projekt gewählt
            self.proj.blockSignals(True)
            self.proj.insertItem(0, self._blank)
            self.proj.setCurrentIndex(0)
            self.proj.blockSignals(False)
        self.fill_nights()

    def showEvent(self, e):
        super().showEvent(e)
        if self.run is None:
            self.reload()

    def project_dir(self) -> str:
        return os.path.join(self.main.cfg.arbeit, self.proj.currentText())

    def fill_nights(self, *_a):
        self.nights.blockSignals(True)
        self.nights.clear()
        for ld, label, n in self.projects.get(self.proj.currentText(), []):
            rd = ready_dir(ld)
            k = len(imaging.list_images(rd)) if rd else 0
            prepared = rd and os.path.isfile(os.path.join(rd, ".vorbereitet"))
            if rd and prepared:
                txt = _("{0} · {1} · {2} bereit").format(label.split(' · ')[0], label.split(' · ')[1], k)
                if os.path.isfile(os.path.join(rd, ".gestackt")):
                    txt += _(" · schon im letzten stack")
                elif not os.path.isfile(os.path.join(rd, ".gesichtet")):
                    txt += _(" · neu – noch nicht fein aussortiert")
                else:
                    txt += _(" · neu")
            elif rd:
                txt = _("{0} · {1} · {2} – noch vor dem kalibrieren bearbeitet").format(label.split(' · ')[0], label.split(' · ')[1], k)
            else:
                txt = _("{0} · {1} · noch nicht vorbereitet").format(label.split(' · ')[0], label.split(' · ')[1])
            it = QListWidgetItem(txt)
            it.setData(Qt.UserRole, rd)
            it.setData(Qt.UserRole + 1, ld)
            if prepared:
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked)
            else:
                it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
            self.nights.addItem(it)
        self.nights.blockSignals(False)
        self.fill_results()
        self.update_summary()

    def chosen(self) -> list[tuple[str, str]]:
        out = []
        for i in range(self.nights.count()):
            it = self.nights.item(i)
            if it.flags() & Qt.ItemIsEnabled and it.checkState() == Qt.Checked:
                out.append((it.data(Qt.UserRole), it.data(Qt.UserRole + 1)))
        return out

    def groups(self) -> dict[str, list[str]]:
        """Filter → Liste der bereiten Ordner"""
        g: dict[str, list[str]] = {}
        for rd, ld in self.chosen():
            flt = os.path.basename(ld)[7:] or "ohne-filter"
            g.setdefault(flt, []).append(rd)
        return g

    def update_summary(self):
        g = self.groups()
        if not g:
            self.summary.setText(_("Noch keine Nacht bereit – erst in »sichten« kalibrieren & bxt laufen lassen."))
            self.start_btn.setEnabled(False)
            self.s_sel.set_subtitle("")
            return
        parts = [_("{0}: {1} bilder aus {2} {3}").format(flt, sum(len(imaging.list_images(d)) for d in ds), len(ds), _('nacht') if len(ds) == 1 else _('nächten')) for flt, ds in g.items()]
        hints = []
        new = [rd for rd, _ld in self.chosen() if not os.path.isfile(os.path.join(rd, ".gestackt"))]
        old = len(self.chosen()) - len(new)
        if new and old:
            hints.append(_("{0} {1} neu seit dem letzten stack – gestackt wird wieder alles zusammen, der alte stack bleibt zum vergleich liegen.").format(len(new), _('nacht') if len(new) == 1 else _('nächte')))
        unsorted = [rd for rd in new if not os.path.isfile(os.path.join(rd, ".gesichtet"))]
        if unsorted:
            hints.append(_("{0} davon noch nicht fein aussortiert.").format(len(unsorted)))
        waiting = sum(1 for i in range(self.nights.count())
                      if not self.nights.item(i).flags() & Qt.ItemIsEnabled)
        if waiting:
            hints.append(_("{0} {1} noch nicht vorbereitet (sichten › kalibrieren & bxt).").format(waiting, _('nacht ist') if waiting == 1 else _('nächte sind')))
        self.summary.setText(_("Es entsteht je Filter ein Stack – ") + " · ".join(parts)
                             + ("\n" + " ".join(hints) if hints else ""))
        self.start_btn.setEnabled(self.run is None)
        self._buttons(bool(self.chosen()) and not new and self.results.count() > 0)
        self.s_sel.set_subtitle(_("{0} nächte · {1} filter").format(len(self.chosen()), len(g)))
        self.s_sel.set_state("done")

    # ------------------------------------------------------------------------
    def start(self):
        exe = self.main.settings.value("siril/path", "", str) or siril.find_siril()
        if not exe or not os.path.isfile(exe):
            if dialogs.ask(self, _("siril nicht gefunden"), _("Zum Stacken wird Siril gebraucht."),
                           ok=_("einstellungen öffnen →")):
                self.main.open_settings()
            return
        g = self.groups()
        if not g:
            return
        self.main.settings.setValue("stack/weight", self.weight.index())
        self.main.settings.setValue("stack/framing", self.framing.index())
        stacks = os.path.join(self.project_dir(), "stacks")
        os.makedirs(stacks, exist_ok=True)
        self.jobs = []
        self.job_info = {}
        for flt, dirs in g.items():
            nights = sorted(os.path.basename(os.path.dirname(d[:-4]))[:10] for d in dirs)
            n = sum(len(imaging.list_images(d)) for d in dirs)
            span = nights[0] if len(nights) == 1 else f"{nights[0]}_bis_{nights[-1]}"
            name = f"{self.proj.currentText()}_{flt}_{span}_{n}x"
            self.jobs.append((flt, dirs, os.path.join(stacks, name)))
            self.job_info[os.path.join(stacks, name) + ".fit"] = (flt, n, nights)
        self.exe = exe
        self.done_files = []
        self.t0 = time.time()
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.main.set_busy(True)
        self.s_run.set_state("active")
        self.s_res.set_state("open")
        self.steps.select(1, emit=False)
        self.status.setProperty("state", "")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.main.log(_("── Stacken: {0} {1} mit Siril").format(len(self.jobs), 'Stack' if len(self.jobs) == 1 else 'Stacks'))
        self.next_job()

    def next_job(self):
        if not self.jobs:
            self.finish(True)
            return
        flt, dirs, out = self.jobs.pop(0)
        self.cur_out = out
        self.cur_dirs = dirs
        self.cur_work = os.path.join(self.project_dir(), "stacks", "_siril_arbeit")
        shutil.rmtree(self.cur_work, ignore_errors=True)
        try:
            from astropy.io import fits
            color = int(fits.getheader(imaging.list_images(dirs[0])[0]).get("NAXIS", 2)) == 3
        except Exception:
            color = False
        opts = {"weight": "wfwhm" if self.weight.index() == 0 else "",
                "framing": "min" if self.framing.index() == 0 else "max", "color": color}
        script = siril.stack_script(dirs, self.cur_work, out, opts)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.cur_flt, self.cur_n, self.cur_nights = flt, sum(len(imaging.list_images(d)) for d in dirs), len(dirs)
        self.stage = _("bilder werden eingelesen")
        self.stage_i = -1
        self._show_stage()
        self.run = siril.SirilRun(self.exe, script, self.cur_work, self)
        self.run.raw.connect(self._siril_line)
        self.run.progress.connect(self._progress)
        self.run.finished.connect(self._job_done)
        self.run.start()

    def _siril_line(self, line: str):
        l = line.lower()
        order = [(("register", "registrier", "registration"), _("sterne werden gesucht und bilder ausgerichtet")),
                 (("seqapplyreg", "applying registration", "registrierung anwenden"), _("bilder werden übereinandergelegt")),
                 (("stack ", "stacking", "stapel"), _("bilder werden zusammengerechnet"))]
        for i in range(len(order) - 1, -1, -1):          # nur vorwärts: spätere Stufe zuerst prüfen
            keys, stage = order[i]
            if any(k in l for k in keys):
                if i >= getattr(self, "stage_i", -1):
                    self.stage_i, self.stage = i, stage
                break
        self._show_stage()

    def _show_stage(self):
        el = time.time() - self.t0
        self.status.setText(_("{0}: {1} bilder aus {2} {3} · {4} … ({5})").format(self.cur_flt, self.cur_n, self.cur_nights, _('nacht') if self.cur_nights == 1 else _('nächten'), self.stage, fmt_dur(el)))

    def _progress(self, v):
        if v >= 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(v)

    def _job_done(self, ok, msg):
        self.run = None
        result = self.cur_out + ".fit"
        if ok and os.path.isfile(result):
            self.done_files.append(result)
            for d in self.cur_dirs:
                try:
                    with open(os.path.join(d, ".gestackt"), "w", encoding="utf-8") as fh:
                        fh.write(os.path.basename(result) + "\n")
                except OSError:
                    pass
            self.main.log(_("Stack fertig: {0}").format(result))
            shutil.rmtree(self.cur_work, ignore_errors=True)
            self.next_job()
        else:
            self.main.log(_("Siril-Fehler beim Stacken: {0} (Arbeitsordner bleibt zur Ansicht: {1})").format(msg, self.cur_work))
            self.jobs = []
            self.finish(False, msg)

    def cancel(self):
        self.jobs = []
        if self.run is not None:
            self.run.cancel()

    def finish(self, ok, msg=""):
        self.bar.setVisible(False)
        self.cancel_btn.setEnabled(False)
        self.main.set_busy(False)
        el = time.time() - self.t0
        if ok:
            lines = [_("✔ fertig nach {0}").format(fmt_dur(el))]
            for f in self.done_files:
                flt, n, nights = self.job_info.get(f, ("", 0, []))
                cnt, live = stack_facts(f)
                used = _("{0} von {1} bildern").format(cnt, n) if cnt and cnt != n else _("alle {0} bilder").format(n)
                lines.append(_("{0}: {1} gestackt aus {2} {3} ({4})").format(flt, used, len(nights), _('nacht') if len(nights) == 1 else _('nächten'), ', '.join(short(x) for x in nights))
                             + (_(" · {0} belichtung").format(fmt_live(live)) if live else ""))
            txt = "\n".join(lines)
            self.s_run.set_state("done")
            self.s_res.set_state("done")
            self.steps.select(2, emit=False)
        else:
            txt = _("✖ nicht fertig geworden: {0}").format(msg)
            self.s_run.set_state("warn")
        show_status(self.status, txt)
        self.status.setProperty("state", "ok" if ok else "error")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.main.notify(_("stacken"), txt.replace("\n", " · ").lstrip("✔✖ "))
        self.fill_results(select=self.done_files[-1] if self.done_files else "")
        self.update_summary()

    # ------------------------------------------------------------------------
    def fill_results(self, select: str = ""):
        self.results.blockSignals(True)
        self.results.clear()
        d = os.path.join(self.project_dir(), "stacks")
        files = sorted(imaging.list_images(d), key=os.path.getmtime, reverse=True) if os.path.isdir(d) else []
        for f in files:
            it = QListWidgetItem(f"{os.path.basename(f)}   ·   {time.strftime('%d.%m. %H:%M', time.localtime(os.path.getmtime(f)))}")
            it.setData(Qt.UserRole, f)
            self.results.addItem(it)
        self.results.blockSignals(False)
        self.s_res.set_subtitle((_("{0} stack").format(len(files)) if len(files) == 1 else _("{0} stacks").format(len(files))) if files else _("noch keine"))
        if files:
            row = next((i for i, f in enumerate(files) if f == select), 0)
            self.results.setCurrentRow(row)
        else:
            self.view.set_pixmap(QPixmap())
            self.caption.setText("")

    def show_stack(self, it):
        if it is None:
            return
        p = it.data(Qt.UserRole)
        try:
            img = imaging.load_image(p)
            rgb = stretched_rgb(_read_stack(p))         # in farbe und richtig herum, wie beim speichern als jpg
        except Exception as e:
            self.caption.setText(_("nicht lesbar: {0}").format(e))
            return
        hgt, w, _x = rgb.shape
        self.view.set_pixmap(QPixmap.fromImage(QImage(rgb.data, w, hgt, 3 * w, QImage.Format_RGB888).copy()))
        cnt, live = stack_facts(p)
        extra = (_("{0} bilder · ").format(cnt) if cnt else "") + (_("{0} belichtung · ").format(fmt_live(live)) if live else "")
        self.caption.setText(_("{0}\n{1}{2} × {3} px · {4} · vorschau mit auto-stretch").format(os.path.basename(p), extra, img.width, img.height, _("farbe") if img.channels == 3 else _("mono")))

    def _buttons(self, stacked: bool):
        """Ein Hauptknopf: »stacken«, solange etwas Neues dabei ist – danach »weiter: bearbeiten«."""
        self.start_btn.setText(_("nochmal stacken") if stacked else _("stacken →"))
        self.start_btn.setObjectName("" if stacked else "primary")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        self.edit_btn.setVisible(stacked)
        if self.run is None:
            for s in (self.s_run, self.s_res):
                s.set_state("done" if stacked else "open")
            self.steps.select(2 if stacked else 0, emit=False)

    def save_as(self):
        it = self.results.currentItem()
        if it is None:
            return
        src = it.data(Qt.UserRole)
        base = os.path.splitext(os.path.basename(src))[0]
        start = os.path.join(self.main.settings.value("stack/save_dir", plat.std_dir("desktop"), str), base)
        filters = [_("FITS 32 bit – original, linear (für Siril, PixInsight) (*.fit)"),
                   _("TIFF 16 bit – linear (für Photoshop, Affinity, PixInsight) (*.tif)"),
                   _("JPG – gestreckte vorschau zum zeigen (*.jpg)")]
        path, flt = QFileDialog.getSaveFileName(self, _("stack speichern unter"), start + ".fit", ";;".join(filters))
        if not path:
            return
        ext = {0: ".fit", 1: ".tif", 2: ".jpg"}[filters.index(flt) if flt in filters else 0]
        if not path.lower().endswith(ext):
            path = os.path.splitext(path)[0] + ext
        self.main.settings.setValue("stack/save_dir", os.path.dirname(path))
        try:
            export_stack(src, path)
        except Exception as e:
            dialogs.warn(self, _("nicht gespeichert"), _("{0} konnte nicht geschrieben werden.").format(os.path.basename(path)),
                         note=str(e))
            return
        self.main.log(_("Stack gespeichert: {0}").format(path))
        self.caption.setText(self.caption.text().split("\n✔")[0] + _("\n✔ gespeichert: {0}").format(path))

    def _step_clicked(self, i: int):
        if i == 2 and self.results.count():
            self.results.setCurrentRow(0)
            self.results.setFocus()
        elif i == 0:
            self.nights.setFocus()

    def reveal(self):
        it = self.results.currentItem()
        reveal_in_finder(it.data(Qt.UserRole) if it else os.path.join(self.project_dir(), "stacks"))
