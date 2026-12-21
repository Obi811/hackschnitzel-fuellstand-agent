"""Konfigurationsverwaltung.

Reihenfolge (spätere Quellen überschreiben frühere):
  1. eingebaute Standardwerte (DEFAULTS)
  2. YAML-Datei (config.yaml)
  3. Umgebungsvariablen / .env im Format FA__ABSCHNITT__SCHLUESSEL=wert

Werte aus Umgebungsvariablen werden beim Speichern über die Weboberfläche NICHT
in die YAML-Datei geschrieben (Geheimnisse bleiben in .env).
"""
from __future__ import annotations

import copy
import os
import threading
from pathlib import Path
from typing import Any

import yaml

LABELS = ["voll", "fast leer", "leer"]
LABEL_SLUGS = {"voll": "voll", "fast leer": "fast_leer", "leer": "leer"}
SLUG_LABELS = {v: k for k, v in LABEL_SLUGS.items()}

ENV_PREFIX = "FA__"

DEFAULTS: dict[str, Any] = {
    "general": {
        "data_dir": "data",
        "timezone_label": "Lokalzeit",
        "public_base_url": "",  # z. B. http://raspberrypi.local:8080 (für Bild-Links in Webhooks)
    },
    "web": {"host": "0.0.0.0", "port": 8080},
    "auth": {
        "enabled": False,
        "username": "admin",
        "password": "",
        "api_token": "",
        "status_public": False,  # GET /api/status ohne Anmeldung erlauben
    },
    "source": {
        "type": "dummy",  # rtsp | dummy | none
        "interval_s": 60,
        "dummy_dir": "demo_images",
    },
    "camera": {
        "rtsp_url": "",  # rtsp://{user}:{password}@KAMERA-IP:554/h264Preview_01_sub
        "username": "",
        "password": "",
        "transport": "tcp",
        "timeout_s": 10,
        "retries": 2,
        "backend": "opencv",  # opencv | ffmpeg
        "http_fallback": False,
        "http_host": "",  # z. B. KAMERA-IP
        "http_channel": 0,
        "http_https": False,
    },
    "classifier": {
        "engine": "rules",  # rules | tflite
        "tflite_min_confidence": 0.5,  # darunter -> Regel-Fallback
    },
    "rules": {
        "roi": {"x": 0.25, "y": 0.15, "w": 0.5, "h": 0.75},  # relative Koordinaten 0..1
        "hsv_lower": [5, 60, 40],
        "hsv_upper": [30, 255, 230],
        "weight_color": 1.0,
        "weight_brightness": 0.0,
        "weight_edges": 0.0,
        "invert_brightness": True,  # True: dunkel = Material vorhanden
        "edge_norm": 0.25,  # Kantendichte, die als 100 % gilt
        "canny_low": 50,
        "canny_high": 150,
        "threshold_voll": 0.55,
        "threshold_fast_leer": 0.15,
        "hysteresis": 0.03,
        "blur": 5,
    },
    "smoothing": {"window": 3, "min_votes": 2},
    "storage": {
        "save_images": True,
        "max_images": 5000,
        "max_mb": 2000,
        "jpeg_quality": 85,
    },
    "webhook": {
        "enabled": False,
        "urls": [],  # z. B. http://homeassistant.local:8123/api/webhook/fuellstand_xyz
        "on_change": True,
        "periodic_s": 0,  # 0 = aus
        "timeout_s": 5,
        "retries": 2,
        "include_image_url": True,
    },
    "homeassistant": {
        "enabled": False,  # Status per HA-REST-API + Long-Lived Token als Entität schreiben
        "url": "",  # z. B. http://homeassistant.local:8123
        "token": "",  # Long-Lived Access Token (nur über .env setzen!)
        "entity_id": "sensor.fuellstand",
        "friendly_name": "Füllstand",
        "push_interval_s": 300,  # periodisch erneut senden (HA vergisst den Zustand beim Neustart)
        "timeout_s": 5,
        "verify_ssl": True,
    },
    "whatsapp": {
        "enabled": False,
        "provider": "waha",  # waha | callmebot | twilio
        "notify_on": ["fast leer", "leer"],
        "notify_errors": False,
        "min_interval_s": 900,
        "send_image": False,
        "templates": {
            "voll": "✅ Füllstand: VOLL ({confidence}%) – {time}",
            "fast leer": "⚠️ Füllstand: FAST LEER ({confidence}%) – bitte nachfüllen. {time}",
            "leer": "🚨 Füllstand: LEER ({confidence}%) – sofort nachfüllen! {time}",
            "error": "❗ Füllstand-Agent: {message} – {time}",
        },
        "waha": {"base_url": "http://localhost:3000", "session": "default", "api_key": "", "chat_ids": []},
        "callmebot": {"phone": "", "api_key": ""},
        "twilio": {"account_sid": "", "auth_token": "", "from_number": "", "to_numbers": []},
    },
    "logging": {"file": "data/logs/fuellstand.log", "max_bytes": 1_000_000, "backups": 5, "level": "INFO"},
}

