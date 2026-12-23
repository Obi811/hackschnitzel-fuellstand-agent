"""Bildquellen: Reolink RTSP (+HTTP-Fallback) und Dummy-Quelle für Tests."""
from __future__ import annotations

import itertools
import logging
import os
import re
import subprocess
import threading
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import cv2
import numpy as np
import requests

log = logging.getLogger(__name__)


class CaptureError(Exception):
    """Bild konnte nicht abgerufen werden."""


def decode_image(data: bytes) -> np.ndarray:
    arr = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise CaptureError("Bilddaten konnten nicht dekodiert werden (kein gültiges JPEG/PNG)")
    return img


def build_rtsp_url(cam: dict) -> str:
    """Zugangsdaten in die RTSP-URL einsetzen (Platzhalter {user}/{password} oder automatisch)."""
    url = (cam.get("rtsp_url") or "").strip()
    if not url:
        raise CaptureError("Keine RTSP-URL konfiguriert")
    user = quote(str(cam.get("username") or ""), safe="")
    pw = quote(str(cam.get("password") or ""), safe="")
    if "{user}" in url or "{password}" in url:
        return url.replace("{user}", user).replace("{password}", pw)
    parts = urlsplit(url)
    if user and "@" not in parts.netloc:
        netloc = f"{user}:{pw}@{parts.netloc}" if pw else f"{user}@{parts.netloc}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return url


def redact(url: str) -> str:
    url = re.sub(r"//([^:/@]+):([^@]*)@", r"//\1:***@", url)
    return re.sub(r"([?&]password=)[^&]*", r"\1***", url)


# ---- Reolink-Adressen aus Einzelfeldern -------------------------------------
HOST_RE = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9\-.]*[A-Za-z0-9])?|\[?[0-9A-Fa-f:.]+\]?)$")
REOLINK_PATH_RE = re.compile(
    r"^rtsps?://(?:[^@/]*@)?(?P<host>\[[^\]]+\]|[^:/@]+)(?::(?P<port>\d+))?/(?P<codec>h264|h265)Preview_(?P<ch>\d{2})_(?P<stream>main|sub)/?$",
    re.IGNORECASE)


def _url_host(host: str) -> str:
    host = host.strip()
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def reolink_stream_path(cam: dict) -> str:
    ch = int(cam.get("channel") or 0) + 1
    codec = "h265" if str(cam.get("codec")).lower() == "h265" else "h264"
    stream = "main" if cam.get("stream") == "main" else "sub"
    return f"/{codec}Preview_{ch:02d}_{stream}"


def build_reolink_rtsp_template(cam: dict) -> str:
    """RTSP-URL mit Platzhaltern {user}/{password} – die Zugangsdaten werden erst beim Abruf
    (URL-kodiert) eingesetzt und landen so nie im Klartext in config.yaml."""
    creds = "{user}:{password}@" if cam.get("username") else ""
    port = int(cam.get("rtsp_port") or 554)
    return f"rtsp://{creds}{_url_host(cam.get('host') or '')}:{port}{reolink_stream_path(cam)}"


def snapshot_host(cam: dict) -> str:
    port = int(cam.get("http_port") or 80)
    default = 443 if cam.get("http_https") else 80
    h = _url_host(cam.get("host") or "")
    return h if port == default else f"{h}:{port}"


def build_snapshot_url(cam: dict, reveal: bool = False) -> str:
    """Reolink-HTTP-Snapshot-URL. Ohne reveal=True ist das Passwort immer maskiert (für Anzeige/Logs)."""
    scheme = "https" if cam.get("http_https") else "http"
    host = (cam.get("http_host") or "").strip() or snapshot_host(cam)
    pw = quote(str(cam.get("password") or ""), safe="") if reveal else "***"
    user = quote(str(cam.get("username") or ""), safe="")
    ch = int(cam.get("http_channel", cam.get("channel", 0)) or 0)
    return f"{scheme}://{host}/cgi-bin/api.cgi?cmd=Snap&channel={ch}&rs=fuellstand&user={user}&password={pw}"


def derive_camera(cam: dict) -> dict:
    """Bei url_mode=auto: rtsp_url, http_host und http_channel aus host/Port/Kanal/Stream bilden."""
    out = {}
    if cam.get("url_mode", "auto") == "auto" and (cam.get("host") or "").strip():
        out["rtsp_url"] = build_reolink_rtsp_template(cam)
        out["http_host"] = snapshot_host(cam)
        out["http_channel"] = int(cam.get("channel") or 0)
    return out


def parse_reolink_url(url: str) -> dict | None:
    """Vorhandene Reolink-RTSP-URL in Einzelfelder zerlegen (zum Vorausfüllen bei Altinstallationen)."""
    m = REOLINK_PATH_RE.match((url or "").strip())
    if not m:
        return None
    return {"host": m["host"].strip("[]"), "rtsp_port": int(m["port"] or 554), "channel": int(m["ch"]) - 1,
            "stream": m["stream"].lower(), "codec": m["codec"].lower()}


def is_reolink_login_error(body: bytes) -> bool:
    """Reolink antwortet bei falscher Anmeldung mit HTTP 200 und einer JSON-Fehlermeldung."""
    text = (body or b"")[:2000].decode("utf-8", errors="replace").lower()
    if not text.lstrip().startswith(("[", "{")):
        return False
    return any(w in text for w in ("login", "invalid user", "password", "rspcode\": -6", "rspcode\": -7",
                                   "rspcode\":-6", "rspcode\":-7", "rspcode\": -27", "rspcode\":-27"))


