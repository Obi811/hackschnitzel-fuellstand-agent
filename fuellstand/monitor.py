"""Kernlogik: Bild -> Klassifikation -> Glättung -> Speicherung -> Ereignisse -> Benachrichtigung."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

import cv2
import numpy as np

from . import __version__
from .classifier import ClassifierEngine, Smoother
from .config import LABELS
from .db import Database
from .notify import Notifier
from .sources import CaptureError, make_source
from .storage import TrainingStore

log = logging.getLogger(__name__)


class Monitor:
    def __init__(self, config, db: Database, store: TrainingStore, engine: ClassifierEngine, notifier: Notifier):
        self.config = config
        self.db = db
        self.store = store
        self.engine = engine
        self.notifier = notifier
        sm = config.section("smoothing")
        last = db.last_reading()
        self.smoother = Smoother(sm.get("window", 3), sm.get("min_votes", 2), initial=last["label"] if last else None)
        self.status: dict = self._status_from_reading(last) if last else {"label": None}
        self.last_image: np.ndarray | None = None
        self.camera_ok: bool | None = None
        self.last_error: str | None = None
        self.next_capture: float | None = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._source = None
        self._source_type: str | None = None

    @staticmethod
    def _status_from_reading(r: dict) -> dict:
        return {"label": r["label"], "raw_label": r["raw_label"], "confidence": r["confidence"], "score": r["score"],
                "engine": r["engine"], "source": r["source"], "timestamp": r["ts"], "image_id": r["image_id"],
                "previous_label": None}

    # ---- Verarbeitung -----------------------------------------------------
    def process(self, img: np.ndarray, source: str, manual_label: str | None = None) -> dict:
        """Ein Bild verarbeiten. manual_label: vom Nutzer vorgegebenes (bestätigtes) Trainings-Label."""
        if img is None or img.size == 0:
            raise ValueError("Leeres Bild")
        sm = self.config.section("smoothing")
        self.smoother.configure(sm.get("window", 3), sm.get("min_votes", 2))
        with self._lock:
            prev_stable = self.smoother.stable
            result = self.engine.classify(img, prev_stable)
            stable, changed = self.smoother.update(result.label)
            image_id = None
            if self.config.get("storage", "save_images", default=True) or manual_label:
                label = manual_label if manual_label in LABELS else result.label
                image_id = self.store.save(img, label, source, predicted_label=result.label,
                                           confidence=result.confidence, verified=bool(manual_label in LABELS))
            ts = datetime.now().isoformat(timespec="seconds")
            self.db.add_reading(stable, result.label, result.confidence, result.score, result.engine, source, image_id)
            self.last_image = img
            self.status = {
                "label": stable, "raw_label": result.label, "confidence": result.confidence, "score": result.score,
                "engine": result.engine, "source": source, "timestamp": ts, "image_id": image_id,
                "previous_label": prev_stable if changed else self.status.get("previous_label"),
                "features": result.features, "probabilities": result.probabilities, "note": result.note,
            }
            status = dict(self.status)
        if changed:
            msg = (f"Status: {prev_stable} → {stable}" if prev_stable else f"Startstatus: {stable}")
            self.db.add_event("info" if stable == "voll" else "warning", "status", msg,
                              {"from": prev_stable, "to": stable, "confidence": round(result.confidence, 3),
                               "source": source, "engine": result.engine})
            status["previous_label"] = prev_stable
            jpeg = None
            if self.config.get("whatsapp", "send_image"):
                ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
                jpeg = buf.tobytes() if ok else None
            self.notifier.status_changed(status, jpeg)
        else:
            self.notifier.maybe_periodic(status)
        if result.note:
            log.info(result.note)
        return status | {"changed": changed, "result": result.as_dict()}

    def _get_source(self):
        kind = self.config.get("source", "type")
        with self._lock:
            if self._source is None or kind != self._source_type:
                self._source, self._source_type = make_source(self.config), kind
            return self._source

    def capture_once(self) -> dict:
        source = self._get_source()
        if source is None:
            raise CaptureError("Keine automatische Bildquelle konfiguriert (Quelle = keine)")
        try:
            img = source.grab()
        except CaptureError as exc:
            self._camera_state(False, str(exc))
            raise
        self._camera_state(True)
        return self.process(img, source.name)

    def _camera_state(self, ok: bool, error: str | None = None) -> None:
        """Nur Zustandswechsel protokollieren (kein Log-Spam bei dauerhaftem Ausfall)."""
        with self._lock:
            prev = self.camera_ok
            self.camera_ok, self.last_error = ok, error
        if not ok and prev is not False:
            self.db.add_event("error", "camera", f"Kamera nicht erreichbar: {error}")
            self.notifier.error(f"Kamera nicht erreichbar: {error}")
        elif ok and prev is False:
            self.db.add_event("info", "camera", "Kamera wieder erreichbar")

    # ---- Hintergrund-Thread ----------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="fuellstand-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)

    def trigger(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        log.info("Abruf-Schleife gestartet")
        backoff = 0
        while not self._stop.is_set():
            interval = max(5.0, float(self.config.get("source", "interval_s", default=60)))
            if self.config.get("source", "type") in ("rtsp", "dummy"):
                try:
                    self.capture_once()
                    backoff = 0
                except CaptureError as exc:
                    log.warning("Bildabruf fehlgeschlagen: %s", exc)
                    backoff = min(backoff + 1, 4)
                except Exception as exc:  # noqa: BLE001
                    log.exception("Unerwarteter Fehler im Abruf")
                    self.db.add_event("error", "error", f"Unerwarteter Fehler: {exc}")
            # bei Kamerafehlern kürzer erneut versuchen, max. Intervall
            wait = min(interval, 15 * (2 ** backoff)) if backoff else interval
            self.next_capture = time.time() + wait
            self._wake.wait(wait)
            self._wake.clear()
        log.info("Abruf-Schleife beendet")

    def public_status(self) -> dict:
        with self._lock:
            s = dict(self.status)
        s.update({
            "labels": LABELS,
            "version": __version__,
            "camera_ok": self.camera_ok,
            "last_error": self.last_error,
            "source_type": self.config.get("source", "type"),
            "interval_s": self.config.get("source", "interval_s"),
            "engine_setting": self.config.get("classifier", "engine"),
            "next_capture": datetime.fromtimestamp(self.next_capture).isoformat(timespec="seconds")
            if self.next_capture else None,
        })
        if s.get("confidence") is not None:
            s["confidence"] = round(float(s["confidence"]), 4)
            s["confidence_pct"] = round(float(s["confidence"]) * 100, 1)
        return s
