# Verwendete Software / Third-party software

Astro Workflow ist freie Software unter der **GNU General Public License v3.0 oder neuer** (siehe `LICENSE`).
Die fertigen Programme für macOS und Windows enthalten außerdem die folgenden Bibliotheken.
Ihre vollständigen Lizenztexte liegen in der App im Ordner `licenses/`.

*Astro Workflow is free software under the GNU GPL v3.0 or later. The packaged apps also contain the
libraries below; their full licence texts are included in the app's `licenses/` folder.*

| Komponente | Zweck | Lizenz | Quelle |
|---|---|---|---|
| Python | Laufzeit | PSF License | https://www.python.org |
| Qt / PySide6, Shiboken6 | Oberfläche | LGPL-3.0 / GPL-3.0 | https://www.qt.io/qt-for-python |
| NumPy (inkl. OpenBLAS) | Rechnen mit Bildern | BSD-3-Clause u. a. | https://numpy.org |
| SciPy | Bildfilter, Messung | BSD-3-Clause | https://scipy.org |
| Astropy, pyerfa, astropy-iers-data | FITS-Dateien | BSD-3-Clause | https://www.astropy.org |
| tifffile | TIFF lesen und schreiben | BSD-3-Clause | https://github.com/cgohlke/tifffile |
| xisf | XISF-Dateien (PixInsight) lesen | GPL-3.0-or-later | https://github.com/sergio-dr/xisf |
| lz4, zstandard | Entpacken für xisf | BSD-3-Clause | https://github.com/python-lz4/python-lz4 · https://github.com/indygreg/python-zstandard |
| PyYAML | Hilfsbibliothek von Astropy | MIT | https://pyyaml.org |
| Send2Trash | Dateien in den Papierkorb legen | BSD-3-Clause | https://github.com/arsenetar/send2trash |
| PyInstaller (Startprogramm) | Verpacken der App | GPL-2.0 mit Ausnahme für verpackte Programme | https://pyinstaller.org |
| Michroma, Saira | Schriften | SIL Open Font License 1.1 | https://fonts.google.com |

## Externe Programme (nicht enthalten) / External programs (not included)

Astro Workflow ruft diese Programme nur auf, wenn du sie selbst installiert hast. Sie gehören nicht zu
Astro Workflow und haben eigene Lizenzen:

| Programm | Lizenz | Quelle |
|---|---|---|
| Siril | GPL-3.0 | https://siril.org |
| GraXpert | GPL-3.0 | https://graxpert.com |
| RC-Astro (BlurXTerminator, NoiseXTerminator, StarXTerminator) | kommerziell / commercial | https://www.rc-astro.com |

Siril, GraXpert, PixInsight, BlurXTerminator, NoiseXTerminator und StarXTerminator sind Produkte bzw. Marken
ihrer jeweiligen Inhaber. Astro Workflow steht in keiner Verbindung zu ihnen.
