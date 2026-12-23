"""REST-API (JSON)."""
from __future__ import annotations

import base64
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

import cv2
import yaml
from flask import Blueprint, abort, current_app, jsonify, request, send_file

from ..classifier import rules
from ..config import DEFAULTS, LABELS, SECRET_KEYS, _get_path, _remove_path
from ..db import EVENT_CATEGORIES, EVENT_LEVELS
from ..envfile import EnvFileError
from ..sources import HOST_RE, CaptureError, RtspSource, decode_image, derive_camera

bp = Blueprint("api", __name__, url_prefix="/api")

ALLOWED_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def _c(key):
    return current_app.config[key]


def err(msg: str, code: int = 400):
    return jsonify({"ok": False, "error": msg}), code


# ---- Status / Verlauf / Ereignisse ---------------------------------------
@bp.get("/status")
def status():
    """Für den Home-Assistant-REST-Sensor."""
    return jsonify(_c("FA_MONITOR").public_status())


@bp.get("/history")
def history():
    hours = min(float(request.args.get("hours", 24)), 24 * 90)
    rows = _c("FA_DB").readings(hours=hours)
    return jsonify([{"ts": r["ts"], "label": r["label"], "raw_label": r["raw_label"],
                     "confidence": r["confidence"], "score": r["score"]} for r in rows])


@bp.get("/events")
def events():
    a = request.args
    rows = _c("FA_DB").events(level=a.get("level") or None, category=a.get("category") or None,
                              q=a.get("q") or None, since=a.get("since") or None, until=a.get("until") or None,
                              limit=min(int(a.get("limit", 200)), 2000), offset=int(a.get("offset", 0)))
    return jsonify({"events": rows, "categories": EVENT_CATEGORIES, "levels": EVENT_LEVELS})


# ---- Bilder / Upload ------------------------------------------------------
@bp.post("/upload")
def upload():
    """Multipart-Upload: Feld 'file' (mehrfach möglich), optional 'label', 'mode' = classify|train_only."""
    files = request.files.getlist("file") or request.files.getlist("files")
    if not files:
        return err("Keine Datei übermittelt (Feld 'file')")
    label = (request.form.get("label") or "").strip() or None
    if label and label not in LABELS:
        return err(f"Ungültiges Label '{label}'. Erlaubt: {', '.join(LABELS)}")
    mode = request.form.get("mode", "classify")
    if mode == "train_only" and not label:
        return err("Für 'nur Trainingsbild' muss ein Label angegeben werden")
    db, store, monitor = _c("FA_DB"), _c("FA_STORE"), _c("FA_MONITOR")
    results = []
    for f in files:
        name = f.filename or "upload"
        if Path(name).suffix.lower() not in ALLOWED_IMAGE_EXT:
            results.append({"file": name, "ok": False, "error": "Dateityp nicht unterstützt"})
            continue
        try:
            img = decode_image(f.read())
        except CaptureError as exc:
            results.append({"file": name, "ok": False, "error": str(exc)})
            continue
        if mode == "train_only":
            pred = _c("FA_ENGINE").classify(img)
            image_id = store.save(img, label, "upload", predicted_label=pred.label, confidence=pred.confidence, verified=True)
            results.append({"file": name, "ok": True, "image_id": image_id, "label": label, "predicted": pred.label})
        else:
            st = monitor.process(img, "upload", manual_label=label)
            results.append({"file": name, "ok": True, "image_id": st["image_id"], "label": st["label"],
                            "raw_label": st["raw_label"], "confidence": st["confidence"],
                            "stored_label": label or st["raw_label"]})
    ok_n = sum(r["ok"] for r in results)
    db.add_event("info" if ok_n else "warning", "upload",
                 f"{ok_n} von {len(results)} Bild(ern) hochgeladen" + (f" (Label: {label})" if label else ""),
                 {"mode": mode})
    return jsonify({"ok": ok_n > 0, "results": results}), (200 if ok_n else 400)


@bp.post("/capture")
def capture():
    try:
        st = _c("FA_MONITOR").capture_once()
    except CaptureError as exc:
        return err(str(exc), 502)
    return jsonify({"ok": True, "status": _strip(st)})


