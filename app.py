"""Clever Little Pharmacist: schedule site, runs on the Raspberry Pi.
Specialist enters: medicine name + time + box number (1-3).
When a dose is due, the box LED turns on and the robot can read it from /api/due.
Run:  python3 app.py   ->  http://<pi-ip>:5000
"""
import hmac
import json
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from flask import Flask, jsonify, redirect, request, send_from_directory, session

DATA = Path(__file__).with_name("doses.json")

# EDIT THIS: BCM GPIO pin of the LED for each box. Set to None if the LEDs are not on the Pi.
LED_PINS = {1: 17, 2: 22, 3: 27}

# Login. EDIT THIS: credentials and the key the robot sends in the X-Robot-Key header.
USERNAME = "admin"
PASSWORD = "coo2013"
ROBOT_KEY = "change-me-robot-key"

app = Flask(__name__, static_folder="static")
lock = threading.Lock()

_secret = Path(__file__).with_name(".secret_key")
if not _secret.exists():
    _secret.write_text(secrets.token_hex(32))
app.secret_key = _secret.read_text()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


def _same(a, b):
    return hmac.compare_digest(str(a).encode(), str(b).encode())


@app.before_request
def guard():
    if request.endpoint in ("static", "login_page", "do_login"):
        return None
    if session.get("user"):
        return None
    # The robot may only read due doses and mark one taken, using its key.
    if request.endpoint in ("due", "taken") and _same(request.headers.get("X-Robot-Key", ""), ROBOT_KEY):
        return None
    if request.path.startswith("/api/"):
        return jsonify(error="Login required."), 401
    return redirect("/login")


@app.get("/login")
def login_page():
    if session.get("user"):
        return redirect("/")
    return send_from_directory("static", "login.html")


@app.post("/login")
def do_login():
    src = request.get_json(silent=True) or request.form
    ok = _same(src.get("username", ""), USERNAME) & _same(src.get("password", ""), PASSWORD)
    if not ok:
        time.sleep(1)  # slows down password guessing
        if request.is_json:
            return jsonify(error="Wrong username or password."), 401
        return redirect("/login?error=1", 303)
    session["user"] = USERNAME
    if request.is_json:
        return "", 204
    return redirect("/", 303)


@app.post("/logout")
def logout():
    session.clear()
    return "", 204


# ---------- storage ----------
def load():
    return json.loads(DATA.read_text()) if DATA.exists() else []


def save(doses):
    DATA.write_text(json.dumps(doses, indent=2))


def today():
    return datetime.now().strftime("%Y-%m-%d")


def last_slot(d):
    """Date ("YYYY-MM-DD") of the latest time this dose was scheduled: today if its time has
    passed, otherwise yesterday. None if that is before the dose was added."""
    now = datetime.now()
    day = now.date()
    if now.strftime("%H:%M") < d["time"]:
        day -= timedelta(days=1)
    slot = day.isoformat()
    return None if slot < d.get("created", today()) else slot


def is_due(d):
    """Due = its latest scheduled time has passed and that one was not marked taken.
    Stays due (LED on) until Mark taken, even past midnight."""
    slot = last_slot(d)
    return slot is not None and (d.get("last_taken") or "") < slot


# ---------- LEDs ----------
leds = {}
try:
    from gpiozero import LED
except Exception as e:
    LED = None
    print("LEDs disabled (gpiozero not available):", e)

if LED is not None:
    # Set up each LED on its own, so one bad pin doesn't disable the others.
    for box, pin in LED_PINS.items():
        if pin is None:
            continue
        try:
            leds[box] = LED(pin)
        except Exception as e:
            print(f"LED for box {box} (GPIO {pin}) disabled:", e)


def led_loop():
    while True:
        # Keep the loop alive on errors (e.g. a corrupted doses.json), so LEDs don't freeze.
        try:
            with lock:
                due_boxes = {d["box"] for d in load() if is_due(d)}
            for box, led in leds.items():
                led.on() if box in due_boxes else led.off()
        except Exception as e:
            print("LED loop error:", e)
        time.sleep(2)


threading.Thread(target=led_loop, daemon=True).start()


# ---------- API ----------
def view(d):
    return {**d, "due": is_due(d), "taken_today": d.get("last_taken") == today()}


@app.get("/api/doses")
def list_doses():
    with lock:
        doses = sorted(load(), key=lambda d: d["time"])
    return jsonify([view(d) for d in doses])


@app.post("/api/doses")
def add_dose():
    body = request.get_json(silent=True) or {}
    name = str(body.get("name", "")).strip()[:40]
    t = str(body.get("time", ""))
    try:
        box = int(body.get("box"))
    except (TypeError, ValueError):
        box = 0
    if not name:
        return jsonify(error="Enter a medicine name."), 400
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
        return jsonify(error="Time must look like 08:30."), 400
    if box not in (1, 2, 3):
        return jsonify(error="Box must be 1, 2 or 3."), 400
    dose = {"id": uuid.uuid4().hex[:8], "name": name, "time": t, "box": box, "last_taken": None, "created": today()}
    with lock:
        doses = load()
        doses.append(dose)
        save(doses)
    return jsonify(view(dose)), 201


@app.delete("/api/doses/<dose_id>")
def delete_dose(dose_id):
    with lock:
        doses = [d for d in load() if d["id"] != dose_id]
        save(doses)
    return "", 204


@app.post("/api/doses/<dose_id>/taken")
def taken(dose_id):
    with lock:
        doses = load()
        for d in doses:
            # Record which scheduled day was taken, so a dose missed yesterday and taken
            # after midnight still comes due again tonight.
            if d["id"] == dose_id and last_slot(d):
                d["last_taken"] = last_slot(d)
        save(doses)
    return "", 204


@app.get("/api/due")
def due():
    """The robot polls this. Returns due doses, earliest first. Empty list = nothing to do."""
    with lock:
        out = sorted((d for d in load() if is_due(d)), key=lambda d: d["time"])
    return jsonify([{"id": d["id"], "name": d["name"], "time": d["time"], "box": d["box"]} for d in out])


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
