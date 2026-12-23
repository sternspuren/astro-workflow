# bearbeiten

Aus dem Stack wird das fertige Bild – Schritt für Schritt. Jeder Schritt arbeitet mit dem Ergebnis des vorigen; rechts siehst du **vorher** und **nachher**, mit Zoom.

- **überspringen** lässt einen Schritt aus. Wird ein Schritt neu gemacht, gelten die späteren nicht mehr.
- Fehlt ein Programm (GraXpert, RC-Astro), wird der Schritt übersprungen – links steht dann »übersprungen – … fehlt«.
- **rezept: alle schritte →** wendet alle gespeicherten Einstellungen des Projekts nacheinander an – ideal für den nächsten, tieferen Stack.

Die Reihenfolge ist bewusst gewählt: Alles bis »entrauschen« arbeitet am **linearen** (noch dunklen) Bild, erst »strecken« macht es sichtbar.

## 1 · stack wählen

Welcher Stack wird bearbeitet? Jeder Stack hat seinen eigenen Arbeitsstand. Die Einstellungen merkt sich das **Projekt** als Rezept.

**kanäle zusammenführen** erscheint nur, wenn das Projekt Stacks mit verschiedenen Filtern hat – z. B. Seestar-Nächte mit IR-Cut und mit LP, oder Mono-Stacks mit R, G, B, Ha, OIII, SII.

- Die App erkennt jeden Stack als Baustein: Mono-Stack = ein Kanal, Farbstack mit IR-Cut = R, G, B, Farbstack mit LP/Dualband = Ha (aus Rot) und OIII (aus Grün/Blau).
- Vorgeschlagen werden die passenden Mischungen: **RGB + Ha/OIII** (natürliche Farben, Schmalband verstärkt die Nebel – mit Reglern für den Anteil), **HaRGB**, **RGB**, **SHO** (Hubble-Palette) und **HOO**. Mit nur einem LP-Stack geht schon HOO.
- **mischen →** richtet alle Bausteine am Sternmuster aufeinander aus (auch gedreht, gespiegelt oder mit etwas anderem Maßstab), schneidet auf den gemeinsamen Ausschnitt zu und mischt – noch linear. Das Ergebnis steht oben als eigener Stack und läuft durch alle weiteren Schritte wie jeder andere.
- Bei Mischungen aus Mono-Kanälen und bei HOO/SHO stellt »farbe« auf »nur hintergrund neutral«, weil die Katalog-Farbkalibrierung für das Breitbandbild einer Farbkamera gedacht ist.
- L (Luminanz) wird noch nicht eingemischt.

**mosaik aus mehreren projekten …** setzt fertige Stacks benachbarter Himmelsausschnitte zusammen, z. B. die zwei Panels eines 2×1-Mosaiks. Jedes Panel bleibt ein eigenes Projekt und wird ganz normal gestackt. Hier wählst du je Panel den linearen Stack aus (gleicher Filter, 10–30 % Überlappung). Die App richtet die Panels an den Sternen in der Überlappung aus, gleicht Hintergrund und Helligkeit an, blendet weich über und schneidet auf das Rechteck zu, in dem überall Daten liegen. Das Mosaik wird ein neues Projekt (z. B. »propus-tv-geminorum-mosaik«) und durchläuft danach alle Schritte wie jeder Stack – den Gradienten am besten erst am ganzen Mosaik entfernen.

## 2 · zuschneiden

Schneidet die Ränder ab, die beim Ausrichten der Nächte entstanden sind – **vor** dem Gradienten, damit die Kanten das Hintergrundmodell nicht stören. Die App findet leere Ränder selbst; mit »zusätzlich rundum« schneidest du etwas mehr ab, z. B. gegen rauschige Kanten bei »ganze fläche«.

## 3 · gradient

**GraXpert** entfernt Aufhellungen durch Lichtverschmutzung, Mond und Restvignettierung. Sein KI-Modell erkennt den Hintergrund selbst.

