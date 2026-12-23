# TODO

## Offen

### Inbetriebnahme
- [ ] Hardware-Test: Installation per `install.sh` auf dem Raspberry Pi (Bookworm 64-bit), Dienst läuft stabil
- [ ] Einrichtungsassistent auf dem Pi mit echter Reolink-Kamera durchlaufen (RTSP-Test inkl. Digest-Anmeldung, Livebild, Fehlermeldungen)
- [ ] Kamerasuche (ONVIF WS-Discovery) im echten Heimnetz prüfen; Reolink-ONVIF ggf. in der Kamera aktivieren
- [ ] Schreibrechte für `config.yaml`/`.env` unter systemd bzw. Docker im echten Betrieb bestätigen
- [ ] Reolink-Kamera am Bunker montieren, RTSP aktivieren, Substream-URL testen (*Einstellungen → Kamera testen*)
- [ ] HTTP-Snapshot-Fallback mit der echten Kamera prüfen
- [ ] Kalibrierung am echten Bunker: ROI, HSV-Farbbereich der Hackschnitzel, Gewichte, Schwellen ([docs/KALIBRIERUNG.md](docs/KALIBRIERUNG.md))
- [ ] Nachtverhalten (IR-Modus) prüfen und Gewichtung bzw. Beleuchtung anpassen
- [ ] Glättung/Intervall nach einigen Tagen Betrieb feinjustieren

### Integration
- [ ] Home Assistant: eigenen Benutzer + Long-Lived Token anlegen, in `.env` eintragen, Test über die Weboberfläche
- [ ] HA-Automation(en) und Dashboard-Karte nach [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md) einrichten
- [ ] WhatsApp über bestehende WAHA-Instanz einrichten und Testnachricht senden
- [ ] `general.public_base_url` setzen, damit Bild-Links in HA/Webhook funktionieren

### Modell
- [ ] Mindestens 50 bestätigte echte Bilder je Klasse sammeln (Tag und Nacht)
- [ ] TFLite-Modell mit echten Bildern trainieren, einsetzen und mit der Regel-Logik vergleichen

### Projekt
- [ ] Optional: CI für die Tests (GitHub Actions) – muss manuell angelegt werden

## Erledigt

- [x] Projektgerüst, Konfiguration (YAML + `.env`, Maskierung von Geheimnissen)
- [x] RTSP-Quelle (OpenCV/ffmpeg) mit Wiederholversuchen, Backoff und HTTP-Snapshot-Fallback
- [x] Regel-Klassifikator (OpenCV) mit Hysterese, Glättung per Mehrheitsentscheid
- [x] TFLite-Klassifikator mit Rückfall auf die Regeln, Trainingsskript (CNN/MobileNetV2)
- [x] Weboberfläche: Dashboard, Ereignisse, Galerie, Upload, Kalibrierung, Einstellungen
- [x] SQLite-Ereignisprotokoll und rotierende Logdatei
- [x] Home Assistant per Long-Lived Token (`sensor.fuellstand`), Webhook, REST-Sensor
- [x] WhatsApp: WAHA, CallMeBot, Twilio
- [x] Basic-Auth und API-Token
- [x] `install.sh`, systemd-Unit, Docker
- [x] 89 automatische Tests
- [x] Dokumentation: README, CHANGELOG, TODO, docs/ (API, Home Assistant, Kalibrierung, Training)
- [x] Release `v1.0.0` veröffentlicht (Tag auf dem Merge-Commit von PR #1)
- [x] Release `v1.1.0` veröffentlicht (Einrichtungsassistent, Tag auf dem Merge-Commit von PR #4)
- [x] Lizenz festgelegt: MIT (`LICENSE`), Versionsangabe `__version__` im Code
- [x] Einrichtungsassistent beim Erststart, Kamera-URL aus IP/Benutzer/Passwort, Kamerasuche, ROI per Finger/Maus
- [x] Geheimnisse nur in der `.env` (atomar, 600), CSRF-Schutz, Sicherung/Wiederherstellung der Konfiguration
