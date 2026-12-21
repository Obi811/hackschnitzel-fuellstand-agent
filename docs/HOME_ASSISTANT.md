# Home Assistant

Der Agent kann seinen Status auf drei Wegen an Home Assistant (HA) liefern. Die Wege lassen sich kombinieren.
In HA selbst ändert der Agent nichts außer der eigenen Entität (Variante A). Alle YAML-Blöcke hier sind
**Beispiele**, die bei Bedarf von Hand in HA übernommen werden.

| Variante | Richtung | Vorteil | Nachteil |
|---|---|---|---|
| **A: REST-API + Long-Lived Token** (empfohlen) | Agent → HA | keine Automation/kein Webhook in HA nötig, klare Fehlermeldungen (401) | Entität geht beim HA-Neustart verloren und wird beim nächsten periodischen Senden neu gesetzt |
| B: Webhook | Agent → HA | sofort bei Statuswechsel, übersteht HA-Neustarts (Template-Sensor) | Webhook-ID muss geheim bleiben, `local_only` kann stören |
| C: REST-Sensor | HA → Agent | keine Zugangsdaten im Agent nötig | Verzögerung bis zum nächsten `scan_interval` |

## Variante A: REST-API mit Long-Lived Token (empfohlen)

### Einrichtung

1. In HA einen eigenen Benutzer anlegen (*Einstellungen → Personen → Benutzer*), z. B. `fuellstand`.
2. Mit diesem Benutzer anmelden → *Profil → Sicherheit → Langlebige Zugangstoken → Token erstellen*.
   Der Token wird nur einmal angezeigt.
3. In die `.env` des Agents eintragen (der Token gehört **nicht** in `config.yaml` oder ins Repo):
   ```ini
   FA__HOMEASSISTANT__ENABLED=true
   FA__HOMEASSISTANT__URL=http://homeassistant.local:8123
   FA__HOMEASSISTANT__TOKEN=<langlebiger-token>
   # optional:
   FA__HOMEASSISTANT__ENTITY_ID=sensor.fuellstand
   FA__HOMEASSISTANT__FRIENDLY_NAME=Hackschnitzelbunker
   FA__HOMEASSISTANT__PUSH_INTERVAL_S=300
   FA__HOMEASSISTANT__VERIFY_SSL=true
   ```
4. `sudo systemctl restart fuellstand-agent`, dann *Einstellungen → Home Assistant → testen*.

### Funktionsweise

Der Agent sendet `POST <url>/api/states/<entity_id>` mit `Authorization: Bearer <token>`, und zwar

- bei jedem Wechsel des geglätteten Status und
- zusätzlich alle `push_interval_s` Sekunden (Standard 300), weil HA per REST gesetzte Zustände beim Neustart vergisst.

| Konfiguration | Standard | Bedeutung |
|---|---|---|
| `homeassistant.enabled` | `false` | Variante A ein/aus |
| `homeassistant.url` | leer | Basis-URL von HA |
| `homeassistant.token` | leer | Long-Lived Token (nur über `.env`) |
| `homeassistant.entity_id` | `sensor.fuellstand` | Ziel-Entität |
| `homeassistant.friendly_name` | `Füllstand` | Anzeigename |
| `homeassistant.push_interval_s` | `300` | periodisches erneutes Senden |
| `homeassistant.timeout_s` | `5` | HTTP-Timeout |
| `homeassistant.verify_ssl` | `true` | Zertifikat prüfen (bei selbstsigniertem HTTPS ggf. `false`) |

Zustand der Entität: `voll`, `fast leer` oder `leer`. Attribute:

| Attribut | Inhalt |
|---|---|
| `friendly_name` | Anzeigename |
| `icon` | `mdi:storage-tank` (voll), `mdi:storage-tank-outline` (fast leer), `mdi:alert-circle` (leer) |
| `confidence` | Konfidenz in % |
| `previous_label` | vorheriger Status |
| `score`, `engine`, `source`, `timestamp` | Details der Messung |
| `options` | `["voll", "fast leer", "leer"]` |
| `entity_picture` | Link auf das Bild, nur wenn `general.public_base_url` gesetzt ist |

Rückmeldungen im Ereignisprotokoll: `HTTP 200/201 (sensor.fuellstand)` = OK,
`HTTP 401 – Token ungültig oder abgelaufen`, `Home-Assistant-URL oder Token fehlt`, Netzwerkfehler mit Typ.

## Variante B: Webhook

Der Agent sendet bei Statuswechsel (`webhook.on_change`) und optional alle `webhook.periodic_s` Sekunden einen `POST`:

```json
{"event": "status_change", "label": "fast leer", "previous_label": "voll", "confidence": 0.87,
 "confidence_pct": 87.0, "score": 0.31, "engine": "rules", "timestamp": "2026-12-21T10:15:00",
 "source": "kamera", "image_url": "http://raspberrypi.local:8080/api/images/123/file"}
```

