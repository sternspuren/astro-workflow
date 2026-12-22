# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Kanäle zusammenführen: aus mehreren Stacks eines Projekts ein Farbbild machen.

Jeder Stack ist ein *Baustein*:

* mono  – ein Kanal (L, R, G, B, Ha, OIII, SII)
* rgb   – Farbkamera mit Breitband-/IR-Cut-Filter → R, G, B
* dual  – Farbkamera mit Dualband-/LP-Filter (Seestar »LP«) → Ha (aus Rot) und OIII (aus Grün/Blau)

Die Bausteine werden per Sternmuster aufeinander ausgerichtet (Dreiecke aus hellen Sternen,
affine Abbildung – verträgt Verschiebung, Drehung, Spiegelung und einen anderen Maßstab),
auf den gemeinsamen Ausschnitt beschnitten und dann linear gemischt. Das Ergebnis ist ein
ganz normaler, noch linearer Stack – alle weiteren Schritte (Gradient, Farbe, BXT …) laufen
darauf wie bisher. Weil die Mischung linear ist, bleibt ein Gradient auch nach dem Mischen glatt.
"""
from __future__ import annotations

import itertools
import os
import re
import time

import numpy as np

from i18n import _

MONO = {"l": "L", "lum": "L", "luminance": "L", "clear": "L", "c": "L",
        "r": "R", "red": "R", "g": "G", "green": "G", "b": "B", "blue": "B",
        "ha": "Ha", "h": "Ha", "halpha": "Ha", "h-alpha": "Ha", "h_alpha": "Ha",
        "oiii": "OIII", "o3": "OIII", "o": "OIII", "o-iii": "OIII",
        "sii": "SII", "s2": "SII", "s": "SII", "s-ii": "SII"}
DUAL = ("lp", "duo", "dual", "dualband", "l-enhance", "lenhance", "l-extreme", "lextreme",
        "l-ultimate", "lultimate", "alp", "nbz", "quad", "uhs", "l-pro-nb")


# ---------------------------------------------------------------------------------
# Bausteine
# ---------------------------------------------------------------------------------
class Block:
    def __init__(self, path: str, kind: str, name: str, live: float, filt: str):
        self.path, self.kind, self.name, self.live, self.filter = path, kind, name, live, filt

    @property
    def channels(self) -> list[str]:
        return {"rgb": ["R", "G", "B"], "dual": ["Ha", "OIII"]}.get(self.kind, [self.name])

    def label(self) -> str:
        what = {"rgb": _("farbe · breitband"), "dual": _("farbe · dualband → Ha + OIII")}.get(self.kind, _("mono"))
        return f"{self.filter or self.name} – {what}"


def _norm(s: str) -> str:
    return re.sub(r"[\s_]+", "-", s.strip().lower())


def classify(path: str) -> Block | None:
    """Was steckt in diesem Stack? None für Mischungen und Unlesbares."""
    try:
        from astropy.io import fits
        h = fits.getheader(path)
    except Exception:
        return None
    if h.get("AW_MIX"):
        return None
    filt = str(h.get("FILTER", "") or "").strip()
    if not filt:                                   # Stack-Name: <projekt>_<filter>_<zeitraum>_<n>x
        parts = os.path.basename(path).split("_")
        filt = parts[1] if len(parts) > 3 else ""
    key = _norm(filt)
    live = float(h.get("LIVETIME", 0) or 0) or float(h.get("EXPTIME", 0) or 0) * float(h.get("STACKCNT", 1) or 1)
    color = int(h.get("NAXIS", 2)) == 3 and int(h.get("NAXIS3", 1)) == 3
    if color:
        return Block(path, "dual" if key in DUAL or key.startswith("lp") else "rgb", "RGB", live, filt)
    name = MONO.get(key)
    if not name:
        return None
    return Block(path, "mono", name, live, filt)


def find_blocks(stacks_dir: str) -> list[Block]:
    """Je Filter den neuesten Stack als Baustein."""
    import imaging
    if not os.path.isdir(stacks_dir):
        return []
    best: dict[tuple, Block] = {}
    for f in sorted(imaging.list_images(stacks_dir), key=os.path.getmtime):
        b = classify(f)
        if b:
            best[(b.kind, b.name, _norm(b.filter))] = b     # neuere überschreiben ältere
    order = {"rgb": 0, "dual": 1}
    mono_order = ["L", "R", "G", "B", "Ha", "OIII", "SII"]
    return sorted(best.values(), key=lambda b: (order.get(b.kind, 2), mono_order.index(b.name) if b.name in mono_order else 9))


# ---------------------------------------------------------------------------------
# Mischungen
# ---------------------------------------------------------------------------------
PRESETS = {                                      # Texte erst beim Anzeigen übersetzen: _(…)
    "rgb":      ("RGB", "drei Mono-Kanäle zu natürlichen Farben"),
    "hargb":    ("HaRGB", "RGB, Ha verstärkt die roten Nebel"),
    "rgb_nb":   ("RGB + Ha/OIII", "natürliche Farben, Ha und OIII verstärken die Nebel"),
    "sho":      ("SHO", "Hubble-Palette: SII rot, Ha grün, OIII blau"),
    "hoo":      ("HOO", "Ha rot, OIII grün und blau – fast natürlich wirkend"),
}


def available(blocks: list[Block]) -> list[str]:
    """Welche Mischungen gehen mit diesen Bausteinen? Die erste ist der Vorschlag."""
    ch = {c for b in blocks for c in b.channels}
    kinds = {b.kind for b in blocks}
    mono = {b.name for b in blocks if b.kind == "mono"}
    out = []
    has_rgb = "rgb" in kinds or {"R", "G", "B"} <= mono
    nb = {"Ha", "OIII"} & ch
    if has_rgb and nb:
        out.append("rgb_nb" if "OIII" in ch else "hargb")
    if {"R", "G", "B"} <= mono:
        out.append("rgb")
    if {"Ha", "OIII", "SII"} <= ch:
        out.append("sho")
    if {"Ha", "OIII"} <= ch:
        out.append("hoo")
    return out


def needs_mixing(blocks: list[Block]) -> bool:
    return bool(available(blocks)) and (len(blocks) > 1 or any(b.kind == "dual" for b in blocks))


def default_weights(preset: str) -> dict:
    return {"rgb_nb": {"ha": 1.0, "oiii": 0.8}, "hargb": {"ha": 1.0}}.get(preset, {})


# ---------------------------------------------------------------------------------
# Sterne finden und ausrichten
# ---------------------------------------------------------------------------------
def _lum(d: np.ndarray) -> np.ndarray:
    return d.mean(axis=0) if d.ndim == 3 else d


def find_stars(img: np.ndarray, n: int = 60) -> np.ndarray:
    """Hellste, nicht gesättigte Sterne als (x, y), hellste zuerst."""
    from scipy import ndimage as ndi
    d = np.nan_to_num(img.astype(np.float32))
    step = max(1, int(np.sqrt(d.size / 1_000_000)))          # auf ~1 MP verkleinert suchen
    s = d[::step, ::step] if step > 1 else d
    bg = ndi.median_filter(s[::8, ::8], size=7)
    bg = ndi.zoom(bg, (s.shape[0] / bg.shape[0], s.shape[1] / bg.shape[1]), order=1)[:s.shape[0], :s.shape[1]]
    r = s - bg
    sm = ndi.gaussian_filter(r, 1.2)
    sig = 1.4826 * float(np.median(np.abs(sm - np.median(sm)))) or 1e-6
    peaks = (sm == ndi.maximum_filter(sm, size=9)) & (sm > 8 * sig)
    B = 12
    peaks[:B, :] = peaks[-B:, :] = peaks[:, :B] = peaks[:, -B:] = False
    ys, xs = np.nonzero(peaks)
    if not len(ys):
        return np.zeros((0, 2))
    top = float(np.percentile(s, 99.999))
    keep = s[ys, xs] < 0.98 * top                                # gesättigte Kerne meiden
    ys, xs = ys[keep], xs[keep]
    order = np.argsort(sm[ys, xs])[::-1][: n * 2]
    pts = []
    for k in order:
        y, x = int(ys[k]), int(xs[k])
        win = r[y - 3:y + 4, x - 3:x + 4].clip(0)
        if win.shape != (7, 7) or win.sum() <= 0:
            continue
        yy, xx = np.mgrid[-3:4, -3:4]
        pts.append(((x + (win * xx).sum() / win.sum()) * step, (y + (win * yy).sum() / win.sum()) * step))
        if len(pts) >= n:
            break
    return np.array(pts, dtype=np.float64)


def _triangles(p: np.ndarray, k: int = 25):
    """Dreiecke aus den k hellsten Sternen: Invarianten und Ecken in fester Reihenfolge."""
    p = p[:k]
    inv, idx = [], []
    for tri in itertools.combinations(range(len(p)), 3):
        a, b, c = p[list(tri)]
        sides = np.array([np.hypot(*(b - c)), np.hypot(*(a - c)), np.hypot(*(a - b))])   # gegenüber a, b, c
        if sides.min() < 20:
            continue
        o = np.argsort(sides)                       # Ecke gegenüber der kürzesten Seite zuerst
        s = sides[o]
        inv.append((s[0] / s[2], s[1] / s[2]))
        idx.append(np.array(tri)[o])
    return np.array(inv), np.array(idx)


def _affine(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """2×3-Matrix, die src (x, y) auf dst abbildet (kleinste Quadrate)."""
    A = np.hstack([src, np.ones((len(src), 1))])
    M, *_r = np.linalg.lstsq(A, dst, rcond=None)
    return M.T


def match(ref: np.ndarray, pts: np.ndarray, tol: float = 3.0) -> tuple[np.ndarray, int]:
    """Abbildung von pts auf ref. Gibt Matrix (2×3) und Zahl der passenden Sterne zurück."""
    from scipy.spatial import cKDTree
    if len(ref) < 4 or len(pts) < 4:
        raise ValueError(_("zu wenige sterne zum ausrichten"))
    ri, rt = _triangles(ref)
    pi, pt = _triangles(pts)
    if not len(ri) or not len(pi):
        raise ValueError(_("zu wenige sterne zum ausrichten"))
    tree = cKDTree(ri)
    dist, nn = tree.query(pi, distance_upper_bound=0.008)
    votes: dict[tuple, int] = {}
    for j, (dd, i) in enumerate(zip(dist, nn)):
        if not np.isfinite(dd):
            continue
        for a, b in zip(pt[j], rt[i]):
            votes[(a, b)] = votes.get((a, b), 0) + 1
    pairs = sorted(votes.items(), key=lambda kv: -kv[1])
    cand, used_a, used_b = [], set(), set()
    for (a, b), _v in pairs:
        if a in used_a or b in used_b:
            continue
        cand.append((a, b))
        used_a.add(a)
        used_b.add(b)
    if len(cand) < 3:
        raise ValueError(_("sternmuster passen nicht zusammen"))
    src = np.array([pts[a] for a, _b in cand])
    dst = np.array([ref[b] for _a, b in cand])
    # RANSAC über die Kandidaten, danach mit allen Sternen verfeinern
    best, best_n = None, 0
    rng = np.random.default_rng(1)
    top = min(len(cand), 12)
    for _it in range(300):
        sel = rng.choice(top, 3, replace=False)
        M = _affine(src[sel], dst[sel])
        err = np.hypot(*((np.hstack([src, np.ones((len(src), 1))]) @ M.T) - dst).T)
        n = int((err < tol).sum())
        if n > best_n:
            best, best_n = M, n
    if best is None or best_n < 3:
        raise ValueError(_("sternmuster passen nicht zusammen"))
    M = best
    tree_r = cKDTree(ref)
    for _it in range(3):                             # alle Sterne heranziehen
        proj = np.hstack([pts, np.ones((len(pts), 1))]) @ M.T
        d, j = tree_r.query(proj)
        ok = d < tol
        if ok.sum() < 3:
            break
        M = _affine(pts[ok], ref[j[ok]])
    proj = np.hstack([pts, np.ones((len(pts), 1))]) @ M.T
    n_ok = int((tree_r.query(proj)[0] < tol).sum())
    return M, n_ok


def warp(data: np.ndarray, M: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Bild so verschieben/drehen/skalieren, dass es auf den Referenzrahmen passt (M: Bild → Referenz)."""
    from scipy import ndimage as ndi
    A = np.vstack([M, [0, 0, 1]])
    inv = np.linalg.inv(A)                           # Referenz (x, y) → Bild (x, y)
    # ndimage rechnet in (Zeile, Spalte) = (y, x)
    mat = np.array([[inv[1, 1], inv[1, 0]], [inv[0, 1], inv[0, 0]]])
    off = np.array([inv[1, 2], inv[0, 2]])
    planes = data if data.ndim == 3 else data[None]
    out = np.stack([ndi.affine_transform(np.nan_to_num(p.astype(np.float32)), mat, off, output_shape=shape,
                                         order=3, mode="constant", cval=np.nan) for p in planes])
    return out if data.ndim == 3 else out[0]


