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
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import Flask, jsonify, redirect, request, send_from_directory, session

# Where doses are saved. PHARM_DATA lets the tests use a throwaway file.
DATA = Path(os.environ.get("PHARM_DATA") or Path(__file__).with_name("doses.json"))
# Caregiver alert settings (Telegram bot token etc.). Not in git: it holds a secret.
SETTINGS = Path(os.environ.get("PHARM_SETTINGS") or Path(__file__).with_name("settings.json"))

# EDIT THIS: BCM GPIO pin of the LED for each box. Set to None if the LEDs are not on the Pi.
LED_PINS = {1: 17, 2: 22}
BOXES = tuple(LED_PINS)  # the robot has 2 boxes

# Active buzzer (one tone) that beeps when a dose becomes due. None = no buzzer.
BUZZER_PIN = 21
BUZZ_SECONDS = 10
BUZZ_PATTERN = [(0.15, 0.1), (0.15, 0.1), (0.15, 0.5)]  # (on, off) seconds: beep-beep-beep, pause

# Login. EDIT THIS: credentials and the key the robot sends in the X-Robot-Key header.
USERNAME = "admin"
PASSWORD = "coo2013"
ROBOT_KEY = "change-me-robot-key"

app = Flask(__name__, static_folder="static")
lock = threading.Lock()


def load_secret(path):
    """The key that signs logins, made on the first start. A power cut during that start can leave
    the file empty or full of zero bytes; nobody could log in then, so make a new key instead."""
    key = path.read_bytes().decode("ascii", "ignore").strip("\0 \r\n") if path.exists() else ""
    if len(key) < 32:
        key = secrets.token_hex(32)
        with open(path, "w") as f:
            f.write(key)
            f.flush()
            os.fsync(f.fileno())
    return key


app.secret_key = load_secret(Path(__file__).with_name(".secret_key"))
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


def write_json(path, obj):
    # Write to a temp file, then swap it in: if the Pi loses power mid-write,
    # the file is never left half-written.
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w") as f:
        f.write(json.dumps(obj, indent=2))
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows only: file briefly open elsewhere
            if attempt == 4:
                raise
            time.sleep(0.05)


def save(doses):
    write_json(DATA, doses)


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


def due_since(d):
    """Date and time the dose became due (its latest scheduled time), or None."""
    slot = last_slot(d)
    return datetime.fromisoformat(f"{slot}T{d['time']}") if slot else None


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

# ---------- buzzer ----------
buzzer = None
if LED is not None and BUZZER_PIN is not None:
    try:
        from gpiozero import Buzzer
        buzzer = Buzzer(BUZZER_PIN)
    except Exception as e:
        print(f"Buzzer (GPIO {BUZZER_PIN}) disabled:", e)

_buzz_stop = threading.Event()
_buzz_lock = threading.Lock()
_buzzing = False
BUZZ_RECENT = timedelta(minutes=5)  # only beep for doses that became due in the last 5 minutes


def _buzz(seconds):
    global _buzzing
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end and not _buzz_stop.is_set():
            for on, off in BUZZ_PATTERN:
                if _buzz_stop.is_set() or time.monotonic() >= end:
                    break
                buzzer.on()
                _buzz_stop.wait(on)
                buzzer.off()
                _buzz_stop.wait(off)
    except Exception as e:
        print("Buzzer error:", e)
    finally:
        try:
            buzzer.off()
        except Exception:
            pass
        with _buzz_lock:
            _buzzing = False


def start_buzz(seconds=BUZZ_SECONDS):
    """Beep for `seconds` in the background. Returns False if there is no buzzer."""
    global _buzzing
    if buzzer is None:
        return False
    with _buzz_lock:
        if _buzzing:
            return True  # already beeping
        _buzzing = True
    _buzz_stop.clear()
    threading.Thread(target=_buzz, args=(seconds,), daemon=True).start()
    return True


def stop_buzz():
    _buzz_stop.set()


