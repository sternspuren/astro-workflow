# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Alles, was zwischen macOS und Windows unterschiedlich ist – an einer Stelle.

Programme suchen, Benachrichtigungen, Standardordner, Schrift für Pfade,
Datenordner der App. Der Rest des Codes fragt nur hier nach.
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform.startswith("win")
EXE = ".exe" if IS_WIN else ""


def _home(*p: str) -> str:
    return os.path.join(os.path.expanduser("~"), *p)


def _pf(*p: str) -> list[str]:
    """Kandidaten unter »Programme« (64 und 32 bit) und dem Benutzer-Programmordner."""
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"),
             os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
             os.path.join(os.environ.get("LOCALAPPDATA", _home("AppData", "Local")), "Programs")]
    return [os.path.join(r, *p) for r in roots]


def _runnable(p: str) -> bool:
    return bool(p) and os.path.isfile(p) and (IS_WIN or os.access(p, os.X_OK))


def _first(cands: list[str], names: list[str]) -> str:
    for c in cands:
        for hit in (sorted(glob.glob(c), reverse=True) if any(ch in c for ch in "*?") else [c]):
            if _runnable(hit):
                return hit
    for n in names:
        w = shutil.which(n)
        if w:
            return w
    return ""


# ------------------------------------------------------------------ Programme
def find_siril() -> str:
    if IS_WIN:
        cands = _pf("Siril", "bin", "siril-cli.exe") + _pf("Siril*", "bin", "siril-cli.exe")
    elif IS_MAC:
        cands = ["/Applications/Siril.app/Contents/MacOS/siril-cli",
                 _home("Applications/Siril.app/Contents/MacOS/siril-cli"),
                 "/opt/homebrew/bin/siril-cli", "/usr/local/bin/siril-cli"]
    else:
        cands = ["/usr/bin/siril-cli", "/usr/local/bin/siril-cli"]
    return _first(cands, ["siril-cli"])


def find_graxpert() -> str:
    if IS_WIN:
        cands = _pf("GraXpert", "GraXpert.exe") + _pf("GraXpert*", "GraXpert.exe")
    elif IS_MAC:
        cands = ["/Applications/GraXpert.app/Contents/MacOS/GraXpert",
                 _home("Applications/GraXpert.app/Contents/MacOS/GraXpert")]
    else:
        cands = ["/opt/GraXpert/GraXpert", _home("GraXpert", "GraXpert")]
    return _first(cands, ["GraXpert", "graxpert"])


def find_rc_astro() -> str:
    if IS_WIN:
        cands = _pf("RC-Astro", "rc-astro.exe") + _pf("RC Astro", "rc-astro.exe")
    else:
        cands = ["/usr/local/bin/rc-astro", "/opt/homebrew/bin/rc-astro",
                 _home("bin/rc-astro"), _home(".local/bin/rc-astro"),
                 "/Applications/RC-Astro/rc-astro", "/Applications/RC-Astro.app/Contents/MacOS/rc-astro"]
    hit = _first(cands, ["rc-astro"])
    if hit or not IS_MAC:
        return hit
    try:                                    # Spotlight als letzte Möglichkeit
        out = subprocess.run(["mdfind", "kMDItemFSName == 'rc-astro'"], capture_output=True,
                             text=True, timeout=10).stdout
        for line in out.splitlines():
            if _runnable(line):
                return line
    except Exception:
        pass
    return ""


# ------------------------------------------------------------------ Ordner
def std_dir(kind: str) -> str:
    """'desktop', 'downloads', 'pictures' – der echte Ordner, sonst der Benutzerordner."""
    try:
        from PySide6.QtCore import QStandardPaths as Q
        loc = {"desktop": Q.DesktopLocation, "downloads": Q.DownloadLocation,
               "pictures": Q.PicturesLocation}[kind]
        p = Q.writableLocation(loc)
        if p and os.path.isdir(p):
            return p
    except Exception:
        pass
    p = _home(kind.capitalize())
    return p if os.path.isdir(p) else os.path.expanduser("~")


def state_dir() -> str:
    """Datenordner der App (Warteschlange usw.)."""
    if IS_MAC:
        return _home("Library", "Application Support", "Astro Workflow")
    if IS_WIN:
        return os.path.join(os.environ.get("APPDATA", _home("AppData", "Roaming")), "Astro Workflow")
    return _home(".local", "share", "astro-workflow")


def log_path() -> str:
    """Protokolldatei für Start und Programmfehler."""
    if IS_MAC:
        return _home("Library", "Logs", "Astro Workflow.log")
    return os.path.join(state_dir(), "astro-workflow.log")


def mono_font() -> str:
    return "Menlo" if IS_MAC else ("Consolas" if IS_WIN else "DejaVu Sans Mono")


def file_manager() -> str:
    return "Finder" if IS_MAC else ("Explorer" if IS_WIN else "Dateimanager")


def has_photos() -> bool:
    """Apple Fotos lässt sich nur auf dem Mac ansteuern."""
    return IS_MAC


# ------------------------------------------------------------------ Benachrichtigung
_tray = None


def notify(app_name: str, title: str, text: str, window=None) -> None:
    """Mitteilung, wenn das Fenster nicht vorne ist."""
    if window is not None and window.isActiveWindow():
        return
    if IS_MAC:
        t = title.replace('"', "'")
        m = text.replace('"', "'")
        try:
            subprocess.Popen(["osascript", "-e",
                              f'display notification "{m}" with title "{app_name}" subtitle "{t}"'])
        except Exception:
            pass
        return
    global _tray
    try:
        from PySide6.QtWidgets import QApplication, QSystemTrayIcon
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if _tray is None:
            _tray = QSystemTrayIcon(QApplication.windowIcon())
            _tray.setToolTip(app_name)
            _tray.show()
        _tray.showMessage(f"{app_name} · {title}", text, QSystemTrayIcon.Information, 8000)
    except Exception:
        pass
