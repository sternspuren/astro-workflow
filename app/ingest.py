# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""holen: Aufnahmen erkennen, gruppieren und ins Archiv einsortieren."""
from __future__ import annotations

from i18n import _

import datetime as dt
import os
import re
import shutil
from dataclasses import dataclass, field

import numpy as np

FITS_EXT = (".fit", ".fits", ".fts")
XISF_EXT = (".xisf",)
IMAGE_EXT = FITS_EXT + XISF_EXT
OBJECTS_DIR = "10_objekte"
CALIB_DIR = "20_kalibrierung"

KIND_LABEL = {"light": "light", "dark": "dark", "flat": "flat", "bias": "bias",
              "flatdark": "flat-dark", "unknown": "unbekannt"}


# ---------------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------------
def slug(text: str) -> str:
    t = (text or "").strip().lower()
    t = t.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t or "ohne-name"


def match_key(text: str) -> str:
    """Schlüssel zum Wiedererkennen von Objektnamen: »NGC 2264«, »ngc-2264«, »NGC2264« → ngc2264."""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _first(h: dict, *keys, default=None):
    for k in keys:
        if k in h and h[k] not in (None, ""):
            return h[k]
    return default


def _num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _parse_time(s) -> dt.datetime | None:
    if not s:
        return None
    s = str(s).strip().replace("Z", "")
    m = re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2}):(\d{2})(\.\d+)?", s)
    if not m:
        m2 = re.match(r"(\d{4}-\d{2}-\d{2})$", s)
        return dt.datetime.fromisoformat(m2.group(1)) if m2 else None
    return dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}")


def read_header(path: str) -> dict:
    ext = os.path.splitext(path)[1].lower()
    if ext in FITS_EXT:
        from astropy.io import fits
        with fits.open(path, memmap=False, lazy_load_hdus=True) as hdul:
            h = hdul[0].header
            return {k: h[k] for k in h.keys() if k and k not in ("COMMENT", "HISTORY")}
    if ext in XISF_EXT:
        from xisf import XISF
        meta = XISF(path).get_images_metadata()[0]
        out = {}
        for key, entries in meta.get("FITSKeywords", {}).items():
            if entries:
                out[key] = entries[0].get("value", "")
        return out
    return {}


# ---------------------------------------------------------------------------------
# Ein einzelnes Bild
# ---------------------------------------------------------------------------------
@dataclass
class Frame:
    path: str
    size: int
    kind: str = "unknown"
    obj: str = ""
    device: str = ""          # Anzeige, z. B. »sv535 · atr2600c«
    device_slug: str = ""     # Ordnername, z. B. »sv535-atr2600c«
    camera: str = ""
    camera_slug: str = ""
    filter: str = ""
    exptime: float | None = None
    gain: float | None = None
    offset: float | None = None
    temp: float | None = None
    settemp: float | None = None
    binning: int = 1
    readout: str = ""         # »lcg« / »hcg« / ""
    night: str = ""           # Datum des Abends, JJJJ-MM-TT
    software: str = ""
    dateobs: str = ""         # Aufnahmezeitpunkt – Grundlage der Dublettenprüfung
    error: str = ""

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


def _kind(h: dict, name: str) -> str:
    t = str(_first(h, "IMAGETYP", "FRAMETYP", "FRAME", default="")).lower()
    if not t:
        n = name.lower()
        for key in ("flatdark", "darkflat", "dark_flat", "flat_dark"):
            if key in n:
                return "flatdark"
        for key, kind in (("bias", "bias"), ("offset", "bias"), ("dark", "dark"), ("flat", "flat"), ("light", "light")):
            if n.startswith(key) or f"_{key}_" in n:
                return kind
        return "light" if _first(h, "OBJECT") and _num(_first(h, "EXPTIME", "EXPOSURE")) else "unknown"
    if "flat" in t and "dark" in t:
        return "flatdark"
    if "bias" in t or "offset" in t or "zero" in t:
        return "bias"
    if "dark" in t:
        return "dark"
    if "flat" in t:
        return "flat"
    if "light" in t or "object" in t or "science" in t:
        return "light"
    return "unknown"


