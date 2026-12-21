# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zweisprachigkeit: Texte stehen im Code auf Deutsch, _() liefert die gewählte Sprache.

Englisch steht in lang/en.json (deutscher Text → englischer Text). Fehlt ein Eintrag, bleibt es deutsch.
Vorlagen mit {0}, {1} … werden erst nach der Übersetzung mit .format() gefüllt.
Auf Windows heißt der Finder »Explorer« und ⌘ »Strg« – das passt _() gleich mit an.
"""
from __future__ import annotations

import json
import os
import sys

_LANG = "de"
_TABLE: dict[str, str] = {}
LANGS = [("de", "Deutsch"), ("en", "English")]


def _here() -> str:
    return os.path.dirname(os.path.abspath(__file__))


def setup(lang: str) -> None:
    """Einmal beim Start, vor dem Aufbau der Oberfläche."""
    global _LANG, _TABLE
    _LANG = lang if lang in dict(LANGS) else "de"
    _TABLE = {}
    if _LANG != "de":
        try:
            with open(os.path.join(_here(), "lang", f"{_LANG}.json"), encoding="utf-8") as fh:
                _TABLE = json.load(fh)
        except (OSError, ValueError):
            _TABLE = {}


def lang() -> str:
    return _LANG


_WIN = sys.platform.startswith("win")
_PLATFORM = [("im Finder", "im Explorer"), ("im finder", "im explorer"), ("Finder", "Explorer"),
             ("finder", "explorer"), ("⌘", "Strg"), ("Cmd+", "Strg+"), ("Cmd ", "Strg "),
             ("auf dem Mac", "auf diesem PC")] if _WIN else []
_PLATFORM_EN = [("Finder", "Explorer"), ("finder", "explorer"), ("⌘", "Ctrl"), ("Cmd+", "Ctrl+"),
                ("Cmd ", "Ctrl "), ("on the Mac", "on this PC")] if _WIN else []


_MISSING: set[str] = set()
_DEBUG = bool(os.environ.get("ASTRO_WORKFLOW_I18N_DEBUG"))


def _(text: str) -> str:
    if _TABLE and _DEBUG and text not in _TABLE and text not in _MISSING:
        _MISSING.add(text)
        with open(os.environ["ASTRO_WORKFLOW_I18N_DEBUG"], "a", encoding="utf-8") as fh:
            fh.write(json.dumps(text, ensure_ascii=False) + "\n")
    out = _TABLE.get(text, text) if _TABLE else text
    for a, b in (_PLATFORM_EN if _LANG == "en" else _PLATFORM):
        out = out.replace(a, b)
    return out


def spaced(text: str) -> str:
    """»vorschau« → »v o r s c h a u« (gesperrte Überschrift)."""
    return " ".join(text)


def _from_settings() -> str:
    try:
        from PySide6.QtCore import QSettings
        return QSettings("AstroWorkflow", "AstroWorkflow").value("ui/lang", "de", str) or "de"
    except Exception:
        return "de"


setup(os.environ.get("ASTRO_WORKFLOW_LANG") or _from_settings())   # vor allen Modulen mit Texten

