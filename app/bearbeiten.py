# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase »bearbeiten«: aus dem linearen Stack ein fertiges Bild – Schritt für Schritt, als Rezept wiederholbar.

Ablauf (jeder Schritt nimmt das Ergebnis des letzten erledigten Schritts):
  zuschneiden → gradient (GraXpert) → farbe (Siril: plate-solving + SPCC) → schärfen & entrauschen (BXT, NXT)
  → strecken → speichern

Arbeitsordner: <projekt>/bearbeiten/<stack>/  ·  Rezept je Projekt: <projekt>/bearbeiten/rezept.json
"""
from __future__ import annotations

import plat
from i18n import _, spaced

import json
import os
import re
import shutil
import sys
import time

import numpy as np
from PySide6.QtCore import QObject, QProcess, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar, QPushButton,
                               QSplitter, QStackedWidget, QVBoxLayout, QWidget, QCheckBox)

import dialogs
import imaging
import kanaele
import mosaik
import siril
from blink import ImageView
from sichten import edit_projects, find_projects
from widgets import ChoiceCards, StepList, reveal_in_finder, show_status

STEPS = [("stack", _("1 · stack wählen"), _("welcher stack wird bearbeitet")),
         ("crop", _("2 · zuschneiden"), _("ränder vom ausrichten weg")),
         ("gradient", _("3 · gradient"), _("graxpert entfernt aufhellungen")),
         ("color", _("4 · farbe"), _("plate-solving und spcc in siril")),
         ("sharp", _("5 · schärfen"), _("blurxterminator am ganzen bild")),
         ("split", _("6 · sterne trennen"), _("starxterminator – hintergrund und sterne getrennt")),
         ("denoise", _("7 · entrauschen"), _("noisexterminator am hintergrund")),
         ("stretch", _("8 · strecken"), _("hintergrund und sterne einzeln")),
         ("curves", _("9 · kurven"), _("rgb, farben, luminanz, sättigung")),
         ("combine", _("10 · sterne einsetzen"), _("sterne zurück ins bild")),
         ("save", _("11 · speichern"), _("tiff, jpg, fits"))]
SUB = {sid: sub for sid, _t, sub in STEPS}
WORK = ["crop", "gradient", "color", "sharp", "split", "denoise", "stretch", "curves", "combine"]
OUTNAME = {"crop": "01_zugeschnitten.fit", "gradient": "02_gradient.fit", "color": "03_farbe.fit",
           "sharp": "04_scharf.fit", "split": "05_ohne_sterne.fit", "denoise": "06_entrauscht.fit",
           "stretch": "07_gestreckt.fit", "curves": "08_kurven.fit", "combine": "09_fertig.fit"}
STARS = {"split": "05_sterne.fit", "stretch": "07_sterne_gestreckt.fit", "curves": "08_sterne_kurven.fit"}
STRETCHED = {"07_gestreckt.fit", "07_sterne_gestreckt.fit", "08_kurven.fit", "08_sterne_kurven.fit", "09_fertig.fit"}
CHANNELS = [("rgb", "rgb"), ("r", "rot"), ("g", _("grün")), ("b", "blau"), ("l", "luminanz")]
STRAIGHT = [[0.0, 0.0], [1.0, 1.0]]


def default_curves(sat: float) -> dict:
    return {**{c: [list(p) for p in STRAIGHT] for c, _x in CHANNELS}, "sat": sat}

# Schmalband-Presets für SPCC (Wellenlänge / Bandbreite in nm: rot, grün, blau)
NARROW = {"dualband ha/oiii (askar d1, l-extreme …)": (656.28, 500.7, 500.7, 7, 7, 7),
          "dualband ha/oiii breit (askar d2, l-enhance …)": (656.28, 500.7, 500.7, 15, 15, 15),
          "quadband (optolong l-quad …)": (656.28, 500.7, 486.1, 10, 10, 10)}


find_graxpert = plat.find_graxpert


class MissingTool(RuntimeError):
    """Ein Zusatzprogramm fehlt – der Schritt wird übersprungen, das Rezept läuft weiter."""

    def __init__(self, tool: str, msg: str):
        super().__init__(msg)
        self.tool = tool


# ---------------------------------------------------------------------------- Bilddaten
def read_fits(path: str) -> tuple[np.ndarray, object]:
    """(Daten als float32, Kopf). Farbe als (3, h, w), Werte 0–1."""
    from astropy.io import fits
    with fits.open(path) as hdul:
        h = hdul[0].header.copy()
        d = np.asarray(hdul[0].data, dtype=np.float32)
    d = np.nan_to_num(d)
    if d.max() > 1.5:
        d = d / 65535.0
    return d, h


def write_fits(path: str, data: np.ndarray, header) -> None:
    from astropy.io import fits
    h = header.copy() if header is not None else fits.Header()
    for k in ("BZERO", "BSCALE"):
        h.pop(k, None)
    fits.writeto(path, data.astype(np.float32), h, overwrite=True)


def auto_crop_box(d: np.ndarray, extra_pct: float) -> tuple[int, int, int, int]:
    """Ränder finden, die das Ausrichten leer oder dünn gelassen hat; dazu extra_pct % rundum."""
    mono = d.mean(axis=0) if d.ndim == 3 else d
    h, w = mono.shape
    med = float(np.median(mono))
    thr = med * 0.5 if med > 0 else 1e-6

    def edge(profile: np.ndarray) -> tuple[int, int]:
        ok = np.where(profile >= thr)[0]
        return (int(ok[0]), int(ok[-1]) + 1) if len(ok) else (0, len(profile))

    y0, y1 = edge(np.median(mono, axis=1))
    x0, x1 = edge(np.median(mono, axis=0))
    ex, ey = int(w * extra_pct / 100), int(h * extra_pct / 100)
    x0, x1, y0, y1 = x0 + ex, x1 - ex, y0 + ey, y1 - ey
    if x1 - x0 < w * 0.3 or y1 - y0 < h * 0.3:          # Unsinn → nichts abschneiden
        return 0, w, 0, h
    return x0, x1, y0, y1


def stf_linked(d: np.ndarray, target: float, shadows: float) -> tuple[float, float]:
    """Gemeinsame (verknüpfte) Streckung für alle Kanäle: (schattenclip, mittelton)."""
    mono = d.mean(axis=0) if d.ndim == 3 else d
    sample = mono[::4, ::4]
    med = float(np.median(sample))
    mad = float(np.median(np.abs(sample - med))) * 1.4826
    c0 = min(max(med + shadows * mad, 0.0), 0.99)
    x = (med - c0) / (1 - c0)
    m = float(imaging.mtf(target, x)) if x > 0 else 0.5
    return c0, min(max(m, 1e-6), 1 - 1e-6)


def apply_stretch(d: np.ndarray, c0: float, m: float) -> np.ndarray:
    y = np.clip((d - c0) / (1 - c0), 0, 1)
    return ((m - 1) * y / ((2 * m - 1) * y - m)).astype(np.float32)


def curve_lut(points: list[list[float]], n: int = 4096) -> np.ndarray:
    """Monotone Kurve durch die Punkte (0–1) als Tabelle."""
    pts = sorted({(round(float(x), 4), float(y)) for x, y in points})
    xs = np.array([p[0] for p in pts])
    ys = np.array([p[1] for p in pts])
    grid = np.linspace(0, 1, n)
    if len(xs) < 3:
        return np.clip(np.interp(grid, xs, ys), 0, 1).astype(np.float32)
    from scipy.interpolate import PchipInterpolator
    return np.clip(PchipInterpolator(xs, ys)(grid), 0, 1).astype(np.float32)


def _lut_apply(x: np.ndarray, pts) -> np.ndarray:
    lut = curve_lut(pts)
    return lut[np.clip((x * (len(lut) - 1)).astype(np.int32), 0, len(lut) - 1)]


def _straight(pts) -> bool:
    return [list(map(float, p)) for p in pts] == STRAIGHT


def apply_curves(d: np.ndarray, cv: dict) -> np.ndarray:
    """Reihenfolge: rgb gemeinsam → rot/grün/blau einzeln → luminanz (farbe bleibt) → sättigung."""
    y = d.copy()
    if not _straight(cv.get("rgb", STRAIGHT)):
        y = _lut_apply(y, cv["rgb"])
    if y.ndim == 3:
        for i, c in enumerate("rgb"):
            if not _straight(cv.get(c, STRAIGHT)):
                y[i] = _lut_apply(y[i], cv[c])
        lum = 0.2126 * y[0] + 0.7152 * y[1] + 0.0722 * y[2]
        if not _straight(cv.get("l", STRAIGHT)):
            new = _lut_apply(lum, cv["l"])
            y = np.clip(y * (new / np.maximum(lum, 1e-6)), 0, 1)
            lum = new
        sat = float(cv.get("sat", 1.0))
        if abs(sat - 1.0) > 1e-3:
            y = np.clip(lum + sat * (y - lum), 0, 1)
    elif not _straight(cv.get("l", STRAIGHT)):
        y = _lut_apply(y, cv["l"])
    return y.astype(np.float32)


def stretch_stars(stars: np.ndarray, m: float, strength: float) -> np.ndarray:
    """Sterne mit dem Mittelton des Gesamtbilds strecken; »strength« > 1 macht sie kräftiger."""
    ms = min(max(m / max(strength, 0.05), 1e-5), 0.5)
    return apply_stretch(np.clip(stars, 0, 1), 0.0, ms)


REGIONS = [("all", _("überall"), _("ganzes bild")), ("neb", "nebel", _("helle bereiche")),
           ("sky", "himmel", _("dunkle bereiche")), ("col", "farbe", _("ein farbbereich"))]
HUES = {"rot (hα)": 0, "orange": 30, "gelb": 60, "grün": 120, "türkis (oiii)": 180, "blau": 225, "magenta": 300}


def _lum(d: np.ndarray) -> np.ndarray:
    return 0.2126 * d[0] + 0.7152 * d[1] + 0.0722 * d[2] if d.ndim == 3 else d


def _smooth(a, b, x):
    t = np.clip((x - a) / max(b - a, 1e-6), 0, 1)
    return t * t * (3 - 2 * t)


def auto_threshold(d: np.ndarray) -> float:
    """Schwelle »ab hier Nebel«: deutlich über dem Himmel, aber unter den hellen Strukturen."""
    lum = _lum(d)[::4, ::4]
    med = float(np.median(lum))
    madn = float(np.median(np.abs(lum - med))) * 1.4826
    hi = float(np.percentile(lum, 99.5))
    return float(np.clip(med + max(3 * madn, 0.2 * (hi - med)), 0.02, 0.95))


def make_mask(d: np.ndarray, region: str, thr: float, soft: float, hue: float = 0) -> np.ndarray:
    """Weiche Maske 0–1. »soft« steuert Übergangsbreite und Weichzeichnung zugleich."""
    from scipy.ndimage import gaussian_filter
    w = d.shape[-1]
    sigma = (0.002 + soft * 0.02) * w
    if region in ("neb", "sky"):
        lum = gaussian_filter(_lum(d), sigma)
        half = 0.01 + soft * 0.12
        m = _smooth(thr - half, thr + half, lum)
        return (1 - m if region == "sky" else m).astype(np.float32)
    if region == "col" and d.ndim == 3:
        rgb = np.stack([gaussian_filter(d[c], sigma) for c in range(3)])
        mx, mn = rgb.max(axis=0), rgb.min(axis=0)
        chroma = mx - mn
        r, g, b = rgb
        h = np.degrees(np.arctan2(np.sqrt(3) * (g - b), 2 * r - g - b)) % 360
        dist = np.abs((h - hue + 180) % 360 - 180)
        width = 20 + soft * 40
        m = (1 - _smooth(width * 0.5, width, dist)) * _smooth(0.01, 0.04 + soft * 0.04, chroma)
        return m.astype(np.float32)
    return np.ones(d.shape[-2:], np.float32)


def _identity(cv: dict) -> bool:
    return all(_straight(cv.get(c, STRAIGHT)) for c, _x in CHANNELS) and abs(float(cv.get("sat", 1)) - 1) < 1e-3


def apply_regions(d: np.ndarray, bg: dict, mk: dict) -> np.ndarray:
    """Kurven »überall«, dann je Bereich über seine Maske eingeblendet (Maske aus dem Eingangsbild)."""
    out = apply_curves(d, bg["all"])
    thr = mk.get("thr", -1)
    thr = auto_threshold(d) if thr is None or thr < 0 else thr
    for reg in ("neb", "sky", "col"):
        cv = bg.get(reg)
        if not cv or _identity(cv):
            continue
        m = make_mask(d, reg, thr, mk.get("soft", 0.5), mk.get("hue", 0))
        out = out * (1 - m) + apply_curves(out, cv) * m
    return out.astype(np.float32)


def saturate(d: np.ndarray, sat: float) -> np.ndarray:
    if d.ndim != 3 or abs(sat - 1.0) < 1e-3:
        return d
    lum = 0.2126 * d[0] + 0.7152 * d[1] + 0.0722 * d[2]
    return np.clip(lum + sat * (d - lum), 0, 1).astype(np.float32)


def combine(base: np.ndarray, stars: np.ndarray, amount: float, mode: int) -> np.ndarray:
    st = np.clip(stars * amount, 0, 1)
    if base.ndim == 3 and st.ndim == 2:
        st = np.stack([st] * 3)
    if mode == 0:
        return (1 - (1 - base) * (1 - st)).astype(np.float32)          # screen
    return np.clip(base + st, 0, 1).astype(np.float32)


class SpinSlider(QWidget):
    """Zahlenfeld mit Schieberegler daneben – beide zeigen denselben Wert."""
    valueChanged = Signal(float)

    def __init__(self, lo, hi, val, step, dec=2):
        super().__init__()
        from PySide6.QtWidgets import QSlider
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.spin = QDoubleSpinBox()
        self.spin.setRange(lo, hi)
        self.spin.setSingleStep(step)
        self.spin.setDecimals(dec)
        self.spin.setValue(val)
        self.spin.setFixedWidth(100)
        self.k = 10 ** dec
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(int(round(lo * self.k)), int(round(hi * self.k)))
        self.slider.setValue(int(round(val * self.k)))
        self.slider.setMinimumWidth(160)
        lay.addWidget(self.spin)
        lay.addWidget(self.slider, 1)
        self.spin.valueChanged.connect(self._from_spin)
        self.slider.valueChanged.connect(self._from_slider)

    def _from_spin(self, v):
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(v * self.k)))
        self.slider.blockSignals(False)
        self.valueChanged.emit(v)

    def _from_slider(self, i):
        self.spin.setValue(i / self.k)                     # löst valueChanged über das Zahlenfeld aus

    def value(self) -> float:
        return self.spin.value()

    def setValue(self, v):
        self.spin.setValue(v)

    def setSuffix(self, t):
        self.spin.setSuffix(t)


class CurveEdit(QWidget):
    """Kurve zum Ziehen: Klick setzt einen Punkt, ziehen verschiebt, Doppelklick entfernt."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points = [[0.0, 0.0], [1.0, 1.0]]
        self.color = "#e3a75c"
        self.drag = -1
        self.setMinimumSize(260, 260)
        self.setMaximumHeight(340)
        self.setMouseTracking(True)

    def set_points(self, pts):
        self.points = [list(p) for p in pts] if pts else [[0.0, 0.0], [1.0, 1.0]]
        self.update()

    def _rect(self):
        side = min(self.width(), self.height()) - 16
        return 8, 8, side, side

    def _to_xy(self, pos):
        x0, y0, sz, _x = self._rect()
        return min(max((pos.x() - x0) / sz, 0), 1), min(max(1 - (pos.y() - y0) / sz, 0), 1)

    def _near(self, pos) -> int:
        x0, y0, sz, _x = self._rect()
        for i, (x, y) in enumerate(self.points):
            if abs(x0 + x * sz - pos.x()) < 9 and abs(y0 + (1 - y) * sz - pos.y()) < 9:
                return i
        return -1

    def mousePressEvent(self, e):
        i = self._near(e.position())
        if i < 0:
            x, y = self._to_xy(e.position())
            self.points.append([x, y])
            self.points.sort()
            i = self._near(e.position())
        self.drag = i
        self.update()
        self.changed.emit()

    def mouseMoveEvent(self, e):
        if self.drag < 0:
            return
        x, y = self._to_xy(e.position())
        if self.drag in (0, len(self.points) - 1):
            x = self.points[self.drag][0]                      # Endpunkte nur nach oben/unten
        else:
            lo, hi = self.points[self.drag - 1][0] + 0.01, self.points[self.drag + 1][0] - 0.01
            x = min(max(x, lo), hi)
        self.points[self.drag] = [x, y]
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, _e):
        self.drag = -1

    def mouseDoubleClickEvent(self, e):
        i = self._near(e.position())
        if 0 < i < len(self.points) - 1:
            self.points.pop(i)
            self.update()
            self.changed.emit()

    def paintEvent(self, _e):
        from PySide6.QtGui import QPainter, QPen, QColor
        from PySide6.QtCore import QPointF
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x0, y0, sz, _x = self._rect()
        p.fillRect(x0, y0, sz, sz, QColor("#0d1420"))
        p.setPen(QPen(QColor("#2a3446"), 1))
        for k in range(1, 4):
            p.drawLine(int(x0 + sz * k / 4), y0, int(x0 + sz * k / 4), y0 + sz)
            p.drawLine(x0, int(y0 + sz * k / 4), x0 + sz, int(y0 + sz * k / 4))
        p.drawLine(x0, y0 + sz, x0 + sz, y0)
        lut = curve_lut(self.points, 256)
        p.setPen(QPen(QColor(self.color), 2))
        pts = [QPointF(x0 + sz * i / 255, y0 + sz * (1 - float(lut[i]))) for i in range(256)]
        for a, b in zip(pts, pts[1:]):
            p.drawLine(a, b)
        p.setBrush(QColor(self.color))
        for x, y in self.points:
            p.drawEllipse(QPointF(x0 + x * sz, y0 + (1 - y) * sz), 4.5, 4.5)
        p.end()