class RtspSource:
    """Holt einen Einzelbild-Snapshot. Verbindung wird pro Abruf neu aufgebaut (robust bei Abbrüchen)."""

    name = "kamera"

    def __init__(self, config):
        self.config = config
        self._lock = threading.Lock()

    def _grab_opencv(self, url: str, cam: dict) -> np.ndarray:
        timeout_ms = int(float(cam.get("timeout_s", 10)) * 1000)
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = f"rtsp_transport;{cam.get('transport', 'tcp')}"
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        try:
            for prop, val in (("CAP_PROP_OPEN_TIMEOUT_MSEC", timeout_ms), ("CAP_PROP_READ_TIMEOUT_MSEC", timeout_ms)):
                if hasattr(cv2, prop):
                    cap.set(getattr(cv2, prop), val)
            if not cap.isOpened():
                raise CaptureError("RTSP-Stream konnte nicht geöffnet werden")
            frame = None
            for _ in range(5):  # einige Frames verwerfen -> aktuelles, vollständiges Bild
                ok, f = cap.read()
                if ok and f is not None:
                    frame = f
            if frame is None:
                raise CaptureError("Kein Bild vom RTSP-Stream empfangen")
            return frame
        finally:
            cap.release()

    def _grab_ffmpeg(self, url: str, cam: dict) -> np.ndarray:
        timeout = float(cam.get("timeout_s", 10))
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-rtsp_transport", cam.get("transport", "tcp"),
               "-i", url, "-frames:v", "1", "-q:v", "3", "-f", "image2", "-vcodec", "mjpeg", "pipe:1"]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 5, check=False)
        except FileNotFoundError as exc:
            raise CaptureError("ffmpeg ist nicht installiert (sudo apt install ffmpeg)") from exc
        except subprocess.TimeoutExpired as exc:
            raise CaptureError("Zeitüberschreitung beim ffmpeg-Abruf") from exc
        if proc.returncode != 0 or not proc.stdout:
            msg = proc.stderr.decode(errors="replace").strip().splitlines()[-1:] or ["unbekannter Fehler"]
            raise CaptureError(f"ffmpeg-Fehler: {redact(msg[0])}")
        return decode_image(proc.stdout)

    def _grab_http(self, cam: dict) -> np.ndarray:
        host = (cam.get("http_host") or "").strip() or (urlsplit(build_rtsp_url(cam)).hostname or "")
        if not host:
            raise CaptureError("Kein Host für den Reolink-HTTP-Snapshot konfiguriert")
        scheme = "https" if cam.get("http_https") else "http"
        if scheme == "https":  # Reolink nutzt selbstsignierte Zertifikate
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        params = {"cmd": "Snap", "channel": int(cam.get("http_channel", 0)), "rs": "fuellstand",
                  "user": cam.get("username") or "", "password": cam.get("password") or ""}
        try:
            r = requests.get(f"{scheme}://{host}/cgi-bin/api.cgi", params=params,
                             timeout=float(cam.get("timeout_s", 10)), verify=False)
        except requests.RequestException as exc:
            raise CaptureError(f"HTTP-Snapshot fehlgeschlagen: {type(exc).__name__}") from exc
        if r.status_code in (401, 403) or (r.status_code == 200 and is_reolink_login_error(r.content)):
            raise CaptureError("HTTP-Snapshot: Anmeldung fehlgeschlagen (Benutzer/Passwort prüfen)")
        if r.status_code != 200 or not r.headers.get("Content-Type", "").startswith("image"):
            raise CaptureError(f"HTTP-Snapshot fehlgeschlagen (Status {r.status_code})")
        return decode_image(r.content)

    def grab(self) -> np.ndarray:
        cam = self.config.section("camera")
        errors = []
        with self._lock:
            if cam.get("rtsp_url"):
                url = build_rtsp_url(cam)
                grabber = self._grab_ffmpeg if cam.get("backend") == "ffmpeg" else self._grab_opencv
                for attempt in range(int(cam.get("retries", 2)) + 1):
                    try:
                        return grabber(url, cam)
                    except CaptureError as exc:
                        errors.append(str(exc))
                        log.warning("RTSP-Abruf Versuch %d fehlgeschlagen (%s): %s", attempt + 1, redact(url), exc)
            else:
                errors.append("Keine RTSP-URL konfiguriert")
            if cam.get("http_fallback"):
                try:
                    return self._grab_http(cam)
                except CaptureError as exc:
                    errors.append(str(exc))
        raise CaptureError("; ".join(dict.fromkeys(errors)))


class DummySource:
    """Liefert der Reihe nach Bilder aus einem Ordner (z. B. demo_images) – für Tests ohne Kamera."""

    name = "dummy"

    def __init__(self, config):
        self.config = config
        self._iter = None
        self._dir = None
        self._lock = threading.Lock()

    def grab(self) -> np.ndarray:
        d = self.config.resolve_path(self.config.get("source", "dummy_dir", default="demo_images"))
        with self._lock:
            if self._iter is None or d != self._dir:
                files = sorted(p for p in Path(d).rglob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
                if not files:
                    raise CaptureError(f"Keine Bilder im Dummy-Ordner {d}")
                # Reihenfolge voll -> fast leer -> leer -> ... simuliert einen Füllzyklus
                order = {"voll": 0, "fast_leer": 1, "leer": 2}
                files.sort(key=lambda p: (order.get(p.parent.name, 9), p.name))
                self._iter, self._dir = itertools.cycle(files), d
            path = next(self._iter)
        img = cv2.imread(str(path))
        if img is None:
            raise CaptureError(f"Dummy-Bild nicht lesbar: {path.name}")
        return img


def make_source(config):
    kind = config.get("source", "type", default="dummy")
    if kind == "rtsp":
        return RtspSource(config)
    if kind == "dummy":
        return DummySource(config)
    return None
