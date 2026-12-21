# sichten

Hier werden die Aufnahmen eines Projekts vorbereitet und die schlechten aussortiert. Oben wählst du **Projekt** und **Nacht** – »alle nächte« bearbeitet alles, was neu ist, in einem Paket.

Die Zeichen vor jeder Nacht zeigen ihren Stand: ● neu · ◐ vorbereitet · ✓ gesichtet · ✓✓ gestackt.

Aussortierte Bilder kommen immer in den **Papierkorb** deines Rechners, nie endgültig weg. Welche aus welchem Grund, steht in »aussortiert.txt« im jeweiligen Ordner. Die Originale in den Rohdaten bleiben ohnehin unverändert.

## 1 · kalibrierung prüfen

Für jede Gruppe von Lights prüft die App: Gibt es passende **Darks, Flats und Bias** – und sind sie in Ordnung?

- **Darks und Bias** sucht sie in der Kalibrier-Bibliothek (passend zu Kamera, Gain, Offset, Temperatur, Auslesemodus).
- **Flats und Flat-Darks** sucht sie im Ordner derselben Nacht. Flats, die deutlich heller, dunkler oder anders sind als die übrigen (Dämmerung, Wolke), werden gemeldet und können aussortiert werden.
- Seestar-Bilder sind vom Gerät schon kalibriert.

✓ bereit · ! prüfen · ✕ fehlt. Fehlt etwas, kannst du trotzdem weitermachen – das Ergebnis wird dann nur schlechter.

## 2 · grob aussortieren

Nur die **klaren Fälle**, noch vor jeder Bearbeitung: Wolken oder Dunst, fast keine Sterne, Strichspuren, Doppelsterne (Wind, Erschütterung).

Leicht verformte Sterne bleiben drin – die korrigiert BlurXTerminator oft. Angehakte Bilder werden aussortiert, **Haken entfernen = behalten**.

## 3 · kalibrieren & bxt

**Siril** kalibriert die behaltenen Lights mit Darks und Flats und debayert Farbbilder. Danach korrigiert **BlurXTerminator** die Sterne in jedem Einzelbild – optional.

- **nur korrigieren** (empfohlen für Einzelbilder): richtet verformte Sterne, schärft nicht.
- **schärfen und korrigieren**: zusätzlich schärfen – eher für den fertigen Stack, das macht später »bearbeiten«.
- Ohne RC-Astro wird nur kalibriert. Das reicht zum Stacken völlig.

Mehrere Nächte laufen als ein Paket mit gemeinsamem Fortschritt. Schon vorbereitete Nächte werden übersprungen. Alles läuft im Hintergrund, die Ergebnisse liegen neben den Originalen.

## 4 · fein aussortieren

Jetzt wird gemessen und **geblinkt**: Die App misst in jedem Bild Sternzahl, Schärfe (FWHM), Sternform, Hintergrund und Signal und vergibt eine **Qualität**.

- Links die Liste **behalten**, darunter **aussortiert** – sortierbar nach jeder Spalte.
- **Auffällig** heißt: ein Wert weicht deutlich vom Rest der Nacht ab (Doppelsterne, Strichspur, unscharf, Wolken/Dunst, wenig Signal, Hintergrund hell).
- **Automatisch**: »auffällige aussortieren«, »schlechteste x % aussortieren« oder nach einem Messwert mit Grenze.
- **gleiche Helligkeit**: alle Bilder mit derselben Streckung zeigen – Wolken und Dämmerung fallen so sofort auf.

Geblinkt wird **je Nacht**, damit die Qualität innerhalb einer Nacht verglichen wird. Aussortieren **merkt nur vor** – auch über mehrere Nächte. Zum Schluss kommen alle vorgemerkten auf einmal in den Papierkorb.

### Tastatur
- ↑ ↓ ← → Bild zurück / vor · **X** aussortieren / zurückholen · **Z** rückgängig · **Tab** Liste wechseln
- **Leertaste** abspielen / anhalten · **+ −** zoomen · **0** einpassen · **1 2 3** = 100 / 200 / 300 %
- Umschalt + Pfeile verschiebt den Ausschnitt · Doppelklick: 100 % ↔ einpassen
- Trackpad: zwei Finger verschieben, spreizen oder ⌘ + Scrollen zoomt

## 5 · weiter zu stacken

Alles vorgemerkte kommt in den Papierkorb, die Nächte gelten als **gesichtet** – weiter geht es in »stacken«.
