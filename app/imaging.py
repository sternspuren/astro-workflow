# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Laden und Strecken von Astro-Bildern (FITS, XISF, TIFF) für die Schwarz-Weiß-Ansicht."""
from __future__ import annotations

from i18n import _

import os
from dataclasses import dataclass, field

import numpy as np

IMAGE_EXTENSIONS = (".fit", ".fits", ".fts", ".xisf", ".tif", ".tiff")

# Header-Schlüssel, die im Betrachter angezeigt werden (Reihenfolge = Anzeige)
INFO_KEYS = [
    ("DATE-OBS", "Aufnahme"),
    ("EXPTIME", _("Belichtung [s]")),
    ("EXPOSURE", _("Belichtung [s]")),
    ("FILTER", "Filter"),
    ("GAIN", "Gain"),
    ("CCD-TEMP", _("Sensor-Temp. [°C]")),
    ("OBJECT", "Objekt"),
    ("INSTRUME", "Kamera"),
    ("TELESCOP", "Teleskop"),
    ("BAYERPAT", "Bayer-Matrix"),
]


def is_image_file(name: str) -> bool:
    return name.lower().endswith(IMAGE_EXTENSIONS) and not name.startswith("._")


def list_images(folder: str) -> list[str]:
    try:
        names = sorted(n for n in os.listdir(folder) if is_image_file(n))
    except OSError:
        return []
    return [os.path.join(folder, n) for n in names if os.path.isfile(os.path.join(folder, n))]


@dataclass
class LoadedImage:
    path: str
    mono: np.ndarray            # 2D float32, Werte grob in [0, 1]
    width: int                  # Originalbreite
    height: int                 # Originalhöhe
    channels: int
    header: dict = field(default_factory=dict)
    binned: bool = False        # True, wenn Bayer-Daten für die Anzeige 2×2 zusammengefasst wurden
    median: float = 0.0
    mad: float = 0.0


def _normalize(data: np.ndarray) -> np.ndarray:
    if np.issubdtype(data.dtype, np.integer):
        info = np.iinfo(data.dtype)
        d = data.astype(np.float32)
        if info.min < 0:          # z. B. int16 mit BZERO nicht angewendet
            d -= info.min
            return d / float(info.max - info.min)
        return d / float(info.max)
    d = data.astype(np.float32, copy=False)
    d = np.nan_to_num(d, nan=0.0, posinf=0.0, neginf=0.0)
    mx = float(d.max()) if d.size else 1.0
    mn = float(d.min()) if d.size else 0.0
    if mn < 0.0 or mx > 1.0:
        rng = mx - mn if mx > mn else 1.0
        d = (d - mn) / rng
    return d


def _read_fits(path: str):
    from astropy.io import fits
    with fits.open(path, memmap=False) as hdul:
        for hdu in hdul:
            if hdu.data is not None and getattr(hdu.data, "ndim", 0) >= 2:
                data = np.asarray(hdu.data)
                header = {k: hdu.header[k] for k in hdu.header.keys() if k}
                # Kanäle in FITS stehen vorn: (C, H, W) -> (H, W, C)
                if data.ndim == 3:
                    data = np.moveaxis(data, 0, -1)
                return data, header
    raise ValueError(_("Keine Bilddaten in der FITS-Datei gefunden"))


def _read_xisf(path: str):
    from xisf import XISF
    x = XISF(path)
    data = np.asarray(x.read_image(0))          # (H, W, C)
    header = {}
    try:
        meta = x.get_images_metadata()[0]
        for key, entries in meta.get("FITSKeywords", {}).items():
            if entries:
                header[key] = entries[0].get("value", "")
    except Exception:
        pass
    return data, header


def _read_tiff(path: str):
    import tifffile
    data = np.asarray(tifffile.imread(path))
    return data, {}


