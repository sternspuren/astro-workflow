# Astro Workflow

Vom Rohbild zum fertigen Astrofoto – in fünf Phasen:
**holen › sichten › stacken › bearbeiten › teilen**

*From raw frames to the finished astrophoto – import › review › stack › process › share.*

| Phase | Was passiert |
|---|---|
| holen | Eingang und ZIPs prüfen, Aufnahmen erkennen (FITS-Kopf), nach Objekt/Nacht/Filter ablegen, Dubletten erkennen |
| sichten | mit Siril kalibrieren, optional BlurXTerminator, grob und fein aussortieren (Blink, Sternmessung) |
| stacken | Siril, je Filter ein Stack über mehrere Nächte |
| bearbeiten | zuschneiden, Gradient (GraXpert), Farbe (SPCC), schärfen, Sterne trennen, entrauschen, strecken, Kurven mit Masken, Sterne einsetzen – als wiederholbares Rezept |
| teilen | Fotos-Mediathek (Mac), Webseite und Druck – mit eingebetteten Angaben |

Oberfläche auf Deutsch und Englisch (einstellungen › sprache).

## Herunterladen

Fertige Versionen für **macOS (Apple Silicon)** und **Windows** stehen unter **Releases** –
oder direkt die jeweils neueste Version:
[Mac](https://github.com/sternspuren/astro-workflow/releases/latest/download/Astro-Workflow-mac.zip) ·
[Windows](https://github.com/sternspuren/astro-workflow/releases/latest/download/Astro-Workflow-windows.zip)
Installationshinweise liegen jeweils als »Bitte zuerst lesen.txt« bei
([Mac](docs/LIESMICH-mac.txt) · [Windows](docs/LIESMICH-windows.txt)).

Benötigt: [Siril](https://siril.org) 1.4+. Optional: [GraXpert](https://graxpert.com),
[RC-Astro](https://www.rc-astro.com) (BXT, NXT, SXT) – fehlt eines, wird der Schritt übersprungen.

## Neue Version bauen

1. `APP_VERSION` in `app/astro_workflow.py` hochsetzen.
2. *Actions › build › Run workflow*, Haken bei **release** setzen, starten.
3. GitHub baut Mac- und Windows-Version, startet beide einmal zum Selbsttest
   (alle Phasen, beide Sprachen) und legt das Release v‹version› mit beiden ZIP-Dateien an.

Ohne Haken: nur bauen und testen – die Dateien liegen dann unter dem Lauf (»Artifacts«).

## Aufbau

```
app/          Quellcode (Python, PySide6)
app/lang/     Übersetzungen (en.json – Schlüssel sind die deutschen Texte)
app/fonts/    Michroma, Saira (SIL Open Font License)
app/plat.py   alles, was zwischen macOS und Windows verschieden ist
packaging/    PyInstaller-Rezept und Symbole
docs/         Anleitungen, die den Downloads beiliegen
```

Lokal starten: `pip install -r app/requirements.txt` und `python app/astro_workflow.py`.

## Lizenz / License

Astro Workflow ist freie Software: Du darfst sie nutzen, weitergeben und verändern – unter den Bedingungen
der **GNU General Public License v3.0 oder neuer** ([LICENSE](LICENSE)). Sie wird ohne jede Gewähr bereitgestellt.
Verwendete Bibliotheken und ihre Lizenzen: [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md).

*Free software under the GNU GPL v3.0 or later, provided without any warranty.*

© 2026 Holger Cleve · [sternspuren.com](https://sternspuren.com)
