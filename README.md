# Little Pharmacist: runs on the Raspberry Pi

Pages (tabs at the top right):
- Dashboard (/dashboard, the home page): "Due now" list with Mark taken (turns the box LED off),
  month calendar, colored days = medicine scheduled (dot color = box), click a day for its list.
  Schedule a medicine with a repeat: every day, every N weeks on chosen weekdays, every N days, or once.
- Medicines (/medicines): medicines by category and what they are used for. The list is in
  static/medicines.json on the Pi: edit that file to add or change medicines.
- Alerts (/alerts): caregiver gets a Telegram message if a dose is not marked taken within
  N minutes (default 30). One message per missed dose. Setup steps are on the page.
  "Remember on this device" also keeps the token + chat ID in that browser, so a new or
  reset Pi is filled in for you ("Forget on this device" removes them).

Everything works with no internet, except the Telegram alerts (they retry every 30 s until sent).

## Setup (pick one)
A) Virtual environment (recommended, uses requirements.txt):
    cd pharmacist-site
    python3 -m venv --system-site-packages .venv
    . .venv/bin/activate
    pip install -r requirements.txt
`--system-site-packages` lets the LEDs use the Pi's own GPIO library. The .venv folder is not in git.

B) System packages, no venv:
    sudo apt update
    sudo apt install -y python3-flask python3-gpiozero

## Run
    cd pharmacist-site
    . .venv/bin/activate      # only if you used A
    python3 app.py
Open http://localhost:5000 on the Pi, or http://<pi-ip>:5000 from a phone/laptop on the same Wi-Fi.
Find the IP: hostname -I
Login: admin / coo2013  (USERNAME and PASSWORD at the top of app.py)

## Start by itself, at http://habba.local
Once, on the Pi, with the app stopped (Ctrl+C):
    bash setup-pi.sh
    sudo reboot
Then open http://habba.local on any phone or laptop on the same Wi-Fi. Type the http:// part.
The app now starts when the Pi turns on. Another name: bash setup-pi.sh myname -> http://myname.local
- http://<pi-ip>:5000 still works. Use it if the Wi-Fi blocks .local names (some school and guest networks do).
- The Pi is renamed too: ssh pi@habba.local
- After git pull:   sudo systemctl restart pharmacist
- Stop / start:     sudo systemctl stop pharmacist   /   sudo systemctl start pharmacist
  (don't run python3 app.py while it is on: both would want port 5000 and the lights)
- What it prints:   journalctl -u pharmacist -f
- Undo:             sudo systemctl disable --now pharmacist

## Data
Medicines are saved in doses.json next to app.py (on the Pi's SD card). Delete the file to reset.
Alert settings (incl. the Telegram bot token) are in settings.json next to app.py. It is not in git: keep it that way.

## LEDs
LED_PINS at the top of app.py = BCM GPIO pin per box: box 1 (green) = GPIO 17, box 2 (blue) = GPIO 22 (2 boxes; doses in any other box are removed when the app starts).

## Buzzer
Active buzzer on GPIO 21 (physical pin 40; - leg to GND, e.g. pin 39). When a dose becomes due
it beeps (beep-beep-beep, pause) for 10 s; Mark taken stops it early. Each dose beeps once per
scheduled time; doses that were due more than 5 min ago (e.g. after a restart) don't beep.
Test it: Alerts tab -> Test buzzer. Settings at the top of app.py: BUZZER_PIN, BUZZ_SECONDS, BUZZ_PATTERN.

## Robot code on the same Pi
GET  http://localhost:5000/api/due               -> due doses, earliest first
POST http://localhost:5000/api/doses/<id>/taken  -> mark delivered (204 = done, 404 = no such dose)
Both need header  X-Robot-Key: <ROBOT_KEY from app.py>  (change it).

## Timezone
sudo raspi-config -> Localisation Options -> Timezone (the Pi clock decides when a dose is due).

## Tests
    python3 -m unittest discover -s tests -v
Uses a throwaway data file and a fake clock (never touches doses.json or the LEDs). Run before every release.
