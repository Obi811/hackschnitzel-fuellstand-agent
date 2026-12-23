"""Einrichtungsassistent: Umleitung, Bestandsinstallation, URL-Bildung, Geheimnisse, Zugriffsschutz, CSRF."""
import base64
import os
import socket
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from dotenv import dotenv_values

from conftest import DEMO
from fuellstand import envfile
from fuellstand.camera_setup import diagnose, parse_probe_match
from fuellstand.config import Config, camera_configured, needs_setup
from fuellstand.sources import (build_reolink_rtsp_template, build_rtsp_url, build_snapshot_url, derive_camera,
                                is_reolink_login_error, parse_reolink_url)

PW = "Ge#h:e/i@m%1 ü"  # Sonderzeichen, die in URLs kodiert werden müssen
ORIGIN = {"Origin": "http://localhost"}


def basic(user="admin", pw="geheim123"):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


def fresh(app_factory, extra=""):
    return app_factory(extra, setup_done=False)


# ---- Erststart-Umleitung / Bestandsinstallation -------------------------------
def test_first_start_redirects_to_wizard(app_factory):
    c = fresh(app_factory).test_client()
    for path in ("/", "/einstellungen", "/galerie"):
        r = c.get(path)
        assert r.status_code == 302 and r.headers["Location"].endswith("/einrichtung"), path
    assert c.get("/einrichtung").status_code == 200
    assert "Einrichtungsassistent" in c.get("/einrichtung").get_data(as_text=True)
    assert c.get("/health").status_code == 200
    assert c.get("/api/status").status_code == 200  # API nie umleiten
    assert c.get("/api/setup/state").get_json()["needs_setup"] is True


def test_existing_installation_not_forced_into_wizard(app_factory, tmp_path):
    extra = ("camera:\n  rtsp_url: rtsp://{user}:{password}@192.0.2.10:554/h264Preview_01_sub\n"
             "  username: admin\nrules:\n  threshold_voll: 0.6\n")
    app = fresh(app_factory, extra)
    c = app.test_client()
    assert c.get("/").status_code == 200
    st = c.get("/api/setup/state").get_json()
    assert st["needs_setup"] is False and st["completed"] is False
    # Assistent erneut starten: Felder aus der vorhandenen URL vorausgefüllt
    assert st["config"]["camera"]["host"] == "192.0.2.10" and st["config"]["camera"]["stream"] == "sub"
    # Speichern über die Einstellungen verliert keine Werte
    assert c.post("/api/settings", json={"source": {"interval_s": 120}}).status_code == 200
    saved = yaml.safe_load((tmp_path / "config.yaml").read_text())
    assert saved["camera"]["rtsp_url"].endswith("h264Preview_01_sub")
    assert saved["rules"]["threshold_voll"] == 0.6


def test_placeholder_is_not_a_configuration():
    assert not camera_configured({"rtsp_url": "rtsp://{user}:{password}@KAMERA-IP:554/h264Preview_01_sub"})
    assert not camera_configured({"rtsp_url": "rtsp://<ip>:554/x"})
    assert camera_configured({"host": "cam.local"})
    assert camera_configured({"http_fallback": True, "http_host": "192.0.2.5"})
    class Stub:
        def __init__(self, d):
            self.d = d

        def get(self, sec, key):
            return self.d[sec].get(key)

        def section(self, sec):
            return self.d[sec]

    assert needs_setup(Stub({"setup": {"completed": None}, "camera": {}}))
    assert not needs_setup(Stub({"setup": {"completed": True}, "camera": {}}))
    assert needs_setup(Stub({"setup": {"completed": False}, "camera": {"host": "cam"}}))


def test_env_camera_counts_as_existing(app_factory):
    c = app_factory(environ={"FA__CAMERA__RTSP_URL": "rtsp://192.0.2.20:554/h264Preview_01_main"},
                    setup_done=False).test_client()
    assert c.get("/").status_code == 200