def _strip(st: dict) -> dict:
    return {k: v for k, v in st.items() if k != "features"}


@bp.get("/images")
def images():
    a = request.args
    verified = {"1": True, "0": False}.get(a.get("verified", ""), None)
    per_page = min(int(a.get("per_page", 48)), 200)
    page = max(1, int(a.get("page", 1)))
    db = _c("FA_DB")
    rows = db.images(label=a.get("label") or None, verified=verified, source=a.get("source") or None,
                     limit=per_page, offset=(page - 1) * per_page)
    return jsonify({"images": rows, "page": page, "per_page": per_page,
                    "total": db.count_images(a.get("label") or None, verified), "stats": db.image_stats()})


@bp.get("/images/<int:image_id>/file")
def image_file(image_id: int):
    img = _c("FA_DB").get_image(image_id)
    if not img:
        abort(404)
    path = _c("FA_STORE").abs_path(img["path"])
    if not path.exists():
        abort(404)
    return send_file(path, mimetype="image/jpeg", max_age=3600)


@bp.post("/images/<int:image_id>/label")
def relabel(image_id: int):
    label = (request.get_json(silent=True) or {}).get("label") or request.form.get("label")
    if label not in LABELS:
        return err(f"Ungültiges Label. Erlaubt: {', '.join(LABELS)}")
    try:
        res = _c("FA_STORE").relabel(image_id, label)
    except KeyError:
        return err("Bild nicht gefunden", 404)
    if res["old"] != label:
        _c("FA_DB").add_event("info", "label", f"Bild #{image_id}: Label korrigiert {res['old']} → {label}",
                              {"image_id": image_id, **res})
    return jsonify({"ok": True, **res})


@bp.post("/images/bulk")
def bulk():
    data = request.get_json(silent=True) or {}
    ids = [int(i) for i in data.get("ids", [])]
    action = data.get("action")
    store, db = _c("FA_STORE"), _c("FA_DB")
    if action == "delete":
        n = sum(store.delete(i) for i in ids)
        db.add_event("info", "label", f"{n} Bild(er) gelöscht")
        return jsonify({"ok": True, "count": n})
    if action == "label" and data.get("label") in LABELS:
        changed = 0
        for i in ids:
            try:
                changed += int(store.relabel(i, data["label"])["old"] != data["label"])
            except KeyError:
                pass
        db.add_event("info", "label", f"{len(ids)} Bild(er) als '{data['label']}' bestätigt ({changed} korrigiert)")
        return jsonify({"ok": True, "count": len(ids), "changed": changed})
    return err("Unbekannte Aktion")


@bp.delete("/images/<int:image_id>")
def delete_image(image_id: int):
    if not _c("FA_STORE").delete(image_id):
        return err("Bild nicht gefunden", 404)
    _c("FA_DB").add_event("info", "label", f"Bild #{image_id} gelöscht")
    return jsonify({"ok": True})


@bp.get("/export.zip")
def export_zip():
    label = request.args.get("label") or None
    buf = _c("FA_STORE").export_zip(label=label, verified_only=request.args.get("verified") == "1")
    name = f"fuellstand_trainingsdaten_{datetime.now():%Y%m%d_%H%M}.zip"
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=name)


@bp.get("/latest.jpg")
def latest_jpg():
    st = _c("FA_MONITOR").status
    if st.get("image_id"):
        return image_file(st["image_id"])
    img = _c("FA_MONITOR").last_image
    if img is None:
        abort(404)
    ok, buf = cv2.imencode(".jpg", img)
    return current_app.response_class(buf.tobytes(), mimetype="image/jpeg")


# ---- Kalibrierung ---------------------------------------------------------
def _preview_image(image_id):
    if image_id:
        return _c("FA_STORE").load(int(image_id))
    mon = _c("FA_MONITOR")
    if mon.last_image is not None:
        return mon.last_image
    if mon.status.get("image_id"):
        return _c("FA_STORE").load(mon.status["image_id"])
    latest = _c("FA_DB").images(limit=1)
    return _c("FA_STORE").load(latest[0]["id"]) if latest else None


