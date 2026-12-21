# Trainingsdaten und TFLite-Modell

Optional kann statt der Regel-Logik ein TensorFlow-Lite-Modell klassifizieren, das mit Bildern des eigenen
Bunkers trainiert wurde. Ist kein Modell vorhanden, lässt es sich nicht laden oder liegt seine Konfidenz unter
`classifier.tflite_min_confidence` (Standard 0,5), greift automatisch die Regel-Logik. Den Grund zeigt das Dashboard.

## 1. Bilder sammeln

- Jedes verarbeitete Bild wird unter `data/train/voll/`, `data/train/fast_leer/` bzw. `data/train/leer/`
  gespeichert (`storage.save_images: true`). Dateiname `JJJJMMTT_HHMMSS_ffffff_<quelle>.jpg`, Metadaten in `data/fuellstand.db`.
- Eigene Fotos per **Upload** (oder `POST /api/upload` mit `mode=train_only` und `label`) hinzufügen.
- Speicherlimit: `storage.max_images` (Standard 5000) und `storage.max_mb` (Standard 2000). Bei Überschreitung
  werden zuerst die ältesten **unbestätigten** Bilder gelöscht.

## 2. Labeln

In der **Galerie** jedes Bild mit dem richtigen Label bestätigen bzw. korrigieren (✔). Die Datei wird dabei in den
passenden Ordner verschoben, Korrekturen erscheinen im Ereignisprotokoll. Mehrfachauswahl und Löschen sind möglich.

Empfehlung: **mindestens 50 bestätigte Bilder je Klasse**, mit Tag- und Nachtaufnahmen und unterschiedlichen
Füllständen innerhalb einer Klasse.

## 3. Exportieren

Galerie → **ZIP (bestätigte)** oder `GET /api/export.zip?verified=1`.

## 4. Trainieren (am besten auf einem PC)

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements-train.txt
python scripts/train_model.py --zip fuellstand_trainingsdaten_*.zip --config config.yaml --out modell/
```

| Option | Standard | Bedeutung |
|---|---|---|
| `--data <ordner>` | `data/train` | Ordner mit `voll/`, `fast_leer/`, `leer/` (alternativ zu `--zip`) |
| `--zip <datei>` | – | ZIP-Export aus der Galerie |
| `--out <ordner>` | `data/models` | Zielordner für `model.tflite` und `model.json` |
| `--arch cnn\|mobilenet` | `cnn` | kleines CNN oder MobileNetV2-Transfer-Learning (besser bei vielen Bildern) |
| `--size` | `128` | Eingabegröße in Pixeln |
| `--epochs` | `25` | Trainingsepochen |
| `--batch` | `16` | Batchgröße |
| `--val-split` | `0.2` | Anteil Validierungsdaten |
| `--config config.yaml` | – | ROI aus der Agent-Konfiguration übernehmen (empfohlen) |
| `--no-roi` | – | ganzes Bild verwenden |
| `--quantize` | – | dynamische Quantisierung (kleiner, schneller) |

Ausgabe: `model.tflite` und `model.json` (Labels, Vorverarbeitung, ROI-Nutzung).

## 5. Einsetzen

1. Auf dem Pi eine TFLite-Laufzeit installieren: `bash install.sh --tflite` bzw.
   `.venv/bin/pip install -r requirements-tflite.txt` (`ai-edge-litert`, alternativ `tflite-runtime`).
2. *Einstellungen → Klassifikation & Modell* → `model.tflite` und `model.json` hochladen
   (oder `POST /api/model/upload`).
3. Verfahren **TensorFlow-Lite** wählen → speichern.
4. Im Dashboard prüfen, ob das Modell aktiv ist und kein Rückfall gemeldet wird.

Entfernen: *Modell löschen* bzw. `DELETE /api/model`, danach ist wieder die Regel-Logik aktiv.

## Hinweis zu den Test-Fixtures

`tests/fixtures/demo_model/` enthält ein winziges, auf den synthetischen Demobildern trainiertes Modell. Es dient
nur den automatischen Tests und ist **nicht** für den echten Bunker geeignet.
