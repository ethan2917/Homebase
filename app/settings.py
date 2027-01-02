"""Settings you can change on the touch screen.

Stored in reports/settings.json. Anything set there overrides .env's
environment values, which act as the defaults. Changes apply right away,
no restart needed.
"""
import json
import os
import re
import threading

DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
FILE = os.path.join(DATA_DIR, "settings.json")
_lock = threading.Lock()
core = None  # set by homebase.wire_modules()

THEMES = ["midnight", "nord", "daylight", "forest", "paper", "sage", "graphite", "ember", "aurora"]
ALERT_KINDS = ["morning", "rpe", "evening", "water", "steps", "stale", "backup", "weekly", "monthly", "bank", "renewal", "overspend", "system", "truck", "supps", "reading", "workouts"]


def _env_days():
    return sorted({int(x) for x in os.getenv("BRIEF_DAYS", "0,1,2,3,4").split(",") if x.strip()})


def defaults():
    e = os.getenv
    return {
        # General
        "wake_time": e("WAKE_TIME", "06:30"),
        "wake_time_weekend": e("WAKE_TIME_WEEKEND", "07:30"),
        "sleep_goal_h": float(e("SLEEP_GOAL_HOURS", "8")),
        "evening_start": e("EVENING_START", "20:30"),
        "brief_days": _env_days(),
        "brief_quote": e("BRIEF_QUOTE", "on") != "off",
        "weather_lat": float(e("WEATHER_LAT", "40.71")),
        "weather_lon": float(e("WEATHER_LON", "-74.01")),
        "weather_place": e("WEATHER_PLACE", "New York"),
        "temp_unit": "C" if e("TEMP_UNIT", "F").strip().upper().startswith("C") else "F",
        "glass_ml": float(e("WATER_GLASS_ML", "237")),
        "caffeine_mg": float(e("CAFFEINE_MG_PER_SERVING", "95")),
        # Goals
        "goal_strength_min_pct": float(e("GOAL_STRENGTH_MIN_PCT", "75")),
        "goal_strength_pct": float(e("GOAL_STRENGTH_PCT", "80")),
        "goal_strength_week": float(e("GOAL_STRENGTH_WEEK", "5")),
        "goal_steps": int(e("GOAL_STEPS", "10000")),
        "habit_supplements": 7, "habit_meditation": 4, "habit_water": 7, "habit_no_alcohol": 6,
        "habit_steps": 5, "habit_bed": 6, "habit_reading": 5,
        "year_strength": 150, "year_sleep": 200, "year_workouts": 250, "year_books": 12,
        "water_goal_oz": float(e("WATER_GOAL_OZ", "128")),
        # weekly sets per muscle, for the Train tab
        "train_big_min": 10, "train_big_max": 20, "train_small_min": 6, "train_small_max": 12,
        "goal_intensity": int(e("GOAL_INTENSITY_MINUTES_WEEK", "150")),
        # Alerts (phone notifications)
        "alert_morning": True,
        "alert_rpe": True,
        "alert_evening": bool(e("EVENING_PROMPT_TIME", "21:00")),
        "evening_prompt_time": e("EVENING_PROMPT_TIME", "21:00") or "21:00",
        "alert_stale": True,
        "stale_hours": float(e("STALE_HOURS", "12")),
        "alert_backup": True,
        "alert_weekly": True,
        "alert_water": True,
        "alert_monthly": True,
        "alert_bank": True,
        "alert_steps": True,
        "alert_supps": True,
        "alert_reading": True,
        "alert_workouts": True,
        "reading_nudge_before": 45,  # minutes before bedtime
        "reading_pages": 20,         # the nudge suggests this many pages
        "supp_am_after": 60,    # morning reminder: minutes after your alarm
        "supp_pm_before": 60,   # evening reminder: minutes before bedtime
        "alert_system": True,
        "alert_truck": True,
        "alert_renewal": True,
        "alert_overspend": True,
        # Display
        "theme": e("THEME", "midnight"),
        "alerts_via": e("ALERTS_VIA", "both"),
        "sunrise": e("SUNRISE", "on").lower() not in ("0", "off", "false", "no"),
        "wake_music": e("WAKE_MUSIC", "off").lower() in ("1", "on", "true", "yes"),
        "wake_playlist": e("WAKE_PLAYLIST", ""),
        "wake_playlist_name": "",
        "aurora_motion": e("AURORA_MOTION", "gentle"),
        "aurora_tint": e("AURORA_TINT", "on").lower() not in ("0", "off", "false", "no"),
        "pet_kind": e("PET_KIND", "sprout"),
        "home_layout": "bed",          # bed = big clock dresser view, detailed = details as home
        "idle_return_s": int(e("IDLE_RETURN_SECONDS", "90")),
        "night_clock": "dim",          # off, dim, medium
        "evening_screen": True,        # warm wind-down screen after evening_start
        "home_quote": True,
        "flip": False,
    }