def _device(h: dict) -> tuple[str, str, str, str]:
    creator = str(_first(h, "CREATOR", "SWCREATE", "PROGRAM", default=""))
    tel = str(_first(h, "TELESCOP", "TELESCOPE", default="")).strip()
    cam = str(_first(h, "INSTRUME", "CAMERA", default="")).strip()
    m = re.search(r"(?i)\b(s30\s*pro|s30|s50)\b", f"{creator} {tel} {cam}")
    if "seestar" in f"{creator} {tel} {cam}".lower() or m:
        # Seestar schreibt den Namen je nach Firmware unterschiedlich ("ZWO Seestar S30 Pro", "S30 Pro", …)
        model = re.sub(r"\s+", " ", m.group(1)).lower() if m else ""
        name = f"seestar {model}".strip()
        return name, slug(name), name, slug(name)
    tel = tel.split("_")[0].strip()
    cam = re.sub(r"(?i)^(zwo|qhy|touptek|player\s*one|svbony)\s+", "", cam).strip()
    if cam.upper() == "TELE":          # Dwarf schreibt CAMERA=TELE
        cam = ""
    if tel and cam and tel.lower() != cam.lower():
        disp = f"{tel} · {cam}".lower()
        return disp, slug(f"{tel}-{cam}"), cam.lower(), slug(cam)
    one = cam or tel or _("unbekanntes gerät")
    return one.lower(), slug(one), one.lower(), slug(one)


def _night(h: dict, night_hour: int) -> str:
    local = _parse_time(_first(h, "DATE-LOC"))
    if local is None:
        utc = _parse_time(_first(h, "DATE-OBS", "DATE"))
        if utc is None:
            return ""
        lon = _num(_first(h, "SITELONG", "LONG-OBS", "OBSGEO-L"))
        if lon is not None and -180 <= lon <= 360:
            if lon > 180:
                lon -= 360
            local = utc + dt.timedelta(hours=lon / 15.0)          # mittlere Ortszeit
        else:
            local = utc.replace(tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None)
    return (local - dt.timedelta(hours=night_hour)).date().isoformat()


def describe(path: str, night_hour: int = 12) -> Frame:
    f = Frame(path=path, size=os.path.getsize(path))
    try:
        h = read_header(path)
    except Exception as e:
        f.error = _("kopf nicht lesbar: {0}").format(e)
        return f
    name = os.path.basename(path)
    f.kind = _kind(h, name)
    f.obj = str(_first(h, "OBJECT", default="")).strip()
    f.device, f.device_slug, f.camera, f.camera_slug = _device(h)
    f.filter = str(_first(h, "FILTER", "FILTERS", default="")).strip()
    f.exptime = _num(_first(h, "EXPTIME", "EXPOSURE"))
    f.gain = _num(_first(h, "GAIN", "EGAIN"))
    f.offset = _num(_first(h, "OFFSET", "BLKLEVEL"))
    f.temp = _num(_first(h, "CCD-TEMP", "CCD_TEMP", "SENSOR-TEMP", "DET-TEMP", "TEMPERAT"))
    f.settemp = _num(_first(h, "SET-TEMP", "SET_TEMP"))
    f.binning = int(_num(_first(h, "XBINNING", "BINNING", "CCDXBIN"), 1) or 1)
    ro = str(_first(h, "READOUTM", default="")).lower()
    if "high" in ro or "hcg" in ro or re.search(r"(^|_)hcg(_|$)", name.lower()):
        f.readout = "hcg"
    elif "low" in ro or "lcg" in ro or re.search(r"(^|_)lcg(_|$)", name.lower()):
        f.readout = "lcg"
    f.night = _night(h, night_hour)
    f.software = str(_first(h, "SWCREATE", "CREATOR", "PROGRAM", "ORIGIN", default="")).strip()
    f.dateobs = str(_first(h, "DATE-OBS", "DATE_OBS", "DATE-BEG", default="")).strip()
    return f


def zero_fraction(path: str) -> float | None:
    """Anteil der Pixel mit Wert 0 – hoher Wert bei Darks/Bias = Offset zu niedrig."""
    try:
        from astropy.io import fits
        with fits.open(path, memmap=False) as hdul:
            data = hdul[0].data
            if data is None:
                return None
            sample = np.asarray(data[::4, ::4]) if data.ndim == 2 else np.asarray(data[..., ::4, ::4])
            return float((sample == 0).mean())
    except Exception:
        return None


# ---------------------------------------------------------------------------------
# Gruppen
# ---------------------------------------------------------------------------------
def _fmt(v, nd=0):
    if v is None:
        return "?"
    s = f"{v:.{nd}f}"
    return s.replace(".", ",") if nd else s


def exp_text(e):
    if e is None:
        return "?"
    if e >= 1:
        return f"{e:g} s".replace(".", ",")
    return f"{e:.2f} s".replace(".", ",")


