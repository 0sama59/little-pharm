#!/bin/bash
# One-time setup on the Raspberry Pi. From the app's folder, with the app stopped:
#     bash setup-pi.sh          -> http://habba.local
#     bash setup-pi.sh myname   -> http://myname.local
# 1. starts the app by itself when the Pi turns on   2. names the Pi, so phones can find it by name
# Safe to run again. Doses and alert settings are not touched.
set -euo pipefail

NAME="${1:-habba}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
stop() { echo "STOPPED: $*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || stop "run it without sudo: bash setup-pi.sh"
[[ "$NAME" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || stop "the name may only have small letters, numbers and dashes, like habba"
command -v raspi-config >/dev/null || stop "this only works on Raspberry Pi OS (raspi-config not found)"

# Find a Python that has Flask and gpiozero: the active venv, a venv in or next to the folder, or the Pi's own.
PYTHON=""
for p in "${VIRTUAL_ENV:-/none}/bin/python" "$DIR"/*/bin/python "$DIR"/.*/bin/python "$DIR"/../*/bin/python /usr/bin/python3; do
  if [ -x "$p" ] && "$p" -c "import flask, gpiozero" 2>/dev/null; then PYTHON="$p"; break; fi
done
[ -n "$PYTHON" ] || stop "no Python with Flask and gpiozero found. Do the Setup steps in README.md first."

sudo systemctl stop pharmacist 2>/dev/null || true
port_busy() { [ -n "$(ss -ltnH "sport = :$1")" ]; }
! port_busy 5000 || stop "the app is already running. Press Ctrl+C where it runs, then run this again."
! port_busy 80 || echo "NOTE: another program uses port 80, so you will need http://$NAME.local:5000"

fill() { printf '%s' "$1" | sed 's/%/%%/g; s/[\\&|]/\\&/g'; }   # safe inside sed and systemd
sed "s|@USER@|$(fill "$(id -un)")|; s|@DIR@|$(fill "$DIR")|g; s|@PYTHON@|$(fill "$PYTHON")|" "$DIR/pharmacist.service" |
  sudo tee /etc/systemd/system/pharmacist.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable pharmacist
sudo systemctl start pharmacist

echo "Starting the app with $PYTHON ..."
ok=""
for _ in $(seq 20); do
  if "$PYTHON" -c "import urllib.request as u; u.urlopen('http://localhost:5000/login', timeout=2)" 2>/dev/null; then ok=1; break; fi
  sleep 1
done
[ -n "$ok" ] || stop "the app did not start. See why with: journalctl -u pharmacist -n 30"

sudo raspi-config nonint do_hostname "$NAME"
systemctl is-enabled --quiet avahi-daemon 2>/dev/null ||
  echo "NOTE: avahi-daemon is off, so the name will not work. Fix: sudo apt install -y avahi-daemon"

echo
echo "Done. Now restart the Pi:   sudo reboot"
echo "After that, open            http://$NAME.local"
