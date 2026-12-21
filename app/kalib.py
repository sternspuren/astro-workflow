# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""sichten · 1 – Kalibrierung prüfen.

Für jede Gruppe von Lights (Nacht, Filter, Belichtung, Gain, Offset, Temperatur) wird gesucht:
  * Flats  – im Nacht-Ordner (flats_<filter>) oder in der Kalibrier-Bibliothek
  * Flat-Darks oder passende Bias
  * Darks  – in der Kalibrier-Bibliothek (gleiche Kamera, Gain, Offset, Modus, Belichtung, Temperatur)
und auf Plausibilität geprüft (Flat-Helligkeit, Temperatur, Offset).
"""
from __future__ import annotations

from i18n import _, spaced

import dialogs
import os
import re
import shutil
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

import imaging
import ingest
from workers import remove_file

OK, WARN, BAD, NONE = "ok", "warn", "bad", "none"
MARK = {OK: ("✓", "#7cc49a"), WARN: ("!", "#e3a75c"), BAD: ("✕", "#f07a6a"), NONE: ("–", "#9aa3af")}
REJECT = "_aussortiert"

FLAT_LOW, FLAT_HIGH = 0.15, 0.85          # sinnvolle Flat-Helligkeit (Anteil am Vollausschlag)
TEMP_OK, TEMP_WARN = 1.0, 3.0              # °C Abweichung Darks ↔ Lights

_LIB_RE = re.compile(r"^g(?P<g>[\d.]+|x)_o(?P<o>[\d.]+|x)(?:_(?P<mode>[a-z]+))?_(?P<t>-?[\d.]+|x)c"
                     r"(?:_bin(?P<b>\d+))?(?:_(?P<e>[\d.]+)s)?$")


@dataclass
class Cell:
    state: str
    text: str
    detail: str = ""


@dataclass
class Row:
    lights_dir: str
    title: str = ""
    sub: str = ""
    darks: Cell = None
    flats: Cell = None
    bias: Cell = None
    result: str = OK
    checks: list = field(default_factory=list)     # (state, was, detail)
    bad_flats: list = field(default_factory=list)


# ---------------------------------------------------------------------------------
def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _f(v, nd=0):
    if v is None:
        return "?"
    s = f"{v:.{nd}f}".replace(".", ",")
    return s.rstrip("0").rstrip(",") if "," in s else s


def library_sets(calib_root: str, camera_slug: str, kind: str) -> list[dict]:
    """Ordner der Kalibrier-Bibliothek (darks/bias) mit ihren Parametern."""
    base = os.path.join(calib_root, camera_slug, kind)
    out = []
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base)):
        m = _LIB_RE.match(name)
        p = os.path.join(base, name)
        if not m or not os.path.isdir(p):
            continue
        n = len(imaging.list_images(p))
        if not n:
            continue
        out.append({"path": p, "name": name, "count": n, "gain": _num(m["g"]), "offset": _num(m["o"]),
                    "mode": m["mode"] or "", "temp": _num(m["t"]), "bin": int(m["b"] or 1),
                    "exp": _num(m["e"])})
    return out


def flat_level(path: str) -> float | None:
    """Median eines Flats als Anteil am Vollausschlag (liest nur jedes 8. Pixel)."""
    try:
        from astropy.io import fits
        with fits.open(path, memmap=True, do_not_scale_image_data=True) as hdul:
            h = hdul[0].header
            d = hdul[0].data
            if d is None:
                return None
            s = np.asarray(d[..., ::8, ::8], dtype=np.float64) * float(h.get("BSCALE", 1)) + float(h.get("BZERO", 0))
            bits = int(h.get("BITPIX", 16))
            full = 65535.0 if bits in (16, 32) and s.max() > 1.5 else 1.0
            return float(np.median(s)) / full
    except Exception:
        return None


def _same(a, b, tol=0.01):
    return a is None or b is None or abs(a - b) <= tol


def check_lights(lights_dir: str, calib_root: str, night_hour: int) -> Row:
    files = imaging.list_images(lights_dir)
    row = Row(lights_dir)
    if not files:
        row.title = os.path.basename(lights_dir)
        row.result = BAD
        row.darks = row.flats = row.bias = Cell(NONE, "–")
        row.checks.append((BAD, _("keine lights"), _("im ordner liegen keine bilder")))
        return row
    sample = [ingest.describe(p, night_hour) for p in files[:: max(1, len(files) // 8)][:10]]
    f0 = sample[0]
    temps = [f.temp for f in sample if f.temp is not None]
    temp = float(np.median(temps)) if temps else None
    flt = f0.filter or _("ohne filter")
    night = f0.night[8:10] + "." + f0.night[5:7] + "." if len(f0.night) >= 10 else "?"
    row.title = f"{night} · {flt.lower()} · {len(files)} × {_f(f0.exptime)} s"
    row.sub = " · ".join(x for x in [
        f"{_f(temp)} °c" if temp is not None else "",
        f"gain {_f(f0.gain)}" if f0.gain is not None else "",
        f"offset {_f(f0.offset)}" if f0.offset is not None else "",
        f0.readout, f"bin {f0.binning}", f0.device] if x)

    # ---- Seestar & Co.: kalibrieren selbst ------------------------------------
    if "seestar" in f0.device:
        row.darks = Cell(OK, _("im gerät"), _("der seestar zieht darks selbst ab"))
        row.flats = Cell(NONE, "–", _("seestar: keine flats nötig"))
        row.bias = Cell(NONE, "–")
        row.checks = [(OK, "seestar", _("das gerät kalibriert die einzelbilder selbst. hier ist nichts zu tun."))]
        row.result = OK
        return row

    night_dir = os.path.dirname(lights_dir)
    fslug = ingest.slug(f0.filter) if f0.filter else "ohne-filter"
    cam = f0.camera_slug or f0.device_slug

    # ---- Flats -----------------------------------------------------------------
    flat_dir = os.path.join(night_dir, f"flats_{fslug}")
    if not os.path.isdir(flat_dir):
        alt = os.path.join(calib_root, cam, "flats", os.path.basename(night_dir), f"flats_{fslug}")
        flat_dir = alt if os.path.isdir(alt) else ""
    flats = imaging.list_images(flat_dir) if flat_dir else []
    if not flats:
        row.flats = Cell(BAD, "keine", _("filter {0} · nicht im nacht-ordner, nicht in der bibliothek").format(flt.lower()))
        row.checks.append((BAD, "flats", _("keine flats für filter {0} in dieser nacht gefunden").format(flt.lower())))
    else:
        levels = [(p, flat_level(p)) for p in flats]
        vals = [v for _x, v in levels if v is not None]
        bad = [p for p, v in levels if v is not None and not (FLAT_LOW <= v <= FLAT_HIGH)]
        med = float(np.median(vals)) if vals else None
        if vals and len(vals) >= 5:
            mad = float(np.median([abs(v - med) for v in vals])) * 1.4826
            bad += [p for p, v in levels if v is not None and p not in bad and abs(v - med) > max(6 * mad, 0.08)]
        row.bad_flats = bad
        where = _("gleiche nacht") if os.path.dirname(flat_dir) == night_dir else _("aus der bibliothek")
        lvl = f"{med * 100:.0f} %" if med is not None else "?"
        if bad:
            row.flats = Cell(WARN, _("{0} von {1} auffällig").format(len(bad), len(flats)), _("übrige bei {0}").format(lvl))
            row.checks.append((WARN, _("helligkeit der flats"),
                               _("{0} flats bei {1}, {2} zu hell, zu dunkel oder deutlich anders (dämmerung, wolke?)").format(len(flats) - len(bad), lvl, len(bad))))
        else:
            row.flats = Cell(OK, f"{len(flats)} · {where}", _("helligkeit {0}").format(lvl))
            row.checks.append((OK, "flats", _("{0} flats, filter {1}, {2}, helligkeit {3}").format(len(flats), flt.lower(), where, lvl)))

    # ---- Flat-Darks / Bias -----------------------------------------------------
    fd_dir = os.path.join(night_dir, f"flatdarks_{fslug}")
    fds = imaging.list_images(fd_dir) if os.path.isdir(fd_dir) else []
    bias_sets = [b for b in library_sets(calib_root, cam, "bias")
                 if _same(b["gain"], f0.gain) and _same(b["offset"], f0.offset) and b["mode"] == f0.readout
                 and b["bin"] == f0.binning]
    if fds:
        row.bias = Cell(OK, f"{len(fds)} flat-darks", _("aus derselben nacht"))
        row.checks.append((OK, "flat-darks", _("{0} flat-darks für die flats vorhanden").format(len(fds))))
    elif bias_sets:
        best = max(bias_sets, key=lambda b: b["count"])
        row.bias = Cell(OK, f"{best['count']} bias", best["name"])
        row.checks.append((OK, "bias", _("{0} bias mit passendem gain/offset ({1})").format(best['count'], best['name'])))
    else:
        st = WARN if flats else NONE
        row.bias = Cell(st, "keine", _("weder flat-darks noch passende bias"))
        if flats:
            row.checks.append((WARN, _("flat-darks / bias"), _("für die flats fehlen flat-darks oder passende bias")))

    # ---- Darks -----------------------------------------------------------------
    darks = library_sets(calib_root, cam, "darks")
    cand = [d for d in darks if _same(d["gain"], f0.gain) and _same(d["offset"], f0.offset)
            and d["mode"] == f0.readout and d["bin"] == f0.binning]
    exact = [d for d in cand if _same(d["exp"], f0.exptime, 0.05)]
    if not exact:
        avail = sorted({_f(d["exp"]) + " s" for d in cand if d["exp"]})
        detail = ("vorhanden: " + ", ".join(avail)) if avail else _("keine darks mit diesem gain/offset")
        row.darks = Cell(BAD, _("keine {0} s").format(_f(f0.exptime)), detail)
        row.checks.append((BAD, _("belichtung der darks"), _("keine darks mit {0} s · {1}").format(_f(f0.exptime), detail)))
    else:
        best = min(exact, key=lambda d: abs((d["temp"] or 0) - (temp or 0)) if temp is not None else 0)
        dt = abs(best["temp"] - temp) if best["temp"] is not None and temp is not None else 0.0
        txt = f"{best['count']} × {_f(best['exp'])} s, {_f(best['temp'])} °c"
        if dt <= TEMP_OK:
            row.darks = Cell(OK, txt, best["name"])
            row.checks.append((OK, "darks", _("{0} – passt zu den lights").format(txt)))
        elif dt <= TEMP_WARN:
            row.darks = Cell(WARN, _("bei {0} °c").format(_f(best['temp'])), _("{0} °c daneben").format(_f(dt)))
            row.checks.append((WARN, _("temperatur der darks"), _("lights {0} °c, darks {1} °c – passen nur bedingt").format(_f(temp), _f(best['temp']))))
        else:
            row.darks = Cell(BAD, _("bei {0} °c").format(_f(best['temp'])), _("{0} °c daneben").format(_f(dt)))
            row.checks.append((BAD, _("temperatur der darks"), _("lights {0} °c, darks {1} °c – zu weit auseinander").format(_f(temp), _f(best['temp']))))
        z = ingest.zero_fraction(imaging.list_images(best["path"])[0])
        if z is not None and z > 0.01:
            row.checks.append((WARN, _("offset der darks"), _("{0:.0f} % der pixel bei 0 – offset zu niedrig").format(z * 100)))

    # ---- Kühlung der Lights ---------------------------------------------------
    st = [f.settemp for f in sample if f.settemp is not None]
    if st and temp is not None and abs(float(np.median(st)) - temp) > TEMP_OK:
        row.checks.append((WARN, _("kühlung"), _("ziel {0} °c, erreicht {1} °c").format(_f(float(np.median(st))), _f(temp))))

    states = [c[0] for c in row.checks]
    row.result = BAD if BAD in states else (WARN if WARN in states else OK)
    return row


# ---------------------------------------------------------------------------------
class _CheckWorker(QObject):
    row = Signal(object)
    progress = Signal(int, int)
    finished = Signal()

    def __init__(self, dirs, calib_root, night_hour):
        super().__init__()
        self.dirs, self.calib_root, self.night_hour = dirs, calib_root, night_hour

    def run(self):
        for i, d in enumerate(self.dirs):
            self.progress.emit(i, len(self.dirs))
            try:
                r = check_lights(d, self.calib_root, self.night_hour)
            except Exception as e:
                r = Row(d, title=os.path.basename(d), result=BAD,
                        darks=Cell(NONE, "–"), flats=Cell(NONE, "–"), bias=Cell(NONE, "–"),
                        checks=[(BAD, "fehler", str(e))])
            self.row.emit(r)
        self.progress.emit(len(self.dirs), len(self.dirs))
        self.finished.emit()


class KalibTab(QWidget):
    summary = Signal(str, str)        # Untertitel, Zustand für die Schrittliste
    next_step = Signal()

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.rows: list[Row] = []
        self.dirs: list[str] = []
        self.thread = None
        self.worker = None
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        center = QWidget()
        v = QVBoxLayout(center)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(12)
        t = QLabel(_("kalibrierung prüfen"))
        t.setObjectName("h1")
        v.addWidget(t)
        lead = QLabel(_("Für jede Gruppe von Lights: Gibt es passende Darks, Flats und Bias – und sind sie in Ordnung?"))
        lead.setObjectName("lead")
        lead.setWordWrap(True)
        v.addWidget(lead)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        v.addWidget(self.bar)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([_("lights"), _("darks"), _("flats"), _("bias / flat-darks"), _("ergebnis")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for c in range(4):
            hh.setSectionResizeMode(c, QHeaderView.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.setWordWrap(True)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.itemSelectionChanged.connect(self.show_details)
        v.addWidget(self.table, 1)
        foot = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("hint")
        foot.addWidget(self.status, 1)
        again = QPushButton(_("neu prüfen"))
        again.clicked.connect(self.start)
        foot.addWidget(again)
        v.addLayout(foot)
        note = QLabel(_("Darks und Bias sucht die App in der Kalibrier-Bibliothek, Flats und Flat-Darks im Ordner der "
                      "Nacht. Seestar-Bilder sind vom Gerät schon kalibriert."))
        note.setObjectName("hint")
        note.setWordWrap(True)
        v.addWidget(note)
        h.addWidget(center, 1)

        side = QFrame()
        side.setObjectName("panel")
        side.setFixedWidth(360)
        self.sv = QVBoxLayout(side)
        self.sv.setContentsMargins(20, 22, 20, 20)
        self.sv.setSpacing(10)
        lab = QLabel(spaced(_("ausgewählt")))
        lab.setObjectName("gesperrt")
        self.sv.addWidget(lab)
        self.sel_title = QLabel("–")
        self.sel_title.setObjectName("h2")
        self.sel_title.setWordWrap(True)
        self.sv.addWidget(self.sel_title)
        self.checks_box = QVBoxLayout()
        self.checks_box.setSpacing(8)
        self.sv.addLayout(self.checks_box)
        self.sv.addStretch(1)
        self.flat_btn = QPushButton("")
        self.flat_btn.setVisible(False)
        self.flat_btn.clicked.connect(self.reject_flats)
        self.sv.addWidget(self.flat_btn)
        nxt = QPushButton(_("weiter: grob aussortieren →"))
        nxt.setObjectName("primary")
        nxt.clicked.connect(self.next_step.emit)
        self.sv.addWidget(nxt)
        h.addWidget(side)

    # ------------------------------------------------------------------------
    def set_dirs(self, dirs: list[str]):
        self.dirs = list(dirs)
        self.rows = []
        self.table.setRowCount(0)
        self.show_details()
        if self.dirs and self.isVisible():
            self.start()

    def showEvent(self, e):
        super().showEvent(e)
        if self.dirs and not self.rows and self.thread is None:
            self.start()

    def start(self):
        if self.thread is not None or not self.dirs:
            return
        self.rows = []
        self.table.setRowCount(0)
        self.bar.setVisible(True)
        self.status.setText(_("Prüfe …"))
        cfg = self.main.cfg
        self.thread = QThread()
        self.worker = _CheckWorker(self.dirs, cfg.kalibrierung, cfg.night_hour)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.row.connect(self._add_row)
        self.worker.progress.connect(self._progress)
        self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self._done)
        self.thread.start()

    def _progress(self, i, n):
        self.bar.setMaximum(max(1, n))
        self.bar.setValue(i)

    def _cell(self, cell: Cell) -> QTableWidgetItem:
        mark, color = MARK[cell.state]
        it = QTableWidgetItem(f"{mark}  {cell.text}" + (f"\n{cell.detail}" if cell.detail else ""))
        it.setForeground(QColor(color) if cell.state in (WARN, BAD) else QColor("#f4eee2"))
        return it

    def _add_row(self, r: Row):
        self.rows.append(r)
        i = self.table.rowCount()
        self.table.insertRow(i)
        t = QTableWidgetItem(f"{r.title}\n{r.sub}")
        self.table.setItem(i, 0, t)
        self.table.setItem(i, 1, self._cell(r.darks))
        self.table.setItem(i, 2, self._cell(r.flats))
        self.table.setItem(i, 3, self._cell(r.bias))
        mark, color = MARK[r.result]
        res = QTableWidgetItem({OK: _("✓ bereit"), WARN: _("! prüfen"), BAD: _("✕ fehlt")}[r.result])
        res.setForeground(QColor(color))
        self.table.setItem(i, 4, res)
        self.table.resizeRowToContents(i)
        self.table.setRowHeight(i, max(58, self.table.rowHeight(i)))
        if i == 0:
            self.table.selectRow(0)

    def _done(self):
        if self.thread is not None and not self.thread.isFinished() and not self.thread.wait(200):
            return
        self.thread = None
        self.worker = None
        self.bar.setVisible(False)
        n = len(self.rows)
        bad = sum(1 for r in self.rows if r.result == BAD)
        warn = sum(1 for r in self.rows if r.result == WARN)
        parts = [_("{0} gruppen").format(n)] + ([_("{0} fehlt").format(bad)] if bad else []) + ([_("{0} prüfen").format(warn)] if warn else [])
        self.status.setText(" · ".join(parts))
        self.summary.emit(" · ".join(parts), _("warn") if (bad or warn) else _("done"))

    def show_details(self):
        while self.checks_box.count():
            w = self.checks_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows or rows[0] >= len(self.rows):
            self.sel_title.setText("–")
            self.flat_btn.setVisible(False)
            return
        r = self.rows[rows[0]]
        self.sel_title.setText(r.title)
        for state, what, detail in r.checks:
            mark, color = MARK[state]
            w = QLabel(_("<span style='color:{0}; font-weight:600'>{1}</span>&nbsp;&nbsp;{2}<br><span style='color:#9aa3af; font-size:12px'>{3}</span>").format(color, mark, what, detail))
            w.setWordWrap(True)
            w.setTextFormat(Qt.RichText)
            self.checks_box.addWidget(w)
        self.flat_btn.setVisible(bool(r.bad_flats))
        self.flat_btn.setText(_("{0} auffällige flats in den papierkorb").format(len(r.bad_flats)))
        self._sel = r

    def reject_flats(self):
        r = getattr(self, "_sel", None)
        if not r or not r.bad_flats:
            return
        if not dialogs.ask(self, _("flats aussortieren"),
                           _("{0} auffällige Flats kommen in den Papierkorb.").format(len(r.bad_flats)),
                           note=_("Die Originale liegen weiterhin unverändert in den Rohdaten auf dem NAS. Welche "
                           "Flats aussortiert wurden, steht danach in »aussortiert.txt« im Ordner."),
                           ok=_("{0} in den papierkorb").format(len(r.bad_flats))):
            return
        for p in r.bad_flats:
            try:
                with open(os.path.join(os.path.dirname(p), "aussortiert.txt"), "a", encoding="utf-8") as fh:
                    fh.write(f"{os.path.basename(p)}\tflat: helligkeit auffällig\n")
            except OSError:
                pass
            try:
                remove_file(p, "trash")
            except Exception as e:
                self.main.log(_("Flat nicht in den Papierkorb: {0} – {1}").format(p, e))
        self.main.log(_("{0} auffällige Flats aussortiert ({1}).").format(len(r.bad_flats), os.path.dirname(r.bad_flats[0])))
        self.start()
