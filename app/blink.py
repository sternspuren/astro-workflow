# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Schritt ④ – Ansehen und Blinken mit Messwerten, zwei Listen und Abschluss."""
from __future__ import annotations

from i18n import _

import dialogs
import json
import math
import os
import shutil
from collections import OrderedDict

from PySide6.QtCore import (QEvent, QObject, QPointF, QRectF, QRunnable, QStandardPaths, Qt,
                            QThread, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QFrame, QGraphicsPixmapItem,
                               QGraphicsScene, QGraphicsView, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QMessageBox, QPushButton, QSizePolicy,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import imaging

MARK_FILE = ".vorgemerkt.json"
from workers import remove_file, TransferWorker

REJECT_FOLDER = "_aussortiert"
REASON_HELP = (_("Auffällig heißt: ein einzelner Wert weicht deutlich vom Rest der Nacht ab.\n"
               "Doppelsterne / Sterne verformt / Strichspur – Wind, Erschütterung oder Nachführung\n"
               "unscharf – Seeing oder Fokus\n"
               "Wolken/Dunst? – wenig Signal bei hellerem Hintergrund\n"
               "wenig Signal – weniger oder schwächere Sterne als üblich\n"
               "Hintergrund hell – Dämmerung, Mond oder Streulicht"))

# Messgrößen: Schlüssel, Spaltentitel, Format, "schlecht wenn" ('>' = hoher Wert ist schlecht)
METRICS = [
    ("score", _("Qualität"), "{:.0f}", "<"),
    ("fwhm", "FWHM", "{:.2f}", ">"),
    ("stars", "Sterne", "{:.0f}", "<"),
    ("elong", "Streckung", "{:.2f}", ">"),
    ("snr", "Signal", "{:.0f}", "<"),
    ("background", _("Hgr. %"), "{:.3f}", ">"),
]
PERCENT_KEYS = {"background", "noise"}
DECIMALS = {"score": 0, "fwhm": 2, "stars": 0, "elong": 2, "snr": 0, "background": 3}

# Gewichtung für den Qualitätswert: Schlüssel, Gewicht, Richtung (+1: hoch = schlecht),
# Mindeststreuung relativ zum Median, Mindeststreuung absolut
SCORE_DEF = [
    ("fwhm", 0.30, +1, 0.08, 0.0),
    ("snr", 0.25, -1, 0.08, 0.0),
    ("elong", 0.20, +1, 0.0, 0.04),
    ("stars", 0.15, -1, 0.08, 0.0),
    ("background", 0.10, +1, 0.05, 0.0),
]
ELONG_LIMIT = 1.30          # ab hier sind Sterne in jedem Fall deutlich verformt
KO_SIGMA = 4.0


def ival(it: dict, key: str) -> float:
    """Wert einer Messgröße für ein Bild (Prozentwerte schon ×100)."""
    if key == "score":
        v = it.get("score")
        return float("nan") if v is None else float(v)
    st = it.get("stats")
    if not st:
        return float("nan")
    v = st.get(key, float("nan"))
    if v is None:
        return float("nan")
    return float(v) * (100.0 if key in PERCENT_KEYS else 1.0)


def _robust(vals):
    vals = sorted(vals)
    med = vals[len(vals) // 2]
    mad = sorted(abs(v - med) for v in vals)[len(vals) // 2] * 1.4826
    return med, mad


def evaluate(items: list[dict]) -> None:
    """Berechnet Qualitätswert (0–100), Auffälligkeiten und Gründe für alle gemessenen Bilder."""
    measured = [it for it in items if it.get("stats")]
    ref = {}
    for key, _x, _x, rel, ab in SCORE_DEF:
        vals = [v for v in (ival(it, key) for it in measured) if not math.isnan(v)]
        if len(vals) >= 3:
            med, mad = _robust(vals)
            ref[key] = (med, max(mad, abs(med) * rel, ab, 1e-9))
    relative = len(measured) >= 5
    for it in items:
        it["score"], it["reasons"] = None, []
        if not it.get("stats"):
            continue
        bad, wsum, b = 0.0, 0.0, {}
        for key, w, sign, _x, _x in SCORE_DEF:
            v = ival(it, key)
            if key in ref and not math.isnan(v):
                med, spread = ref[key]
                b[key] = sign * (v - med) / spread
                bad += w * max(-3.0, min(8.0, b[key]))
                wsum += w
        if wsum and relative:
            it["score"] = max(0.0, min(100.0, 70.0 - 12.0 * bad / wsum))
        reasons = []
        st = it["stats"]
        el = ival(it, "elong")
        el_limit = ELONG_LIMIT
        if relative and "elong" in ref:
            med, spread = ref["elong"]
            el_limit = max(ELONG_LIMIT, med + max(KO_SIGMA * spread, 0.12))
        if (st.get("double") or 0) >= 0.25:
            reasons.append(_("Doppelsterne"))
        elif not math.isnan(el) and el > el_limit:
            if (st.get("trail") or 0) >= 2.0:
                reasons.append(_("Strichspur"))
            else:
                reasons.append(_("Sterne verformt"))
        if relative:
            if b.get("fwhm", 0) > KO_SIGMA:
                reasons.append(_("unscharf"))
            low_signal = b.get("snr", 0) > KO_SIGMA or b.get("stars", 0) > KO_SIGMA
            bright = b.get("background", 0) > 2.0
            if low_signal and bright:
                reasons.append(_("Wolken/Dunst?"))
            elif low_signal:
                reasons.append(_("wenig Signal"))
            elif b.get("background", 0) > 5.0:
                reasons.append(_("Hintergrund hell"))
        it["reasons"] = reasons
        # Vergleich mit dem unbearbeiteten Bild (sichten: messen nach BXT)
        it["saved"] = ""
        raw = it.get("raw_stats")
        if raw and not reasons:
            rel_ = raw.get("elong")
            if rel_ is not None and not (isinstance(rel_, float) and math.isnan(rel_)) and rel_ > el_limit \
                    and not math.isnan(el) and el <= el_limit:
                it["saved"] = _("durch BXT gerettet (vorher {0:.2f})").format(rel_).replace(".", ",")


class NumItem(QTableWidgetItem):
    """Tabellenzelle, die numerisch sortiert (leere Werte immer ans Ende)."""

    def __init__(self, value: float, fmt: str):
        super().__init__("" if math.isnan(value) else fmt.format(value))
        self.value = value
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        a, b = self.value, getattr(other, "value", float("nan"))
        if math.isnan(a):
            return False
        if math.isnan(b):
            return True
        return a < b


# =================================================================================
# Bildanzeige mit planbarem Zoom
# =================================================================================
class ImageView(QGraphicsView):
    zoomChanged = Signal(str)
    ZOOM_STEP = 1.5

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.FastTransformation)
        self.scene().addItem(self.item)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setBackgroundBrush(QColor(12, 12, 14))
        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.StrongFocus)
        self.viewport().grabGesture(Qt.PinchGesture)
        self.fit_mode = True

    # --- Inhalt ---
    def set_pixmap(self, pm: QPixmap):
        size_changed = self.item.pixmap().size() != pm.size()
        self.item.setPixmap(pm)
        self.scene().setSceneRect(self.item.boundingRect())
        if self.fit_mode or size_changed:
            self.fit()

    # --- Zoomstufen ---
    def scale_factor(self) -> float:
        return self.transform().m11()

    def _emit(self):
        self.zoomChanged.emit(f"{self.scale_factor() * 100:.0f} %")

    def fit(self):
        self.fit_mode = True
        if not self.item.pixmap().isNull():
            self.fitInView(self.item, Qt.KeepAspectRatio)
        self._emit()

    def set_zoom(self, factor: float, anchor_view_pt=None):
        factor = max(0.05, min(16.0, factor))
        if anchor_view_pt is None:
            anchor_view_pt = self.viewport().rect().center()
        scene_pt = self.mapToScene(anchor_view_pt)
        self.fit_mode = False
        self.resetTransform()
        self.scale(factor, factor)
        # Punkt unter dem Anker an derselben Stelle halten
        new_pt = self.mapFromScene(scene_pt)
        delta = new_pt - anchor_view_pt
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + delta.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + delta.y())
        self.item.setTransformationMode(Qt.FastTransformation if factor >= 1 else Qt.SmoothTransformation)
        self._emit()

    def zoom_in(self):
        self.set_zoom(self.scale_factor() * self.ZOOM_STEP)

    def zoom_out(self):
        self.set_zoom(self.scale_factor() / self.ZOOM_STEP)

    def pan(self, dx: float, dy: float):
        vp = self.viewport().rect()
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + int(dx * vp.width()))
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + int(dy * vp.height()))

    # --- Maus und Trackpad ---
    def wheelEvent(self, e):
        # Cmd (Mac) bzw. Strg + Scrollen = zoomen, sonst verschieben (Trackpad mit zwei Fingern)
        if e.modifiers() & (Qt.ControlModifier | Qt.MetaModifier):
            dy = e.angleDelta().y() or e.pixelDelta().y()
            self.set_zoom(self.scale_factor() * (1.0015 ** dy), e.position().toPoint())
            e.accept()
        else:
            super().wheelEvent(e)

    def viewportEvent(self, e):
        if e.type() == QEvent.NativeGesture and e.gestureType() == Qt.ZoomNativeGesture:
            self.set_zoom(self.scale_factor() * (1.0 + e.value()), e.position().toPoint())
            return True
        return super().viewportEvent(e)

    def mouseDoubleClickEvent(self, e):
        if self.fit_mode:
            self.set_zoom(1.0, e.position().toPoint())
        else:
            self.fit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fit_mode:
            self.fit()