`event` ist `status_change`, `periodic` oder `test`. `image_url` ist nur enthalten, wenn `webhook.include_image_url`
aktiv und `general.public_base_url` gesetzt ist. Fehlgeschlagene Aufrufe werden `webhook.retries`-mal wiederholt.

Template-Sensor in HA (`configuration.yaml`):

```yaml
template:
  - triggers:
      - trigger: webhook
        webhook_id: fuellstand_LANGER_ZUFAELLIGER_WERT
        allowed_methods: [POST]
        local_only: true
    sensor:
      - name: "Hackschnitzelbunker"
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

Im Agent (`.env`):

```ini
FA__WEBHOOK__ENABLED=true
FA__WEBHOOK__URLS=["http://homeassistant.local:8123/api/webhook/fuellstand_LANGER_ZUFAELLIGER_WERT"]
```

Kommt nichts an: Läuft der Agent in Docker oder hinter einem Proxy, kann HA die Anfrage für „extern“ halten,
dann blockiert `local_only: true`. Webhook-Aufrufe erscheinen nicht im HA-Log. Das Ereignisprotokoll des Agents
zeigt den HTTP-Status. Bei anhaltenden Problemen Variante A nutzen.

## Variante C: REST-Sensor (HA fragt ab)

```yaml
rest:
  - resource: http://raspberrypi.local:8080/api/status
    scan_interval: 60
    headers:
      Authorization: !secret fuellstand_bearer   # secrets.yaml: fuellstand_bearer: "Bearer <api_token>"
    sensor:
      - name: "Hackschnitzelbunker"
        unique_id: fuellstand_rest
        value_template: "{{ value_json.label }}"
        icon: mdi:storage-tank
        json_attributes: [confidence_pct, timestamp, source, engine, camera_ok, raw_label]
    binary_sensor:
      - name: "Hackschnitzelbunker Kamera"
        unique_id: fuellstand_kamera
        device_class: connectivity
        value_template: "{{ value_json.camera_ok }}"
```

Ohne aktivierte Anmeldung im Agent oder mit `auth.status_public: true` entfällt `headers`.

## Bild in HA anzeigen

Integration *Generische Kamera* mit der Standbild-URL `https://static0.xdaimages.com/wordpress/wp-content/uploads/wm/2024/05/raspberry-pi-bulb.jpg?w=1600&h=900&fit=crop`
(bei aktivierter Anmeldung `?token=<api_token>` anhängen). Bei Variante A steht zusätzlich `entity_picture`
zur Verfügung, wenn `general.public_base_url` gesetzt ist.

## Beispiel-Automationen

Benachrichtigung über die HA-App bei „fast leer“ oder „leer“:

```yaml
automation:
  - alias: "Hackschnitzelbunker fast leer / leer"
    triggers:
      - trigger: state
        entity_id: sensor.fuellstand
        to: ["fast leer", "leer"]
    actions:
      - action: notify.mobile_app_mein_handy
        data:
          title: "Hackschnitzelbunker: {{ trigger.to_state.state }}"
          message: >-
            Konfidenz {{ state_attr('sensor.fuellstand', 'confidence') }} %
            (vorher: {{ trigger.from_state.state }})
```

Warnung, wenn länger keine neuen Messungen ankommen (Variante A). Jede Messung hat einen neuen
`timestamp`. Dadurch ändert sich `last_updated` der Entität bei jedem Senden (Statuswechsel oder alle
`push_interval_s`), sofern seitdem neu gemessen wurde. Bleibt es stehen, ist der Agent oder die Kamera ausgefallen.
Ein per REST gesetzter Zustand wird **nicht** von selbst `unavailable`, deshalb prüft das Beispiel das Alter
(Schwelle deutlich größer als `push_interval_s` und `source.interval_s` wählen):

```yaml
automation:
  - alias: "Füllstand-Agent meldet sich nicht"
    triggers:
      - trigger: template
        value_template: >-
          {{ states.sensor.fuellstand is not none and
             now() - states.sensor.fuellstand.last_updated > timedelta(minutes=30) }}
    actions:
      - action: notify.mobile_app_mein_handy
        data:
          message: "Der Füllstand-Agent hat seit 30 Minuten keinen Status gesendet."
```

## Dashboard-Karte

```yaml
type: entities
title: Hackschnitzelbunker
entities:
  - entity: sensor.fuellstand
  - type: attribute
    entity: sensor.fuellstand
    attribute: confidence
    name: Konfidenz
    suffix: "%"
  - type: attribute
    entity: sensor.fuellstand
    attribute: timestamp
    name: Letzte Messung
```
