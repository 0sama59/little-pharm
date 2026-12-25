"""Tests for the Little Pharmacist app. Run from the repo root:
    python3 -m unittest discover -s tests -v
Uses a throwaway doses file and a fake clock; never touches doses.json or the GPIO pins."""
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.modules["gpiozero"] = None  # no LEDs during tests

TMP = Path(tempfile.mkdtemp())
os.environ["PHARM_DATA"] = str(TMP / "doses.json")
os.environ["PHARM_SETTINGS"] = str(TMP / "settings.json")
os.environ["PHARM_NO_ALERT_LOOP"] = "1"  # tests call check_missed() themselves
os.environ["PHARM_NO_LED_LOOP"] = "1"    # tests call check_buzz() themselves
# A box-3 dose saved by an older version: must be removed when the app starts.
(TMP / "doses.json").write_text(json.dumps([
    {"id": "old1", "name": "Keep", "time": "08:00", "box": 1, "last_taken": None, "created": "2026-12-01"},
    {"id": "old3", "name": "Gone", "time": "08:00", "box": 3, "last_taken": None, "created": "2026-12-01"},
]))

import app  # noqa: E402  (must come after the setup above)

AFTER_STARTUP = json.loads((TMP / "doses.json").read_text())

NOW = [datetime(2026, 12, 13, 12, 0)]  # Sunday


class FakeDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW[0]


app.datetime = FakeDatetime


def at(y, m, d, h=12, mi=0):
    NOW[0] = datetime(y, m, d, h, mi)


def dose(**kw):
    d = {"id": "x", "name": "Test", "time": "08:00", "box": 1, "last_taken": None}
    d.update(kw)
    return d


class Startup(unittest.TestCase):
    def test_box3_doses_removed(self):
        ids = [d["id"] for d in AFTER_STARTUP]
        self.assertIn("old1", ids)
        self.assertNotIn("old3", ids)


class Repeats(unittest.TestCase):
    def test_every_2_weeks_on_friday(self):
        d = dose(start="2026-12-04", repeat={"type": "weeks", "every": 2, "days": [4]})
        on = [k for k in range(1, 32) if app.occurs_on(d, date(2026, 12, k))]
        self.assertEqual(on, [4, 18])

    def test_every_2_weeks_starts_next_day_when_added_on_sunday(self):
        # Bug fixed: used to skip the first Monday (Dec 14) and start on Dec 21.
        d = dose(start="2026-12-13", repeat={"type": "weeks", "every": 2, "days": [0]})
        on = [k for k in range(1, 32) if app.occurs_on(d, date(2026, 12, k))]
        self.assertEqual(on, [14, 28])

    def test_every_week_on_monday(self):
        d = dose(start="2026-12-01", repeat={"type": "weeks", "every": 1, "days": [0]})
        on = [k for k in range(1, 32) if app.occurs_on(d, date(2026, 12, k))]
        self.assertEqual(on, [7, 14, 21, 28])

    def test_every_3_days(self):
        d = dose(start="2026-12-01", repeat={"type": "days", "every": 3})
        on = [k for k in range(1, 11) if app.occurs_on(d, date(2026, 12, k))]
        self.assertEqual(on, [1, 4, 7, 10])

    def test_once(self):
        d = dose(start="2026-12-20", repeat={"type": "once"})
        on = [k for k in range(1, 32) if app.occurs_on(d, date(2026, 12, k))]
        self.assertEqual(on, [20])

    def test_old_dose_without_repeat_is_daily_from_created(self):
        d = dose(created="2026-12-10")
        self.assertFalse(app.occurs_on(d, date(2026, 12, 9)))
        self.assertTrue(app.occurs_on(d, date(2026, 12, 10)))
        self.assertTrue(app.occurs_on(d, date(2026, 12, 11)))


