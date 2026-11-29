# Little Pharmacist

Mobile-robot project for the Purpose Challenge Bootcamp (Smart City, Innovation Lab). A specialist enters medicine **name + time + box number (1-3)** on a website that runs on the Raspberry Pi. When a dose is due, the LED of that box lights and the robot reads it from `/api/due`.

## Tech stack

- **Backend:** Python + Flask
- **Frontend:** HTML, CSS, JavaScript
- **Database:** use Supabase only when needed (the current app stores doses in `doses.json`)

## Current code

The Flask app is at the repo root (`app.py`, `static/index.html`, `static/login.html`, `pharmacist.service`, `README.md`). It runs on the Pi with no internet needed.

LED pins (BCM): box 1 = GPIO 17, box 2 = GPIO 22, box 3 = GPIO 27. Placeholder still to replace in `app.py`: `ROBOT_KEY`. Do not commit real passwords or keys; move credentials to environment variables or an untracked config file.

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