# =================================================================================
# Verlaufsdiagramm
# =================================================================================
class MetricChart(QWidget):
    clicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(130)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(150)
        self.points: list[tuple[str, float, bool]] = []   # (Pfad, Wert, aussortiert) chronologisch
        self.title = ""
        self.current = ""
        self.threshold: float | None = None
        self._screen: list[tuple[QPointF, str]] = []

    def set_data(self, points, title: str, current: str, threshold):
        self.points, self.title, self.current, self.threshold = points, title, current, threshold
        self.update()

    def paintEvent(self, _x):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(22, 23, 26))
        left, right, top, bottom = 58, 12, 22, 18
        w, h = self.width() - left - right, self.height() - top - bottom
        p.setPen(QColor(150, 156, 166))
        f = QFont(self.font())
        if f.pointSizeF() > 0:
            f.setPointSizeF(f.pointSizeF() * 0.9)
        else:
            f.setPixelSize(max(9, int(f.pixelSize() * 0.9)))
        p.setFont(f)
        p.drawText(left, 15, self.title + _("  (chronologisch, Klick wählt Bild)"))
        vals = [v for _x, v, _x in self.points if not math.isnan(v)]
        self._screen = []
        if not vals:
            p.drawText(left, top + h // 2, _("Noch keine Messwerte …"))
            return
        lo, hi = min(vals), max(vals)
        if self.threshold is not None:
            lo, hi = min(lo, self.threshold), max(hi, self.threshold)
        pad = (hi - lo) * 0.1 or (abs(hi) * 0.1 or 1.0)
        lo, hi = lo - pad, hi + pad
        n = len(self.points)

        def X(i):
            return left + (w * (i + 0.5) / n)

        def Y(v):
            return top + h - (v - lo) / (hi - lo) * h

        p.setPen(QPen(QColor(60, 63, 70), 1))
        p.drawRect(QRectF(left, top, w, h))
        p.setPen(QColor(130, 136, 146))
        p.drawText(QRectF(0, top - 7, left - 6, 14), Qt.AlignRight | Qt.AlignVCenter, f"{hi:.3g}")
        p.drawText(QRectF(0, top + h - 7, left - 6, 14), Qt.AlignRight | Qt.AlignVCenter, f"{lo:.3g}")
        if self.threshold is not None:
            pen = QPen(QColor(240, 170, 60), 1, Qt.DashLine)
            p.setPen(pen)
            y = Y(self.threshold)
            p.drawLine(QPointF(left, y), QPointF(left + w, y))
        # Linie durch behaltene Bilder
        p.setPen(QPen(QColor(70, 110, 170), 1))
        prev = None
        for i, (_x, v, rej) in enumerate(self.points):
            if math.isnan(v) or rej:
                continue
            pt = QPointF(X(i), Y(v))
            if prev is not None:
                p.drawLine(prev, pt)
            prev = pt
        r = 3.0 if n < 150 else 2.0
        for i, (path, v, rej) in enumerate(self.points):
            if math.isnan(v):
                continue
            pt = QPointF(X(i), Y(v))
            self._screen.append((pt, path))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(235, 90, 80) if rej else QColor(110, 160, 235))
            p.drawEllipse(pt, r, r)
            if path == self.current:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(255, 255, 255), 1.5))
                p.drawEllipse(pt, r + 3, r + 3)

    def mousePressEvent(self, e):
        if not self._screen:
            return
        pos = e.position()
        best = min(self._screen, key=lambda t: abs(t[0].x() - pos.x()) * 3 + abs(t[0].y() - pos.y()))
        self.clicked.emit(best[1])


# =================================================================================
# Hintergrund: Laden und Messen
# =================================================================================
class _Signals(QObject):
    loaded = Signal(str, object)          # Pfad, LoadedImage oder Exception
    measured = Signal(str, object)        # Pfad, dict oder Exception


class _LoadTask(QRunnable):
    def __init__(self, path, signals):
        super().__init__()
        self.path, self.signals = path, signals

    def run(self):
        try:
            img = imaging.load_image(self.path)
        except Exception as e:
            img = e
        self.signals.loaded.emit(self.path, img)


class _MeasureTask(QRunnable):
    def __init__(self, path, signals, generation, owner):
        super().__init__()
        self.path, self.signals, self.generation, self.owner = path, signals, generation, owner

    def run(self):
        if self.owner.generation != self.generation:
            return                                  # Ordner wurde inzwischen gewechselt
        try:
            img = imaging.load_image(self.path)
            st = imaging.measure_stars(img)
            st["date"] = str(img.header.get("DATE-OBS", ""))
        except Exception as e:
            st = e
        if self.owner.generation == self.generation:
            self.signals.measured.emit(self.path, st)