- **abziehen** für Aufhellung durch Licht und Mond – fast immer richtig. **dividieren** für Vignettierung, wenn Flats fehlen.
- Mehr **Glättung** lässt großflächige Nebel eher stehen.

## 4 · farbe

Siril bestimmt per **Plate-Solving**, wohin das Bild zeigt, und kalibriert die Farben an den Sternen aus dem Gaia-Katalog (**SPCC**).

- **Sensor** und **Filter** genau wie in Siril benannt; die Kamera schlägt die App aus dem FITS-Kopf vor.
- Für Dualband- und Quadband-Filter gibt es eigene Einstellungen.
- **nur hintergrund neutral – ohne katalog**: gleicht nur die Hintergrundfarbe an – wenn kein Sternkatalog installiert ist oder das Plate-Solving scheitert.

## 5 · schärfen

**BlurXTerminator** am ganzen, noch linearen Bild – es misst an den Sternen, wie unscharf das Bild ist. Deshalb **vor** dem Trennen der Sterne.

## 6 · sterne trennen

**StarXTerminator** trennt das Bild in einen **Hintergrund ohne Sterne** und ein Bild **nur mit Sternen**. Beide werden danach getrennt gestreckt – der Nebel kräftig, die Sterne zurückhaltend – und am Ende wieder zusammengesetzt.

## 7 · entrauschen

**NoiseXTerminator** am Hintergrund ohne Sterne – so stören die Sterne das Entrauschen nicht. Lieber etwas weniger: verlorene Details kommen nicht zurück.

Optional **himmel stärker entrauschen als den nebel**: der dunkle Himmel wird kräftiger entrauscht, die Details im Nebel bleiben.

## 8 · strecken

Aus dem dunklen, linearen Bild wird ein sichtbares. Oben wechselst du zwischen **hintergrund** und **sterne** – »hintergrund und sterne strecken« wendet beide Einstellungen auf einmal an.

- Verknüpfte Streckung über alle Farben, die Farbe aus Schritt 4 bleibt erhalten.
- **helligkeit hintergrund** bestimmt, wie hell der Himmel wird, **schatten (σ)** wie tief das Schwarz.
- Sterne lieber zurückhaltend strecken – sonst werden sie groß und weiß.

## 9 · kurven

Kontrast, Helligkeit und Farbe mit Kurven.

- **wirkt auf**: überall · nebel (helle Bereiche über der Schwelle) · himmel (dunkle Bereiche darunter) · farbe (ein Farbbereich, z. B. Türkis/OIII kräftigen, ohne das Rot/Hα zu übersättigen).
- **schwelle** und **weichheit** formen die Maske; **maske anzeigen** färbt rot, was betroffen ist; **schwelle automatisch** schlägt einen Wert vor.
- **rgb** wirkt auf alle Farben gleich, **rot/grün/blau** einzeln, **luminanz** nur auf die Helligkeit.
- Klick setzt einen Punkt, Ziehen verschiebt ihn, Doppelklick entfernt ihn. Schnellwahl: gerade · leichtes s · kräftiges s · aufhellen.
- Wurden die Sterne getrennt, haben sie oben eine eigene Kurve.

## 10 · sterne einsetzen

Die gestreckten Sterne kommen zurück ins Bild.

- **sterne** unter 1 lässt die Sterne zurücktreten und den Nebel wirken.
- **überlagern (screen)**: natürlich, keine ausgebrannten Kerne – oder **addieren**: kräftiger, Kerne werden schneller weiß.
- Die **sättigung gesamt** wirkt zum Schluss auf das ganze Bild.

## 11 · speichern

Das fertige Bild speichern: **TIFF 16 bit** für die Weiterarbeit (Photoshop, Affinity), **JPG** zum Zeigen, **FITS** für Siril oder PixInsight.

Für Fotos-Mediathek, Webseite und Druck – mit Titel, Beschreibung und Ort – geht es in »teilen« weiter.
