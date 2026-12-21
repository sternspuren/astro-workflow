# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Dublettenprüfung: jedes Bild bekommt einen Fingerabdruck aus dem FITS-Kopf – unabhängig von Name und Ordner.

Fingerabdruck = Aufnahmezeitpunkt (DATE-OBS) · Belichtung · Kamera · Dateigröße.
Verzeichnis aller Bilder in den Rohdaten: <rohdaten>/.astro_workflow_index.json
Beim ersten Mal wird es einmal aufgebaut (liest nur die FITS-Köpfe), danach nur noch Neues nachgetragen.
"""
from __future__ import annotations

from i18n import _

import json
import os
import time

import ingest

INDEX = ".astro_workflow_index.json"


def fingerprint(f: "ingest.Frame") -> str | None:
    t = (getattr(f, "dateobs", "") or "").strip()
    if not t or f.error:
        return None                                    # ohne Zeitpunkt keine sichere Aussage
    exp = f"{f.exptime:g}" if f.exptime is not None else "?"
    return f"{t[:22]}|{exp}|{f.camera_slug or f.device_slug}|{f.size}"


def _load(root: str) -> dict:
    try:
        with open(os.path.join(root, INDEX), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d.get("files"), dict) else {"files": {}}
    except (OSError, ValueError, AttributeError):
        return {"files": {}}


def _save(root: str, data: dict) -> None:
    p = os.path.join(root, INDEX)
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError:
        pass


def update_index(root: str, exclude: list[str], night_hour: int = 12, progress=None) -> dict[str, str]:
    """Verzeichnis auf Stand bringen; liefert Fingerabdruck → Pfad (relativ zu den Rohdaten)."""
    data = _load(root)
    files = data["files"]
    ex = [os.path.abspath(e) + os.sep for e in exclude if e]
    images, _other = ingest.find_files([root])
    images = [p for p in images if not any(os.path.abspath(p).startswith(e) for e in ex)]
    seen = set()
    todo = []
    for p in images:
        rel = os.path.relpath(p, root)
        seen.add(rel)
        try:
            st = os.stat(p)
        except OSError:
            continue
        e = files.get(rel)
        if e and e[0] == st.st_size and (e[1] is None or abs(e[1] - st.st_mtime) < 2):
            continue
        todo.append((rel, p, st))
    for i, (rel, p, st) in enumerate(todo, 1):
        fr = ingest.describe(p, night_hour)
        files[rel] = [st.st_size, st.st_mtime, fingerprint(fr)]
        if progress and (i % 20 == 0 or i == len(todo)):
            progress(i, len(todo))
    for rel in [r for r in files if r not in seen]:
        del files[rel]
    if todo or len(files) != len(seen):
        data["updated"] = time.strftime("%Y-%m-%d %H:%M")
        _save(root, data)
    return {e[2]: rel for rel, e in files.items() if e[2]}


def add(root: str, entries: list[tuple[str, str]]) -> None:
    """Nach dem Ablegen: (Zielpfad, Fingerabdruck) eintragen – mtime offen, wird beim nächsten Mal geprüft."""
    data = _load(root)
    for path, fp in entries:
        if fp:
            try:
                size = os.path.getsize(path)
            except OSError:
                size = int(fp.rsplit("|", 1)[-1])
            data["files"][os.path.relpath(path, root)] = [size, None, fp]
    _save(root, data)


def mark_duplicates(groups: list, index: dict[str, str]) -> None:
    """Je Gruppe: welche Bilder es schon gibt (in den Rohdaten oder doppelt in diesem Import)."""
    first = {}
    for g in groups:
        g.dups = []
        for f in g.frames:
            fp = fingerprint(f)
            if not fp:
                continue
            if fp in index:
                g.dups.append((f, index[fp]))
            elif fp in first:
                g.dups.append((f, _("doppelt in diesem import")))
            else:
                first[fp] = f