# ---- URL-Bildung ---------------------------------------------------------------
def test_reolink_url_building():
    cam = {"host": "192.0.2.10", "username": "admin", "password": PW, "rtsp_port": 554, "channel": 0, "stream": "sub"}
    tpl = build_reolink_rtsp_template(cam)
    assert tpl == "rtsp://{user}:{password}@192.0.2.10:554/h264Preview_01_sub"
    assert PW not in tpl
    url = build_rtsp_url({**cam, "rtsp_url": tpl})
    assert url == "rtsp://admin:Ge%23h%3Ae%2Fi%40m%251%20%C3%BC@192.0.2.10:554/h264Preview_01_sub"
    assert urlsplit(url).hostname == "192.0.2.10"
    assert build_reolink_rtsp_template({**cam, "channel": 2, "stream": "main", "codec": "h265", "rtsp_port": 8554}) \
        == "rtsp://{user}:{password}@192.0.2.10:8554/h265Preview_03_main"
    assert build_reolink_rtsp_template({"host": "fd00::5"}) == "rtsp://[fd00::5]:554/h264Preview_01_sub"
    snap = build_snapshot_url({**cam, "http_port": 8081, "http_host": ""})
    assert snap.startswith("http://192.0.2.10:8081/cgi-bin/api.cgi?" + "cmd=Snap&channel=0") and snap.endswith("password=***")
    q = parse_qs(urlsplit(build_snapshot_url({**cam, "http_host": "192.0.2.10"}, reveal=True)).query)
    assert q["password"] == [PW] and q["user"] == ["admin"]


def test_derive_and_parse_camera():
    d = derive_camera({"url_mode": "auto", "host": "cam.local", "http_port": 80, "channel": 1, "username": "u"})
    assert d == {"rtsp_url": "rtsp://{user}:{password}@cam.local:554/h264Preview_02_sub", "http_host": "cam.local",
                 "http_channel": 1}
    assert derive_camera({"url_mode": "custom", "host": "cam.local"}) == {}
    assert parse_reolink_url("rtsp://a:b@192.0.2.1:554/h265Preview_02_main") == {
        "host": "192.0.2.1", "rtsp_port": 554, "channel": 1, "stream": "main", "codec": "h265"}
    assert parse_reolink_url("rtsp://192.0.2.1/live") is None


# ---- .env-Datei ------------------------------------------------------------------
def test_envfile_atomic_600_and_escaping(tmp_path):
    p = tmp_path / ".env"
    p.write_text("# Kommentar\nFA__AUTH__PASSWORD=alt\nFA__AUTH__PASSWORD=doppelt\nANDERES=1\n")
    os.chmod(p, 0o644)
    nasty = 'a"b\\c $HOME #x \'y'
    envfile.update_env(p, {"FA__AUTH__PASSWORD": nasty, "FA__CAMERA__PASSWORD": PW})
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    vals = dotenv_values(p, interpolate=False)
    assert vals["FA__AUTH__PASSWORD"] == nasty and vals["FA__CAMERA__PASSWORD"] == PW and vals["ANDERES"] == "1"
    text = p.read_text()
    assert text.count("FA__AUTH__PASSWORD=") == 1 and "# Kommentar" in text
    with pytest.raises(envfile.EnvFileError) as ei:
        envfile.update_env(p, {"FA__AUTH__PASSWORD": "x\nFA__AUTH__ENABLED=false"})
    assert "FA__AUTH__ENABLED" not in str(ei.value)
    with pytest.raises(envfile.EnvFileError):
        envfile.update_env(p, {"BOESE KEY": "1"})
    assert dotenv_values(p, interpolate=False)["FA__AUTH__PASSWORD"] == nasty  # nichts geändert
    assert not [f for f in os.listdir(tmp_path) if f.startswith(".env.") or f.endswith(".tmp")]


