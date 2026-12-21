import pytest

from conftest import FakeSession
from fuellstand.config import Config
from fuellstand.db import Database
from fuellstand.notify import Notifier
from fuellstand.notify.homeassistant import build_state, push_state
from fuellstand.notify.webhook import build_payload, send_webhook
from fuellstand.notify.whatsapp import CallMeBotAdapter, TwilioAdapter, WahaAdapter, render_template

STATUS = {"label": "fast leer", "previous_label": "voll", "confidence": 0.83, "score": 0.3, "engine": "rules",
          "timestamp": "2026-12-21T10:00:00", "source": "kamera", "image_id": 7}


def make(tmp_path, env, session):
    cfg = Config(tmp_path / "c.yaml", environ=env)
    db = Database(":memory:")
    return Notifier(cfg, db, async_send=False, session=session), db


def test_webhook_payload():
    p = build_payload(STATUS, "status_change", "http://pi:8080/")
    assert p["label"] == "fast leer" and p["confidence_pct"] == 83.0 and p["source"] == "kamera"
    assert p["image_url"] == "http://pi:8080/api/images/7/file"
    assert "image_url" not in build_payload(STATUS, "x", "")


def test_send_webhook_retries(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    s = FakeSession(fail_times=2)
    ok, info = send_webhook("http://ha/hook", {"a": 1}, retries=2, session=s)
    assert ok and len(s.calls) == 3
    s = FakeSession(status=500)
    ok, info = send_webhook("http://ha/hook", {"a": 1}, retries=1, session=s)
    assert not ok and info == "HTTP 500"


def test_notifier_webhook_on_change(tmp_path):
    s = FakeSession()
    n, db = make(tmp_path, {"FA__WEBHOOK__ENABLED": "true", "FA__WEBHOOK__URLS": '["http://ha/api/webhook/abc"]'}, s)
    n.status_changed(STATUS)
    assert len(s.calls) == 1
    method, url, kw = s.calls[0]
    assert url == "http://ha/api/webhook/abc" and kw["json"]["event"] == "status_change"
    assert any("Webhook" in e["message"] and "abc" not in e["message"] for e in db.events())


def test_notifier_webhook_disabled(tmp_path):
    s = FakeSession()
    n, _ = make(tmp_path, {"FA__WEBHOOK__URLS": '["http://ha/x"]'}, s)
    n.status_changed(STATUS)
    assert s.calls == []


def test_periodic_webhook(tmp_path):
    s = FakeSession()
    n, _ = make(tmp_path, {"FA__WEBHOOK__ENABLED": "true", "FA__WEBHOOK__URLS": '["http://ha/x"]',
                           "FA__WEBHOOK__PERIODIC_S": "3600"}, s)
    assert n.maybe_periodic(STATUS) is True
    assert n.maybe_periodic(STATUS) is False  # Intervall noch nicht erreicht
    assert len(s.calls) == 1 and s.calls[0][2]["json"]["event"] == "periodic"


def test_homeassistant_push(tmp_path):
    s = FakeSession()
    n, db = make(tmp_path, {"FA__HOMEASSISTANT__ENABLED": "true", "FA__HOMEASSISTANT__URL": "http://ha:8123/",
                            "FA__HOMEASSISTANT__TOKEN": "tok"}, s)
    n.status_changed(STATUS)
    method, url, kw = s.calls[0]
    assert url == "http://ha:8123/api/states/sensor.fuellstand"
    assert kw["headers"]["Authorization"] == "Bearer tok"
    assert kw["json"]["state"] == "fast leer" and kw["json"]["attributes"]["confidence"] == 83.0


def test_homeassistant_errors():
    assert push_state({"url": "", "token": ""}, STATUS)[0] is False
    ok, info = push_state({"url": "http://ha", "token": "x"}, STATUS, session=FakeSession(status=401))
    assert not ok and "401" in info
    assert build_state({"label": None}, {})["state"] == "unknown"


def wa_env(**extra):
    env = {"FA__WHATSAPP__ENABLED": "true", "FA__WHATSAPP__WAHA__BASE_URL": "http://waha:3000",
           "FA__WHATSAPP__WAHA__CHAT_IDS": '["490000000000"]', "FA__WHATSAPP__MIN_INTERVAL_S": "900"}
    env.update(extra)
    return env


def test_whatsapp_transition_rules(tmp_path):
    n, _ = make(tmp_path, wa_env(), FakeSession())
    assert n.should_whatsapp("voll", "fast leer")[0] is True
    assert n.should_whatsapp("fast leer", "leer")[0] is True
    assert n.should_whatsapp("leer", "voll")[0] is False  # nicht in notify_on
    assert n.should_whatsapp(None, "leer")[0] is False  # erster Status nach Start
    assert n.should_whatsapp("leer", "leer")[0] is False


def test_whatsapp_debounce(tmp_path):
    s = FakeSession()
    n, _ = make(tmp_path, wa_env(), s)
    n.status_changed(STATUS)
    n.status_changed(dict(STATUS, previous_label="fast leer", label="leer"))
    wa_calls = [c for c in s.calls if "sendText" in c[1]]
    assert len(wa_calls) == 1  # zweite Nachricht durch Mindestabstand unterdrückt
    body = wa_calls[0][2]["json"]
    assert body["chatId"] == "490000000000@c.us" and "FAST LEER" in body["text"] and "83%" in body["text"]


def test_whatsapp_disabled(tmp_path):
    s = FakeSession()
    n, _ = make(tmp_path, wa_env(FA__WHATSAPP__ENABLED="false"), s)
    n.status_changed(STATUS)
    assert s.calls == []


def test_whatsapp_failure_logged(tmp_path):
    n, db = make(tmp_path, wa_env(), FakeSession(status=500))
    ok, info = n.test_whatsapp()
    assert not ok and "500" in info
    assert any(e["level"] == "error" for e in db.events(category="notification"))


def test_waha_api_key_and_group():
    s = FakeSession()
    WahaAdapter({"base_url": "http://w:3000/", "api_key": "k", "chat_ids": ["123@g.us"]}, session=s).send("hi")
    _, url, kw = s.calls[0]
    assert url == "http://w:3000/api/sendText" and kw["headers"]["X-Api-Key"] == "k" and kw["json"]["chatId"] == "123@g.us"


def test_callmebot_and_twilio():
    s = FakeSession()
    CallMeBotAdapter({"phone": "+49170", "api_key": "k"}, session=s).send("hallo")
    assert s.calls[0][0] == "GET" and s.calls[0][2]["params"]["text"] == "hallo"
    s = FakeSession()
    TwilioAdapter({"account_sid": "AC1", "auth_token": "t", "from_number": "+1415", "to_numbers": ["+49170"]},
                  session=s).send("x")
    assert s.calls[0][2]["data"]["To"] == "whatsapp:+49170"
    with pytest.raises(Exception):
        TwilioAdapter({}, session=s).send("x")


def test_render_template_unknown_placeholder():
    assert render_template("{label} {unbekannt}", {"label": "leer"}) == "leer {unbekannt}"
