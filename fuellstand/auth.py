"""Einfache Absicherung: HTTP Basic-Auth (UI + API) und API-Token (nur API)."""
from __future__ import annotations

import hmac

from flask import Response, current_app, request

PUBLIC_PATHS = {"/health"}


def _eq(a: str, b: str) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(str(a).encode(), str(b).encode())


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