class StatsCache:
    def __init__(self):
        base = QStandardPaths.writableLocation(QStandardPaths.CacheLocation) or os.path.expanduser("~/.cache/AstroWorkflow")
        os.makedirs(base, exist_ok=True)
        self.file = os.path.join(base, "sternmessung.json")
        try:
            with open(self.file, encoding="utf-8") as fh:
                self.data = json.load(fh)
        except Exception:
            self.data = {}
        self.dirty = False

    @staticmethod
    def key(path):
        try:
            st = os.stat(path)
            return f"{os.path.basename(path)}|{st.st_size}|{int(st.st_mtime)}"
        except OSError:
            return None

    def get(self, path):
        k = self.key(path)
        st = self.data.get(k) if k else None
        return st if st and st.get("v") == imaging.STATS_VERSION else None

    def put(self, path, stats):
        k = self.key(path)
        if k:
            self.data[k] = {kk: (None if isinstance(v, float) and math.isnan(v) else v) for kk, v in stats.items()}
            self.dirty = True

    def save(self):
        if not self.dirty:
            return
        if len(self.data) > 50000:
            self.data = dict(list(self.data.items())[-30000:])
        try:
            tmp = self.file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh)
            os.replace(tmp, self.file)
            self.dirty = False
        except OSError:
            pass


