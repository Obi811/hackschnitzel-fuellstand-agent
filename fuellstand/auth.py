"""Einfache Absicherung: HTTP Basic-Auth (UI + API) und API-Token (nur API)."""
from __future__ import annotations

import hmac
from urllib.parse import urlsplit

from flask import Response, current_app, request

PUBLIC_PATHS = {"/health"}


def _eq(a: str, b: str) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(str(a).encode(), str(b).encode())


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _same_origin(url: str) -> bool:
    netloc = urlsplit(url).netloc.lower()
    hosts = {request.host.lower()}
    fwd = request.headers.get("X-Forwarded-Host", "")
    if fwd:
        hosts.add(fwd.split(",")[0].strip().lower())
    return bool(netloc) and netloc in hosts


def check_csrf() -> Response | None:
    """Schreibende Aufrufe von fremden Webseiten abweisen (Basic-Auth sendet der Browser sonst mit).

    Browser schicken bei POST/DELETE immer Origin bzw. Sec-Fetch-Site. Skripte/HA (curl, requests) senden
    diese Header nicht und sind daher – wie bisher – nur durch Anmeldung bzw. API-Token geschützt.
    """
    if request.method in SAFE_METHODS:
        return None
    if request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
        return _csrf_denied()
    origin = request.headers.get("Origin")
    if origin is not None:
        return None if _same_origin(origin) else _csrf_denied()
    referer = request.headers.get("Referer")
    if referer and not _same_origin(referer):
        return _csrf_denied()
    return None


def _csrf_denied() -> Response:
    return Response("Anfrage von einer fremden Webseite abgelehnt (CSRF-Schutz)", 403,
                    {"Content-Type": "text/plain; charset=utf-8"})


def check_request() -> Response | None:
    cfg = current_app.config["FA_CONFIG"]
    auth = cfg.section("auth")
    if not auth.get("enabled"):
        return None
    path = request.path
    if path in PUBLIC_PATHS or path.startswith("/static/"):
        return None
    if path == "/api/status" and auth.get("status_public"):
        return None

    token = auth.get("api_token") or ""
    if path.startswith("/api/") and token:
        header = request.headers.get("Authorization", "")
        supplied = request.headers.get("X-API-Token") or request.args.get("token") or (
            header[7:] if header.lower().startswith("bearer ") else "")
        if _eq(supplied, token):
            return None

    basic = request.authorization
    if basic and auth.get("password") and _eq(basic.username, auth.get("username", "")) and _eq(basic.password, auth.get("password")):
        return None

    return Response("Anmeldung erforderlich", 401, {"WWW-Authenticate": 'Basic realm="Fuellstand-Agent", charset="UTF-8"'})
