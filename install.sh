#!/usr/bin/env bash
# Installation des Füllstand-Agents auf Raspberry Pi OS (Bookworm, 64-bit empfohlen)
# Aufruf im Projektordner:  bash install.sh [--tflite] [--no-service]
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="${SUDO_USER:-$(whoami)}"
WITH_TFLITE=0
WITH_SERVICE=1
for a in "$@"; do
  case "$a" in
    --tflite) WITH_TFLITE=1 ;;
    --no-service) WITH_SERVICE=0 ;;
    *) echo "Unbekannte Option: $a"; exit 1 ;;
  esac
done

echo "==> Systempakete installieren (python3-venv, ffmpeg, OpenCV-Abhängigkeiten)"
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip ffmpeg libgl1 libglib2.0-0

echo "==> Virtuelle Umgebung in $DIR/.venv"
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install --upgrade pip wheel
"$DIR/.venv/bin/pip" install -r "$DIR/requirements.txt"
if [ "$WITH_TFLITE" = "1" ]; then
  echo "==> TFLite-Laufzeit installieren"
  "$DIR/.venv/bin/pip" install -r "$DIR/requirements-tflite.txt" || \
    "$DIR/.venv/bin/pip" install tflite-runtime || \
    echo "WARNUNG: Keine TFLite-Laufzeit verfügbar – Regel-Logik bleibt aktiv."
fi

[ -f "$DIR/config.yaml" ] || { cp "$DIR/config.example.yaml" "$DIR/config.yaml"; echo "==> config.yaml angelegt"; }
[ -f "$DIR/.env" ] || { cp "$DIR/.env.example" "$DIR/.env"; echo "==> .env angelegt (Zugangsdaten setzt der Einrichtungsassistent)"; }
chmod 600 "$DIR/.env"
mkdir -p "$DIR/data"
[ -d "$DIR/demo_images/voll" ] || "$DIR/.venv/bin/python" "$DIR/scripts/generate_demo_images.py"
chown -R "$USER_NAME":"$USER_NAME" "$DIR/data" "$DIR/config.yaml" "$DIR/.env" 2>/dev/null || true
# Die Weboberfläche ersetzt config.yaml und .env atomar (neue Datei + Umbenennen) -> Schreibrecht auf den Ordner nötig
chown "$USER_NAME":"$USER_NAME" "$DIR" 2>/dev/null || true

if [ "$WITH_SERVICE" = "1" ]; then
  echo "==> systemd-Dienst einrichten"
  sed -e "s#__DIR__#$DIR#g" -e "s#__USER__#$USER_NAME#g" "$DIR/deploy/fuellstand-agent.service" | \
    sudo tee /etc/systemd/system/fuellstand-agent.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --now fuellstand-agent.service
  sleep 2
  sudo systemctl --no-pager status fuellstand-agent.service | head -n 5 || true
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
PORT="$(grep -A2 '^web:' "$DIR/config.yaml" | awk '/port:/{print $2}')"
echo
echo "Fertig. Weboberfläche: http://${IP:-raspberrypi.local}:${PORT:-8080}"
echo
echo "Erststart: Im Browser (Handy oder PC im selben Netz) öffnen und den Einrichtungsassistenten durchlaufen:"
echo "        http://${IP:-raspberrypi.local}:${PORT:-8080}/einrichtung"
echo "        (Zugangsschutz, Kamera, Bildausschnitt, Prüfintervall, Benachrichtigungen)"
echo "Logs:   journalctl -u fuellstand-agent -f    bzw. $DIR/data/logs/fuellstand.log"
