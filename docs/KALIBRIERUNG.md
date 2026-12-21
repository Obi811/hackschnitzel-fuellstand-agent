# Kalibrierung am Hackschnitzelbunker

Die Standardwerte sind auf die synthetischen Demobilder abgestimmt. Am echten Bunker müssen ROI, Merkmale und
Schwellen **einmalig eingestellt** werden. Alles geht über die Seite **Kalibrierung** der Weboberfläche,
die Werte landen in `config.yaml` (Abschnitt `rules`).

## Vorbereitung

1. Kamera fest montieren, Zoom und Ausrichtung nicht mehr verändern.
2. Möglichst gleichmäßige Beleuchtung. Der IR-Nachtmodus liefert Graustufenbilder, dann ist das Farbmerkmal 0
   (siehe unten).
3. Einige Tage Bilder sammeln lassen, idealerweise mit einem vollen, einem fast leeren und einem leeren Bunker,
   und diese in der **Galerie** mit dem richtigen Label **bestätigen** (✔).

## Wie die Regel-Logik rechnet

1. Das Bild wird auf den **ROI** zugeschnitten (relative Koordinaten 0–1) und optional weichgezeichnet (`blur`).
2. Drei Merkmale, jeweils 0–1:
   - `color`: Anteil der Pixel im HSV-Bereich `hsv_lower` … `hsv_upper` (Füllgut)
   - `brightness`: mittlere Helligkeit, bei `invert_brightness: true` gilt dunkel = Füllgut
   - `edges`: Kantendichte (Canny, `canny_low`/`canny_high`), normiert auf `edge_norm` (= 100 %)
3. **Score** = gewichteter Mittelwert der Merkmale mit `weight_color`, `weight_brightness`, `weight_edges`
   (negative Gewichte zählen als 0; sind alle 0, gilt nur `color`).
4. **Label:** Score ≥ `threshold_voll` → „voll“, Score ≥ `threshold_fast_leer` → „fast leer“, sonst „leer“.
5. **Hysterese** (`hysteresis`) verschiebt die Schwellen zugunsten des bisherigen Zustands (weniger Flackern an der Grenze).
6. **Konfidenz** 50–100 % je nach Abstand des Scores zur nächsten Schwelle.

## Schritt für Schritt

1. **ROI ziehen:** Rahmen auf die Fläche legen, die sich mit dem Füllstand ändert, z. B. die Bunkerwand bzw.
   der Boden, die beim Leeren sichtbar werden. Keine Ränder, Leitern, Schnecke oder Lichtquellen im ROI.
2. **Farbbereich einstellen:** Die H/S/V-Regler so wählen, dass in der Vorschau nur die Hackschnitzel markiert
   sind. Voreinstellung: H 5–30, S 60–255, V 40–230 (braun/orange). Für Rottöne über 179 hinaus geht z. B. min 170, max 10.
3. **Merkmale gewichten:**
   - Hackschnitzel heben sich farblich von Beton/Stahl ab → Farbe beibehalten.
   - Bei schlechter Farbe oder nachts (IR): Gewicht auf *Helligkeit* oder *Kanten* verlagern. Hackschnitzel haben
     eine unruhige, kantenreiche Oberfläche, eine leere Wand kaum.
4. **Auto-Kalibrierung (🎯):** Mit bestätigten Bildern aller drei Klassen berechnet der Agent die Schwellen als
   Mittelwerte zwischen den Median-Scores der Klassen und zeigt die Trefferquote. Meldet er „Merkmale trennen die
   Klassen nicht …“, zuerst ROI, Farbbereich oder Gewichte verbessern.
5. **Speichern** und einige Zyklen im Dashboard beobachten.

## Glättung

*Einstellungen → Klassifikation:* Der angezeigte Status wechselt erst, wenn in den letzten `smoothing.window`
Aufnahmen mindestens `smoothing.min_votes` dasselbe neue Label haben (Standard 2 von 3). Benachrichtigungen
(HA, Webhook, WhatsApp) beziehen sich immer auf den **geglätteten** Status.

| Symptom | Maßnahme |
|---|---|
| Status flackert | Fenster vergrößern (z. B. 5/3), `hysteresis` erhöhen, ROI enger |
| Wechsel zu träge | Fenster verkleinern, Intervall verkürzen |
| nachts falsch | Gewicht von Farbe auf Helligkeit/Kanten, Beleuchtung, oder TFLite mit Nachtbildern ([TRAINING.md](TRAINING.md)) |

## Standardwerte (`rules`)

| Schlüssel | Standard |
|---|---|
| `roi` | `{x: 0.25, y: 0.15, w: 0.5, h: 0.75}` |
| `hsv_lower` / `hsv_upper` | `[5, 60, 40]` / `[30, 255, 230]` |
| `weight_color` / `weight_brightness` / `weight_edges` | `1.0` / `0.0` / `0.0` |
| `invert_brightness` | `true` |
| `edge_norm`, `canny_low`, `canny_high` | `0.25`, `50`, `150` |
| `threshold_voll` / `threshold_fast_leer` | `0.55` / `0.15` |
| `hysteresis` | `0.03` |
| `blur` | `5` |