class Due(unittest.TestCase):
    def test_due_only_after_its_time(self):
        d = dose(time="20:00", start="2026-12-13")
        at(2026, 12, 13, 19, 59)
        self.assertFalse(app.is_due(d))
        at(2026, 12, 13, 20, 0)
        self.assertTrue(app.is_due(d))

    def test_stays_due_past_midnight_until_taken(self):
        d = dose(time="23:00", start="2026-12-13")
        at(2026, 12, 14, 3, 0)
        self.assertTrue(app.is_due(d))
        d["last_taken"] = app.last_slot(d)
        self.assertEqual(d["last_taken"], "2026-12-13")
        self.assertFalse(app.is_due(d))
        at(2026, 12, 14, 23, 0)
        self.assertTrue(app.is_due(d))  # due again the next night

    def test_once_taken_never_due_again(self):
        d = dose(start="2026-12-13", repeat={"type": "once"})
        at(2026, 12, 13, 9)
        self.assertTrue(app.is_due(d))
        d["last_taken"] = "2026-12-13"
        at(2026, 12, 30, 9)
        self.assertFalse(app.is_due(d))


class Api(unittest.TestCase):
    def setUp(self):
        with app.lock:  # the LED loop reads the file in the background
            app.save([])
        at(2026, 12, 13, 12, 0)
        self.c = app.app.test_client()
        self.c.post("/login", data={"username": app.USERNAME, "password": app.PASSWORD})

    def add(self, **kw):
        body = {"name": "Aspirin", "time": "08:00", "box": 1}
        body.update(kw)
        return self.c.post("/api/doses", json=body)

    def test_login_required(self):
        anon = app.app.test_client()
        self.assertEqual(anon.get("/api/doses").status_code, 401)
        self.assertEqual(anon.get("/dashboard").status_code, 302)

    def test_wrong_password(self):
        r = app.app.test_client().post("/login", data={"username": "admin", "password": "nope"})
        self.assertIn("error=1", r.headers["Location"])

    def test_add_validation(self):
        self.assertEqual(self.add().status_code, 201)
        self.assertEqual(self.add(box=2).status_code, 201)
        self.assertEqual(self.add(box=3).status_code, 400)
        self.assertEqual(self.add(name="  ").status_code, 400)
        self.assertEqual(self.add(time="25:00").status_code, 400)
        self.assertEqual(self.add(start="soon").status_code, 400)
        self.assertEqual(self.add(repeat={"type": "weeks", "every": 2, "days": []}).status_code, 400)
        self.assertEqual(self.add(repeat={"type": "days", "every": 0}).status_code, 400)

    def test_mark_taken_clears_due(self):
        dose_id = self.add().get_json()["id"]
        self.assertEqual([d["id"] for d in self.c.get("/api/due").get_json()], [dose_id])
        self.assertEqual(self.c.post(f"/api/doses/{dose_id}/taken").status_code, 204)
        self.assertEqual(self.c.get("/api/due").get_json(), [])

    def test_taken_unknown_id_is_404(self):
        self.assertEqual(self.c.post("/api/doses/nope/taken").status_code, 404)

    def test_delete(self):
        dose_id = self.add().get_json()["id"]
        self.assertEqual(self.c.delete(f"/api/doses/{dose_id}").status_code, 204)
        self.assertEqual(self.c.get("/api/doses").get_json(), [])

    def test_robot_key(self):
        dose_id = self.add().get_json()["id"]
        robot = app.app.test_client()
        key = {"X-Robot-Key": app.ROBOT_KEY}
        self.assertEqual(robot.get("/api/due").status_code, 401)
        due = robot.get("/api/due", headers=key).get_json()
        self.assertEqual(due, [{"id": dose_id, "name": "Aspirin", "time": "08:00", "box": 1}])
        self.assertEqual(robot.get("/api/doses", headers=key).status_code, 401)  # robot can't list/add
        self.assertEqual(robot.post(f"/api/doses/{dose_id}/taken", headers=key).status_code, 204)

    def test_calendar(self):
        self.add(start="2026-12-04", repeat={"type": "weeks", "every": 2, "days": [4]})
        cal = self.c.get("/api/calendar?month=2026-12").get_json()
        self.assertEqual(sorted(cal), ["2026-12-04", "2026-12-18"])
        self.assertTrue(cal["2026-12-04"][0]["due"])  # missed on the 4th, still due
        self.assertFalse(cal["2026-12-18"][0]["due"])
        self.assertEqual(self.c.get("/api/calendar?month=bad").status_code, 400)

    def test_save_leaves_no_temp_file(self):
        self.add()
        self.assertFalse(app.DATA.with_suffix(".tmp").exists())
        self.assertEqual(len(json.loads(app.DATA.read_text())), 1)

    def test_pages(self):
        for p in ("/dashboard", "/medicines", "/alerts", "/static/medicines.json", "/static/medicines-db.js"):
            with self.c.get(p) as r:
                self.assertEqual(r.status_code, 200, p)
        self.assertEqual(self.c.get("/").headers["Location"], "/dashboard")

    def test_files_used_by_pages_exist(self):
        """Every /static file a page asks for is there, also before logging in (the login page needs it)."""
        for page in (ROOT / "static").glob("*.html"):
            files = re.findall(r'(?:src|href)="(/static/[^"]+)"', page.read_text(encoding="utf-8"))
            self.assertIn("/static/app.css", files, page.name)
            for f in files:
                with app.app.test_client().get(f) as r:
                    self.assertEqual(r.status_code, 200, f"{page.name}: {f}")

    def test_due_dose_says_which_day_it_is_from(self):
        self.add(time="23:00")
        self.assertIsNone(self.c.get("/api/doses").get_json()[0]["due_on"])
        at(2026, 12, 14, 3, 0)  # the next night: still due, from the day before
        self.assertEqual(self.c.get("/api/doses").get_json()[0]["due_on"], "2026-12-13")


