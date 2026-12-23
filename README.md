# Hackschnitzel-Füllstand-Agent

Kamerabasierte Füllstandserkennung für den **Hackschnitzelbunker** einer Heizanlage. Läuft auf dem
Raspberry Pi (Pi 3/4/5, Raspberry Pi OS 64-bit) und hat eine Weboberfläche auf Deutsch.
Ein Bild des Bunkers (Reolink-Kamera per RTSP oder manueller Upload) wird in genau drei Zustände
eingeteilt – **„voll“, „fast leer“, „leer“** – und an **Home Assistant** sowie optional per **WhatsApp** gemeldet.

- **Einrichtungsassistent:** beim Erststart im Browser Schritt für Schritt Zugangsschutz, Kamera (mit Suche im Heimnetz und Livebild), Bildausschnitt, Prüfintervall und Benachrichtigungen einrichten – alles später unter *Einstellungen* änderbar, Sicherung/Wiederherstellung der Konfiguration
- **Bildquellen:** periodischer RTSP-Snapshot (OpenCV oder ffmpeg, Wiederholversuche, Reolink-HTTP-Snapshot als Fallback), Upload über Weboberfläche/REST-API, Dummy-Quelle mit Demobildern
- **Klassifikation:** OpenCV-Regel-Logik (ROI, Farbanteil, Helligkeit, Kanten, kalibrierbar) oder TensorFlow-Lite-Modell, das aus den eigenen Bildern trainiert wird, mit automatischem Rückfall auf die Regeln. Glättung per Mehrheitsentscheid und Hysterese.
- **Trainingsdaten:** jedes Bild landet in `data/train/<label>/`, in der Galerie prüfen, umlabeln, löschen, als ZIP exportieren; Speicherlimit mit Rotation
- **Ereignisprotokoll:** SQLite (Statuswechsel, Kamerafehler, Uploads, Benachrichtigungen, Label-Korrekturen) plus rotierende Logdatei
- **Home Assistant:** REST-API mit Long-Lived Token, Webhook und/oder REST-Sensor (`GET /api/status`)
- **WhatsApp:** WAHA (Standard), CallMeBot, Twilio, mit Vorlagen, Mindestabstand und wählbaren Übergängen

> **Stand v1.0.0:** Die Software ist vollständig und automatisch getestet (68 Tests), wurde aber **noch nicht
> auf echter Hardware** (Pi + Reolink am Bunker) erprobt. Die Erkennungsschwellen sind auf die synthetischen
> Demobilder abgestimmt und **müssen am echten Bunker kalibriert werden** (siehe [docs/KALIBRIERUNG.md](docs/KALIBRIERUNG.md)).
> Offene Punkte: [TODO.md](TODO.md) · Änderungen: [CHANGELOG.md](CHANGELOG.md)

### Weitere Dokumentation

| Dokument | Inhalt |
|---|---|
| [docs/API.md](docs/API.md) | alle REST-Endpunkte mit Parametern, Antworten und Beispielen |
| [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md) | Einbindung per Token (empfohlen), Webhook, REST-Sensor, Beispiel-YAML |
| [docs/KALIBRIERUNG.md](docs/KALIBRIERUNG.md) | ROI, Farb-/Helligkeits-/Kantenmerkmale, Schwellen, Glättung am Bunker einstellen |
| [docs/TRAINING.md](docs/TRAINING.md) | Trainingsdaten sammeln, TFLite-Modell trainieren und einsetzen |
| [CHANGELOG.md](CHANGELOG.md) | Versionshistorie |
| [TODO.md](TODO.md) | offene und erledigte Aufgaben |

---