@bp.post("/preview")
def preview():
    data = request.get_json(silent=True) or {}
    img = _preview_image(data.get("image_id"))
    if img is None:
        return err("Kein Bild verfügbar – bitte zuerst ein Bild aufnehmen oder hochladen", 404)
    p = dict(_c("FA_CONFIG").section("rules"))
    p.update(data.get("rules") or {})
    res = rules.classify(img, p)
    jpeg = rules.render_preview(img, p, res)
    h, w = img.shape[:2]
    return jsonify({"ok": True, "image": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(),
                    "result": res.as_dict(), "width": w, "height": h})


@bp.post("/calibrate/auto")
def calibrate_auto():
    data = request.get_json(silent=True) or {}
    p = dict(_c("FA_CONFIG").section("rules"))
    p.update(data.get("rules") or {})
    store = _c("FA_STORE")
    samples = [(lbl, cv2.imread(str(path))) for lbl, path in store.labeled_images(verified_only=True)[:600]]
    try:
        res = rules.auto_calibrate(samples, p)
    except ValueError as exc:
        return err(str(exc))
    return jsonify({"ok": True, **res})


# ---- Einstellungen --------------------------------------------------------
def validate_settings(d: dict) -> list[str]:
    errors = []
    unknown = set(d) - set(DEFAULTS)
    if unknown:
        errors.append(f"Unbekannte Abschnitte: {', '.join(sorted(unknown))}")
    src = d.get("source", {})
    if "interval_s" in src and float(src["interval_s"]) < 5:
        errors.append("Intervall muss mindestens 5 Sekunden betragen")
    if src.get("type") not in (None, "rtsp", "dummy", "none"):
        errors.append("Ungültige Bildquelle")
    if d.get("classifier", {}).get("engine") not in (None, "rules", "tflite"):
        errors.append("Ungültiger Klassifikator")
    wa = d.get("whatsapp", {})
    if "notify_on" in wa and any(x not in LABELS for x in wa["notify_on"]):
        errors.append("Ungültiges Label in 'Benachrichtigen bei'")
    if wa.get("provider") not in (None, "waha", "callmebot", "twilio"):
        errors.append("Ungültiger WhatsApp-Anbieter")
    r = d.get("rules", {})
    if "threshold_voll" in r and "threshold_fast_leer" in r and float(r["threshold_voll"]) < float(r["threshold_fast_leer"]):
        errors.append("Schwelle 'voll' muss größer als Schwelle 'fast leer' sein")
    sm = d.get("smoothing", {})
    if "window" in sm and not 1 <= int(sm["window"]) <= 50:
        errors.append("Glättungsfenster muss zwischen 1 und 50 liegen")
    roi = r.get("roi")
    if roi is not None:
        try:
            x, y, w, h = (float(roi[k]) for k in ("x", "y", "w", "h"))
            if not (0 <= x < 1 and 0 <= y < 1 and 0.02 <= w <= 1 and 0.02 <= h <= 1
                    and x + w <= 1.001 and y + h <= 1.001):
                errors.append("Bildausschnitt (ROI) liegt außerhalb des Bildes")
        except (KeyError, TypeError, ValueError):
            errors.append("Bildausschnitt (ROI) unvollständig")
    errors += validate_camera(d.get("camera", {}))
    auth = d.get("auth", {})
    cfg = _c("FA_CONFIG")
    if auth.get("enabled") and not (auth.get("password") or cfg.get("auth", "password")):
        errors.append("Für die Anmeldung muss ein Passwort gesetzt werden")
    return errors


def validate_camera(cam: dict) -> list[str]:
    errors = []
    host = cam.get("host")
    if host not in (None, "") and not HOST_RE.match(str(host).strip()):
        errors.append("Ungültige IP-Adresse bzw. ungültiger Hostname der Kamera (ohne http:// und ohne Pfad)")
    for key, name in (("rtsp_port", "RTSP-Port"), ("http_port", "HTTP-Port")):
        if key in cam and not 1 <= int(cam[key]) <= 65535:
            errors.append(f"{name} muss zwischen 1 und 65535 liegen")
    if "channel" in cam and not 0 <= int(cam["channel"]) <= 31:
        errors.append("Kanal muss zwischen 0 und 31 liegen")
    if cam.get("stream") not in (None, "main", "sub"):
        errors.append("Ungültiger Stream (main oder sub)")
    if cam.get("codec") not in (None, "h264", "h265"):
        errors.append("Ungültiger Codec (h264 oder h265)")
    if cam.get("url_mode") not in (None, "auto", "custom"):
        errors.append("Ungültiger URL-Modus")
    url = cam.get("rtsp_url")
    if url and (not str(url).lower().startswith(("rtsp://", "rtsps://")) or any(c.isspace() for c in str(url))):
        errors.append("Eigene URL muss mit rtsp:// beginnen und darf keine Leerzeichen enthalten")
    for key in ("username", "http_host"):
        if any(c in str(cam.get(key) or "") for c in "\r\n\x00"):
            errors.append(f"Ungültige Zeichen in camera.{key}")
    return errors


