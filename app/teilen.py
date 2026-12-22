# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase »teilen«: das fertige Bild in die Fotos-Mediathek, für die Webseite und für den Druck – mit Metadaten.

Metadaten (Titel, Beschreibung, Schlagwörter, Datum, Ort) werden aus FITS-Kopf, Stack und Rezept vorgeschlagen,
je Projekt in <projekt>/teilen.json gemerkt und als XMP in JPG/TIFF eingebettet.
Genaue Koordinaten nur für Fotos (privat) – Webseite und Druck bekommen nur einen Ortsnamen.
"""
from __future__ import annotations

import plat
from i18n import _, spaced

import json
import os
import re
import subprocess
import sys
import time
from xml.sax.saxutils import escape

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox,
                               QSplitter, QStackedWidget, QVBoxLayout, QWidget)

import dialogs
import imaging
from bearbeiten import OUTNAME, STRETCHED, read_fits, to_pixmap
from blink import ImageView
from sichten import find_projects
from widgets import StepList, reveal_in_finder

STEPS = [("pick", _("1 · bild wählen"), _("fertiges bild aus »bearbeiten«")),
         ("meta", _("2 · angaben"), _("titel, beschreibung, ort")),
         (("photos", _("3 · fotos"), _("in die mediathek – mit genauem ort")) if plat.has_photos() else
          ("photos", _("3 · privat"), _("jpg mit genauem ort – für dein fotoarchiv"))),
         ("web", _("4 · webseite"), _("jpg für deine webseite")),
         ("print", _("5 · druck"), _("tiff 16 bit, volle auflösung"))]


# ---------------------------------------------------------------------------- Hilfen
def pretty_object(name: str) -> str:
    """ic-1287 → IC 1287, m-31 → M 31, propus → Propus"""
    m = re.match(r"^([a-z]+)[-_ ]?(\d+[a-z]?)$", name.strip(), re.I)
    if m and m.group(1).lower() in ("m", "ngc", "ic", "sh", "sh2", "ldn", "lbn", "vdb", "abell", "arp", "b", "ced"):
        pre = {"sh2": "Sh2-", "vdb": "vdB ", "abell": "Abell ", "arp": "Arp ", "ced": "Ced "}.get(m.group(1).lower())
        return (pre + m.group(2)) if pre else f"{m.group(1).upper()} {m.group(2)}"
    return name.replace("-", " ").replace("_", " ").strip().title()


def fmt_hours(sec: float) -> str:
    m = int(round(sec / 60))
    return f"{m // 60}h{m % 60:02d}m" if m >= 60 else f"{m}m"


def fmt_hours_long(sec: float) -> str:
    m = int(round(sec / 60))
    return _("{0} h {1:02d} min").format(m // 60, m % 60) if m >= 60 else f"{m} min"


def near_home(lat, lon, settings) -> bool:
    """Liegt der Aufnahmeort im Umkreis um »koordinaten zu hause« aus den Einstellungen?"""
    import math
    try:
        hlat, hlon = (float(x) for x in settings.value("share/home_coords", "", str).replace(";", ",").split(",")[:2])
        la1, lo1, la2, lo2 = map(math.radians, (float(lat), float(lon), hlat, hlon))
    except (TypeError, ValueError):
        return False
    a = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a)) <= settings.value("share/home_radius", 30, int)


def build_xmp(meta: dict, with_gps: bool) -> bytes:
    def alt(tag, text):
        return (f"<{tag}><rdf:Alt><rdf:li xml:lang='x-default'>{escape(text)}</rdf:li></rdf:Alt></{tag}>"
                if text else "")
    kws = "".join(f"<rdf:li>{escape(k)}</rdf:li>" for k in meta.get("keywords", []) if k)
    parts = [alt("dc:title", meta.get("title", "")), alt("dc:description", meta.get("description", "")),
             alt("dc:rights", meta.get("copyright", ""))]
    if kws:
        parts.append(f"<dc:subject><rdf:Bag>{kws}</rdf:Bag></dc:subject>")
    if meta.get("author"):
        parts.append(f"<dc:creator><rdf:Seq><rdf:li>{escape(meta['author'])}</rdf:li></rdf:Seq></dc:creator>")
    attrs = []
    if meta.get("date"):
        attrs += [f"photoshop:DateCreated='{meta['date']}'", f"exif:DateTimeOriginal='{meta['date']}'",
                  f"xmp:CreateDate='{meta['date']}'"]
    if meta.get("place"):
        attrs.append(f"photoshop:City='{escape(meta['place'], {chr(39): '&apos;'})}'")
    if meta.get("camera"):
        attrs.append(f"tiff:Model='{escape(meta['camera'], {chr(39): '&apos;'})}'")
    if with_gps and meta.get("lat") is not None and meta.get("lon") is not None:
        lat, lon = float(meta["lat"]), float(meta["lon"])

        def dm(v, pos, neg):
            a = abs(v)
            return f"{int(a)},{(a - int(a)) * 60:.4f}{pos if v >= 0 else neg}"
        attrs += [f"exif:GPSLatitude='{dm(lat, 'N', 'S')}'", f"exif:GPSLongitude='{dm(lon, 'E', 'W')}'",
                  "exif:GPSVersionID='2.2.0.0'"]
    astro = meta.get("astro") or {}
    for k, val in astro.items():
        if val not in (None, ""):
            attrs.append(f"astro:{k}='{escape(str(val), {chr(39): '&apos;'})}'")
    xml = ("<?xpacket begin='\ufeff' id='W5M0MpCehiHzreSzNTczkc9d'?>"
           "<x:xmpmeta xmlns:x='adobe:ns:meta/'><rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'>"
           "<rdf:Description rdf:about='' xmlns:dc='http://purl.org/dc/elements/1.1/' "
           "xmlns:photoshop='http://ns.adobe.com/photoshop/1.0/' xmlns:exif='http://ns.adobe.com/exif/1.0/' "
           "xmlns:xmp='http://ns.adobe.com/xap/1.0/' xmlns:tiff='http://ns.adobe.com/tiff/1.0/' "
           "xmlns:astro='https://astro-workflow.app/ns/1.0/' "
           + " ".join(attrs) + ">" + "".join(parts) +
           "</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end='w'?>")
    return xml.encode("utf-8")


def jpeg_with_xmp(jpg: bytes, xmp: bytes) -> bytes:
    """XMP-Block (APP1) direkt hinter den JPEG-Anfang setzen."""
    head = b"http://ns.adobe.com/xap/1.0/\x00"
    seg = head + xmp
    if len(seg) + 2 > 65535:
        return jpg
    app1 = b"\xff\xe1" + (len(seg) + 2).to_bytes(2, "big") + seg
    return jpg[:2] + app1 + jpg[2:]


def load_rgb(path: str) -> np.ndarray:
    """(h, w, 3) float 0–1, oben = oben."""
    if path.lower().endswith((".fit", ".fits", ".fts")):
        d, _h = read_fits(path)
        d = np.moveaxis(d, 0, -1) if d.ndim == 3 else np.stack([d] * 3, axis=-1)
        return np.flipud(np.clip(d, 0, 1))
    if path.lower().endswith((".tif", ".tiff")):
        import tifffile
        a = np.asarray(tifffile.imread(path))
        a = a.astype(np.float32) / (65535.0 if a.dtype == np.uint16 else 255.0)
        return a[..., :3] if a.ndim == 3 else np.stack([a] * 3, axis=-1)
    img = QImage(path).convertToFormat(QImage.Format_RGB888)
    w, h = img.width(), img.height()
    a = np.frombuffer(img.constBits(), np.uint8, img.bytesPerLine() * h).reshape(h, img.bytesPerLine())
    return a[:, :w * 3].reshape(h, w, 3).astype(np.float32) / 255.0


def to_qimage(rgb: np.ndarray) -> QImage:
    a = np.ascontiguousarray((np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8))
    h, w, _x = a.shape
    return QImage(a.data, w, h, 3 * w, QImage.Format_RGB888).copy()


def save_jpeg(img: QImage, path: str, meta: dict, with_gps: bool, quality: int = 92):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    if not img.save(buf, "JPG", quality):
        raise OSError(_("JPG konnte nicht erzeugt werden"))
    data = jpeg_with_xmp(bytes(ba), build_xmp(meta, with_gps))
    with open(path, "wb") as fh:
        fh.write(data)


def ascii_text(t: str) -> str:
    """TIFF-Textfelder sind 7-bit – der volle Text steht im XMP."""
    import unicodedata
    for a, b in (("×", "x"), ("©", "(c)"), ("·", "-"), ("–", "-"), ("—", "-"), ("ä", "ae"), ("ö", "oe"),
                 ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss"), ("α", "a")):
        t = t.replace(a, b)
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()


def save_tiff16(rgb: np.ndarray, path: str, meta: dict):
    import tifffile
    xmp = build_xmp(meta, with_gps=False)
    extra = [(700, "B", len(xmp), xmp, True)]
    if meta.get("author"):
        extra.append((315, "s", 0, ascii_text(meta["author"]), True))
    if meta.get("copyright"):
        extra.append((33432, "s", 0, ascii_text(meta["copyright"]), True))
    tifffile.imwrite(path, (np.clip(rgb, 0, 1) * 65535 + 0.5).astype(np.uint16), photometric="rgb",
                     description=ascii_text(meta.get("description", "")), software=_("Astro Workflow"),
                     extratags=extra)


EQUIP = [("telescope", "teleskop"), ("camera", "kamera"), ("mount", "montierung"), ("filter", "filter")]


class Equipment:
    """Lernt beim Teilen: FITS-Name → dein Name, und welche Werte es schon gibt. Keine Pflegeliste."""

    def __init__(self, settings):
        self.s = settings
        try:
            self.data = json.loads(settings.value("share/equipment", "", str) or "{}")
        except ValueError:
            self.data = {}
        self.data.setdefault("values", {})
        self.data.setdefault("map", {})

    def save(self):
        self.s.setValue("share/equipment", json.dumps(self.data, ensure_ascii=False))

    def values(self, kind: str) -> list[str]:
        return self.data["values"].get(kind, [])

    @staticmethod
    def key(kind: str, raw: dict) -> str:
        if kind == "mount":                                   # Montierung hängt am Aufbau aus Teleskop + Kamera
            return f"mount|{raw.get('telescope', '')}|{raw.get('camera', '')}"
        return f"{kind}|{raw.get(kind, '')}"

    def lookup(self, kind: str, raw: dict) -> str:
        return self.data["map"].get(self.key(kind, raw), raw.get(kind, "") if kind != "mount" else "")

    def learn(self, kind: str, raw: dict, value: str):
        value = value.strip()
        if not value:
            return
        vals = self.data["values"].setdefault(kind, [])
        if value in vals:
            vals.remove(value)
        vals.insert(0, value)                                  # zuletzt benutzt zuerst
        if kind == "mount" or raw.get(kind):
            self.data["map"][self.key(kind, raw)] = value


def raw_equipment(h: dict) -> dict:
    """Rohnamen aus dem FITS-Kopf: »S30 Pro_d9108fc7« → »S30 Pro«; bei der Seestar ist die Kamera eingebaut."""
    tel = str(h.get("TELESCOP") or "").split("_")[0].strip()
    cam = str(h.get("INSTRUME") or "").strip()
    if cam in ("", "None"):
        cam = tel
    flt = str(h.get("FILTER") or "").strip()
    return {"telescope": tel if tel != "None" else "", "camera": cam, "filter": flt if flt != "None" else ""}


def applescript_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---------------------------------------------------------------------------- Seite
class SharePage(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.projects = {}
        self.src = ""
        self.meta: dict = {}
        self._rgb_cache = (None, None)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.steps = StepList(_("teilen"))
        self.btn = {sid: self.steps.add_step(t, sub) for sid, t, sub in STEPS}
        self.steps.selected.connect(self.go)
        outer.addWidget(self.steps)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(28, 22, 18, 22)
        lv.setSpacing(12)
        self.head = QLabel(_("teilen"))
        self.head.setObjectName("h1")
        lv.addWidget(self.head)
        self.lead = QLabel("")
        self.lead.setObjectName("lead")
        self.lead.setWordWrap(True)
        lv.addWidget(self.lead)
        self.pages = QStackedWidget()
        lv.addWidget(self.pages, 1)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        lv.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        self.act_btn = QPushButton("")
        self.act_btn.setObjectName("primary")
        self.act_btn.clicked.connect(self.act)
        row.addWidget(self.act_btn)
        self.next_btn = QPushButton(_("weiter →"))
        self.next_btn.clicked.connect(lambda: self.go(min(self.steps.current() + 1, len(STEPS) - 1)))
        row.addWidget(self.next_btn)
        lv.addLayout(row)
        self._build()
        split.addWidget(left)

        right = QFrame()
        right.setObjectName("panel")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(12, 12, 12, 12)
        lab = QLabel(spaced(_("vorschau")))
        lab.setObjectName("gesperrt")
        rv.addWidget(lab)
        self.view = ImageView()
        rv.addWidget(self.view, 1)
        self.caption = QLabel("")
        self.caption.setObjectName("hint")
        self.caption.setWordWrap(True)
        rv.addWidget(self.caption)
        split.addWidget(right)
        split.setSizes([640, 680])
        outer.addWidget(split, 1)
        self.reload()
        self.go(0)

    # ------------------------------------------------------------------ Seiten
    def _page(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.pages.addWidget(w)
        return v

    @staticmethod
    def _hint(t):
        lab = QLabel(t)
        lab.setObjectName("hint")
        lab.setWordWrap(True)
        return lab

    def _build(self):
        # 1 · bild
        v = self._page()
        pr = QHBoxLayout()
        pr.addWidget(QLabel(_("projekt")))
        self.proj = QComboBox()
        self.proj.setMinimumWidth(220)
        self.proj.activated.connect(lambda _i: setattr(self, "_blank", None) if not
                                    self.proj.currentText().startswith("– ") else None)
        self.proj.currentIndexChanged.connect(self.fill_images)
        pr.addWidget(self.proj)
        rb = QPushButton("↻")
        rb.setFixedWidth(40)
        rb.clicked.connect(self.reload)
        pr.addWidget(rb)
        pr.addStretch(1)
        v.addLayout(pr)
        self.images = QListWidget()
        self.images.currentItemChanged.connect(lambda it, _p: self.pick(it.data(Qt.UserRole) if it else ""))
        v.addWidget(self.images, 1)
        other = QPushButton(_("andere datei wählen …"))
        other.clicked.connect(self.pick_file)
        hr = QHBoxLayout()
        hr.addWidget(other)
        hr.addStretch(1)
        v.addLayout(hr)

        # 2 · angaben
        v = self._page()
        f = QFormLayout()
        self.f_title = QLineEdit()
        f.addRow(_("titel"), self.f_title)
        self.f_desc = QPlainTextEdit()
        self.f_desc.setMinimumHeight(110)
        f.addRow(_("beschreibung"), self.f_desc)
        self.f_kw = QLineEdit()
        f.addRow(_("schlagwörter"), self.f_kw)
        self.f_date = QLineEdit()
        self.f_date.setPlaceholderText(_("JJJJ-MM-TTThh:mm:ss"))
        f.addRow(_("aufnahmedatum"), self.f_date)
        self.f_place = QLineEdit()
        self.f_place.setPlaceholderText(_("ortsname ohne genaue lage – z. B. eine region oder die remote-sternwarte"))
        f.addRow(_("ort (öffentlich)"), self.f_place)
        self.f_gps = QLineEdit()
        self.f_gps.setPlaceholderText(_("breite, länge – z. B. 31.5469, -99.382"))
        f.addRow(_("koordinaten (nur fotos)"), self.f_gps)
        self.f_author = QLineEdit()
        f.addRow(_("fotograf"), self.f_author)
        self.eq = Equipment(self.main.settings)
        self.f_eq = {}
        for kind, label in [(k, _(lab)) for k, lab in EQUIP]:
            cb = QComboBox()
            cb.setEditable(True)
            cb.setInsertPolicy(QComboBox.NoInsert)
            cb.lineEdit().setPlaceholderText(_("einmal eintragen – danach kennt die app es"))
            self.f_eq[kind] = cb
            cb.currentTextChanged.connect(lambda _t: self._eq_changed())
            f.addRow(label, cb)
        self.f_subs = QLineEdit()
        self.f_subs.setPlaceholderText(_("anzahl × sekunden, z. B. 38 × 300"))
        f.addRow(_("einzelbilder"), self.f_subs)
        self.f_file = QLineEdit()
        f.addRow(_("dateiname"), self.f_file)
        v.addLayout(f)
        regen = QPushButton(_("beschreibung neu vorschlagen"))
        regen.clicked.connect(self._regen)
        hr = QHBoxLayout()
        hr.addWidget(regen)
        hr.addStretch(1)
        v.addLayout(hr)
        v.addWidget(self._hint(_("Vorgeschlagen aus FITS-Kopf, Stack und Rezept – je Projekt gemerkt. Ausrüstung: beim "
                               "ersten Mal den FITS-Namen durch deinen ersetzen, danach erkennt die App ihn von selbst. "
                               "Die Koordinaten kommen nur in die Fotos-Mediathek, nie auf die Webseite oder in den Druck.")))
        v.addStretch(1)

        # 3 · fotos
        v = self._page()
        f = QFormLayout()
        self.ph_album = QLineEdit(self.main.settings.value("share/album", "Astro", str) or "Astro")
        if plat.has_photos():
            f.addRow(_("album"), self.ph_album)
        v.addLayout(f)
        v.addWidget(self._hint(_("Das Bild kommt als JPG in voller Auflösung in die Fotos-Mediathek – mit Titel, "
                               "Beschreibung, Schlagwörtern, Aufnahmedatum und genauem Ort. Beim ersten Mal fragt "
                               "macOS, ob Astro Workflow Fotos steuern darf.") if plat.has_photos() else
                               _("Das Bild wird als JPG in voller Auflösung gespeichert – mit Titel, Beschreibung, "
                                 "Schlagwörtern, Aufnahmedatum und genauem Ort. Nur für dich, nicht zum Weitergeben.")))
        v.addStretch(1)

        # 4 · webseite
        v = self._page()
        f = QFormLayout()
        self.web_size = QSpinBox()
        self.web_size.setRange(800, 8000)
        self.web_size.setSingleStep(200)
        self.web_size.setSuffix(" px")
        self.web_size.setValue(self.main.settings.value("share/web_size", 2400, int))
        f.addRow(_("lange seite"), self.web_size)
        self.web_q = QSpinBox()
        self.web_q.setRange(60, 100)
        self.web_q.setValue(self.main.settings.value("share/web_q", 88, int))
        f.addRow(_("jpg-qualität"), self.web_q)
        self.web_seal = QCheckBox(_("siegel unten rechts"))
        self.web_seal.setChecked(self.main.settings.value("share/seal", True, bool)
                                 and bool(self.main.settings.value("share/seal_text", "", str)))
        self.web_seal.toggled.connect(lambda _b: self.preview())
        f.addRow("", self.web_seal)
        self.web_seal_text = QLineEdit(self.main.settings.value("share/seal_text", "", str))
        self.web_seal_text.setPlaceholderText(_("z. B. deine webseite – vorgabe in den einstellungen"))
        self.web_seal_text.textChanged.connect(lambda _t: self.preview())
        f.addRow(_("siegel-text"), self.web_seal_text)
        v.addLayout(f)
        v.addWidget(self._hint(_("Verkleinert, mit Ortsnamen statt Koordinaten – ohne Spuren zum Standort.")))
        v.addStretch(1)

        # 5 · druck
        v = self._page()
        v.addWidget(self._hint(_("TIFF 16 bit in voller Auflösung mit Titel und Beschreibung – für den Druck oder "
                               "die Weiterarbeit. Ebenfalls nur mit Ortsnamen, ohne Koordinaten.")))
        v.addStretch(1)

    def apply_settings(self):
        """Nach »einstellungen speichern«: neue Vorgaben übernehmen."""
        st = self.main.settings
        self.ph_album.setText(st.value("share/album", "Astro", str) or _("Astro"))
        self.web_seal_text.setText(st.value("share/seal_text", "", str))
        if not self.f_author.text().strip():
            self.f_author.setText(st.value("share/author", "", str))

    # ------------------------------------------------------------------ Projekt und Bild
    def _has(self, project: str) -> bool:
        return os.path.isdir(os.path.join(self.main.cfg.arbeit, project, "bearbeiten"))

    def reset_view(self, project: str = ""):
        self.status.setText("")
        self.src = ""
        for b in self.btn.values():
            b.set_state("open")
        if project:
            self.main.settings.setValue("share/project", project)
        self._blank = None if (project and self._has(project)) else \
            (_("– {0}: noch nichts bearbeitet –").format(project) if project else _("– projekt wählen –"))
        self.proj.blockSignals(True)
        self.proj.clear()
        if project and not self._blank:
            self.proj.addItem(project)
        self.proj.blockSignals(False)
        self.reload()
        self.go(0)

    def reload(self):
        cur = self.proj.currentText() or self.main.settings.value("share/project", "", str)
        self.projects = find_projects(self.main.cfg.arbeit)
        self.proj.blockSignals(True)
        self.proj.clear()
        for p in self.projects:
            if os.path.isdir(os.path.join(self.main.cfg.arbeit, p, "bearbeiten")):
                self.proj.addItem(p)
        self.proj.setCurrentIndex(max(0, self.proj.findText(cur)))
        self.proj.blockSignals(False)
        if getattr(self, "_blank", None):                  # nach »neu beginnen«: noch kein Projekt gewählt
            self.proj.blockSignals(True)
            self.proj.insertItem(0, self._blank)
            self.proj.setCurrentIndex(0)
            self.proj.blockSignals(False)
        self.fill_images()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.reload)

    def project_dir(self) -> str:
        p = self.proj.currentText()
        return os.path.join(self.main.cfg.arbeit, p) if p else ""

    def fill_images(self, *_a):
        self.main.settings.setValue("share/project", self.proj.currentText())
        self.images.blockSignals(True)
        self.images.clear()
        root = os.path.join(self.project_dir(), "bearbeiten")
        found = []
        if os.path.isdir(root):
            for d in sorted(os.listdir(root)):
                wd = os.path.join(root, d)
                for name in reversed([OUTNAME[k] for k in ("stretch", "curves", "combine")]):
                    p = os.path.join(wd, name)
                    if os.path.isfile(p):
                        found.append((p, f"{d}   ·   {name}   ·   "
                                         f"{time.strftime('%d.%m. %H:%M', time.localtime(os.path.getmtime(p)))}"))
                        break
        for p, label in sorted(found, key=lambda x: os.path.getmtime(x[0]), reverse=True):
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, p)
            self.images.addItem(it)
        self.images.blockSignals(False)
        if self.images.count():
            self.images.setCurrentRow(0)
            self.pick(self.images.item(0).data(Qt.UserRole))
        else:
            self.pick("")

    def pick_file(self):
        p, _f = QFileDialog.getOpenFileName(self, _("bild wählen"), self.project_dir(),
                                            _("Bilder (*.tif *.tiff *.jpg *.jpeg *.png *.fit *.fits)"))
        if p:
            self.pick(p)

    def stack_of(self, path: str) -> str:
        """Zum Bild aus »bearbeiten« gehört ein Stack gleichen Namens."""
        wd = os.path.basename(os.path.dirname(path))
        st = os.path.join(self.project_dir(), "stacks", wd + ".fit")
        return st if os.path.isfile(st) else ""

    def pick(self, path: str):
        self.src = path
        self._rgb_cache = (None, None)
        self.btn["pick"].set_state("done" if path else "open")
        self.load_meta()
        self.preview()
        self._buttons()

    def rgb(self) -> np.ndarray | None:
        if not self.src:
            return None
        if self._rgb_cache[0] != self.src:
            try:
                self._rgb_cache = (self.src, load_rgb(self.src))
            except Exception as e:
                self.caption.setText(_("nicht lesbar: {0}").format(e))
                return None
        return self._rgb_cache[1]

    # ------------------------------------------------------------------ Metadaten
    def suggest(self) -> dict:
        proj = self.proj.currentText()
        st = self.stack_of(self.src) if self.src else ""
        h = {}
        cnt, live = 0, 0.0
        if st:
            try:
                from astropy.io import fits
                h = dict(fits.getheader(st))
            except Exception:
                h = {}
            from stacken import stack_facts
            cnt, live = stack_facts(st)
        obj = str(h.get("OBJECT") or "").strip() or pretty_object(proj)
        self.raw = raw_equipment(h)
        eq = {k: self.eq.lookup(k, self.raw) for k, _l in EQUIP}
        if getattr(self, "_eq_live", False):                 # beim Tippen: was gerade im Formular steht
            eq = {k: cb.currentText().strip() for k, cb in self.f_eq.items()}
        if re.match(r"^filter\d*$", eq.get("filter", ""), re.I):
            eq["filter"] = ""                                    # »Filter1« sagt nichts – lieber leer lassen
        cam = " ".join(x for x in (str(h.get("TELESCOP") or "").split("_")[0], str(h.get("INSTRUME") or ""))
                       if x and x != "None")
        flt = str(h.get("FILTER") or "")
        if re.match(r"^filter\d*$", flt, re.I):
            flt = ""
        dates = re.findall(r"(\d{4}-\d{2}-\d{2})", os.path.basename(st)) if st else []
        if dates:
            d0, d1 = dates[0], dates[-1]
            span = (f"{int(d0[8:10])}.{int(d0[5:7])}.{d0[:4]}" if d0 == d1 else
                    f"{int(d0[8:10])}.{int(d0[5:7])}.–{int(d1[8:10])}.{int(d1[5:7])}.{d1[:4]}")
        else:
            span = ""
        sub = int(round(live / cnt)) if cnt and live else 0
        lat, lon = h.get("SITELAT"), h.get("SITELONG")
        home = self.main.settings.value("share/home_name", "", str)
        place = home if home and (lat is None or near_home(lat, lon, self.main.settings)) else ""
        # Ort aus dem Formular nur, wenn er zu diesem Projekt gehört – nicht vom vorigen übernehmen
        if proj == getattr(self, "_form_proj", None) and self.f_place.text().strip():
            place = self.f_place.text().strip()
        progs = ["Siril"]
        try:
            with open(os.path.join(os.path.dirname(self.src), "sitzung.json"), encoding="utf-8") as fh:
                done = json.load(fh).get("done", {})
        except (OSError, ValueError):
            done = {}
        if done.get("gradient") not in (None, "skip"):
            progs.append("GraXpert")
        if any(done.get(k) not in (None, "skip") for k in ("sharp", "split", "denoise")):
            progs.append("RC-Astro")
        parts = [obj]
        if cnt and sub:
            parts.append(f"{cnt} × {sub} s = {fmt_hours_long(live)}")
        gear = [eq.get("telescope"), eq.get("camera") if eq.get("camera") != eq.get("telescope") else "",
                eq.get("mount"), eq.get("filter")]
        if any(gear):
            parts.append(" · ".join(g for g in gear if g))
        if span:
            parts.append(span)
        if place:
            parts.append(place)
        parts.append(_("bearbeitet mit ") + ", ".join(progs) + _(" und Astro Workflow"))
        name = f"{proj}" + (f"_{dates[0]}" if dates else "") + \
               (f"_bis_{dates[-1][5:]}" if len(dates) > 1 and dates[-1] != dates[0] else "") + \
               (f"_{fmt_hours(live)}" if live else "")
        date = str(h.get("DATE-OBS") or "")[:19]
        kws = ["Astrofotografie", obj] + [v for v in (eq.get("telescope"), eq.get("camera"), eq.get("filter"))
                                          if v and v not in (obj,)]
        kws = list(dict.fromkeys(kws))
        return {"title": obj, "description": " · ".join(parts), "keywords": kws, "date": date, "place": place,
                "equipment": eq, "subs": f"{cnt} × {sub}" if cnt and sub else "", "focal": h.get("FOCALLEN"),
                "span": span,
                "lat": lat, "lon": lon, "author": self.main.settings.value("share/author", "", str),
                "file": name}

    def _regen(self):
        self._auto_desc = self.f_desc.toPlainText()
        self._eq_changed()

    def _eq_changed(self):
        """Beschreibung mitziehen, solange du sie nicht selbst umgeschrieben hast."""
        if self.f_desc.toPlainText() != getattr(self, "_auto_desc", None):
            return
        self._eq_live = True
        try:
            d = self.suggest()["description"]
        finally:
            self._eq_live = False
        self._auto_desc = d
        self.f_desc.setPlainText(d)

    def meta_path(self) -> str:
        return os.path.join(self.project_dir(), "teilen.json")

    def load_meta(self):
        sug = self.suggest() if self.src else {}
        saved = {}
        try:
            with open(self.meta_path(), encoding="utf-8") as fh:
                saved = json.load(fh)
        except (OSError, ValueError):
            pass
        # Eigene Texte (Titel, Ort, Fotograf) bleiben; was sich mit dem Stack ändert, kommt neu
        m = dict(sug)
        for k in ("title", "place", "author", "keywords"):
            if saved.get(k):
                m[k] = saved[k]
        if saved.get("description") and saved.get("stack") == self.stack_of(self.src):
            m["description"] = saved["description"]
        self.meta = m
        self._form_proj = self.proj.currentText()           # ab hier gehört das Formular zu diesem Projekt
        self.f_title.setText(m.get("title", ""))
        self.f_desc.setPlainText(m.get("description", ""))
        self.f_kw.setText(", ".join(m.get("keywords", [])))
        self.f_date.setText(m.get("date", ""))
        self.f_place.setText(m.get("place", ""))
        lat, lon = m.get("lat"), m.get("lon")
        self.f_gps.setText(f"{float(lat):.5f}, {float(lon):.5f}" if lat is not None and lon is not None else "")
        self.f_author.setText(m.get("author", ""))
        self.f_file.setText(m.get("file", ""))
        eq = dict(m.get("equipment", {}))
        if saved.get("equipment"):                          # im Projekt schon geprüft → so lassen
            eq.update({k: v for k, v in (saved.get("equipment") or {}).items() if v})
        for kind, cb in self.f_eq.items():
            cb.blockSignals(True)
            cb.clear()
            cb.addItems(self.eq.values(kind))
            cb.setCurrentText(eq.get(kind, ""))
            cb.blockSignals(False)
        self.f_subs.setText(m.get("subs", ""))
        self._auto_desc = self.f_desc.toPlainText()
        self._eq_changed()
        self.btn["meta"].set_state("done" if saved else "open")

    def read_form(self) -> dict:
        gps = [x.strip() for x in self.f_gps.text().replace(";", ",").split(",") if x.strip()]
        try:
            lat, lon = (float(gps[0]), float(gps[1])) if len(gps) == 2 else (None, None)
        except ValueError:
            lat, lon = None, None
        year = (self.f_date.text()[:4] or time.strftime("%Y"))
        author = self.f_author.text().strip()
        m = {"title": self.f_title.text().strip(), "description": self.f_desc.toPlainText().strip(),
             "keywords": [k.strip() for k in self.f_kw.text().split(",") if k.strip()],
             "date": self.f_date.text().strip(), "place": self.f_place.text().strip(), "lat": lat, "lon": lon,
             "author": author, "copyright": f"© {year} {author}" if author else "",
             "file": re.sub(r"[^\w.\- ]", "", self.f_file.text().strip()) or "bild",
             "stack": self.stack_of(self.src),
             "equipment": {k: cb.currentText().strip() for k, cb in self.f_eq.items()}}
        sub = re.match(r"\s*(\d+)\s*[x×*]\s*(\d+(?:[.,]\d+)?)", self.f_subs.text())
        n, sec = (int(sub.group(1)), float(sub.group(2).replace(",", "."))) if sub else (None, None)
        sug = getattr(self, "meta", {})
        m["astro"] = {"objekt": m["title"], "teleskop": m["equipment"].get("telescope", ""),
                      "kamera": m["equipment"].get("camera", ""), "montierung": m["equipment"].get("mount", ""),
                      "filter": m["equipment"].get("filter", ""),
                      "brennweite_mm": sug.get("focal") or "", "anzahl_bilder": n or "",
                      "belichtung_s": (int(sec) if sec and sec == int(sec) else sec) or "",
                      "gesamt_min": int(round(n * sec / 60)) if n and sec else "",
                      "zeitraum": sug.get("span", ""), "ort": m["place"],
                      "software": ", ".join(re.findall(r"Siril|GraXpert|RC-Astro|SyQon", m["description"]))}
        return m

    def save_meta(self):
        m = self.read_form()
        if not self.project_dir():
            return m
        with open(self.meta_path(), "w", encoding="utf-8") as fh:
            json.dump(m, fh, ensure_ascii=False, indent=1)
        self.main.settings.setValue("share/author", m["author"])
        raw = getattr(self, "raw", {})
        for kind, _l in EQUIP:
            self.eq.learn(kind, raw, m["equipment"].get(kind, ""))
        self.eq.save()
        self.btn["meta"].set_state("done")
        return m

    # ------------------------------------------------------------------ Navigation, Vorschau
    def go(self, i: int):
        sid = STEPS[i][0]
        if self.steps.current() == 1 and sid != "meta" and self.src:
            self.save_meta()
        self.steps.select(i, emit=False)
        self.pages.setCurrentIndex(i)
        self.head.setText(STEPS[i][1].split(" · ")[1])
        self.lead.setText({
            "pick": _("Welches Bild soll geteilt werden? Vorgeschlagen wird das letzte Ergebnis aus »bearbeiten«."),
            "meta": _("Titel, Beschreibung und Ort – einmal prüfen, dann stehen sie in allen Dateien."),
            "photos": _("In die Fotos-Mediathek, mit allen Angaben im Inforeiter und genauem Aufnahmeort.") if plat.has_photos()
            else _("Ein JPG für dein privates Fotoarchiv – mit allen Angaben und genauem Aufnahmeort."),
            "web": _("Ein JPG für deine Webseite – passende Größe, Siegel, ohne Koordinaten."),
            "print": _("Ein TIFF 16 bit für den Druck – volle Auflösung, ohne Koordinaten.")}[sid])
        self.status.setText("")
        self._buttons()
        self.preview()

    def _buttons(self):
        sid = STEPS[self.steps.current()][0] if self.steps.current() >= 0 else "pick"
        label = {"photos": _("in fotos übernehmen →") if plat.has_photos() else _("jpg mit ort speichern …"), "web": _("jpg speichern …"), "print": _("tiff speichern …")}.get(sid)
        self.act_btn.setVisible(bool(label))
        self.act_btn.setText(label or "")
        self.act_btn.setEnabled(bool(self.src))
        self.next_btn.setVisible(sid in ("pick", "meta"))
        self.next_btn.setObjectName("primary" if sid in ("pick", "meta") else "")
        self.next_btn.setText({"pick": _("weiter: angaben →"),
                               "meta": _("weiter: fotos →") if plat.has_photos() else _("weiter: privat →")}.get(sid, _("weiter →")))
        self.next_btn.setEnabled(bool(self.src))
        self.next_btn.style().unpolish(self.next_btn)
        self.next_btn.style().polish(self.next_btn)

    def web_image(self, rgb: np.ndarray) -> QImage:
        img = to_qimage(rgb)
        side = self.web_size.value()
        if max(img.width(), img.height()) > side:
            img = img.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if self.web_seal.isChecked() and self.web_seal_text.text().strip():
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing)
            import theme
            f = QFont(theme.DISPLAY, max(10, img.width() // 90))
            f.setLetterSpacing(QFont.PercentageSpacing, 112)
            p.setFont(f)
            text = self.web_seal_text.text().strip()
            m = img.width() // 60
            r = p.fontMetrics().boundingRect(text)
            x, y = img.width() - r.width() - m, img.height() - m
            p.setPen(QColor(0, 0, 0, 110))
            p.drawText(x + 1, y + 1, text)
            p.setPen(QColor(227, 167, 92, 210))
            p.drawText(x, y, text)
            p.end()
        return img

    def preview(self):
        rgb = self.rgb()
        if rgb is None:
            self.view.set_pixmap(QPixmap())
            return
        sid = STEPS[self.steps.current()][0] if self.steps.current() >= 0 else "pick"
        if sid == "web":
            img = self.web_image(rgb)
            self.view.set_pixmap(QPixmap.fromImage(img))
            self.caption.setText(_("webseite: {0} × {1} px").format(img.width(), img.height()))
        else:
            self.view.set_pixmap(QPixmap.fromImage(to_qimage(rgb)))
            self.caption.setText(_("{0} · {1} × {2} px").format(os.path.basename(self.src), rgb.shape[1], rgb.shape[0]))

    # ------------------------------------------------------------------ Ausgaben
    def act(self):
        sid = STEPS[self.steps.current()][0]
        rgb = self.rgb()
        if rgb is None:
            return
        m = self.save_meta()
        try:
            if sid == "photos" and plat.has_photos():
                self.to_photos(rgb, m)
            elif sid == "photos":
                self.to_private(rgb, m)
            elif sid == "web":
                self.to_file(rgb, m, ".jpg")
            elif sid == "print":
                self.to_file(rgb, m, ".tif")
        except Exception as e:
            self.status.setText(f"✖ {e}")
            self.main.log(_("teilen · {0} fehlgeschlagen: {1}").format(sid, e))

    def to_file(self, rgb: np.ndarray, m: dict, ext: str):
        key = "share/web_dir" if ext == ".jpg" else "share/print_dir"
        start = os.path.join(self.main.settings.value(key, plat.std_dir("desktop"), str),
                             m["file"] + ("_web" if ext == ".jpg" else "_druck") + ext)
        path, _f = QFileDialog.getSaveFileName(self, _("speichern unter"), start)
        if not path:
            return
        if not path.lower().endswith(ext):
            path = os.path.splitext(path)[0] + ext
        self.main.settings.setValue(key, os.path.dirname(path))
        if ext == ".jpg":
            self.main.settings.setValue("share/web_size", self.web_size.value())
            self.main.settings.setValue("share/web_q", self.web_q.value())
            self.main.settings.setValue("share/seal", self.web_seal.isChecked())
            self.main.settings.setValue("share/seal_text", self.web_seal_text.text())
            save_jpeg(self.web_image(rgb), path, m, with_gps=False, quality=self.web_q.value())
            side = {"titel": m["title"], "beschreibung": m["description"], "schlagwoerter": m["keywords"],
                    "datum": m["date"], **m["astro"]}
            with open(os.path.splitext(path)[0] + ".json", "w", encoding="utf-8") as fh:
                json.dump(side, fh, ensure_ascii=False, indent=1)       # ohne Koordinaten
            self.btn["web"].set_state("done")
        else:
            save_tiff16(rgb, path, m)
            self.btn["print"].set_state("done")
        self.status.setText(_("✔ gespeichert: {0}").format(path))
        self.main.log(_("teilen: {0}").format(path))

    def to_private(self, rgb: np.ndarray, m: dict):
        """Ohne Apple Fotos: JPG mit GPS in den Bilder-Ordner (oder wohin du willst)."""
        start = os.path.join(self.main.settings.value("share/private_dir", plat.std_dir("pictures"), str),
                             m["file"] + ".jpg")
        path, _f = QFileDialog.getSaveFileName(self, _("jpg mit ort speichern"), start, "JPG (*.jpg)")
        if not path:
            return
        if not path.lower().endswith((".jpg", ".jpeg")):
            path += ".jpg"
        self.main.settings.setValue("share/private_dir", os.path.dirname(path))
        save_jpeg(to_qimage(rgb), path, m, with_gps=True, quality=95)
        self.btn["photos"].set_state("done")
        self.status.setText(_("✔ gespeichert: {0}").format(path))
        self.main.log(_("teilen: {0}").format(path))

    def to_photos(self, rgb: np.ndarray, m: dict):
        if sys.platform != "darwin":
            raise RuntimeError(_("Fotos gibt es nur auf dem Mac"))
        album = self.ph_album.text().strip() or "Astro"
        self.main.settings.setValue("share/album", album)
        tmpdir = os.path.join(self.project_dir(), "teilen")
        os.makedirs(tmpdir, exist_ok=True)
        path = os.path.join(tmpdir, m["file"] + ".jpg")
        save_jpeg(to_qimage(rgb), path, m, with_gps=True, quality=95)
        lines = ['tell application "Photos"',
                 f'  if not (exists album {applescript_str(album)}) then make new album named {applescript_str(album)}',
                 f'  set alb to album {applescript_str(album)}',
                 f'  set imp to import {{POSIX file {applescript_str(path)}}} into alb skip check duplicates true',
                 '  set itm to item 1 of imp',
                 f'  set name of itm to {applescript_str(m["title"])}',
                 f'  set description of itm to {applescript_str(m["description"])}',
                 '  set keywords of itm to {' + ", ".join(applescript_str(k) for k in m["keywords"]) + '}']
        if m.get("lat") is not None and m.get("lon") is not None:
            lines.append(f'  try\n    set location of itm to {{{m["lat"]}, {m["lon"]}}}\n  end try')
        dm = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})", m.get("date", ""))
        if dm:
            y, mo, d, hh, mi, ss = map(int, dm.groups())
            lines.append("  try\n    set dt to current date\n    set day of dt to 1\n"
                         f"    set year of dt to {y}\n    set month of dt to {mo}\n    set day of dt to {d}\n"
                         f"    set time of dt to {hh * 3600 + mi * 60 + ss}\n    set date of itm to dt\n  end try")
        lines.append("end tell")
        self.status.setText(_("übergebe an fotos …"))
        self.main.set_busy(True)
        try:
            r = subprocess.run(["osascript", "-e", "\n".join(lines)], capture_output=True, text=True, timeout=180)
        finally:
            self.main.set_busy(False)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).strip()
            hint = _(" – in den Systemeinstellungen unter Datenschutz › Automation erlauben") if "-1743" in err else ""
            raise RuntimeError(_("Fotos: {0}{1}").format(err[:200], hint))
        self.btn["photos"].set_state("done")
        self.status.setText(_("✔ in fotos übernommen – album »{0}«").format(album))
        self.main.log(_("teilen: in Fotos übernommen ({0}): {1}").format(album, m['title']))
        self.main.notify(_("teilen"), _("{0} ist in Fotos").format(m['title']))
