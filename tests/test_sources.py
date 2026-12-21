from fuellstand.config import Config
from fuellstand.sources import DummySource, build_rtsp_url, redact


def test_build_rtsp_url_placeholders():
    url = build_rtsp_url({"rtsp_url": "rtsp://{user}:{password}@1.2.3.4:554/h264Preview_01_main",
                          "username": "admin", "password": "p@ss:w/rd"})
    assert url == "rtsp://admin:p%40ss%3Aw%2Frd@1.2.3.4:554/h264Preview_01_main"


def test_build_rtsp_url_auto_insert():
    assert build_rtsp_url({"rtsp_url": "rtsp://1.2.3.4/x", "username": "u", "password": "p"}) == "rtsp://u:p@1.2.3.4/x"
    assert build_rtsp_url({"rtsp_url": "rtsp://a:b@1.2.3.4/x", "username": "u"}) == "rtsp://a:b@1.2.3.4/x"


def test_redact():
    assert redact("rtsp://admin:geheim@1.2.3.4/x") == "rtsp://admin:***@1.2.3.4/x"


def test_dummy_source_cycles(tmp_path):
    from conftest import DEMO
    cfg = Config(tmp_path / "c.yaml", environ={"FA__SOURCE__DUMMY_DIR": str(DEMO)})
    src = DummySource(cfg)
    imgs = [src.grab() for _ in range(3)]
    assert all(i is not None and i.ndim == 3 for i in imgs)
