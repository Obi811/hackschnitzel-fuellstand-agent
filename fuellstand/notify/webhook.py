"""Ausgehender Webhook (z. B. Home Assistant /api/webhook/<id>)."""
from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)


def build_payload(status: dict, event: str, base_url: str = "", include_image_url: bool = True) -> dict:
    payload = {
        "event": event,  # status_change | periodic | test
        "label": status.get("label"),
        "previous_label": status.get("previous_label"),
        "confidence": status.get("confidence"),
        "confidence_pct": round(float(status.get("confidence") or 0) * 100, 1),
        "score": status.get("score"),
        "engine": status.get("engine"),
        "timestamp": status.get("timestamp"),
        "source": status.get("source"),
    }
    if include_image_url and base_url and status.get("image_id"):
        payload["image_url"] = f"{base_url.rstrip('/')}/api/images/{status['image_id']}/file"
    return payload


def send_webhook(url: str, payload: dict, timeout: float = 5, retries: int = 2,
                 session: requests.Session | None = None) -> tuple[bool, str]:
    http = session or requests
    last = ""
    for attempt in range(int(retries) + 1):
        try:
            r = http.post(url, json=payload, timeout=timeout)
            if 200 <= r.status_code < 300:
                return True, f"HTTP {r.status_code}"
            last = f"HTTP {r.status_code}"
        except requests.RequestException as exc:
            last = f"{type(exc).__name__}: {exc}"
        if attempt < retries:
            time.sleep(min(2 ** attempt, 5))
    log.warning("Webhook an %s fehlgeschlagen: %s", url, last)
    return False, last
