"""Einrichtungsassistent: Erststart-Umleitung und API unter /api/setup/*.

Zugriff: Solange die Einrichtung nicht abgeschlossen und keine Anmeldung aktiv ist, ist der Assistent
offen (wie die übrige Oberfläche einer frischen Installation). Der Abschluss aktiviert zwingend die
Anmeldung – danach sind Assistent und API über auth.check_request geschützt.
"""
from __future__ import annotations

import base64
import logging

import cv2
from flask import Blueprint, current_app, jsonify, redirect, request, url_for

from ..camera_setup import diagnose, discover
from ..config import camera_configured, needs_setup
from ..envfile import EnvFileError
from ..sources import build_snapshot_url, derive_camera, parse_reolink_url

log = logging.getLogger(__name__)
bp = Blueprint("setup", __name__, url_prefix="/api/setup")

SETUP_PAGE = "/einrichtung"
NO_REDIRECT_PREFIXES = ("/api/", "/static/", SETUP_PAGE)
SAVE_SECTIONS = {"auth", "camera", "source", "rules", "smoothing", "homeassistant", "whatsapp", "general"}


def _c(key):
    return current_app.config[key]


def err(msg: str, code: int = 400, **extra):
    return jsonify({"ok": False, "error": msg, **extra}), code


def setup_redirect():
    """before_request: HTML-Seiten beim Erststart auf den Assistenten umleiten."""
    if request.method != "GET" or request.path == "/health" or request.path.startswith(NO_REDIRECT_PREFIXES):
        return None
    if needs_setup(_c("FA_CONFIG")):
        return redirect(url_for("pages.setup_wizard"))
    return None


def display_rtsp(cam: dict) -> str:
    url = cam.get("rtsp_url") or ""
    return url.replace("{user}", str(cam.get("username") or "")).replace("{password}", "***")


def _urls(cam: dict) -> dict:
    return {"rtsp": display_rtsp(cam), "snapshot": build_snapshot_url(cam) if (cam.get("http_host") or cam.get("host")) else ""}


def prepare(data: dict) -> tuple[dict, list[str]]:
    """Eingaben bereinigen, prüfen und abgeleitete Kamera-URLs ergänzen."""
    from .api import validate_settings  # Kreisimport vermeiden

    data = {k: v for k, v in (data or {}).items() if k in SAVE_SECTIONS and isinstance(v, dict)}
    if "auth" in data:  # Anmeldung wird erst beim Abschluss aktiviert
        data["auth"] = {k: v for k, v in data["auth"].items() if k in ("username", "password")}
        pw = data["auth"].get("password") or ""
        if pw and len(pw) < 6:
            return data, ["Das Passwort muss mindestens 6 Zeichen lang sein."]
        if "username" in data["auth"] and not str(data["auth"]["username"]).strip():
            return data, ["Bitte einen Benutzernamen eingeben."]
    try:
        errors = validate_settings(data)
    except (TypeError, ValueError) as exc:
        errors = [f"Ungültiger Wert: {exc}"]
    if errors:
        return data, errors
    if "camera" in data:
        cam = data["camera"]
        if isinstance(cam.get("host"), str):
            cam["host"] = cam["host"].strip()
        merged = {**_c("FA_CONFIG").section("camera"), **cam}
        cam.update(derive_camera(merged))
    return data, []


def _save(data: dict):
    cfg = _c("FA_CONFIG")
    if cfg.get("setup", "completed") is None:
        data["setup"] = {"completed": False}  # Assistent läuft – Erkennung nicht mehr „raten“ lassen
    try:
        fixed = cfg.update(data)
    except EnvFileError as exc:
        return None, str(exc)
    if "source" in data or "camera" in data:
        _c("FA_MONITOR").trigger()
    return fixed, None


@bp.get("/state")
def state():
    cfg = _c("FA_CONFIG")
    view = cfg.public_view()
    cam = view["camera"]
    url = cam.get("rtsp_url") or ""
    if not cam.get("host") and url:
        parsed = parse_reolink_url(url)
        inline_creds = "@" in url and "{user}" not in url
        if parsed and not inline_creds:
            cam.update(parsed, url_mode="auto")
        else:
            cam["url_mode"] = "custom"
    return jsonify({"ok": True, "needs_setup": needs_setup(cfg), "completed": cfg.get("setup", "completed") is True,
                    "camera_configured": camera_configured(cfg.section("camera")),
                    "config": view, "urls": _urls(cfg.section("camera"))})


@bp.post("/save")
def save():
    data, errors = prepare(request.get_json(silent=True) or {})
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400
    fixed, error = _save(data)
    if error:
        return err(error)
    _c("FA_DB").add_event("info", "settings", "Einrichtungsassistent: " + ", ".join(sorted(k for k in data if k != "setup")))
    return jsonify({"ok": True, "fixed_env": fixed, "urls": _urls(_c("FA_CONFIG").section("camera"))})


@bp.post("/camera/test")
def camera_test():
    body = request.get_json(silent=True) or {}
    if isinstance(body.get("camera"), dict):
        data, errors = prepare({"camera": body["camera"]})
        if errors:
            return jsonify({"ok": False, "errors": errors}), 400
        _, error = _save(data)
        if error:
            return err(error)
    cam = _c("FA_CONFIG").section("camera")
    res = diagnose(cam)
    img = res.pop("image")
    out = {k: v for k, v in res.items()} | {"urls": _urls(cam)}
    if img is None:
        _c("FA_DB").add_event("warning", "camera", f"Kamera-Test (Assistent) fehlgeschlagen: {res['message']}")
        return jsonify(out | {"ok": False, "error": res["message"]}), 502
    _c("FA_MONITOR").last_image = img  # für ROI-Vorschau (/api/preview)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    h, w = img.shape[:2]
    _c("FA_DB").add_event("info", "camera", f"Kamera-Test (Assistent) erfolgreich per {res['via']} ({w}×{h})")
    return jsonify(out | {"width": w, "height": h,
                          "image": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()})


@bp.post("/discover")
def discover_cameras():
    try:
        cams = discover(timeout=3.0)
    except OSError as exc:
        log.warning("WS-Discovery nicht möglich: %s", exc)
        return err("Suche im Netzwerk nicht möglich (Multicast blockiert, z. B. im Docker-Bridge-Netz). "
                   "Bitte die IP-Adresse von Hand eintragen.", 502)
    return jsonify({"ok": True, "cameras": cams})


@bp.post("/complete")
def complete():
    cfg = _c("FA_CONFIG")
    errors = []
    if not cfg.get("auth", "password"):
        errors.append("Bitte im Schritt „Zugangsschutz“ ein Passwort für die Weboberfläche festlegen.")
    if not str(cfg.get("auth", "username") or "").strip():
        errors.append("Bitte im Schritt „Zugangsschutz“ einen Benutzernamen festlegen.")
    if not camera_configured(cfg.section("camera")):
        errors.append("Bitte im Schritt „Kamera“ die Adresse der Kamera eintragen.")
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400
    try:
        fixed = cfg.update({"setup": {"completed": True}, "auth": {"enabled": True}, "source": {"type": "rtsp"}})
    except EnvFileError as exc:
        return err(str(exc))
    _c("FA_DB").add_event("info", "settings", "Einrichtung abgeschlossen – Anmeldung aktiv, Kamera-Abruf gestartet")
    _c("FA_MONITOR").trigger()
    return jsonify({"ok": True, "fixed_env": fixed, "redirect": url_for("pages.dashboard")})
