import sys
from pathlib import Path

import cv2
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEMO = ROOT / "demo_images"


def demo_files():
    return sorted(DEMO.rglob("*.jpg"))


def truth(path: Path) -> str:
    return path.parent.name.replace("_", " ")


@pytest.fixture
def demo_image():
    def _load(slug: str, idx: int = 3):
        return cv2.imread(str(DEMO / slug / f"demo_{slug}_{idx:02d}.jpg"))
    return _load


class FakeResponse:
    def __init__(self, status=200, text="ok", headers=None, content=b""):
        self.status_code = status
        self.text = text
        self.headers = headers or {}
        self.content = content


class FakeSession:
    """Zeichnet HTTP-Aufrufe auf, statt sie zu senden."""

    def __init__(self, status=200, fail_times=0):
        self.calls = []
        self.status = status
        self.fail_times = fail_times

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        if self.fail_times > 0:
            self.fail_times -= 1
            return FakeResponse(500, "fehler")
        return FakeResponse(self.status)

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return FakeResponse(self.status)


@pytest.fixture
def fake_session():
    return FakeSession()


@pytest.fixture
def app_factory(tmp_path):
    from fuellstand.app import create_app

    def _make(extra_yaml: str = "", environ=None, session=None, setup_done: bool = True):
        """setup_done=True: Einrichtung gilt als abgeschlossen (sonst leitet die Oberfläche auf /einrichtung um)."""
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            ("setup:\n  completed: true\n" if setup_done else "")
            + f"general:\n  data_dir: {tmp_path / 'data'}\n"
            f"logging:\n  file: {tmp_path / 'log.txt'}\n"
            f"source:\n  type: dummy\n  dummy_dir: {DEMO}\n" + extra_yaml, encoding="utf-8")
        return create_app(str(cfg), start_monitor=False, environ=environ or {}, async_notify=False,
                          http_session=session, env_path=tmp_path / ".env")
    return _make
