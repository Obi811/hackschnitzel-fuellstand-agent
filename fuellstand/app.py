"""Flask-Anwendung (App-Factory)."""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask

from .auth import check_csrf, check_request
from .classifier import ClassifierEngine
from .config import Config
from .db import Database
from .monitor import Monitor
from .notify import Notifier
from .storage import TrainingStore

BASE_DIR = Path(__file__).resolve().parent.parent


def setup_logging(config: Config) -> None:
    lc = config.section("logging")
    root = logging.getLogger()
    root.setLevel(getattr(logging, str(lc.get("level", "INFO")).upper(), logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler) for h in root.handlers):
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    log_file = config.resolve_path(lc.get("file", "data/logs/fuellstand.log"))
    log_file.parent.mkdir(parents=True, exist_ok=True)
    for h in list(root.handlers):
        if isinstance(h, RotatingFileHandler):
            root.removeHandler(h)
            h.close()
    fh = RotatingFileHandler(log_file, maxBytes=int(lc.get("max_bytes", 1_000_000)),
                             backupCount=int(lc.get("backups", 5)), encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)


def create_app(config_path: str | None = None, start_monitor: bool | None = None, environ=None,
               async_notify: bool = True, http_session=None, env_path: str | None = None) -> Flask:
    config_path = Path(config_path or os.environ.get("FA_CONFIG", BASE_DIR / "config.yaml"))
    # .env, in die der Einrichtungsassistent Geheimnisse schreibt: FA_ENV_FILE oder neben der config.yaml
    env_path = Path(env_path or os.environ.get("FA_ENV_FILE") or config_path.parent / ".env")
    if environ is None:  # Testumgebungen übergeben ein eigenes dict und sollen os.environ nicht verändern
        try:
            from dotenv import load_dotenv
            for p in dict.fromkeys([env_path, BASE_DIR / ".env"]):
                load_dotenv(p, override=False, interpolate=False)  # $ in Passwörtern nicht auflösen (wie systemd)
        except ImportError:
            pass
    config = Config(config_path, environ=environ, base_dir=str(BASE_DIR), env_path=env_path)
    setup_logging(config)
    data_dir = config.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)

    db = Database(data_dir / "fuellstand.db")
    store = TrainingStore(data_dir / "train", db, config)
    engine = ClassifierEngine(config, data_dir / "models")
    notifier = Notifier(config, db, async_send=async_notify, session=http_session)
    monitor = Monitor(config, db, store, engine, notifier)

    app = Flask(__name__, template_folder=str(Path(__file__).parent / "templates"),
                static_folder=str(Path(__file__).parent / "static"))
    app.config.update(FA_CONFIG=config, FA_DB=db, FA_STORE=store, FA_ENGINE=engine, FA_NOTIFIER=notifier,
                      FA_MONITOR=monitor, MAX_CONTENT_LENGTH=60 * 1024 * 1024, JSON_AS_ASCII=False)
    app.json.ensure_ascii = False

    from .web.api import bp as api_bp
    from .web.pages import bp as pages_bp
    from .web.setup import bp as setup_bp
    from .web.setup import setup_redirect

    app.before_request(check_csrf)
    app.before_request(check_request)
    app.before_request(setup_redirect)
    app.register_blueprint(api_bp)
    app.register_blueprint(setup_bp)
    app.register_blueprint(pages_bp)

    db.add_event("info", "system", "Füllstand-Agent gestartet")
    if start_monitor is None:
        start_monitor = os.environ.get("FA_NO_MONITOR") != "1"
    if start_monitor:
        monitor.start()
    return app


def main() -> None:
    app = create_app()
    cfg = app.config["FA_CONFIG"]
    host, port = cfg.get("web", "host", default="0.0.0.0"), int(cfg.get("web", "port", default=8080))
    try:
        from waitress import serve
        logging.getLogger(__name__).info("Weboberfläche: http://%s:%d", host, port)
        serve(app, host=host, port=port, threads=6)
    except ImportError:
        app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    main()
