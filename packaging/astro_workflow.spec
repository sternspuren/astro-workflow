# PyInstaller-Rezept für Astro Workflow – macOS (.app) und Windows (Ordner mit .exe).
# Aufruf aus dem Projektordner:  pyinstaller packaging/astro_workflow.spec --noconfirm
import os
import re
import sys

from PyInstaller.utils.hooks import copy_metadata

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
APP = os.path.join(ROOT, "app")
with open(os.path.join(APP, "astro_workflow.py"), encoding="utf-8") as fh:
    VERSION = re.search(r'^APP_VERSION = "([^"]+)"', fh.read(), re.M).group(1)

datas = [(os.path.join(APP, "fonts"), "fonts"),
         (os.path.join(APP, "lang"), "lang"),
         (os.path.join(APP, "help"), "help"),
         (os.path.join(APP, "icon.png"), ".")]
datas += copy_metadata("xisf")          # xisf liest beim Import seine eigene Versionsnummer

a = Analysis(
    [os.path.join(APP, "astro_workflow.py")],
    pathex=[APP],
    datas=datas,
    hiddenimports=["xisf", "send2trash", "tifffile", "scipy.ndimage"],
    excludes=["tkinter", "matplotlib", "IPython", "PyQt5", "PyQt6"],
    noarchive=False,
)
pyz = PYZ(a.pure)

icon = os.path.join(SPECPATH, "AppIcon.icns" if sys.platform == "darwin" else "icon.ico")
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Astro Workflow",
    console=False,
    icon=icon,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Astro Workflow")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Astro Workflow.app",
        icon=icon,
        bundle_identifier="local.astroworkflow",
        version=VERSION,
        info_plist={
            "CFBundleName": "Astro Workflow",
            "CFBundleDisplayName": "Astro Workflow",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "NSAppleEventsUsageDescription":
                "Astro Workflow übergibt fertige Bilder mit Titel, Beschreibung und Ort an die Fotos-Mediathek. / "
                "Astro Workflow hands finished images with title, description and location to the Photos library.",
        },
    )
