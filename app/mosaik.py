# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mosaik zusammensetzen: fertige, noch lineare Stacks benachbarter Himmelsausschnitte zu einem Bild.

* Panels bleiben eigene Projekte; das Mosaik wird ein neues Projekt »<a>-<b>-mosaik« mit nur einem Stack.
* Ausrichten ohne Sternkatalog: Sterne in jedem Panel, Dreiecke aus jeweils *benachbarten* Sternen
  (die liegen auch in einer schmalen Überlappung beieinander), Abstimmung, RANSAC mit Ähnlichkeitsabbildung
  (Verschiebung, Drehung, Maßstab). Reicht bei gleichem Teleskop und 10–30 % Überlappung.
* Angleichen: jedes neue Panel wird in der Überlappung per robuster Geraden an das bisherige Mosaik angepasst
  (Hintergrund und Helligkeit je Farbkanal), dann weich überblendet.
* Zuschnitt auf das größte Rechteck, in dem überall Daten liegen (optional).
"""
from __future__ import annotations

import itertools
import os
import re
import time

import numpy as np

import kanaele as K
from i18n import _


def _local_triangles(p: np.ndarray, k: int = 6):
    from scipy.spatial import cKDTree
    _d, nn = cKDTree(p).query(p, min(k + 1, len(p)))
    seen, inv, idx = set(), [], []
    for i in range(len(p)):
        for j, l in itertools.combinations(nn[i][1:], 2):
            tri = tuple(sorted((i, int(j), int(l))))
            if tri in seen:
                continue
            seen.add(tri)
            P = p[list(tri)]
            s = np.array([np.hypot(*(P[1] - P[2])), np.hypot(*(P[0] - P[2])), np.hypot(*(P[0] - P[1]))])
            if s.min() < 15:
                continue
            o = np.argsort(s)
            inv.append((s[o[0]] / s[o[2]], s[o[1]] / s[o[2]]))
            idx.append(np.array(tri)[o])
    return np.array(inv), np.array(idx)


def _similarity(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    A = np.zeros((2 * len(src), 4))
    A[0::2] = np.c_[src[:, 0], -src[:, 1], np.ones(len(src)), np.zeros(len(src))]
    A[1::2] = np.c_[src[:, 1], src[:, 0], np.zeros(len(src)), np.ones(len(src))]
    (a, b, tx, ty), *_r = np.linalg.lstsq(A, dst.reshape(-1), rcond=None)
    return np.array([[a, -b, tx], [b, a, ty]])


def match_overlap(ref: np.ndarray, pts: np.ndarray, tol: float = 2.0) -> tuple[np.ndarray, int, float]:
    """Abbildung pts → ref, auch wenn sich die Bilder nur am Rand überlappen. (Matrix, Sterne, Restfehler px)"""
    from scipy.spatial import cKDTree
    ia, ta = _local_triangles(ref)
    ib, tb = _local_triangles(pts)
    if not len(ia) or not len(ib):
        raise ValueError(_("zu wenige sterne zum ausrichten"))
    d, nn = cKDTree(ia).query(ib, distance_upper_bound=0.004)
    votes: dict[tuple, int] = {}
    for j, (dd, i) in enumerate(zip(d, nn)):
        if np.isfinite(dd):
            for x, y in zip(tb[j], ta[i]):
                votes[(x, y)] = votes.get((x, y), 0) + 1
    cand, ua, ub = [], set(), set()
    for (x, y), v in sorted(votes.items(), key=lambda kv: -kv[1]):
        if v >= 2 and x not in ub and y not in ua:
            cand.append((x, y))
            ub.add(x)
            ua.add(y)
    if len(cand) < 4:
        raise ValueError(_("keine gemeinsamen sterne gefunden – überlappen sich die panels?"))
    src = pts[[c[0] for c in cand]]
    dst = ref[[c[1] for c in cand]]
    rng = np.random.default_rng(0)
    best, best_n = None, 0
    hom = np.c_[src, np.ones(len(src))]
    for _it in range(3000):
        sel = rng.choice(len(src), 2, replace=False)
        if np.hypot(*(src[sel[0]] - src[sel[1]])) < 30:
            continue
        M = _similarity(src[sel], dst[sel])
        n = int((np.hypot(*(hom @ M.T - dst).T) < tol).sum())
        if n > best_n:
            best, best_n = M, n
    if best is None or best_n < 6:
        raise ValueError(_("keine gemeinsamen sterne gefunden – überlappen sich die panels?"))
    M, tree, allh = best, cKDTree(ref), np.c_[pts, np.ones(len(pts))]
    n_ok, err = best_n, tol
    for _it in range(4):
        dd, j = tree.query(allh @ M.T)
        ok = dd < tol
        if ok.sum() < 6:
            break
        M = _similarity(pts[ok], ref[j[ok]])
        n_ok, err = int(ok.sum()), float(np.median(dd[ok]))
    return M, n_ok, err


def _feather(mask: np.ndarray, width: int) -> np.ndarray:
    """Gewicht 0…1, steigt vom Rand der Daten nach innen über »width« Pixel an (auf 1/4 Größe gerechnet)."""
    from scipy import ndimage as ndi
    small = mask[::4, ::4]
    dist = ndi.distance_transform_edt(small) * 4
    w = np.clip(dist / max(1, width), 0, 1).astype(np.float32)
    w = ndi.zoom(w, (mask.shape[0] / w.shape[0], mask.shape[1] / w.shape[1]), order=1)[:mask.shape[0], :mask.shape[1]]
    return np.where(mask, np.maximum(w, 1e-3), 0).astype(np.float32)


def _planes(d: np.ndarray) -> np.ndarray:
    return d if d.ndim == 3 else d[None]


def build(paths: list[str], out_file: str, crop: bool = True, log=print) -> str:
    """Panels ausrichten, angleichen, überblenden, als linearen Stack speichern."""
    from astropy.io import fits
    t0 = time.time()
    datas = [fits.getdata(p).astype(np.float32) for p in paths]
    nch = {_planes(d).shape[0] for d in datas}
    if len(nch) != 1:
        raise ValueError(_("alle panels müssen gleich sein – entweder alle farbig oder alle mono"))
    # Referenz: das erste Panel. Jedes weitere wird an ein schon platziertes angehängt.
    stars = [K.find_stars(K._lum(d), 400) for d in datas]
    log(_("{0}: {1} sterne").format(os.path.basename(paths[0]), len(stars[0])))
    # alle Paare prüfen, dann vom bestverbundenen Panel aus anhängen
    n = len(datas)
    link: dict[tuple[int, int], tuple] = {}
    for i in range(n):
        for j in range(i + 1, n):
            try:
                M, cnt, err = match_overlap(stars[i], stars[j])      # j → i
                link[(i, j)] = (M, cnt, err)
                link[(j, i)] = (np.linalg.inv(np.vstack([M, [0, 0, 1]]))[:2], cnt, err)
            except ValueError:
                pass
    deg = [sum(1 for (a, _b) in link if a == i) for i in range(n)]
    root = int(np.argmax(deg))
    T: list = [None] * n
    T[root] = np.array([[1.0, 0, 0], [0, 1.0, 0]])
    queue = [root]
    while queue:
        j = queue.pop(0)
        for i in range(n):
            if T[i] is None and (j, i) in link:
                M, cnt, err = link[(j, i)]
                T[i] = (np.vstack([T[j], [0, 0, 1]]) @ np.vstack([M, [0, 0, 1]]))[:2]
                rot = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
                log(_("{0}: {1} gemeinsame sterne · versatz {2:.0f}/{3:.0f} px · drehung {4:.2f}° · restfehler {5:.2f} px").format(
                    os.path.basename(paths[i]), cnt, M[0, 2], M[1, 2], rot, err))
                queue.append(i)
    lost = [os.path.basename(paths[i]) for i in range(n) if T[i] is None]
    if lost:
        raise ValueError(_("{0} überlappt mit keinem anderen panel").format(", ".join(lost)))
    order = [root] + [i for i in range(n) if i != root]
    datas = [datas[i] for i in order]
    T = [T[i] for i in order]
    paths = [paths[i] for i in order]
    # Leinwand
    corners = []
    for d, A in zip(datas, T):
        h, w = d.shape[-2:]
        c = np.array([[0, 0, 1], [w, 0, 1], [0, h, 1], [w, h, 1]], float)
        corners.append(c @ A.T)
    allc = np.vstack(corners)
    x0, y0 = np.floor(allc.min(0)).astype(int)
    x1, y1 = np.ceil(allc.max(0)).astype(int)
    H, W = int(y1 - y0), int(x1 - x0)
    log(_("mosaik: {0} × {1} px aus {2} panels").format(W, H, len(datas)))
    C = nch.pop()
    acc = np.zeros((C, H, W), np.float32)
    wsum = np.zeros((H, W), np.float32)
    have = np.zeros((H, W), bool)
    feather = 0
    for k, (d, A) in enumerate(zip(datas, T)):
        S = A.copy()
        S[:, 2] -= (x0, y0)
        wd = K.warp(_planes(d), S, (H, W))
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                lum = np.nanmean(wd, axis=0)
        mask = np.isfinite(lum)
        floor = 0.25 * float(np.nanmedian(K._sub(lum[mask])))
        mask &= lum > floor
        wd = np.nan_to_num(wd)
        ov = mask & have
        if k and ov.sum() > 1000:
            cur = np.where(wsum > 0, acc / np.maximum(wsum, 1e-9), np.nan)
            for c in range(C):
                a = wd[c][ov]
                b = cur[c][ov]
                fit = K.linfit(a, b)          # Hintergrund und Helligkeit an das bisherige Mosaik angleichen
                ok = np.isfinite(a) & (a != 0)
                if ok.sum() > 100:
                    A_ = np.vstack([a[ok], np.ones(ok.sum())]).T
                    (sl, ic), *_r = np.linalg.lstsq(A_, fit[ok], rcond=None)
                    wd[c] = sl * wd[c] + ic
            ys, xs = np.nonzero(ov[::8, ::8])
            feather = int(0.5 * min(np.ptp(xs), np.ptp(ys)) * 8) if len(xs) else 50
            log(_("panel {0} angeglichen · überblendung über {1} px").format(k + 1, feather))
        wgt = _feather(mask, max(30, feather or 200))
        acc += wd * wgt
        wsum += wgt
        have |= mask
    res = np.where(wsum > 0, acc / np.maximum(wsum, 1e-9), 0).astype(np.float32)
    if crop:
        by0, by1, bx0, bx1 = K.common_box([have])
        res = res[:, by0:by1, bx0:bx1]
        log(_("zugeschnitten auf {0} × {1} px (überall daten)").format(bx1 - bx0, by1 - by0))
    res = np.clip(res, 0, 1)
    if C == 1:
        res = res[0]
    h = fits.getheader(paths[0]).copy()
    for key in ("NAXIS1", "NAXIS2", "NAXIS3", "BAYERPAT", "CRPIX1", "CRPIX2"):
        h.remove(key, ignore_missing=True)
    heads = [fits.getheader(p) for p in paths]
    live = sum(float(x.get("LIVETIME", 0) or 0) for x in heads)
    if live:
        h["LIVETIME"] = live
    h["STACKCNT"] = int(sum(int(x.get("STACKCNT", 0) or 0) for x in heads))
    h["AW_MOSA"] = (len(paths), "Astro Workflow: Mosaik aus n Panels")
    obj = " + ".join(str(x.get("OBJECT", "") or "").strip() for x in heads if x.get("OBJECT"))
    if obj:
        h["OBJECT"] = obj[:68]
    h["HISTORY"] = "Astro Workflow mosaik: " + ", ".join(os.path.basename(p) for p in paths)
    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    fits.writeto(out_file, res, h, overwrite=True)
    log(_("mosaik gespeichert ({0:.0f} s)").format(time.time() - t0))
    return out_file


def project_name(projects: list[str]) -> str:
    base = "-".join(re.sub(r"[^a-z0-9-]+", "-", p.lower()).strip("-") for p in projects)
    return f"{base}-mosaik"


def out_path(arbeit: str, project: str, filt: str = "") -> str:
    tag = f"_{filt}" if filt else ""
    return os.path.join(arbeit, project, "stacks", f"{project}{tag}_{time.strftime('%Y-%m-%d')}.fit")
