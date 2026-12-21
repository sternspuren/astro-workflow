# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Astro Workflow – holen, sichten, stacken, bearbeiten, teilen."""
from __future__ import annotations

from i18n import _
import hilfe
import plat

import dialogs
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import OrderedDict

from PySide6.QtCore import (QObject, QProcess, QRunnable, QSettings, QSize, Qt, QThread,
                            QThreadPool, QTimer, Signal)
from PySide6.QtGui import (QAction, QColor, QIcon, QFont, QImage, QKeySequence, QPainter, QPalette,
                           QPixmap, QShortcut)
from PySide6.QtWidgets import (QMenu, QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
                               QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QGridLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QRadioButton, QSizePolicy, QSplitter,
                               QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

import imaging
import nas
from bgqueue import BackgroundQueue
import theme
from workers import TransferWorker, folder_files, human_size
from blink import BlinkTab
from holen import HolenPage
from sichten import SichtenPage
from stacken import StackPage
from bearbeiten import EditPage
from teilen import SharePage
from settings_page import Config, SettingsDialog

APP_NAME = _("Astro Workflow")
APP_VERSION = "3.1.1"


# =================================================================================
# Kleine Bausteine
# =================================================================================
from widgets import ChoiceCards, PathRow, StepList, hint, reveal_in_finder  # noqa: E402


def fmt_duration(sec: float) -> str:
    sec = int(round(sec))
    if sec < 60:
        return f"{sec} s"
    m, s = divmod(sec, 60)
    if m < 60:
        return _("{0}:{1:02d} min").format(m, s)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d} h"


# =================================================================================
# Schritt 2 – BlurXTerminator
# =================================================================================
find_rc_astro = plat.find_rc_astro


