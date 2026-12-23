# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Siril im Hintergrund: Skripte erzeugen und mit siril-cli ausführen.

* prep_script  – Lights einer Nacht kalibrieren (Darks, Flats, Flat-Darks/Bias) und debayern
* stack_script – kalibrierte (BXT-)Bilder einer oder mehrerer Nächte ausrichten und stacken

Siril arbeitet in einem eigenen Arbeitsordner (wird danach entfernt). Die Lights werden per
»link« nur verknüpft, nicht kopiert. Danach benennt die App die Ergebnisse wieder nach den
Originalen (über DATE-OBS), damit Aussortieren und »durch BXT gerettet« weiter funktionieren.
"""
from __future__ import annotations

from i18n import _
import plat

import glob
import os
import re
import shutil
import subprocess

from PySide6.QtCore import QObject, QProcess, Signal

import imaging
import ingest

MIN_VERSION = "1.4.0"
find_siril = plat.find_siril


def version(path: str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
        m = re.search(r"siril\s+(\d+\.\d+(?:\.\d+)?\S*)", out.stdout + out.stderr, re.I)
        return m.group(1) if m else ""
    except Exception:
        return ""


def q(path: str) -> str:
    """Pfad als eigenes Argument (cd): Anführungszeichen schützen Leerzeichen."""
    return '"' + path + '"'


def opt(name: str, value: str) -> str:
    """Option mit Pfad: Siril erwartet die Anführungszeichen um die ganze Angabe – "-out=/pfad mit leerzeichen"."""
    return f'"-{name}={value}"'


# ---------------------------------------------------------------------------------
# Was gehört zur Nacht?
# ---------------------------------------------------------------------------------
def is_cfa(path: str) -> bool:
    try:
        from astropy.io import fits
        h = fits.getheader(path)
        return bool(str(h.get("BAYERPAT", "")).strip()) and int(h.get("NAXIS", 2)) == 2
    except Exception:
        return False


def calibration_sources(lights_dir: str, calib_root: str, night_hour: int) -> dict:
    """Flats, Flat-Darks bzw. Bias und Darks passend zu den Lights eines Ordners."""
    import kalib
    files = imaging.list_images(lights_dir)
    out = {"lights": files, "cfa": False, "seestar": False, "flats": "", "flatdarks": "", "bias": "",
           "darks": "", "notes": []}
    if not files:
        return out
    f0 = ingest.describe(files[0], night_hour)
    out["cfa"] = is_cfa(files[0])
    out["seestar"] = "seestar" in f0.device
    if out["seestar"]:
        out["notes"].append(_("seestar: nur debayern, keine kalibrierung"))
        return out
    night_dir = os.path.dirname(lights_dir)
    fslug = ingest.slug(f0.filter) if f0.filter else "ohne-filter"
    cam = f0.camera_slug or f0.device_slug
    fd = os.path.join(night_dir, f"flats_{fslug}")
    if not os.path.isdir(fd):
        alt = os.path.join(calib_root, cam, "flats", os.path.basename(night_dir), f"flats_{fslug}")
        fd = alt if os.path.isdir(alt) else ""
    if fd and imaging.list_images(fd):
        out["flats"] = fd
    fdd = os.path.join(night_dir, f"flatdarks_{fslug}")
    if os.path.isdir(fdd) and imaging.list_images(fdd):
        out["flatdarks"] = fdd
    else:
        bias = [b for b in kalib.library_sets(calib_root, cam, "bias")
                if kalib._same(b["gain"], f0.gain) and kalib._same(b["offset"], f0.offset)
                and b["mode"] == f0.readout and b["bin"] == f0.binning]
        if bias:
            out["bias"] = max(bias, key=lambda b: b["count"])["path"]
    temps = [f.temp for f in (ingest.describe(p, night_hour) for p in files[:5]) if f.temp is not None]
    temp = sorted(temps)[len(temps) // 2] if temps else None
    darks = [d for d in kalib.library_sets(calib_root, cam, "darks")
             if kalib._same(d["gain"], f0.gain) and kalib._same(d["offset"], f0.offset)
             and d["mode"] == f0.readout and d["bin"] == f0.binning and kalib._same(d["exp"], f0.exptime, 0.05)]
    if darks:
        best = min(darks, key=lambda d: abs((d["temp"] or 0) - (temp or 0)) if temp is not None else 0)
        if temp is None or best["temp"] is None or abs(best["temp"] - temp) <= kalib.TEMP_WARN:
            out["darks"] = best["path"]
    for k, label in (("flats", "flats"), ("darks", "darks")):
        if not out[k]:
            out["notes"].append(_("ohne {0}").format(label))
    return out


# ---------------------------------------------------------------------------------
# Skripte
# ---------------------------------------------------------------------------------
def _master(lines: list[str], src: str, work: str, name: str, how: str, calib: str = "") -> None:
    lines += [f"cd {q(src)}", f"link {name} {opt('out', work)}", f"cd {q(work)}"]
    if calib:
        lines.append(f"calibrate {name} -bias={calib}")
        name = "pp_" + name
    lines.append(f"stack {name} rej 3 3 {how} -out=master_{name.replace('pp_', '')}")


def prep_script(src: dict, work: str) -> str:
    """Kalibrieren und debayern der Lights einer Nacht. Ergebnis: <work>/pp_light_*.fit"""
    L = [f"requires {MIN_VERSION}", "setext fit", "set16bits"]
    if src["seestar"]:
        # Seestar: Gerät liefert unkalibrierte Lights ohne Darks/Flats – nur debayern
        L += [f"cd {q(os.path.dirname(src['lights'][0]))}", f"convert light -debayer {opt('out', work)}",
              f"cd {q(work)}"]
        return "\n".join(L) + "\n"
    flat_ref = ""
    if src["flats"]:
        offset = ""
        if src["flatdarks"]:
            _master(L, src["flatdarks"], work, "flatdark", "-nonorm")
            offset = "master_flatdark"
        elif src["bias"]:
            _master(L, src["bias"], work, "bias", "-nonorm")
            offset = "master_bias"
        _master(L, src["flats"], work, "flat", "-norm=mul", calib=offset)
        flat_ref = "master_flat"
    dark_ref = ""
    if src["darks"]:
        _master(L, src["darks"], work, "dark", "-nonorm")
        dark_ref = "master_dark"
    L += [f"cd {q(os.path.dirname(src['lights'][0]))}", f"link light {opt('out', work)}", f"cd {q(work)}"]
    cal = "calibrate light"
    if dark_ref:
        cal += f" -dark={dark_ref} -cc=dark"
    if flat_ref:
        cal += f" -flat={flat_ref}"
    if src["cfa"]:
        cal += " -cfa -equalize_cfa -debayer"
    L.append(cal)
    return "\n".join(L) + "\n"


def stack_script(folders: list[str], work: str, out_file: str, opts: dict) -> str:
    """Alle Bilder der Ordner zu einer Sequenz verknüpfen, ausrichten, stacken."""
    L = [f"requires {MIN_VERSION}", "setext fit"]
    start = 1
    for d in folders:
        n = len(imaging.list_images(d))
        if not n:
            continue
        L += [f"cd {q(d)}", f"link img -start={start} {opt('out', work)}"]
        start += n
    L.append(f"cd {q(work)}")
    L.append("register img -2pass")
    L.append(f"seqapplyreg img -framing={opts.get('framing', 'min')}")
    rej = opts.get("rejection", "w")
    weight = f" -weight={opts['weight']}" if opts.get("weight") else ""
    rgb = " -rgb_equal" if opts.get("color") else ""
    L.append(f"stack r_img rej {rej} 3 3 -norm=addscale -output_norm{rgb}{weight} -32b {opt('out', out_file)}")
    return "\n".join(L) + "\n"


def rename_by_date(work_glob: str, originals: list[str], dst_dir: str) -> int:
    """Siril-Ausgaben (pp_light_00001.fit …) unter den Originalnamen in dst_dir ablegen."""
    from astropy.io import fits
    by_date, order = {}, []
    for p in originals:
        try:
            d = str(fits.getheader(p).get("DATE-OBS", ""))
        except Exception:
            d = ""
        by_date[d] = os.path.splitext(os.path.basename(p))[0]
        order.append(os.path.splitext(os.path.basename(p))[0])
    os.makedirs(dst_dir, exist_ok=True)
    n = 0
    for i, f in enumerate(sorted(glob.glob(work_glob))):
        try:
            d = str(fits.getheader(f).get("DATE-OBS", ""))
        except Exception:
            d = ""
        name = by_date.get(d) or (order[i] if i < len(order) else os.path.basename(f))
        shutil.move(f, os.path.join(dst_dir, name + ".fit"))
        n += 1
    return n


# ---------------------------------------------------------------------------------
# Ausführen
# ---------------------------------------------------------------------------------
class SirilRun(QObject):
    """Führt ein Skript mit siril-cli aus und meldet Fortschritt und Ende."""
    line = Signal(str)
    raw = Signal(str)                                 # jede Zeile, auch Befehlszeilen
    progress = Signal(int)           # 0–100, -1 = unbekannt
    finished = Signal(bool, str)     # ok, letzte Meldung

    def __init__(self, exe: str, script: str, work: str, parent=None):
        super().__init__(parent)
        self.exe, self.script, self.work = exe, script, work
        self.proc = None
        self.last = ""
        self.errors = []
        self.success = False
        self.cancelled = False

    def start(self):
        os.makedirs(self.work, exist_ok=True)
        path = os.path.join(self.work, "astro-workflow.ssf")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.script)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._done)
        self.proc.errorOccurred.connect(self._error)
        self.proc.setWorkingDirectory(self.work)
        self.proc.start(self.exe, ["-d", self.work, "-s", path])

    def cancel(self):
        self.cancelled = True
        if self.proc is not None:
            self.proc.kill()

    def _read(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        try:
            with open(os.path.join(self.work, "siril.log"), "a", encoding="utf-8") as fh:
                fh.write(data)
        except OSError:
            pass
        for raw in data.splitlines():
            s = raw.strip()
            if not s:
                continue
            m = re.match(r"progress:\s*([\d.]+)%?", s, re.I)
            if m:
                v = float(m.group(1))
                self.progress.emit(int(v * 100 if v <= 1.0 else v))
                continue
            s = re.sub(r"^(log|status):\s*", "", s, flags=re.I)
            self.raw.emit(s)
            if re.match(r"^\d+: running command|^HDU \d", s):
                continue
            if re.search(r"\b0 (fehlgeschlagen|failed)", s, re.I):
                pass                                           # »… 0 fehlgeschlagen« ist eine Erfolgsmeldung
            elif re.search(r"reading sequence failed, file cannot be opened", s, re.I):
                pass                                           # Siril sucht erst »img.seq«, findet dann »img_.seq« – harmlos
            elif re.search(r"^(fehler|error)\b|fehler in zeile|error in line|script-ausführung fehlgeschlagen|"
                           r"script-ausf.{1,2}hrung fehlgeschlagen|script execution failed|nicht gefunden|not found|cannot|could not|kann nicht|"
                           r"konnte nicht", s, re.I):
                self.errors.append(s)
            if re.search(r"script-ausf.{1,2}hrung erfolgreich|script execution finished successfully", s, re.I):
                self.success = True
            self.last = s
            self.line.emit(s)

    def _error(self, _e):
        if self.proc is not None and self.proc.state() == QProcess.NotRunning:
            self.errors.append(_("siril konnte nicht gestartet werden: {0}").format(self.proc.errorString()))

    def _done(self, code, _status):
        ok = code == 0 and not self.cancelled and (self.success or not self.errors)
        # die aussagekräftigste Meldung: die erste echte Fehlerursache, nicht »Script-Ausführung fehlgeschlagen«
        causes = [e for e in self.errors if not re.search(r"script|batch|ungültige argumente|invalid argument",
                                                          e, re.I)]
        msg = "abgebrochen" if self.cancelled else ((causes or self.errors or [self.last])[0] if not ok else self.last)
        if not ok and not self.cancelled:
            msg += _("  (komplette ausgabe: {0})").format(os.path.join(self.work, 'siril.log'))
        self.finished.emit(ok, msg)