@dataclass
class Group:
    kind: str
    device: str
    device_slug: str
    camera: str
    camera_slug: str
    night: str
    filter: str
    exptime: float | None
    gain: float | None
    offset: float | None
    binning: int
    readout: str
    temp: float | None
    obj: str = ""
    frames: list = field(default_factory=list)
    dups: list = field(default_factory=list)   # (Frame, wo es schon liegt)
    target: str = ""          # Objekt-Slug, »__calib__«, »__skip__«
    hints: list = field(default_factory=list)
    note: str = ""            # z. B. »»bias« mit 0,7 s → als flat-dark erkannt«

    @property
    def count(self):
        return len(self.frames)

    @property
    def size(self):
        return sum(f.size for f in self.frames)

    def type_text(self) -> str:
        t = KIND_LABEL.get(self.kind, self.kind)
        if self.kind in ("dark", "flatdark"):
            t += f" · {exp_text(self.exptime)}"
        if self.filter and self.kind in ("light", "flat", "flatdark"):
            t += f" · {self.filter.lower()}"
        elif self.kind == "light":
            t += _(" · ohne filter")
        return t

    def params_text(self) -> str:
        parts = []
        if self.gain is not None:
            parts.append(f"gain {_fmt(self.gain)}")
        if self.offset is not None:
            parts.append(f"offset {_fmt(self.offset)}")
        if self.readout:
            parts.append(self.readout)
        if self.temp is not None:
            parts.append(f"{_fmt(self.temp)} °c")
        if self.binning and self.binning != 1:
            parts.append(f"bin {self.binning}")
        return " · ".join(parts)

    def night_text(self) -> str:
        if not self.night:
            return "?"
        y, m, d = self.night.split("-")
        return f"{d}.{m}.{y[2:]}"


def build_groups(frames: list[Frame]) -> list[Group]:
    groups: dict[tuple, Group] = {}
    for f in frames:
        if f.error:
            continue
        temp = round(f.temp) if (f.temp is not None and f.kind in ("dark", "bias", "flatdark")) else None
        exp = round(f.exptime, 2) if f.exptime is not None else None
        if f.kind == "light":
            key = ("light", match_key(f.obj), f.device_slug, f.night, f.filter.lower(), f.gain, f.offset, f.binning, f.readout)
        elif f.kind in ("flat", "flatdark"):
            key = (f.kind, f.device_slug, f.night, f.filter.lower(), f.binning, exp if f.kind == "flatdark" else None)
        elif f.kind in ("dark", "bias"):
            key = (f.kind, f.camera_slug, f.night, exp if f.kind == "dark" else None, f.gain, f.offset, f.binning, f.readout, temp)
        else:
            key = ("unknown", f.device_slug, f.night)
        g = groups.get(key)
        if g is None:
            g = Group(f.kind, f.device, f.device_slug, f.camera, f.camera_slug, f.night, f.filter,
                      f.exptime, f.gain, f.offset, f.binning, f.readout, f.temp, f.obj)
            groups[key] = g
        g.frames.append(f)

    out = list(groups.values())
    # »Bias« mit Belichtung der Flats ist in Wahrheit ein Flat-Dark (so macht es z. B. der Flat-Assistent von NINA)
    for g in out:
        if g.kind == "bias" and (g.exptime or 0) >= 0.05:
            flats = [x for x in out if x.kind == "flat" and x.camera_slug == g.camera_slug and x.night == g.night]
            if any(x.exptime and 0.5 <= g.exptime / x.exptime <= 2.0 for x in flats):
                g.kind = "flatdark"
                g.note = _("»bias« mit {0} → als flat-dark erkannt").format(exp_text(g.exptime))
                fl = next(x for x in flats if x.exptime and 0.5 <= g.exptime / x.exptime <= 2.0)
                g.filter = g.filter or fl.filter
    order = {"light": 0, "flat": 1, "flatdark": 2, "dark": 3, "bias": 4, "unknown": 5}
    out.sort(key=lambda g: (order.get(g.kind, 9), g.night, match_key(g.obj), g.filter.lower()))
    return out


def existing_objects(archive: str) -> dict[str, str]:
    """match_key → Ordnername der Objekte, die schon im Archiv liegen."""
    import nas
    if not archive or nas.probe(archive, timeout=2.0) != nas.OK:
        return {}
    root = os.path.join(archive, OBJECTS_DIR)
    res = {}
    try:
        for d in os.listdir(root):
            if os.path.isdir(os.path.join(root, d)) and not d.startswith("."):
                res[match_key(d)] = d
    except OSError:
        pass
    return res