def test_config_secret_goes_to_env_not_yaml(tmp_path):
    c = Config(tmp_path / "c.yaml", environ={})
    c.update({"camera": {"host": "cam.local", "password": PW}, "homeassistant": {"token": "ha-tok-xyz"}})
    assert PW not in (tmp_path / "c.yaml").read_text() and "ha-tok-xyz" not in (tmp_path / "c.yaml").read_text()
    assert dotenv_values(tmp_path / ".env", interpolate=False)["FA__CAMERA__PASSWORD"] == PW
    c2 = Config(tmp_path / "c.yaml", environ={})
    assert c2.get("camera", "password") == PW and c2.get("homeassistant", "token") == "ha-tok-xyz"
    c2.update({"camera": {"password": ""}})  # leer = unverändert
    assert Config(tmp_path / "c.yaml", environ={}).get("camera", "password") == PW


def test_own_env_values_are_not_reported_as_fixed(tmp_path):
    env = {}
    c = Config(tmp_path / "c.yaml", environ=env)
    c.update({"camera": {"password": PW}})
    assert c.fixed_env_keys() == []  # selbst geschrieben → weiter über die Oberfläche änderbar
    # wie nach einem Neustart mit load_dotenv: gleicher Wert in der Umgebung → weiterhin verwaltbar
    assert Config(tmp_path / "c.yaml", environ=dict(env)).fixed_env_keys() == []
    # fremde Umgebungsvariable mit anderem Wert überdeckt die .env → festgelegt
    assert Config(tmp_path / "c.yaml", environ={"FA__CAMERA__PASSWORD": "x"}).fixed_env_keys() == ["camera.password"]


def test_legacy_yaml_secret_is_moved(tmp_path):
    (tmp_path / "c.yaml").write_text("camera:\n  password: altgeheim\n")
    c = Config(tmp_path / "c.yaml", environ={})
    c.update({"source": {"interval_s": 90}})
    assert "altgeheim" not in (tmp_path / "c.yaml").read_text()
    assert Config(tmp_path / "c.yaml", environ={}).get("camera", "password") == "altgeheim"


# ---- Assistent-API ---------------------------------------------------------------
def test_wizard_save_masks_secrets(app_factory, tmp_path):
    c = fresh(app_factory).test_client()
    r = c.post("/api/setup/save", json={"auth": {"username": "admin", "password": "geheim123", "enabled": True},
                                         "camera": {"host": "192.0.2.10", "username": "admin", "password": PW}})
    assert r.status_code == 200, r.get_json()
    assert "***" in r.get_json()["urls"]["snapshot"] and PW not in r.get_data(as_text=True)
    for url in ("/api/setup/state", "/api/settings"):
        body = c.get(url).get_data(as_text=True)
        assert PW not in body and "geheim123" not in body
    st = c.get("/api/setup/state").get_json()["config"]
    assert st["camera"]["password_set"] and st["auth"]["password_set"] and st["camera"]["password"] == ""
    assert st["auth"]["enabled"] is False  # erst beim Abschluss
    assert st["camera"]["rtsp_url"] == "rtsp://{user}:{password}@192.0.2.10:554/h264Preview_01_sub"
    y = (tmp_path / "config.yaml").read_text()
    assert PW not in y and "geheim123" not in y
    assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600
    # Wizard läuft -> Umleitung bleibt, obwohl nun eine Kamera eingetragen ist
    assert c.get("/").status_code == 302


def test_wizard_validation(app_factory):
    c = fresh(app_factory).test_client()
    assert c.post("/api/setup/save", json={"auth": {"password": "kurz"}}).status_code == 400
    assert c.post("/api/setup/save", json={"camera": {"host": "http://x/y"}}).status_code == 400
    assert c.post("/api/setup/save", json={"camera": {"channel": 99}}).status_code == 400
    assert c.post("/api/setup/save", json={"camera": {"url_mode": "custom", "rtsp_url": "http://x"}}).status_code == 400
    r = c.post("/api/setup/save", json={"camera": {"password": "a\nFA__AUTH__ENABLED=false"}})
    assert r.status_code == 400 and "FA__AUTH__ENABLED" not in r.get_data(as_text=True)
    r = c.post("/api/setup/complete")
    assert r.status_code == 400 and len(r.get_json()["errors"]) >= 2


