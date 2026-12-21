"""Klassifikator-Fassade: wählt Regeln oder TFLite (mit Fallback auf Regeln)."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np

from . import rules
from .rules import Result
from .smoothing import Smoother
from .tflite_model import TFLiteClassifier, runtime_available

log = logging.getLogger(__name__)

__all__ = ["ClassifierEngine", "Result", "Smoother", "rules"]


class ClassifierEngine:
    def __init__(self, config, model_dir: Path):
        self.config = config
        self.model_dir = Path(model_dir)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self._model: TFLiteClassifier | None = None
        self._model_error: str | None = None
        self._failed_mtime: float | None = None
        self._lock = threading.Lock()

    def _get_model(self) -> TFLiteClassifier | None:
        path = self.model_dir / "model.tflite"
        with self._lock:
            if not path.exists():
                self._model, self._model_error = None, "Kein Modell vorhanden"
                return None
            mtime = path.stat().st_mtime
            if self._model is not None and self._model.mtime == mtime:
                return self._model
            if self._model is None and self._failed_mtime == mtime:
                return None  # bekannter Fehler – nicht bei jedem Bild erneut versuchen
            try:
                self._model, self._model_error, self._failed_mtime = TFLiteClassifier(self.model_dir), None, None
            except Exception as exc:  # noqa: BLE001
                log.warning("TFLite-Modell nicht nutzbar: %s", exc)
                self._model, self._model_error, self._failed_mtime = None, str(exc), mtime
            return self._model

    def reload_model(self) -> None:
        with self._lock:
            self._model, self._failed_mtime = None, None
        self._get_model()

    def model_info(self) -> dict:
        model = self._get_model()
        return {
            "runtime_available": runtime_available(),
            "model_present": (self.model_dir / "model.tflite").exists(),
            "loaded": model is not None,
            "labels": model.labels if model else None,
            "input_shape": [int(v) for v in model.inp["shape"]] if model else None,
            "error": self._model_error if model is None else None,
        }

    def classify(self, img: np.ndarray, prev_label: str | None = None) -> Result:
        p = self.config.section("rules")
        rule_result = rules.classify(img, p, prev_label)
        if self.config.get("classifier", "engine") != "tflite":
            return rule_result
        model = self._get_model()
        if model is None:
            rule_result.note = f"Regel-Fallback: {self._model_error}"
            return rule_result
        try:
            res = model.classify(img, p.get("roi"))
        except Exception as exc:  # noqa: BLE001
            log.exception("TFLite-Klassifikation fehlgeschlagen")
            rule_result.note = f"Regel-Fallback: Modellfehler {exc}"
            return rule_result
        min_conf = float(self.config.get("classifier", "tflite_min_confidence", default=0.5))
        if res.confidence < min_conf:
            rule_result.note = f"Regel-Fallback: Modell-Konfidenz {res.confidence:.2f} < {min_conf:.2f}"
            rule_result.probabilities = res.probabilities
            return rule_result
        res.score = rule_result.score
        res.features = rule_result.features
        return res