TOKEN = "123456789:AAEabcdefghijklmnopqrstuvwxyz0123456"


class Alerts(unittest.TestCase):
    """Caregiver alerts. Telegram is replaced by a fake that records messages."""

    def setUp(self):
        self.sent, self.fail = [], False

        def fake_telegram(token, method, payload=None):
            if self.fail:
                raise RuntimeError("No internet or Telegram unreachable (test)")
            if method == "sendMessage":
                self.sent.append(payload)
                return {}
            if method == "getUpdates":
                return [{"message": {"chat": {"id": 555123, "first_name": "Mona"}}},
                        {"message": {"chat": {"id": 555123, "first_name": "Mona"}}}]
            raise AssertionError(method)

        self._real = app.telegram
        app.telegram = fake_telegram
        with app.lock:
            app.save([])
        if app.SETTINGS.exists():
            app.SETTINGS.unlink()
        self.c = app.app.test_client()
        self.c.post("/login", data={"username": app.USERNAME, "password": app.PASSWORD})
        at(2026, 12, 13, 9, 0)

    def tearDown(self):
        app.telegram = self._real

    def turn_on(self, minutes=30):
        r = self.c.post("/api/settings", json={"token": TOKEN, "chat_id": "555123", "minutes": minutes, "enabled": True})
        self.assertEqual(r.status_code, 200, r.get_json())

    def add_dose(self, t="08:00"):
        return self.c.post("/api/doses", json={"name": "Metformin", "time": t, "box": 2}).get_json()["id"]

    def test_off_by_default_sends_nothing(self):
        self.add_dose()
        at(2026, 12, 13, 10, 0)
        self.assertEqual(app.check_missed(), [])
        self.assertEqual(self.sent, [])

    def test_alert_after_limit_and_only_once(self):
        self.turn_on(30)
        dose_id = self.add_dose("08:00")
        at(2026, 12, 13, 8, 29)
        self.assertEqual(app.check_missed(), [])          # due 29 min: not yet
        at(2026, 12, 13, 8, 30)
        self.assertEqual(app.check_missed(), [dose_id])   # 30 min: alert
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["chat_id"], "555123")
        self.assertIn("Metformin (box 2) was due at 08:00", self.sent[0]["text"])
        at(2026, 12, 13, 11, 0)
        self.assertEqual(app.check_missed(), [])          # never twice for the same dose
        self.assertTrue(self.c.get("/api/doses").get_json()[0]["caregiver_alerted"])

    def test_taken_in_time_means_no_alert(self):
        self.turn_on(30)
        dose_id = self.add_dose("08:00")
        at(2026, 12, 13, 8, 10)
        self.c.post(f"/api/doses/{dose_id}/taken")
        at(2026, 12, 13, 12, 0)
        self.assertEqual(app.check_missed(), [])

    def test_alerts_again_next_day(self):
        self.turn_on(30)
        dose_id = self.add_dose("08:00")
        at(2026, 12, 13, 9, 0)
        app.check_missed()
        self.c.post(f"/api/doses/{dose_id}/taken")
        at(2026, 12, 14, 9, 0)                            # missed again the next day
        self.assertEqual(app.check_missed(), [dose_id])
        self.assertEqual(len(self.sent), 2)

    def test_missed_yesterday_message_names_the_day(self):
        self.turn_on(30)
        self.add_dose("22:00")
        at(2026, 12, 14, 7, 0)                            # dose from Sun 13 Dec night, still not taken
        app.check_missed()
        self.assertIn("22:00 on Sun 13 Dec", self.sent[0]["text"])

    def test_no_internet_retries_later(self):
        self.turn_on(30)
        dose_id = self.add_dose("08:00")
        self.fail = True
        self.assertEqual(app.check_missed(), [])          # failed: not marked as alerted
        self.fail = False
        self.assertEqual(app.check_missed(), [dose_id])   # sent on the next try

    def test_settings_never_return_the_token(self):
        self.turn_on()
        s = self.c.get("/api/settings").get_json()
        self.assertNotIn(TOKEN, json.dumps(s))
        self.assertEqual(s["token_hint"], TOKEN[-4:])
        self.assertTrue(s["enabled"])

    def test_settings_validation(self):
        bad = lambda body: self.c.post("/api/settings", json=body).status_code
        self.assertEqual(bad({"token": "nope"}), 400)
        self.assertEqual(bad({"enabled": True}), 400)                       # no token/chat yet
        self.assertEqual(bad({"token": TOKEN, "chat_id": "hello"}), 400)
        self.assertEqual(bad({"token": TOKEN, "chat_id": "555123", "minutes": 0}), 400)
        self.turn_on()
        r = self.c.post("/api/settings", json={"token": "", "minutes": 45})  # blank token keeps the saved one
        self.assertEqual(r.status_code, 200)
        self.assertEqual(app.load_settings()["token"], TOKEN)
        self.assertEqual(app.load_settings()["minutes"], 45)

    def test_settings_need_login(self):
        anon = app.app.test_client()
        self.assertEqual(anon.get("/api/settings").status_code, 401)
        self.assertEqual(anon.get("/api/settings", headers={"X-Robot-Key": app.ROBOT_KEY}).status_code, 401)
        self.assertEqual(anon.get("/alerts").status_code, 302)

    def test_find_chat_and_test_message(self):
        r = self.c.post("/api/settings/find-chat", json={"token": TOKEN})
        self.assertEqual(r.get_json(), [{"id": "555123", "name": "Mona"}])
        self.assertEqual(self.c.post("/api/settings/test", json={"token": TOKEN, "chat_id": "555123"}).status_code, 204)
        self.assertEqual(len(self.sent), 1)
        self.fail = True
        r = self.c.post("/api/settings/test", json={"token": TOKEN, "chat_id": "555123"})
        self.assertEqual(r.status_code, 502)
        self.assertIn("No internet", r.get_json()["error"])

    def test_real_telegram_call_errors_are_readable(self):
        import io
        import urllib.error
        real_urlopen = app.urllib.request.urlopen
        try:
            def no_internet(*a, **k):
                raise urllib.error.URLError("Name or service not known")
            app.urllib.request.urlopen = no_internet
            with self.assertRaisesRegex(RuntimeError, "No internet"):
                self._real(TOKEN, "sendMessage", {})

            def bad_token(*a, **k):
                raise urllib.error.HTTPError("u", 401, "Unauthorized", {},
                                             io.BytesIO(b'{"ok":false,"description":"Unauthorized"}'))
            app.urllib.request.urlopen = bad_token
            with self.assertRaisesRegex(RuntimeError, "Unauthorized"):
                self._real(TOKEN, "sendMessage", {})
        finally:
            app.urllib.request.urlopen = real_urlopen

    def test_settings_file_is_not_committed(self):
        ignored = (ROOT / ".gitignore").read_text().split()
        self.assertIn("settings.json", ignored)


