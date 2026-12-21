# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Einstellungen: Speicherorte und Regeln."""
from __future__ import annotations

from i18n import _
import plat
import hilfe

import os
import re
import shutil

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QCheckBox, QDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from widgets import PathRow, hint


class Config:
    """Bequemer Zugriff auf die gespeicherten Einstellungen."""

    def __init__(self, settings):
        self.s = settings

    def _get(self, key, default=""):
        v = self.s.value(key, default, str)
        return v or default

    @property
    def eingang(self) -> str:
        return self._get("paths/eingang")

    @property
    def rohdaten(self) -> str:
        """NAS-Lager für alle Rohdaten (bis 2.0.2 hieß das »archiv«)."""
        return self._get("paths/rohdaten") or self._get("paths/archiv")

    @property
    def archiv(self) -> str:
        """Ablage für abgeschlossene Projekte (Stacks, fertige Bilder)."""
        return self._get("paths/archiv_ende")

    @property
    def kalibrierung(self) -> str:
        v = self._get("paths/kalibrierung")
        if v:
            return v
        return os.path.join(self.rohdaten, "20_kalibrierung") if self.rohdaten else ""

    @property
    def arbeit(self) -> str:
        return self._get("paths/arbeit", os.path.join(os.path.expanduser("~"), "astro-arbeit"))

    @property
    def night_hour(self) -> int:
        return self.s.value("rules/night_hour", 12, int)

    @property
    def scan_on_start(self) -> bool:
        return self.s.value("rules/scan_on_start", True, bool)

    def missing(self) -> list[str]:
        out = []
        if not self.eingang:
            out.append("eingang")
        if not self.rohdaten:
            out.append("rohdaten")
        return out


def describe_path(p: str) -> tuple[str, str]:
    """(Text, Zustand) für die Anzeige unter einem Pfad."""
    import nas
    if not p:
        return _("noch nicht festgelegt"), "warn"
    state = nas.probe(p, timeout=2.0)
    if state != nas.OK:
        return nas.text(state), "error"
    ok_write = os.access(p, os.W_OK)
    try:
        free = shutil.disk_usage(p).free / 1024 ** 3
        free_t = _("{0:.1f} tb frei").format(free / 1024).replace(".", ",") if free > 1024 else _("{0:.0f} gb frei").format(free)
    except OSError:
        free_t = ""
    if not ok_write:
        return _("nur lesbar · {0}").format(free_t), "warn"
    return _("✓ erreichbar · {0}").format(free_t), "ok"