def common_box(masks: list[np.ndarray]) -> tuple[int, int, int, int]:
    """Größtes achsparalleles Rechteck, in dem alle Bausteine Daten haben (y0, y1, x0, x1)."""
    m = np.logical_and.reduce(masks)
    step = 8
    s = m[::step, ::step].copy()
    y0, y1, x0, x1 = 0, s.shape[0], 0, s.shape[1]
    while y1 - y0 > 2 and x1 - x0 > 2:
        sub = s[y0:y1, x0:x1]
        if sub.all():
            break
        bad = {"t": (~sub[0]).sum() / sub.shape[1], "b": (~sub[-1]).sum() / sub.shape[1],
               "l": (~sub[:, 0]).sum() / sub.shape[0], "r": (~sub[:, -1]).sum() / sub.shape[0]}
        k = max(bad, key=bad.get)
        if k == "t":
            y0 += 1
        elif k == "b":
            y1 -= 1
        elif k == "l":
            x0 += 1
        else:
            x1 -= 1
    y0, y1 = y0 * step, min(m.shape[0], y1 * step)
    x0, x1 = x0 * step, min(m.shape[1], x1 * step)
    # in voller Auflösung nachziehen, bis alle vier Kanten nur gültige Pixel haben
    for _it in range(4 * (m.shape[0] + m.shape[1])):
        if y1 - y0 < 16 or x1 - x0 < 16:
            break
        bad = {"t": (~m[y0, x0:x1]).sum(), "b": (~m[y1 - 1, x0:x1]).sum(),
               "l": (~m[y0:y1, x0]).sum(), "r": (~m[y0:y1, x1 - 1]).sum()}
        k = max(bad, key=bad.get)
        if not bad[k]:
            break
        if k == "t":
            y0 += 1
        elif k == "b":
            y1 -= 1
        elif k == "l":
            x0 += 1
        else:
            x1 -= 1
    pad = 4                                           # Interpolationssaum am Rand
    return y0 + pad, y1 - pad, x0 + pad, x1 - pad


