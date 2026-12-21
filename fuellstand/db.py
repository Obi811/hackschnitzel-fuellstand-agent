"""SQLite-Datenbank für Ereignisse, Messwerte und Bild-Metadaten."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    data TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    label TEXT NOT NULL,
    raw_label TEXT NOT NULL,
    confidence REAL NOT NULL,
    score REAL,
    engine TEXT,
    source TEXT,
    image_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings(ts);
CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    path TEXT NOT NULL,
    label TEXT NOT NULL,
    predicted_label TEXT,
    confidence REAL,
    source TEXT,
    verified INTEGER NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_images_label ON images(label);
"""

EVENT_CATEGORIES = {
    "status": "Statuswechsel",
    "error": "Fehler",
    "camera": "Kamera",
    "upload": "Upload",
    "notification": "Benachrichtigung",
    "label": "Label-Korrektur",
    "system": "System",
    "settings": "Einstellungen",
}
EVENT_LEVELS = {"info": "Info", "warning": "Warnung", "error": "Fehler"}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.commit()

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    # ---- Ereignisse -------------------------------------------------------
    def add_event(self, level: str, category: str, message: str, data: Any = None) -> int:
        cur = self._exec(
            "INSERT INTO events(ts, level, category, message, data) VALUES (?,?,?,?,?)",
            (now_iso(), level, category, message, json.dumps(data, ensure_ascii=False) if data is not None else None),
        )
        return cur.lastrowid

    def events(self, level: str | None = None, category: str | None = None, q: str | None = None,
               since: str | None = None, until: str | None = None, limit: int = 200, offset: int = 0) -> list[dict]:
        sql, params = "SELECT * FROM events WHERE 1=1", []
        if level:
            sql += " AND level=?"; params.append(level)
        if category:
            sql += " AND category=?"; params.append(category)
        if q:
            sql += " AND message LIKE ?"; params.append(f"%{q}%")
        if since:
            sql += " AND ts>=?"; params.append(since)
        if until:
            sql += " AND ts<=?"; params.append(until)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params += [int(limit), int(offset)]
        rows = self._query(sql, tuple(params))
        for r in rows:
            r["data"] = json.loads(r["data"]) if r["data"] else None
        return rows

    # ---- Messwerte --------------------------------------------------------
    def add_reading(self, label, raw_label, confidence, score, engine, source, image_id) -> int:
        cur = self._exec(
            "INSERT INTO readings(ts,label,raw_label,confidence,score,engine,source,image_id) VALUES (?,?,?,?,?,?,?,?)",
            (now_iso(), label, raw_label, float(confidence), None if score is None else float(score), engine, source, image_id),
        )
        return cur.lastrowid

    def readings(self, hours: float = 24, limit: int = 5000) -> list[dict]:
        since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
        rows = self._query("SELECT * FROM readings WHERE ts>=? ORDER BY id DESC LIMIT ?", (since, int(limit)))
        return list(reversed(rows))

    def last_reading(self) -> dict | None:
        rows = self._query("SELECT * FROM readings ORDER BY id DESC LIMIT 1")
        return rows[0] if rows else None

    def prune_readings(self, keep_days: int = 90) -> None:
        since = (datetime.now() - timedelta(days=keep_days)).isoformat(timespec="seconds")
        self._exec("DELETE FROM readings WHERE ts<?", (since,))
        self._exec("DELETE FROM events WHERE ts<?", (since,))

    # ---- Bilder -----------------------------------------------------------
    def add_image(self, path, label, predicted_label, confidence, source, verified, size) -> int:
        cur = self._exec(
            "INSERT INTO images(ts,path,label,predicted_label,confidence,source,verified,size) VALUES (?,?,?,?,?,?,?,?)",
            (now_iso(), str(path), label, predicted_label, confidence, source, int(bool(verified)), int(size)),
        )
        return cur.lastrowid

    def get_image(self, image_id: int) -> dict | None:
        rows = self._query("SELECT * FROM images WHERE id=?", (int(image_id),))
        return rows[0] if rows else None

    def images(self, label: str | None = None, verified: bool | None = None, source: str | None = None,
               limit: int = 60, offset: int = 0) -> list[dict]:
        sql, params = "SELECT * FROM images WHERE 1=1", []
        if label:
            sql += " AND label=?"; params.append(label)
        if verified is not None:
            sql += " AND verified=?"; params.append(int(verified))
        if source:
            sql += " AND source=?"; params.append(source)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params += [int(limit), int(offset)]
        return self._query(sql, tuple(params))

    def count_images(self, label: str | None = None, verified: bool | None = None) -> int:
        sql, params = "SELECT COUNT(*) AS n FROM images WHERE 1=1", []
        if label:
            sql += " AND label=?"; params.append(label)
        if verified is not None:
            sql += " AND verified=?"; params.append(int(verified))
        return self._query(sql, tuple(params))[0]["n"]

    def image_stats(self) -> dict:
        rows = self._query("SELECT label, verified, COUNT(*) AS n, COALESCE(SUM(size),0) AS bytes FROM images GROUP BY label, verified")
        return {"rows": rows, "total": sum(r["n"] for r in rows), "bytes": sum(r["bytes"] for r in rows)}

    def update_image(self, image_id: int, **fields) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE images SET {cols} WHERE id=?", tuple(fields.values()) + (int(image_id),))

    def delete_image(self, image_id: int) -> None:
        self._exec("DELETE FROM images WHERE id=?", (int(image_id),))
        self._exec("UPDATE readings SET image_id=NULL WHERE image_id=?", (int(image_id),))

    def oldest_images(self, limit: int, unverified_first: bool = True) -> list[dict]:
        order = "verified ASC, id ASC" if unverified_first else "id ASC"
        return self._query(f"SELECT * FROM images ORDER BY {order} LIMIT ?", (int(limit),))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
