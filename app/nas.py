# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Netzlaufwerke prüfen, ohne dass die Oberfläche hängen bleibt.

Ein nicht mehr erreichbares SMB-Laufwerk kann unter macOS Dateizugriffe für eine Minute
und länger blockieren. Deshalb wird jeder erste Zugriff in einem eigenen Hintergrund-Thread
mit Zeitlimit gemacht. Hängt der Zugriff, gilt der Ort als »antwortet nicht«.
"""
from __future__ import annotations

from i18n import _

import os
import threading
import time

OK, MISSING, TIMEOUT = "ok", "missing", "timeout"
_cache: dict[str, tuple[float, str]] = {}
_CACHE_SECONDS = 5.0


def _root_of(path: str) -> str:
    """Für /Volumes/<name>/… genügt es, das Laufwerk selbst zu prüfen."""
    parts = os.path.abspath(path).split(os.sep)
    if len(parts) > 2 and parts[1] == "Volumes":
        return os.sep.join(parts[:3])
    return path


def probe(path: str, timeout: float = 2.0, use_cache: bool = True) -> str:
    """OK, MISSING oder TIMEOUT – wartet höchstens »timeout« Sekunden."""
    if not path:
        return MISSING
    now = time.time()
    hit = _cache.get(path)
    if use_cache and hit and now - hit[0] < _CACHE_SECONDS:
        return hit[1]
    result: dict[str, str] = {}

    def run():
        try:
            result["v"] = OK if os.path.isdir(path) and os.listdir(path) is not None else MISSING
        except OSError:
            result["v"] = MISSING

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    state = result.get("v", TIMEOUT)
    _cache[path] = (now, state)
    return state


def text(state: str) -> str:
    return {OK: "erreichbar", MISSING: _("nicht erreichbar – ist das nas verbunden?"),
            TIMEOUT: _("antwortet nicht – verbindung zu langsam oder unterbrochen")}.get(state, state)


def run_in_background(fn, callback_signal):
    """fn() in einem Daemon-Thread ausführen und das Ergebnis über ein Qt-Signal zurückgeben."""
    def run():
        try:
            res = fn()
        except Exception as e:      # noqa: BLE001
            res = e
        callback_signal.emit(res)
    threading.Thread(target=run, daemon=True).start()