def to_pixmap(d: np.ndarray, stretched: bool, max_side: int = 2400) -> QPixmap:
    """Vorschau: linear → verknüpfte Auto-Streckung, sonst direkt. FITS-Zeilen von unten → umdrehen."""
    step = max(1, int(np.ceil(max(d.shape[-2:]) / max_side)))
    small = d[..., ::step, ::step]
    if not stretched:
        c0, m = stf_linked(small, 0.25, -2.8)
        small = apply_stretch(small, c0, m)
    img = np.clip(small, 0, 1)
    if img.ndim == 3:
        img = np.moveaxis(img, 0, -1)
    else:
        img = np.stack([img] * 3, axis=-1)
    img = np.ascontiguousarray(np.flipud((img * 255 + 0.5).astype(np.uint8)))
    h, w, _x = img.shape
    return QPixmap.fromImage(QImage(img.data, w, h, 3 * w, QImage.Format_RGB888).copy())


# ---------------------------------------------------------------------------- externe Programme
class ExtRun(QObject):
    """Startet ein Programm, sammelt die Ausgabe, meldet Ende (ok, letzte Meldung)."""
    line = Signal(str)
    finished = Signal(bool, str)

    def __init__(self, exe: str, args: list[str], log_path: str, parent=None):
        super().__init__(parent)
        self.exe, self.args, self.log_path = exe, args, log_path
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._done)
        self.proc.errorOccurred.connect(self._error)
        self.last = ""
        self.cancelled = False
        self._ended = False

    def start(self):
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(f"\n=== {time.strftime('%H:%M:%S')} {self.exe} {' '.join(self.args)}\n")
        self.proc.start(self.exe, self.args)

    def cancel(self):
        self.cancelled = True
        self.proc.kill()

    def _read(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        try:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(data)
        except OSError:
            pass
        for s in data.splitlines():
            s = s.strip()
            if s:
                self.last = s
                self.line.emit(s)

    def _error(self, _e):
        if self.proc.state() == QProcess.NotRunning and not self._ended:
            self._ended = True
            self.finished.emit(False, _("konnte nicht gestartet werden: {0}").format(self.exe))

    def _done(self, code, _status):
        if self._ended:
            return
        self._ended = True
        ok = code == 0 and not self.cancelled
        self.finished.emit(ok, _("abgebrochen") if self.cancelled else self.last)


# ---------------------------------------------------------------------------- Seite
class _MixThread(QThread):
    """Ausrichten und Mischen im Hintergrund – dauert je nach Bildgröße einige Sekunden."""
    msg = Signal(str)
    done = Signal(bool, str)

    def __init__(self, blocks, preset, out, weights, parent=None, job=None):
        super().__init__(parent)
        self.args = (blocks, preset, out, weights)
        self.job = job

    def run(self):
        blocks, preset, out, weights = self.args
        try:
            res = self.job(self.msg.emit) if self.job else kanaele.build(blocks, preset, out, weights, log=self.msg.emit)
            self.done.emit(True, res)
        except Exception as e:                       # noqa: BLE001 – Meldung für die Statuszeile
            self.done.emit(False, str(e))


class EditPage(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.projects = {}
        self.session: dict = {}
        self.run = None
        self.queue: list[str] = []
        self.cur_step = ""
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.steps = StepList(_("bearbeiten"))
        self.step_btn = {}
        self.missing: dict[str, str] = {}            # schritt → fehlendes programm (nur diese sitzung)
        for sid, title, sub in STEPS:
            self.step_btn[sid] = self.steps.add_step(title, sub)
        self.steps.selected.connect(self.go)
        self.recipe_btn = QPushButton(_("rezept: alle schritte →"))
        self.recipe_btn.setToolTip(_("Alle Schritte mit den gespeicherten Einstellungen des Projekts nacheinander "
                                   "ausführen – z. B. für den neuen, tieferen Stack."))
        self.recipe_btn.clicked.connect(self.run_recipe)
        self.steps.footer.addWidget(self.recipe_btn)
        outer.addWidget(self.steps)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(28, 22, 18, 22)
        lv.setSpacing(12)
        self.head = QLabel(_("bearbeiten"))
        self.head.setObjectName("h1")
        lv.addWidget(self.head)
        self.lead = QLabel("")
        self.lead.setObjectName("lead")
        self.lead.setWordWrap(True)
        lv.addWidget(self.lead)
        self.pages = QStackedWidget()
        lv.addWidget(self.pages, 1)
        self._build_pages()
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setVisible(False)
        lv.addWidget(self.bar)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        lv.addWidget(self.status)
        row = QHBoxLayout()
        self.skip_btn = QPushButton(_("überspringen"))
        self.skip_btn.clicked.connect(self.skip)
        row.addWidget(self.skip_btn)
        self.cancel_btn = QPushButton(_("abbrechen"))
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self.cancel)
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        self.run_btn = QPushButton(_("ausführen →"))
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self.run_current)
        row.addWidget(self.run_btn)
        self.next_btn = QPushButton(_("weiter →"))
        self.next_btn.setObjectName("primary")
        self.next_btn.clicked.connect(lambda: self.go(self.idx(self.cur_step) + 1))
        row.addWidget(self.next_btn)
        lv.addLayout(row)
        split.addWidget(left)

        right = QFrame()
        right.setObjectName("panel")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(12, 12, 12, 12)
        top = QHBoxLayout()
        lab = QLabel(spaced(_("vorschau")))
        lab.setObjectName("gesperrt")
        top.addWidget(lab)
        top.addStretch(1)
        self.cmp = ChoiceCards([(_("vorher"), ""), (_("nachher"), "")])
        self.cmp.setMaximumWidth(260)
        self.cmp.changed.connect(lambda _i: self.show_preview())
        top.addWidget(self.cmp)
        rv.addLayout(top)
        self.view = ImageView()
        rv.addWidget(self.view, 1)
        zr = QHBoxLayout()
        zr.addStretch(1)
        zm_out = QPushButton("−")
        zm_out.setFixedWidth(40)
        zm_out.clicked.connect(self.view.zoom_out)
        self.zoom_label = QLabel(_("einpassen"))
        self.zoom_label.setMinimumWidth(64)
        self.zoom_label.setAlignment(Qt.AlignCenter)
        self.view.zoomChanged.connect(self.zoom_label.setText)
        zm_in = QPushButton("+")
        zm_in.setFixedWidth(40)
        zm_in.clicked.connect(self.view.zoom_in)
        zm_100 = QPushButton("100 %")
        zm_100.clicked.connect(lambda: self.view.set_zoom(1.0))
        zm_fit = QPushButton(_("einpassen"))
        zm_fit.clicked.connect(self.view.fit)
        for wdg in (zm_out, self.zoom_label, zm_in, zm_100, zm_fit):
            zr.addWidget(wdg)
        rv.addLayout(zr)
        self.caption = QLabel("")
        self.caption.setObjectName("hint")
        self.caption.setWordWrap(True)
        rv.addWidget(self.caption)
        fr = QHBoxLayout()
        fr.addStretch(1)
        finder = QPushButton(_("arbeitsordner im finder"))
        finder.clicked.connect(lambda: reveal_in_finder(self.work_dir() or self.project_dir()))
        fr.addWidget(finder)
        rv.addLayout(fr)
        split.addWidget(right)
        split.setSizes([620, 700])
        outer.addWidget(split, 1)
        self._cache: dict[str, tuple[float, QPixmap]] = {}
        self.reload()
        self.go(0)

    # ------------------------------------------------------------------ Seiten der Schritte
    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.pages.addWidget(w)
        return w, v

    @staticmethod
    def _spin(lo, hi, val, step, dec=2) -> "SpinSlider":
        return SpinSlider(lo, hi, val, step, dec)

    def _build_pages(self):
        # 1 · stack
        _w, v = self._page()
        pr = QHBoxLayout()
        pr.addWidget(QLabel(_("projekt")))
        self.proj = QComboBox()
        self.proj.setMinimumWidth(220)
        self.proj.activated.connect(lambda _i: setattr(self, "_blank", None) if not
                                    self.proj.currentText().startswith("– ") else None)
        self.proj.currentIndexChanged.connect(self.fill_stacks)
        pr.addWidget(self.proj)
        rb = QPushButton("↻")
        rb.setFixedWidth(40)
        rb.clicked.connect(self.reload)
        pr.addWidget(rb)
        pr.addStretch(1)
        v.addLayout(pr)
        self.stack_list = QListWidget()
        self.stack_list.currentItemChanged.connect(lambda it, _p: self.open_stack(it))
        v.addWidget(self.stack_list, 1)
        self.stack_info = QLabel("")
        self.stack_info.setObjectName("hint")
        self.stack_info.setWordWrap(True)
        v.addWidget(self.stack_info)

        # kanäle zusammenführen – nur sichtbar, wenn es mehrere Filter zu mischen gibt
        self.mix_box = QFrame()
        self.mix_box.setObjectName("card")
        mv = QVBoxLayout(self.mix_box)
        mv.setContentsMargins(14, 10, 14, 12)
        mv.setSpacing(8)
        mt = QLabel(_("kanäle zusammenführen"))
        mt.setObjectName("choiceTitle")
        mv.addWidget(mt)
        self.mix_parts = self._hint("")
        mv.addWidget(self.mix_parts)
        self.mix_cards_box = QVBoxLayout()
        mv.addLayout(self.mix_cards_box)
        self.mix_cards = None
        mf = QFormLayout()
        self.mix_ha = self._spin(0, 2, 1.0, 0.1, 1)
        self.mix_oiii = self._spin(0, 2, 0.8, 0.1, 1)
        mf.addRow(_("Ha-anteil"), self.mix_ha)
        mf.addRow(_("OIII-anteil"), self.mix_oiii)
        self.mix_form = mf
        mv.addLayout(mf)
        mr = QHBoxLayout()
        self.mix_note = self._hint("")
        mr.addWidget(self.mix_note, 1)
        self.mix_btn = QPushButton(_("mischen →"))
        self.mix_btn.setObjectName("primary")
        self.mix_btn.clicked.connect(self.start_mix)
        mr.addWidget(self.mix_btn)
        mv.addLayout(mr)
        v.addWidget(self.mix_box)
        self.mix_box.setVisible(False)
        self.mix_thread = None
        mrow = QHBoxLayout()
        mrow.addStretch(1)
        self.mosaic_btn = QPushButton(_("mosaik aus mehreren projekten …"))
        self.mosaic_btn.setToolTip(_("Fertige Stacks benachbarter Himmelsausschnitte (eigene Projekte) zu einem Bild zusammensetzen."))
        self.mosaic_btn.clicked.connect(self.ask_mosaic)
        mrow.addWidget(self.mosaic_btn)
        v.addLayout(mrow)

        # 2 · zuschneiden
        _w, v = self._page()
        f = QFormLayout()
        self.crop_extra = self._spin(0, 15, 1.0, 0.5, 1)
        self.crop_extra.setSuffix(" %")
        self.crop_extra.valueChanged.connect(lambda _v: self._crop_preview())
        f.addRow(_("zusätzlich rundum"), self.crop_extra)
        v.addLayout(f)
        v.addWidget(self._hint(_("Leere oder dünn belegte Ränder vom Ausrichten findet die App selbst. Mit »zusätzlich« "
                               "schneidest du etwas mehr ab, z. B. gegen rauschige Kanten bei »ganze fläche«.")))
        v.addStretch(1)

        # 3 · gradient
        _w, v = self._page()
        v.addWidget(QLabel(_("korrektur")))
        self.grad_mode = ChoiceCards([(_("abziehen"), _("für aufhellung durch licht und mond – fast immer richtig")),
                                      (_("dividieren"), _("für vignettierung, wenn flats fehlen"))])
        v.addWidget(self.grad_mode)
        f = QFormLayout()
        self.grad_smooth = self._spin(0, 1, 0.1, 0.05)
        f.addRow(_("glättung"), self.grad_smooth)
        v.addLayout(f)
        v.addWidget(self._hint(_("GraXpert erkennt den Hintergrund mit seinem KI-Modell selbst. Mehr Glättung lässt "
                               "großflächige Nebel eher stehen.")))
        self.grad_exe = QLabel("")
        self.grad_exe.setObjectName("hint")
        v.addWidget(self.grad_exe)
        v.addStretch(1)

        # 4 · farbe
        _w, v = self._page()
        v.addWidget(QLabel(_("filter")))
        self.col_mode = ChoiceCards([(_("breitband"), _("uv/ir-sperre, lichtverschmutzungsfilter, ohne filter")),
                                     (_("schmalband"), _("dual- oder quadband")),
                                     (_("einfach"), _("nur hintergrund neutral – ohne katalog"))])
        self.col_mode.changed.connect(lambda _i: self._color_widgets())
        v.addWidget(self.col_mode)
        f = QFormLayout()
        self.col_sensor = QComboBox()
        self.col_sensor.setEditable(True)
        self.col_sensor.setMinimumWidth(280)
        f.addRow(_("sensor"), self.col_sensor)
        self.col_filter = QComboBox()
        self.col_filter.setEditable(True)
        f.addRow(_("filter"), self.col_filter)
        self.col_narrow = QComboBox()
        for k in NARROW:
            self.col_narrow.addItem(_(k), k)
        f.addRow(_("schmalband"), self.col_narrow)
        v.addLayout(f)
        self.col_hint = self._hint("")
        v.addWidget(self.col_hint)
        lr = QHBoxLayout()
        self.col_load = QPushButton(_("listen aus siril laden"))
        self.col_load.clicked.connect(self.load_spcc_lists)
        lr.addWidget(self.col_load)
        lr.addStretch(1)
        v.addLayout(lr)
        v.addStretch(1)

        # 5 · schärfen & entrauschen
        _w, v = self._page()
        self.do_bxt = QCheckBox(_("blurxterminator: schärfen"))
        self.do_bxt.setChecked(True)
        v.addWidget(self.do_bxt)
        f = QFormLayout()
        self.bxt_stars = self._spin(0, 1, 0.25, 0.05)
        f.addRow(_("sterne schärfen"), self.bxt_stars)
        self.bxt_halos = self._spin(0, 1, 0.05, 0.05)
        f.addRow(_("halos verkleinern"), self.bxt_halos)
        self.bxt_nonst = self._spin(0, 1, 0.50, 0.05)
        f.addRow(_("nebel schärfen"), self.bxt_nonst)
        v.addLayout(f)
        v.addWidget(self._hint(_("Am ganzen, noch linearen Bild: BlurXTerminator misst an den Sternen, wie unscharf "
                               "das Bild ist – ohne Sterne fehlt ihm die Grundlage.")))
        v.addStretch(1)

        # 6 · sterne trennen
        _w, v = self._page()
        v.addWidget(self._hint(_("StarXTerminator trennt das lineare Bild in einen Hintergrund ohne Sterne und ein "
                               "Bild nur mit Sternen. Beide werden danach getrennt gestreckt – der Nebel kräftig, "
                               "die Sterne zurückhaltend – und am Ende wieder zusammengesetzt.")))
        v.addWidget(self._hint(_("Überspringen, wenn du das Bild in einem Stück bearbeiten willst.")))
        v.addStretch(1)

        # 7 · entrauschen
        _w, v = self._page()
        f2 = QFormLayout()
        self.nxt_amount = self._spin(0, 1, 0.5, 0.05)
        f2.addRow(_("stärke"), self.nxt_amount)
        v.addLayout(f2)
        self.nxt_split = QCheckBox(_("himmel stärker entrauschen als den nebel"))
        self.nxt_split.toggled.connect(lambda b: (self.nxt_sky_box.setVisible(b), self._nxt_label()))
        v.addWidget(self.nxt_split)
        self.nxt_sky_box = QWidget()
        f3 = QFormLayout(self.nxt_sky_box)
        f3.setContentsMargins(0, 0, 0, 0)
        self.nxt_sky = self._spin(0, 1, 0.85, 0.05)
        f3.addRow(_("stärke himmel"), self.nxt_sky)
        self.nxt_sky_box.setVisible(False)
        v.addWidget(self.nxt_sky_box)
        self.nxt_f2 = f2
        v.addWidget(self._hint(_("NoiseXTerminator am Hintergrund ohne Sterne – so stören die Sterne das Entrauschen "
                               "nicht. Lieber etwas weniger: Verlorene Details kommen nicht zurück.")))
        v.addStretch(1)

        # 8 · strecken
        _w, v = self._page()
        self.st_which = ChoiceCards([(_("hintergrund"), _("nebel und himmel")), (_("sterne"), _("nur das sternbild"))])
        self.st_which.changed.connect(lambda _i: self._stretch_select())
        v.addWidget(self.st_which)
        self.st_bg_box = QWidget()
        f = QFormLayout(self.st_bg_box)
        f.setContentsMargins(0, 0, 0, 0)
        self.st_target = self._spin(0.05, 0.5, 0.20, 0.01)
        self.st_target.valueChanged.connect(lambda _v: self._stretch_preview())
        f.addRow(_("helligkeit hintergrund"), self.st_target)
        self.st_shadow = self._spin(-5, 0, -2.8, 0.1, 1)
        self.st_shadow.valueChanged.connect(lambda _v: self._stretch_preview())
        f.addRow(_("schatten (σ)"), self.st_shadow)
        v.addWidget(self.st_bg_box)
        self.st_star_box = QWidget()
        f2 = QFormLayout(self.st_star_box)
        f2.setContentsMargins(0, 0, 0, 0)
        self.st_star = self._spin(0.2, 3.0, 1.0, 0.1, 1)
        self.st_star.valueChanged.connect(lambda _v: self._stretch_preview())
        f2.addRow(_("sternstärke"), self.st_star)
        v.addWidget(self.st_star_box)
        self.st_hint = self._hint("")
        v.addWidget(self.st_hint)
        v.addStretch(1)

        # 9 · kurven
        _w, v = self._page()
        self.curves = self._new_curves()
        self.cv_target = ChoiceCards([(_("bild ohne sterne"), _("nebel und himmel")), (_("sterne"), _("nur das sternbild"))])
        self.cv_target.changed.connect(lambda _i: self._curve_select())
        v.addWidget(self.cv_target)
        self.cv_region = ChoiceCards([(_(lab), _(sub)) for _k, lab, sub in REGIONS])
        self.cv_region.changed.connect(lambda _i: self._curve_select())
        v.addWidget(self.cv_region)
        self.mask_box = QWidget()
        mf = QFormLayout(self.mask_box)
        mf.setContentsMargins(0, 0, 0, 0)
        self.mk_thr = self._spin(0.0, 1.0, 0.3, 0.01)
        self.mk_thr.valueChanged.connect(self._mask_edited)
        mf.addRow(_("schwelle"), self.mk_thr)
        self.mk_soft = self._spin(0.0, 1.0, 0.5, 0.05)
        self.mk_soft.valueChanged.connect(self._mask_edited)
        mf.addRow(_("weichheit"), self.mk_soft)
        self.mk_hue = QComboBox()
        for k in HUES:
            self.mk_hue.addItem(_(k), k)
        self.mk_hue.currentIndexChanged.connect(lambda _i: self._mask_edited())
        mf.addRow(_("farbe"), self.mk_hue)
        tg = QWidget()
        tl = QHBoxLayout(tg)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(10)
        self.mk_show = QPushButton()
        self.mk_show.setObjectName("toggle")
        self.mk_show.setCheckable(True)
        self.mk_show.toggled.connect(self._mask_toggle)
        self._mask_toggle(False)
        tl.addWidget(self.mk_show, 1)
        self.mk_auto = QPushButton(_("schwelle automatisch"))
        self.mk_auto.clicked.connect(self._mask_auto)
        tl.addWidget(self.mk_auto, 1)
        mf.addRow(_("maske"), tg)
        v.addWidget(self.mask_box)
        self.cv_chan = ChoiceCards([(_(lab), "") for _c, lab in CHANNELS])
        self.cv_chan.changed.connect(lambda _i: self._curve_select())
        v.addWidget(self.cv_chan)
        self.curve = CurveEdit()
        self.curve.changed.connect(self._curve_edited)
        v.addWidget(self.curve)
        f = QFormLayout()
        self.cv_sat = self._spin(0.0, 3.0, 1.2, 0.05)
        self.cv_sat.valueChanged.connect(self._sat_edited)
        f.addRow(_("sättigung"), self.cv_sat)
        v.addLayout(f)
        cr = QHBoxLayout()
        for label, pts in (("gerade", [[0, 0], [1, 1]]), (_("leichtes s"), [[0, 0], [0.25, 0.2], [0.75, 0.82], [1, 1]]),
                           (_("kräftiges s"), [[0, 0], [0.25, 0.15], [0.75, 0.88], [1, 1]]),
                           ("aufhellen", [[0, 0], [0.4, 0.5], [1, 1]])):
            b = QPushButton(_(label))
            b.clicked.connect(lambda _x=False, p=pts: (self.curve.set_points(p), self._curve_edited()))
            cr.addWidget(b)
        cr.addStretch(1)
        v.addLayout(cr)
        self.cv_hint = self._hint("")
        v.addWidget(self.cv_hint)
        v.addStretch(1)

        # 9 · sterne einsetzen
        _w, v = self._page()
        f = QFormLayout()
        self.cb_amount = self._spin(0.0, 1.5, 1.0, 0.05)
        self.cb_amount.valueChanged.connect(lambda _v: self._combine_preview())
        f.addRow(_("sterne"), self.cb_amount)
        self.cb_sat = self._spin(0.0, 3.0, 1.0, 0.05)
        self.cb_sat.valueChanged.connect(lambda _v: self._combine_preview())
        f.addRow(_("sättigung gesamt"), self.cb_sat)
        v.addLayout(f)
        self.cb_mode = ChoiceCards([(_("überlagern (screen)"), _("natürlich, keine ausgebrannten kerne")),
                                    (_("addieren"), _("kräftiger, kerne werden schneller weiß"))])
        self.cb_mode.changed.connect(lambda _i: self._combine_preview())
        v.addWidget(self.cb_mode)
        v.addWidget(self._hint(_("Weniger als 1 lässt die Sterne zurücktreten und den Nebel wirken. Die Sättigung "
                               "wirkt zum Schluss auf das ganze Bild – Nebel und Sterne zusammen.")))
        v.addStretch(1)

        # 7 · speichern
        _w, v = self._page()
        v.addWidget(self._hint(_("Das fertige Bild speichern. TIFF 16 bit für die Weiterarbeit (Photoshop, Affinity), "
                               "JPG zum Zeigen, FITS für Siril/PixInsight.")))
        sr = QHBoxLayout()
        for label, ext in ((_("tiff 16 bit …"), ".tif"), (_("jpg …"), ".jpg"), (_("fits …"), ".fit")):
            b = QPushButton(label)
            b.clicked.connect(lambda _x=False, e=ext: self.save_final(e))
            sr.addWidget(b)
        sr.addStretch(1)
        v.addLayout(sr)
        self.save_info = self._hint("")
        v.addWidget(self.save_info)
        v.addWidget(self._hint(_("Für Fotos-Mediathek, Webseite und Druck – mit Titel, Beschreibung und Ort – geht es "
                               "in der Phase »teilen« weiter.")))
        tr = QHBoxLayout()
        tb = QPushButton(_("weiter: teilen →"))
        tb.setObjectName("primary")
        tb.clicked.connect(lambda: self.main.set_phase(4))
        tr.addWidget(tb)
        tr.addStretch(1)
        v.addLayout(tr)
        v.addStretch(1)

    @staticmethod
    def _hint(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("hint")
        lab.setWordWrap(True)
        return lab

    # ------------------------------------------------------------------ Projekt, Stack, Sitzung
    def _has(self, project: str) -> bool:
        return os.path.isdir(os.path.join(self.main.cfg.arbeit, project, "stacks"))

    def reset_view(self, project: str = ""):
        if self.run is not None:
            return
        self.status.setText("")
        self.session = {}
        if project:
            self.main.settings.setValue("edit/project", project)
        self._blank = None if (project and self._has(project)) else \
            (_("– {0}: noch kein stack –").format(project) if project else _("– projekt wählen –"))
        self.proj.blockSignals(True)
        self.proj.clear()
        if project and not self._blank:
            self.proj.addItem(project)
        self.proj.blockSignals(False)
        self.reload()
        self.go(0)

    def reload(self):
        cur = self.proj.currentText() or self.main.settings.value("edit/project", "", str)
        self.projects = edit_projects(self.main.cfg.arbeit, "stacks")
        self.proj.blockSignals(True)
        self.proj.clear()
        for p in self.projects:
            self.proj.addItem(p)
        self.proj.setCurrentIndex(max(0, self.proj.findText(cur)))
        self.proj.blockSignals(False)
        if getattr(self, "_blank", None):                  # nach »neu beginnen«: noch kein Projekt gewählt
            self.proj.blockSignals(True)
            self.proj.insertItem(0, self._blank)
            self.proj.setCurrentIndex(0)
            self.proj.blockSignals(False)
        self.fill_stacks()

    def showEvent(self, e):
        super().showEvent(e)
        if self.run is None:
            QTimer.singleShot(0, self.reload)

    def project_dir(self) -> str:
        return os.path.join(self.main.cfg.arbeit, self.proj.currentText()) if self.proj.currentText() else ""

    def fill_stacks(self, *_a):
        self.main.settings.setValue("edit/project", self.proj.currentText())
        want = getattr(self, "_want", "") or self.session.get("stack", "")
        self._want = ""
        self.stack_list.blockSignals(True)
        self.stack_list.clear()
        d = os.path.join(self.project_dir(), "stacks")
        files = sorted(imaging.list_images(d), key=os.path.getmtime, reverse=True) if os.path.isdir(d) else []
        for f in files:
            name = os.path.basename(f)
            done = os.path.isfile(os.path.join(self.project_dir(), "bearbeiten",
                                               os.path.splitext(name)[0], "sitzung.json"))
            it = QListWidgetItem(f"{name}   ·   {time.strftime('%d.%m. %H:%M', time.localtime(os.path.getmtime(f)))}"
                                 + (_("   ·   in bearbeitung") if done else ""))
            it.setData(Qt.UserRole, f)
            self.stack_list.addItem(it)
        self.stack_list.blockSignals(False)
        self.update_mix(d)
        if files:
            row = next((i for i, f in enumerate(files) if f == want), 0)
            self.stack_list.setCurrentRow(row)
            self.open_stack(self.stack_list.item(row))
        else:
            self.session = {}
            self.stack_info.setText(_("Oben ein Projekt wählen.") if self.proj.currentText() == _("– projekt wählen –")
                                    else _("Noch kein Stack – erst in »stacken« einen erzeugen."))
            self._update_steps()

    # ------------------------------------------------------------------ kanäle zusammenführen
    def mix_settings_path(self) -> str:
        return os.path.join(self.project_dir(), "bearbeiten", "kanaele.json")

    def update_mix(self, stacks_dir: str):
        self.mix_blocks = kanaele.find_blocks(stacks_dir) if stacks_dir and os.path.isdir(stacks_dir) else []
        ok = kanaele.needs_mixing(self.mix_blocks)
        self.mix_box.setVisible(ok)
        if not ok:
            return
        from stacken import fmt_live
        self.mix_parts.setText(_("bausteine: ") + " · ".join(
            f"<b>{b.filter or b.name}</b> ({kanaele.Block.label(b).split(' – ', 1)[1]}"
            + (f", {fmt_live(b.live)}" if b.live else "") + ")" for b in self.mix_blocks))
        self.mix_presets = kanaele.available(self.mix_blocks)
        try:
            with open(self.mix_settings_path(), encoding="utf-8") as fh:
                saved = json.load(fh)
        except (OSError, ValueError):
            saved = {}
        if self.mix_cards is not None:
            self.mix_cards.setParent(None)
            self.mix_cards.deleteLater()
        self.mix_cards = None
        cards = ChoiceCards([(_(kanaele.PRESETS[k][0]), _(kanaele.PRESETS[k][1])) for k in self.mix_presets])
        cards.changed.connect(lambda _i: self._mix_widgets())
        self.mix_cards_box.addWidget(cards)
        self.mix_cards = cards
        if saved.get("preset") in self.mix_presets:
            self.mix_cards.set_index(self.mix_presets.index(saved["preset"]))
        w = saved.get("weights", {})
        self.mix_ha.setValue(w.get("ha", 1.0))
        self.mix_oiii.setValue(w.get("oiii", 0.8))
        notes = []
        if any(b.name == "L" for b in self.mix_blocks):
            notes.append(_("L wird noch nicht eingemischt – das kommt als eigener schritt »L einsetzen«."))
        notes.append(_("Das Ergebnis erscheint oben als eigener Stack und wird wie jeder andere bearbeitet."))
        self.mix_note.setText(" ".join(notes))
        self._mix_widgets()

    def _mix_widgets(self):
        if not self.mix_cards:
            return
        k = self.mix_presets[min(self.mix_cards.index(), len(self.mix_presets) - 1)]
        ch = {c for b in self.mix_blocks for c in b.channels}
        lab = self.mix_form.labelForField
        for wdg, show in ((self.mix_ha, k in ("rgb_nb", "hargb") and "Ha" in ch),
                          (self.mix_oiii, k == "rgb_nb" and "OIII" in ch)):
            wdg.setVisible(show)
            if lab(wdg):
                lab(wdg).setVisible(show)

    def ask_mosaic(self):
        """Stacks aus allen Projekten anbieten, gewählte zu einem Mosaik-Projekt zusammensetzen."""
        if self.mix_thread is not None or self.run is not None:
            return
        from PySide6.QtWidgets import QCheckBox, QLineEdit, QListWidget, QListWidgetItem
        arbeit = self.main.cfg.arbeit
        box = QWidget()
        bv = QVBoxLayout(box)
        bv.setContentsMargins(0, 0, 0, 0)
        lst = QListWidget()
        lst.setMinimumHeight(260)
        from stacken import stack_facts, fmt_live
        for proj in sorted(os.listdir(arbeit)) if os.path.isdir(arbeit) else []:
            sd = os.path.join(arbeit, proj, "stacks")
            if proj.startswith(("_", ".")) or not os.path.isdir(sd):
                continue
            for f in sorted(imaging.list_images(sd), key=os.path.getmtime, reverse=True):
                cnt, live = stack_facts(f)
                it = QListWidgetItem(f"{proj} · {os.path.basename(f)}" + (f" · {fmt_live(live)}" if live else ""))
                it.setData(Qt.UserRole, (proj, f))
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Unchecked)
                lst.addItem(it)
        bv.addWidget(lst)
        name = QLineEdit()
        name.setPlaceholderText(_("name des neuen projekts"))
        crop = QCheckBox(_("auf das rechteck zuschneiden, in dem überall daten liegen"))
        crop.setChecked(True)
        bv.addWidget(name)
        bv.addWidget(crop)

        def picked():
            return [lst.item(i).data(Qt.UserRole) for i in range(lst.count()) if lst.item(i).checkState() == Qt.Checked]

        def upd(*_a):
            ps = []
            for p, _f in picked():
                if p not in ps:
                    ps.append(p)
            if not name.isModified():
                name.setText(mosaik.project_name(ps) if len(ps) > 1 else "")
        lst.itemChanged.connect(upd)
        d = dialogs.Dialog(self, _("mosaik zusammensetzen"),
                           _("Wähle je Panel einen Stack – noch linear, also direkt aus »stacken«, gleicher Filter. "
                             "Die Panels müssen sich etwas überlappen (10–30 %)."),
                           content=box, note=_("Ausgerichtet wird an den Sternen in der Überlappung. Das Mosaik wird ein eigenes Projekt "
                                               "mit nur diesem Stack; die Panel-Projekte bleiben unverändert."),
                           buttons=[(_("abbrechen"), "no"), (_("zusammensetzen →"), "go")])
        while True:
            if d.run() != "go":
                return
            sel = picked()
            proj = re.sub(r"[^a-z0-9-]+", "-", name.text().strip().lower()).strip("-")
            if len(sel) < 2:
                dialogs.warn(self, _("mindestens zwei stacks wählen"))
                continue
            if not proj:
                dialogs.warn(self, _("bitte einen namen für das mosaik-projekt eingeben"))
                continue
            break
        out = mosaik.out_path(arbeit, proj)
        self.mosaic_btn.setEnabled(False)
        self.mix_btn.setEnabled(False)
        self.proj.setEnabled(False)
        self._busy(True, _("mosaik wird zusammengesetzt …"))
        self.cancel_btn.setVisible(False)
        self.bar.setRange(0, 0)
        self.main.log(_("── mosaik zusammensetzen: {0}").format(", ".join(os.path.basename(f) for _p, f in sel)))
        self._mosaic_project = proj
        self.mix_thread = _MixThread(None, None, out, None, self, job=lambda log: mosaik.build([f for _p, f in sel], out, crop.isChecked(), log=log))
        self.mix_thread.msg.connect(lambda m: (self.main.log("   " + m), self._status(m, "")))
        self.mix_thread.done.connect(self._mosaic_done)
        self.mix_thread.start()

    def _mosaic_done(self, ok: bool, result: str):
        self.mosaic_btn.setEnabled(True)
        if ok:
            self._want = result
            self.main.settings.setValue("edit/project", self._mosaic_project)
            self.mix_thread.wait()
            self.mix_thread = None
            self._busy(False)
            self.bar.setRange(0, 100)
            self.mix_btn.setEnabled(True)
            self.proj.setEnabled(True)
            self.proj.blockSignals(True)
            self.proj.clear()
            self.proj.blockSignals(False)
            self.reload()
            self.proj.setCurrentIndex(max(0, self.proj.findText(self._mosaic_project)))
            self._want = result
            self.fill_stacks()
            self._status(_("✔ mosaik fertig: {0} – weiter wie mit jedem stack").format(os.path.basename(result)), "ok")
        else:
            self.mix_thread.wait()
            self.mix_thread = None
            self._busy(False)
            self.bar.setRange(0, 100)
            self.mix_btn.setEnabled(True)
            self.proj.setEnabled(True)
            self._status(_("✖ mosaik nicht möglich: {0}").format(result), "error")
            self.main.log(_("Mosaik nicht möglich: {0}").format(result))

    def start_mix(self):
        if self.mix_thread is not None or self.run is not None or not self.mix_cards:
            return
        preset = self.mix_presets[self.mix_cards.index()]
        weights = {"ha": self.mix_ha.value(), "oiii": self.mix_oiii.value()}
        os.makedirs(os.path.dirname(self.mix_settings_path()), exist_ok=True)
        with open(self.mix_settings_path(), "w", encoding="utf-8") as fh:
            json.dump({"preset": preset, "weights": weights}, fh, indent=1)
        stacks = os.path.join(self.project_dir(), "stacks")
        out = kanaele.out_name(stacks, self.proj.currentText(), preset)
        blocks = [b for b in self.mix_blocks if b.name != "L"]
        self.mix_btn.setEnabled(False)
        self.proj.setEnabled(False)
        self._busy(True, _("kanäle werden ausgerichtet und gemischt …"))
        self.cancel_btn.setVisible(False)
        self.bar.setRange(0, 0)
        self.main.log(_("── kanäle zusammenführen: {0} aus {1}").format(_(kanaele.PRESETS[preset][0]),
                      ", ".join(b.filter or b.name for b in blocks)))
        self.mix_thread = _MixThread(blocks, preset, out, weights, self)
        self.mix_thread.msg.connect(lambda m: (self.main.log("   " + m), self._status(m, "")))
        self.mix_thread.done.connect(self._mix_done)
        self.mix_thread.start()

    def _mix_done(self, ok: bool, result: str):
        self.mix_thread.wait()
        self.mix_thread = None
        self._busy(False)
        self.bar.setRange(0, 100)
        self.mix_btn.setEnabled(True)
        self.proj.setEnabled(True)
        if ok:
            self._want = result                            # neue Mischung gleich öffnen
            self.fill_stacks()
            self._status(_("✔ gemischt: {0}").format(os.path.basename(result)), "ok")
        else:
            self._status(_("✖ mischen fehlgeschlagen: {0}").format(result), "error")
            self.main.log(_("Mischen fehlgeschlagen: {0}").format(result))

    @staticmethod
    def _mix_kind(path: str) -> str:
        try:
            from astropy.io import fits
            return str(fits.getheader(path).get("AW_MIX", "") or "")
        except Exception:
            return ""

    def work_dir(self) -> str:
        st = self.session.get("stack", "")
        return os.path.join(self.project_dir(), "bearbeiten", os.path.splitext(os.path.basename(st))[0]) if st else ""

    def recipe_path(self) -> str:
        return os.path.join(self.project_dir(), "bearbeiten", "rezept.json")

    def open_stack(self, it):
        if it is None or self.run is not None:
            return
        st = it.data(Qt.UserRole)
        if st == self.session.get("stack"):
            return
        self.session = {"stack": st, "done": {}}
        wd = self.work_dir()
        try:
            with open(os.path.join(wd, "sitzung.json"), encoding="utf-8") as fh:
                s = json.load(fh)
            if s.get("stack") == st:
                self.session = s
        except (OSError, ValueError):
            pass
        # nur Ergebnisse behalten, die es noch gibt
        self.session["done"] = {k: v for k, v in self.session.get("done", {}).items()
                                if v == "skip" or os.path.isfile(os.path.join(wd, v))}
        self.load_params(self.session.get("params") or self.read_recipe())
        mix = self._mix_kind(st)
        if mix and not self.session.get("params"):
            # Katalog-Farbkalibrierung (SPCC) passt nur zum Breitband-Bild einer Farbkamera
            self.col_mode.set_index(0 if mix == "rgb_nb" and any(b.kind == "rgb" for b in getattr(self, "mix_blocks", []))
                                    else 2)
            self._color_widgets()
        from stacken import stack_facts, fmt_live
        cnt, live = stack_facts(st)
        self.stack_info.setText(f"{os.path.basename(st)}\n" + (_("{0} bilder · {1} belichtung · ").format(cnt, fmt_live(live)) if cnt else "")
                                + (_("rezept des projekts vorhanden – »rezept: alle schritte« wendet es an.")
                                   if os.path.isfile(self.recipe_path()) else _("noch kein rezept – entsteht beim ersten durchgang.")))
        self._cache.clear()
        self._update_steps()
        self._buttons()
        self.show_preview()

    def save_session(self):
        wd = self.work_dir()
        if not wd:
            return
        os.makedirs(wd, exist_ok=True)
        self.session["params"] = self.params()
        with open(os.path.join(wd, "sitzung.json"), "w", encoding="utf-8") as fh:
            json.dump(self.session, fh, ensure_ascii=False, indent=1)
        with open(self.recipe_path(), "w", encoding="utf-8") as fh:
            json.dump(self.params(), fh, ensure_ascii=False, indent=1)

    def read_recipe(self) -> dict:
        try:
            with open(self.recipe_path(), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    # Einstellungen ⇄ Rezept
    def params(self) -> dict:
        return {"crop": {"extra": self.crop_extra.value()},
                "gradient": {"mode": self.grad_mode.index(), "smooth": self.grad_smooth.value()},
                "color": {"mode": self.col_mode.index(), "sensor": self.col_sensor.currentText(),
                          "filter": self.col_filter.currentText(), "narrow": self.col_narrow.currentData()},
                "sharp": {"bxt": self.do_bxt.isChecked(), "stars": self.bxt_stars.value(),
                          "halos": self.bxt_halos.value(), "nonst": self.bxt_nonst.value()},
                "denoise": {"amount": self.nxt_amount.value(), "split": self.nxt_split.isChecked(),
                            "sky": self.nxt_sky.value()},
                "stretch": {"target": self.st_target.value(), "shadow": self.st_shadow.value(),
                            "stars": self.st_star.value()},
                "curves": self.curves,
                "combine": {"amount": self.cb_amount.value(), "mode": self.cb_mode.index(),
                            "sat": self.cb_sat.value()},
                "skip": [k for k, v in self.session.get("done", {}).items()
                         if v == "skip" and k not in self.missing]}     # fehlendes programm ≠ bewusst übersprungen

    def load_params(self, p: dict):
        if not p:
            return
        c = p.get("crop", {})
        self.crop_extra.setValue(c.get("extra", self.crop_extra.value()))
        g = p.get("gradient", {})
        self.grad_mode.set_index(g.get("mode", 0))
        self.grad_smooth.setValue(g.get("smooth", 0.1))
        col = p.get("color", {})
        self.col_mode.set_index(col.get("mode", 0))
        for combo, key in ((self.col_sensor, "sensor"), (self.col_filter, "filter")):
            if col.get(key):
                if combo.findText(col[key]) < 0:
                    combo.addItem(col[key])
                combo.setCurrentText(col[key])
        if col.get("narrow") in NARROW:
            self.col_narrow.setCurrentIndex(max(0, self.col_narrow.findData(col["narrow"])))
        s = p.get("sharp", {})
        self.do_bxt.setChecked(s.get("bxt", True))
        self.bxt_stars.setValue(s.get("stars", 0.25))
        self.bxt_halos.setValue(s.get("halos", 0.05))
        self.bxt_nonst.setValue(s.get("nonst", 0.5))
        dn = p.get("denoise", {})
        self.nxt_amount.setValue(dn.get("amount", s.get("denoise", 0.5)))
        self.nxt_split.setChecked(dn.get("split", False))
        self.nxt_sky.setValue(dn.get("sky", 0.85))
        st = p.get("stretch", {})
        self.st_target.setValue(st.get("target", 0.20))
        self.st_shadow.setValue(st.get("shadow", -2.8))
        self.st_star.setValue(st.get("stars", 1.0))
        cv = p.get("curves", {})
        self.curves = self._new_curves()
        if "points" in cv:                                   # Rezept aus 2.5.1: eine Kurve, eine Sättigung
            self.curves["bg"]["all"]["rgb"] = cv["points"]
            self.curves["bg"]["all"]["sat"] = cv.get("sat", 1.2)
        bg = cv.get("bg")
        if isinstance(bg, dict):
            if "rgb" in bg:                                  # Rezept aus 2.5.2: nur »überall«
                self.curves["bg"]["all"].update(bg)
            else:
                for reg in ("all", "neb", "sky", "col"):
                    if isinstance(bg.get(reg), dict):
                        self.curves["bg"][reg].update(bg[reg])
        if isinstance(cv.get("stars"), dict):
            self.curves["stars"].update(cv["stars"])
        if isinstance(cv.get("mask"), dict):
            self.curves["mask"].update(cv["mask"])
        self._curve_select()
        cb = p.get("combine", {})
        self.cb_amount.setValue(cb.get("amount", 1.0))
        self.cb_mode.set_index(cb.get("mode", 0))
        self.cb_sat.setValue(cb.get("sat", 1.0))
        self._color_widgets()

    # ------------------------------------------------------------------ Navigation
    def idx(self, sid: str) -> int:
        return [s[0] for s in STEPS].index(sid)

    def go(self, i: int):
        if self.run is not None:
            self.steps.select(self.idx(self.cur_step), emit=False)
            return
        sid = STEPS[i][0]
        self.cur_step = sid
        self.steps.select(i, emit=False)
        self.pages.setCurrentIndex(i)
        self.head.setText(STEPS[i][1].split(" · ")[1])
        self.lead.setText({
            "stack": _("Welcher Stack wird bearbeitet? Jeder Stack hat seinen eigenen Arbeitsstand. Die Einstellungen "
                     "merkt sich das Projekt als Rezept – beim nächsten, tieferen Stack geht es mit einem Klick."),
            "crop": _("Schneidet die Ränder ab, die beim Ausrichten der Nächte entstanden sind – vor dem Gradienten, "
                    "damit die Kanten das Hintergrundmodell nicht stören."),
            "gradient": _("Entfernt Aufhellungen durch Lichtverschmutzung, Mond und Restvignettierung mit GraXpert."),
            "color": _("Siril bestimmt per Plate-Solving, wohin das Bild zeigt, und kalibriert die Farben an den Sternen "
                     "aus dem Gaia-Katalog (SPCC)."),
            "sharp": _("BlurXTerminator schärft Sterne und Nebel und macht die Sterne rund."),
            "split": _("StarXTerminator nimmt die Sterne heraus – noch am linearen Bild."),
            "denoise": _("Entrauschen am Hintergrund, solange das Bild noch linear ist."),
            "stretch": _("Aus dem dunklen, linearen Bild wird ein sichtbares – Hintergrund und Sterne einzeln, wenn sie "
                       "getrennt wurden."),
            "curves": _("Kontrast, Helligkeit und Farbe mit Kurven – überall oder gezielt nur im Nebel, im Himmel oder in einer Farbe."),
            "combine": _("Die gestreckten Sterne kommen zurück ins bearbeitete Bild – zum Schluss noch einmal die Sättigung."),
            "save": _("Das fertige Bild sichern.")}[sid])
        self.run_btn.setVisible(sid not in ("stack", "save"))
        self.skip_btn.setVisible(sid in ("crop", "gradient", "color", "sharp", "split", "denoise", "curves"))
        self._buttons()
        if sid == "stretch":
            self._stretch_select(preview=False)
        if sid == "curves":
            has = bool(self.stars_of("stretch"))
            self.cv_target.setVisible(has)
            if not has:
                self.cv_target.set_index(0)
            self._curve_select()
        if sid == "combine":
            has = bool(self._stars_final())
            self.cb_amount.setEnabled(has)
            self.cb_mode.setEnabled(has)
            if not has:
                self.status.setText(_("Die Sterne wurden nicht getrennt – hier bleibt nur die Sättigung."))
        if sid == "gradient":
            exe = self.graxpert()
            self.grad_exe.setText(_("graxpert: {0}").format(exe) if exe else
                                  _("GraXpert nicht gefunden – von graxpert.com installieren (Programme-Ordner)."))
        if sid == "color":
            self._color_widgets()
            if self.col_sensor.count() == 0:
                QTimer.singleShot(50, self.load_spcc_lists)
        if not (sid == "combine" and not self._stars_final()):
            self.status.setText("")
        live = sid in ("stretch", "curves", "combine")
        self.cmp.set_index(1 if live or self.session.get("done", {}).get(sid) not in (None, "skip") else 0)
        self.show_preview()

    def _buttons(self):
        """Ein Hauptknopf: erst ausführen, wenn erledigt »weiter: nächster schritt«."""
        sid = self.cur_step
        if not sid:
            return
        done = self.session.get("done", {}).get(sid)
        finished = sid == "stack" and bool(self.session.get("stack")) or (done not in (None, "skip") and sid in WORK)
        if sid in WORK:
            self.run_btn.setText(_("nochmal") if finished else {"crop": _("zuschneiden →"), "gradient": _("gradient entfernen →"),
                                 "color": _("farbe kalibrieren →"), "sharp": _("schärfen →"), "denoise": _("entrauschen →"),
                                 "stretch": _("strecken →"), "split": _("sterne trennen →"), "curves": _("kurven anwenden →"),
                                 "combine": _("sterne einsetzen →")}[sid])
            self.run_btn.setObjectName("" if finished else "primary")
            self.run_btn.style().unpolish(self.run_btn)
            self.run_btn.style().polish(self.run_btn)
        i = self.idx(sid)
        self.next_btn.setVisible(finished and i + 1 < len(STEPS))
        if i + 1 < len(STEPS):
            self.next_btn.setText(_("weiter: {0} →").format(STEPS[i + 1][1].split(' · ')[1]))

    def _update_steps(self):
        done = self.session.get("done", {})
        self.step_btn["stack"].set_state("done" if self.session.get("stack") else "open")
        for sid in WORK:
            v = done.get(sid)
            self.step_btn[sid].set_state("done" if v and v != "skip" else ("skip" if v == "skip" else "open"))
            if v == "skip":
                self.step_btn[sid].set_state("open")
            tool = self.missing.get(sid) if v == "skip" else None
            self.step_btn[sid].set_subtitle(_("übersprungen – {0} fehlt").format(tool) if tool else SUB[sid])
        self.step_btn["save"].set_state("done" if self.session.get("saved") else "open")
        has = bool(self.session.get("stack"))
        self.recipe_btn.setEnabled(has and self.run is None)

    # Eingabe/Ausgabe eines Schritts
    def input_of(self, sid: str) -> str:
        """Ergebnis des letzten erledigten Schritts davor – sonst der Stack."""
        wd, done = self.work_dir(), self.session.get("done", {})
        pos = WORK.index(sid) if sid in WORK else len(WORK)
        for prev in reversed(WORK[:pos]):
            v = done.get(prev)
            if v and v != "skip":
                return os.path.join(wd, v)
        return self.session.get("stack", "")

    def output_of(self, sid: str) -> str:
        v = self.session.get("done", {}).get(sid)
        return os.path.join(self.work_dir(), v) if v and v != "skip" else ""

    def is_stretched(self, path: str) -> bool:
        return os.path.basename(path) in STRETCHED

    def stars_of(self, sid: str) -> str:
        """Sternbild zum Schritt (split: linear, stretch: gestreckt), falls vorhanden."""
        if self.session.get("done", {}).get(sid) in (None, "skip"):
            return ""
        p = os.path.join(self.work_dir(), STARS[sid])
        return p if os.path.isfile(p) else ""

    def invalidate_after(self, sid: str):
        """Wird ein Schritt neu gemacht, gelten die späteren nicht mehr."""
        pos = WORK.index(sid)
        done = self.session.get("done", {})
        for later in WORK[pos:]:
            if later != sid and done.get(later) == "skip":
                continue                         # »überspringen« ist eine Entscheidung, kein Ergebnis
            done.pop(later, None)
            if later in STARS:                   # altes Sternbild (Arbeitskopie) gilt nicht mehr
                p = os.path.join(self.work_dir(), STARS[later])
                if os.path.isfile(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        self.session.pop("saved", None)

    # ------------------------------------------------------------------ Vorschau
    def _pix(self, path: str) -> QPixmap | None:
        if not path or not os.path.isfile(path):
            return None
        mt = os.path.getmtime(path)
        c = self._cache.get(path)
        if c and c[0] == mt:
            return c[1]
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            d, _h = read_fits(path)
            pm = to_pixmap(d, self.is_stretched(path), max_side=8000)       # volle Auflösung zum Zoomen
        except Exception as e:
            self.caption.setText(_("nicht lesbar: {0}").format(e))
            return None
        finally:
            QApplication.restoreOverrideCursor()
        self._cache[path] = (mt, pm)
        return pm

    def _show(self, pm: QPixmap):
        """Neues Vorschaubild – Zoom und Ausschnitt bleiben erhalten, auch wenn die Auflösung wechselt."""
        v = self.view
        old = v.item.pixmap()
        if v.fit_mode or old.isNull() or pm.isNull():
            v.set_pixmap(pm)
            return
        rel = v.scale_factor() * old.width()
        c = v.mapToScene(v.viewport().rect().center())
        nx, ny = c.x() / old.width(), c.y() / old.height()
        v.set_pixmap(pm)
        v.set_zoom(rel / pm.width())
        v.centerOn(nx * pm.width(), ny * pm.height())

    def show_preview(self):
        sid = self.cur_step
        if not self.session.get("stack"):
            self._show(QPixmap())
            self.caption.setText("")
            return
        if sid == "stack":
            path = self.session["stack"]
        elif sid == "save":
            path = self.input_of("save")
        else:
            after = self.output_of(sid)
            path = after if (self.cmp.index() == 1 and after) else self.input_of(sid)
        if sid == "crop" and self.cmp.index() == 0:
            self._crop_preview()
            return
        # Schritte mit Live-Vorschau: »nachher« = aktuelle Einstellungen, »vorher« = Eingangsbild unverändert
        live = sid in ("stretch", "curves", "combine")
        if live and self.cmp.index() == 1:
            {"stretch": self._stretch_preview, "curves": self._curves_preview,
             "combine": self._combine_preview}[sid]()
            return
        if sid == "curves" and self._cv_key()[0] == "stars":
            path = self.stars_of("stretch")
        if sid == "stretch" and self.stars_of("split") and self.st_which.index() == 1:
            path = self.stars_of("split")
        pm = self._pix(path)
        if pm is not None:
            self._show(pm)
            lin = "" if self.is_stretched(path) else _(" · linear, vorschau automatisch gestreckt")
            self.caption.setText(f"{os.path.basename(path)}{lin}")

    def _crop_preview(self):
        if self.cur_step != "crop":
            return
        src = self.input_of("crop")
        pm = self._pix(src)
        if pm is None:
            return
        try:
            d, _h = read_fits(src)
        except Exception:
            return
        x0, x1, y0, y1 = auto_crop_box(d, self.crop_extra.value())
        h, w = d.shape[-2:]
        from PySide6.QtGui import QPainter, QPen, QColor
        pm = pm.copy()
        sx, sy = pm.width() / w, pm.height() / h
        p = QPainter(pm)
        p.setPen(QPen(QColor("#e3a75c"), 2))
        p.drawRect(int(x0 * sx), int((h - y1) * sy), int((x1 - x0) * sx), int((y1 - y0) * sy))
        p.end()
        self._show(pm)
        self.caption.setText(_("zuschnitt: {0} × {1} px von {2} × {3} px (goldener rahmen)").format(x1 - x0, y1 - y0, w, h))

    def _to_after(self) -> bool:
        """Beim Verstellen auf »nachher« springen; True, wenn die Vorschau schon neu gezeichnet wurde."""
        if self.cmp.index() == 0:
            self.cmp.set_index(1)
            self.show_preview()
            return True
        return False

    def _stretch_select(self, preview: bool = True):
        """Oben wählen, was man einstellt: Hintergrund oder Sterne – »strecken« macht dann beides."""
        has = bool(self.stars_of("split"))
        if not has:
            self.st_which.set_index(0)
        stars = has and self.st_which.index() == 1
        self.st_which.setVisible(has)
        self.st_bg_box.setVisible(not stars)
        self.st_star_box.setVisible(stars)
        self.st_hint.setText(
            (_("Hier stellst du die Sterne ein. ") if stars else _("Hier stellst du den Hintergrund ein. "))
            + _("Oben zwischen Hintergrund und Sternen wechseln – »hintergrund und sterne strecken« wendet dann beide "
              "Einstellungen auf einmal an.") if has else
            _("Verknüpfte Streckung über alle Farben – die Farbe aus Schritt 4 bleibt erhalten. Die Vorschau rechts "
            "zeigt das Ergebnis sofort."))
        if self.cur_step == "stretch" and not self.output_of("stretch"):
            self.run_btn.setText(_("hintergrund und sterne strecken →") if has else _("strecken →"))
        if preview:
            self.show_preview()

    def _stretch_preview(self):
        if self.cur_step != "stretch" or not self.session.get("stack") or self._to_after():
            return
        src = self.input_of("stretch")
        if not os.path.isfile(src):
            return
        try:
            d, _h = read_fits(src)
        except Exception:
            return
        step = max(1, int(np.ceil(max(d.shape[-2:]) / 2400)))
        small = d[..., ::step, ::step]
        c0, m = stf_linked(small, self.st_target.value(), self.st_shadow.value())
        stars = self.stars_of("split")
        if stars and self.st_which.index() == 1:
            sd, _h = read_fits(stars)
            self._show(to_pixmap(stretch_stars(sd[..., ::step, ::step], m, self.st_star.value()), True))
            self.caption.setText(_("vorschau: sterne · stärke {0:.1f}").format(self.st_star.value()))
            return
        self._show(to_pixmap(apply_stretch(small, c0, m), True))
        self.caption.setText(_("vorschau der streckung · hintergrund {0:.2f}").format(self.st_target.value()))

    def _small(self, path: str):
        d, _h = read_fits(path)
        step = max(1, int(np.ceil(max(d.shape[-2:]) / 2400)))
        return d[..., ::step, ::step]

    @staticmethod
    def _new_curves() -> dict:
        return {"bg": {"all": default_curves(1.2), "neb": default_curves(1.0), "sky": default_curves(1.0),
                       "col": default_curves(1.0)},
                "stars": default_curves(1.0), "mask": {"thr": -1, "soft": 0.5, "hue": 0}}

    def _cv_key(self) -> tuple[str, str]:
        tgt = "stars" if (self.cv_target.index() == 1 and self.stars_of("stretch")) else "bg"
        return tgt, CHANNELS[self.cv_chan.index()][0]

    def _region(self) -> str:
        return REGIONS[self.cv_region.index()][0] if self._cv_key()[0] == "bg" else "all"

    def _cv_set(self) -> dict:
        tgt, _ch = self._cv_key()
        return self.curves["stars"] if tgt == "stars" else self.curves["bg"][self._region()]

    def _curve_select(self):
        tgt, ch = self._cv_key()
        reg = self._region()
        self.cv_region.setVisible(tgt == "bg")
        self.mask_box.setVisible(reg != "all")
        if reg != "all":
            mf = self.mask_box.layout()
            for wdg, vis in ((self.mk_thr, reg != "col"), (self.mk_auto, reg != "col"), (self.mk_hue, reg == "col")):
                wdg.setVisible(vis)
                lab = mf.labelForField(wdg)
                if lab is not None:
                    lab.setVisible(vis)
            mk = self.curves["mask"]
            for wdg, val in ((self.mk_thr, mk["thr"] if mk["thr"] >= 0 else self._auto_thr()),
                             (self.mk_soft, mk["soft"])):
                wdg.blockSignals(True)
                wdg.setValue(val)
                wdg.blockSignals(False)
            name = next((k for k, h in HUES.items() if h == mk.get("hue", 0)), list(HUES)[0])
            self.mk_hue.blockSignals(True)
            self.mk_hue.setCurrentIndex(max(0, self.mk_hue.findData(name)))
            self.mk_hue.blockSignals(False)
        self.curve.color = {"r": "#e0675f", "g": "#6fc28a", "b": "#6c9be6", "l": "#d8dde6"}.get(ch, "#e3a75c")
        cv = self._cv_set()
        self.curve.set_points(cv[ch])
        self.cv_sat.blockSignals(True)
        self.cv_sat.setValue(cv["sat"])
        self.cv_sat.blockSignals(False)
        self.cv_hint.setText({
            "all": _("Klick setzt einen Punkt, ziehen verschiebt ihn, Doppelklick entfernt ihn. »rgb« wirkt auf alle "
                   "Farben gleich, rot/grün/blau einzeln, »luminanz« nur auf die Helligkeit."),
            "neb": _("Diese Kurve wirkt nur auf den Nebel – die hellen Bereiche über der Schwelle. »maske zeigen« färbt "
                   "rot, was betroffen ist."),
            "sky": _("Diese Kurve wirkt nur auf den Himmel – die dunklen Bereiche unter der Schwelle, z. B. zum "
                   "Abdunkeln oder Entsättigen."),
            "col": _("Diese Kurve wirkt nur auf einen Farbbereich – z. B. Türkis (OIII) kräftigen, ohne das Rot (Hα) "
                   "zu übersättigen.")}[reg])
        self.show_preview()

    def _auto_thr(self) -> float:
        src = self.input_of("curves")
        if not os.path.isfile(src):
            return 0.3
        key = ("thr", src, os.path.getmtime(src))
        if getattr(self, "_thr_key", None) != key:
            self._thr_key, self._thr_val = key, auto_threshold(self._small(src))
        return self._thr_val

    def _mask_toggle(self, on: bool):
        self.mk_show.setText(_("●  maske sichtbar – rot = wird bearbeitet") if on else _("○  maske anzeigen"))
        if hasattr(self, "curve"):
            self._curves_preview()

    def _mask_auto(self):
        self.curves["mask"]["thr"] = -1
        self.mk_thr.blockSignals(True)
        self.mk_thr.setValue(self._auto_thr())
        self.mk_thr.blockSignals(False)
        self._curves_preview()

    def _mask_edited(self, *_a):
        mk = self.curves["mask"]
        mk["thr"] = self.mk_thr.value()
        mk["soft"] = self.mk_soft.value()
        mk["hue"] = HUES.get(self.mk_hue.currentData(), 0)
        if self._region() != "all" and not self.mk_show.isChecked():
            self.mk_show.setChecked(True)                   # beim Einstellen der Maske sie auch zeigen
        self._curves_preview()

    def _curve_edited(self):
        _tgt, ch = self._cv_key()
        self._cv_set()[ch] = [list(p) for p in self.curve.points]
        self._curves_preview()

    def _sat_edited(self, v):
        self._cv_set()["sat"] = v
        self._curves_preview()

    def _curves_preview(self):
        if self.cur_step != "curves" or not self.session.get("stack") or self._to_after():
            return
        tgt, ch = self._cv_key()
        src = self.stars_of("stretch") if tgt == "stars" else self.input_of("curves")
        if not os.path.isfile(src):
            return
        key = ("curves", src, os.path.getmtime(src))
        if getattr(self, "_small_key", None) != key:
            self._small_key, self._small_img = key, self._small(src)
        if tgt == "stars":
            out = apply_curves(self._small_img, self.curves["stars"])
        else:
            out = apply_regions(self._small_img, self.curves["bg"], self.curves["mask"])
        reg = self._region()
        if reg != "all" and self.mk_show.isChecked():
            mk = self.curves["mask"]
            thr = mk["thr"] if mk["thr"] >= 0 else self._auto_thr()
            m = make_mask(self._small_img, reg, thr, mk["soft"], mk.get("hue", 0))
            base = out if out.ndim == 3 else np.stack([out] * 3)
            red = np.array([0.9, 0.15, 0.1], np.float32)[:, None, None]
            out = base * (1 - 0.55 * m) + red * 0.55 * m
        self._show(to_pixmap(out, True))
        names = {k: lab for k, lab, _s in REGIONS}
        self.caption.setText(_("vorschau {0} · kurve {1} · sättigung {2:.2f}").format(_('sterne') if tgt == 'stars' else _(names[reg]), _(dict(CHANNELS)[ch]), self._cv_set()['sat'])
                             + (_(" · rot = maske") if reg != "all" and self.mk_show.isChecked() else ""))

    def _stars_final(self) -> str:
        return self.stars_of("curves") or self.stars_of("stretch")

    def _combine_preview(self):
        if self.cur_step != "combine" or not self.session.get("stack") or self._to_after():
            return
        base, stars = self.input_of("combine"), self._stars_final()
        if not os.path.isfile(base):
            return
        key = ("combine", base, os.path.getmtime(base), os.path.getmtime(stars) if stars else 0)
        if getattr(self, "_small_key", None) != key:
            self._small_key, self._small_img = key, (self._small(base), self._small(stars) if stars else None)
        b, st = self._small_img
        img = combine(b, st, self.cb_amount.value(), self.cb_mode.index()) if st is not None else b
        self._show(to_pixmap(saturate(img, self.cb_sat.value()), True))
        self.caption.setText(_("vorschau mit sternen · stärke {0:.2f} · sättigung {1:.2f}").format(self.cb_amount.value(), self.cb_sat.value()))

    # ------------------------------------------------------------------ Ausführen
    def _busy(self, on: bool, text: str = ""):
        self.bar.setVisible(on)
        self.cancel_btn.setVisible(on)
        self.run_btn.setEnabled(not on)
        self.next_btn.setEnabled(not on)
        self.skip_btn.setEnabled(not on)
        self.recipe_btn.setEnabled(not on)
        self.main.set_busy(on)
        if text:
            self._status(text, "")

    def _status(self, text: str, state: str):
        show_status(self.status, text)
        self.status.setProperty("state", state)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def run_current(self):
        if self.session.get("stack") and self.cur_step in WORK:
            self.queue = []
            self.start_step(self.cur_step)

    def run_recipe(self):
        if not self.session.get("stack") or self.run is not None:
            return
        skip = set(self.read_recipe().get("skip", []))
        self.queue = [s for s in WORK if s not in skip]
        for s in WORK:
            if s in skip:
                self.session.setdefault("done", {})[s] = "skip"
        self.t_recipe = time.time()
        self.main.log(_("── Rezept: {0} Schritte für {1}").format(len(self.queue), os.path.basename(self.session['stack'])))
        self._next_in_queue()

    def _next_in_queue(self):
        if not self.queue:
            return
        sid = self.queue.pop(0)
        self.go(self.idx(sid))
        self.start_step(sid)

    def skip(self):
        sid = self.cur_step
        if sid not in WORK:
            return
        self.invalidate_after(sid)
        self.session.setdefault("done", {})[sid] = "skip"
        self.save_session()
        self._update_steps()
        self.go(self.idx(sid) + 1)
        if sid == "split":
            self.st_which.set_index(0)

    def cancel(self):
        self.queue = []
        if self.run is not None:
            self.run.cancel()

    def start_step(self, sid: str):
        src = self.input_of(sid)
        if not os.path.isfile(src):
            return
        wd = self.work_dir()
        os.makedirs(wd, exist_ok=True)
        out = os.path.join(wd, OUTNAME[sid])
        self.invalidate_after(sid)
        self.cur_out = out
        self.t0 = time.time()
        try:
            if sid == "crop":
                self._busy(True, _("schneide zu …"))
                QApplication.processEvents()
                d, h = read_fits(src)
                x0, x1, y0, y1 = auto_crop_box(d, self.crop_extra.value())
                write_fits(out, d[..., y0:y1, x0:x1], h)
                self.step_done(True, _("zugeschnitten auf {0} × {1} px").format(x1 - x0, y1 - y0))
            elif sid == "stretch":
                self._busy(True, _("strecke …"))
                QApplication.processEvents()
                d, h = read_fits(src)
                c0, m = stf_linked(d, self.st_target.value(), self.st_shadow.value())
                write_fits(out, apply_stretch(d, c0, m), h)
                stars = self.stars_of("split")
                if stars:
                    sd, sh = read_fits(stars)
                    write_fits(os.path.join(self.work_dir(), STARS["stretch"]),
                               stretch_stars(sd, m, self.st_star.value()), sh)
                self.step_done(True, _("hintergrund und sterne gestreckt") if stars else _("gestreckt"))
            elif sid == "curves":
                self._busy(True, _("wende die kurven an …"))
                QApplication.processEvents()
                d, h = read_fits(src)
                write_fits(out, apply_regions(d, self.curves["bg"], self.curves["mask"]), h)
                stars = self.stars_of("stretch")
                if stars:
                    sd, sh = read_fits(stars)
                    write_fits(os.path.join(self.work_dir(), STARS["curves"]), apply_curves(sd, self.curves["stars"]), sh)
                self.step_done(True, _("kurven angewendet") + (_(" (hintergrund und sterne)") if stars else ""))
            elif sid == "denoise":
                self._start_denoise(src, out)
            elif sid == "combine":
                stars = self.stars_of("curves") or self.stars_of("stretch")
                self._busy(True, _("setze die sterne ein …"))
                QApplication.processEvents()
                d, h = read_fits(src)
                if stars:
                    sd, _sh = read_fits(stars)
                    d = combine(d, sd, self.cb_amount.value(), self.cb_mode.index())
                write_fits(out, saturate(d, self.cb_sat.value()), h)
                self.step_done(True, _("sterne eingesetzt") if stars else _("sättigung angepasst"))
            elif sid == "split":
                self._start_split(src, out)
            elif sid == "gradient":
                self._start_gradient(src, out)
            elif sid == "color":
                self._start_color(src, out)
            elif sid == "sharp":
                self._start_sharp(src, out)
        except MissingTool as e:
            self.tool_missing(sid, e)
        except Exception as e:
            self.step_done(False, str(e))

    def tool_missing(self, sid: str, e: "MissingTool"):
        """Schritt ohne das nötige Programm: überspringen statt abbrechen."""
        self.run = None
        self._busy(False)
        self.missing[sid] = e.tool
        self.session.setdefault("done", {})[sid] = "skip"
        self.save_session()
        self._update_steps()
        self._status(_("⚠ übersprungen: {0}").format(e), _("warn"))
        self.main.log(_("bearbeiten · {0} übersprungen – {1} fehlt").format(sid, e.tool))
        if self.queue:
            QTimer.singleShot(300, self._next_in_queue)
        elif hasattr(self, "t_recipe"):
            del self.t_recipe
            QTimer.singleShot(300, lambda: self.go(self.idx("save")))

    # GraXpert
    def graxpert(self) -> str:
        p = self.main.settings.value("graxpert/path", "", str)
        return p if p and os.path.isfile(p) else find_graxpert()

    def _start_gradient(self, src: str, out: str):
        exe = self.graxpert()
        if not exe:
            raise MissingTool("GraXpert", _("GraXpert nicht gefunden – von graxpert.com installieren"))
        base = os.path.splitext(out)[0]
        for old in (base + ".fits", base + ".fit"):
            if os.path.exists(old):
                os.remove(old)
        args = [src, "-cli", "-cmd", "background-extraction", "-output", base,
                "-correction", "Subtraction" if self.grad_mode.index() == 0 else "Division",
                "-smoothing", f"{self.grad_smooth.value():.2f}"]
        self._busy(True, _("graxpert rechnet das hintergrundmodell …"))
        self._ext(exe, args, self._gradient_done)

    def _gradient_done(self, ok: bool, msg: str):
        base = os.path.splitext(self.cur_out)[0]
        made = next((p for p in (base + ".fits", base + ".fit", base + ".fts") if os.path.isfile(p)), "")
        if ok and made:
            if made != self.cur_out:
                os.replace(made, self.cur_out)
            self.step_done(True, _("gradient entfernt"))
        else:
            self.step_done(False, msg or _("graxpert hat kein ergebnis geschrieben"))

    # Siril: Plate-Solving + SPCC
    def _start_color(self, src: str, out: str):
        mode = self.col_mode.index()
        if mode == 2:
            self._busy(True, _("neutralisiere den hintergrund …"))
            QApplication.processEvents()
            d, h = read_fits(src)
            if d.ndim == 3:
                mono = d.mean(axis=0)
                bg = mono < np.percentile(mono, 60)
                meds = [float(np.median(d[c][bg])) for c in range(3)]
                ref = float(np.mean(meds))
                for c in range(3):
                    d[c] = np.clip(d[c] - meds[c] + ref, 0, 1)
            write_fits(out, d, h)
            self.step_done(True, _("hintergrund neutralisiert (ohne katalog)"))
            return
        exe = self.main.settings.value("siril/path", "", str) or siril.find_siril()
        if not exe or not os.path.isfile(exe):
            raise MissingTool("Siril", _("Siril nicht gefunden – Pfad in den Einstellungen"))
        work = os.path.join(self.work_dir(), "_siril")
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
        shutil.copy(src, os.path.join(work, "in.fit"))
        if mode == 1:
            rwl, gwl, bwl, rbw, gbw, bbw = NARROW[self.col_narrow.currentData()]
            spcc = (f"spcc {siril.opt('oscsensor', self.col_sensor.currentText())} -narrowband "
                    f"-rwl={rwl} -gwl={gwl} -bwl={bwl} -rbw={rbw} -gbw={gbw} -bbw={bbw}")
        else:
            spcc = f"spcc {siril.opt('oscsensor', self.col_sensor.currentText())}"
            if self.col_filter.currentText().strip():
                spcc += " " + siril.opt("oscfilter", self.col_filter.currentText())
        script = "\n".join(["requires 1.4.0", "setext fit", f"cd {siril.q(work)}", "load in",
                            "platesolve", spcc, "save out", ""])
        self.cur_work = work
        self._busy(True, _("siril: plate-solving und farbkalibrierung …"))
        self.run = siril.SirilRun(exe, script, work, self)
        self.run.line.connect(lambda s: self._status(_("siril – {0}").format(s[:150]), ""))
        self.run.finished.connect(self._color_done)
        self.run.start()

    def _color_done(self, ok: bool, msg: str):
        res = os.path.join(self.cur_work, "out.fit")
        if ok and os.path.isfile(res):
            shutil.move(res, self.cur_out)
            shutil.rmtree(self.cur_work, ignore_errors=True)
            self.step_done(True, _("farbe kalibriert (spcc)"))
        else:
            hint = ""
            if re.search(r"plate|solve|astrometr", msg or "", re.I):
                hint = _(" – plate-solving fehlgeschlagen. Ist der Sternkatalog in Siril installiert?")
            self.step_done(False, (msg or _("siril ohne ergebnis")) + hint)

    def load_spcc_lists(self):
        """Sensor- und Filternamen genau so, wie Siril sie kennt (spcc_list)."""
        exe = self.main.settings.value("siril/path", "", str) or siril.find_siril()
        if not exe or not os.path.isfile(exe):
            self.col_hint.setText(_("Siril nicht gefunden – Sensorliste nicht verfügbar."))
            return
        cached = self.main.settings.value("edit/spcc_lists", "", str)
        if cached:
            try:
                self._fill_spcc(json.loads(cached))
                return
            except ValueError:
                pass
        import subprocess
        import tempfile
        lists = {}
        with tempfile.TemporaryDirectory() as tmp:
            for kind in ("oscsensor", "oscfilter"):
                sc = os.path.join(tmp, "l.ssf")
                with open(sc, "w") as fh:
                    fh.write(f"requires 1.4.0\nspcc_list {kind}\n")
                try:
                    out = subprocess.run([exe, "-d", tmp, "-s", sc], capture_output=True, text=True,
                                         timeout=60).stdout
                except Exception:
                    out = ""
                names = []
                for raw in out.splitlines():
                    s = re.sub(r"^(log|status):\s*", "", raw.strip(), flags=re.I)
                    if not s or re.search(r"siril|running command|script|spcc_list|requires|progress|^\d+:|=+|version|"
                                          r"started|erfolgreich|success", s, re.I):
                        continue
                    names.append(s.strip(" -•*"))
                lists[kind] = [n for n in names if n]
        if lists.get("oscsensor"):
            self.main.settings.setValue("edit/spcc_lists", json.dumps(lists))
        self._fill_spcc(lists)

    def _fill_spcc(self, lists: dict):
        cur_s, cur_f = self.col_sensor.currentText(), self.col_filter.currentText()
        self.col_sensor.clear()
        self.col_sensor.addItems(lists.get("oscsensor", []))
        self.col_filter.clear()
        self.col_filter.addItem("")
        self.col_filter.addItems(lists.get("oscfilter", []))
        for combo, cur in ((self.col_sensor, cur_s), (self.col_filter, cur_f)):
            if cur:
                if combo.findText(cur) < 0:
                    combo.addItem(cur)
                combo.setCurrentText(cur)
        if not cur_s:
            guess = self._guess_sensor()
            if guess:
                self.col_sensor.setCurrentText(guess)
        self._color_widgets()

    def _guess_sensor(self) -> str:
        """Kamera aus dem FITS-Kopf → passender Sensor in Sirils Liste (ATR2600C = IMX571)."""
        try:
            from astropy.io import fits
            h = fits.getheader(self.session.get("stack", ""))
            cam = f"{h.get('INSTRUME', '')} {h.get('TELESCOP', '')}".lower()
        except Exception:
            return ""
        key = "imx571" if "2600" in cam else ("imx585" if "s30" in cam or "seestar" in cam else "")
        for i in range(self.col_sensor.count()):
            if key and key in self.col_sensor.itemText(i).lower():
                return self.col_sensor.itemText(i)
        return ""

    def _color_widgets(self):
        m = self.col_mode.index()
        self.col_sensor.setEnabled(m != 2)
        self.col_filter.setEnabled(m == 0)
        self.col_narrow.setEnabled(m == 1)
        self.col_load.setVisible(m != 2)
        self.col_hint.setText({0: _("Sensor und Filter genau wie in Siril benannt. Die Kamera wird aus dem FITS-Kopf "
                                  "vorgeschlagen."),
                               1: _("Bei Dual-/Quadband kalibriert Siril auf die Wellenlängen der Durchlassbereiche."),
                               2: _("Gleicht nur die Hintergrundfarbe an – wenn kein Sternkatalog installiert ist oder "
                                  "das Plate-Solving scheitert.")}[m])

    # rc-astro: BXT + NXT
    def _start_sharp(self, src: str, out: str):
        rc = self.main.settings.value("bxt/rc_path", "", str) or self.main.find_rc()
        if not rc or not os.path.isfile(rc):
            raise MissingTool("RC-Astro", _("rc-astro nicht gefunden – Pfad in den Einstellungen"))
        jobs = []
        cur = src
        if self.do_bxt.isChecked():
            tmp = out + ".bxt.fit"
            jobs.append((_("blurxterminator schärft"), ["bxt", cur, "--sharpen-stars", f"{self.bxt_stars.value():.2f}",
                                                     "--adjust-star-halos", f"{self.bxt_halos.value():.2f}",
                                                     "--sharpen-nonstellar", f"{self.bxt_nonst.value():.2f}",
                                                     "--output", tmp, "--overwrite"], tmp))
            cur = tmp
        if not jobs:
            shutil.copy(src, out)
            self.step_done(True, _("nichts gewählt – unverändert übernommen"))
            return
        self.sharp_jobs, self.sharp_rc = jobs, rc
        self._sharp_next(True, "")

    def _sharp_next(self, ok: bool, msg: str):
        if not ok:
            self.step_done(False, msg)
            return
        if not self.sharp_jobs:
            last = self.sharp_last
            if last != self.cur_out and os.path.isfile(last):
                os.replace(last, self.cur_out)
            tmp = self.cur_out + ".bxt.fit"
            if os.path.exists(tmp):
                os.remove(tmp)
            self.step_done(True, _("geschärft"))
            return
        label, args, res = self.sharp_jobs.pop(0)
        self.sharp_last = res
        self._busy(True, f"{label} …")
        self._ext(self.sharp_rc, args, self._sharp_next)

    def _nxt_label(self):
        lab = self.nxt_f2.labelForField(self.nxt_amount)
        if lab is not None:
            lab.setText(_("stärke nebel") if self.nxt_split.isChecked() else _("stärke"))

    # rc-astro: NXT am Hintergrund (oder am ganzen Bild, wenn nicht getrennt)
    def _start_denoise(self, src: str, out: str):
        rc = self.main.settings.value("bxt/rc_path", "", str) or self.main.find_rc()
        if not rc or not os.path.isfile(rc):
            raise MissingTool("RC-Astro", _("rc-astro nicht gefunden – Pfad in den Einstellungen"))
        neb = self.nxt_amount.value()
        sky = self.nxt_sky.value() if self.nxt_split.isChecked() else neb
        run = max(neb, sky, 0.01)
        self.dn = (src, neb, sky, run)
        self._busy(True, _("noisexterminator entrauscht …"))
        self._ext(rc, ["nxt", src, "--denoise", f"{run:.2f}", "--output", out, "--overwrite"], self._denoise_done)

    def _denoise_done(self, ok: bool, msg: str):
        src, neb, sky, run = self.dn
        if not ok or not os.path.isfile(self.cur_out):
            self.step_done(False, msg or _("noisexterminator hat kein ergebnis geschrieben"))
            return
        if abs(neb - sky) < 1e-3:
            self.step_done(True, _("entrauscht"))
            return
        # einmal kräftig entrauscht – über die Himmelsmaske dosiert einblenden
        d, h = read_fits(src)
        dn, _h2 = read_fits(self.cur_out)
        c0, m = stf_linked(d, 0.25, -2.8)
        vis = apply_stretch(d, c0, m)                        # Maske am sichtbaren Bild bestimmen
        sky_m = make_mask(vis, "sky", auto_threshold(vis), 0.6)
        f = (neb + (sky - neb) * sky_m) / run
        write_fits(self.cur_out, d + (dn - d) * f, h)
        self.step_done(True, _("entrauscht (nebel {0:.2f}, himmel {1:.2f})").format(neb, sky))

    # rc-astro: SXT – Hintergrund ohne Sterne; Sterne = Original minus Hintergrund (linear)
    def _start_split(self, src: str, out: str):
        rc = self.main.settings.value("bxt/rc_path", "", str) or self.main.find_rc()
        if not rc or not os.path.isfile(rc):
            raise MissingTool("RC-Astro", _("rc-astro nicht gefunden – Pfad in den Einstellungen"))
        self.split_src = src
        self._busy(True, _("starxterminator nimmt die sterne heraus …"))
        self._ext(rc, ["sxt", src, "--output", out, "--overwrite"], self._split_done)

    def _split_done(self, ok: bool, msg: str):
        if not ok or not os.path.isfile(self.cur_out):
            self.step_done(False, msg or _("starxterminator hat kein ergebnis geschrieben"))
            return
        d, h = read_fits(self.split_src)
        sl, _h2 = read_fits(self.cur_out)
        write_fits(os.path.join(self.work_dir(), STARS["split"]), np.clip(d - sl, 0, 1), h)
        self.step_done(True, _("sterne getrennt"))

    # gemeinsamer Start für externe Programme
    def _ext(self, exe: str, args: list[str], done):
        self.run = ExtRun(exe, args, os.path.join(self.work_dir(), "protokoll.log"), self)
        self.run.line.connect(lambda s: self.status.setText(f"{s[:150]}"))
        self.run.finished.connect(lambda ok, msg: self._ext_done(ok, msg, done))
        self.run.start()

    def _ext_done(self, ok, msg, done):
        self.run = None
        done(ok, msg)

    def step_done(self, ok: bool, msg: str):
        self.run = None
        self._busy(False)
        sid = self.cur_step
        el = time.time() - self.t0
        if ok:
            self.session.setdefault("done", {})[sid] = os.path.basename(self.cur_out)
            self.save_session()
            self._status(f"✔ {msg} ({el:.0f} s)", _("ok"))
            self.main.log(_("bearbeiten · {0}: {1}").format(sid, msg))
            self._update_steps()
            self._buttons()
            self.cmp.set_index(1)
            self._cache.pop(self.cur_out, None)
            self.show_preview()
            if self.queue:
                QTimer.singleShot(300, self._next_in_queue)
            elif hasattr(self, "t_recipe"):
                self.main.notify(_("bearbeiten"), _("rezept durchgelaufen"))
                del self.t_recipe
                QTimer.singleShot(300, lambda: self.go(self.idx("save")))
        else:
            self.queue = []
            self._status(_("✖ {0}  (protokoll: {1})").format(msg, os.path.join(self.work_dir(), 'protokoll.log')), _("error"))
            self.main.log(_("bearbeiten · {0} fehlgeschlagen: {1}").format(sid, msg))
            self._update_steps()

    # ------------------------------------------------------------------ Speichern
    def save_final(self, ext: str):
        src = self.input_of("save")
        if not os.path.isfile(src):
            return
        proj = self.proj.currentText()
        name = f"{proj}_{time.strftime('%Y-%m-%d')}"
        start = os.path.join(self.main.settings.value("edit/save_dir", plat.std_dir("desktop"), str), name + ext)
        path, _f = QFileDialog.getSaveFileName(self, _("bild speichern unter"), start)
        if not path:
            return
        if not path.lower().endswith(ext):
            path = os.path.splitext(path)[0] + ext
        self.main.settings.setValue("edit/save_dir", os.path.dirname(path))
        try:
            from stacken import export_stack
            export_stack(src, path, stretch=not self.is_stretched(src))
        except Exception as e:
            dialogs.warn(self, _("nicht gespeichert"), os.path.basename(path), note=str(e))
            return
        self.session["saved"] = path
        self.save_session()
        self._update_steps()
        self.save_info.setText(_("✔ gespeichert: {0}").format(path))
        self.main.log(_("Bild gespeichert: {0}").format(path))