def test_complete_enables_auth_and_protects_wizard(app_factory, tmp_path):
    c = fresh(app_factory, "auth:\n  api_token: tok123\n").test_client()
    assert c.post("/api/setup/save", json={"auth": {"username": "admin", "password": "geheim123"},
                                         "camera": {"host": "192.0.2.10", "username": "admin", "password": PW}}
                  ).status_code == 200
    r = c.post("/api/setup/complete")
    assert r.status_code == 200 and r.get_json()["redirect"] == "/"
    for path in ("/einrichtung", "/api/setup/state", "/", "/einstellungen"):
        assert c.get(path).status_code == 401, path
    assert c.post("/api/setup/save", json={"camera": {"host": "evil"}}).status_code == 401
    assert c.post("/api/setup/complete").status_code == 401
    assert c.get("/einrichtung", headers=basic()).status_code == 200  # erneut startbar mit Anmeldung
    assert c.get("/", headers=basic()).status_code == 200  # keine Umleitung mehr
    assert c.get("/api/setup/state", headers=basic()).get_json()["completed"] is True
    assert c.get("/api/status", headers={"Authorization": "Bearer tok123"}).status_code == 200
    assert c.get("/", headers=basic(pw="falsch")).status_code == 401
    saved = yaml.safe_load((tmp_path / "config.yaml").read_text())
    assert saved["setup"]["completed"] is True and saved["auth"]["enabled"] is True
    assert saved["source"]["type"] == "rtsp"


