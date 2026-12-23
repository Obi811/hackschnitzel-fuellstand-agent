"""Sicheres Schreiben der .env-Datei (Geheimnisse aus der Weboberfläche).

- nur Schlüssel im Format FA__ABSCHNITT__SCHLUESSEL
- Werte mit Zeilenumbruch/Nullbyte werden abgelehnt (keine Injection weiterer Variablen)
- atomar: temporäre Datei im selben Ordner (Rechte 600) + os.replace
- vorhandene Zeilen/Kommentare bleiben erhalten, bestehende Schlüssel werden ersetzt

Das Quoting ist kompatibel zu python-dotenv (interpolate=False), systemd ``EnvironmentFile``
und Docker-Compose ``env_file``: einfache Werte bleiben unverändert, sonst doppelte
Anführungszeichen mit escaptem ``\\`` und ``"``.
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

KEY_RE = re.compile(r"^FA__[A-Z0-9_]+$")
LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
PLAIN_RE = re.compile(r"^[A-Za-z0-9_./:@%+,{}\-]*$")


class EnvFileError(ValueError):
    """Ungültiger Schlüssel oder Wert (Meldung enthält nie den Wert selbst)."""


def format_value(value: str) -> str:
    if PLAIN_RE.match(value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def validate(key: str, value: str) -> None:
    if not KEY_RE.match(key):
        raise EnvFileError(f"Ungültiger Variablenname: {key}")
    if any(c in value for c in ("\n", "\r", "\x00")):
        raise EnvFileError(f"Wert für {key} enthält unzulässige Zeichen (Zeilenumbruch)")


def read_env(path: str | os.PathLike) -> dict[str, str]:
    """FA__-Variablen aus der Datei lesen (ohne $-Interpolation, wie systemd)."""
    p = Path(path)
    if not p.is_file():
        return {}
    from dotenv import dotenv_values
    return {k: v for k, v in dotenv_values(p, interpolate=False).items() if k.startswith("FA__") and v is not None}


def active_keys(path: str | os.PathLike) -> set[str]:
    """Namen aller aktiven (nicht auskommentierten) Variablen in der Datei."""
    p = Path(path)
    if not p.exists():
        return set()
    keys = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        m = LINE_RE.match(line)
        if m:
            keys.add(m.group(1))
    return keys


def update_env(path: str | os.PathLike, updates: dict[str, str]) -> None:
    """Variablen setzen/ersetzen. Alle Werte werden vor dem Schreiben geprüft (alles oder nichts)."""
    if not updates:
        return
    for k, v in updates.items():
        validate(k, str(v))
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    out, done = [], set()
    for line in lines:
        m = LINE_RE.match(line)
        if m and m.group(1) in updates:
            key = m.group(1)
            if key in done:
                continue  # doppelte Einträge entfernen – sonst gewinnt je nach Parser ein anderer
            out.append(f"{key}={format_value(str(updates[key]))}")
            done.add(key)
        else:
            out.append(line)
    missing = [k for k in updates if k not in done]
    if missing:
        if not any(line.startswith("# --- Über die Weboberfläche gesetzt") for line in out):
            if out and out[-1].strip():
                out.append("")
            out.append("# --- Über die Weboberfläche gesetzt ---")
        out.extend(f"{k}={format_value(str(updates[k]))}" for k in missing)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".env.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    os.chmod(p, 0o600)
