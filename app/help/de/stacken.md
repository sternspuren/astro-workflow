# stacken

**Siril** richtet die vorbereiteten Bilder aus und rechnet sie zusammen – je Filter ein Stack, alle gewählten Nächte gemeinsam. Grundlage sind die Bilder nach »kalibrieren & bxt« und »fein aussortieren«.

Kommt später eine neue Nacht dazu, wird wieder alles zusammen gestackt. Der alte Stack bleibt zum Vergleich liegen.

## 1 · nächte wählen

Projekt wählen, dann die Nächte anhaken, die in den Stack sollen. Hinter jeder Nacht steht, wie viele Bilder bereit sind und ob sie schon fein aussortiert ist.

- **gewichtung**: »nach sternqualität« (schärfere Bilder zählen mehr) oder »alle gleich«.
- **bildausschnitt**: »gemeinsamer bereich« (saubere Ränder, etwas kleiner) oder »ganze fläche« (größer, rauschigere Ränder).

## 2 · stacken

Siril arbeitet in Stufen: Bilder verknüpfen, Sterne finden und ausrichten, ausgerichtete Bilder anwenden, zusammenrechnen (mit Ausreißer-Verwerfung gegen Satelliten und Flugzeuge). Die aktuelle Stufe steht links.

Mit **abbrechen** hältst du Siril an. Die Originale werden dabei nie verändert.

## 3 · ergebnis

Die fertigen Stacks des Projekts mit Bildzahl und Gesamtbelichtung. Die Vorschau ist farbig und automatisch gestreckt – der Stack selbst bleibt linear.

- **speichern unter …** als FITS 32 bit (Original, linear), TIFF 16 bit (linear, zum Weiterbearbeiten) oder JPG (automatisch gestreckt, zum Ansehen).
- **im Finder** öffnet den Ordner.
- **weiter: bearbeiten →** übernimmt den Stack.
