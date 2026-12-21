"""WhatsApp-Adapter: WAHA (Standard), CallMeBot, Twilio."""
from __future__ import annotations

import base64
import logging
from abc import ABC, abstractmethod

import requests

log = logging.getLogger(__name__)


class WhatsAppError(Exception):
    pass


class WhatsAppAdapter(ABC):
    name = "basis"

    def __init__(self, cfg: dict, session: requests.Session | None = None, timeout: float = 15):
        self.cfg = cfg or {}
        self.http = session or requests.Session()
        self.timeout = timeout

    @abstractmethod
    def send(self, text: str, image_jpeg: bytes | None = None) -> str:
        """Nachricht senden. Gibt Statustext zurück oder wirft WhatsAppError."""

    def _check(self, r: requests.Response) -> None:
        if not 200 <= r.status_code < 300:
            raise WhatsAppError(f"{self.name}: HTTP {r.status_code} – {r.text[:200]}")


class WahaAdapter(WhatsAppAdapter):
    """WAHA – self-hosted WhatsApp HTTP API (https://waha.devlike.pro)."""

    name = "WAHA"

    def send(self, text: str, image_jpeg: bytes | None = None) -> str:
        base = (self.cfg.get("base_url") or "").rstrip("/")
        chats = [c for c in (self.cfg.get("chat_ids") or []) if c]
        if not base or not chats:
            raise WhatsAppError("WAHA: base_url und mindestens eine chat_id erforderlich")
        headers = {"Content-Type": "application/json"}
        if self.cfg.get("api_key"):
            headers["X-Api-Key"] = str(self.cfg["api_key"])
        session = self.cfg.get("session") or "default"
        for chat in chats:
            chat = chat if "@" in chat else f"{chat.lstrip('+')}@c.us"
            if image_jpeg:
                body = {"session": session, "chatId": chat, "caption": text,
                        "file": {"mimetype": "image/jpeg", "filename": "fuellstand.jpg",
                                 "data": base64.b64encode(image_jpeg).decode()}}
                r = self.http.post(f"{base}/api/sendImage", json=body, headers=headers, timeout=self.timeout)
                if r.status_code in (404, 422, 501):  # sendImage nur in WAHA Plus -> Text-Fallback
                    image_jpeg = None
                else:
                    self._check(r)
                    continue
            r = self.http.post(f"{base}/api/sendText", json={"session": session, "chatId": chat, "text": text},
                               headers=headers, timeout=self.timeout)
            self._check(r)
        return f"an {len(chats)} Empfänger gesendet"


class CallMeBotAdapter(WhatsAppAdapter):
    name = "CallMeBot"

    def send(self, text: str, image_jpeg: bytes | None = None) -> str:
        phone, key = self.cfg.get("phone"), self.cfg.get("api_key")
        if not phone or not key:
            raise WhatsAppError("CallMeBot: Telefonnummer und API-Key erforderlich")
        r = self.http.get("https://api.callmebot.com/whatsapp.php",
                          params={"phone": phone, "text": text, "apikey": key}, timeout=self.timeout)
        self._check(r)
        return "gesendet"


class TwilioAdapter(WhatsAppAdapter):
    name = "Twilio"

    def send(self, text: str, image_jpeg: bytes | None = None) -> str:
        sid, token = self.cfg.get("account_sid"), self.cfg.get("auth_token")
        sender = self.cfg.get("from_number")
        targets = [t for t in (self.cfg.get("to_numbers") or []) if t]
        if not (sid and token and sender and targets):
            raise WhatsAppError("Twilio: account_sid, auth_token, from_number und to_numbers erforderlich")
        wa = lambda n: n if n.startswith("whatsapp:") else f"whatsapp:{n}"  # noqa: E731
        for to in targets:
            r = self.http.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                               data={"From": wa(sender), "To": wa(to), "Body": text},
                               auth=(sid, token), timeout=self.timeout)
            self._check(r)
        return f"an {len(targets)} Empfänger gesendet"


ADAPTERS = {"waha": WahaAdapter, "callmebot": CallMeBotAdapter, "twilio": TwilioAdapter}


def make_adapter(wa_cfg: dict, session: requests.Session | None = None) -> WhatsAppAdapter:
    provider = (wa_cfg.get("provider") or "waha").lower()
    if provider not in ADAPTERS:
        raise WhatsAppError(f"Unbekannter WhatsApp-Anbieter: {provider}")
    return ADAPTERS[provider](wa_cfg.get(provider) or {}, session=session)


class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def render_template(template: str, values: dict) -> str:
    try:
        return template.format_map(_SafeDict(values))
    except (ValueError, IndexError):
        return template
