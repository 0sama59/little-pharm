# Little Pharmacist

Mobile-robot project for the Purpose Challenge Bootcamp (Smart City, Innovation Lab). A specialist enters medicine **name + time + box number (1-2)** on a website that runs on the Raspberry Pi. When a dose is due, the LED of that box lights and the robot reads it from `/api/due`.

## Tech stack

- **Backend:** Python + Flask
- **Frontend:** HTML, CSS, JavaScript
- **Database:** use Supabase only when needed. Doses stay in `doses.json` on the Pi (works offline). The medicines list is local in `static/medicines.json` (category, name, used_for), Osama's chosen list. The Supabase project `little-pharm` (`dclgeukzfvoiavnvpzsq`, openFDA import) is no longer used by the site; kept, not deleted.

## Current code

The Flask app is at the repo root (`app.py`, `static/dashboard.html` (home: due now, Mark taken, calendar, schedule form), `static/medicines.html` + `static/medicines.json`, `static/alerts.html` (Telegram missed-dose alerts; token in untracked `settings.json`), `static/login.html`, `static/app.css` + `static/app.js` (look and helpers shared by every page), `setup-pi.sh` + `pharmacist.service` (run once on the Pi: starts on boot, names the Pi `habba`, site at http://habba.local on port 80 as well as 5000), `requirements.txt` (Flask, gpiozero; venv with --system-site-packages on the Pi), `README.md`). It runs on the Pi with no internet needed.

LED pins (BCM): box 1 (green) = GPIO 17, box 2 (blue) = GPIO 22 (2 boxes; doses in any other box are removed when the app starts). Active buzzer on GPIO 21 beeps 10 s when a dose becomes due (`BUZZER_PIN`, `BUZZ_SECONDS`). Placeholder still to replace in `app.py`: `ROBOT_KEY`. Do not commit real passwords or keys; move credentials to environment variables or an untracked config file.

## Git workflow

- `main`: deployment branch. **No direct pushes to `main`.**
- `dev`: where features are built and integrated.
- Every feature gets its own branch (e.g. `feature/<short-name>`), cut from `dev`.
- Open a PR from the feature branch **against `dev`**. All features land on `dev`.
- Releases happen **only from `dev` to `main`** (PR from `dev` into `main`).
- Use **semantic versioning** (`MAJOR.MINOR.PATCH`, e.g. `v1.2.0`). Tag each release on `main`:
  - MAJOR: breaking changes (e.g. API or data format changes the robot depends on)
  - MINOR: new backwards-compatible features
  - PATCH: backwards-compatible bug fixes

## Working with Osama

- Keep answers concise and direct. Ask when unsure instead of assuming.
- Prefer free or low-cost tools.
- Say clearly what was tested and what was not (no real Pi, LEDs, or robot tested yet).
- Run `python -m unittest discover -s tests` before merging; add a test for every bug fixed.
