# REST-API

Alle Endpunkte liefern JSON (außer Bild- und ZIP-Downloads). Basis-URL im Beispiel: `http://raspberrypi.local:8080`.
Fehler haben das Format `{"ok": false, "error": "…"}` mit passendem HTTP-Status (400, 404, 502).

## Anmeldung

Ohne `auth.enabled` sind alle Endpunkte offen. Mit `auth.enabled: true`:

| Zugriff | Wie |
|---|---|
| Weboberfläche und API | HTTP-Basic-Auth mit `auth.username` / `auth.password` |
| nur `/api/*`, wenn `auth.api_token` gesetzt ist | `Authorization: Bearer <token>`, `X-API-Token: <token>` oder `?token=<token>` |
| `GET /api/status` ohne Anmeldung | `auth.status_public: true` |
| immer offen | `GET /health`, `/static/*` |

Ohne gültige Anmeldung antwortet der Agent mit `401 Anmeldung erforderlich`.

**CSRF-Schutz:** Schreibende Aufrufe (POST/DELETE), die ein Browser von einer fremden Webseite schickt
(`Sec-Fetch-Site: cross-site` oder fremder `Origin`/`Referer`), werden mit `403` abgewiesen. Skripte, `curl` und
Home Assistant senden diese Header nicht und sind nicht betroffen; die Anmeldung bzw. das API-Token gilt wie gehabt.

## Status, Verlauf, Ereignisse

### `GET /api/status`
Aktueller geglätteter Status, gedacht für den Home-Assistant-REST-Sensor.

| Feld | Bedeutung |
|---|---|
| `label` | geglätteter Status: `voll`, `fast leer`, `leer` oder `null` (noch keine Messung) |
| `raw_label` | Ergebnis der letzten Einzelmessung vor der Glättung |
| `previous_label` | Status vor dem letzten Wechsel |
| `confidence`, `confidence_pct` | Konfidenz 0–1 bzw. in Prozent |
| `score` | Regel-Score 0–1 (bei TFLite ggf. `null`) |
| `engine` | verwendetes Verfahren der letzten Messung |
| `source` | Herkunft des Bildes (z. B. `kamera`, `upload`) |
| `timestamp` | Zeitpunkt der Messung (ISO 8601, Lokalzeit) |
| `image_id` | ID des gespeicherten Bildes |
| `camera_ok`, `last_error` | Kamerazustand und letzter Fehlertext |
| `source_type`, `interval_s`, `engine_setting`, `next_capture` | aktuelle Einstellungen bzw. nächster Abruf |
| `labels` | Liste der möglichen Labels |
| `version` | Version des Agenten (z. B. `1.0.0`) |

### `GET /api/history?hours=24`
Messwerte für das Diagramm (maximal 90 Tage). Liste von `{ts, label, raw_label, confidence, score}`.

### `GET /api/events`
Ereignisprotokoll. Parameter: `level` (`info`, `warning`, `error`), `category` (`status`, `error`, `camera`,
`upload`, `notification`, `label`, `system`, `settings`), `q` (Volltext), `since`, `until` (ISO-Datum),
`limit` (Standard 200, max. 2000), `offset`. Antwort: `{events: [...], categories: {...}, levels: {...}}`.

## Bilder und Upload

### `POST /api/upload` (multipart/form-data)
| Feld | Bedeutung |
|---|---|
| `file` | Bilddatei, mehrfach möglich (`.jpg`, `.jpeg`, `.png`, `.bmp`, `.webp`) |
| `label` | optional: `voll`, `fast leer` oder `leer` |
| `mode` | `classify` (Standard): klassifizieren und Status aktualisieren · `train_only`: nur als Trainingsbild ablegen (Label erforderlich, Bild gilt als bestätigt) |

Antwort: `{ok, results: [{file, ok, image_id, label, raw_label, confidence, stored_label} …]}`.