def test_csrf_blocks_foreign_origin_but_not_scripts(app_factory):
    c = app_factory().test_client()
    body = {"source": {"interval_s": 90}}
    assert c.post("/api/settings", json=body, headers={"Origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/settings", json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/api/settings", json=body, headers={"Referer": "http://evil.example/x"}).status_code == 403
    assert c.post("/api/settings", json=body, headers=ORIGIN).status_code == 200
    assert c.post("/api/settings", json=body, headers={"Sec-Fetch-Site": "same-origin", **ORIGIN}).status_code == 200
    assert c.post("/api/settings", json=body).status_code == 200  # curl/HA ohne Browser-Header
    assert c.get("/api/status", headers={"Origin": "http://evil.example"}).status_code == 200


def test_csrf_with_api_token(app_factory):
    c = app_factory(environ={"FA__AUTH__ENABLED": "true", "FA__AUTH__PASSWORD": "pw",
                             "FA__AUTH__API_TOKEN": "tok123"}).test_client()
    hdr = {"Authorization": "Bearer tok123"}
    assert c.post("/api/settings", json={"source": {"interval_s": 90}}, headers=hdr).status_code == 200
    assert c.post("/api/settings", json={"source": {"interval_s": 90}},
                  headers={**hdr, "Origin": "http://evil.example"}).status_code == 403


def test_export_import_without_secrets(app_factory, tmp_path):
    c = app_factory("camera:\n  host: 192.0.2.10\n").test_client()
    c.post("/api/settings", json={"camera": {"password": PW}, "homeassistant": {"token": "ha-tok-xyz"},
                                  "rules": {"threshold_voll": 0.7}})
    r = c.get("/api/config/export")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    text = r.get_data(as_text=True)
    assert PW not in text and "ha-tok-xyz" not in text and "data_dir" not in text
    exported = yaml.safe_load(text)
    assert exported["rules"]["threshold_voll"] == 0.7 and exported["camera"]["host"] == "192.0.2.10"
    exported["rules"]["threshold_voll"] = 0.65
    exported["camera"]["password"] = "ueberschreiben?"
    exported["general"] = {"data_dir": "/etc"}
    import io
    r = c.post("/api/config/import", data={"file": (io.BytesIO(yaml.safe_dump(exported).encode()), "s.yaml")},
               content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["ignored_secrets"] == ["camera.password"]
    cfg = c.application.config["FA_CONFIG"]
    assert cfg.get("rules", "threshold_voll") == 0.65 and cfg.get("camera", "password") == PW
    assert cfg.get("general", "data_dir") == str(tmp_path / "data")
    assert c.post("/api/config/import", data=b"[1,2]").status_code == 400
    assert c.post("/api/config/import", data=b"a: [").status_code == 400


def test_pages_render_with_new_sections(app_factory):
    c = app_factory().test_client()
    s = c.get("/einstellungen").get_data(as_text=True)
    assert 'name="camera.host"' in s and "/api/config/export" in s and "/einrichtung" in s


# ---- Kameradiagnose mit Attrappe -------------------------------------------------
def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def mock_camera():
    jpg = sorted(DEMO.rglob("*.jpg"))[0].read_bytes()

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            q = parse_qs(urlsplit(self.path).query)
            if q.get("user") == ["admin"] and q.get("password") == [PW]:
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.end_headers()
                self.wfile.write(jpg)
            else:
                body = b'[{"cmd":"Snap","code":1,"error":{"detail":"login failed","rspCode":-6}}]'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def test_diagnose_http_snapshot_and_errors(mock_camera):
    closed = _free_port()
    cam = {"host": "127.0.0.1", "url_mode": "auto", "username": "admin", "password": PW, "rtsp_port": closed,
           "http_port": mock_camera, "channel": 0, "stream": "sub", "http_fallback": True, "timeout_s": 3}
    cam.update(derive_camera(cam))
    res = diagnose(cam, probe_timeout=1)
    assert res["ok"] and res["via"] == "http" and res["code"] == "ok_http" and res["image"] is not None
    assert "RTSP" in res["warning"] and PW not in res["warning"]
    bad = diagnose({**cam, "password": "falsch"}, probe_timeout=1)
    assert not bad["ok"] and bad["code"] == "auth" and "falsch" not in bad["message"]
    off = diagnose({**cam, "http_fallback": False, "http_port": closed,
                    "http_host": f"127.0.0.1:{closed}"}, probe_timeout=1)
    assert not off["ok"] and off["code"] == "rtsp_off"
    assert diagnose({}, probe_timeout=1)["code"] == "config"


def test_wizard_camera_test_endpoint(app_factory, mock_camera):
    c = fresh(app_factory).test_client()
    cam = {"host": "127.0.0.1", "username": "admin", "password": PW, "rtsp_port": _free_port(),
           "http_port": mock_camera, "http_fallback": True, "timeout_s": 3}
    r = c.post("/api/setup/camera/test", json={"camera": cam})
    d = r.get_json()
    assert r.status_code == 200, d
    assert d["image"].startswith("data:image/jpeg;base64,") and d["via"] == "http"
    assert PW not in r.get_data(as_text=True)
    assert c.post("/api/preview", json={"rules": {"roi": {"x": 0, "y": 0, "w": 1, "h": 1}}}).status_code == 200
    r = c.post("/api/setup/camera/test", json={"camera": {**cam, "password": "falsch"}})
    assert r.status_code == 502 and r.get_json()["code"] == "auth"


def test_reolink_login_error_detection():
    assert is_reolink_login_error(b'[{"cmd":"Snap","code":1,"error":{"detail":"login failed","rspCode":-6}}]')
    assert not is_reolink_login_error(b"\xff\xd8\xff\xe0JFIF")


def test_parse_probe_match():
    xml = (b'<?xml version="1.0"?><s:Envelope xmlns:s="x" xmlns:d="y"><s:Body><d:ProbeMatches><d:ProbeMatch>'
           b'<d:Scopes>onvif://www.onvif.org/name/Reolink%20RLC-510A onvif://www.onvif.org/hardware/RLC-510A</d:Scopes>'
           b'<d:XAddrs>http://192.0.2.33:8000/onvif/device_service</d:XAddrs></d:ProbeMatch></d:ProbeMatches>'
           b'</s:Body></s:Envelope>')
    m = parse_probe_match(xml, "192.0.2.99")
    assert m["ip"] == "192.0.2.33" and m["reolink"] and m["name"] == "Reolink RLC-510A"
    assert parse_probe_match(b"<x>nix</x>", "1.2.3.4") is None
    assert parse_probe_match(b"<ProbeMatch><XAddrs>http://cam.local/x</XAddrs></ProbeMatch>", "192.0.2.7")["ip"] == "192.0.2.7"
