#!/usr/bin/env python3
"""Trainiert ein kleines Bildklassifikationsmodell (voll / fast leer / leer) und exportiert TFLite.

Benötigt TensorFlow (auf dem PC: `pip install tensorflow`; auf dem Pi 4/5 64-bit ebenfalls möglich, aber langsam).
Für den Betrieb auf dem Pi reicht danach tflite-runtime / ai-edge-litert.

Beispiele:
  # direkt aus dem Datenordner des Agents (Ordner data/train/<label>/)
  python scripts/train_model.py --data data/train --out data/models

  # aus dem ZIP-Export der Galerie
  python scripts/train_model.py --zip fuellstand_trainingsdaten_20261221.zip --out modell/

  # mit MobileNetV2-Transfer-Learning (besser, braucht Download der ImageNet-Gewichte)
  python scripts/train_model.py --data data/train --arch mobilenet --epochs 15

  # ROI wie in der Weboberfläche ausschneiden (Werte aus config.yaml übernehmen)
  python scripts/train_model.py --data data/train --config config.yaml
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import zipfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fuellstand.classifier.rules import crop_roi  # noqa: E402
from fuellstand.config import LABEL_SLUGS, LABELS  # noqa: E402

EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def load_dataset(data_dir: Path, size: int, roi: dict | None):
    xs, ys = [], []
    for idx, label in enumerate(LABELS):
        folder = data_dir / LABEL_SLUGS[label]
        files = [p for p in folder.glob("*") if p.suffix.lower() in EXTS] if folder.exists() else []
        print(f"  {label:10s}: {len(files)} Bilder")
        for p in files:
            img = cv2.imread(str(p))
            if img is None:
                continue
            if roi:
                img = crop_roi(img, roi)
            img = cv2.cvtColor(cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
            xs.append(img)
            ys.append(idx)
    if not xs:
        raise SystemExit("Keine Trainingsbilder gefunden.")
    counts = np.bincount(ys, minlength=3)
    if (counts < 3).any():
        raise SystemExit(f"Zu wenige Bilder pro Klasse (min. 3, empfohlen 50+): {dict(zip(LABELS, counts.tolist()))}")
    return np.array(xs, np.float32), np.array(ys, np.int64)


def build_model(tf, arch: str, size: int):
    aug = tf.keras.Sequential([
        tf.keras.layers.RandomFlip("horizontal"),
        tf.keras.layers.RandomRotation(0.03),
        tf.keras.layers.RandomZoom(0.1),
        tf.keras.layers.RandomContrast(0.2),
        tf.keras.layers.RandomBrightness(0.2, value_range=(0, 255)),
    ], name="augmentation")
    inp = tf.keras.Input((size, size, 3))
    x = aug(inp)
    if arch == "mobilenet":
        base = tf.keras.applications.MobileNetV2(input_shape=(size, size, 3), include_top=False,
                                                 weights="imagenet", alpha=0.35)
        base.trainable = False
        x = tf.keras.layers.Rescaling(1 / 127.5, offset=-1)(x)
        x = base(x, training=False)
        x = tf.keras.layers.GlobalAveragePooling2D()(x)
    else:  # kleines CNN – schnell, auch auf dem Pi trainierbar
        x = tf.keras.layers.Rescaling(1 / 255.0)(x)
        for f in (16, 32, 64):
            x = tf.keras.layers.Conv2D(f, 3, padding="same", activation="relu")(x)
            x = tf.keras.layers.MaxPooling2D()(x)
        x = tf.keras.layers.Conv2D(64, 3, padding="same", activation="relu")(x)
        x = tf.keras.layers.GlobalAveragePooling2D()(x)
    x = tf.keras.layers.Dropout(0.3)(x)
    out = tf.keras.layers.Dense(len(LABELS), activation="softmax")(x)
    model = tf.keras.Model(inp, out)
    model.compile(optimizer=tf.keras.optimizers.Adam(1e-3), loss="sparse_categorical_crossentropy", metrics=["accuracy"])
    return model


def main() -> None:
    ap = argparse.ArgumentParser(description="Füllstand-Modell trainieren und als TFLite exportieren")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--data", default=str(ROOT / "data" / "train"), help="Ordner mit voll/ fast_leer/ leer/")
    src.add_argument("--zip", help="ZIP-Export aus der Galerie")
    ap.add_argument("--out", default=str(ROOT / "data" / "models"))
    ap.add_argument("--arch", choices=["cnn", "mobilenet"], default="cnn")
    ap.add_argument("--size", type=int, default=128)
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--val-split", type=float, default=0.2)
    ap.add_argument("--config", help="config.yaml – ROI daraus übernehmen")
    ap.add_argument("--no-roi", action="store_true", help="Ganzes Bild verwenden")
    ap.add_argument("--quantize", action="store_true", help="Dynamische Quantisierung (kleiner, schneller)")
    args = ap.parse_args()

    try:
        import tensorflow as tf
    except ImportError:
        raise SystemExit("TensorFlow ist nicht installiert: pip install tensorflow (auf dem PC empfohlen)")

    roi = None
    if not args.no_roi:
        from fuellstand.config import Config
        roi = Config(args.config, environ={}).get("rules", "roi") if args.config else None
        if roi is None:
            roi = Config(ROOT / "config.yaml", environ={}).get("rules", "roi")
    print(f"ROI: {roi if roi else 'ganzes Bild'}")

    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(args.data)
        if args.zip:
            with zipfile.ZipFile(args.zip) as zf:
                zf.extractall(tmp)
            data_dir = Path(tmp) / "train"
        print(f"Lade Bilder aus {data_dir}")
        x, y = load_dataset(data_dir, args.size, roi)

    rng = np.random.default_rng(1)
    idx = rng.permutation(len(x))
    x, y = x[idx], y[idx]
    n_val = max(1, int(len(x) * args.val_split)) if len(x) >= 10 else 0
    xv, yv, xt, yt = x[:n_val], y[:n_val], x[n_val:], y[n_val:]
    counts = np.bincount(yt, minlength=3)
    class_weight = {i: float(len(yt) / (3 * max(c, 1))) for i, c in enumerate(counts)}

    model = build_model(tf, args.arch, args.size)
    cb = [tf.keras.callbacks.EarlyStopping(patience=6, restore_best_weights=True,
                                           monitor="val_accuracy" if n_val else "accuracy")]
    model.fit(xt, yt, validation_data=(xv, yv) if n_val else None, epochs=args.epochs,
              batch_size=args.batch, class_weight=class_weight, callbacks=cb, verbose=2)
    if n_val:
        loss, acc = model.evaluate(xv, yv, verbose=0)
        print(f"Validierungsgenauigkeit: {acc:.3f}")
        pred = model.predict(xv, verbose=0).argmax(1)
        cm = np.zeros((3, 3), int)
        for t, p in zip(yv, pred):
            cm[t, p] += 1
        print("Konfusionsmatrix (Zeile = wahr, Spalte = Vorhersage):", LABELS)
        print(cm)

    conv = tf.lite.TFLiteConverter.from_keras_model(model)
    if args.quantize:
        conv.optimizations = [tf.lite.Optimize.DEFAULT]
    tflite = conv.convert()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "model.tflite").write_bytes(tflite)
    meta = {"labels": LABELS, "preprocess": "0_255", "use_roi": bool(roi), "input_size": args.size,
            "arch": args.arch, "samples": int(len(x))}
    (out / "model.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Fertig: {out / 'model.tflite'} ({len(tflite) / 1024:.0f} KB) + model.json")
    print("Hochladen über Einstellungen → Klassifikation & Modell, danach Verfahren 'TensorFlow-Lite' wählen.")


if __name__ == "__main__":
    main()
