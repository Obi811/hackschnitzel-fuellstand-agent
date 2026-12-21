"""Home Assistant REST-API (Long-Lived Access Token).

Schreibt den Status direkt als Entität (Standard: sensor.fuellstand) per
POST /api/states/<entity_id>. Vorteil gegenüber dem Webhook: kein Webhook-Trigger /
keine Automation in HA nötig, eindeutige Fehlermeldungen (401 = Token ungültig).

Hinweis: So gesetzte Zustände übersteht HA keinen Neustart – deshalb wird der Status
zusätzlich periodisch (push_interval_s) erneut gesendet.
"""
from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)

ICONS = {"voll": "mdi:storage-tank", "fast leer": "mdi:storage-tank-outline", "leer": "mdi:alert-circle"}


def build_state(status: dict, ha_cfg: dict, base_url: str = "") -> dict:
    attrs = {
        "friendly_name": ha_cfg.get("friendly_name") or "Füllstand",
        "icon": ICONS.get(status.get("label"), "mdi:help-circle"),
        "confidence": round(float(status.get("confidence") or 0) * 100, 1),
        "unit_of_measurement": None,
        "previous_label": status.get("previous_label"),
        "score": status.get("score"),
        "engine": status.get("engine"),
        "source": status.get("source"),
        "timestamp": status.get("timestamp"),
        "options": ["voll", "fast leer", "leer"],
    }
    attrs.pop("unit_of_measurement")
    if base_url and status.get("image_id"):
        attrs["entity_picture"] = f"{base_url.rstrip('/')}/api/images/{status['image_id']}/file"
    return {"state": status.get("label") or "unknown", "attributes": attrs}


def push_state(ha_cfg: dict, status: dict, base_url: str = "", session=None) -> tuple[bool, str]:
    url = (ha_cfg.get("url") or "").rstrip("/")
    token = ha_cfg.get("token") or ""
    entity = ha_cfg.get("entity_id") or "sensor.fuellstand"
    if not url or not token:
        return False, "Home-Assistant-URL oder Token fehlt"
    http = session or requests
    try:
        r = http.post(f"{url}/api/states/{entity}", json=build_state(status, ha_cfg, base_url),
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                      timeout=float(ha_cfg.get("timeout_s", 5)), verify=bool(ha_cfg.get("verify_ssl", True)))
    except requests.RequestException as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if r.status_code in (200, 201):
        return True, f"HTTP {r.status_code} ({entity})"
    if r.status_code == 401:
        return False, "HTTP 401 – Token ungültig oder abgelaufen"
    return False, f"HTTP {r.status_code}"
