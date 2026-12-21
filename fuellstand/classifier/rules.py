"""Regelbasierte Füllstand-Erkennung mit OpenCV.

Im konfigurierten ROI (Region of Interest) werden drei Merkmale (je 0..1) berechnet:
  * color      – Anteil der Pixel im HSV-Farbbereich des Füllguts
  * brightness – mittlere Helligkeit (optional invertiert: dunkel = Material)
  * edges      – Kantendichte (Canny), normiert auf edge_norm (Schüttgut ist "unruhig")
Daraus ergibt sich ein gewichteter Füllwert ("score", 0..1), der über zwei Schwellen
den Labels voll / fast leer / leer zugeordnet wird. Eine Hysterese verhindert Flackern
an den Schwellen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

import cv2
import numpy as np

from ..config import LABELS


@dataclass
class Result:
    label: str
    confidence: float
    score: float | None = None
    engine: str = "rules"
    features: dict = field(default_factory=dict)
    probabilities: dict = field(default_factory=dict)
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "label": self.label, "confidence": round(float(self.confidence), 4),
            "score": None if self.score is None else round(float(self.score), 4),
            "engine": self.engine, "features": {k: round(float(v), 4) for k, v in self.features.items()},
            "probabilities": {k: round(float(v), 4) for k, v in self.probabilities.items()}, "note": self.note,
        }


def roi_box(shape, roi: dict) -> tuple[int, int, int, int]:
    h, w = shape[:2]
    x = int(np.clip(float(roi.get("x", 0)), 0, 1) * w)
    y = int(np.clip(float(roi.get("y", 0)), 0, 1) * h)
    rw = int(np.clip(float(roi.get("w", 1)), 0, 1) * w)
    rh = int(np.clip(float(roi.get("h", 1)), 0, 1) * h)
    rw = max(1, min(rw, w - x))
    rh = max(1, min(rh, h - y))
    if x >= w or y >= h:
        return 0, 0, w, h
    return x, y, rw, rh


def crop_roi(img: np.ndarray, roi: dict) -> np.ndarray:
    x, y, w, h = roi_box(img.shape, roi)
    return img[y:y + h, x:x + w]


def color_mask(hsv: np.ndarray, lower, upper) -> np.ndarray:
    lo = np.array(lower, dtype=np.uint8)
    hi = np.array(upper, dtype=np.uint8)
    if lo[0] <= hi[0]:
        return cv2.inRange(hsv, lo, hi)
    # Hue-Bereich über 180 hinweg (z. B. Rot: 170..10)
    m1 = cv2.inRange(hsv, lo, np.array([179, hi[1], hi[2]], dtype=np.uint8))
    m2 = cv2.inRange(hsv, np.array([0, lo[1], lo[2]], dtype=np.uint8), hi)
    return cv2.bitwise_or(m1, m2)


def compute_features(img: np.ndarray, p: dict) -> tuple[dict, np.ndarray, np.ndarray]:
    roi = crop_roi(img, p.get("roi", {}))
    k = int(p.get("blur", 0) or 0)
    if k > 1:
        k = k if k % 2 == 1 else k + 1
        roi = cv2.GaussianBlur(roi, (k, k), 0)
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask = color_mask(hsv, p.get("hsv_lower", [0, 0, 0]), p.get("hsv_upper", [179, 255, 255]))
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, int(p.get("canny_low", 50)), int(p.get("canny_high", 150)))
    color = float(np.count_nonzero(mask)) / mask.size
    brightness = float(gray.mean()) / 255.0
    if p.get("invert_brightness", True):
        brightness = 1.0 - brightness
    edge_density = float(np.count_nonzero(edges)) / edges.size
    edge_norm = max(float(p.get("edge_norm", 0.25)), 1e-6)
    feats = {"color": color, "brightness": brightness, "edges": min(1.0, edge_density / edge_norm)}
    return feats, mask, edges


def combine_score(feats: dict, p: dict) -> float:
    weights = {"color": float(p.get("weight_color", 1)), "brightness": float(p.get("weight_brightness", 0)),
               "edges": float(p.get("weight_edges", 0))}
    total = sum(max(0.0, w) for w in weights.values())
    if total <= 0:
        return feats["color"]
    return float(sum(max(0.0, w) * feats[k] for k, w in weights.items()) / total)


def effective_thresholds(p: dict, prev_label: str | None) -> tuple[float, float]:
    tv = float(p.get("threshold_voll", 0.55))
    tf = float(p.get("threshold_fast_leer", 0.15))
    h = float(p.get("hysteresis", 0) or 0)
    if prev_label == "voll":
        tv -= h
    elif prev_label == "leer":
        tf += h
    elif prev_label == "fast leer":
        tv += h
        tf -= h
    if tf > tv:
        tf = tv
    return tv, tf


def label_from_score(score: float, p: dict, prev_label: str | None = None) -> tuple[str, float]:
    tv, tf = effective_thresholds(p, prev_label)
    if score >= tv:
        label, dist, scale = "voll", score - tv, max(1.0 - tv, 0.05)
    elif score >= tf:
        label, dist, scale = "fast leer", min(score - tf, tv - score), max((tv - tf) / 2, 0.05)
    else:
        label, dist, scale = "leer", tf - score, max(tf, 0.05)
    confidence = 0.5 + 0.5 * float(np.clip(dist / scale, 0, 1))
    return label, confidence


def classify(img: np.ndarray, p: dict, prev_label: str | None = None) -> Result:
    feats, _, _ = compute_features(img, p)
    score = combine_score(feats, p)
    label, conf = label_from_score(score, p, prev_label)
    return Result(label=label, confidence=conf, score=score, engine="rules", features=feats)


def render_preview(img: np.ndarray, p: dict, result: Result | None = None, max_width: int = 960) -> bytes:
    """Bild mit eingezeichnetem ROI und Farbmaske (für Live-Vorschau)."""
    vis = img.copy()
    x, y, w, h = roi_box(img.shape, p.get("roi", {}))
    _, mask, edges = compute_features(img, p)
    sub = vis[y:y + h, x:x + w]
    overlay = sub.copy()
    overlay[mask > 0] = (0, 200, 255)
    overlay[edges > 0] = (255, 255, 0)
    vis[y:y + h, x:x + w] = cv2.addWeighted(sub, 0.55, overlay, 0.45, 0)
    cv2.rectangle(vis, (x, y), (x + w - 1, y + h - 1), (0, 255, 0), 2)
    if result is not None:
        text = f"{result.label}  {result.confidence * 100:.0f}%  score={result.score or 0:.2f}"
        text = text.replace("ü", "ue")
        cv2.rectangle(vis, (0, 0), (min(vis.shape[1], 12 + 14 * len(text)), 34), (0, 0, 0), -1)
        cv2.putText(vis, text, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)
    if vis.shape[1] > max_width:
        f = max_width / vis.shape[1]
        vis = cv2.resize(vis, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else b""


def auto_calibrate(samples: list[tuple[str, np.ndarray]], p: dict) -> dict:
    """Schwellwerte aus gelabelten Bildern ableiten (Mittelpunkt zwischen Klassen-Medianen)."""
    scores: dict[str, list[float]] = {lbl: [] for lbl in LABELS}
    for label, img in samples:
        if img is None or label not in scores:
            continue
        feats, _, _ = compute_features(img, p)
        scores[label].append(combine_score(feats, p))
    missing = [lbl for lbl, s in scores.items() if not s]
    if missing:
        raise ValueError("Für die Kalibrierung fehlen bestätigte Bilder der Klasse(n): " + ", ".join(missing))
    med = {lbl: median(s) for lbl, s in scores.items()}
    if not (med["voll"] > med["fast leer"] > med["leer"]):
        raise ValueError(
            "Merkmale trennen die Klassen nicht in der erwarteten Reihenfolge (voll > fast leer > leer). "
            f"Mediane: voll={med['voll']:.3f}, fast leer={med['fast leer']:.3f}, leer={med['leer']:.3f}. "
            "Bitte ROI, Farbbereich oder Gewichte anpassen.")
    tv = (med["voll"] + med["fast leer"]) / 2
    tf = (med["fast leer"] + med["leer"]) / 2
    new_p = dict(p, threshold_voll=round(tv, 4), threshold_fast_leer=round(tf, 4))
    correct = total = 0
    for label, s in scores.items():
        for v in s:
            total += 1
            correct += int(label_from_score(v, new_p)[0] == label)
    return {
        "threshold_voll": round(tv, 4), "threshold_fast_leer": round(tf, 4),
        "medians": {k: round(v, 4) for k, v in med.items()},
        "counts": {k: len(v) for k, v in scores.items()},
        "accuracy": round(correct / total, 4) if total else None,
    }
