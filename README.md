# Little Pharmacist: runs on the Raspberry Pi

Pages (tabs at the top right):
- Boxes (/): doses per box, Mark taken.
- Dashboard (/dashboard): month calendar, colored days = medicine scheduled (dot color = box).
  Schedule a medicine with a repeat: every day, every N weeks on chosen weekdays, every N days, or once.
- Medicines (/medicines): search medicines and what they are used for. Data is in Supabase
  (table `medicines`, imported from openFDA drug labels). Needs internet on the device viewing the page.

Everything except the Medicines tab works with no internet.

## Setup
    sudo apt update
    sudo apt install -y python3-flask python3-gpiozero

## Run
    cd pharmacist-site
    python3 app.py
Open http://localhost:5000 on the Pi, or http://<pi-ip>:5000 from a phone/laptop on the same Wi-Fi.
Find the IP: hostname -I
Login: admin / coo2013  (USERNAME and PASSWORD at the top of app.py)

## Auto-start on boot
See the comments inside pharmacist.service.

## Data
Medicines are saved in doses.json next to app.py (on the Pi's SD card). Delete the file to reset.

## LEDs
LED_PINS at the top of app.py = BCM GPIO pin per box: box 1 = GPIO 17, box 2 = GPIO 22, box 3 = GPIO 27.

## Robot code on the same Pi
GET  http://localhost:5000/api/due               -> due doses, earliest first
POST http://localhost:5000/api/doses/<id>/taken  -> mark delivered
Both need header  X-Robot-Key: <ROBOT_KEY from app.py>  (change it).

## Timezone
sudo raspi-config -> Localisation Options -> Timezone (the Pi clock decides when a dose is due).
