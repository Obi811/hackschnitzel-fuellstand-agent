#!/usr/bin/env python3
"""Erzeugt synthetische Demobilder eines Behälters (voll / fast leer / leer).

Aufruf:  python scripts/generate_demo_images.py [--out demo_images] [--count 6]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

LEVELS = {"voll": (0.75, 0.95), "fast_leer": (0.20, 0.40), "leer": (0.0, 0.06)}
W, H = 640, 480
BOX = (160, 72, 480, 432)  # x1, y1, x2, y2 – passt zum Standard-ROI


def make_image(level: float, rng: np.random.Generator) -> np.ndarray:
    img = np.zeros((H, W, 3), np.float32)
    # Hintergrund: Wand mit Helligkeitsverlauf
    grad = np.linspace(150, 110, H, dtype=np.float32)[:, None]
    img[:] = np.dstack([grad + 5, grad + 3, grad])[:, :, :] * np.ones((1, W, 1), np.float32)
    x1, y1, x2, y2 = BOX
    # Behälter-Innenraum: Edelstahl, leicht bläulich, wenig Sättigung
    inner = np.linspace(185, 150, x2 - x1, dtype=np.float32)[None, :]
    img[y1:y2, x1:x2] = np.dstack([inner + 6, inner + 3, inner])
    # Füllgut (braunes Schüttgut, z. B. Pellets) mit unruhiger Oberfläche
    fill_h = int(level * (y2 - y1))
    if fill_h > 0:
        xs = np.arange(x1, x2)
        surface = (y2 - fill_h + 6 * np.sin(xs / 23.0 + rng.uniform(0, 6)) + rng.normal(0, 1.5, xs.size)).astype(int)
        base = np.array([35, 85, 150], np.float32)  # BGR
        for i, x in enumerate(xs):
            top = min(y2, max(y1, surface[i]))
            col = base + rng.normal(0, 18, (y2 - top, 3))
            img[top:y2, x] = col
        # Körnung
        grains = rng.integers(0, 2, (y2 - y1, x2 - x1)) * rng.normal(0, 25, (y2 - y1, x2 - x1))
        mask = np.zeros((H, W), bool)
        for i, x in enumerate(xs):
            mask[max(y1, surface[i]):y2, x] = True
        sub = img[y1:y2, x1:x2]
        sub[mask[y1:y2, x1:x2]] += grains[mask[y1:y2, x1:x2]][:, None]
    # Behälterwände
    cv2.rectangle(img, (x1 - 6, y1 - 6), (x2 + 6, y2 + 6), (70, 70, 75), 8)
    # Beleuchtung + Sensorrauschen
    img *= rng.uniform(0.8, 1.15)
    img += rng.normal(0, 4, img.shape)
    out = np.clip(img, 0, 255).astype(np.uint8)
    cv2.putText(out, "CAM 01", (12, H - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (230, 230, 230), 1, cv2.LINE_AA)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "demo_images"))
    ap.add_argument("--count", type=int, default=6)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)
    out = Path(args.out)
    for slug, (lo, hi) in LEVELS.items():
        (out / slug).mkdir(parents=True, exist_ok=True)
        for i in range(args.count):
            level = lo + (hi - lo) * (i / max(1, args.count - 1))
            cv2.imwrite(str(out / slug / f"demo_{slug}_{i + 1:02d}.jpg"), make_image(level, rng),
                        [cv2.IMWRITE_JPEG_QUALITY, 88])
    print(f"Demobilder erzeugt in {out}")


if __name__ == "__main__":
    main()
