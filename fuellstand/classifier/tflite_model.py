"""Optionales TensorFlow-Lite-Modell (tflite-runtime / ai-edge-litert / tensorflow)."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import cv2
import numpy as np

from ..config import LABELS, SLUG_LABELS
from .rules import Result, crop_roi

log = logging.getLogger(__name__)


_INTERPRETER = None


def load_interpreter_class():
    global _INTERPRETER
    if _INTERPRETER is not None:
        return _INTERPRETER
    for mod in ("tflite_runtime.interpreter", "ai_edge_litert.interpreter"):
        try:
            _INTERPRETER = __import__(mod, fromlist=["Interpreter"]).Interpreter
            return _INTERPRETER
        except Exception:  # noqa: BLE001 - jede Variante ist optional
            continue
    try:  # volles TensorFlow (z. B. auf dem PC)
        import tensorflow as tf
        _INTERPRETER = tf.lite.Interpreter
    except Exception:  # noqa: BLE001
        _INTERPRETER = None
    return _INTERPRETER


def runtime_available() -> bool:
    return load_interpreter_class() is not None


def normalize_label(name: str) -> str | None:
    name = name.strip()
    if name in LABELS:
        return name
    return SLUG_LABELS.get(name)


class TFLiteClassifier:
    """Lädt model.tflite + model.json (oder labels.txt) aus dem Modellordner."""

    def __init__(self, model_dir: Path):
        self.model_dir = Path(model_dir)
        self.model_path = self.model_dir / "model.tflite"
        interpreter_cls = load_interpreter_class()
        if interpreter_cls is None:
            raise RuntimeError("Keine TFLite-Laufzeit installiert (pip install tflite-runtime oder ai-edge-litert)")
        if not self.model_path.exists():
            raise FileNotFoundError("Kein Modell vorhanden (data/models/model.tflite)")
        self.meta = self._load_meta()
        self.labels = self.meta["labels"]
        self.interpreter = interpreter_cls(model_path=str(self.model_path), num_threads=2)
        self.interpreter.allocate_tensors()
        self.inp = self.interpreter.get_input_details()[0]
        self.out = self.interpreter.get_output_details()[0]
        self.mtime = self.model_path.stat().st_mtime
        log.info("TFLite-Modell geladen: %s, Labels=%s, Eingabe=%s", self.model_path, self.labels, self.inp["shape"])

    def _load_meta(self) -> dict:
        meta = {"labels": ["fast leer", "leer", "voll"], "preprocess": "0_255", "use_roi": True}
        mj = self.model_dir / "model.json"
        lt = self.model_dir / "labels.txt"
        if mj.exists():
            meta.update(json.loads(mj.read_text(encoding="utf-8")))
        elif lt.exists():
            meta["labels"] = [ln for ln in lt.read_text(encoding="utf-8").splitlines() if ln.strip()]
        labels = [normalize_label(x) for x in meta["labels"]]
        if None in labels or len(labels) != 3:
            raise ValueError(f"Ungültige Modell-Labels: {meta['labels']} (erwartet: voll, fast leer, leer)")
        meta["labels"] = labels
        return meta

    def preprocess(self, img: np.ndarray, roi: dict | None) -> np.ndarray:
        if self.meta.get("use_roi", True) and roi:
            img = crop_roi(img, roi)
        _, h, w, _ = self.inp["shape"]
        rgb = cv2.cvtColor(cv2.resize(img, (int(w), int(h)), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        x = rgb.astype(np.float32)
        pre = self.meta.get("preprocess", "0_255")
        if pre == "0_1":
            x /= 255.0
        elif pre == "-1_1":
            x = x / 127.5 - 1.0
        dtype = self.inp["dtype"]
        if dtype in (np.uint8, np.int8):
            scale, zero = self.inp.get("quantization", (0.0, 0))
            if scale:
                x = np.round(x / scale + zero)
            info = np.iinfo(dtype)
            x = np.clip(x, info.min, info.max)
        return np.expand_dims(x.astype(dtype), 0)

    def classify(self, img: np.ndarray, roi: dict | None = None) -> Result:
        self.interpreter.set_tensor(self.inp["index"], self.preprocess(img, roi))
        self.interpreter.invoke()
        y = self.interpreter.get_tensor(self.out["index"])[0].astype(np.float32)
        scale, zero = self.out.get("quantization", (0.0, 0))
        if scale:
            y = (y - zero) * scale
        if y.min() < 0 or abs(float(y.sum()) - 1.0) > 0.05:  # Logits -> Softmax
            e = np.exp(y - y.max())
            y = e / e.sum()
        probs = {lbl: float(p) for lbl, p in zip(self.labels, y)}
        best = max(probs, key=probs.get)
        return Result(label=best, confidence=probs[best], score=None, engine="tflite", probabilities=probs)