### `POST /api/capture`
Nimmt sofort ein Bild von der konfigurierten Quelle auf und verarbeitet es. Antwort `{ok, status}`, bei Kamerafehler HTTP 502.

### `GET /api/images`
Galerie. Parameter: `label`, `verified` (`1`/`0`), `source`, `page` (ab 1), `per_page` (Standard 48, max. 200).
Antwort: `{images, page, per_page, total, stats}`.

### `GET /api/images/<id>/file` · `GET /api/latest.jpg`
Bilddatei (JPEG) eines Eintrags bzw. das zuletzt verarbeitete Bild.

### `POST /api/images/<id>/label`
Body `{"label": "leer"}`. Bestätigt oder korrigiert das Label und verschiebt die Datei. Korrekturen werden protokolliert.

### `DELETE /api/images/<id>`
Löscht ein Bild.

### `POST /api/images/bulk`
- `{"action": "delete", "ids": [1, 2]}`
- `{"action": "label", "label": "voll", "ids": [1, 2]}`

### `GET /api/export.zip?label=&verified=1`
Trainingsdaten als ZIP (Ordner je Label). `verified=1` exportiert nur bestätigte Bilder.

## Kalibrierung

### `POST /api/preview`
Body (optional): `{"image_id": 123, "rules": {…}}`. Klassifiziert ein Bild mit den gespeicherten Regeln,
überschrieben durch `rules`. Ohne `image_id` wird das letzte Bild verwendet.
Antwort: `{ok, image (Data-URL mit eingezeichnetem ROI und Masken), result, width, height}`.
`result` enthält `label`, `confidence`, `score`, `engine`, `features` (`color`, `brightness`, `edges`), `probabilities`, `note`.

### `POST /api/calibrate/auto`
Body (optional): `{"rules": {…}}`. Berechnet die Schwellen aus den bestätigten Bildern (maximal 600).
Antwort: `{ok, threshold_voll, threshold_fast_leer, medians, counts, accuracy}`. Die Werte werden **nicht**
automatisch gespeichert. Fehler (HTTP 400), wenn eine Klasse keine bestätigten Bilder hat oder die Mediane nicht
in der Reihenfolge voll > fast leer > leer liegen.

## Einstellungen

### `GET /api/settings`
Gesamte Konfiguration. Geheimnisse sind leer und stattdessen mit `<name>_set: true` gekennzeichnet (z. B.
`camera.password_set`). `_env_keys` listet alle Werte aus `.env`/Umgebung, `_fixed_env` nur die, die von außen
festgelegt sind und sich über die Oberfläche nicht ändern lassen.

### `POST /api/settings`
JSON-Objekt mit den zu ändernden Abschnitten, z. B. `{"source": {"interval_s": 120}}`. Wird geprüft
(Intervall ≥ 5 s, gültige Quelle/Verfahren/Anbieter, Schwelle voll > fast leer, Glättungsfenster 1–50,
Passwort bei aktivierter Anmeldung) und in `config.yaml` gespeichert; Passwörter und Tokens landen in der `.env`
(leer = unverändert). Antwort `{ok, env_overrides, fixed_env}` bzw. `{ok: false, errors: [...]}`. `fixed_env` nennt
Werte, die durch eine Umgebungsvariable festgelegt sind und nach einem Neustart wieder gelten würden.

### `GET /api/config/export`
Konfiguration als YAML-Datei zum Sichern (`Content-Disposition: attachment`), **ohne** Passwörter, Tokens,
API-Keys und installationsspezifische Pfade.

### `POST /api/config/import`
Sicherung einspielen: Datei im multipart-Feld `file` oder YAML direkt im Body (max. 512 KB). Enthaltene Geheimnisse
werden ignoriert, die Werte werden wie bei `POST /api/settings` geprüft. Antwort
`{ok, sections, ignored_secrets, fixed_env}` bzw. `{ok: false, errors: [...]}`.

## Einrichtungsassistent

