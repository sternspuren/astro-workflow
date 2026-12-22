# holen

Hier kommen neue Aufnahmen in die App. Die App prüft sie, erkennt anhand des FITS-Kopfs, was es ist (Objekt, Nacht, Kamera, Filter, Light/Flat/Dark/Bias), und legt alles ordentlich in den **Rohdaten** ab – der Sicherung, in der nichts bearbeitet wird.

Mit **↺ neu beginnen** unten links leerst du die Anzeige von »holen« und setzt die anderen Phasen zurück. Dateien im Eingang und in den Rohdaten bleiben dabei unberührt.

## 1 · quellen wählen

Woher kommen die neuen Aufnahmen?

- **eingang**: der Ordner, in den NINA (oder du) nach jeder Nacht die Dateien schiebt. Die App überwacht ihn und zeigt, wie viele Bilder, ZIPs und sonstige Dateien darin liegen.
- **weitere quellen**: ZIP-Dateien (z. B. von Starfront oder aus der Seestar-App), Ordner oder einzelne Dateien – einfach in das Feld ziehen oder über »+ zip-datei« / »+ ordner« wählen.

Ist der Eingang nicht erreichbar (NAS aus, WLAN weg), sagt die App das, statt hängen zu bleiben. Zusätzliche Quellen kannst du trotzdem nutzen.

## 2 · prüfen & entpacken

ZIP-Dateien werden in den Arbeitsordner entpackt. Dabei wird die **Prüfsumme jeder Datei** kontrolliert. Ist ein ZIP beschädigt, steht es rot da.

**Wichtig:** Aufnahmen im Teleskop oder in der Cloud erst löschen, wenn hier alles grün ist.

## 3 · erkennen & zuordnen

Die App liest den FITS-Kopf jeder Datei und bildet **Gruppen** – je Objekt, Nacht, Gerät, Typ und Filter. Du prüfst nur noch, ob die Zuordnung stimmt:

- **kommt zu**: zu einem bestehenden Objekt, als neues Projekt, in die Kalibrier-Bibliothek (Darks, Bias) oder »nicht übernehmen«.
- Mehrere Zeilen markieren (⇧ / ⌘) und eine davon umstellen – dann gilt die Wahl für alle markierten.
- **Hinweise** erscheinen bei Auffälligkeiten: Offset zu niedrig (Pixel bei 0), Kühlung nicht erreicht, »Bias« mit Flat-Belichtung (wird als Flat-Dark erkannt).
- **Dubletten**: Bilder, die es in den Rohdaten schon gibt, erkennt die App am Aufnahmezeitpunkt, der Belichtung, der Kamera und der Größe. Komplett doppelte Gruppen werden automatisch übersprungen.

Die »Nacht« ist das Datum des Abends. Aufnahmen nach Mitternacht zählen noch zur selben Nacht (Grenze in den Einstellungen).

## 4 · ablegen

Die Gruppen kommen in die Rohdaten, sortiert nach Objekt und Nacht:
`10_objekte/<objekt>/rohdaten/<nacht>_<gerät>/lights_<filter>/`

- Liegen Eingang und Rohdaten auf **demselben NAS**, wird direkt verschoben – das geht sofort.
- Sonst wird jede Datei **kopiert und per Prüfsumme verglichen**, bevor das Original entfernt wird.
- Optional kopiert die App Lights und Flats zusätzlich in den **Arbeitsvorrat** auf der lokalen SSD, damit sichten und stacken ohne Netzwerk schnell laufen.
- Das Ablegen läuft im Hintergrund weiter, auch wenn du schon in einer anderen Phase bist – und übersteht sogar einen Neustart.

Danach geht es mit **in sichten öffnen** weiter.

**Nichts Neues dabei?** Liegen alle Bilder schon in den Rohdaten, heißt der Knopf **»eingang aufräumen →«**: ZIP-Dateien in den Papierkorb, entpackte Kopien weg, bei »verschieben« auch die doppelten Originale im Eingang. Hat das Laufwerk keinen Papierkorb (typisch beim NAS), landen sie im Ordner »_papierkorb astro workflow« oben auf dem Laufwerk – dort von Hand löschen.
