"""Clever Little Pharmacist: schedule site, runs on the Raspberry Pi.
Specialist enters: medicine name + time + box number (1-2).
When a dose is due, the box LED turns on and the robot can read it from /api/due.
Run:  python3 app.py   ->  http://<pi-ip>:5000
"""
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import Flask, jsonify, redirect, request, send_from_directory, session

# Where doses are saved. PHARM_DATA lets the tests use a throwaway file.
DATA = Path(os.environ.get("PHARM_DATA") or Path(__file__).with_name("doses.json"))

# EDIT THIS: BCM GPIO pin of the LED for each box. Set to None if the LEDs are not on the Pi.
LED_PINS = {1: 17, 2: 22}
BOXES = tuple(LED_PINS)  # the robot has 2 boxes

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
    # Write to a temp file, then swap it in: if the Pi loses power mid-write,
    # doses.json is never left half-written.
    tmp = DATA.with_suffix(".tmp")
    with open(tmp, "w") as f:
        f.write(json.dumps(doses, indent=2))
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(5):
        try:
            os.replace(tmp, DATA)
            return
        except PermissionError:  # Windows only: file briefly open elsewhere
            if attempt == 4:
                raise
            time.sleep(0.05)


# Remove doses saved in a box the robot no longer has (box 3 was removed).
try:
    _all = load()
    _kept = [d for d in _all if d.get("box") in BOXES]
    if len(_kept) != len(_all):
        save(_kept)
        print(f"Removed {len(_all) - len(_kept)} dose(s) from boxes other than {BOXES}")
except Exception as e:
    print("Could not check doses.json for old boxes:", e)


def today():
    return datetime.now().strftime("%Y-%m-%d")


def repeat_of(d):
    """The dose's repeat rule. Doses saved before repeats existed are daily from the day added."""
    return d.get("repeat") or {"type": "daily"}


def start_of(d):
    return date.fromisoformat(d.get("start") or d.get("created") or today())


def occurs_on(d, day):
    """True if the dose is scheduled on this date.
    Repeat types: daily | days (every N days) | weeks (every N weeks on chosen weekdays,
    0 = Monday ... 6 = Sunday) | once (only on the start date)."""
    start = start_of(d)
    if day < start:
        return False
    r = repeat_of(d)
    kind, every = r["type"], max(1, int(r.get("every", 1)))
    if kind == "daily":
        return True
    if kind == "once":
        return day == start
    if kind == "days":
        return (day - start).days % every == 0
    if kind == "weeks":
        days = r.get("days", [])
        if day.weekday() not in days:
            return False
        # Count weeks from the week of the FIRST scheduled day on/after start, so
        # "every 2 weeks on Monday" starting on a Sunday begins the very next day.
        first = start
        while first.weekday() not in days:
            first += timedelta(days=1)
        week0 = first - timedelta(days=first.weekday())  # Monday of that week
        return ((day - week0).days // 7) % every == 0
    return False


def last_slot(d):
    """Date ("YYYY-MM-DD") of the latest scheduled time of this dose that has already come
    (today counts once its time has passed). None if it has never come yet."""
    now = datetime.now()
    day = now.date()
    if now.strftime("%H:%M") < d["time"]:
        day -= timedelta(days=1)
    start = start_of(d)
    r = repeat_of(d)
    if r["type"] == "once":
        return start.isoformat() if start <= day else None
    # Longest gap between two scheduled days is under a year, so look back at most 400 days.
    for _ in range(400):
        if day < start:
            return None
        if occurs_on(d, day):
            return day.isoformat()
        day -= timedelta(days=1)
    return None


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


def parse_repeat(r):
    """Check a repeat rule from the form. Returns (rule, error message)."""
    r = r or {"type": "daily"}
    if not isinstance(r, dict):
        return None, "Bad repeat rule."
    kind = r.get("type")
    if kind in ("daily", "once"):
        return {"type": kind}, None
    try:
        every = int(r.get("every", 1))
    except (TypeError, ValueError):
        every = 0
    if kind == "days":
        if not 1 <= every <= 365:
            return None, "Every N days: N must be 1 to 365."
        return {"type": "days", "every": every}, None
    if kind == "weeks":
        if not 1 <= every <= 52:
            return None, "Every N weeks: N must be 1 to 52."
        try:
            days = sorted({int(x) for x in r.get("days", [])})
        except (TypeError, ValueError):
            days = []
        if not days or not all(0 <= x <= 6 for x in days):
            return None, "Pick at least one weekday."
        return {"type": "weeks", "every": every, "days": days}, None
    return None, "Repeat must be daily, days, weeks or once."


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
    if box not in BOXES:
        return jsonify(error="Box must be 1 or 2."), 400
    repeat, err = parse_repeat(body.get("repeat"))
    if err:
        return jsonify(error=err), 400
    start = str(body.get("start") or today())
    try:
        date.fromisoformat(start)
    except ValueError:
        return jsonify(error="Start date must look like 2026-12-31."), 400
    dose = {"id": uuid.uuid4().hex[:8], "name": name, "time": t, "box": box, "last_taken": None,
            "created": today(), "start": start, "repeat": repeat}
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
        d = next((x for x in doses if x["id"] == dose_id), None)
        if d is None:
            return jsonify(error="No such dose."), 404
        # Record which scheduled day was taken, so a dose missed yesterday and taken
        # after midnight still comes due again tonight.
        slot = last_slot(d)
        if slot:
            d["last_taken"] = slot
            save(doses)
    return "", 204


@app.get("/api/due")
def due():
    """The robot polls this. Returns due doses, earliest first. Empty list = nothing to do."""
    with lock:
        out = sorted((d for d in load() if is_due(d)), key=lambda d: d["time"])
    return jsonify([{"id": d["id"], "name": d["name"], "time": d["time"], "box": d["box"]} for d in out])


@app.get("/api/calendar")
def calendar():
    """Scheduled doses per day for the dashboard calendar. ?month=YYYY-MM (default: this month).
    Returns {"YYYY-MM-DD": [{id, name, time, box, taken}], ...} for days that have doses."""
    try:
        first = date.fromisoformat((request.args.get("month") or today()[:7]) + "-01")
    except ValueError:
        return jsonify(error="month must look like 2026-12."), 400
    nxt = (first + timedelta(days=32)).replace(day=1)
    with lock:
        doses = sorted(load(), key=lambda d: d["time"])
    # The day each dose is due on (if it is due), worked out once per dose, not once per day.
    due_on = {d["id"]: last_slot(d) for d in doses if is_due(d)}
    out = {}
    day = first
    while day < nxt:
        for d in doses:
            if occurs_on(d, day):
                out.setdefault(day.isoformat(), []).append({
                    "id": d["id"], "name": d["name"], "time": d["time"], "box": d["box"],
                    "taken": d.get("last_taken") == day.isoformat(),
                    "due": due_on.get(d["id"]) == day.isoformat()})
        day += timedelta(days=1)
    return jsonify(out)


@app.get("/")
def index():
    return redirect("/dashboard")


@app.get("/dashboard")
def dashboard():
    return send_from_directory("static", "dashboard.html")


@app.get("/medicines")
def medicines():
    return send_from_directory("static", "medicines.html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