class FakeBuzzer:
    def __init__(self):
        self.ons = 0
        self.state = False

    def on(self):
        self.ons += 1
        self.state = True

    def off(self):
        self.state = False


class BuzzerTests(unittest.TestCase):
    def setUp(self):
        self._real = app.buzzer
        app.buzzer = FakeBuzzer()
        self._pattern = app.BUZZ_PATTERN
        app.BUZZ_PATTERN = [(0.01, 0.01)]  # fast beeps for the tests
        app.stop_buzz()
        self._wait_idle()
        with app.lock:
            app.save([])
        self.c = app.app.test_client()
        self.c.post("/login", data={"username": app.USERNAME, "password": app.PASSWORD})
        at(2026, 12, 13, 8, 0)

    def tearDown(self):
        app.stop_buzz()
        self._wait_idle()
        app.buzzer = self._real
        app.BUZZ_PATTERN = self._pattern

    def _wait_idle(self, limit=3):
        end = time.monotonic() + limit
        while app._buzzing and time.monotonic() < end:
            time.sleep(0.01)

    def due(self):
        with app.lock:
            return [d for d in app.load() if app.is_due(d)]

    def check(self):
        with app.lock:  # same as the LED loop: read due doses and check them under one lock
            return app.check_buzz([d for d in app.load() if app.is_due(d)])

    def test_beeps_once_when_due_then_stops(self):
        self.c.post("/api/doses", json={"name": "A", "time": "08:00", "box": 1})
        self.assertEqual(len(self.check()), 1)
        self.assertTrue(app._buzzing)
        self.assertEqual(self.check(), [])            # same dose: no second beep
        app.stop_buzz()
        self._wait_idle()
        self.assertFalse(app._buzzing)
        self.assertGreater(app.buzzer.ons, 0)
        self.assertFalse(app.buzzer.state)            # left off

    def test_beeps_for_about_the_set_time(self):
        t = time.monotonic()
        app.start_buzz(0.3)
        self._wait_idle()
        self.assertGreaterEqual(time.monotonic() - t, 0.25)
        self.assertFalse(app.buzzer.state)

    def test_mark_taken_stops_beeping(self):
        dose_id = self.c.post("/api/doses", json={"name": "A", "time": "08:00", "box": 1}).get_json()["id"]
        app.start_buzz(5)
        self.c.post(f"/api/doses/{dose_id}/taken")
        self._wait_idle(1)
        self.assertFalse(app._buzzing)

    def test_not_due_yet_no_beep(self):
        self.c.post("/api/doses", json={"name": "A", "time": "09:00", "box": 1})
        self.assertEqual(self.check(), [])
        self.assertEqual(app.buzzer.ons, 0)

    def test_old_due_dose_after_restart_does_not_beep(self):
        self.c.post("/api/doses", json={"name": "A", "time": "06:00", "box": 1})  # due 2 h ago
        self.assertEqual(self.check(), [])
        self.assertEqual(app.buzzer.ons, 0)
        self.assertEqual(self.check(), [])            # and remembered, not re-checked as new

    def test_beeps_again_next_day(self):
        dose_id = self.c.post("/api/doses", json={"name": "A", "time": "08:00", "box": 1}).get_json()["id"]
        self.check(); app.stop_buzz(); self._wait_idle()
        self.c.post(f"/api/doses/{dose_id}/taken")
        at(2026, 12, 14, 8, 1)
        self.assertEqual(len(self.check()), 1)

    def test_test_button(self):
        self.assertEqual(self.c.post("/api/buzzer/test").status_code, 204)
        app.buzzer = None
        r = self.c.post("/api/buzzer/test")
        self.assertEqual(r.status_code, 503)
        self.assertIn("GPIO 21", r.get_json()["error"])
        self.assertEqual(app.app.test_client().post("/api/buzzer/test").status_code, 401)

    def test_no_buzzer_still_works(self):
        app.buzzer = None
        self.c.post("/api/doses", json={"name": "A", "time": "08:00", "box": 1})
        self.assertEqual(len(self.check()), 1)        # marked, no crash
        self.assertFalse(app.start_buzz())


