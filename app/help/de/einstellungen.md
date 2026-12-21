# einstellungen

Alle Einstellungen gelten für diesen Rechner. Gespeichert wird erst mit **speichern**.

## orte

Vier Orte mit klaren Aufgaben:

- **eingang**: hierher kommen neue Aufnahmen, z. B. von NINA nach jeder Nacht. Die App überwacht ihn.
- **rohdaten**: alle Aufnahmen je Objekt und Nacht, unverändert und geprüft – die Sicherung. Gern auf dem NAS. Hier wird nichts bearbeitet.
- **arbeitsvorrat**: lokal auf der SSD. Kopie der Projekte, die noch nicht fertig sind – hier laufen sichten, BXT, Blink und Stacken schnell und ohne Netzwerk.
- **archiv**: abgeschlossene Projekte (Stacks, Master, fertige Bilder).

Tipp: Liegen Eingang und Rohdaten in **derselben Freigabe** auf dem NAS, wird beim Ablegen direkt verschoben statt über den Rechner kopiert. Unter Windows NAS-Ordner als Laufwerksbuchstabe (`Z:\astro`) oder Netzwerkpfad (`\\nas\astro`) eintragen.

## sprache

Deutsch oder English. Gilt nach einem Neustart der App – Oberfläche, Hilfe und die vorgeschlagenen Texte.

## programme

- **Siril** 1.4 oder neuer (siril.org) – **Pflicht**: kalibrieren, stacken, Farbkalibrierung.
- **GraXpert** (graxpert.com) – optional: Gradient entfernen.
- **rc-astro** (BlurXTerminator, NoiseXTerminator, StarXTerminator, mit Lizenz) – optional.

Die App sucht die Programme selbst. Liegen sie woanders, den Pfad hier eintragen. Fehlt ein optionales Programm, werden seine Schritte übersprungen.

## teilen

Was in Titel, Beschreibung und Siegel deiner Bilder steht:

- **fotograf**, **siegel-text** (z. B. deine Webseite – leer = kein Siegel), **fotos-album** (nur Mac).
- **ort zu hause**, **koordinaten zu hause** und **umkreis**: Liegt ein Aufnahmeort in diesem Umkreis, setzt die App statt genauer Koordinaten deinen Ortsnamen ein. Die Koordinaten bleiben auf diesem Rechner.

## regeln

- **eine nacht beginnt um**: Aufnahmen vor dieser Uhrzeit zählen zur Nacht davor – so bleibt eine Session über Mitternacht in einem Ordner. Maßgeblich ist die Ortszeit am Teleskop.
- **kalibrier-bibliothek**: Darks und Bias werden nach Kamera, Gain, Offset, Temperatur und Belichtung abgelegt.