@bp.get("/settings")
def get_settings():
    return jsonify(_c("FA_CONFIG").public_view())


@bp.post("/settings")
def save_settings():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return err("JSON-Objekt erwartet")
    data = {k: v for k, v in data.items() if not k.startswith("_")}
    try:
        errors = validate_settings(data)
    except (TypeError, ValueError) as exc:
        errors = [f"Ungültiger Wert: {exc}"]
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400
    cfg = _c("FA_CONFIG")
    if isinstance(data.get("camera"), dict):
        data["camera"].update(derive_camera({**cfg.section("camera"), **data["camera"]}))
    try:
        fixed = cfg.update(data)
    except EnvFileError as exc:
        return jsonify({"ok": False, "errors": [str(exc)]}), 400
    _c("FA_DB").add_event("info", "settings", "Einstellungen geändert: " + ", ".join(sorted(data)))
    if "source" in data or "camera" in data:
        _c("FA_MONITOR").trigger()
    return jsonify({"ok": True, "env_overrides": [".".join(k) for k in sorted(cfg.env_keys)], "fixed_env": fixed})


# ---- Konfiguration sichern / wiederherstellen --------------------------------
@bp.get("/config/export")
def config_export():
    """Konfiguration als YAML – ohne Passwörter/Tokens."""
    body = ("# Füllstand-Agent – Konfigurationssicherung (ohne Passwörter/Tokens)\n"
            f"# erstellt {datetime.now():%Y-%m-%d %H:%M}\n"
            + yaml.safe_dump(_c("FA_CONFIG").export_view(), allow_unicode=True, sort_keys=False))
    name = f"fuellstand_konfiguration_{datetime.now():%Y%m%d_%H%M}.yaml"
    return current_app.response_class(body, mimetype="application/x-yaml",
                                      headers={"Content-Disposition": f'attachment; filename="{name}"'})


@bp.post("/config/import")
def config_import():
    """Sicherung einspielen (Datei im Feld 'file' oder YAML/JSON im Body). Geheimnisse werden ignoriert."""
    f = request.files.get("file")
    raw = f.read() if f else request.get_data()
    if not raw or len(raw) > 512 * 1024:
        return err("Bitte eine Sicherungsdatei (YAML, max. 512 KB) übermitteln")
    try:
        data = yaml.safe_load(raw.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError):
        return err("Datei ist kein gültiges YAML")
    if not isinstance(data, dict):
        return err("Sicherung muss ein YAML-Objekt sein")
    ignored = [".".join(p) for p in SECRET_KEYS if _get_path(data, p) not in (None, "")]
    for p in SECRET_KEYS:
        _remove_path(data, p)
    for p in (("general", "data_dir"), ("logging", "file"), ("setup",)):
        _remove_path(data, p)
    data = {k: v for k, v in data.items() if isinstance(v, dict)}
    try:
        errors = validate_settings(data)
    except (TypeError, ValueError) as exc:
        errors = [f"Ungültiger Wert: {exc}"]
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400
    try:
        fixed = _c("FA_CONFIG").update(data)
    except EnvFileError as exc:
        return jsonify({"ok": False, "errors": [str(exc)]}), 400
    _c("FA_DB").add_event("info", "settings", "Konfiguration wiederhergestellt: " + ", ".join(sorted(data)))
    _c("FA_MONITOR").trigger()
    return jsonify({"ok": True, "sections": sorted(data), "ignored_secrets": sorted(ignored), "fixed_env": fixed})