class BxtTab(QWidget):
    done = Signal(str, str)     # Quelle, Ziel
    ended = Signal(bool)        # immer am Ende: True = ohne Fehler

    def __init__(self, main: "MainWindow"):
        super().__init__()
        self.main = main
        self.proc: QProcess | None = None
        self.queue: list[str] = []
        self.total = 0
        self.index = 0
        self.stats = {}
        self.durations: list[float] = []
        self.img_start = 0.0
        self.cancelled = False
        self.current_out = ""
        self.output_tail = ""

        lay = QVBoxLayout(self)
        lay.setSpacing(14)
        head = QLabel(_("kalibrieren & bxt"))
        head.setObjectName("h1")
        lay.addWidget(head)
        lead = QLabel(_("Siril kalibriert die behaltenen Lights mit Darks und Flats und debayert Farbbilder. Danach "
                      "korrigiert BlurXTerminator die Sterne in jedem Einzelbild. Alles läuft im Hintergrund, die "
                      "Ergebnisse landen neben den Originalen."))
        lead.setObjectName("lead")
        lead.setWordWrap(True)
        lay.addWidget(lead)
        self.count_label = QLabel("")
        self.count_label.setObjectName("hint")
        lay.addWidget(self.count_label)

        # --- Programm (Pfad und Lizenz stehen in den Einstellungen) ---
        box_rc = QGroupBox(_("RC-Astro"))
        box_rc.setVisible(False)
        f0 = QFormLayout(box_rc)
        self.rc_row = PathRow(_("Pfad zu rc-astro"), mode="file")
        self.rc_row.finder.setText(_("Suchen"))
        self.rc_row.finder.clicked.disconnect()
        self.rc_row.finder.clicked.connect(self.auto_find)
        f0.addRow(_("Programm:"), self.rc_row)
        lic_row = QHBoxLayout()
        self.lic_btn = QPushButton(_("Lizenz prüfen"))
        self.lic_btn.clicked.connect(self.check_license)
        self.lic_label = QLabel("")
        lic_row.addWidget(self.lic_btn)
        lic_row.addWidget(self.lic_label, 1)
        f0.addRow("", lic_row)
        lay.addWidget(box_rc)

        # --- Ordner (legt sichten im Hintergrund fest) ---
        box_dirs = QGroupBox(_("Ordner"))
        box_dirs.setVisible(False)
        f1 = QFormLayout(box_dirs)
        self.src_row = PathRow(_("Ordner mit den Rohbildern"))
        self.src_row.changed.connect(self.update_counts)
        f1.addRow(_("Quelle:"), self.src_row)
        self.dst_row = PathRow(_("Ordner für die bearbeiteten Bilder"))
        self.dst_row.changed.connect(self.update_counts)
        dst_line = QHBoxLayout()
        dst_line.addWidget(self.dst_row, 1)
        self.suggest_btn = QPushButton(_("Vorschlag"))
        self.suggest_btn.setToolTip(_("Zielordner neben der Quelle: <Quellname>_BXT"))
        self.suggest_btn.clicked.connect(self.suggest_target)
        dst_line.addWidget(self.suggest_btn)
        f1.addRow(_("Ziel:"), dst_line)
        self.existing = QComboBox()
        self.existing.addItems([_("Überspringen"), _("Überschreiben")])
        f1.addRow(_("Datei existiert im Ziel:"), self.existing)
        lay.addWidget(box_dirs)

        # --- Einstellungen ---
        box_set = QGroupBox(_("einstellungen"))
        g = QGridLayout(box_set)
        g.setContentsMargins(16, 18, 16, 16)
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(12)
        # Modus als Auswahlkarten; die Radio-Buttons bleiben unsichtbar als Zustandsträger
        self.mode_sharpen = QRadioButton(_("schärfen und korrigieren"))
        self.mode_correct = QRadioButton(_("nur korrigieren (correct only)"))
        grp = QButtonGroup(self)
        grp.addButton(self.mode_sharpen)
        grp.addButton(self.mode_correct)
        self.mode_cards = ChoiceCards([
            (_("nur korrigieren"), _("richtet verformte Sterne, schärft nicht – empfohlen für einzelbilder")),
            (_("schärfen und korrigieren"), _("zusätzlich schärfen – eher für den fertigen stack"))])
        self.mode_cards.changed.connect(lambda i: (self.mode_correct if i == 0 else self.mode_sharpen).setChecked(True))
        self.mode_sharpen.toggled.connect(self.update_enabled)
        g.addWidget(self.mode_cards, 0, 0, 1, 5)

        def spin(lo, hi, step, dec=2):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setDecimals(dec)
            return s
        self.sp_stars = spin(0, 0.7, 0.05)
        self.sp_halos = spin(-0.5, 0.5, 0.05)
        self.sp_nonst = spin(0, 1, 0.05)
        self.auto_radius = QCheckBox(_("psf-radius automatisch"))
        self.auto_radius.toggled.connect(self.update_enabled)
        self.sp_radius = spin(0, 8, 0.1)
        for sp in (self.sp_stars, self.sp_halos, self.sp_nonst, self.sp_radius):
            sp.setMaximumWidth(160)
        g.addWidget(QLabel(_("sterne schärfen")), 1, 0)
        g.addWidget(self.sp_stars, 1, 1)
        g.addWidget(QLabel(_("sternhalos anpassen")), 1, 2)
        g.addWidget(self.sp_halos, 1, 3)
        g.addWidget(QLabel(_("nichtstellar schärfen")), 2, 0)
        g.addWidget(self.sp_nonst, 2, 1)
        g.addWidget(self.auto_radius, 2, 2)
        g.addWidget(self.sp_radius, 2, 3)
        reset = QPushButton(_("standardwerte"))
        reset.clicked.connect(self.reset_values)
        g.addWidget(reset, 3, 3)
        self.sharpen_widgets = [g.itemAt(i).widget() for i in range(g.count())
                                if g.itemAt(i).widget() is not None and g.itemAt(i).widget() is not self.mode_cards]
        g.setColumnStretch(4, 1)
        lay.addWidget(box_set)
        tip = QLabel(_("Für Einzelbilder vor dem Stacken reicht meist »nur korrigieren«. Geschärft wird später am "
                     "fertigen Stack. Bilder, die schon bearbeitet wurden, werden übersprungen."))
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        # --- Start ---
        row = QHBoxLayout()
        self.start_btn = QPushButton(_("bxt starten →"))
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton(_("abbrechen"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        row.addWidget(self.start_btn)
        lay.addLayout(row)
        self.bar = QProgressBar()
        lay.addWidget(self.bar)
        self.status = QLabel("")
        self.status.setObjectName("status")
        lay.addWidget(self.status)

        nrow = QHBoxLayout()
        self.view_btn = QPushButton(_("ergebnisse ansehen"))
        self.view_btn.clicked.connect(lambda: self.main.show_in_viewer(self.dst_row.path()))
        self.next_btn = QPushButton(_("weiter: messen && fein aussortieren →"))
        self.next_btn.setObjectName("primary")
        self.next_btn.clicked.connect(lambda: self.main.sichten.go(3))
        for b in (self.view_btn, self.next_btn):
            b.setVisible(False)
            nrow.addWidget(b)
        nrow.addStretch(1)
        lay.addLayout(nrow)
        lay.addStretch(1)

        self.tick = QTimer(self)
        self.tick.setInterval(500)
        self.tick.timeout.connect(self.update_status)

        self.load_settings()

    # ---------- Einstellungen ----------
    def load_settings(self):
        s = self.main.settings
        rc = s.value("bxt/rc_path", "", str)
        if not rc or not os.path.isfile(rc):
            rc = find_rc_astro()
        self.rc_row.set_path(rc, emit=False)
        self.src_row.set_path(s.value("bxt/source", "", str), emit=False)
        self.dst_row.set_path(s.value("bxt/target", "", str), emit=False)
        self.existing.setCurrentIndex(s.value("bxt/existing", 0, int))
        if s.value("bxt/mode", "sharpen", str) == "correct":
            self.mode_correct.setChecked(True)
        else:
            self.mode_sharpen.setChecked(True)
        self.sp_stars.setValue(s.value("bxt/stars", 0.50, float))
        self.sp_halos.setValue(s.value("bxt/halos", 0.00, float))
        self.sp_nonst.setValue(s.value("bxt/nonstellar", 0.90, float))
        self.auto_radius.setChecked(s.value("bxt/auto_radius", True, bool))
        self.sp_radius.setValue(s.value("bxt/radius", 0.0, float))
        self.update_enabled()
        self.update_counts()

    def save_settings(self):
        s = self.main.settings
        s.setValue("bxt/rc_path", self.rc_row.path())
        s.setValue("bxt/source", self.src_row.path())
        s.setValue("bxt/target", self.dst_row.path())
        s.setValue("bxt/existing", self.existing.currentIndex())
        s.setValue("bxt/mode", "correct" if self.mode_correct.isChecked() else "sharpen")
        s.setValue("bxt/stars", self.sp_stars.value())
        s.setValue("bxt/halos", self.sp_halos.value())
        s.setValue("bxt/nonstellar", self.sp_nonst.value())
        s.setValue("bxt/auto_radius", self.auto_radius.isChecked())
        s.setValue("bxt/radius", self.sp_radius.value())

    def reset_values(self):
        self.sp_stars.setValue(0.50)
        self.sp_halos.setValue(0.00)
        self.sp_nonst.setValue(0.90)
        self.auto_radius.setChecked(True)
        self.sp_radius.setValue(0.0)

    def update_enabled(self):
        sharpen = self.mode_sharpen.isChecked()
        if hasattr(self, "mode_cards"):
            self.mode_cards.set_index(1 if sharpen else 0)
            for w in getattr(self, "sharpen_widgets", []):
                w.setVisible(sharpen)
        for w in (self.sp_stars, self.sp_halos, self.sp_nonst, self.auto_radius):
            w.setEnabled(sharpen)
        self.sp_radius.setEnabled(sharpen and not self.auto_radius.isChecked())

    def set_source(self, folder: str, dst: str = ""):
        self.src_row.set_path(folder)
        if dst:
            self.dst_row.set_path(dst)
        else:
            self.suggest_target()

    def suggest_target(self):
        src = self.src_row.path().rstrip("/")
        if src:
            self.dst_row.set_path(src + "_BXT")

    def update_counts(self):
        src = self.src_row.path()
        if not src:
            self.count_label.setText("")
            return
        state = nas.probe(src, timeout=1.5)
        if state != nas.OK:
            self.count_label.setText(_("Quellordner {0}.").format(nas.text(state)))
            return
        files = imaging.list_images(src)
        size = sum(os.path.getsize(f) for f in files)
        txt = _("{0} bilder in dieser nacht ({1})").format(len(files), human_size(size))
        dst = self.dst_row.path()
        if dst and os.path.isdir(dst):
            existing = sum(1 for f in files if os.path.exists(os.path.join(dst, os.path.basename(f))))
            if existing == len(files) and files:
                txt += _(" · alle schon mit bxt bearbeitet")
            elif existing:
                txt += _(" · {0} schon bearbeitet, {1} kommen dazu").format(existing, len(files) - existing)
        self.count_label.setText(txt)

    def auto_find(self):
        p = find_rc_astro()
        if p:
            self.rc_row.set_path(p)
            self.main.log(_("rc-astro gefunden: {0}").format(p))
        else:
            dialogs.info(self, _("rc-astro nicht gefunden"), _("Das Programm wurde nicht automatisch gefunden. "
                         "Bitte über »Wählen …« selbst auswählen."))

    @staticmethod
    def license_text(rc: str) -> str:
        if not rc or not os.path.isfile(rc):
            return _("rc-astro nicht gefunden")
        try:
            out = subprocess.run([rc, "bxt", "--license"], capture_output=True, text=True, timeout=60)
            text = (out.stdout + out.stderr).strip()
            return text.splitlines()[-1] if text else _("rückgabewert {0}").format(out.returncode)
        except Exception as e:
            return _("fehler: {0}").format(e)

    def check_license(self):
        rc = self.rc_row.path()
        if not rc or not os.path.isfile(rc):
            self.lic_label.setText(_("rc-astro nicht gefunden"))
            return
        try:
            out = subprocess.run([rc, "bxt", "--license"], capture_output=True, text=True, timeout=60)
            text = (out.stdout + out.stderr).strip()
            self.lic_label.setText(text.splitlines()[-1] if text else _("Rückgabewert {0}").format(out.returncode))
            self.main.log(_("Lizenzstatus BlurXTerminator:\n") + text)
        except Exception as e:
            self.lic_label.setText(_("Fehler: {0}").format(e))

    # ---------- Ablauf ----------
    def build_args(self, src: str, out: str) -> list[str]:
        args = ["bxt", src]
        if self.mode_correct.isChecked():
            args.append("--correct-only")
        else:
            args += ["--sharpen-stars", f"{self.sp_stars.value():.2f}",
                     "--adjust-star-halos", f"{self.sp_halos.value():.2f}",
                     "--sharpen-nonstellar", f"{self.sp_nonst.value():.2f}"]
            if not self.auto_radius.isChecked():
                args += ["--no-ansr", "--nonstellar-radius", f"{self.sp_radius.value():.2f}"]
        args += ["--output", out]
        if self.existing.currentIndex() == 1:
            args.append("--overwrite")
        return args

    def settings_text(self) -> str:
        if self.mode_correct.isChecked():
            return _("nur korrigieren")
        t = (_("Sterne {0:.2f}, Halos {1:.2f}, Nichtstellar {2:.2f}").format(self.sp_stars.value(), self.sp_halos.value(), self.sp_nonst.value()))
        t += _(", Radius auto") if self.auto_radius.isChecked() else _(", Radius {0:.2f}").format(self.sp_radius.value())
        return t

    def start(self):
        rc, src, dst = self.rc_row.path(), self.src_row.path(), self.dst_row.path()
        if not rc or not os.path.isfile(rc):
            if dialogs.ask(self, _("rc-astro nicht gefunden"), _("Bitte in den Einstellungen festlegen, wo das Programm "
                           "rc-astro liegt."), ok=_("einstellungen öffnen →")):
                self.main.open_settings()
            return
        if not src or not os.path.isdir(src):
            dialogs.warn(self, _("bxt kann nicht starten"), _("Bitte einen gültigen Quellordner wählen."))
            return
        if not dst:
            dialogs.warn(self, _("bxt kann nicht starten"), _("Bitte einen Zielordner wählen."))
            return
        if os.path.realpath(src) == os.path.realpath(dst):
            dialogs.warn(self, _("bxt kann nicht starten"), _("Quelle und Ziel sind identisch – damit würden die "
                         "Originale überschrieben. Bitte einen anderen Zielordner wählen."))
            return
        files = imaging.list_images(src)
        if not files:
            dialogs.warn(self, _("bxt kann nicht starten"), _("Im Quellordner liegen keine FITS-, XISF- oder TIFF-Dateien."))
            return
        os.makedirs(dst, exist_ok=True)
        self.save_settings()

        self.queue = files
        self.total = len(files)
        self.index = 0
        self.durations = []
        self.cancelled = False
        self.stats = {"ok": 0, "fail": 0, "skip": 0}
        self.run_start = time.time()
        self.log_file = os.path.join(dst, "BXT-Log.txt")
        self.file_log(_("=== {0} – {1} Dateien aus {2} – {3} ===").format(time.strftime('%Y-%m-%d %H:%M:%S'), self.total, src, self.settings_text()))
        self.main.log(_("── BlurXTerminator: {0} Bilder, {1}").format(self.total, self.settings_text()))
        self.bar.setMaximum(self.total)
        self.bar.setValue(0)
        self.view_btn.setVisible(False)
        self.next_btn.setVisible(False)
        self.status.setProperty("state", "")
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.main.set_busy(True)
        self.tick.start()
        self.next_file()

    def file_log(self, line: str):
        try:
            with open(self.log_file, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def next_file(self):
        while self.index < self.total and not self.cancelled:
            src = self.queue[self.index]
            name = os.path.basename(src)
            out = os.path.join(self.dst_row.path(), name)
            if self.existing.currentIndex() == 0 and os.path.exists(out):
                self.stats["skip"] += 1
                self.file_log(_("übersprungen (existiert): {0}").format(name))
                self.index += 1
                self.bar.setValue(self.index)
                continue
            self.current_out = out
            self.output_tail = ""
            self.img_start = time.time()
            self.proc = QProcess(self)
            self.proc.setProcessChannelMode(QProcess.MergedChannels)
            self.proc.readyReadStandardOutput.connect(self.read_output)
            self.proc.finished.connect(self.on_proc_finished)
            self.proc.errorOccurred.connect(self.on_proc_error)
            self.proc.start(self.rc_row.path(), self.build_args(src, out))
            self.update_status()
            return
        self.finish()

    def read_output(self):
        if self.proc:
            data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
            self.output_tail = (self.output_tail + data)[-2000:]

    def on_proc_error(self, err):
        if err == QProcess.FailedToStart:
            self.output_tail += _("\nrc-astro konnte nicht gestartet werden.")
            self.on_proc_finished(-1, QProcess.CrashExit)

    def on_proc_finished(self, code, status):
        if self.proc is None:
            return
        proc, self.proc = self.proc, None
        proc.deleteLater()
        name = os.path.basename(self.queue[self.index])
        dur = time.time() - self.img_start
        if self.cancelled:
            # halb geschriebene Ausgabedatei des abgebrochenen Bildes entfernen
            try:
                if os.path.exists(self.current_out) and os.path.getmtime(self.current_out) >= self.img_start - 1:
                    os.remove(self.current_out)
            except OSError:
                pass
            self.finish()
            return
        if code == 0 and os.path.exists(self.current_out):
            self.stats["ok"] += 1
            self.durations.append(dur)
            self.file_log(f"OK: {name} ({dur:.0f} s)")
        else:
            self.stats["fail"] += 1
            tail = " | ".join(self.output_tail.strip().splitlines()[-4:])
            self.file_log(_("FEHLER (Code {0}): {1} – {2}").format(code, name, tail))
            self.main.log(_("FEHLER bei {0}: {1}").format(name, tail))
        self.index += 1
        self.bar.setValue(self.index)
        self.next_file()

    def update_status(self):
        if self.index >= self.total:
            return
        name = os.path.basename(self.queue[self.index])
        elapsed = time.time() - self.img_start
        txt = _("Bild {0} von {1}: {2}   ({3})").format(self.index + 1, self.total, name, fmt_duration(elapsed))
        if self.durations:
            avg = sum(self.durations) / len(self.durations)
            remaining = max(0.0, avg * (self.total - self.index) - elapsed)
            txt += _("\nØ {0} pro Bild – noch etwa {1}").format(fmt_duration(avg), fmt_duration(remaining))
        self.status.setText(txt)

    def cancel(self):
        self.cancelled = True
        if self.proc is not None:
            self.proc.kill()
        else:
            self.finish()

    def finish(self):
        self.tick.stop()
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.main.set_busy(False)
        total_time = fmt_duration(time.time() - self.run_start)
        st = self.stats
        good = not self.cancelled and st["fail"] == 0
        head = _("Abgebrochen") if self.cancelled else (_("Fertig") if st["fail"] == 0 else _("Fertig mit Fehlern"))
        txt = (_("{0}  {1} nach {2} – erfolgreich {3}, Fehler {4}, übersprungen {5}").format('✔' if good else '✖', head, total_time, st['ok'], st['fail'], st['skip']))
        if self.cancelled:
            self.file_log(_("vom Benutzer abgebrochen"))
        self.status.setText(txt)
        self.status.setProperty("state", "ok" if good else "error")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.main.log(txt)
        self.update_counts()
        if (st["ok"] or st["skip"]) and not getattr(self, "embedded", False):
            self.view_btn.setVisible(True)
            self.next_btn.setVisible(True)
            self.done.emit(self.src_row.path(), self.dst_row.path())
        self.ended.emit(good)
        if not getattr(self, "embedded", False):
            self.main.notify(_("BlurXTerminator: {0}").format(head), _("{0} von {1} Bildern bearbeitet").format(st['ok'], self.total))


# =================================================================================
# Schritt 3 – Übernehmen in die Bearbeitungsstruktur
# =================================================================================
class TransferTab(QWidget):
    def __init__(self, main: "MainWindow"):
        super().__init__()
        self.main = main
        self.thread: QThread | None = None
        self.worker: TransferWorker | None = None
        self.raw_dir = ""

        lay = QVBoxLayout(self)
        box = QGroupBox(_("Ordner"))
        form = QFormLayout(box)
        self.src_row = PathRow(_("Ordner mit den bearbeiteten Bildern (z. B. das BXT-Ziel)"))
        self.src_row.changed.connect(self.update_preview)
        form.addRow(_("Von:"), self.src_row)
        dst_line = QHBoxLayout()
        self.dst_combo = QComboBox()
        self.dst_combo.setEditable(True)
        self.dst_combo.setInsertPolicy(QComboBox.NoInsert)
        self.dst_combo.lineEdit().setPlaceholderText(_("Ordner in deiner Bearbeitungsstruktur"))
        self.dst_combo.currentTextChanged.connect(lambda _x: self.update_preview())
        self.dst_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        choose = QPushButton(_("Wählen …"))
        choose.clicked.connect(self.choose_dst)
        finder = QPushButton(_("Im Finder"))
        finder.clicked.connect(lambda: reveal_in_finder(self.dst()))
        dst_line.addWidget(self.dst_combo, 1)
        dst_line.addWidget(choose)
        dst_line.addWidget(finder)
        form.addRow(_("Nach:"), dst_line)
        self.images_only = QCheckBox(_("Nur Bilddateien (FITS, XISF, TIFF) – Protokolle usw. bleiben liegen"))
        self.images_only.toggled.connect(self.update_preview)
        form.addRow("", self.images_only)
        lay.addWidget(box)

        box2 = QGroupBox(_("Nach erfolgreicher Prüfung"))
        v2 = QVBoxLayout(box2)
        self.del_trash = QRadioButton(_("Quelldateien in den Papierkorb legen (Speicher wird erst beim Leeren frei)"))
        self.del_final = QRadioButton(_("Quelldateien endgültig löschen"))
        grp = QButtonGroup(self)
        grp.addButton(self.del_trash)
        grp.addButton(self.del_final)
        self.rm_empty = QCheckBox(_("Leeren Quellordner anschließend entfernen"))
        self.rm_raw = QCheckBox(_("Auch die unbearbeiteten Rohbilder entfernen"))
        self.rm_raw.toggled.connect(self.update_preview)
        for w in (self.del_trash, self.del_final, self.rm_empty, self.rm_raw):
            v2.addWidget(w)
        self.raw_label = hint("")
        v2.addWidget(self.raw_label)
        lay.addWidget(box2)
        lay.addWidget(hint(_("Liegen Quelle und Ziel auf demselben Laufwerk, werden die Dateien direkt verschoben. "
                           "Sonst wird jede Datei kopiert, per Prüfsumme mit dem Original verglichen und erst "
                           "entfernt, wenn alle Kopien stimmen. Bei Abbruch oder Fehlern wird nichts gelöscht.")))

        self.preview = QLabel("")
        self.preview.setObjectName("status")
        lay.addWidget(self.preview)
        row = QHBoxLayout()
        self.start_btn = QPushButton(_("Übernehmen"))
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton(_("abbrechen"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        row.addWidget(self.start_btn)
        lay.addLayout(row)
        self.bar = QProgressBar()
        lay.addWidget(self.bar)
        self.status = QLabel("")
        self.status.setObjectName("status")
        lay.addWidget(self.status)
        lay.addStretch(1)

        s = main.settings
        recent = s.value("transfer/recent", [], list) or []
        if isinstance(recent, str):
            recent = [recent]
        self.dst_combo.addItems(recent)
        self.dst_combo.setCurrentText(recent[0] if recent else "")
        self.src_row.set_path(s.value("transfer/source", "", str), emit=False)
        self.images_only.setChecked(s.value("transfer/images_only", True, bool))
        if s.value("transfer/delete_mode", "trash", str) == "delete":
            self.del_final.setChecked(True)
        else:
            self.del_trash.setChecked(True)
        self.rm_empty.setChecked(s.value("transfer/rm_empty", True, bool))
        self.set_raw_dir(s.value("bxt/source", "", str))
        self.update_preview()

    def dst(self) -> str:
        return self.dst_combo.currentText().strip()

    def choose_dst(self):
        start = self.dst() if os.path.isdir(self.dst()) else os.path.expanduser("~")
        p = QFileDialog.getExistingDirectory(self, _("Zielordner wählen"), start)
        if p:
            self.dst_combo.setCurrentText(p)

    def set_raw_dir(self, raw: str):
        self.raw_dir = raw or ""
        if self.raw_dir:
            self.rm_raw.setText(_("Auch die unbearbeiteten Rohbilder entfernen").format())
            self.raw_label.setText(_("Rohbilder: {0}  –  nur wenn alles ohne Fehler und Konflikte übernommen wurde").format(self.raw_dir))
        else:
            self.raw_label.setText("")
        self.rm_raw.setEnabled(bool(self.raw_dir))

    def set_from_bxt(self, raw_src: str, bxt_dst: str):
        self.src_row.set_path(bxt_dst)
        self.set_raw_dir(raw_src)

    def update_preview(self):
        src, dst = self.src_row.path(), self.dst()
        if not src:
            self.preview.setText(_("Bitte den Quellordner wählen."))
            return
        state = nas.probe(src, timeout=1.5)
        if state != nas.OK:
            self.preview.setText(_("Quellordner {0}.").format(nas.text(state)))
            return
        if dst and nas.probe(dst, timeout=1.5) == nas.TIMEOUT:
            self.preview.setText(_("Zielordner {0}.").format(nas.text(nas.TIMEOUT)))
            return
        files = folder_files(src, self.images_only.isChecked())
        size = sum(os.path.getsize(f) for f in files)
        txt = _("{0} Dateien ({1})").format(len(files), human_size(size))
        if dst and os.path.isdir(dst):
            clash = sum(1 for f in files if os.path.exists(os.path.join(dst, os.path.basename(f))))
            existing_imgs = len(imaging.list_images(dst))
            txt += _(" → Zielordner enthält schon {0} Bilder").format(existing_imgs)
            if clash:
                txt += _("; {0} Namen gibt es dort bereits (identische werden erkannt, abweichende bleiben unangetastet)").format(clash)
            try:
                free = shutil.disk_usage(dst).free
                if os.stat(src).st_dev != os.stat(dst).st_dev and free < size * 1.05:
                    txt += _("\n⚠ Auf dem Ziellaufwerk ist nur {0} frei!").format(human_size(free))
            except OSError:
                pass
        elif dst:
            txt += _(" → Zielordner wird neu angelegt")
        self.preview.setText(txt)

    def start(self):
        src, dst = self.src_row.path(), self.dst()
        if not src or not os.path.isdir(src):
            dialogs.warn(self, _("übergeben nicht möglich"), _("Bitte einen gültigen Quellordner wählen."))
            return
        if not dst:
            dialogs.warn(self, _("übergeben nicht möglich"), _("Bitte einen Zielordner wählen."))
            return
        if os.path.realpath(src) == os.path.realpath(dst):
            dialogs.warn(self, _("übergeben nicht möglich"), _("Quelle und Ziel sind identisch."))
            return
        files = folder_files(src, self.images_only.isChecked())
        if not files:
            dialogs.info(self, _("nichts zu übergeben"), _("Im Quellordner liegen keine passenden Dateien."))
            return
        mode = "delete" if self.del_final.isChecked() else "trash"
        raw = self.raw_dir if (self.rm_raw.isChecked() and self.raw_dir) else None
        what = _("endgültig gelöscht") if mode == "delete" else _("in den Papierkorb gelegt")
        msg = (_("{0} Dateien werden nach\n{1}\nübernommen.\n\nDanach werden die geprüften Quelldateien {2}.").format(len(files), dst, what))
        if raw:
            n_raw = len(imaging.list_images(raw))
            msg += _("\n\nZusätzlich werden {0} Rohbilder aus\n{1}\n{2}.").format(n_raw, raw, what)
        if not dialogs.ask(self, _("an stacken übergeben"), msg, ok=_("übergeben →")):
            return

        s = self.main.settings
        recent = [dst] + [self.dst_combo.itemText(i) for i in range(self.dst_combo.count())
                          if self.dst_combo.itemText(i) != dst]
        recent = recent[:10]
        s.setValue("transfer/recent", recent)
        s.setValue("transfer/source", src)
        s.setValue("transfer/images_only", self.images_only.isChecked())
        s.setValue("transfer/delete_mode", mode)
        s.setValue("transfer/rm_empty", self.rm_empty.isChecked())
        self.dst_combo.blockSignals(True)
        self.dst_combo.clear()
        self.dst_combo.addItems(recent)
        self.dst_combo.setCurrentText(dst)
        self.dst_combo.blockSignals(False)

        self.main.viewer_tab.load_recent_destinations()
        self.main.log(_("── Übernehmen: {0} → {1}").format(src, dst))
        self.thread = QThread()
        self.worker = TransferWorker(src, dst, self.images_only.isChecked(), mode,
                                     self.rm_empty.isChecked(), raw)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self.worker.log.connect(self.main.log)
        self.worker.finished.connect(self.on_finished)
        self.worker.finished.connect(self.thread.quit)
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.status.setProperty("state", "")
        self.main.set_busy(True)
        self.thread.start()

    def cancel(self):
        if self.worker:
            self.worker.cancel()

    def on_progress(self, i, n, name):
        self.bar.setMaximum(max(n, 1))
        self.bar.setValue(i)
        self.status.setText(_("{0} von {1}: {2}").format(i, n, name) if name else _("Prüfung abgeschlossen, räume auf …"))

    def on_finished(self, r: dict):
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.main.set_busy(False)
        moved = r["copied"] + r["moved"]
        parts = [_("übernommen {0}").format(moved)]
        if r["identical"]:
            parts.append(_("schon vorhanden {0}").format(r['identical']))
        if r["conflicts"]:
            parts.append(_("Konflikte {0}").format(r['conflicts']))
        if r["errors"]:
            parts.append(_("Fehler {0}").format(r['errors']))
        if r["removed"]:
            parts.append(_("Quellen entfernt {0}").format(r['removed']))
        if r["raw_removed"]:
            parts.append(_("Rohbilder entfernt {0}").format(r['raw_removed']))
        ok = not (r["cancelled"] or r["errors"] or r["conflicts"])
        head = _("Abgebrochen") if r["cancelled"] else (_("Fertig") if ok else _("Fertig mit Hinweisen"))
        txt = f"{'✔' if ok else '✖'}  {head} – " + ", ".join(parts)
        self.status.setText(txt)
        self.status.setProperty("state", "ok" if ok else "error")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.main.log(txt)
        self.update_preview()
        self.main.notify(_("Übernehmen: {0}").format(head), ", ".join(parts))


# =================================================================================
# Phasen ohne eigene Oberfläche (noch)
# =================================================================================
class SoonPage(QWidget):
    def __init__(self, title: str, text: str, items: list[str]):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(48, 40, 48, 40)
        v.setSpacing(14)
        h = QLabel(title)
        h.setObjectName("h1")
        v.addWidget(h)
        lead = QLabel(text)
        lead.setObjectName("lead")
        lead.setWordWrap(True)
        v.addWidget(lead)
        for it in items:
            lab = QLabel("○  " + it)
            lab.setObjectName("hint")
            v.addWidget(lab)
        v.addStretch(1)


# =================================================================================
# Hauptfenster
# =================================================================================
PHASES = ["holen", "sichten", "stacken", "bearbeiten", "teilen"]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("AstroWorkflow", "AstroWorkflow")
        self.cfg = Config(self.settings)
        self.setWindowTitle(APP_NAME)
        self.busy = False

        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        header = QWidget()
        header.setObjectName("header")
        header.setAttribute(Qt.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(18, 0, 18, 0)
        hl.setSpacing(6)
        icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")
        if os.path.isfile(icon_path):
            ic = QLabel()
            ic.setPixmap(QPixmap(icon_path).scaled(30, 30, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            hl.addWidget(ic)
        name = QPushButton(_("astro workflow"))
        name.setObjectName("appname")
        name.setFlat(True)
        name.setCursor(Qt.PointingHandCursor)
        name.setToolTip(_("über astro workflow"))
        name.clicked.connect(lambda: hilfe.show_about(self, APP_VERSION))
        hl.addWidget(name)
        hl.addSpacing(26)
        self.phase_btns = []
        grp = QButtonGroup(self)
        for i, p in enumerate(PHASES):
            if i:
                sep = QLabel("›")
                sep.setObjectName("sep")
                hl.addWidget(sep)
            b = QPushButton(_(p))
            b.setObjectName("phase")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            grp.addButton(b, i)
            b.clicked.connect(lambda _x=False, i=i: self.set_phase(i))
            hl.addWidget(b)
            self.phase_btns.append(b)
        hl.addStretch(1)
        self.bg_btn = QPushButton("")
        self.bg_btn.setObjectName("phase")
        self.bg_btn.setCursor(Qt.PointingHandCursor)
        self.bg_btn.setVisible(False)
        self.bg_btn.clicked.connect(self._bg_menu)
        hl.addWidget(self.bg_btn)
        hl.addSpacing(14)
        self.help_btn = QPushButton("?")
        self.help_btn.setObjectName("phase")
        self.help_btn.setToolTip(_("Hilfe zu diesem Bereich (F1)"))
        self.help_btn.setCursor(Qt.PointingHandCursor)
        self.help_btn.clicked.connect(self.toggle_help)
        hl.addWidget(self.help_btn)
        gear = QPushButton(_("einstellungen"))
        gear.setObjectName("phase")
        gear.clicked.connect(self.open_settings)
        hl.addWidget(gear)
        v.addWidget(header)
        self.app_version = APP_VERSION
        self.help_win = None
        self._help_topic_override = ""
        self._help_last = ("", -1)
        self._help_timer = QTimer(self)
        self._help_timer.setInterval(400)
        self._help_timer.timeout.connect(self._help_sync)
        self._help_timer.start()
        hilfe.install_shortcuts(self, self.toggle_help)

        split = QSplitter(Qt.Vertical)
        split.setHandleWidth(1)
        self.pages = QStackedWidget()
        split.addWidget(self.pages)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setObjectName("log")
        self.log_view.setMaximumBlockCount(5000)
        split.addWidget(self.log_view)
        split.setSizes([800, 90])
        split.setStretchFactor(0, 1)
        v.addWidget(split, 1)
        self.setCentralWidget(central)

        self.bg = BackgroundQueue(self)
        self.bg.changed.connect(self._bg_changed)
        self.bg.batch_done.connect(self._bg_batch_done)

        # Werkzeuge aus Version 1, jetzt in »sichten«
        self.bxt_tab = BxtTab(self)
        self.transfer_tab = TransferTab(self)
        self.viewer_tab = BlinkTab(self)
        self.bxt_tab.done.connect(self.transfer_tab.set_from_bxt)

        self.holen = HolenPage(self)
        self.sichten = SichtenPage(self)
        self.pages.addWidget(self.holen)
        self.pages.addWidget(self.sichten)
        self.stacken = StackPage(self)
        self.pages.addWidget(self.stacken)
        self.bearbeiten = EditPage(self)
        self.pages.addWidget(self.bearbeiten)
        self.teilen = SharePage(self)
        self.pages.addWidget(self.teilen)

        geo = self.settings.value("ui/geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1440, 900)
        last_view = self.settings.value("viewer/folder", "", str)
        if last_view and nas.probe(last_view, timeout=1.5) == nas.OK:
            self.viewer_tab.folder_row.set_path(last_view)
        self.set_phase(self.settings.value("ui/phase", 0, int))
        self.log(_("{0} {1} gestartet.").format(APP_NAME, APP_VERSION))
        if self.cfg.missing() and not os.environ.get("ASTRO_WORKFLOW_SMOKE"):
            QTimer.singleShot(400, self.first_start)
        self.bg.load()

    # ---------------------------------------------------------------- Hintergrund
    def _bg_changed(self):
        b = self.bg
        total = sum(x["total"] for x in b.batches.values())
        done = sum(x["done"] for x in b.batches.values())
        fails = len(b.failures())
        if b.pending():
            if b.paused_reason:
                txt = _("⏸ {0} · {1} offen").format(b.paused_reason, b.pending())
            else:
                eta = b.eta_text()
                up, down = b.pending_by_dir()
                bits = ([_("↑ rohdaten {0}").format(up)] if up else []) + ([_("↓ arbeitsvorrat {0}").format(down)] if down else [])
                txt = " · ".join(bits) + (f" · {eta}" if eta else "")
            if fails:
                txt += f" · ⚠ {fails}"
        elif fails:
            txt = _("⚠ {0} dateien nicht abgelegt").format(fails)
        else:
            txt = ""
        self.bg_btn.setText(txt)
        self.bg_btn.setVisible(bool(txt))
        self.bg_btn.setStyleSheet("color: #e3a75c;" if (fails or b.paused_reason) else "")
        if self.holen.result_list.count():
            self.holen.fill_results()

    def _bg_batch_done(self, _b):
        HolenPage._remove_empty_dirs(self.cfg.eingang)
        self.holen.refresh_sources()

    def _bg_menu(self):
        b = self.bg
        m = QMenu(self)
        info = m.addAction(_("{0} dateien warten · {1}").format(b.pending(), human_size(b.pending_bytes()))
                           if b.pending() else _("keine offenen dateien"))
        info.setEnabled(False)
        m.addAction(_("Originale und ZIP werden erst entfernt, wenn alles geprüft in den Rohdaten liegt.")).setEnabled(False)
        m.addSeparator()
        if b.paused_reason:
            m.addAction(_("jetzt erneut versuchen"), b.start)
        if b.failures():
            m.addAction(_("{0} fehlgeschlagene erneut versuchen").format(len(b.failures())), b.retry_failed)
            if not b.pending():
                m.addAction(_("hinweis ausblenden (originale bleiben, wo sie sind)"), b.forget_failed)
        m.exec(self.bg_btn.mapToGlobal(self.bg_btn.rect().bottomLeft()))

    # ---------------------------------------------------------------- Navigation
    def set_phase(self, i: int):
        i = max(0, min(len(PHASES) - 1, i))
        self.phase_btns[i].setChecked(True)
        self.pages.setCurrentIndex(i)
        self.settings.setValue("ui/phase", i)
        self._help_sync()

    # ---------------------------------------------------------------- Hilfe
    def _help_where(self) -> tuple[str, int]:
        if self._help_topic_override:
            return self._help_topic_override, -1
        i = self.pages.currentIndex()
        page = self.pages.currentWidget()
        steps = getattr(page, "steps", None)
        return PHASES[i], (steps.current() if steps is not None else -1)

    def toggle_help(self, topic: str = ""):
        if self.help_win is not None and self.help_win.isVisible() and not topic:
            self.help_win.close()
            return
        if self.help_win is None:
            self.help_win = hilfe.HelpWindow(self)
            if not self.settings.value("ui/help_geometry"):
                g = self.geometry()
                self.help_win.move(g.right() - self.help_win.width() - 30, g.top() + 70)
        self._help_topic_override = topic if isinstance(topic, str) else ""
        where = self._help_where()
        self.help_win.show_topic(*where, force=True)
        self.help_win.show()
        self.help_win.raise_()
        self._help_last = where

    def _help_sync(self):
        """Läuft regelmäßig, solange die Hilfe offen ist: folgt Phase und Schritt."""
        if self.help_win is None or not self.help_win.isVisible() or self._help_topic_override:
            return
        where = self._help_where()
        if where != self._help_last:
            self._help_last = where
            self.help_win.show_topic(*where)

    def first_start(self):
        dialogs.info(self, _("willkommen"), _("Bitte lege zuerst fest, wo der Eingang und die Rohdaten auf dem NAS "
                     "liegen und wo dein Arbeitsvorrat auf dem Mac sein soll."), ok=_("einstellungen öffnen →"))
        self.open_settings()

    @staticmethod
    def find_rc() -> str:
        return find_rc_astro()

    def open_settings(self):
        dlg = SettingsDialog(self)
        if dlg.exec():
            self.log(_("Einstellungen gespeichert."))
            self.holen.refresh_sources()

    def open_in_sichten(self, folder: str):
        self.set_phase(1)
        if not self.sichten.open_folder(folder):
            self.bxt_tab.set_source(folder)
            self.viewer_tab.folder_row.set_path(folder)
        self.sichten.go(0)
        self.log(_("In sichten geöffnet: {0}").format(folder))

    def show_in_viewer(self, folder: str):
        self.viewer_tab.folder_row.set_path(folder)
        self.set_phase(1)
        self.sichten.go(3)
        self.viewer_tab.keep_table.setFocus()

    # kompatibel mit Version 1
    @property
    def tabs(self):
        return self

    def setCurrentIndex(self, i):          # aus den alten »Weiter«-Knöpfen
        self.set_phase(1)
        self.sichten.go({1: 2, 2: 4, 3: 3}.get(i, 2))

    def log(self, text: str):
        stamp = time.strftime("%H:%M:%S")
        for line in str(text).splitlines() or [""]:
            self.log_view.appendPlainText(f"{stamp}  {line}")

    def set_busy(self, busy: bool):
        self.busy = busy

    def notify(self, title: str, text: str):
        plat.notify(APP_NAME, title, text, self)

    def reset_phases(self, project: str = ""):
        """Alle Phasen nach holen auf einen frischen Stand – ohne Projekt: leer, bis du eins wählst."""
        for page in (self.sichten, self.stacken, self.bearbeiten, self.teilen):
            try:
                page.reset_view(project)
            except Exception as e:
                self.log(_("Zurücksetzen: {0} – {1}").format(type(page).__name__, e))

    def closeEvent(self, e):
        if self.bg.active():
            if not dialogs.ask(
                    self, _("jetzt beenden?"), _("Im Hintergrund warten noch {0} Dateien ({1}).").format(self.bg.pending(), human_size(self.bg.pending_bytes())),
                    note=_("Die App macht beim nächsten Start automatisch weiter – bis dahin bleiben Originale und "
                    "ZIP erhalten."), ok=_("beenden"), cancel=_("weiterlaufen lassen")):
                e.ignore()
                return
            self.bg.stop()
        if self.busy:
            if not dialogs.ask(self, _("jetzt beenden?"), _("Es läuft noch eine Verarbeitung. Sie wird abgebrochen."),
                               ok=_("beenden"), cancel=_("weiterlaufen lassen")):
                e.ignore()
                return
            if self.bxt_tab.proc is not None:
                self.bxt_tab.cancelled = True
                self.bxt_tab.proc.kill()
        self.viewer_tab.shutdown()
        self.settings.setValue("ui/geometry", self.saveGeometry())
        self.bxt_tab.save_settings()
        super().closeEvent(e)


def dark_palette():
    return theme.palette()


STYLE = ""


def _log_to_file():
    """Fertig verpackte App (ohne Terminal): Ausgaben und Fehler ins Protokoll statt ins Leere."""
    if not getattr(sys, "frozen", False) and sys.stdout is not None:
        return
    try:
        path = os.environ.get("ASTRO_WORKFLOW_SMOKE") or plat.log_path()    # Selbsttest: eigene Datei
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fh = open(path, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = fh
    except OSError:
        pass


def main():
    _log_to_file()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    dialogs.install()          # alle Rückfragen im App-Stil
    # Standard-Knöpfe (Ja/Nein/Abbrechen …) auf Deutsch
    from PySide6.QtCore import QTranslator, QLibraryInfo, QLocale
    tr = QTranslator(app)
    import i18n
    qt_lang = QLocale(QLocale.German) if i18n.lang() == "de" else QLocale(QLocale.English)
    if tr.load(qt_lang, "qtbase", "_", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(tr)
    theme.load_fonts()
    app.setPalette(theme.palette())
    app.setStyleSheet(theme.stylesheet())
    icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")
    if os.path.isfile(icon):
        app.setWindowIcon(QIcon(icon))      # setzt auf dem Mac auch das Dock-Symbol
    w = MainWindow()
    w.show()
    if os.environ.get("ASTRO_WORKFLOW_SMOKE"):
        QTimer.singleShot(1500, lambda: _smoke(app, w))
    sys.exit(app.exec())


def _smoke(app, w):
    """Selbsttest für die automatischen Builds: alle Phasen öffnen, alle Bibliotheken laden."""
    ok = True
    try:
        import astropy.io.fits, scipy.ndimage, tifffile, xisf, send2trash, numpy   # noqa: F401
        w.toggle_help()
        for i in range(len(PHASES)):
            w.set_phase(i)
            app.processEvents()
            w._help_sync()
            assert w.help_win.sections > 0, f"hilfe fehlt: {PHASES[i]}"
        dlg = SettingsDialog(w)                 # nicht modal: nur aufbauen und wieder schließen
        dlg.show()
        app.processEvents()
        dlg.close()
        print(f"smoke ok · {APP_NAME} {APP_VERSION} · {sys.platform} · lang {__import__('i18n').lang()}", flush=True)
    except Exception:
        import traceback
        traceback.print_exc()
        ok = False
    os._exit(0 if ok else 1)


if __name__ == "__main__":
    main()
