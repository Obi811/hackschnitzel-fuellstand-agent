from fuellstand.config import Config


def test_env_overrides_and_types(tmp_path):
    env = {"FA__SOURCE__INTERVAL_S": "30", "FA__WEBHOOK__ENABLED": "true",
           "FA__WEBHOOK__URLS": '["http://ha/api/webhook/x"]',
           "FA__CAMERA__RTSP_URL": "rtsp://{user}:{password}@1.2.3.4/h264Preview_01_sub",
           "FA__CAMERA__PASSWORD": "12345"}
    c = Config(tmp_path / "c.yaml", environ=env)
    assert c.get("source", "interval_s") == 30
    assert c.get("webhook", "enabled") is True
    assert c.get("webhook", "urls") == ["http://ha/api/webhook/x"]
    assert c.get("camera", "rtsp_url").startswith("rtsp://{user}")
    assert c.get("camera", "password") == "12345"


def test_update_persists_and_keeps_secrets(tmp_path):
    c = Config(tmp_path / "c.yaml", environ={})
    c.update({"auth": {"password": "geheim"}, "source": {"interval_s": 120}})
    c.update({"auth": {"password": ""}})  # leeres Feld = unverändert
    c2 = Config(tmp_path / "c.yaml", environ={})
    assert c2.get("auth", "password") == "geheim"
    assert c2.get("source", "interval_s") == 120


def test_public_view_masks_secrets(tmp_path):
    c = Config(tmp_path / "c.yaml", environ={"FA__HOMEASSISTANT__TOKEN": "abc"})
    v = c.public_view()
    assert v["homeassistant"]["token"] == "" and v["homeassistant"]["token_set"] is True
    assert "homeassistant.token" in v["_env_keys"]
    assert "homeassistant.token" in v["_fixed_env"]  # echte Umgebungsvariable → nicht über die Oberfläche änderbar