def check_buzz(due_doses):
    """Beep once for each dose that just became due. Remembers which day was beeped for,
    so each dose beeps once per scheduled time (a restart doesn't beep for old doses).
    Must be called with `lock` held. Returns the doses that are newly due."""
    now = datetime.now()
    new = [d for d in due_doses if d.get("buzzed") != last_slot(d)]
    if not new:
        return []
    doses = load()
    for d in doses:
        if any(n["id"] == d["id"] for n in new):
            d["buzzed"] = last_slot(d)
    save(doses)
    recent = [d for d in new if now - due_since(d) <= BUZZ_RECENT]
    if recent:
        start_buzz()
    return recent


def led_loop():
    while True:
        # Keep the loop alive on errors (e.g. a corrupted doses.json), so LEDs don't freeze.
        try:
            with lock:
                due = [d for d in load() if is_due(d)]
                check_buzz(due)
            due_boxes = {d["box"] for d in due}
            for box, led in leds.items():
                led.on() if box in due_boxes else led.off()
        except Exception as e:
            print("LED loop error:", e)
        time.sleep(2)


if not os.environ.get("PHARM_NO_LED_LOOP"):  # the tests call check_buzz() themselves
    threading.Thread(target=led_loop, daemon=True).start()


# ---------- caregiver alerts (Telegram) ----------
# If a due dose is not marked taken within N minutes, send one Telegram message per missed
# dose to the caregiver. Needs internet on the Pi; everything else keeps working without it.
DEFAULT_SETTINGS = {"enabled": False, "token": "", "chat_id": "", "minutes": 30}
settings_lock = threading.Lock()


def load_settings():
    try:
        s = json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {}
    except Exception as e:
        print("settings.json unreadable, alerts off:", e)
        s = {}
    return {**DEFAULT_SETTINGS, **s}


def telegram(token, method, payload=None):
    """Call the Telegram Bot API. Returns its "result"; raises RuntimeError with a readable reason."""
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            body = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read())
        except Exception:
            body = {"description": f"HTTP {e.code}"}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f"No internet or Telegram unreachable ({e})") from None
    if not body.get("ok"):
        raise RuntimeError(body.get("description") or "Telegram refused the request")
    return body.get("result")


def send_telegram(token, chat_id, text):
    telegram(token, "sendMessage", {"chat_id": chat_id, "text": text})


def missed_message(d, slot):
    when = d["time"] if slot == today() else f"{d['time']} on {date.fromisoformat(slot).strftime('%a %d %b')}"
    return (f"⚠️ Little Pharmacist: missed dose\n"
            f"{d['name']} (box {d['box']}) was due at {when} and has not been marked taken.")


def check_missed():
    """Send an alert for each dose that has been due for too long. Returns the ids alerted."""
    s = load_settings()
    if not (s["enabled"] and s["token"] and s["chat_id"]):
        return []
    limit = timedelta(minutes=int(s["minutes"]))
    now = datetime.now()
    with lock:
        late = [(d, last_slot(d)) for d in load()
                if is_due(d) and d.get("alerted") != last_slot(d) and now - due_since(d) >= limit]
    sent = {}
    for d, slot in late:  # send outside the lock: the network can be slow
        try:
            send_telegram(s["token"], s["chat_id"], missed_message(d, slot))
            sent[d["id"]] = slot
        except Exception as e:
            print(f"Alert for {d['name']} not sent, will retry:", e)
    if sent:
        with lock:  # remember which day was alerted, so each missed dose is sent only once
            doses = load()
            for d in doses:
                if d["id"] in sent:
                    d["alerted"] = sent[d["id"]]
            save(doses)
    return list(sent)


def alert_loop():
    while True:
        time.sleep(30)
        try:
            check_missed()
        except Exception as e:
            print("Alert loop error:", e)


if not os.environ.get("PHARM_NO_ALERT_LOOP"):  # the tests call check_missed() themselves
    threading.Thread(target=alert_loop, daemon=True).start()


# ---------- API ----------
def view(d):
    due_now = is_due(d)
    return {**d, "due": due_now, "taken_today": d.get("last_taken") == today(),
            "due_on": last_slot(d) if due_now else None,  # the day it was missed, if not today
            "caregiver_alerted": due_now and d.get("alerted") == last_slot(d)}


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
    stop_buzz()  # taken: stop beeping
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


TOKEN_RE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{30,}")
CHAT_RE = re.compile(r"-?\d{3,}|@[A-Za-z0-9_]{5,}")


