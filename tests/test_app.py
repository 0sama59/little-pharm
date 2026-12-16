"""Tests for the Little Pharmacist app. Run from the repo root:
    python3 -m unittest discover -s tests -v
Uses a throwaway doses file and a fake clock; never touches doses.json or the GPIO pins."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.modules["gpiozero"] = None  # no LEDs during tests

TMP = Path(tempfile.mkdtemp())
os.environ["PHARM_DATA"] = str(TMP / "doses.json")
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
        for p in ("/dashboard", "/medicines", "/static/medicines.json", "/static/medicines-db.js"):
            self.assertEqual(self.c.get(p).status_code, 200, p)
        self.assertEqual(self.c.get("/").headers["Location"], "/dashboard")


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