_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
RULES = {
    "wake_time": ("time",), "wake_time_weekend": ("time",), "evening_start": ("time",),
    "evening_prompt_time": ("time",),
    "sleep_goal_h": ("num", 5, 11), "glass_ml": ("num", 50, 1500), "caffeine_mg": ("num", 10, 400),
    "weather_lat": ("num", -90, 90), "weather_lon": ("num", -180, 180), "weather_place": ("str", 60),
    "goal_strength_min_pct": ("num", 0, 100), "goal_strength_pct": ("num", 0, 100),
    "goal_strength_week": ("num", 1, 7),
    "goal_steps": ("int", 1000, 50000), "water_goal_oz": ("num", 16, 300),
    "reading_nudge_before": ("int", 10, 180), "reading_pages": ("int", 5, 100),
    "supp_am_after": ("int", 0, 240), "supp_pm_before": ("int", 0, 240),
    "habit_supplements": ("int", 0, 7), "habit_meditation": ("int", 0, 7), "habit_water": ("int", 0, 7),
    "habit_no_alcohol": ("int", 0, 7), "habit_steps": ("int", 0, 7), "habit_bed": ("int", 0, 7), "habit_reading": ("int", 0, 7),
    "year_strength": ("int", 0, 366), "year_sleep": ("int", 0, 366), "year_workouts": ("int", 0, 1000),
    "year_books": ("int", 0, 200),
    "train_big_min": ("int", 1, 30), "train_big_max": ("int", 2, 40),
    "train_small_min": ("int", 1, 30), "train_small_max": ("int", 2, 40),
    "goal_intensity": ("int", 30, 1000), "idle_return_s": ("int", 0, 3600),
    "stale_hours": ("num", 2, 48),
    "theme": ("choice", THEMES), "aurora_motion": ("choice", ["off", "gentle", "lively"]), "temp_unit": ("choice", ["F", "C"]), "pet_kind": ("choice", ["sprout", "bonsai", "cherry", "mushroom", "succulent"]), "home_layout": ("choice", ["bed", "detailed"]),
    "night_clock": ("choice", ["off", "dim", "medium"]),
    "brief_days": ("days",),
    **{f"alert_{k}": ("bool",) for k in ALERT_KINDS},
    "brief_quote": ("bool",), "evening_screen": ("bool",), "home_quote": ("bool",), "flip": ("bool",), "aurora_tint": ("bool",), "alerts_via": ("choice", ("both", "app", "ntfy")), "sunrise": ("bool",), "wake_music": ("bool",),
    "wake_playlist": ("str", 120), "wake_playlist_name": ("str", 80),
}


def _clean(key, val):
    rule = RULES.get(key)
    if not rule:
        raise ValueError(f"unknown setting {key}")
    kind = rule[0]
    if kind == "time":
        val = str(val).strip()
        if len(val) == 4:
            val = "0" + val
        if not _HHMM.match(val):
            raise ValueError(f"{key} must look like 06:30")
        return val
    if kind in ("num", "int"):
        v = float(val)
        v = max(rule[1], min(rule[2], v))
        return int(round(v)) if kind == "int" else round(v, 4)
    if kind == "str":
        return str(val).strip()[: rule[1]]
    if kind == "choice":
        if val not in rule[1]:
            raise ValueError(f"{key} must be one of {', '.join(rule[1])}")
        return val
    if kind == "bool":
        return val if isinstance(val, bool) else str(val).lower() in ("1", "true", "on", "yes")
    if kind == "days":
        days = sorted({int(d) for d in val if 0 <= int(d) <= 6})
        return days
    raise ValueError(key)


