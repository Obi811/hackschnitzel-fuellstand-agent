import base64
import io
import json
import zipfile

from conftest import DEMO, FakeSession


def jpg(slug="leer", idx=1):
    return (DEMO / slug / f"demo_{slug}_{idx:02d}.jpg").read_bytes()


def test_pages_render(app_factory):
    c = app_factory().test_client()
    for p in ["/", "/ereignisse", "/galerie", "/upload", "/kalibrierung", "/einstellungen", "/health"]:
        r = c.get(p)
        assert r.status_code == 200, p
    assert "Füllstand" in c.get("/").get_data(as_text=True)


def test_status_and_capture(app_factory):
    c = app_factory().test_client()
    assert c.get("/api/status").json["label"] is None
    r = c.post("/api/capture")
    assert r.status_code == 200 and r.json["status"]["label"] == "voll"
    s = c.get("/api/status").json
    from fuellstand import __version__
    assert s["version"] == __version__ == "1.1.0"
    assert s["label"] == "voll" and s["source"] == "dummy" and 0 < s["confidence"] <= 1 and s["timestamp"]
    assert len(c.get("/api/history").json) == 1


def test_upload_classify_and_smoothing(app_factory):
    c = app_factory("smoothing:\n  window: 3\n  min_votes: 2\n").test_client()
    c.post("/api/upload", data={"file": (io.BytesIO(jpg("voll")), "a.jpg")})
    r = c.post("/api/upload", data={"file": (io.BytesIO(jpg("leer")), "b.jpg")})
    assert r.json["results"][0]["raw_label"] == "leer" and r.json["results"][0]["label"] == "voll"
    r = c.post("/api/upload", data={"file": (io.BytesIO(jpg("leer", 2)), "c.jpg")})
    assert r.json["results"][0]["label"] == "leer"
    msgs = [e["message"] for e in c.get("/api/events?category=status").json["events"]]
    assert "Status: voll → leer" in msgs


def test_upload_train_only_and_validation(app_factory):
    c = app_factory().test_client()
    r = c.post("/api/upload", data={"file": (io.BytesIO(jpg("leer")), "a.jpg"), "label": "fast leer", "mode": "train_only"})
    assert r.status_code == 200
    img = c.get("/api/images").json["images"][0]
    assert img["label"] == "fast leer" and img["verified"] == 1 and img["path"].startswith("fast_leer/")
    assert c.get("/api/status").json["label"] is None  # Status unverändert
    assert c.post("/api/upload", data={}).status_code == 400
    assert c.post("/api/upload", data={"file": (io.BytesIO(b"xx"), "a.txt")}).status_code == 400
    assert c.post("/api/upload", data={"file": (io.BytesIO(b"kaputt"), "a.jpg")}).status_code == 400
    assert c.post("/api/upload", data={"file": (io.BytesIO(jpg()), "a.jpg"), "label": "halb"}).status_code == 400


def test_relabel_delete_export(app_factory, tmp_path):
    app = app_factory()
    c = app.test_client()
    c.post("/api/upload", data={"file": (io.BytesIO(jpg("voll")), "a.jpg")})
    img = c.get("/api/images").json["images"][0]
    assert c.get(f"/api/images/{img['id']}/file").data[:2] == b"\xff\xd8"
    r = c.post(f"/api/images/{img['id']}/label", json={"label": "leer"})
    assert r.json == {"ok": True, "old": "voll", "new": "leer"}
    store = app.config["FA_STORE"]
    assert (store.root / "leer").glob("*.jpg") and not list((store.root / "voll").glob("*.jpg"))
    assert any("korrigiert" in e["message"] for e in c.get("/api/events?category=label").json["events"])
    z = zipfile.ZipFile(io.BytesIO(c.get("/api/export.zip").data))
    assert len(z.namelist()) == 1 and z.namelist()[0].startswith("train/leer/")
    assert c.delete(f"/api/images/{img['id']}").json["ok"]
    assert c.get("/api/images").json["total"] == 0
    assert c.delete("/api/images/999").status_code == 404


def test_bulk_label(app_factory):
    c = app_factory().test_client()
    for i in (1, 2):
        c.post("/api/upload", data={"file": (io.BytesIO(jpg("leer", i)), "a.jpg")})
    ids = [i["id"] for i in c.get("/api/images").json["images"]]
    r = c.post("/api/images/bulk", json={"ids": ids, "action": "label", "label": "fast leer"})
    assert r.json["changed"] == 2
    assert c.get("/api/images?verified=1&label=fast%20leer").json["total"] == 2


def test_storage_rotation(app_factory):
    c = app_factory("storage:\n  max_images: 3\n").test_client()
    for i in range(1, 6):
        c.post("/api/upload", data={"file": (io.BytesIO(jpg("leer", i)), "a.jpg")})
    assert c.get("/api/images").json["total"] == 3


