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

# Lizenztexte aller mitgelieferten Bibliotheken → licenses/<paket>/ (Pflicht beim Weitergeben)
import importlib.metadata as _md
for _dist in ["PySide6_Essentials", "shiboken6", "numpy", "scipy", "astropy", "astropy-iers-data", "pyerfa",
              "tifffile", "xisf", "send2trash", "lz4", "zstandard", "PyYAML", "pyinstaller"]:
    try:
        _d = _md.distribution(_dist)
    except _md.PackageNotFoundError:
        continue
    for _f in _d.files or []:
        _n = str(_f).lower()
        if "licen" in _n or "copying" in _n or "notice" in _n:
            _src = str(_f.locate())
            if os.path.isfile(_src):
                datas.append((_src, os.path.join("licenses", _d.metadata["Name"])))
datas += [(os.path.join(ROOT, "LICENSE"), "."), (os.path.join(ROOT, "THIRD-PARTY-LICENSES.md"), "."),
          (os.path.join(APP, "fonts", "OFL.txt"), os.path.join("licenses", "fonts")),
          (os.path.join(SPECPATH, "licenses", "PySide6"), os.path.join("licenses", "PySide6"))]   # Wheel bringt keine Texte mit

a = Analysis(
    [os.path.join(APP, "astro_workflow.py")],
    pathex=[APP],
    datas=datas,
    hiddenimports=["xisf", "send2trash", "tifffile", "scipy.ndimage", "scipy.spatial"],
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