def assign_targets(groups: list[Group], archive: str) -> None:
    known = existing_objects(archive)
    for g in groups:
        if g.kind == "light":
            g.target = known.get(match_key(g.obj), slug(g.obj)) if g.obj else "__skip__"
        elif g.kind in ("dark", "bias", "flat", "flatdark"):
            g.target = "__calib__"
        else:
            g.target = "__skip__"


def check_groups(groups: list[Group]) -> None:
    for g in groups:
        g.hints = []
        if g.kind == "light" and not g.obj:
            g.hints.append(_("kein objektname im fits-kopf"))
        if g.kind in ("dark", "bias", "flatdark") and g.frames:
            z = zero_fraction(g.frames[0].path)
            if z is not None and z > 0.01:
                g.hints.append(_("offset {0} zu niedrig · {1:.0f} % der pixel bei 0").format(_fmt(g.offset), z * 100))
        if g.kind in ("dark", "bias"):
            st = [f.settemp for f in g.frames if f.settemp is not None]
            tt = [f.temp for f in g.frames if f.temp is not None]
            if st and tt and abs(np.median(tt) - np.median(st)) > 1.0:
                g.hints.append(_("kühlung nicht erreicht: {0} statt {1} °c").format(_fmt(np.median(tt), 1), _fmt(np.median(st))))
        if g.kind == "unknown":
            g.hints.append(_("bildtyp nicht erkannt"))


# ---------------------------------------------------------------------------------
# Ziele im Archiv
# ---------------------------------------------------------------------------------
def _num_slug(v) -> str:
    if v is None:
        return "x"
    return f"{v:g}"


def calib_folder(g: Group) -> str:
    gain = f"g{_num_slug(g.gain)}"
    off = f"o{_num_slug(g.offset)}"
    temp = f"{_num_slug(round(g.temp) if g.temp is not None else None)}c"
    parts = [gain, off] + ([g.readout] if g.readout else []) + [temp]
    if g.binning and g.binning != 1:
        parts.append(f"bin{g.binning}")
    if g.kind == "dark":
        parts.append(f"{_num_slug(g.exptime)}s")
    return "_".join(parts)


def destination(g: Group, archive: str, calib_root: str, groups: list[Group]) -> str | None:
    if g.target == "__skip__":
        return None
    session = f"{g.night or 'ohne-datum'}_{g.device_slug}"
    flt = slug(g.filter) if g.filter else "ohne-filter"
    if g.kind == "light":
        return os.path.join(archive, OBJECTS_DIR, g.target, "rohdaten", session, f"lights_{flt}")
    if g.kind in ("flat", "flatdark"):
        objs = {x.target for x in groups if x.kind == "light" and x.device_slug == g.device_slug
                and x.night == g.night and x.target not in ("__skip__", "")}
        sub = f"{'flats' if g.kind == 'flat' else 'flatdarks'}_{flt}"
        if len(objs) == 1:
            return os.path.join(archive, OBJECTS_DIR, objs.pop(), "rohdaten", session, sub)
        return os.path.join(calib_root, g.camera_slug, "flats", f"{g.night or 'ohne-datum'}_{g.device_slug}", sub)
    if g.kind == "dark":
        return os.path.join(calib_root, g.camera_slug, "darks", calib_folder(g))
    if g.kind == "bias":
        return os.path.join(calib_root, g.camera_slug, "bias", calib_folder(g))
    return None


# ---------------------------------------------------------------------------------
# Dateien finden
# ---------------------------------------------------------------------------------
def find_files(folders: list[str]) -> tuple[list[str], list[str]]:
    """(Bilddateien, sonstige Dateien) aus den Ordnern, rekursiv."""
    images, other = [], []
    for root in folders:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for n in filenames:
                if n.startswith(".") or n.startswith("._"):
                    continue
                p = os.path.join(dirpath, n)
                (images if n.lower().endswith(IMAGE_EXT) else other).append(p)
    return sorted(images), sorted(other)


def same_device(a: str, b: str) -> bool:
    try:
        probe = b
        while probe and not os.path.exists(probe):
            probe = os.path.dirname(probe)
        return os.stat(a).st_dev == os.stat(probe).st_dev
    except OSError:
        return False


def free_space(path: str) -> int | None:
    probe = path
    while probe and not os.path.exists(probe):
        probe = os.path.dirname(probe)
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None