# ---- Tests ----------------------------------------------------------------
@bp.post("/test/webhook")
def test_webhook():
    cfg = _c("FA_CONFIG")
    if not cfg.get("webhook", "urls"):
        return err("Keine Webhook-URL konfiguriert")
    st = _c("FA_MONITOR").public_status()
    status = {"label": st.get("label") or "voll", "previous_label": st.get("previous_label"),
              "confidence": st.get("confidence") or 1.0, "score": st.get("score"), "engine": st.get("engine"),
              "timestamp": datetime.now().isoformat(timespec="seconds"), "source": "test",
              "image_id": st.get("image_id")}
    results = _c("FA_NOTIFIER").webhook(status, "test", force=True)
    return jsonify({"ok": all(ok for _, ok, _ in results),
                    "results": [{"url": u, "ok": ok, "info": i} for u, ok, i in results]})


@bp.post("/test/homeassistant")
def test_homeassistant():
    st = _c("FA_MONITOR").public_status()
    status = {"label": st.get("label") or "voll", "previous_label": st.get("previous_label"),
              "confidence": st.get("confidence") or 1.0, "score": st.get("score"), "engine": st.get("engine"),
              "timestamp": datetime.now().isoformat(timespec="seconds"), "source": st.get("source") or "test",
              "image_id": st.get("image_id")}
    ok, info = _c("FA_NOTIFIER").ha_push(status, "test", force=True)
    return jsonify({"ok": ok, "info": info}), (200 if ok else 502)


@bp.post("/test/whatsapp")
def test_whatsapp():
    ok, info = _c("FA_NOTIFIER").test_whatsapp()
    return jsonify({"ok": ok, "info": info}), (200 if ok else 502)


@bp.post("/test/camera")
def test_camera():
    cfg = _c("FA_CONFIG")
    try:
        img = RtspSource(cfg).grab()
    except CaptureError as exc:
        _c("FA_DB").add_event("warning", "camera", f"Kamera-Test fehlgeschlagen: {exc}")
        return err(f"Kamera-Test fehlgeschlagen: {exc}", 502)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    h, w = img.shape[:2]
    _c("FA_DB").add_event("info", "camera", f"Kamera-Test erfolgreich ({w}×{h})")
    return jsonify({"ok": True, "width": w, "height": h,
                    "image": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()})


# ---- Modell ---------------------------------------------------------------
@bp.get("/model")
def model_info():
    return jsonify(_c("FA_ENGINE").model_info())


@bp.post("/model/upload")
def model_upload():
    model = request.files.get("model")
    if not model or not (model.filename or "").lower().endswith(".tflite"):
        return err("Bitte eine .tflite-Datei im Feld 'model' hochladen")
    engine = _c("FA_ENGINE")
    mdir: Path = engine.model_dir
    mdir.mkdir(parents=True, exist_ok=True)
    meta_f, labels_f = request.files.get("meta"), request.files.get("labels")
    if meta_f and meta_f.filename:
        try:
            meta = json.loads(meta_f.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return err("model.json ist kein gültiges JSON")
        (mdir / "model.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        (mdir / "labels.txt").unlink(missing_ok=True)
    elif labels_f and labels_f.filename:
        (mdir / "labels.txt").write_bytes(labels_f.read())
        (mdir / "model.json").unlink(missing_ok=True)
    fd, tmp = tempfile.mkstemp(dir=mdir, suffix=".tflite")
    with os.fdopen(fd, "wb") as fh:
        fh.write(model.read())
    os.replace(tmp, mdir / "model.tflite")
    engine.reload_model()
    info = engine.model_info()
    _c("FA_DB").add_event("info" if info["loaded"] else "warning", "system",
                          "TFLite-Modell hochgeladen" + ("" if info["loaded"] else f" – nicht ladbar: {info['error']}"))
    return jsonify({"ok": True, "model": info})


@bp.delete("/model")
def model_delete():
    engine = _c("FA_ENGINE")
    for name in ("model.tflite", "model.json", "labels.txt"):
        (engine.model_dir / name).unlink(missing_ok=True)
    engine.reload_model()
    _c("FA_DB").add_event("info", "system", "TFLite-Modell entfernt – Regel-Logik aktiv")
    return jsonify({"ok": True})