Solange die Einrichtung nicht abgeschlossen ist (`setup.completed` nicht `true` und keine Kamera konfiguriert),
leiten HTML-Seiten auf `/einrichtung` um; API-Aufrufe werden nicht umgeleitet. Nach dem Abschluss gelten für die
Seite und alle Endpunkte die normale Anmeldung bzw. das API-Token.

| Endpunkt | Beschreibung |
|---|---|
| `GET /api/setup/state` | `{needs_setup, completed, camera_configured, config, urls}` – `config` wie `GET /api/settings` (Geheimnisse maskiert), `urls.rtsp`/`urls.snapshot` mit `***` statt Passwort |
| `POST /api/setup/save` | Teilkonfiguration speichern, erlaubt sind `auth` (nur `username`/`password`), `camera`, `source`, `rules`, `smoothing`, `homeassistant`, `whatsapp`, `general`. Kamera-URLs werden aus `camera.host` usw. gebildet. Antwort `{ok, fixed_env, urls}` bzw. `400 {ok: false, errors}` |
| `POST /api/setup/camera/test` | optional `{"camera": {…}}` (wird vorher gespeichert), dann Diagnose. Erfolg: `{ok: true, via: "rtsp"\|"http", code, message, warning, width, height, image (Data-URL), urls}`. Fehler: `502` mit `code` (`config`, `dns`, `unreachable`, `rtsp_off`, `auth`, `path`, `stream`, `http`) und verständlichem `error` |
| `POST /api/setup/discover` | ONVIF-WS-Discovery per Multicast (ca. 3 s, kein Portscan). Antwort `{ok, cameras: [{ip, name, hardware, xaddrs}]}`; `502`, wenn Multicast nicht möglich ist |
| `POST /api/setup/complete` | prüft Benutzer, Passwort und Kamera, setzt `setup.completed`, aktiviert die Anmeldung und startet den Kamera-Abruf (ohne Neustart). Antwort `{ok, fixed_env, redirect}` bzw. `400 {ok: false, errors}` |

## Tests

| Endpunkt | Wirkung |
|---|---|
| `POST /api/test/webhook` | sendet einen Test-Webhook (`event: "test"`) an alle konfigurierten URLs |
| `POST /api/test/homeassistant` | schreibt den aktuellen Status per Token nach Home Assistant |
| `POST /api/test/whatsapp` | sendet eine WhatsApp-Testnachricht über den gewählten Anbieter |
| `POST /api/test/camera` | holt ein Bild mit den gespeicherten Kameraeinstellungen (Data-URL in `image`) |

## TFLite-Modell

| Endpunkt | Beschreibung |
|---|---|
| `GET /api/model` | `{runtime_available, model_present, loaded, labels, input_shape, error}` |
| `POST /api/model/upload` | multipart: `model` (`.tflite`, Pflicht), dazu `meta` (`model.json`) oder `labels` (`labels.txt`) |
| `DELETE /api/model` | entfernt das Modell, danach ist die Regel-Logik aktiv |

## Sonstiges

`GET /health` liefert ein Lebenszeichen und ist immer ohne Anmeldung erreichbar.

## Beispiele

```bash
# Status abfragen (mit API-Token)
curl -H "Authorization: Bearer $TOKEN" http://raspberrypi.local:8080/api/status

# Bild klassifizieren
curl -F "file=@bild.jpg" http://raspberrypi.local:8080/api/upload

# Bild nur als Trainingsbild "leer" ablegen
curl -F "file=@bild.jpg" -F "label=leer" -F "mode=train_only" -H "X-API-Token: $TOKEN" \
     http://raspberrypi.local:8080/api/upload

# Sofortaufnahme
curl -X POST -H "X-API-Token: $TOKEN" http://raspberrypi.local:8080/api/capture

# Bestätigte Trainingsdaten herunterladen
curl -o training.zip -H "X-API-Token: $TOKEN" "http://raspberrypi.local:8080/api/export.zip?verified=1"
```