# =================================================================================
# Der Blink-Tab
# =================================================================================
class BlinkTab(QWidget):
    CACHE_BYTES = 900 * 1024 * 1024
    COLS = [_("Nr"), _("Datei"), _(METRICS[0][1]), _("Grund")] + [_(m[1]) for m in METRICS[1:]]

    def __init__(self, main):
        super().__init__()
        from widgets import PathRow, hint
        self.main = main
        self.items: list[dict] = []                # {path, name, idx, stats, rejected}
        self.by_path: dict[str, dict] = {}
        self.active = "keep"                       # welche Liste gerade bedient wird
        self.current = ""
        self.undo_stack: list[list[tuple[str, bool]]] = []
        self.cache: "OrderedDict[str, imaging.LoadedImage]" = OrderedDict()
        self.pending: set[str] = set()
        self.linked_params = None
        self.generation = 0
        self.measure_total = 0
        self.measure_done = 0
        self.stats_cache = StatsCache()
        self.view_pool = QThreadPool(self)
        self.view_pool.setMaxThreadCount(2)
        self.measure_pool = QThreadPool(self)
        self.measure_pool.setMaxThreadCount(max(1, min(4, (os.cpu_count() or 2) - 1)))
        self.signals = _Signals()
        self.signals.loaded.connect(self.on_loaded)
        self.signals.measured.connect(self.on_measured)
        self.transfer_thread = None
        self.transfer_worker = None
        self.setFocusPolicy(Qt.StrongFocus)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Horizontal)
        outer.addWidget(split)

        # ---------------- links: Listen ----------------
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.folder_row = PathRow(_("Ordner mit Bildern"))
        self.folder_row.finder.setVisible(False)
        self.folder_row.changed.connect(self.load_folder)
        lv.addWidget(self.folder_row)
        self.measure_label = QLabel("")
        self.measure_label.setObjectName("hint")
        lv.addWidget(self.measure_label)

        lists = QSplitter(Qt.Vertical)
        self.keep_box = QGroupBox(_("Behalten"))
        kb = QVBoxLayout(self.keep_box)
        self.keep_table = self.make_table()
        kb.addWidget(self.keep_table)
        kr = QHBoxLayout()
        kh = QLabel(_("⇧ / ⌘ für mehrere"))
        kh.setObjectName("hint")
        kr.addWidget(kh, 1)
        self.to_rej_btn = QPushButton(_("↓ aussortieren  (X)"))
        self.to_rej_btn.setToolTip(_("Markierte Bilder in »aussortiert« verschieben"))
        self.to_rej_btn.clicked.connect(lambda: self.move_selected("keep"))
        kr.addWidget(self.to_rej_btn)
        kb.addLayout(kr)
        self.rej_box = QGroupBox(_("Aussortiert"))
        rb = QVBoxLayout(self.rej_box)
        self.rej_table = self.make_table()
        rb.addWidget(self.rej_table)
        rr = QHBoxLayout()
        rr.addStretch(1)
        self.all_back_btn = QPushButton(_("alle zurückholen"))
        self.all_back_btn.clicked.connect(self.restore_all)
        rr.addWidget(self.all_back_btn)
        self.to_keep_btn = QPushButton(_("↑ zurückholen  (X)"))
        self.to_keep_btn.setToolTip(_("Markierte Bilder wieder zu »behalten«"))
        self.to_keep_btn.clicked.connect(lambda: self.move_selected("rej"))
        rr.addWidget(self.to_keep_btn)
        rb.addLayout(rr)
        lists.addWidget(self.keep_box)
        lists.addWidget(self.rej_box)
        lists.setSizes([480, 200])
        lv.addWidget(lists, 1)

        thr_box = QGroupBox(_("Automatisch aussortieren"))
        tg = QVBoxLayout(thr_box)
        r0 = QHBoxLayout()
        self.ko_btn = QPushButton(_("Auffällige aussortieren"))
        self.ko_btn.setToolTip(REASON_HELP)
        self.ko_btn.clicked.connect(self.apply_ko)
        self.ko_count = QLabel("")
        self.ko_count.setObjectName("hint")
        r0.addWidget(self.ko_btn)
        r0.addWidget(self.ko_count, 1)
        tg.addLayout(r0)
        rq = QHBoxLayout()
        rq.addWidget(QLabel(_("Schlechteste")))
        self.pct_spin = QDoubleSpinBox()
        self.pct_spin.setRange(1, 90)
        self.pct_spin.setDecimals(0)
        self.pct_spin.setSuffix(" %")
        self.pct_spin.setValue(main.settings.value("viewer/pct", 15, float))
        self.pct_spin.valueChanged.connect(self.pct_changed)
        rq.addWidget(self.pct_spin)
        ql = QLabel(_("aller Bilder"))
        ql.setToolTip(_("Bezogen auf alle Bilder des Ordners – bereits aussortierte zählen mit"))
        rq.addWidget(ql)
        self.pct_btn = QPushButton(_("Aussortieren"))
        self.pct_btn.clicked.connect(self.apply_percent)
        rq.addWidget(self.pct_btn)
        self.pct_count = QLabel("")
        self.pct_count.setObjectName("hint")
        rq.addWidget(self.pct_count, 1)
        tg.addLayout(rq)
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color: #3a3d44;")
        tg.addWidget(line)
        r1 = QHBoxLayout()
        self.metric_combo = QComboBox()
        for key, title, _x, _x in METRICS:
            self.metric_combo.addItem(title, key)
        self.metric_combo.currentIndexChanged.connect(self.metric_changed)
        self.cmp_label = QLabel(">")
        self.thr_spin = QDoubleSpinBox()
        self.thr_spin.setDecimals(3)
        self.thr_spin.setRange(-1e9, 1e9)
        self.thr_spin.valueChanged.connect(self.threshold_changed)
        r1.addWidget(self.metric_combo, 1)
        r1.addWidget(self.cmp_label)
        r1.addWidget(self.thr_spin, 1)
        tg.addLayout(r1)
        r2 = QHBoxLayout()
        sug = QPushButton(_("Vorschlag"))
        sug.setToolTip(_("Median ± 2 × Streuung der behaltenen Bilder"))
        sug.clicked.connect(self.suggest_threshold)
        self.thr_apply = QPushButton(_("Aussortieren"))
        self.thr_apply.clicked.connect(self.apply_threshold)
        self.thr_count = QLabel("")
        self.thr_count.setObjectName("hint")
        r2.addWidget(sug)
        r2.addWidget(self.thr_apply)
        r2.addWidget(self.thr_count, 1)
        tg.addLayout(r2)
        lv.addWidget(thr_box)
        left.setMinimumWidth(330)
        split.addWidget(left)

        # ---------------- Mitte: Bild ----------------
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 0, 0, 0)
        tb = QHBoxLayout()
        self.prev_btn = QPushButton("◀")
        self.play_btn = QPushButton(_("▶ Abspielen"))
        self.next_btn = QPushButton("▶")
        self.prev_btn.clicked.connect(lambda: self.step(-1))
        self.next_btn.clicked.connect(lambda: self.step(1))
        self.play_btn.clicked.connect(self.toggle_play)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.1, 5.0)
        self.speed.setSingleStep(0.1)
        self.speed.setSuffix(" s")
        self.speed.setValue(main.settings.value("viewer/speed", 0.5, float))
        self.speed.valueChanged.connect(self.speed_changed)
        self.reject_btn = QPushButton(_("✕ Aussortieren"))
        self.reject_btn.clicked.connect(self.toggle_reject)
        self.undo_btn = QPushButton("↶")
        self.undo_btn.setToolTip(_("Rückgängig (Z)"))
        self.undo_btn.clicked.connect(self.undo)
        self.linked = QCheckBox(_("Gleiche Helligkeit"))
        self.linked.setToolTip(_("Alle Bilder mit derselben Streckung zeigen – Wolken und Dämmerung fallen sofort auf"))
        self.linked.setChecked(main.settings.value("viewer/linked", True, bool))
        self.linked.toggled.connect(self.linked_toggled)
        self.view = ImageView()
        zm_out = QPushButton("−")
        zm_in = QPushButton("+")
        zm_fit = QPushButton(_("Einpassen"))
        zm_out.clicked.connect(self.view.zoom_out)
        zm_in.clicked.connect(self.view.zoom_in)
        zm_fit.clicked.connect(self.view.fit)
        self.zoom_label = QLabel(_("Einpassen"))
        self.zoom_label.setMinimumWidth(52)
        self.zoom_label.setAlignment(Qt.AlignCenter)
        self.view.zoomChanged.connect(self.zoom_label.setText)
        for wdg in (self.prev_btn, self.play_btn, self.next_btn, self.speed):
            tb.addWidget(wdg)
        tb.addStretch(1)
        for wdg in (self.reject_btn, self.undo_btn):
            tb.addWidget(wdg)
        mv.addLayout(tb)
        mv.addWidget(self.view, 1)
        bot = QHBoxLayout()
        self.caption = QLabel("")
        self.caption.setObjectName("caption")
        self.caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bot.addWidget(self.caption, 1)
        for wdg in (self.linked, zm_out, self.zoom_label, zm_in, zm_fit):
            bot.addWidget(wdg)
        mv.addLayout(bot)
        self.chart = MetricChart()
        self.chart.clicked.connect(self.select_path)
        mv.addWidget(self.chart)
        mid.setMinimumWidth(320)
        split.addWidget(mid)

        # ---------------- rechts: Infos und Abschluss ----------------
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        info_box = QGroupBox(_("Bildinformationen"))
        self.info_form = QFormLayout(info_box)
        rv.addWidget(info_box)

        fin = QGroupBox(_("Abschluss"))
        fv = QVBoxLayout(fin)
        fin_txt = QLabel(_("Aussortieren merkt Bilder nur vor – auch über mehrere Nächte, du kannst also Nacht für "
                         "Nacht durchgehen. Zum Schluss kommen alle vorgemerkten auf einmal in den Papierkorb."))
        fin_txt.setObjectName("hint")
        fin_txt.setWordWrap(True)
        fv.addWidget(fin_txt)
        # ältere Optionen (Zielordner) bleiben intern erhalten, sind in sichten aber ausgeblendet
        self.rej_row = PathRow(_("Unterordner _aussortiert"))
        self.rej_row.setVisible(False)
        self.keep_transfer = QCheckBox(_("Behaltene übernehmen nach:"))
        self.keep_transfer.setChecked(False)
        self.keep_transfer.setVisible(False)
        self.keep_dst = QComboBox()
        self.keep_dst.setVisible(False)
        self.fin_sum = QLabel("")
        self.fin_sum.setWordWrap(True)
        self.fin_sum.setTextFormat(Qt.RichText)
        fv.addWidget(self.fin_sum)
        self.fin_btn = QPushButton(_("vorgemerkte in den papierkorb"))
        self.fin_btn.clicked.connect(self.finish)
        fv.addWidget(self.fin_btn)
        self.fin_status = QLabel("")
        self.fin_status.setObjectName("hint")
        self.fin_status.setWordWrap(True)
        fv.addWidget(self.fin_status)
        self.stack_btn = QPushButton(_("weiter: stacken →"))
        self.stack_btn.clicked.connect(self.go_stack)
        fv.addWidget(self.stack_btn)
        self.project_folders: list[tuple[str, str]] = []     # (bezeichnung, ordner) aller nächte des projekts
        rv.addWidget(fin)

        keys = QGroupBox(_("Tastatur"))
        kv = QVBoxLayout(keys)
        kv.addWidget(hint(_("↑↓ ←→  Bild zurück / vor\n"
                          "X  aussortieren / zurückholen\n"
                          "Z  rückgängig     Tab  Liste wechseln\n"
                          "Leertaste  abspielen / anhalten\n"
                          "+ −  zoomen     0  einpassen\n"
                          "1  100 %     2  200 %     3  300 %\n"
                          "Umschalt+Pfeile  Ausschnitt verschieben\n"
                          "Trackpad: 2 Finger = verschieben,\nspreizen oder Cmd+Scrollen = zoomen\n"
                          "Doppelklick: 100 % ↔ einpassen")))
        rv.addWidget(keys)
        rv.addStretch(1)
        right.setMinimumWidth(250)
        split.addWidget(right)
        split.setChildrenCollapsible(False)
        split.setSizes([480, 780, 260])
        self.split = split
        st = main.settings.value("viewer/split")
        if st is not None:
            split.restoreState(st)
        split.setStretchFactor(1, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.step(1, wrap=True))
        self.save_timer = QTimer(self)
        self.save_timer.setInterval(5000)
        self.save_timer.timeout.connect(self.stats_cache.save)
        self.save_timer.start()

        for wdg in (self.keep_table, self.rej_table, self.view, self.view.viewport(), self.chart):
            wdg.installEventFilter(self)

        self.metric_combo.blockSignals(True)
        self.metric_combo.setCurrentIndex(main.settings.value("viewer/metric", 0, int))
        self.metric_combo.blockSignals(False)
        self.metric_changed()
        self.load_recent_destinations()

    # ------------------------------------------------------------------ Tabellen
    def make_table(self) -> QTableWidget:
        t = QTableWidget(0, len(self.COLS))
        t.setHorizontalHeaderLabels(self.COLS)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)     # ⇧/⌘ für mehrere
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(20)
        t.setSortingEnabled(True)
        t.setTabKeyNavigation(False)
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Interactive)
        hh.resizeSection(1, 125)
        hh.setMinimumSectionSize(34)
        t.setTextElideMode(Qt.ElideMiddle)
        t.setWordWrap(False)
        t.sortItems(0, Qt.AscendingOrder)
        t.currentCellChanged.connect(lambda r, c, pr, pc, tt=t: self.on_table_row(tt, r))
        return t

    def table_for(self, which: str) -> QTableWidget:
        return self.keep_table if which == "keep" else self.rej_table

    def fill_row(self, t: QTableWidget, row: int, it: dict):
        nr = NumItem(float(it["idx"] + 1), "{:.0f}")
        nr.setData(Qt.UserRole, it["path"])
        t.setItem(row, 0, nr)
        name = QTableWidgetItem(it["name"])
        name.setToolTip(it["path"])
        t.setItem(row, 1, name)
        self.fill_values(t, row, it)

    def fill_values(self, t: QTableWidget, row: int, it: dict):
        cols = [2] + list(range(4, 4 + len(METRICS) - 1))
        for c, (key, _x, fmt, _x) in zip(cols, METRICS):
            t.setItem(row, c, NumItem(ival(it, key), fmt))
        reasons = it.get("reasons") or []
        g = QTableWidgetItem(", ".join(reasons) or it.get("saved", ""))
        if reasons:
            g.setForeground(QColor(240, 150, 110))
            g.setToolTip(REASON_HELP)
        elif it.get("saved"):
            g.setForeground(QColor(124, 196, 154))
            g.setToolTip(_("Das unbearbeitete Bild war auffällig (verformte Sterne), nach BXT ist es in Ordnung."))
        t.setItem(row, 3, g)

    def rebuild_tables(self):
        self.save_marks()
        self.update_finish()
        for which in ("keep", "rej"):
            t = self.table_for(which)
            col = t.horizontalHeader().sortIndicatorSection()
            order = t.horizontalHeader().sortIndicatorOrder()
            rows = [it for it in self.items if it["rejected"] == (which == "rej")]
            t.blockSignals(True)
            t.setSortingEnabled(False)
            t.clearContents()
            t.setRowCount(len(rows))
            for r, it in enumerate(rows):
                self.fill_row(t, r, it)
            t.setSortingEnabled(True)
            t.sortItems(col, order)
            t.blockSignals(False)
        nk = sum(1 for it in self.items if not it["rejected"])
        self.keep_box.setTitle(_("Behalten ({0})").format(nk))
        self.rej_box.setTitle(_("Aussortiert ({0})").format(len(self.items) - nk))
        self.update_threshold_count()
        self.update_chart()

    def row_of(self, t: QTableWidget, path: str) -> int:
        for r in range(t.rowCount()):
            item = t.item(r, 0)
            if item is not None and item.data(Qt.UserRole) == path:
                return r
        return -1

    def paths_in(self, t: QTableWidget) -> list[str]:
        return [t.item(r, 0).data(Qt.UserRole) for r in range(t.rowCount()) if t.item(r, 0)]

    def select_in(self, which: str, row: int):
        t = self.table_for(which)
        other = self.table_for("rej" if which == "keep" else "keep")
        self.active = which
        other.blockSignals(True)
        other.clearSelection()
        other.setCurrentCell(-1, -1)
        other.blockSignals(False)
        if t.rowCount() == 0:
            self.current = ""
            self.show_current()
            return
        row = max(0, min(row, t.rowCount() - 1))
        t.setCurrentCell(row, 1)
        t.scrollToItem(t.item(row, 1))
        self.on_table_row(t, row)

    def on_table_row(self, t: QTableWidget, row: int):
        if row < 0 or t.item(row, 0) is None:
            return
        self.active = "keep" if t is self.keep_table else "rej"
        path = t.item(row, 0).data(Qt.UserRole)
        if path != self.current:
            self.current = path
            self.show_current()
        self.reject_btn.setText(_("↩ Zurückholen") if self.active == "rej" else _("✕ Aussortieren"))

    def select_path(self, path: str):
        it = self.by_path.get(path)
        if not it:
            return
        which = "rej" if it["rejected"] else "keep"
        r = self.row_of(self.table_for(which), path)
        if r >= 0:
            self.select_in(which, r)

    # ------------------------------------------------------------------ Ordner
    def load_folder(self, folder: str):
        self.stop_play()
        self.generation += 1
        self.measure_pool.clear()
        import nas
        state = nas.probe(folder, timeout=2.0) if folder else nas.MISSING
        files = imaging.list_images(folder) if state == nas.OK else []
        if folder and state != nas.OK:
            self.main.log(_("Ordner {0}: {1}").format(nas.text(state), folder))
        self.items = [{"path": p, "name": os.path.basename(p), "idx": i, "stats": None, "rejected": False}
                      for i, p in enumerate(files)]
        # BXT-Ordner: Messwerte der unbearbeiteten Bilder zum Vergleich (aus »grob aussortieren«)
        raw_dir = self.raw_dir_for(folder)
        if raw_dir:
            for it in self.items:
                stem = os.path.splitext(it["name"])[0]
                for cand in [os.path.join(raw_dir, stem + e) for e in (".fit", ".fits", ".fts")]:
                    st = self.stats_cache.get(cand)
                    if st:
                        it["raw_stats"] = st
                        break
        marks = self.read_marks(folder) if folder else {}
        for it in self.items:
            if it["name"] in marks:
                it["rejected"] = True
        self.by_path = {it["path"]: it for it in self.items}
        self.loaded_folder = folder
        self.cache.clear()
        self.linked_params = None
        self.undo_stack.clear()
        self.current = ""
        self.main.settings.setValue("viewer/folder", folder)
        if folder:
            self.rej_row.set_path(os.path.join(folder, REJECT_FOLDER), emit=False)
        # Messwerte aus dem Zwischenspeicher, Rest im Hintergrund messen
        todo = []
        for it in self.items:
            st = self.stats_cache.get(it["path"])
            if st:
                it["stats"] = {k: (float("nan") if v is None else v) for k, v in st.items()}
            else:
                todo.append(it["path"])
        self.measure_total = len(todo)
        self.measure_done = 0
        for p in todo:
            self.measure_pool.start(_MeasureTask(p, self.signals, self.generation, self))
        self.update_measure_label()
        evaluate(self.items)
        self.rebuild_tables()
        if self.measure_total == 0:
            self.suggest_threshold()
        if self.items:
            self.select_in("keep", 0)
            self.keep_table.setFocus()
        else:
            self.view.set_pixmap(QPixmap())
            self.caption.setText(_("Keine Bilder im Ordner.") if folder else "")
            self.clear_info()

    @staticmethod
    def raw_dir_for(folder: str) -> str:
        f = (folder or "").rstrip("/")
        if f.upper().endswith("_BXT") and os.path.isdir(f[:-4]):
            return f[:-4]
        return ""

    def refresh_evaluation(self):
        evaluate(self.items)
        cur, active = self.current, self.active
        self.rebuild_tables()
        if cur:
            t = self.table_for(active)
            r = self.row_of(t, cur)
            if r >= 0:
                t.blockSignals(True)
                t.setCurrentCell(r, 1)
                t.blockSignals(False)
        if cur in self.cache:
            self.fill_info(self.cache[cur])

    def update_measure_label(self):
        if self.measure_total and self.measure_done < self.measure_total:
            self.measure_label.setText(_("Messe Sterne … {0} von {1}").format(self.measure_done, self.measure_total))
        else:
            n = len(self.items)
            self.measure_label.setText(_("{0} Bilder – Spaltenkopf anklicken zum Sortieren").format(n) if n else "")

    def on_measured(self, path: str, st):
        it = self.by_path.get(path)
        if it is None:
            return
        self.measure_done += 1
        if isinstance(st, Exception):
            self.main.log(_("Messung fehlgeschlagen: {0} – {1}").format(os.path.basename(path), st))
        else:
            it["stats"] = st
            self.stats_cache.put(path, st)
            which = "rej" if it["rejected"] else "keep"
            t = self.table_for(which)
            r = self.row_of(t, path)
            if r >= 0:
                t.blockSignals(True)
                sorting = t.isSortingEnabled()
                t.setSortingEnabled(False)
                self.fill_values(t, r, it)
                t.setSortingEnabled(sorting)
                t.blockSignals(False)
            if path == self.current and path in self.cache:
                self.fill_info(self.cache[path])
        self.update_measure_label()
        if self.measure_done >= self.measure_total:
            self.stats_cache.save()
            self.refresh_evaluation()
            self.suggest_threshold()
        self.update_threshold_count()
        self.update_chart()

    # ------------------------------------------------------------------ Anzeige
    def show_current(self):
        path = self.current
        if not path:
            self.view.set_pixmap(QPixmap())
            self.caption.setText("")
            self.clear_info()
            self.update_chart()
            return
        if path in self.cache:
            self.cache.move_to_end(path)
            self.display(self.cache[path])
        else:
            self.caption.setText(_("Lade {0} …").format(os.path.basename(path)))
            self.request(path)
        seq = self.paths_in(self.table_for(self.active))
        if path in seq:
            i = seq.index(path)
            for k in (1, 2, -1):
                if 0 <= i + k < len(seq):
                    self.request(seq[i + k])
        self.update_chart()

    def request(self, path: str):
        if path in self.cache or path in self.pending:
            return
        self.pending.add(path)
        self.view_pool.start(_LoadTask(path, self.signals))

    def on_loaded(self, path: str, img):
        self.pending.discard(path)
        if path not in self.by_path:
            return
        if isinstance(img, Exception):
            if path == self.current:
                self.caption.setText(_("{0} konnte nicht gelesen werden: {1}").format(os.path.basename(path), img))
            self.main.log(_("Bild nicht lesbar: {0} – {1}").format(path, img))
            return
        self.cache[path] = img
        total = sum(c.mono.nbytes for c in self.cache.values())
        while total > self.CACHE_BYTES and len(self.cache) > 3:
            _x, old = self.cache.popitem(last=False)
            total -= old.mono.nbytes
        if path == self.current:
            self.display(img)

    def display(self, img: imaging.LoadedImage):
        if self.linked.isChecked():
            if self.linked_params is None:
                self.linked_params = imaging.stf_params(img.median, img.mad)
            c0, m = self.linked_params
        else:
            c0, m = imaging.stf_params(img.median, img.mad)
        data = imaging.stretch_to_uint8(img.mono, c0, m)
        h, w = data.shape
        qimg = QImage(data.data, w, h, w, QImage.Format_Grayscale8).copy()
        self.view.set_pixmap(QPixmap.fromImage(qimg))
        it = self.by_path.get(img.path)
        t = self.table_for(self.active)
        pos = self.row_of(t, img.path)
        where = "Aussortiert" if it and it["rejected"] else "Behalten"
        tag = _("   ✕ AUSSORTIERT") if it and it["rejected"] else ""
        self.caption.setText(_("{0} {1} / {2}   ·   Nr. {3}   ·   {4}{5}").format(where, pos + 1, t.rowCount(), it['idx'] + 1 if it else '?', os.path.basename(img.path), tag))
        self.fill_info(img)

    def clear_info(self):
        while self.info_form.rowCount():
            self.info_form.removeRow(0)

    def fill_info(self, img: imaging.LoadedImage):
        self.clear_info()
        rows = imaging.header_summary(img)
        st = (self.by_path.get(img.path) or {}).get("stats")
        if st:
            def fmt(v, f):
                return "–" if v is None or (isinstance(v, float) and math.isnan(v)) else f.format(v)
            it = self.by_path.get(img.path) or {}
            extra = [(_("Qualität"), fmt(it.get("score"), "{:.0f}")),
                     (_("Auffällig"), ", ".join(it.get("reasons") or []) or it.get("saved") or "–"),
                     ("Sterne", fmt(st.get("stars"), "{:.0f}")),
                     (_("FWHM [px]"), fmt(st.get("fwhm"), "{:.2f}")),
                     (_("Exzentrizität"), fmt(st.get("ecc"), "{:.2f}")),
                     (_("Streckung Ø-Stern"), fmt(st.get("elong"), "{:.2f}")),
                     ("Zweitmaximum", fmt(st.get("double"), "{:.2f}")),
                     ("Signal", fmt(st.get("snr"), "{:.0f}"))]
            rows = rows[:1] + extra + rows[1:]
        for label, value in rows:
            v = QLabel(value)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.setWordWrap(True)
            self.info_form.addRow(_(label) + ":", v)

    def linked_toggled(self, on: bool):
        self.main.settings.setValue("viewer/linked", on)
        self.linked_params = None
        if self.current in self.cache:
            self.display(self.cache[self.current])

    # ------------------------------------------------------------------ Navigation
    def step(self, d: int, wrap: bool = False):
        t = self.table_for(self.active)
        n = t.rowCount()
        if n == 0:
            return
        r = self.row_of(t, self.current)
        r = (r + d) % n if wrap else max(0, min(n - 1, r + d))
        self.select_in(self.active, r)

    def switch_list(self):
        other = "rej" if self.active == "keep" else "keep"
        t = self.table_for(other)
        if t.rowCount():
            self.select_in(other, max(0, t.currentRow()))
            t.setFocus()

    def speed_changed(self, v: float):
        self.main.settings.setValue("viewer/speed", v)
        if self.timer.isActive():
            self.timer.setInterval(int(v * 1000))

    def toggle_play(self):
        if self.timer.isActive():
            self.stop_play()
        elif self.table_for(self.active).rowCount() > 1:
            self.timer.start(int(self.speed.value() * 1000))
            self.play_btn.setText(_("❚❚ Anhalten"))

    def stop_play(self):
        self.timer.stop()
        self.play_btn.setText(_("▶ Abspielen"))

    # ------------------------------------------------------------------ Aussortieren
    def set_rejected(self, paths: list[str], value: bool, record: bool = True):
        changes = [(p, self.by_path[p]["rejected"]) for p in paths
                   if p in self.by_path and self.by_path[p]["rejected"] != value]
        if not changes:
            return
        if record:
            self.undo_stack.append(changes)
            del self.undo_stack[:-200]
        for p, _x in changes:
            self.by_path[p]["rejected"] = value
        self.rebuild_tables()

    def selected_paths(self, which: str) -> list[str]:
        t = self.table_for(which)
        rows = sorted({i.row() for i in t.selectedIndexes()})
        return [t.item(r, 0).data(Qt.UserRole) for r in rows if t.item(r, 0)]

    def move_selected(self, which: str):
        """Markierte Bilder der Liste »which« in die andere Liste verschieben."""
        paths = self.selected_paths(which) or ([self.current] if self.current and self.active == which else [])
        if not paths:
            return
        t = self.table_for(which)
        row = min(self.row_of(t, p) for p in paths)
        self.set_rejected(paths, which == "keep")
        if t.rowCount():
            self.select_in(which, min(row, t.rowCount() - 1))
        else:
            self.select_in("rej" if which == "keep" else "keep", 0)
        t.setFocus()

    def restore_all(self):
        self.set_rejected([it["path"] for it in self.items if it["rejected"]], False)
        self.select_in("keep", 0)

    def toggle_reject(self):
        if not self.current:
            return
        if len(self.selected_paths(self.active)) > 1:
            self.move_selected(self.active)
            return
        t = self.table_for(self.active)
        row = self.row_of(t, self.current)
        to_rej = self.active == "keep"
        self.set_rejected([self.current], to_rej)
        # in derselben Liste an derselben Position weitermachen = nächstes Bild
        if t.rowCount():
            self.select_in(self.active, row)
        else:
            self.select_in("rej" if self.active == "keep" else "keep", 0)
        t.setFocus()

    def undo(self):
        if not self.undo_stack:
            return
        changes = self.undo_stack.pop()
        for p, old in changes:
            if p in self.by_path:
                self.by_path[p]["rejected"] = old
        self.rebuild_tables()
        self.select_path(changes[0][0])

    # ------------------------------------------------------------------ Grenzwert & Diagramm
    def cur_metric(self):
        i = self.metric_combo.currentIndex()
        return METRICS[max(0, i)]

    def metric_changed(self, _x=None):
        key, title, fmt, worse = self.cur_metric()
        self.main.settings.setValue("viewer/metric", self.metric_combo.currentIndex())
        self.cmp_label.setText(">" if worse == ">" else "<")
        decimals = DECIMALS[key]
        self.thr_spin.blockSignals(True)
        self.thr_spin.setDecimals(decimals)
        self.thr_spin.setSingleStep(10 ** -decimals if decimals else 10)
        self.thr_spin.blockSignals(False)
        self.suggest_threshold()

    def kept_values(self, key):
        return [v for v in (ival(it, key) for it in self.items if not it["rejected"])
                if not math.isnan(v)]

    def suggest_threshold(self):
        key, _x, _x, worse = self.cur_metric()
        vals = sorted(self.kept_values(key))
        if not vals:
            return
        med = vals[len(vals) // 2]
        mad = sorted(abs(v - med) for v in vals)[len(vals) // 2] * 1.4826
        spread = max(mad, abs(med) * 0.03) or 1.0
        self.thr_spin.setValue(med + 2 * spread if worse == ">" else max(0.0, med - 2 * spread))

    def ko_hits(self) -> list[str]:
        return [it["path"] for it in self.items if not it["rejected"] and it.get("reasons")]

    def percent_hits(self) -> list[str]:
        scored = [it for it in self.items if it.get("score") is not None]
        if not scored:
            return []
        n = int(round(len(scored) * self.pct_spin.value() / 100.0))
        worst = sorted(scored, key=lambda it: it["score"])[:n]
        return [it["path"] for it in worst if not it["rejected"]]

    def pct_changed(self, v):
        self.main.settings.setValue("viewer/pct", v)
        self.update_threshold_count()

    def apply_ko(self):
        hits = self.ko_hits()
        if hits:
            self.set_rejected(hits, True)
            self.main.log(_("{0} auffällige Bilder aussortiert.").format(len(hits)))
            self.select_in(self.active, max(0, self.table_for(self.active).currentRow()))

    def apply_percent(self):
        hits = self.percent_hits()
        if hits:
            self.set_rejected(hits, True)
            self.main.log(_("{0} Bilder mit der niedrigsten Qualität aussortiert ({1:.0f} %).").format(len(hits), self.pct_spin.value()))
            self.select_in(self.active, max(0, self.table_for(self.active).currentRow()))

    def threshold_hits(self) -> list[str]:
        key, _x, _x, worse = self.cur_metric()
        thr = self.thr_spin.value()
        hits = []
        for it in self.items:
            if it["rejected"]:
                continue
            v = ival(it, key)
            if math.isnan(v):
                continue
            if (worse == ">" and v > thr) or (worse == "<" and v < thr):
                hits.append(it["path"])
        return hits

    def threshold_changed(self, _x=None):
        self.update_threshold_count()
        self.update_chart()

    def update_threshold_count(self):
        if not hasattr(self, "ko_count"):
            return
        k = len(self.ko_hits())
        self.ko_count.setText(_("→ {0} Bilder").format(k))
        self.ko_btn.setEnabled(k > 0)
        p = len(self.percent_hits())
        self.pct_count.setText(f"→ {p}")
        self.pct_btn.setEnabled(p > 0)
        n = len(self.threshold_hits())
        self.thr_count.setText(_("→ {0} Bilder").format(n))
        self.thr_apply.setEnabled(n > 0)

    def apply_threshold(self):
        hits = self.threshold_hits()
        if hits:
            self.set_rejected(hits, True)
            self.main.log(_("{0} Bilder per Grenzwert aussortiert ({1} {2} {3:g}).").format(len(hits), self.cur_metric()[1], self.cmp_label.text(), self.thr_spin.value()))
            self.select_in(self.active, max(0, self.table_for(self.active).currentRow()))

    def update_chart(self):
        key, title, _x, _x = self.cur_metric()
        pts = [(it["path"], ival(it, key), it["rejected"]) for it in self.items]
        has = any(not math.isnan(v) for _x, v, _x in pts)
        self.chart.set_data(pts, title, self.current, self.thr_spin.value() if has else None)

    # ------------------------------------------------------------------ Tastatur
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.KeyPress and self.handle_key(ev):
            return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):
        if not self.handle_key(ev):
            super().keyPressEvent(ev)

    def handle_key(self, ev) -> bool:
        k, mod = ev.key(), ev.modifiers()
        shift = bool(mod & Qt.ShiftModifier)
        if shift and k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            dx = {Qt.Key_Left: -0.25, Qt.Key_Right: 0.25}.get(k, 0.0)
            dy = {Qt.Key_Up: -0.25, Qt.Key_Down: 0.25}.get(k, 0.0)
            self.view.pan(dx, dy)
            return True
        if mod & (Qt.ControlModifier | Qt.MetaModifier):
            if k == Qt.Key_Z:
                self.undo()
                return True
            return False
        actions = {
            Qt.Key_Up: lambda: self.step(-1), Qt.Key_Left: lambda: self.step(-1),
            Qt.Key_Down: lambda: self.step(1), Qt.Key_Right: lambda: self.step(1),
            Qt.Key_Space: self.toggle_play, Qt.Key_X: self.toggle_reject,
            Qt.Key_Delete: self.toggle_reject, Qt.Key_Backspace: self.toggle_reject,
            Qt.Key_Z: self.undo, Qt.Key_Tab: self.switch_list,
            Qt.Key_Plus: self.view.zoom_in, Qt.Key_Equal: self.view.zoom_in,
            Qt.Key_Minus: self.view.zoom_out, Qt.Key_0: self.view.fit, Qt.Key_F: self.view.fit,
            Qt.Key_1: lambda: self.view.set_zoom(1.0), Qt.Key_2: lambda: self.view.set_zoom(2.0),
            Qt.Key_3: lambda: self.view.set_zoom(3.0),
        }
        fn = actions.get(k)
        if fn is None:
            return False
        if k != Qt.Key_Space and self.timer.isActive() and k in (Qt.Key_X, Qt.Key_Delete, Qt.Key_Backspace):
            self.stop_play()
        fn()
        return True

    # ------------------------------------------------------------------ Abschluss
    def load_recent_destinations(self):
        recent = self.main.settings.value("transfer/recent", [], list) or []
        if isinstance(recent, str):
            recent = [recent]
        cur = self.main.settings.value("viewer/keep_dst", "", str) or (recent[0] if recent else "")
        self.keep_dst.blockSignals(True)
        self.keep_dst.clear()
        self.keep_dst.addItems(recent)
        self.keep_dst.setCurrentText(cur)
        self.keep_dst.blockSignals(False)

    def choose_keep_dst(self):
        start = self.keep_dst.currentText() if os.path.isdir(self.keep_dst.currentText()) else os.path.expanduser("~")
        p = QFileDialog.getExistingDirectory(self, _("Zielordner für behaltene Bilder"), start)
        if p:
            self.keep_dst.setCurrentText(p)
            self.keep_transfer.setChecked(True)

    # Vormerkungen je Ordner: .vorgemerkt.json im (Arbeitsvorrat-)Ordner, bis zum Papierkorb
    @staticmethod
    def read_marks(folder: str) -> dict:
        try:
            with open(os.path.join(folder, MARK_FILE), encoding="utf-8") as fh:
                data = json.load(fh)
            return {k: v for k, v in data.items() if os.path.isfile(os.path.join(folder, k))}
        except (OSError, ValueError, AttributeError):
            return {}

    def save_marks(self):
        folder = getattr(self, "loaded_folder", "")
        if not folder or not os.path.isdir(folder):
            return
        marks = {}
        for it in self.items:
            if it["rejected"]:
                st = it.get("stats") or {}
                marks[it["name"]] = {"score": round(it.get("score") or 0),
                                     "reason": ", ".join(it.get("reasons") or []) or _("manuell / schlechteste"),
                                     "fwhm": round(st.get("fwhm") or 0, 2) if st.get("fwhm") == st.get("fwhm") else 0}
        path = os.path.join(folder, MARK_FILE)
        try:
            if marks:
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(marks, fh, ensure_ascii=False, indent=1)
            elif os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def all_marks(self) -> list[tuple[str, str, dict]]:
        """(bezeichnung, ordner, vormerkungen) für alle Nächte des Projekts – sonst nur den offenen Ordner."""
        cur = getattr(self, "loaded_folder", "")
        folders = list(self.project_folders) or ([("", cur)] if cur else [])
        out = []
        for label, f in folders:
            if f == cur:
                m = {it["name"]: {} for it in self.items if it["rejected"]}
                m.update({k: v for k, v in self.read_marks(f).items() if k in m})
            else:
                m = self.read_marks(f)
            out.append((label, f, m))
        return out

    def update_finish(self):
        marks = self.all_marks()
        n = sum(len(m) for _x, _x, m in marks)
        if len(marks) > 1:
            rows = [_("{0}: <b>{1}</b> vorgemerkt").format(label, len(m)) if m else _("{0}: keins vorgemerkt").format(label)
                    for label, _x, m in marks]
            self.fin_sum.setText("<br>".join(rows))
        else:
            self.fin_sum.setText(_("<b>{0}</b> vorgemerkt").format(n) if n else _("keins vorgemerkt"))
        self.fin_btn.setText(_("{0} in den papierkorb").format(n) if n else _("in den papierkorb"))
        self.fin_btn.setEnabled(n > 0)
        # genau ein Hauptknopf: erst Papierkorb, dann weiter
        for b, primary in ((self.fin_btn, n > 0), (self.stack_btn, n == 0)):
            b.setObjectName("primary" if primary else "")
            b.style().unpolish(b)
            b.style().polish(b)

    def finish(self) -> bool:
        marks = [(l, f, m) for l, f, m in self.all_marks() if m]
        n = sum(len(m) for _x, _x, m in marks)
        if not n:
            return True
        where = " · ".join(f"{l} {len(m)}" for l, _x, m in marks if l)
        if not dialogs.ask(self, _("vorgemerkte in den papierkorb"),
                           _("{0} Bilder kommen in den Papierkorb").format(n) + (f" ({where})." if where else ".")
                           + _(" Alle anderen bleiben im Arbeitsvorrat."),
                           note=_("Die Originale liegen weiterhin unverändert in den Rohdaten auf dem NAS. "
                           "Welche Bilder aus welchem Grund aussortiert wurden, steht danach in »aussortiert.txt« "
                           "im jeweiligen Ordner."), ok=_("{0} in den papierkorb").format(n)):
            return False
        self.stop_play()
        self.save_marks()
        moved, failed = 0, 0
        for _l, folder, _m in marks:
            m = self.read_marks(folder)
            try:
                with open(os.path.join(folder, "aussortiert.txt"), "a", encoding="utf-8") as fh:
                    for name, info in m.items():
                        fh.write(f"{name}\tqualität {info.get('score', 0)}\t{info.get('reason', '')}\t"
                                 f"fwhm {info.get('fwhm', 0)}\n")
            except OSError:
                pass
            for name in m:
                try:
                    remove_file(os.path.join(folder, name), "trash")
                    moved += 1
                except Exception as e:
                    failed += 1
                    self.main.log(_("Nicht in den Papierkorb: {0} – {1}").format(name, e))
            try:
                os.remove(os.path.join(folder, MARK_FILE))
            except OSError:
                pass
        txt = _("{0} Bilder in den Papierkorb").format(moved) + (_(", {0} fehlgeschlagen").format(failed) if failed else "") + "."
        self.main.log(_("fein aussortiert: ") + txt)
        self.fin_status.setText(txt)
        cur = getattr(self, "loaded_folder", "")
        if cur:
            self.load_folder(cur)
        else:
            self.update_finish()
        return not failed

    def go_stack(self):
        n = sum(len(m) for _x, _x, m in self.all_marks())
        if n and not dialogs.ask(self, _("erst aufräumen?"),
                                 _("Es sind noch {0} Bilder vorgemerkt. Damit sie nicht mitgestackt werden, kommen sie vorher in den Papierkorb.").format(n), ok=_("{0} in den papierkorb und weiter").format(n)):
            return
        if n and not self.finish_quiet():
            return
        for _l, f in self.project_folders or [("", getattr(self, "loaded_folder", ""))]:
            if f and os.path.isfile(os.path.join(f, ".vorbereitet")):
                try:
                    open(os.path.join(f, ".gesichtet"), "w").close()
                except OSError:
                    pass
        self.main.set_phase(2)

    def finish_quiet(self) -> bool:
        ask = dialogs.ask
        dialogs.ask = lambda *a, **k: True                  # schon gefragt
        try:
            return self.finish()
        finally:
            dialogs.ask = ask

    @staticmethod
    def same_device(a: str, b: str) -> bool:
        try:
            probe = b
            while probe and not os.path.exists(probe):
                probe = os.path.dirname(probe)
            return os.stat(a).st_dev == os.stat(probe).st_dev
        except OSError:
            return False

    def on_transfer_done(self, r: dict):
        self.fin_btn.setEnabled(True)
        self.main.set_busy(False)
        moved = r["copied"] + r["moved"]
        txt = _("{0} behaltene Bilder übernommen").format(moved)
        if r["identical"]:
            txt += _(", {0} waren schon da").format(r['identical'])
        if r["conflicts"] or r["errors"]:
            txt += _(" – {0} Konflikte, {1} Fehler (siehe Protokoll)").format(r['conflicts'], r['errors'])
        prev = self.fin_status.text()
        self.fin_status.setText((prev + "\n" if prev else "") + txt + ".")
        self.main.log(txt)
        self.main.notify(_("Blink abgeschlossen"), txt)
        self.load_folder(self.folder_row.path())

    def shutdown(self):
        self.main.settings.setValue("viewer/split", self.split.saveState())
        self.generation += 1
        self.measure_pool.clear()
        self.stats_cache.save()