class Requirements(unittest.TestCase):
    def test_every_outside_package_is_in_requirements(self):
        import re as _re
        reqs = {_re.split(r"[<>=!~\[; ]", line.strip())[0].lower()
                for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")}
        src = (ROOT / "app.py").read_text(encoding="utf-8")
        top = set(_re.findall(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", src, _re.M))
        outside = top - set(sys.stdlib_module_names)
        self.assertEqual(outside, {"flask", "gpiozero"}, "app.py imports changed: update requirements.txt")
        self.assertLessEqual(outside, reqs)


class LoginKey(unittest.TestCase):
    """.secret_key left damaged by a power cut during the first start must not block logins."""

    def test_damaged_key_file_is_replaced(self):
        f = TMP / "key_test"
        for damaged in (None, b"", b"\0" * 64, b"\n", b"abc", b"\xff" * 64):
            f.unlink(missing_ok=True)
            if damaged is not None:
                f.write_bytes(damaged)
            key = app.load_secret(f)
            self.assertRegex(key, r"^[0-9a-f]{64}$", damaged)
            self.assertEqual(app.load_secret(f), key)  # saved: people stay logged in after a restart

    def test_good_key_is_kept(self):
        f = TMP / "key_test"
        f.write_text("ab" * 32)
        self.assertEqual(app.load_secret(f), "ab" * 32)
        self.assertEqual(f.read_text(), "ab" * 32)


class PiSetup(unittest.TestCase):
    """http://habba.local: the app also answers on a second port (80 on the Pi)."""

    def test_extra_port_answers_and_a_busy_port_is_harmless(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        threading.Thread(target=app.serve, args=(port,), daemon=True).start()
        url = f"http://127.0.0.1:{port}/login"
        for _ in range(50):
            try:
                with urllib.request.urlopen(url, timeout=2) as r:
                    self.assertEqual(r.status, 200)
                break
            except OSError:
                time.sleep(0.1)
        else:
            self.fail("the extra port never answered")
        if os.name != "nt":  # Windows lets two programs share a port
            second = threading.Thread(target=app.serve, args=(port,), daemon=True)
            second.start()
            second.join(5)
            self.assertFalse(second.is_alive())
        with urllib.request.urlopen(url, timeout=2) as r:
            self.assertEqual(r.status, 200)

    def test_setup_script_fills_in_the_whole_service_file(self):
        service = (ROOT / "pharmacist.service").read_text(encoding="utf-8")
        script = (ROOT / "setup-pi.sh").read_text(encoding="utf-8")
        blanks = set(re.findall(r"@[A-Z]+@", service))
        self.assertEqual(blanks, {"@USER@", "@DIR@", "@PYTHON@"})
        for b in blanks:
            self.assertIn(f"s|{b}|", script)


class MedicinesList(unittest.TestCase):
    def test_medicines_json(self):
        meds = json.loads((ROOT / "static" / "medicines.json").read_text(encoding="utf-8"))
        self.assertEqual(len(meds), 54)
        names = [m["name"] for m in meds]
        self.assertEqual(len(names), len(set(names)), "duplicate medicine names")
        for m in meds:
            self.assertTrue(m["name"] and m["category"] and m["used_for"], m)
            self.assertLessEqual(len(m["name"]), 40, "name longer than the form allows")


if __name__ == "__main__":
    unittest.main()