def public_settings(s):
    """Settings as the browser sees them: the bot token is never sent back, only its last 4."""
    return {"enabled": s["enabled"], "chat_id": s["chat_id"], "minutes": s["minutes"],
            "token_set": bool(s["token"]), "token_hint": s["token"][-4:] if s["token"] else ""}


@app.get("/api/settings")
def get_settings():
    with settings_lock:
        return jsonify(public_settings(load_settings()))


@app.post("/api/settings")
def set_settings():
    body = request.get_json(silent=True) or {}
    with settings_lock:
        s = load_settings()
        token = str(body.get("token") or "").strip()
        if token:  # blank = keep the saved token
            if not TOKEN_RE.fullmatch(token):
                return jsonify(error="That doesn't look like a bot token (e.g. 123456789:AAE...)."), 400
            s["token"] = token
        if "chat_id" in body:
            chat = str(body.get("chat_id") or "").strip()
            if chat and not CHAT_RE.fullmatch(chat):
                return jsonify(error="Chat ID must be a number like 123456789 (use Find my chat ID)."), 400
            s["chat_id"] = chat
        if "minutes" in body:
            try:
                minutes = int(body.get("minutes"))
            except (TypeError, ValueError):
                minutes = 0
            if not 1 <= minutes <= 1440:
                return jsonify(error="Minutes must be 1 to 1440."), 400
            s["minutes"] = minutes
        if "enabled" in body:
            s["enabled"] = bool(body.get("enabled"))
        if s["enabled"] and not (s["token"] and s["chat_id"]):
            return jsonify(error="Add the bot token and chat ID before turning alerts on."), 400
        write_json(SETTINGS, s)
        return jsonify(public_settings(s))


def _token_for(body):
    return str(body.get("token") or "").strip() or load_settings()["token"]


@app.post("/api/settings/find-chat")
def find_chat():
    """Chats that recently messaged the bot, so the caregiver can pick theirs."""
    token = _token_for(request.get_json(silent=True) or {})
    if not token:
        return jsonify(error="Enter the bot token first."), 400
    try:
        updates = telegram(token, "getUpdates", {"limit": 100})
    except RuntimeError as e:
        return jsonify(error=str(e)), 502
    chats = {}
    for u in updates or []:
        msg = u.get("message") or u.get("my_chat_member") or u.get("channel_post") or {}
        c = msg.get("chat") or {}
        if "id" in c:
            name = c.get("title") or " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or c.get("username") or ""
            chats[str(c["id"])] = name
    if not chats:
        return jsonify(error="No messages yet. Open your bot in Telegram, press Start (or send hi), then try again."), 404
    return jsonify([{"id": k, "name": v} for k, v in chats.items()])


@app.post("/api/settings/test")
def test_alert():
    body = request.get_json(silent=True) or {}
    token = _token_for(body)
    chat = str(body.get("chat_id") or "").strip() or load_settings()["chat_id"]
    if not (token and chat):
        return jsonify(error="Enter the bot token and chat ID first."), 400
    try:
        send_telegram(token, chat, "✅ Little Pharmacist: test message. Missed-dose alerts will arrive here.")
    except RuntimeError as e:
        return jsonify(error=str(e)), 502
    return "", 204


@app.post("/api/buzzer/test")
def test_buzzer():
    if not start_buzz(3):
        return jsonify(error=f"No buzzer found on GPIO {BUZZER_PIN} (only works on the Pi)."), 503
    return "", 204


@app.get("/")
def index():
    return redirect("/dashboard")


@app.get("/alerts")
def alerts_page():
    return send_from_directory("static", "alerts.html")


@app.get("/dashboard")
def dashboard():
    return send_from_directory("static", "dashboard.html")


@app.get("/medicines")
def medicines():
    return send_from_directory("static", "medicines.html")


def serve(port):
    app.run(host="0.0.0.0", port=port, threaded=True)


if __name__ == "__main__":
    # pharmacist.service sets this to 80, so the address needs no ":5000". If that port
    # can't be used, only this extra thread ends: port 5000 keeps working.
    if os.environ.get("PHARM_EXTRA_PORT"):
        threading.Thread(target=serve, args=(int(os.environ["PHARM_EXTRA_PORT"]),), daemon=True).start()
    serve(5000)