## Inhalt
1. [Schnellstart ohne Pi/Kamera](#1-schnellstart-ohne-pikamera)
2. [Installation auf dem Raspberry Pi](#2-installation-auf-dem-raspberry-pi)
3. [Konfiguration](#3-konfiguration)
4. [Reolink-Kamera (RTSP)](#4-reolink-kamera-rtsp)
5. [Kalibrierung der Regel-Logik](#5-kalibrierung-der-regel-logik)
6. [Trainingsdaten & TFLite-Modell](#6-trainingsdaten--tflite-modell)
7. [Home Assistant](#7-home-assistant)
8. [WhatsApp](#8-whatsapp)
9. [REST-API](#9-rest-api)
10. [Docker](#10-docker-optional)
11. [Tests](#11-tests)
12. [Troubleshooting](#12-troubleshooting)
13. [Projektstruktur](#13-projektstruktur)

---

## 1. Schnellstart ohne Pi/Kamera

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp config.example.yaml config.yaml        # Quelle steht standardmäßig auf "dummy"
python run.py                             # → http://localhost:8080
```

Beim ersten Aufruf öffnet sich der [Einrichtungsassistent](#einrichtungsassistent-erststart). Wer nur die Demo
ohne Kamera sehen will, überspringt ihn mit `FA__SETUP__COMPLETED=true python run.py`.

Die Dummy-Quelle liest der Reihe nach die synthetischen Demobilder aus `demo_images/`
(voll → fast leer → leer). So lassen sich Statuswechsel, Diagramm, Webhooks und WhatsApp ohne Kamera testen.
Demobilder neu erzeugen: `python scripts/generate_demo_images.py --count 10`.

## 2. Installation auf dem Raspberry Pi

Voraussetzung: Raspberry Pi OS **Bookworm 64-bit** (ARM64), Python ≥ 3.11. Ein Pi 3 reicht für die Regel-Logik
(Intervall ≥ 30 s empfohlen), Pi 4/5 auch für TFLite.

```bash
sudo apt install -y git
git clone https://github.com/Obi811/hackschnitzel-fuellstand-agent.git ~/fuellstand-agent   # oder ZIP entpacken
cd ~/fuellstand-agent
bash install.sh             # mit TFLite-Laufzeit:  bash install.sh --tflite
```

`install.sh` installiert ffmpeg und die Systembibliotheken, legt `.venv` an, kopiert `config.yaml` und `.env`
(mit `chmod 600`), richtet den systemd-Dienst `fuellstand-agent` ein und nennt am Ende die Adresse des
Einrichtungsassistenten, z. B. `http://192.0.2.10:8080/einrichtung`.

### Einrichtungsassistent (Erststart)

Solange die Einrichtung nicht abgeschlossen ist, leitet die Weboberfläche automatisch auf `/einrichtung` um.
Der Assistent funktioniert am Handy wie am PC und führt durch sechs Schritte:

1. **Zugang:** Benutzer und Passwort (mind. 6 Zeichen) für die Weboberfläche
2. **Kamera:** IP/Hostname, Benutzer, Passwort, Sub- oder Hauptstream; unter *Weitere Optionen* RTSP-/HTTP-Port,
   Kanal (NVR/Home Hub), Codec, HTTP-Snapshot-Fallback oder eine eigene RTSP-URL. Die Reolink-RTSP- und
   Snapshot-Adresse wird daraus gebildet (Sonderzeichen im Passwort werden kodiert, angezeigt wird `***`).
   **🔎 Kamera im Netzwerk suchen** findet ONVIF-fähige Kameras per WS-Discovery-Multicast (kein Portscan).
   **📷 Kamera testen** holt ein Livebild und meldet verständlich, woran es hakt: Name nicht auflösbar,
   Kamera nicht erreichbar, RTSP nicht aktiviert (Port 554 zu), Benutzer/Passwort falsch, falscher Pfad/Kanal.
3. **Bildausschnitt:** Rahmen auf dem Livebild mit Finger oder Maus aufziehen, verschieben, Größe ändern;
   dazu eine vorläufige Erkennung (die Schwellen werden später unter *Kalibrierung* angepasst)
4. **Prüfung:** Prüfintervall, Glättung, Bilder speichern, Adresse des Geräts für Bild-Links
5. **Benachrichtigung (optional):** Home Assistant (Token) und WhatsApp über WAHA, jeweils mit Testknopf
6. **Zusammenfassung:** *Einrichtung abschließen* aktiviert die Anmeldung und startet den Kamera-Abruf –
   **ohne Neustart**. Danach fragt der Browser nach Benutzer und Passwort.

Hinweise:
- Bis zum Abschluss ist der Assistent ohne Anmeldung erreichbar – die Einrichtung daher zügig im Heimnetz abschließen.
  Danach sind Assistent und alle seine API-Endpunkte nur noch mit Anmeldung (oder API-Token) erreichbar.
- Später: *Einstellungen → 🧙 Assistent starten* öffnet ihn erneut mit allen Werten vorausgefüllt.
  Passwort-/Token-Felder zeigen nur „(gesetzt)“; **leer lassen = unverändert**.
- Bestehende Installationen mit eingetragener Kamera (RTSP-URL oder `camera.host`, auch über `.env`) werden
  **nicht** umgeleitet und behalten alle Werte. `setup.completed: true|false` in der `config.yaml` erzwingt das
  Verhalten ausdrücklich.
- Die Kamerasuche braucht Multicast im selben Netz; im Docker-Bridge-Netz klappt sie nicht (IP dann von Hand
  eintragen oder `network_mode: host`).

| Aktion | Befehl |
|---|---|
| Status | `systemctl status fuellstand-agent` |
| Live-Log | `journalctl -u fuellstand-agent -f` |
| Logdatei | `data/logs/fuellstand.log` (rotierend, 5 × 1 MB) |
| Neustart | `sudo systemctl restart fuellstand-agent` |
| Update | `git pull && .venv/bin/pip install -r requirements.txt && sudo systemctl restart fuellstand-agent` |

## 3. Konfiguration

Die Werte kommen aus drei Quellen, spätere überschreiben frühere:

1. eingebaute Standardwerte
2. `config.yaml`: wird auch von der Weboberfläche (Einstellungen/Kalibrierung) geschrieben
3. Umgebungsvariablen bzw. `.env` im Format `FA__ABSCHNITT__SCHLÜSSEL=wert`, z. B. `FA__CAMERA__PASSWORD=…`

**Geheimnisse (Passwörter, Tokens) liegen nur in der `.env`, nie in der `config.yaml`.** Assistent und
Einstellungsseite schreiben sie selbst dorthin: atomar (neue Datei + Umbenennen), mit Rechten `600`, Werte
korrekt maskiert; Zeilenumbrüche und Steuerzeichen werden abgelehnt. Die Weboberfläche und die API geben
Geheimnisse nie zurück, sondern nur „gesetzt“; auch in Logs und Fehlermeldungen erscheinen sie als `***`.
Früher in die `config.yaml` geschriebene Geheimnisse zieht der Agent beim nächsten Speichern in die `.env` um.

- Speicherort: `.env` neben der `config.yaml`, abweichend über die Umgebungsvariable `FA_ENV_FILE`
  (im Docker-Container `data/.env`).
- Von Hand in die `.env` eingetragene Werte darf die Weboberfläche dort aktualisieren. Werte, die von außen
  gesetzt werden (z. B. `Environment=` in systemd, `environment:` in Docker), haben Vorrang; die Oberfläche
  weist dann darauf hin, dass sie dort festgelegt sind.
- Listen werden als JSON angegeben: `FA__WEBHOOK__URLS=["http://…"]`.

**Sichern/Wiederherstellen:** *Einstellungen → Sicherung* lädt die Konfiguration als YAML herunter – **ohne**
Passwörter, Tokens und API-Keys – und spielt eine solche Datei wieder ein. Enthaltene Geheimnisse werden beim
Einspielen ignoriert, die vorhandenen bleiben unverändert.

Alle Optionen mit Kommentaren stehen in [`config.example.yaml`](config.example.yaml) und [`.env.example`](.env.example).

**Zugriffsschutz:** `auth.enabled: true` mit Passwort aktiviert HTTP-Basic-Auth für die Weboberfläche und die API.
Zusätzlich kann ein `api_token` gesetzt werden: Für `/api/*` gilt dann auch `Authorization: Bearer <token>`,
`X-API-Token: <token>` oder `?token=<token>`. Schreibende Aufrufe (POST/DELETE) aus einem Browser werden
abgewiesen, wenn sie von einer fremden Webseite kommen (CSRF-Schutz über `Origin`/`Sec-Fetch-Site`); Skripte,
`curl` und Home Assistant senden diese Header nicht und funktionieren wie bisher. Mit `status_public: true` ist `GET /api/status` ohne Anmeldung
erreichbar (praktisch für HA). Für den Zugriff von außen einen Reverse-Proxy mit HTTPS oder VPN nutzen,
Port 8080 **nicht** direkt freigeben.

## 4. Reolink-Kamera (RTSP)

In der Reolink-App bzw. im Web-UI unter *Netzwerk → Erweitert → Server-Einstellungen* **RTSP aktivieren**.
Für die Erkennung reicht der Substream (spart CPU und Bandbreite).

| Modell/Typ | RTSP-URL |
|---|---|
| Die meisten Reolink-Kameras (H.264), Substream | `rtsp://{user}:{password}@KAMERA-IP:554/h264Preview_01_sub` |
| Hauptstream | `rtsp://{user}:{password}@KAMERA-IP:554/h264Preview_01_main` |
| H.265-Modelle (z. B. 4K/8MP) | `rtsp://{user}:{password}@KAMERA-IP:554/h265Preview_01_main` |
| Ältere Firmware | `rtsp://{user}:{password}@KAMERA-IP:554/Preview_01_sub` |
| NVR/Home Hub, Kanal 2 | `rtsp://{user}:{password}@NVR-IP:554/h264Preview_02_sub` |

Am einfachsten trägt man nur `camera.host` (IP/Hostname), Benutzer und Passwort ein (Assistent oder
*Einstellungen*, Feld *Adresse bilden: Automatisch*): Die URL wird dann aus Host, Port, Kanal, Stream und Codec
gebildet. Mit *Eigene URL* (`camera.url_mode: custom`) gilt die eingetragene `rtsp_url` unverändert.

`{user}` und `{password}` werden aus `camera.username`/`camera.password` eingesetzt. Sonderzeichen im
Passwort werden dabei automatisch URL-kodiert. In den Logs erscheint das Passwort als `***`.

- **Backend:** `opencv` (Standard) oder `ffmpeg` (separater Prozess, bei manchen H.265-Streams robuster)
- **Transport:** `tcp` (empfohlen, weniger Bildfehler) oder `udp`
- **Robustheit:** pro Abruf eine neue Verbindung, `retries` Wiederholversuche, danach optional der
  **HTTP-Snapshot-Fallback** (`http://<kamera>/cgi-bin/api.cgi?cmd=Snap&channel=0&user=…&password=…`).
  Fällt die Kamera aus, versucht der Agent es zuerst nach 30 s erneut, dann mit wachsendem Abstand bis zum
  eingestellten Intervall. Ein Ausfall wird **einmal** protokolliert (und optional per WhatsApp gemeldet),
  die Wiederherstellung ebenfalls.
- **Test:** *Einstellungen → Kamera testen* zeigt ein Live-Bild mit den gespeicherten Einstellungen; der
  Einrichtungsassistent testet zusätzlich die Erreichbarkeit von RTSP-Port und Pfad und erklärt Fehler.

Kamera fest montieren, Zoom und Ausrichtung nicht mehr verändern, gleichmäßige Beleuchtung (IR-Nachtmodus
erzeugt Graustufenbilder, siehe Troubleshooting).

## 5. Kalibrierung der Regel-Logik

Seite **Kalibrierung** (Live-Vorschau):

1. **ROI ziehen:** den grünen Rahmen auf den Innenraum des Behälters legen, also den Bereich, der sich mit
   dem Füllstand ändert. Kein Behälterrand und kein Hintergrund im ROI.
2. **Merkmale gewichten:**
   - *Farbe* (Standard): Anteil der Pixel im HSV-Farbbereich des Füllguts. Voreinstellung: braun/orange,
     passend für Hackschnitzel. Für andere Materialien die H/S/V-Regler so einstellen, dass in der Vorschau nur das
     Füllgut orange markiert ist. Ein Farbton-Bereich über 179 hinaus (z. B. Rot: min 170, max 10) wird unterstützt.
   - *Helligkeit:* nützlich, wenn das Füllgut deutlich dunkler oder heller als der leere Behälter ist
     (Invertierung: „dunkel = Füllgut“).
   - *Kanten:* Schüttgut hat eine unruhige Oberfläche mit vielen Kanten, eine leere Wand kaum (gelb markiert).
3. **Schwellen:** Score ≥ *Schwelle voll* → „voll“, ≥ *Schwelle fast leer* → „fast leer“, sonst „leer“.
4. **Auto-Kalibrierung:** Sobald in der Galerie je Klasse einige Bilder **bestätigt** sind, berechnet
   🎯 die Schwellen aus den Median-Scores und zeigt die Trefferquote.
5. **Speichern.**

**Glättung gegen Flackern** (*Einstellungen → Klassifikation*): Der Status wechselt erst, wenn im Fenster der
letzten *N* Aufnahmen mindestens *K* dasselbe neue Label haben (Standard 2 von 3). Zusätzlich verschiebt die
**Hysterese** die Schwellen zugunsten des aktuellen Zustands. Benachrichtigungen werden nur bei Wechseln des
**geglätteten** Status ausgelöst.

## 6. Trainingsdaten & TFLite-Modell

**Ablage:** `data/train/voll/`, `data/train/fast_leer/`, `data/train/leer/`. Dateiname
`JJJJMMTT_HHMMSS_ffffff_<quelle>.jpg`, Metadaten in `data/fuellstand.db`.

**Labeling (Galerie):** Bilder ohne ✔ tragen das automatisch vergebene Label. Ein Klick auf ein Label
bestätigt oder korrigiert das Bild und verschiebt die Datei in den passenden Ordner. Korrekturen werden
im Ereignisprotokoll vermerkt. Mehrfachauswahl, Löschen und ZIP-Export (alle oder nur bestätigte Bilder)
sind möglich. Beim Upload kann das Label direkt vorgegeben werden.

**Speicherlimit:** `storage.max_images` / `storage.max_mb`. Bei Überschreitung werden zuerst die ältesten
**unbestätigten** Bilder gelöscht. Wer nur Statusmeldungen will, schaltet `storage.save_images` aus.

**Training** (empfohlen auf einem PC, auf Pi 4/5 möglich, aber langsam):

```bash
# auf dem PC: ZIP über Galerie → "ZIP (bestätigte)" herunterladen
python -m venv venv && source venv/bin/activate
pip install -r requirements-train.txt
python scripts/train_model.py --zip fuellstand_trainingsdaten_*.zip --config config.yaml --out modell/
# besser bei vielen Bildern: MobileNetV2-Transfer-Learning
python scripts/train_model.py --zip ... --arch mobilenet --epochs 15 --out modell/
```

- `--config config.yaml` übernimmt den ROI aus der Weboberfläche, sodass das Modell denselben Ausschnitt sieht
- Empfehlung: **mindestens 50 bestätigte Bilder je Klasse** mit Tag- und Nachtaufnahmen
- Ausgabe: `model.tflite` und `model.json` (Labels, Vorverarbeitung, ROI-Nutzung)

**Einsetzen:** *Einstellungen → Klassifikation & Modell* → beide Dateien hochladen → Verfahren
„TensorFlow-Lite“ wählen → speichern. Dafür braucht der Pi eine TFLite-Laufzeit
(`bash install.sh --tflite` bzw. `pip install ai-edge-litert`, alternativ `tflite-runtime`).
**Rückfall auf die Regeln:** wenn kein Modell da ist, das Modell sich nicht laden lässt oder seine Konfidenz
unter `tflite_min_confidence` liegt. Der Grund wird im Dashboard angezeigt.

## 7. Home Assistant

Ausführliche Anleitung mit weiteren YAML-Beispielen (Dashboard-Karte, Automationen): [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md).

Es gibt drei Wege, die sich kombinieren lassen.

### Variante A: REST-API mit Long-Lived Token (empfohlen)

Der Agent schreibt den Status direkt als Entität `sensor.fuellstand` in HA. Dafür braucht es in HA weder
eine Webhook-Automation noch Polling. Fehlermeldungen sind eindeutig, z. B. *401 = Token ungültig*.

1. In HA einen eigenen Benutzer anlegen, z. B. `fuellstand` (*Einstellungen → Personen → Benutzer*), und mit
   diesem Benutzer anmelden → *Profil → Sicherheit → Langlebige Zugangstoken → Token erstellen*
2. In der `.env` des Agents eintragen:
   ```ini
   FA__HOMEASSISTANT__ENABLED=true
   FA__HOMEASSISTANT__URL=http://homeassistant.local:8123
   FA__HOMEASSISTANT__TOKEN=eyJhbGciOi...
   ```
3. `sudo systemctl restart fuellstand-agent` → *Einstellungen → Home Assistant → testen*

Die Entität `sensor.fuellstand` hat den Zustand `voll` / `fast leer` / `leer` und die Attribute `confidence` (%),
`previous_label`, `score`, `engine`, `source`, `timestamp` sowie `entity_picture` (Bild-Link, wenn
`general.public_base_url` gesetzt ist).

> Hinweis: Per REST-API gesetzte Zustände vergisst HA bei einem Neustart. Darum sendet der Agent den Status
> zusätzlich alle `push_interval_s` Sekunden (Standard 300) erneut. Nach einem HA-Neustart ist die Entität
> also spätestens nach 5 Minuten wieder da.

Beispiel-Automation (Benachrichtigung über die HA-App):

```yaml
automation:
  - alias: "Füllstand fast leer / leer"
    triggers:
      - trigger: state
        entity_id: sensor.fuellstand
        to: ["fast leer", "leer"]
    actions:
      - action: notify.mobile_app_mein_handy
        data:
          title: "Füllstand: {{ trigger.to_state.state }}"
          message: >-
            Konfidenz {{ state_attr('sensor.fuellstand', 'confidence') }} %
            (vorher: {{ trigger.from_state.state }})
```

### Variante B: Webhook (Push bei Statuswechsel)

Der Agent sendet bei jedem Statuswechsel (optional auch periodisch) einen `POST` mit JSON:

```json
{"event": "status_change", "label": "fast leer", "previous_label": "voll", "confidence": 0.87,
 "confidence_pct": 87.0, "score": 0.31, "engine": "rules", "timestamp": "2026-12-21T10:15:00",
 "source": "kamera", "image_url": "http://raspberrypi.local:8080/api/images/123/file"}
```

`event` ist `status_change`, `periodic` oder `test`. HA-Konfiguration (`configuration.yaml`), Template-Sensor mit
Webhook-Trigger:

```yaml
template:
  - triggers:
      - trigger: webhook
        webhook_id: fuellstand_GEHEIM123     # langen, zufälligen Wert wählen
        allowed_methods: [POST]
        local_only: true
    sensor:
      - name: "Füllstand"
        unique_id: fuellstand_webhook
        icon: mdi:storage-tank
        state: "{{ trigger.json.label }}"
        attributes:
          confidence: "{{ trigger.json.confidence_pct }}"
          previous: "{{ trigger.json.previous_label }}"
          timestamp: "{{ trigger.json.timestamp }}"
          source: "{{ trigger.json.source }}"
          image_url: "{{ trigger.json.image_url }}"
```

Im Agent: `webhook.enabled: true`, `webhook.urls: ["http://homeassistant.local:8123/api/webhook/fuellstand_GEHEIM123"]`.

> Wenn Webhooks nicht ankommen (wie bei manchen Geräten beobachtet): `local_only: true` erlaubt nur Anfragen
> aus dem lokalen Netz. Läuft der Agent in Docker oder hinter einem Proxy, kann HA ihn für „extern“ halten,
> dann `local_only: false` setzen oder **Variante A** nutzen. Webhook-Aufrufe tauchen in HA nicht im Log auf,
> den Erfolg zeigt das Ereignisprotokoll des Agents („Webhook … OK (HTTP 200)“).

### Variante C: REST-Sensor (HA fragt ab)

```yaml
rest:
  - resource: http://raspberrypi.local:8080/api/status
    scan_interval: 60
    # bei aktivierter Anmeldung (oder auth.status_public: true setzen):
    headers:
      Authorization: !secret fuellstand_bearer     # in secrets.yaml: "Bearer <api_token>"
    sensor:
      - name: "Füllstand"
        unique_id: fuellstand_rest
        value_template: "{{ value_json.label }}"
        icon: mdi:storage-tank
        json_attributes: [confidence_pct, timestamp, source, engine, camera_ok, raw_label]
    binary_sensor:
      - name: "Füllstand-Kamera"
        unique_id: fuellstand_kamera
        device_class: connectivity
        value_template: "{{ value_json.camera_ok }}"
```

Das letzte Bild lässt sich als Kamera einbinden: Integration *Generische Kamera* mit der Standbild-URL
`http://raspberrypi.local:8080/api/latest.jpg` (bei Anmeldung mit `?token=<api_token>`).

## 8. WhatsApp

Benachrichtigungen werden nur bei den gewählten **Übergängen** verschickt (Standard: → „fast leer“, → „leer“),
nicht für den ersten Status nach dem Start und höchstens alle `min_interval_s` Sekunden (Standard 15 min).
Optional gibt es Meldungen bei Kamerafehlern (höchstens alle 10 min). Vorlagen mit den Platzhaltern
`{label}`, `{previous}`, `{confidence}`, `{time}`, `{source}`, `{message}` sind in der Weboberfläche editierbar.
Jeder Versand und jeder Fehler wird protokolliert. „WhatsApp-Testnachricht“ prüft die Einrichtung.

> ⚠️ **Risiko inoffizieller Gateways:** WAHA und CallMeBot steuern WhatsApp über die WhatsApp-Web-Schnittstelle.
> Das ist von Meta nicht offiziell erlaubt und kann zur **(vorübergehenden) Sperrung der Nummer** führen,
> vor allem bei vielen Nachrichten oder neuen Nummern. Daher eine **separate Zweitnummer** verwenden, nur wenige
> Nachrichten senden (Mindestabstand!) und WhatsApp nicht als einzigen Alarmweg für kritische Anlagen nutzen
> (zusätzlich HA-App-Push, Telegram o. Ä.). Die offizielle, aber kostenpflichtige Alternative ist **Twilio**
> (WhatsApp Business API, Vorlagen-Freigabe durch Meta nötig).

### WAHA (Standard, self-hosted)

Wenn bereits eine WAHA-Instanz läuft, genügt:

```ini
FA__WHATSAPP__ENABLED=true
FA__WHATSAPP__PROVIDER=waha
FA__WHATSAPP__WAHA__BASE_URL=http://WAHA-HOST:3000
FA__WHATSAPP__WAHA__SESSION=default
FA__WHATSAPP__WAHA__API_KEY=…                     # falls WAHA_API_KEY gesetzt ist
FA__WHATSAPP__WAHA__CHAT_IDS=["490000000000@c.us"] # Nummer ohne +, Gruppen: …@g.us
```

Neu einrichten (ARM64/Pi):

```bash
docker run -d --name waha --restart unless-stopped -p 3000:3000 \
  -e WAHA_API_KEY=einLangerSchluessel -v ~/waha_sessions:/app/.sessions devlikeapro/waha:arm
```

Danach `http://<pi>:3000/dashboard` öffnen → Session `default` starten → QR-Code mit WhatsApp scannen
(*Verknüpfte Geräte*). Gruppen-IDs liefert `GET /api/default/groups`. Bildversand (`sendImage`) gibt es nur in
WAHA Plus, ansonsten sendet der Agent automatisch reinen Text.

### CallMeBot (einfach, nur an die eigene Nummer)

Die auf callmebot.com angegebene CallMeBot-Nummer als Kontakt speichern und „I allow callmebot to send me messages“
senden. Den erhaltenen API-Key eintragen: `FA__WHATSAPP__PROVIDER=callmebot`, `…__CALLMEBOT__PHONE=+49…`,
`…__CALLMEBOT__API_KEY=…`.

### Twilio (offizielle API, kostenpflichtig)

Twilio-Konto anlegen, WhatsApp-Sender oder Sandbox einrichten, dann `account_sid`, `auth_token` (in die `.env`!),
`from_number` und `to_numbers` setzen. Außerhalb des 24-h-Fensters verlangt WhatsApp freigegebene Vorlagen.

## 9. REST-API

Kurzübersicht. Alle Details mit Antwortformaten stehen in [docs/API.md](docs/API.md).

| Methode & Pfad | Beschreibung |
|---|---|
| `GET /api/status` | aktueller Status (für HA): `label`, `confidence`, `confidence_pct`, `timestamp`, `source`, `raw_label`, `camera_ok`, … |
| `GET /api/history?hours=24` | Messwerte für das Diagramm |
| `GET /api/events?level=&category=&q=&since=&until=&limit=` | Ereignisprotokoll |
| `POST /api/upload` (multipart) | Feld `file` (mehrfach), optional `label`, `mode=classify\|train_only` |
| `POST /api/capture` | sofort ein Kamerabild aufnehmen |
| `GET /api/images?label=&verified=&page=` | Galerie |
| `GET /api/images/<id>/file`, `GET /api/latest.jpg` | Bilddateien |
| `POST /api/images/<id>/label` `{"label": "leer"}` | umlabeln/bestätigen |
| `DELETE /api/images/<id>`, `POST /api/images/bulk` | löschen / Massenaktionen |
| `GET /api/export.zip?label=&verified=1` | Trainingsdaten als ZIP |
| `GET/POST /api/settings` | Einstellungen lesen/ändern (Geheimnisse maskiert) |
| `POST /api/preview`, `POST /api/calibrate/auto` | Kalibrierung |
| `POST /api/test/webhook\|whatsapp\|camera\|homeassistant` | Tests |
| `GET /api/model`, `POST /api/model/upload`, `DELETE /api/model` | TFLite-Modell |
| `GET /health` | Lebenszeichen (immer ohne Anmeldung) |

```bash
curl -F "file=@bild.jpg" http://raspberrypi.local:8080/api/upload
curl -F "file=@bild.jpg" -F "label=leer" -F "mode=train_only" -H "X-API-Token: $TOKEN" http://raspberrypi.local:8080/api/upload
curl -H "Authorization: Bearer $TOKEN" http://raspberrypi.local:8080/api/status
```

## 10. Docker (optional)

```bash
touch .env              # optional eigene Überschreibungen; Zugangsdaten setzt der Assistent
docker compose up -d --build
```

Danach `http://<host>:8080/einrichtung` öffnen. Daten (DB, Bilder, Modell, `config.yaml` und die vom Assistenten
geschriebene `data/.env`) liegen in `./data`. Werte in der `.env` neben der `docker-compose.yml` haben Vorrang vor
der Weboberfläche. Die Kamerasuche per Multicast funktioniert nur mit `network_mode: host`. In `docker-compose.yml` ist ein auskommentierter
WAHA-Dienst enthalten. Auf dem Pi 3 lieber die native Installation verwenden (weniger RAM).

## 11. Tests

```bash
pip install -r requirements-dev.txt
pytest            # 89 Tests: Klassifikator, Glättung, API, Auth, Webhook/HA/WhatsApp-Logik, Quellen, Einrichtungsassistent
```

Die Tests brauchen weder Kamera noch Netzwerk (HTTP-Aufrufe werden simuliert). Der TFLite-Test nutzt das kleine
Demo-Modell in `tests/fixtures/demo_model/` und wird übersprungen, wenn keine TFLite-Laufzeit installiert ist.

## 12. Troubleshooting

| Problem | Lösung |
|---|---|
| „RTSP-Stream konnte nicht geöffnet werden“ | RTSP in der Kamera aktiviert? URL mit VLC testen (`vlc rtsp://…`). Port 554 erreichbar (`nc -zv KAMERA-IP 554`)? Benutzer/Passwort prüfen. Backend auf `ffmpeg` umstellen. |
| Graue/verschmierte Bilder | `transport: tcp` verwenden; Substream statt Hauptstream; WLAN-Signal der Kamera prüfen. |
| H.265-Kamera liefert keine Bilder | in der Kamera den Substream auf H.264 stellen oder `backend: ffmpeg` nutzen. |
| Kamera geht immer wieder offline | HTTP-Snapshot-Fallback aktivieren; Intervall erhöhen; Reolink-Akkukameras unterstützen kein dauerhaftes RTSP. |
| Nachts falsche Ergebnisse | IR-Modus liefert Graustufen, der Farbanteil wird 0. Abhilfe: Gewicht auf Helligkeit/Kanten verlagern, Licht (IR aus) oder ein TFLite-Modell mit Nachtbildern trainieren. |
| Status flackert | Glättungsfenster vergrößern (z. B. 5, 3 Stimmen), Hysterese erhöhen, ROI enger setzen. |
| Webhook kommt in HA nicht an | Webhook-ID korrekt? `local_only`? Ereignisprotokoll prüfen (HTTP-Status). Alternativ Variante A (Token). |
| HA: „HTTP 401 – Token ungültig“ | Token neu erstellen; vollständig und ohne Leerzeichen/Anführungszeichen in die `.env` kopieren. |
| `sensor.fuellstand` nach HA-Neustart weg | wird nach spätestens `push_interval_s` neu gesetzt; Intervall verkleinern. |
| WhatsApp kommt nicht | Ereignisprotokoll (Kategorie Benachrichtigung). WAHA-Session `WORKING`? Chat-ID-Format `49…@c.us`? Mindestabstand oder Übergang nicht ausgewählt (Hinweis im Log). |
| TFLite: „Keine TFLite-Laufzeit installiert“ | `.venv/bin/pip install ai-edge-litert` (oder `tflite-runtime`), Dienst neu starten. |
| Nach dem Update landet man im Einrichtungsassistenten | Es ist keine Kamera konfiguriert (weder `rtsp_url` noch `camera.host`; Platzhalter wie `KAMERA-IP` zählen nicht). Assistent durchlaufen oder `setup: {completed: true}` in die `config.yaml` schreiben. |
| „Speichern fehlgeschlagen“ / `.env` nicht beschreibbar | Der Dienstbenutzer braucht Schreibrecht auf den Programmordner (atomares Ersetzen): `sudo chown $USER ~/fuellstand-agent` bzw. `install.sh` erneut ausführen. |
| Weboberfläche nicht erreichbar | `systemctl status fuellstand-agent`, Port in `config.yaml`, Firewall (`sudo ufw allow 8080`). |
| Speicher voll | `storage.max_mb` verkleinern, `save_images` aus, alte Bilder in der Galerie löschen. |
| Pi 3 zu langsam | Substream, Intervall ≥ 60 s, `blur: 0`, Regel-Logik statt TFLite. |

## 13. Projektstruktur

```
fuellstand/
  app.py              Flask-App-Factory, Logging, Start (waitress)
  config.py           Standardwerte, YAML + .env, Maskierung von Geheimnissen, Erststart-Erkennung
  envfile.py          .env sicher schreiben (atomar, Rechte 600, Escaping)
  camera_setup.py     Kameradiagnose (TCP/RTSP-DESCRIBE/HTTP) und ONVIF-WS-Discovery
  db.py               SQLite: Ereignisse, Messwerte, Bilder
  storage.py          Trainingsdaten-Ablage, Rotation, ZIP-Export
  monitor.py          Abruf-Schleife, Verarbeitung, Statuswechsel
  auth.py             Basic-Auth / API-Token, CSRF-Schutz
  classifier/         rules.py (OpenCV), tflite_model.py, smoothing.py
  sources/            RTSP (OpenCV/ffmpeg), Reolink-HTTP-Snapshot, Dummy
  notify/             webhook.py, homeassistant.py, whatsapp.py (WAHA/CallMeBot/Twilio)
  web/                api.py (REST), pages.py (HTML), setup.py (Einrichtungsassistent)
  templates/, static/ Weboberfläche (Jinja + Vanilla-JS, kein Build-Schritt)
scripts/              generate_demo_images.py, train_model.py
demo_images/          synthetische Demobilder voll / fast_leer / leer
deploy/               systemd-Unit
tests/                pytest
docs/                 API.md, HOME_ASSISTANT.md, KALIBRIERUNG.md, TRAINING.md
CHANGELOG.md, TODO.md Versionshistorie, offene Aufgaben
```

## Lizenz

MIT-Lizenz – siehe [LICENSE](LICENSE).