# ---------------------------------------------------------------------------------
# Mischen
# ---------------------------------------------------------------------------------
def _sub(x: np.ndarray, n: int = 400_000) -> np.ndarray:
    f = x[np.isfinite(x)]
    step = max(1, f.size // n)
    return f[::step]


def linfit(x: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """x so skalieren und verschieben, dass es zu ref passt (robuste Gerade wie LinearFit)."""
    ok = np.isfinite(x) & np.isfinite(ref)
    xs, rs = x[ok], ref[ok]
    step = max(1, xs.size // 400_000)
    xs, rs = xs[::step].astype(np.float64), rs[::step].astype(np.float64)
    hi = min(np.percentile(xs, 99.5), np.percentile(rs, 99.5) * 10)
    keep = xs < hi
    xs, rs = xs[keep], rs[keep]
    a, b = 1.0, 0.0
    for _it in range(4):
        A = np.vstack([xs, np.ones_like(xs)]).T
        (a, b), *_r = np.linalg.lstsq(A, rs, rcond=None)
        res = rs - (a * xs + b)
        s = 1.4826 * np.median(np.abs(res)) or 1e-9
        keep = np.abs(res) < 3 * s
        if keep.sum() < 100:
            break
        xs, rs = xs[keep], rs[keep]
    if a <= 0:                                        # zur Not nur Hintergrund und Streuung angleichen
        sx, sr = _sub(x), _sub(ref)
        a = (np.median(np.abs(sr - np.median(sr))) or 1) / (np.median(np.abs(sx - np.median(sx))) or 1)
        b = np.median(sr) - a * np.median(sx)
    return (a * x + b).astype(np.float32)


def _boost(base: np.ndarray, nb: np.ndarray, w: float) -> np.ndarray:
    """Nur dort aufhellen, wo das Schmalband mehr Nebel zeigt als der Breitbandkanal."""
    fit = linfit(nb, base)
    return (base + w * np.clip(fit - base, 0, None)).astype(np.float32)


def channel_data(blocks: list[Block], arrays: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Bausteine (schon ausgerichtet) → einzelne Kanäle."""
    ch: dict[str, np.ndarray] = {}
    for b in blocks:
        d = arrays[b.path]
        if b.kind == "rgb":
            ch.update({"R": d[0], "G": d[1], "B": d[2]})
        elif b.kind == "dual":
            ch.setdefault("Ha", d[0])
            ch.setdefault("OIII", 0.5 * (d[1] + d[2]))
        else:
            ch[b.name] = d
    return ch


def mix(preset: str, ch: dict[str, np.ndarray], weights: dict | None = None) -> np.ndarray:
    w = {**default_weights(preset), **(weights or {})}
    if preset in ("rgb", "hargb", "rgb_nb"):
        r, g, b = ch["R"], ch["G"], ch["B"]
        if preset == "hargb" or (preset == "rgb_nb" and "Ha" in ch):
            r = _boost(r, ch["Ha"], w.get("ha", 1.0))
        if preset == "rgb_nb" and "OIII" in ch:
            g = _boost(g, ch["OIII"], w.get("oiii", 0.8))
            b = _boost(b, ch["OIII"], w.get("oiii", 0.8))
        out = [r, g, b]
    elif preset == "sho":
        ha = ch["Ha"]
        out = [linfit(ch["SII"], ha), ha, linfit(ch["OIII"], ha)]
    elif preset == "hoo":
        ha = ch["Ha"]
        o = linfit(ch["OIII"], ha)
        out = [ha, o, o]
    else:
        raise ValueError(preset)
    res = np.stack(out).astype(np.float32)
    res = np.nan_to_num(res, nan=0.0)
    lo = float(np.percentile(_sub(res), 0.01))
    if lo < 0:
        res -= lo
    return np.clip(res, 0.0, 1.0)                   # Kerne über 1 (nach dem Angleichen) gelten als gesättigt


# ---------------------------------------------------------------------------------
# Alles zusammen
# ---------------------------------------------------------------------------------
def build(blocks: list[Block], preset: str, out_file: str, weights: dict | None = None, log=print) -> str:
    """Ausrichten, beschneiden, mischen, als linearen Stack speichern."""
    from astropy.io import fits
    t0 = time.time()
    ref = max(blocks, key=lambda b: ({"rgb": 3, "mono": 1, "dual": 2}[b.kind] + (2 if b.name == "L" else 0), b.live))
    arrays, masks, matched = {}, [], {}
    ref_data = fits.getdata(ref.path).astype(np.float32)
    H, W = ref_data.shape[-2:]
    ref_pts = find_stars(_lum(ref_data))
    log(_("Referenz: {0} · {1} sterne").format(ref.filter or ref.name, len(ref_pts)))
    for b in blocks:
        d = ref_data if b is ref else fits.getdata(b.path).astype(np.float32)
        if b is not ref:
            pts = find_stars(_lum(d))
            M, n = match(ref_pts, pts)
            scale = float(np.sqrt(abs(np.linalg.det(M[:, :2]))))
            log(_("{0}: {1} sterne passen · maßstab {2:.3f} · versatz {3:.0f}/{4:.0f} px").format(
                b.filter or b.name, n, scale, M[0, 2], M[1, 2]))
            if n < 6:
                raise ValueError(_("{0} lässt sich nicht sicher ausrichten (nur {1} passende sterne)").format(b.filter or b.name, n))
            d = warp(d, M, (H, W))
            matched[b.path] = (n, scale)
        arrays[b.path] = d
        lum = _lum(d)
        floor = 0.25 * float(np.nanmedian(_sub(lum)))
        masks.append(np.isfinite(lum) & (lum > floor))      # leere/schwarze Ränder zählen nicht
    y0, y1, x0, x1 = common_box(masks)
    log(_("gemeinsamer ausschnitt: {0} × {1} px").format(x1 - x0, y1 - y0))
    for k in arrays:
        arrays[k] = arrays[k][..., y0:y1, x0:x1]
    res = mix(preset, channel_data(blocks, arrays), weights)

    h = fits.getheader(ref.path).copy()
    for k in ("NAXIS1", "NAXIS2", "NAXIS3", "BAYERPAT", "XBAYROFF", "YBAYROFF", "CRPIX1", "CRPIX2"):
        h.remove(k, ignore_missing=True)
    total = sum(b.live for b in blocks)
    h["FILTER"] = f"mix-{preset}"
    h["AW_MIX"] = (preset, "Astro Workflow: Mischung")
    h["AW_PARTS"] = (" + ".join(f"{b.filter or b.name}" for b in blocks)[:68], "Bausteine")
    if total:
        h["LIVETIME"] = total
    h["STACKCNT"] = int(sum(int(fits.getheader(b.path).get("STACKCNT", 0) or 0) for b in blocks))
    h["HISTORY"] = "Astro Workflow kanaele: " + ", ".join(os.path.basename(b.path) for b in blocks)
    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    fits.writeto(out_file, res, h, overwrite=True)
    log(_("mischung {0} gespeichert ({1:.0f} s)").format(_(PRESETS[preset][0]), time.time() - t0))
    return out_file


def out_name(stacks_dir: str, project: str, preset: str) -> str:
    return os.path.join(stacks_dir, f"{project}_mix-{preset}_{time.strftime('%Y-%m-%d')}.fit")