def load_image(path: str) -> LoadedImage:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".fit", ".fits", ".fts"):
        data, header = _read_fits(path)
    elif ext == ".xisf":
        data, header = _read_xisf(path)
    elif ext in (".tif", ".tiff"):
        data, header = _read_tiff(path)
    else:
        raise ValueError(_("Format {0} wird nicht unterstützt").format(ext))

    if data.ndim == 3 and data.shape[-1] == 1:
        data = data[..., 0]
    height, width = data.shape[:2]
    channels = 1 if data.ndim == 2 else data.shape[-1]

    d = _normalize(data)
    if d.ndim == 3:
        d = d[..., :3].mean(axis=-1)

    binned = False
    bayer = str(header.get("BAYERPAT", "")).strip()
    if d.ndim == 2 and channels == 1 and bayer:
        # Rohdaten einer Farbkamera: 2×2 mitteln, damit kein Schachbrettmuster sichtbar ist
        h2, w2 = (d.shape[0] // 2) * 2, (d.shape[1] // 2) * 2
        d = d[:h2, :w2].reshape(h2 // 2, 2, w2 // 2, 2).mean(axis=(1, 3))
        binned = True

    d = np.ascontiguousarray(d, dtype=np.float32)
    step = max(1, int(np.sqrt(d.size / 250_000)))
    sample = d[::step, ::step]
    med = float(np.median(sample))
    mad = float(np.median(np.abs(sample - med)))
    return LoadedImage(path, d, width, height, channels, header, binned, med, mad)


# ---------------------------------------------------------------------------------
# Auto-Stretch nach dem Vorbild der PixInsight-ScreenTransferFunction
# ---------------------------------------------------------------------------------
SHADOWS_CLIP = -2.8
TARGET_BACKGROUND = 0.25


def mtf(m: float, x):
    """Midtones Transfer Function."""
    return ((m - 1.0) * x) / ((2.0 * m - 1.0) * x - m)


def stf_params(median: float, mad: float) -> tuple[float, float]:
    """Gibt (Schattenclip c0, Mitteltonwert m) zurück."""
    madn = 1.4826 * mad
    c0 = median + SHADOWS_CLIP * madn if madn > 0 else 0.0
    c0 = float(min(max(c0, 0.0), 1.0))
    x = median - c0
    if x <= 0:
        return c0, 0.5
    m = float(mtf(TARGET_BACKGROUND, x))
    return c0, float(min(max(m, 1e-6), 1.0 - 1e-6))


def stretch_to_uint8(mono: np.ndarray, c0: float, m: float) -> np.ndarray:
    scale = 1.0 / (1.0 - c0) if c0 < 1.0 else 1.0
    y = (mono - c0) * scale
    np.clip(y, 0.0, 1.0, out=y)
    # MTF über eine Tabelle (schneller als elementweise Division auf großen Bildern)
    lut_x = np.linspace(0.0, 1.0, 65536, dtype=np.float64)
    lut = np.clip(mtf(m, lut_x) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    idx = (y * 65535.0).astype(np.uint32)
    return lut[idx]


def header_summary(img: LoadedImage) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    seen_labels = set()
    for key, label in INFO_KEYS:
        if key in img.header and label not in seen_labels:
            val = img.header[key]
            if isinstance(val, float):
                val = f"{val:g}"
            rows.append((_(label), str(val)))
            seen_labels.add(label)
    size = f"{img.width} × {img.height}"
    if img.channels > 1:
        size += _(", {0} Kanäle").format(img.channels)
    rows.insert(0, (_("Größe"), size))
    rows.append((_("Hintergrund (Median)"), f"{img.median * 100:.3f} %"))
    rows.append((_("Rauschen (MAD)"), f"{img.mad * 100:.4f} %"))
    if img.binned:
        rows.append((_("Anzeige"), _("Farbrohdaten, 2×2 gemittelt")))
    return rows


# ---------------------------------------------------------------------------------
# Sternmessung: Anzahl, FWHM, Exzentrizität
# ---------------------------------------------------------------------------------
_TRUNC_LEVEL = 0.1
# Varianzanteil einer 2D-Gauß-Verteilung innerhalb der Kontur bei 10 % des Maximums
_TRUNC_FACTOR = 1.0 - (-np.log(_TRUNC_LEVEL) * _TRUNC_LEVEL) / (1.0 - _TRUNC_LEVEL)


def _background_map(d: np.ndarray):
    from scipy import ndimage as ndi
    h, w = d.shape
    bs = 32 if min(h, w) >= 256 else 16
    hb, wb = max(1, h // bs), max(1, w // bs)
    blocks = d[:hb * bs, :wb * bs].reshape(hb, bs, wb, bs).transpose(0, 2, 1, 3).reshape(hb, wb, -1)
    bmed = np.median(blocks, axis=2)
    if min(hb, wb) >= 3:
        bmed = ndi.median_filter(bmed, 3, mode="nearest")
    bkg = ndi.zoom(bmed, (h / hb, w / wb), order=1, mode="nearest", grid_mode=True)
    out = np.empty_like(d)
    hh, ww = min(h, bkg.shape[0]), min(w, bkg.shape[1])
    out[:hh, :ww] = bkg[:hh, :ww]
    if hh < h:
        out[hh:, :] = out[hh - 1:hh, :]
    if ww < w:
        out[:, ww:] = out[:, ww - 1:ww]
    return out


STATS_VERSION = 2


def _axis_ratio(p: np.ndarray, level: float) -> float:
    from scipy import ndimage as ndi
    R = p.shape[0] // 2
    yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
    mask = p >= level * p[R, R]
    lab, _x = ndi.label(mask)
    mask = lab == lab[R, R]
    w = np.where(mask, p, 0.0)
    t = w.sum()
    if t <= 0:
        return float("nan")
    cx, cy = (w * xx).sum() / t, (w * yy).sum() / t
    vxx = (w * (xx - cx) ** 2).sum() / t
    vyy = (w * (yy - cy) ** 2).sum() / t
    vxy = (w * (xx - cx) * (yy - cy)).sum() / t
    tr, det = vxx + vyy, vxx * vyy - vxy * vxy
    disc = max(tr * tr / 4 - det, 0.0) ** 0.5
    l1, l2 = tr / 2 + disc, tr / 2 - disc
    return float(np.sqrt(l1 / l2)) if l2 > 0 else float("nan")


def _secondary_peak(p: np.ndarray) -> float:
    """Höhe des zweithöchsten Maximums im gemittelten Stern relativ zum Hauptmaximum."""
    from scipy import ndimage as ndi
    R = p.shape[0] // 2
    yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
    sm = ndi.gaussian_filter(p, 0.7)
    mx = sm == ndi.maximum_filter(sm, size=3)
    dist = np.hypot(yy, xx)
    cand = sm[mx & (dist >= 2.5) & (dist <= 10)]
    return float(cand.max() / sm[R, R]) if cand.size and sm[R, R] > 0 else 0.0


def measure_stars(img: LoadedImage, max_stars: int = 400) -> dict:
    """Misst Sternzahl, FWHM, Exzentrizität, Form des gemittelten Sterns und Signal."""
    from scipy import ndimage as ndi
    d = img.mono
    r = d - _background_map(d)
    step = max(1, int(np.sqrt(r.size / 250_000)))
    s = r[::step, ::step]
    noise = 1.4826 * float(np.median(np.abs(s - np.median(s)))) or 1e-6
    sm = ndi.gaussian_filter(r, 1.0)
    ss = sm[::step, ::step]
    sig_s = 1.4826 * float(np.median(np.abs(ss - np.median(ss)))) or 1e-6

    peaks = (sm == ndi.maximum_filter(sm, size=7)) & (sm > 5.0 * sig_s)
    B = 13
    peaks[:B, :] = peaks[-B:, :] = False
    peaks[:, :B] = peaks[:, -B:] = False
    ys, xs = np.nonzero(peaks)
    # Hot Pixel / kosmische Treffer: viel spitzer als jeder echte Stern
    if len(ys):
        real = r[ys, xs] < 4.0 * sm[ys, xs]
        ys, xs = ys[real], xs[real]
    n_stars = int(len(ys))

    fwhms, eccs, snrs = [], [], []
    psf_sum = np.zeros((25, 25))
    psf_n = 0
    if n_stars:
        dmax = float(d.max())
        order = np.argsort(sm[ys, xs])[::-1]
        R = 8
        yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
        aper = np.hypot(yy, xx) <= R
        used = 0
        for k in order:
            if used >= max_stars and psf_n >= 150:
                break
            y, x = int(ys[k]), int(xs[k])
            if d[y, x] >= 0.95 * dmax:          # gesättigte Sterne nicht vermessen
                continue
            # auf das hellste Pixel zentrieren
            sub = r[y - 2:y + 3, x - 2:x + 3]
            dy, dx = np.unravel_index(int(np.argmax(sub)), sub.shape)
            y, x = y + dy - 2, x + dx - 2
            big = r[y - 12:y + 13, x - 12:x + 13]
            if big.shape != (25, 25):
                continue
            border = np.concatenate([big[0], big[-1], big[1:-1, 0], big[1:-1, -1]])
            big = big - np.median(border)
            peak = big[12, 12]
            if peak <= 0:
                continue
            if psf_n < 150:
                psf_sum += big / peak
                psf_n += 1
                if len(snrs) < 100:
                    cut0 = big[12 - R:12 + R + 1, 12 - R:12 + R + 1]
                    snrs.append(float(cut0[aper].sum()) / (noise * np.sqrt(aper.sum())))
            if used >= max_stars:
                continue
            cut = big[12 - R:12 + R + 1, 12 - R:12 + R + 1]
            mask = cut >= _TRUNC_LEVEL * peak
            lab, _x = ndi.label(mask)
            mask = lab == lab[R, R]
            if mask.sum() < 4 or mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any():
                continue                          # zu groß oder mit Nachbar verschmolzen
            wgt = np.where(mask, cut, 0.0)
            tot = wgt.sum()
            cx = (wgt * xx).sum() / tot
            cy = (wgt * yy).sum() / tot
            vxx = (wgt * (xx - cx) ** 2).sum() / tot / _TRUNC_FACTOR
            vyy = (wgt * (yy - cy) ** 2).sum() / tot / _TRUNC_FACTOR
            vxy = (wgt * (xx - cx) * (yy - cy)).sum() / tot / _TRUNC_FACTOR
            tr, det = vxx + vyy, vxx * vyy - vxy * vxy
            disc = max(tr * tr / 4 - det, 0.0) ** 0.5
            l1, l2 = tr / 2 + disc, tr / 2 - disc
            if l2 <= 0:
                continue
            fwhms.append(2.3548 * np.sqrt((l1 + l2) / 2))
            eccs.append(np.sqrt(max(0.0, 1 - l2 / l1)))
            used += 1

    elong = elong_wide = double = float("nan")
    if psf_n >= 10:
        psf = psf_sum / psf_n
        elong = _axis_ratio(psf, 0.10)
        elong_wide = _axis_ratio(psf, 0.05)
        double = _secondary_peak(psf)

    scale = 2.0 if img.binned else 1.0
    return {
        "v": STATS_VERSION,
        "stars": n_stars,
        "fwhm": float(np.median(fwhms)) * scale if fwhms else float("nan"),
        "ecc": float(np.median(eccs)) if eccs else float("nan"),
        "elong": float(np.nanmax([elong, elong_wide])) if psf_n >= 10 else float("nan"),
        "trail": elong_wide,
        "double": double,
        "snr": float(np.median(snrs)) if snrs else float("nan"),
        "background": img.median,
        "noise": noise,
        "measured": len(fwhms),
    }