def test_preview_and_calibrate(app_factory):
    c = app_factory().test_client()
    assert c.post("/api/preview", json={}).status_code == 404
    for slug, label in (("voll", "voll"), ("fast_leer", "fast leer"), ("leer", "leer")):
        for i in (1, 3, 5):
            c.post("/api/upload", data={"file": (io.BytesIO(jpg(slug, i)), "a.jpg"), "label": label, "mode": "train_only"})
    r = c.post("/api/preview", json={"rules": {"roi": {"x": 0, "y": 0, "w": 1, "h": 1}}})
    assert r.json["image"].startswith("data:image/jpeg;base64,")
    base64.b64decode(r.json["image"].split(",", 1)[1])
    r = c.post("/api/calibrate/auto", json={})
    assert r.status_code == 200 and r.json["accuracy"] == 1.0


def test_settings_roundtrip_and_validation(app_factory):
    c = app_factory().test_client()
    r = c.post("/api/settings", json={"source": {"interval_s": 120}, "auth": {"password": "geheim"}})
    assert r.json["ok"]
    s = c.get("/api/settings").json
    assert s["source"]["interval_s"] == 120 and s["auth"]["password"] == "" and s["auth"]["password_set"]
    assert c.post("/api/settings", json={"source": {"interval_s": 1}}).status_code == 400
    assert c.post("/api/settings", json={"rules": {"threshold_voll": 0.1, "threshold_fast_leer": 0.5}}).status_code == 400
    assert c.post("/api/settings", json={"unbekannt": {}}).status_code == 400
    assert c.post("/api/settings", data="x").status_code == 400


def test_auth_basic_and_token(app_factory):
    import base64 as b64
    c = app_factory(environ={"FA__AUTH__ENABLED": "true", "FA__AUTH__PASSWORD": "pw",
                             "FA__AUTH__API_TOKEN": "tok123"}).test_client()
    assert c.get("/").status_code == 401
    assert c.get("/api/status").status_code == 401
    assert c.get("/health").status_code == 200
    hdr = {"Authorization": "Basic " + b64.b64encode(b"admin:pw").decode()}
    assert c.get("/", headers=hdr).status_code == 200
    assert c.get("/api/status", headers={"Authorization": "Bearer tok123"}).status_code == 200
    assert c.get("/api/status", headers={"X-API-Token": "falsch"}).status_code == 401
    assert c.get("/", headers={"X-API-Token": "tok123"}).status_code == 401  # Token nur für /api


def test_status_public(app_factory):
    c = app_factory(environ={"FA__AUTH__ENABLED": "true", "FA__AUTH__PASSWORD": "pw",
                             "FA__AUTH__STATUS_PUBLIC": "true"}).test_client()
    assert c.get("/api/status").status_code == 200
    assert c.get("/api/events").status_code == 401


def test_webhook_test_endpoint(app_factory):
    s = FakeSession()
    c = app_factory(environ={"FA__WEBHOOK__URLS": '["http://ha/api/webhook/x"]'}, session=s).test_client()
    r = c.post("/api/test/webhook")
    assert r.json["ok"] and s.calls[0][2]["json"]["event"] == "test"


def test_status_change_triggers_webhook(app_factory):
    s = FakeSession()
    c = app_factory(environ={"FA__WEBHOOK__ENABLED": "true", "FA__WEBHOOK__URLS": '["http://ha/x"]',
                             "FA__SMOOTHING__WINDOW": "1", "FA__SMOOTHING__MIN_VOTES": "1"}, session=s).test_client()
    c.post("/api/upload", data={"file": (io.BytesIO(jpg("voll")), "a.jpg")})
    c.post("/api/upload", data={"file": (io.BytesIO(jpg("voll", 2)), "a.jpg")})
    c.post("/api/upload", data={"file": (io.BytesIO(jpg("leer")), "a.jpg")})
    labels = [(call[2]["json"]["previous_label"], call[2]["json"]["label"]) for call in s.calls]
    assert labels == [(None, "voll"), ("voll", "leer")]


def test_camera_error_logged_once(app_factory):
    c = app_factory(environ={"FA__SOURCE__TYPE": "rtsp", "FA__CAMERA__RTSP_URL": "rtsp://127.0.0.1:1/x",
                             "FA__CAMERA__TIMEOUT_S": "1", "FA__CAMERA__RETRIES": "0"}).test_client()
    assert c.post("/api/capture").status_code == 502
    assert c.post("/api/capture").status_code == 502
    ev = c.get("/api/events?category=camera").json["events"]
    assert len(ev) == 1 and "nicht erreichbar" in ev[0]["message"]
    assert c.get("/api/status").json["camera_ok"] is False


def test_model_upload_invalid(app_factory):
    c = app_factory().test_client()
    assert c.post("/api/model/upload", data={}).status_code == 400
    r = c.post("/api/model/upload", data={"model": (io.BytesIO(b"x"), "m.tflite"),
                                           "meta": (io.BytesIO(json.dumps({"labels": ["voll", "fast_leer", "leer"]}).encode()), "model.json")})
    assert r.status_code == 200 and r.json["model"]["loaded"] is False
    assert c.delete("/api/model").json["ok"]


def test_dummy_source_advances_between_captures(app_factory):
    c = app_factory(environ={"FA__STORAGE__SAVE_IMAGES": "false"}).test_client()
    raws = [c.post("/api/capture").json["status"]["raw_label"] for _ in range(18)]
    assert raws == ["voll"] * 6 + ["fast leer"] * 6 + ["leer"] * 6