class SettingsDialog(QDialog):

    def show_help(self):
        import hilfe
        if self._help is not None and self._help.isVisible():
            self._help.close()
            return
        if self._help is None:
            self._help = hilfe.HelpWindow(self.main, parent=self)
        self._help.show_topic("einstellungen", -1, force=True)
        self._help.show()
        self._help.raise_()

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.cfg = main.cfg
        self.setWindowTitle(_("Einstellungen"))
        self.resize(1040, 960)
        self.setMinimumSize(900, 600)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 16)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(28, 24, 28, 12)
        outer.setSpacing(14)

        h1 = QLabel(_("einstellungen"))
        h1.setObjectName("h1")
        hrow = QHBoxLayout()
        hrow.addWidget(h1)
        hrow.addStretch(1)
        hb = QPushButton("?")
        hb.setToolTip(_("Hilfe zu den Einstellungen (F1)"))
        hb.setFixedWidth(40)
        hb.clicked.connect(self.show_help)
        ab = QPushButton(_("über …"))
        ab.clicked.connect(lambda: hilfe.show_about(self, getattr(self.main, 'app_version', '')))
        hrow.addWidget(ab)
        hrow.addWidget(hb)
        outer.addLayout(hrow)
        hilfe.install_shortcuts(self, self.show_help)
        self._help = None
        lead = QLabel(_("Vier Orte mit klaren Aufgaben: Neue Aufnahmen kommen in den Eingang, werden sicher in den "
                      "Rohdaten auf dem NAS abgelegt, bearbeitet wird im Arbeitsvorrat auf dem Mac – und was "
                      "fertig ist, kommt ins Archiv."))
        lead.setObjectName("lead")
        lead.setWordWrap(True)
        outer.addWidget(lead)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        s = main.settings
        self.rows = {}
        defs = [
            ("eingang", "eingang", _("Hierher schiebt NINA nach jeder Nacht. Wird von der App überwacht."),
             self.cfg.eingang),
            ("rohdaten", "rohdaten", _("NAS. Alle Aufnahmen je Objekt und Nacht, unverändert und geprüft – "
             "die Sicherung. Hier wird nichts bearbeitet."), self.cfg.rohdaten),
            ("arbeit", "arbeitsvorrat", _("Lokal auf dem Mac (SSD). Kopie der Projekte, die noch nicht fertig sind. "
             "Hier laufen sichten, BXT, Blink und Stacken."), self.cfg.arbeit),
            ("archiv", "archiv", _("NAS. Abgeschlossene Projekte: Stacks, Master, fertige Bilder. Wird erst beim "
             "»abschließen« befüllt."), self.cfg.archiv),
        ]
        for col, (key, title, text, value) in enumerate(defs):
            card = QFrame()
            card.setObjectName("card")
            card.setMinimumHeight(215)
            v = QVBoxLayout(card)
            v.setContentsMargins(16, 14, 16, 14)
            v.setSpacing(8)
            t = QLabel(_(title))
            t.setObjectName("h2")
            v.addWidget(t)
            d = QLabel(text)
            d.setWordWrap(True)
            d.setStyleSheet("font-weight: 300;")
            v.addWidget(d)
            row = PathRow(_("Ordner wählen …"), stacked=True)
            row.set_path(value, emit=False)
            v.addWidget(row)
            st = QLabel("")
            st.setObjectName("status")
            st.setWordWrap(True)
            v.addWidget(st)
            v.addStretch(1)
            row.changed.connect(lambda p, lab=st: self.update_status(p, lab))
            self.update_status(value, st)
            self.rows[key] = row
            if key == "rohdaten":
                self.share_warn = QLabel("")
                self.share_warn.setObjectName("status")
                self.share_warn.setProperty("state", "warn")
                self.share_warn.setWordWrap(True)
                self.share_warn.setVisible(False)
                v.insertWidget(v.count() - 1, self.share_warn)
            grid.addWidget(card, col // 2, col % 2)
        outer.addLayout(grid)
        for k in ("eingang", "rohdaten"):
            self.rows[k].changed.connect(lambda _p: self.check_share())
        self.check_share()

        lang_card = QFrame()
        lang_card.setObjectName("card")
        lv = QVBoxLayout(lang_card)
        lt = QLabel(_("sprache"))
        lt.setObjectName("h2")
        lv.addWidget(lt)
        import i18n
        self.lang = QComboBox()
        for code, name in i18n.LANGS:
            self.lang.addItem(name, code)
        self.lang.setCurrentIndex(max(0, self.lang.findData(s.value("ui/lang", "de", str))))
        self.lang.setMaximumWidth(260)
        lv.addWidget(self.lang)
        lv.addWidget(hint(_("Gilt nach einem Neustart der App – Oberfläche, Hilfe und erzeugte Texte.")))
        outer.addWidget(lang_card)

        prog = QFrame()
        prog.setObjectName("card")
        pv = QVBoxLayout(prog)
        pv.setContentsMargins(16, 14, 16, 14)
        t = QLabel(_("programme"))
        t.setObjectName("h2")
        pv.addWidget(t)
        pv.addWidget(QLabel(_("rc-astro (BlurXTerminator, NoiseXTerminator, StarXTerminator)")))
        self.rc = PathRow(_("Pfad zu rc-astro"), mode="file")
        self.rc.set_path(s.value("bxt/rc_path", "", str) or main.find_rc(), emit=False)
        self.rc.finder.setText(_("suchen"))
        self.rc.finder.clicked.disconnect()
        self.rc.finder.clicked.connect(self.find_rc)
        pv.addWidget(self.rc)
        lr = QHBoxLayout()
        lic = QPushButton(_("lizenz prüfen"))
        lic.clicked.connect(self.check_license)
        lr.addWidget(lic)
        self.lic_label = QLabel("")
        self.lic_label.setObjectName("status")
        self.lic_label.setWordWrap(True)
        lr.addWidget(self.lic_label, 1)
        pv.addLayout(lr)
        pv.addSpacing(8)
        pv.addWidget(QLabel(_("siril (kalibrieren, debayern, stacken)")))
        self.siril = PathRow(_("Pfad zu siril-cli"), mode="file")
        import siril as _siril
        self.siril.set_path(s.value("siril/path", "", str) or _siril.find_siril(), emit=False)
        self.siril.finder.setText(_("suchen"))
        self.siril.finder.clicked.disconnect()
        self.siril.finder.clicked.connect(self.find_siril)
        self.siril.changed.connect(lambda _p: self.check_siril())
        pv.addWidget(self.siril)
        self.siril_label = QLabel("")
        self.siril_label.setObjectName("status")
        pv.addWidget(self.siril_label)
        self.check_siril()
        pv.addSpacing(8)
        pv.addWidget(QLabel(_("graxpert (gradient entfernen)")))
        import bearbeiten as _be
        self.grax = PathRow(_("Pfad zu GraXpert"), mode="file")
        self.grax.set_path(s.value("graxpert/path", "", str) or _be.find_graxpert(), emit=False)
        pv.addWidget(self.grax)
        gl = QLabel("" if self.grax.path() else _("nicht gefunden – von graxpert.com laden und in »Programme« legen"))
        gl.setObjectName("status")
        pv.addWidget(gl)
        outer.addWidget(prog)

        # teilen: alles Persönliche – nichts davon steht fest im Programm
        sh = QFrame()
        sh.setObjectName("card")
        shv = QVBoxLayout(sh)
        t = QLabel(_("teilen"))
        t.setObjectName("h2")
        shv.addWidget(t)
        shv.addWidget(hint(_("Was in Titel, Beschreibung und Siegel deiner Bilder steht. Die Koordinaten deines "
                           "Zuhauses bleiben auf diesem Mac – die App vergleicht sie nur mit dem FITS-Kopf, um "
                           "statt genauer Koordinaten deinen Ortsnamen einzusetzen.")))
        from PySide6.QtWidgets import QFormLayout, QLineEdit
        sf = QFormLayout()
        self.sh_author = QLineEdit(s.value("share/author", "", str))
        self.sh_author.setPlaceholderText(_("dein name – steht als fotograf und im ©"))
        sf.addRow(_("fotograf"), self.sh_author)
        self.sh_home = QLineEdit(s.value("share/home_name", "", str))
        self.sh_home.setPlaceholderText(_("öffentlicher ortsname, z. B. eine region statt des dorfs"))
        sf.addRow(_("ort zu hause"), self.sh_home)
        self.sh_coords = QLineEdit(s.value("share/home_coords", "", str))
        self.sh_coords.setPlaceholderText(_("breite, länge – z. B. 51.70, 9.87"))
        sf.addRow(_("koordinaten zu hause"), self.sh_coords)
        self.sh_radius = QSpinBox()
        self.sh_radius.setRange(1, 500)
        self.sh_radius.setSuffix(" km")
        self.sh_radius.setValue(s.value("share/home_radius", 30, int))
        sf.addRow(_("umkreis"), self.sh_radius)
        self.sh_seal = QLineEdit(s.value("share/seal_text", "", str))
        self.sh_seal.setPlaceholderText(_("z. B. deine webseite – leer = kein siegel"))
        sf.addRow(_("siegel-text"), self.sh_seal)
        self.sh_album = QLineEdit(s.value("share/album", "Astro", str))
        if plat.has_photos():
            sf.addRow(_("fotos-album"), self.sh_album)
        shv.addLayout(sf)
        outer.addWidget(sh)

        cal = QFrame()
        cal.setObjectName("card")
        cv = QVBoxLayout(cal)
        cv.setContentsMargins(16, 14, 16, 14)
        t = QLabel(_("kalibrier-bibliothek"))
        t.setObjectName("h2")
        cv.addWidget(t)
        self.kal = PathRow(_("leer lassen = rohdaten/20_kalibrierung"))
        self.kal.set_path(s.value("paths/kalibrierung", "", str), emit=False)
        cv.addWidget(self.kal)
        cv.addWidget(hint(_("Darks und Bias werden hier nach Kamera, Gain, Offset, Temperatur und Belichtung abgelegt. "
                          "Master-Darks und automatische Auswahl folgen in einer späteren Version.")))
        outer.addWidget(cal)

        rules = QFrame()
        rules.setObjectName("card")
        rf = QFormLayout(rules)
        rf.setContentsMargins(16, 14, 16, 14)
        t = QLabel(_("regeln"))
        t.setObjectName("h2")
        rf.addRow(t)
        self.night = QSpinBox()
        self.night.setRange(0, 23)
        self.night.setSuffix(" uhr")
        self.night.setValue(self.cfg.night_hour)
        self.night.setMaximumWidth(120)
        rf.addRow(_("eine nacht beginnt um:"), self.night)
        rf.addRow("", hint(_("Aufnahmen vor dieser Uhrzeit zählen zur Nacht davor. So bleibt eine Session über "
                           "Mitternacht in einem Ordner. Maßgeblich ist die Ortszeit am Teleskop.")))
        self.scan = QCheckBox(_("beim start nach neuen aufnahmen im eingang suchen"))
        self.scan.setChecked(self.cfg.scan_on_start)
        rf.addRow("", self.scan)
        outer.addWidget(rules)

        outer.addStretch(1)
        btns = QHBoxLayout()
        btns.setContentsMargins(28, 0, 28, 0)
        btns.addStretch(1)
        cancel = QPushButton(_("abbrechen"))
        cancel.clicked.connect(self.reject)
        save = QPushButton(_("speichern"))
        save.setObjectName("primary")
        save.clicked.connect(self.save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        root.addLayout(btns)

    def find_rc(self):
        p = self.main.find_rc()
        if p:
            self.rc.set_path(p)
            self.lic_label.setText(_("gefunden"))
        else:
            self.lic_label.setText(_("nicht automatisch gefunden – bitte über »wählen …« festlegen"))

    def find_siril(self):
        import siril as _siril
        p = _siril.find_siril()
        if p:
            self.siril.set_path(p)
        else:
            self.siril_label.setText(_("nicht gefunden – Siril von siril.org installieren oder über »wählen …« festlegen"))

    def check_siril(self):
        import siril as _siril
        v = _siril.version(self.siril.path())
        ok = bool(v) and tuple(int(x) for x in re.findall(r"\d+", v)[:2]) >= (1, 4)
        self.siril_label.setText(_("✓ siril {0}").format(v) if ok else (_("siril {0} – bitte mindestens 1.4").format(v) if v else
                                 _("noch nicht gefunden")))
        self.siril_label.setProperty("state", "ok" if ok else "warn")
        self.siril_label.style().unpolish(self.siril_label)
        self.siril_label.style().polish(self.siril_label)

    def check_license(self):
        self.lic_label.setText(_("prüfe …"))
        self.lic_label.repaint()
        txt = self.main.bxt_tab.license_text(self.rc.path())
        ok = "valid" in txt.lower() or "gültig" in txt.lower() or "licensed" in txt.lower()
        self.lic_label.setText(("✓ " if ok else "") + txt)
        self.lic_label.setProperty("state", "ok" if ok else "warn")
        self.lic_label.style().unpolish(self.lic_label)
        self.lic_label.style().polish(self.lic_label)

    def check_share(self):
        """Warnt, wenn Eingang und Rohdaten auf verschiedenen Freigaben liegen – dann wird über den Mac kopiert."""
        import nas
        e, r = self.rows["eingang"].path(), self.rows["rohdaten"].path()
        warn = ""
        if e and r and nas.probe(e, 2.0) == nas.OK and nas.probe(r, 2.0) == nas.OK:
            try:
                if os.stat(e).st_dev != os.stat(r).st_dev:
                    warn = (_("⚠ Eingang und Rohdaten liegen auf verschiedenen Freigaben. Beim Ablegen wird dann über "
                            "den Mac kopiert (herunter- und wieder hochgeladen) statt auf dem NAS verschoben. "
                            "Besser: beide Ordner in dieselbe Freigabe."))
            except OSError:
                pass
        self.share_warn.setText(warn)
        self.share_warn.setVisible(bool(warn))

    def update_status(self, p: str, label: QLabel):
        text, state = describe_path(p)
        label.setText(text)
        label.setProperty("state", state)
        label.style().unpolish(label)
        label.style().polish(label)

    def save(self):
        s = self.main.settings
        s.setValue("paths/eingang", self.rows["eingang"].path())
        s.setValue("paths/rohdaten", self.rows["rohdaten"].path())
        s.remove("paths/archiv")                       # alter Name, ab 2.1 »rohdaten«
        s.setValue("paths/archiv_ende", self.rows["archiv"].path())
        arbeit = self.rows["arbeit"].path()
        s.setValue("paths/arbeit", arbeit)
        if arbeit:
            try:
                os.makedirs(arbeit, exist_ok=True)
            except OSError:
                pass
        s.setValue("paths/kalibrierung", self.kal.path())
        s.setValue("bxt/rc_path", self.rc.path())
        s.setValue("siril/path", self.siril.path())
        s.setValue("graxpert/path", self.grax.path())
        old_lang = s.value("ui/lang", "de", str)
        s.setValue("ui/lang", self.lang.currentData())
        if self.lang.currentData() != old_lang:
            import dialogs
            dialogs.info(self, _("sprache"), _("Die neue Sprache gilt nach einem Neustart von Astro Workflow."))
        s.setValue("share/author", self.sh_author.text().strip())
        s.setValue("share/home_name", self.sh_home.text().strip())
        s.setValue("share/home_coords", self.sh_coords.text().strip())
        s.setValue("share/home_radius", self.sh_radius.value())
        s.setValue("share/seal_text", self.sh_seal.text().strip())
        s.setValue("share/album", self.sh_album.text().strip() or "Astro")
        if hasattr(self.main, "teilen"):
            self.main.teilen.apply_settings()
        self.main.bxt_tab.rc_row.set_path(self.rc.path(), emit=False)
        s.setValue("rules/night_hour", self.night.value())
        s.setValue("rules/scan_on_start", self.scan.isChecked())
        self.accept()
