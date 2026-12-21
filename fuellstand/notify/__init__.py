"""Benachrichtigungslogik: wann wird was an wen gesendet (Webhook + WhatsApp)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from .homeassistant import push_state
from .webhook import build_payload, send_webhook
from .whatsapp import WhatsAppError, make_adapter, render_template

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, config, db, async_send: bool = True, session=None):
        self.config = config
        self.db = db
        self.async_send = async_send
        self.session = session
        self._last_wa: float = 0.0
        self._last_wa_error: float = 0.0
        self._last_periodic: float = 0.0
        self._last_ha_push: float = 0.0
        self._lock = threading.Lock()

    def _run(self, fn, *args) -> None:
        if self.async_send:
            threading.Thread(target=fn, args=args, daemon=True).start()
        else:
            fn(*args)

    # ---- Webhook ----------------------------------------------------------
    def _webhook_job(self, status: dict, event: str) -> list[tuple[str, bool, str]]:
        wh = self.config.section("webhook")
        base = self.config.get("general", "public_base_url", default="")
        payload = build_payload(status, event, base, wh.get("include_image_url", True))
        results = []
        for url in wh.get("urls") or []:
            ok, info = send_webhook(url, payload, wh.get("timeout_s", 5), wh.get("retries", 2), self.session)
            results.append((url, ok, info))
            short = url.split("/api/webhook/")[0] + "/api/webhook/…" if "/api/webhook/" in url else url
            self.db.add_event("info" if ok else "warning", "notification",
                              f"Webhook ({event}) an {short}: {'OK' if ok else 'Fehler'} ({info})",
                              {"event": event, "label": status.get("label")})
        return results

    def webhook(self, status: dict, event: str, force: bool = False):
        wh = self.config.section("webhook")
        if not force and (not wh.get("enabled") or not wh.get("urls")):
            return None
        if event == "status_change" and not force and not wh.get("on_change", True):
            return None
        if force:
            return self._webhook_job(status, event)
        self._run(self._webhook_job, status, event)
        return None

    # ---- Home Assistant REST-API (Token) -----------------------------------
    def _ha_job(self, status: dict, event: str, log_success: bool = True) -> tuple[bool, str]:
        ha = self.config.section("homeassistant")
        base = self.config.get("general", "public_base_url", default="")
        ok, info = push_state(ha, status, base, self.session)
        with self._lock:
            prev_ok = getattr(self, "_ha_ok", None)
            self._ha_ok = ok
        # periodische Erfolge nicht protokollieren (kein Log-Spam), Fehler nur beim Wechsel
        if (log_success and ok) or (not ok and (prev_ok is not False or event != "periodic")) or (ok and prev_ok is False):
            self.db.add_event("info" if ok else "warning", "notification",
                              f"Home Assistant ({event}): {'OK' if ok else 'Fehler'} – {info}",
                              {"event": event, "label": status.get("label")})
        return ok, info

    def ha_push(self, status: dict, event: str, force: bool = False):
        if not force and not self.config.get("homeassistant", "enabled"):
            return None
        with self._lock:
            self._last_ha_push = time.monotonic()
        if force:
            return self._ha_job(status, event)
        self._run(self._ha_job, status, event, event != "periodic")
        return None

    def maybe_periodic(self, status: dict) -> bool:
        ha_iv = float(self.config.get("homeassistant", "push_interval_s", default=0) or 0)
        if ha_iv > 0 and status.get("label") and self.config.get("homeassistant", "enabled"):
            if time.monotonic() - self._last_ha_push >= ha_iv:
                self.ha_push(status, "periodic")
        period = float(self.config.get("webhook", "periodic_s", default=0) or 0)
        if period <= 0 or not status.get("label"):
            return False
        now = time.monotonic()
        with self._lock:
            if now - self._last_periodic < period:
                return False
            self._last_periodic = now
        self.webhook(status, "periodic")
        return True

    # ---- WhatsApp ---------------------------------------------------------
    def should_whatsapp(self, previous: str | None, new: str) -> tuple[bool, str]:
        wa = self.config.section("whatsapp")
        if not wa.get("enabled"):
            return False, "WhatsApp deaktiviert"
        if previous is None:
            return False, "Erster Status nach Start – keine Nachricht"
        if previous == new:
            return False, "Kein Übergang"
        if new not in (wa.get("notify_on") or []):
            return False, f"Übergang nach '{new}' nicht ausgewählt"
        min_iv = float(wa.get("min_interval_s", 0) or 0)
        with self._lock:
            if self._last_wa and time.monotonic() - self._last_wa < min_iv:
                return False, f"Mindestabstand {int(min_iv)} s noch nicht erreicht"
        return True, "ok"

    def _values(self, status: dict, message: str = "") -> dict:
        ts = status.get("timestamp") or datetime.now().isoformat(timespec="seconds")
        try:
            t = datetime.fromisoformat(ts).strftime("%d.%m.%Y %H:%M")
        except ValueError:
            t = ts
        return {"label": status.get("label", ""), "previous": status.get("previous_label") or "–",
                "confidence": round(float(status.get("confidence") or 0) * 100), "time": t,
                "source": status.get("source", ""), "message": message}

    def _wa_job(self, text: str, image: bytes | None, category_info: str) -> tuple[bool, str]:
        wa = self.config.section("whatsapp")
        try:
            adapter = make_adapter(wa, session=self.session)
            info = adapter.send(text, image if wa.get("send_image") else None)
            self.db.add_event("info", "notification", f"WhatsApp ({adapter.name}, {category_info}): {info}")
            return True, info
        except (WhatsAppError, Exception) as exc:  # noqa: BLE001
            self.db.add_event("error", "notification", f"WhatsApp-Versand fehlgeschlagen: {exc}")
            log.warning("WhatsApp-Versand fehlgeschlagen: %s", exc)
            return False, str(exc)

    def status_changed(self, status: dict, image_jpeg: bytes | None = None) -> None:
        self.webhook(status, "status_change")
        self.ha_push(status, "status_change")
        ok, reason = self.should_whatsapp(status.get("previous_label"), status["label"])
        if not ok:
            if self.config.get("whatsapp", "enabled") and status.get("previous_label") is not None:
                log.info("WhatsApp unterdrückt: %s", reason)
            return
        with self._lock:
            self._last_wa = time.monotonic()
        tpl = (self.config.get("whatsapp", "templates") or {}).get(status["label"], "Füllstand: {label}")
        self._run(self._wa_job, render_template(tpl, self._values(status)), image_jpeg, f"→ {status['label']}")

    def error(self, message: str) -> None:
        wa = self.config.section("whatsapp")
        if not (wa.get("enabled") and wa.get("notify_errors")):
            return
        min_iv = max(float(wa.get("min_interval_s", 0) or 0), 600)
        with self._lock:
            if self._last_wa_error and time.monotonic() - self._last_wa_error < min_iv:
                return
            self._last_wa_error = time.monotonic()
        tpl = (wa.get("templates") or {}).get("error", "Füllstand-Agent: {message}")
        self._run(self._wa_job, render_template(tpl, self._values({}, message)), None, "Fehler")

    def test_whatsapp(self) -> tuple[bool, str]:
        status = {"label": "fast leer", "previous_label": "voll", "confidence": 0.9, "source": "test",
                  "timestamp": datetime.now().isoformat(timespec="seconds")}
        text = "🧪 Test vom Füllstand-Agent: " + render_template(
            (self.config.get("whatsapp", "templates") or {}).get("fast leer", "{label}"), self._values(status))
        return self._wa_job(text, None, "Test")
