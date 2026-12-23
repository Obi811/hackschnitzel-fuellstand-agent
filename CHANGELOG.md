# Changelog

Alle nennenswerten Änderungen an diesem Projekt werden in dieser Datei dokumentiert.
Format nach [Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionierung nach [Semantic Versioning](https://semver.org/lang/de/).

## [Unveröffentlicht]

### Hinzugefügt
- Versionsangabe im Code (`fuellstand.__version__ = "1.0.0"`), zusätzlich als Feld `version` in `GET /api/status`
- Lizenzdatei `LICENSE` (MIT)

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

[Unveröffentlicht]: https://github.com/Obi811/hackschnitzel-fuellstand-agent/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/Obi811/hackschnitzel-fuellstand-agent/releases/tag/v1.0.0
