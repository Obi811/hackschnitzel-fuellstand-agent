"""Trainingsdaten-Ablage: data/train/<label>/<zeitstempel>_<quelle>.jpg"""
from __future__ import annotations

import io
import logging
import shutil
import threading
import zipfile
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from .config import LABEL_SLUGS, LABELS
from .db import Database

log = logging.getLogger(__name__)


class TrainingStore:
    def __init__(self, root: Path, db: Database, config):
        self.root = Path(root)
        self.db = db
        self.config = config
        self._lock = threading.Lock()
        for label in LABELS:
            (self.root / LABEL_SLUGS[label]).mkdir(parents=True, exist_ok=True)

    def _target(self, label: str, source: str) -> Path:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_src = "".join(c for c in source if c.isalnum() or c in "-_")[:20] or "bild"
        return self.root / LABEL_SLUGS[label] / f"{ts}_{safe_src}.jpg"

    def save(self, image: np.ndarray, label: str, source: str, predicted_label: str | None = None,
             confidence: float | None = None, verified: bool = False) -> int:
        if label not in LABELS:
            raise ValueError(f"Unbekanntes Label: {label}")
        quality = int(self.config.get("storage", "jpeg_quality", default=85))
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise ValueError("Bild konnte nicht kodiert werden")
        with self._lock:
            path = self._target(label, source)
            path.write_bytes(buf.tobytes())
            image_id = self.db.add_image(self._rel(path), label, predicted_label, confidence, source, verified, len(buf))
        self.enforce_limits()
        return image_id

    def _rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def abs_path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.root / p

    def relabel(self, image_id: int, new_label: str) -> dict:
        if new_label not in LABELS:
            raise ValueError(f"Unbekanntes Label: {new_label}")
        img = self.db.get_image(image_id)
        if not img:
            raise KeyError(image_id)
        src = self.abs_path(img["path"])
        dst = self.root / LABEL_SLUGS[new_label] / src.name
        with self._lock:
            if src.exists() and src != dst:
                shutil.move(str(src), str(dst))
            self.db.update_image(image_id, label=new_label, path=self._rel(dst), verified=1)
        return {"old": img["label"], "new": new_label}

    def delete(self, image_id: int) -> bool:
        img = self.db.get_image(image_id)
        if not img:
            return False
        with self._lock:
            self.abs_path(img["path"]).unlink(missing_ok=True)
            self.db.delete_image(image_id)
        return True

    def load(self, image_id: int) -> np.ndarray | None:
        img = self.db.get_image(image_id)
        if not img:
            return None
        return cv2.imread(str(self.abs_path(img["path"])))

    def enforce_limits(self) -> int:
        """Rotation: älteste (zuerst unbestätigte) Bilder löschen, bis Limits eingehalten sind."""
        max_images = int(self.config.get("storage", "max_images", default=5000) or 0)
        max_bytes = int(float(self.config.get("storage", "max_mb", default=2000) or 0) * 1024 * 1024)
        removed = 0
        stats = self.db.image_stats()
        total, size = stats["total"], stats["bytes"]
        while (max_images and total > max_images) or (max_bytes and size > max_bytes):
            batch = self.db.oldest_images(50)
            if not batch:
                break
            for img in batch:
                self.abs_path(img["path"]).unlink(missing_ok=True)
                self.db.delete_image(img["id"])
                total -= 1
                size -= img["size"]
                removed += 1
                if not ((max_images and total > max_images) or (max_bytes and size > max_bytes)):
                    break
        if removed:
            log.info("Speicher-Rotation: %d Bilder entfernt", removed)
        return removed

    def export_zip(self, label: str | None = None, verified_only: bool = False) -> io.BytesIO:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            offset = 0
            while True:
                batch = self.db.images(label=label, verified=True if verified_only else None, limit=500, offset=offset)
                if not batch:
                    break
                for img in batch:
                    p = self.abs_path(img["path"])
                    if p.exists():
                        zf.write(p, arcname=f"train/{LABEL_SLUGS[img['label']]}/{p.name}")
                offset += len(batch)
        buf.seek(0)
        return buf

    def labeled_images(self, verified_only: bool = True) -> list[tuple[str, Path]]:
        out = []
        offset = 0
        while True:
            batch = self.db.images(verified=True if verified_only else None, limit=500, offset=offset)
            if not batch:
                break
            out += [(i["label"], self.abs_path(i["path"])) for i in batch]
            offset += len(batch)
        return out
