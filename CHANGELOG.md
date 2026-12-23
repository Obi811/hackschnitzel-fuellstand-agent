# Changelog

Alle nennenswerten Änderungen an diesem Projekt werden in dieser Datei dokumentiert.
Format nach [Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionierung nach [Semantic Versioning](https://semver.org/lang/de/).

## [Unveröffentlicht]

## [1.1.0] – 2026-12-23

### Hinzugefügt
- Versionsangabe im Code (`fuellstand.__version__`), zusätzlich als Feld `version` in `GET /api/status`
- Lizenzdatei `LICENSE` (MIT)
- **Einrichtungsassistent** unter `/einrichtung`: Beim Erststart leitet die Weboberfläche automatisch dorthin um.
  Sechs Schritte (Zugangsschutz, Kamera, Bildausschnitt, Prüfintervall, Benachrichtigungen, Zusammenfassung),
  am Handy bedienbar, Abschluss ohne Neustart. Aus den Einstellungen erneut startbar, Werte vorausgefüllt.
- Kamera-Eingabe per IP/Hostname, Benutzer, Passwort, Port, Kanal, Stream und Codec. Die Reolink-RTSP- und
  Snapshot-URL wird daraus gebildet (`camera.host`, `url_mode`, `rtsp_port`, `http_port`, `channel`, `stream`,
  `codec`). Eigene URL weiterhin möglich.
- Kameratest im Assistenten mit Livebild und Fehlerdiagnose: Name nicht auflösbar, nicht erreichbar, RTSP nicht
  aktiviert, falsche Anmeldung, falscher Pfad
- Kamerasuche im Heimnetz per ONVIF-WS-Discovery-Multicast (kein Portscan)
- Bildausschnitt (ROI) direkt auf dem Livebild mit Finger oder Maus aufziehen, verschieben und skalieren
- Testknöpfe für Home Assistant und WhatsApp im Assistenten
- Konfiguration sichern und wiederherstellen (*Einstellungen → Sicherung*, `GET /api/config/export`,
  `POST /api/config/import`), immer ohne Passwörter und Tokens
- Einstellungsseite: neue Kamerafelder, Link zum Assistenten, Tab „Sicherung“
- CSRF-Schutz für schreibende Aufrufe aus dem Browser (`Origin`/`Sec-Fetch-Site`); Skripte und API-Token sind
  nicht betroffen
- Neue API-Endpunkte `/api/setup/state|save|camera/test|discover|complete` und neues Feld `_fixed_env` in
  `GET /api/settings`
- 21 neue Tests (insgesamt 89)

### Geändert
- Passwörter und Tokens aus der Weboberfläche werden nur noch in die `.env` geschrieben, nie mehr in die
  `config.yaml`: atomar, mit Rechten 600, Injection über Zeilenumbrüche wird abgefangen. Altlasten in der
  `config.yaml` werden beim nächsten Speichern in die `.env` verschoben. Speicherort über `FA_ENV_FILE`
  einstellbar (Docker: `data/.env`).
- Werte aus der eigenen `.env` lassen sich jetzt über die Weboberfläche ändern. Als „festgelegt“ gelten nur
  noch Werte, die von außen (systemd/Docker) gesetzt werden.
- `install.sh`: setzt `.env` immer auf Rechte 600, gibt dem Dienstbenutzer Schreibrecht auf den
  Programmordner (für atomares Speichern) und nennt am Ende die Adresse des Assistenten
- `.env.example`: Kamerazeilen auskommentiert, da der Assistent die Werte setzt
- `docker-compose.yml`: `FA_ENV_FILE=/app/data/.env`

### Bekannte Einschränkungen
- Weiterhin nicht auf echter Hardware (Raspberry Pi + Reolink-Kamera am Bunker) getestet, auch der
  Einrichtungsassistent und die Kamerasuche nicht.
- Standardschwellen sind auf synthetische Demobilder abgestimmt und müssen am echten Bunker kalibriert werden.

## [1.0.0] – 2026-12-21

### Hinzugefügt
- **Bildquellen:** periodischer RTSP-Snapshot von Reolink-Kameras (Backend OpenCV oder ffmpeg, TCP/UDP,
  Wiederholversuche, Backoff bei Ausfall), Reolink-HTTP-Snapshot als Fallback, Upload über Weboberfläche und
  REST-API, Dummy-Quelle mit synthetischen Demobildern.
- **Klassifikation** in „voll“, „fast leer“, „leer“: OpenCV-Regel-Logik (ROI, HSV-Farbanteil, Helligkeit,
  Kantendichte, Gewichtung, Schwellen, Hysterese) und optional TensorFlow-Lite mit automatischem Rückfall
  auf die Regeln. Glättung per Mehrheitsentscheid.
- **Kalibrierung** in der Weboberfläche: ROI-Editor mit Live-Vorschau, Masken-Overlay, Auto-Kalibrierung der
  Schwellen aus bestätigten Bildern.
- **Trainingsdaten:** Ablage in `data/train/<label>/`, Galerie mit Bestätigen/Umlabeln/Löschen,
  Massenaktionen, ZIP-Export, Speicherlimit mit Rotation; Trainingsskript `scripts/train_model.py` (CNN oder MobileNetV2).
- **Weboberfläche** (Deutsch): Dashboard mit Verlaufsdiagramm, Ereignisprotokoll mit Filtern, Galerie, Upload,
  Kalibrierung, Einstellungen mit Testfunktionen.
- **Ereignisprotokoll** in SQLite und rotierende Logdatei.
- **Home Assistant:** Status als `sensor.fuellstand` per REST-API und Long-Lived Token (empfohlen) mit
  periodischem erneutem Senden, Webhook bei Statuswechsel/periodisch, `GET /api/status` für REST-Sensoren.
- **WhatsApp:** WAHA (Standard), CallMeBot, Twilio, mit Vorlagen, Mindestabstand, wählbaren Übergängen und Meldungen bei Kamerafehlern.
- **Absicherung:** optionale HTTP-Basic-Auth und API-Token, Geheimnisse nur über `.env`, Maskierung in UI, API und Logs.
- **Betrieb:** `install.sh` (venv, systemd-Dienst, optional TFLite), systemd-Unit mit Härtung, Dockerfile und `docker-compose.yml`.
- **Dokumentation:** README, `docs/API.md`, `docs/HOME_ASSISTANT.md`, `docs/KALIBRIERUNG.md`, `docs/TRAINING.md`, TODO.
- **Tests:** 68 pytest-Tests (Klassifikator, Glättung, Konfiguration, API, Auth, Benachrichtigungen, Quellen, TFLite-Demo-Modell).

### Bekannte Einschränkungen
- Nicht auf echter Hardware (Raspberry Pi + Reolink-Kamera am Bunker) getestet.
- Standardschwellen sind auf synthetische Demobilder abgestimmt und müssen am echten Bunker kalibriert werden.

[Unveröffentlicht]: https://github.com/Obi811/hackschnitzel-fuellstand-agent/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/Obi811/hackschnitzel-fuellstand-agent/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Obi811/hackschnitzel-fuellstand-agent/releases/tag/v1.0.0