SECRET_KEYS = {
    ("auth", "password"), ("auth", "api_token"), ("camera", "password"), ("homeassistant", "token"),
    ("whatsapp", "waha", "api_key"), ("whatsapp", "callmebot", "api_key"),
    ("whatsapp", "twilio", "auth_token"),
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _parse_env_value(raw: str) -> Any:
    """Listen ([..]), Bool und Zahlen erkennen – alles andere bleibt String (z. B. URLs mit {user})."""
    s = raw.strip()
    if s.startswith("["):
        try:
            return yaml.safe_load(s)
        except yaml.YAMLError:
            return raw
    low = s.lower()
    if low in ("true", "yes", "on", "1", "ja"):
        return True if low != "1" else 1
    if low in ("false", "no", "off", "nein"):
        return False
    for conv in (int, float):
        try:
            return conv(s)
        except ValueError:
            pass
    return raw


def _set_path(d: dict, path: tuple, value: Any) -> None:
    for p in path[:-1]:
        d = d.setdefault(p, {})
    d[path[-1]] = value


def _get_path(d: dict, path: tuple, default=None):
    for p in path:
        if not isinstance(d, dict) or p not in d:
            return default
        d = d[p]
    return d


def env_overrides(environ=None) -> tuple[dict, set]:
    environ = os.environ if environ is None else environ
    data: dict = {}
    keys: set = set()
    for name, raw in environ.items():
        if not name.startswith(ENV_PREFIX):
            continue
        path = tuple(p.lower() for p in name[len(ENV_PREFIX):].split("__") if p)
        if not path:
            continue
        value = _parse_env_value(raw)
        # Geheimnisse immer als String behandeln (z. B. numerische Passwörter)
        if path in SECRET_KEYS and value is not None:
            value = str(raw)
        _set_path(data, path, value)
        keys.add(path)
    return data, keys


class Config:
    """Thread-sichere Konfiguration mit YAML-Persistenz."""

    def __init__(self, path: str | os.PathLike | None = None, environ=None, base_dir: str | None = None):
        self.base_dir = Path(base_dir or Path(__file__).resolve().parent.parent)
        self.path = Path(path) if path else self.base_dir / "config.yaml"
        self._lock = threading.RLock()
        self._environ = environ
        self._yaml: dict = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            if self.path.exists():
                with open(self.path, encoding="utf-8") as f:
                    self._yaml = yaml.safe_load(f) or {}
            else:
                self._yaml = {}
            env_data, self.env_keys = env_overrides(self._environ)
            self._data = deep_merge(deep_merge(DEFAULTS, self._yaml), env_data)

    @property
    def data(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def get(self, *path, default=None):
        with self._lock:
            return copy.deepcopy(_get_path(self._data, tuple(path), default))

    def section(self, name: str) -> dict:
        return self.get(name, default={}) or {}

    def update(self, partial: dict, save: bool = True) -> None:
        """Teil-Update übernehmen. Leere Geheimnis-Felder behalten den alten Wert."""
        partial = copy.deepcopy(partial)
        for path in SECRET_KEYS:
            if _get_path(partial, path, None) == "":
                _remove_path(partial, path)
        with self._lock:
            self._yaml = deep_merge(self._yaml, partial)
            env_data, self.env_keys = env_overrides(self._environ)
            self._data = deep_merge(deep_merge(DEFAULTS, self._yaml), env_data)
            if save:
                self.save()

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                yaml.safe_dump(self._yaml, f, allow_unicode=True, sort_keys=False)
            os.replace(tmp, self.path)

    def resolve_path(self, p: str) -> Path:
        pp = Path(p)
        return pp if pp.is_absolute() else self.base_dir / pp

    @property
    def data_dir(self) -> Path:
        return self.resolve_path(self.get("general", "data_dir"))

    def public_view(self) -> dict:
        """Konfiguration für UI/API – Geheimnisse maskiert."""
        d = self.data
        for path in SECRET_KEYS:
            val = _get_path(d, path)
            if val:
                _set_path(d, path, "")
                _set_path(d, path[:-1] + (path[-1] + "_set",), True)
        d["_env_keys"] = [".".join(k) for k in sorted(self.env_keys)]
        return d


def _remove_path(d: dict, path: tuple) -> None:
    for p in path[:-1]:
        d = d.get(p, {})
        if not isinstance(d, dict):
            return
    d.pop(path[-1], None)
