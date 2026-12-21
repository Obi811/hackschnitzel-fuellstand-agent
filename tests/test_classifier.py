import numpy as np
import pytest

from conftest import ROOT, demo_files, truth
from fuellstand.classifier import ClassifierEngine, Smoother, rules
from fuellstand.config import DEFAULTS, LABELS, Config

import cv2

P = DEFAULTS["rules"]


@pytest.mark.parametrize("path", demo_files(), ids=lambda p: p.name)
def test_rules_classify_demo_images(path):
    res = rules.classify(cv2.imread(str(path)), P)
    assert res.label == truth(path)
    assert 0.5 <= res.confidence <= 1.0
    assert res.engine == "rules"


def test_score_monotonic(demo_image):
    s = {slug: rules.classify(demo_image(slug), P).score for slug in ("voll", "fast_leer", "leer")}
    assert s["voll"] > s["fast_leer"] > s["leer"]


def test_label_from_score_thresholds():
    p = dict(P, threshold_voll=0.6, threshold_fast_leer=0.2, hysteresis=0.0)
    assert rules.label_from_score(0.9, p)[0] == "voll"
    assert rules.label_from_score(0.6, p)[0] == "voll"
    assert rules.label_from_score(0.4, p)[0] == "fast leer"
    assert rules.label_from_score(0.1, p)[0] == "leer"


def test_hysteresis_keeps_previous_label():
    p = dict(P, threshold_voll=0.6, threshold_fast_leer=0.2, hysteresis=0.05)
    assert rules.label_from_score(0.58, p, prev_label="voll")[0] == "voll"
    assert rules.label_from_score(0.58, p, prev_label="fast leer")[0] == "fast leer"
    assert rules.label_from_score(0.63, p, prev_label="fast leer")[0] == "fast leer"
    assert rules.label_from_score(0.66, p, prev_label="fast leer")[0] == "voll"
    assert rules.label_from_score(0.22, p, prev_label="leer")[0] == "leer"


def test_roi_box_clamped():
    img = np.zeros((100, 200, 3), np.uint8)
    assert rules.roi_box(img.shape, {"x": 0.5, "y": 0.5, "w": 1, "h": 1}) == (100, 50, 100, 50)
    assert rules.roi_box(img.shape, {"x": -1, "y": 0, "w": 2, "h": 2}) == (0, 0, 200, 100)


def test_hue_wraparound_red():
    img = np.zeros((10, 10, 3), np.uint8)
    img[:] = (0, 0, 255)  # rein rot (H=0)
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    assert rules.color_mask(hsv, [170, 50, 50], [10, 255, 255]).all()


def test_preview_returns_jpeg(demo_image):
    img = demo_image("voll")
    data = rules.render_preview(img, P, rules.classify(img, P))
    assert data[:2] == b"\xff\xd8"


def test_auto_calibrate(demo_image):
    samples = [(lbl, demo_image(slug, i)) for lbl, slug in (("voll", "voll"), ("fast leer", "fast_leer"), ("leer", "leer"))
               for i in range(1, 7)]
    res = rules.auto_calibrate(samples, P)
    assert res["threshold_voll"] > res["threshold_fast_leer"]
    assert res["accuracy"] == 1.0


def test_auto_calibrate_missing_class(demo_image):
    with pytest.raises(ValueError, match="fehlen"):
        rules.auto_calibrate([("voll", demo_image("voll"))], P)


def test_smoother_majority():
    s = Smoother(window=3, min_votes=2)
    assert s.update("voll") == ("voll", True)  # erster Wert sofort
    assert s.update("leer") == ("voll", False)  # einzelner Ausreißer
    assert s.update("voll") == ("voll", False)
    assert s.update("voll") == ("voll", False)
    assert s.update("leer") == ("voll", False)  # [voll, voll, leer]
    assert s.update("leer") == ("leer", True)  # [voll, leer, leer] -> Mehrheit erreicht


def test_smoother_window_one_switches_immediately():
    s = Smoother(window=1, min_votes=1, initial="voll")
    assert s.update("leer") == ("leer", True)


def test_engine_falls_back_without_model(tmp_path, demo_image):
    cfg = Config(tmp_path / "c.yaml", environ={"FA__CLASSIFIER__ENGINE": "tflite"})
    engine = ClassifierEngine(cfg, tmp_path / "models")
    res = engine.classify(demo_image("leer"))
    assert res.engine == "rules" and res.label == "leer"
    assert "Fallback" in res.note


def test_engine_tflite_model(tmp_path):
    from fuellstand.classifier.tflite_model import runtime_available
    if not runtime_available():
        pytest.skip("keine TFLite-Laufzeit installiert")
    cfg = Config(tmp_path / "c.yaml", environ={"FA__CLASSIFIER__ENGINE": "tflite"})
    engine = ClassifierEngine(cfg, ROOT / "tests" / "fixtures" / "demo_model")
    hits = 0
    for path in demo_files():
        res = engine.classify(cv2.imread(str(path)))
        assert res.engine in ("tflite", "rules")
        assert res.label in LABELS
        hits += res.label == truth(path)
    assert hits >= len(demo_files()) - 2


def test_engine_broken_model_falls_back(tmp_path, demo_image):
    mdir = tmp_path / "models"
    mdir.mkdir()
    (mdir / "model.tflite").write_bytes(b"kein modell")
    cfg = Config(tmp_path / "c.yaml", environ={"FA__CLASSIFIER__ENGINE": "tflite"})
    res = ClassifierEngine(cfg, mdir).classify(demo_image("voll"))
    assert res.engine == "rules" and res.label == "voll"
