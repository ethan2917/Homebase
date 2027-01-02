# Contributing to Homebase

Thanks for helping. A few notes to make it easy.

## Layout

- `app/homebase.py`: the server, scheduler, notifications and reports. Start here.
- `app/*.py`: one module per feature (`hub.py` for logging and the screen data, `trends.py`, `money.py`, `truck.py`, `spotify.py`, `ysp.py` and `history.py` for listening stats, `settings.py`, and so on). Each gets the main module as `core`.
- `app/hub.html`: the 1024×600 touch screen. `app/m.html`: the phone page. Both are single files with no build step.
- `app/training.py` reads workout exports. To support another app, add a parser to `PARSERS`. `app/coach.py` works out the next workout, deload hint, goal pace, recovery patterns and records. `app/training.js` draws the Train tab for both screens.
- `app/applehealth.py` takes weight, body fat and food from the iPhone Shortcut and fills the days an export doesn't have.
- `tests/`: checks that run on made-up data, e.g. `python3 tests/test_training.py`. Never add a real export.
- `scripts/`: one-command installers for the optional apps, backups and updates.
- `data/`: created at runtime for settings, logs, tokens and reports. Never commit it.

## Running it without a Pi

Homebase is plain Python 3.12 and only needs InfluxDB to answer. Point `INFLUX_URL` at any Garmin-Grafana InfluxDB, then:

```bash
cd app
REPORT_DIR=/tmp/homebase-data PORT=8095 TZ=America/New_York python homebase.py
```

Then open http://localhost:8095/hub in a browser window sized 1024×600.

## Guidelines

- Keep the touch screen readable from bed: big type, few words, and nothing bright after the evening start.
- Every notification needs a `kind=` and a toggle in Settings → Goals & alerts.
- New settings go in `settings.py` (`defaults()` and `RULES`), get applied in `apply()`, and get a row in the Settings screen.
- Use plain language in the UI and notifications.
- Use the standard library where you can. Extra packages go in `requirements.txt` and must work on a Raspberry Pi (arm64).