def _load_file():
    try:
        with open(FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def get():
    out = defaults()
    for k, v in _load_file().items():
        if k in RULES:
            try:
                out[k] = _clean(k, v)
            except (ValueError, TypeError):
                pass
    if out["goal_strength_min_pct"] > out["goal_strength_pct"]:
        out["goal_strength_min_pct"] = out["goal_strength_pct"]
    return out


def update(changes):
    if not isinstance(changes, dict) or not changes:
        raise ValueError("nothing to change")
    clean = {k: _clean(k, v) for k, v in changes.items()}
    with _lock:
        saved = _load_file()
        saved.update(clean)
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(saved, f, indent=2)
        os.replace(tmp, FILE)
    s = apply()
    return {"ok": True, "settings": s}


def reset(keys=None):
    with _lock:
        saved = _load_file()
        for k in (keys or list(saved)):
            saved.pop(k, None)
        with open(FILE, "w") as f:
            json.dump(saved, f, indent=2)
    return {"ok": True, "settings": apply()}


def alert_on(kind):
    if not kind:
        return True
    try:
        return bool(get().get(f"alert_{kind}", True))
    except Exception:  # noqa: BLE001
        return True


def apply():
    """Push the current settings into the running modules."""
    import garmin_water
    import hub
    import trends
    s = get()
    hub.WAKE_TIME = s["wake_time"]
    hub.WAKE_TIME_WEEKEND = s["wake_time_weekend"]
    hub.EVENING_START = s["evening_start"]
    hub.EVENING_PROMPT = s["evening_prompt_time"] if s["alert_evening"] else ""
    hub.IDLE_RETURN_S = s["idle_return_s"]
    hub.CAFFEINE_MG = s["caffeine_mg"]
    if core is not None:
        core.SLEEP_GOAL_H = s["sleep_goal_h"]
        core.STALE_HOURS = s["stale_hours"]
        core.BRIEF_DAYS = set(s["brief_days"])
        core.BRIEF_QUOTE = s["brief_quote"]
        place_changed = (str(core.WEATHER_LAT) != str(s["weather_lat"])
                         or str(core.WEATHER_LON) != str(s["weather_lon"]))
        core.WEATHER_LAT = str(s["weather_lat"])
        core.WEATHER_LON = str(s["weather_lon"])
        core.WEATHER_PLACE = s["weather_place"]
        if core.TEMP_UNIT != s["temp_unit"]:
            core.TEMP_UNIT = s["temp_unit"]
            place_changed = True
        if place_changed:
            core._weather.update(t=0.0, data=None)
    garmin_water.GLASS_ML = s["glass_ml"]
    garmin_water.GOAL_ML = s["water_goal_oz"] * 29.5735
    trends.GOAL_STRENGTH_PCT = s["goal_strength_pct"]
    trends.GOAL_STRENGTH_WEEK = int(s["goal_strength_week"])
    trends.GOAL_STRENGTH_MIN_PCT = s["goal_strength_min_pct"]
    trends.GOAL_STEPS = s["goal_steps"]
    trends.GOAL_WATER_OZ = s["water_goal_oz"]
    trends.GOAL_INTENSITY_WEEK = s["goal_intensity"]
    import life
    life.HABITS.update(strength=int(s["goal_strength_week"]), supplements=s["habit_supplements"],
                       meditation=s["habit_meditation"], water=s["habit_water"], no_alcohol=s["habit_no_alcohol"],
                       steps=s["habit_steps"], bed=s["habit_bed"], reading=s["habit_reading"])
    life.YEAR_GOALS.update(strength=s["year_strength"], sleep=s["year_sleep"], workouts=s["year_workouts"],
                           books=s["year_books"])
    try:
        hub._cache.clear()
        trends._cache.clear()
    except AttributeError:
        pass
    return s


def geocode(name):
    """City search through Open-Meteo's free geocoder."""
    import urllib.parse
    import urllib.request
    name = (name or "").strip()
    if len(name) < 2:
        return []
    url = ("https://geocoding-api.open-meteo.com/v1/search?count=6&language=en&format=json&name="
           + urllib.parse.quote(name))
    with urllib.request.urlopen(url, timeout=10) as r:
        data = json.loads(r.read().decode())
    out = []
    for g in data.get("results") or []:
        region = ", ".join(x for x in (g.get("admin1"), g.get("country_code")) if x)
        out.append({"name": g.get("name"), "region": region,
                    "lat": round(g["latitude"], 4), "lon": round(g["longitude"], 4)})
    return out
