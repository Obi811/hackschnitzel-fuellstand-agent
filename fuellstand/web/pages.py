"""HTML-Seiten (Jinja-Templates, kein Build-Schritt)."""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, render_template

from ..config import LABELS
from ..db import EVENT_CATEGORIES, EVENT_LEVELS

bp = Blueprint("pages", __name__)

NAV = [
    ("pages.dashboard", "Dashboard"),
    ("pages.events", "Ereignisse"),
    ("pages.gallery", "Galerie"),
    ("pages.upload", "Upload"),
    ("pages.calibration", "Kalibrierung"),
    ("pages.settings", "Einstellungen"),
]


@bp.app_context_processor
def inject():
    return {"NAV": NAV, "LABELS": LABELS, "CATEGORIES": EVENT_CATEGORIES, "LEVELS": EVENT_LEVELS}


@bp.get("/")
def dashboard():
    return render_template("dashboard.html")


@bp.get("/ereignisse")
def events():
    return render_template("events.html")


@bp.get("/galerie")
def gallery():
    return render_template("gallery.html")


@bp.get("/upload")
def upload():
    return render_template("upload.html")


@bp.get("/kalibrierung")
def calibration():
    return render_template("calibration.html")


@bp.get("/einstellungen")
def settings():
    return render_template("settings.html")


@bp.get("/einrichtung")
def setup_wizard():
    return render_template("setup.html")


@bp.get("/health")
def health():
    mon = current_app.config["FA_MONITOR"]
    return jsonify({"ok": True, "camera_ok": mon.camera_ok})
