"""
Touch screen + phone logging backend for Homebase.

Logging (habits, mood/energy, feeling off, workout ratings), caffeine model,
insights, bedtime, display mode (Sleep Focus / alarm), service status and the
data the touch app (/hub) and phone page (/m) need.
"""
import datetime as dt
import json
import math
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from functools import partial

core = None  # the running homebase module, set by homebase.main()

DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
LOG_FILE = os.path.join(DATA_DIR, "logs.json")
WAKE_TIME = os.getenv("WAKE_TIME", "06:30")                  # weekday alarm
WAKE_TIME_WEEKEND = os.getenv("WAKE_TIME_WEEKEND", "07:30")
EVENING_START = os.getenv("EVENING_START", "20:30")
EVENING_PROMPT = os.getenv("EVENING_PROMPT_TIME", "21:00")   # "" to turn off
IDLE_RETURN_S = int(os.getenv("IDLE_RETURN_SECONDS", "90"))  # back to the home screen after this
CAFFEINE_MG = float(os.getenv("CAFFEINE_MG_PER_SERVING", "95"))
CAFFEINE_HALF_LIFE_H = float(os.getenv("CAFFEINE_HALF_LIFE_HOURS", "5"))
CAFFEINE_BED_LIMIT = float(os.getenv("CAFFEINE_BEDTIME_LIMIT_MG", "50"))
CAFFEINE_LATE_HOUR = int(os.getenv("CAFFEINE_LATE_HOUR", "14"))
PUBLIC_URL = os.getenv("REPORT_URL", "").rstrip("/")
STATUS_URLS = os.getenv(
    "STATUS_URLS",
    # apps on the System screen: Name=URL, comma-separated (container names work on the Garmin network)
    "InfluxDB=http://influxdb:8086/ping,Grafana=http://grafana:3000/api/health")

ITEMS = {
    "caffeine": "Caffeine", "alcohol": "Alcohol", "late_meal": "Late meal",
    "supplements": "Supplements", "meditation": "Meditation",
}
OFF_TAGS = {"sick": "Sick", "sore": "Sore", "headache": "Headache", "injured": "Injured",
            "travel": "Traveling"}

_lock = threading.RLock()
_cache = {}


def cached(key, seconds, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < seconds:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def drop_cache(*keys):
    for k in keys + (("forecast",) if "hub" in keys else ()):
        _cache.pop(k, None)
    if "hub" in keys:  # logs changed: this week and year views depend on them too
        try:
            import trends
            trends._cache.pop("life_week", None)
            trends._cache.pop("life_year", None)
        except Exception:  # noqa: BLE001
            pass


def now():
    return dt.datetime.now(core.TZ)


def log_day(t=None):
    """Taps before 4 AM count toward the previous day."""
    t = t or now()
    return (t - dt.timedelta(hours=4)).date()


def hm(t):
    return t.strftime("%-I:%M %p")


def parse_hhmm(s):
    h, m = s.split(":")
    return int(h), int(m)


# --------------------------------------------------------------------------
# Log storage (logs.json is the source of truth; InfluxDB gets daily totals)
# --------------------------------------------------------------------------
def load_logs():
    try:
        with open(LOG_FILE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d.setdefault("days", {})
    d.setdefault("rpe", {})
    d.setdefault("rpe_prompted", [])
    d.setdefault("meta", {})
    return d


def save_logs(d):
    os.makedirs(DATA_DIR, exist_ok=True)
    days = sorted(d["days"])
    for k in days[:-400]:
        del d["days"][k]
    d["rpe_prompted"] = d["rpe_prompted"][-300:]
    tmp = LOG_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, LOG_FILE)


def day_entry(d, day):
    e = d["days"].setdefault(day.isoformat(), {})
    e.setdefault("items", {})
    e.setdefault("off", [])
    return e


# Caffeine drinks offered on the screen and phone. Coffee follows the
# "Caffeine per serving" setting; the rest are typical label amounts.
CAFFEINE_DRINKS = [
    ("coffee", "Coffee", None),
    ("espresso", "Espresso shot", 65),
    ("tea", "Tea", 47),
    ("energy_small", "Energy drink, 8 oz", 80),
    ("energy", "Energy drink, 16 oz", 160),
    ("preworkout", "Pre-workout", 200),
]


def caffeine_drinks():
    return [{"id": k, "name": n, "mg": int(round(CAFFEINE_MG if mg is None else mg))} for k, n, mg in CAFFEINE_DRINKS]


def _caf_mgs(e):
    """mg per caffeine serving, lined up with the timestamps (old entries = default serving)."""
    times = e["items"].get("caffeine", [])
    mgs = list(e.get("caffeine_mg", []))[: len(times)]
    return mgs + [CAFFEINE_MG] * (len(times) - len(mgs))


def _caf_names(e):
    """Drink name per serving, lined up with the timestamps."""
    mgs = _caf_mgs(e)
    names = list(e.get("caffeine_drink", []))[: len(mgs)]
    return names + [_drink_label(m) for m in mgs[len(names):]]


def write_day_to_influx(day, e):
    ts = int(dt.datetime.combine(day, dt.time(), core.TZ).timestamp())
    lines = []
    for item in ITEMS:
        times = e["items"].get(item, [])
        last = ""
        if times:
            t = dt.datetime.fromisoformat(times[-1])
            last = f",last_hour={t.hour + t.minute / 60:.2f}"
        lines.append(f"PiHealthLog,item={item} count={len(times)}i{last} {ts}")
    late = sum(dt.datetime.fromisoformat(t).hour >= CAFFEINE_LATE_HOUR
               for t in e["items"].get("caffeine", []))
    lines.append(f"PiHealthLog,item=caffeine_late count={late}i {ts}")
    lines.append(f"PiHealthLog,item=caffeine_mg value={int(round(sum(_caf_mgs(e))))}i {ts}")
    for scale in ("mood", "energy"):
        if scale_val(e, scale) is not None:
            lines.append(f"PiHealthLog,item={scale} value={scale_val(e, scale)}i {ts}")
    for tag in OFF_TAGS:
        lines.append(f"PiHealthLog,item=off_{tag} value={1 if tag in e['off'] else 0}i {ts}")
    try:
        core.influx_write(lines)
    except Exception as ex:  # noqa: BLE001
        core.log(f"log write to InfluxDB failed: {ex}")


def entry_summary(e):
    return {
        "counts": {k: len(e["items"].get(k, [])) for k in ITEMS},
        "caffeine_mg_today": int(round(sum(_caf_mgs(e)))),
        "last": {k: hm(dt.datetime.fromisoformat(v[-1])) for k, v in e["items"].items() if v},
        "mood": scale_val(e, "mood"), "energy": scale_val(e, "energy"), "off": list(e["off"]),
    }


def add_item(item, undo=False, mg=None, drink=None):
    if item not in ITEMS:
        raise ValueError(f"unknown item '{item}'")
    if item == "caffeine" and not undo:
        drinks = {x["id"]: x for x in caffeine_drinks()}
        if mg in (None, ""):
            mg = drinks.get(drink or "coffee", drinks["coffee"])["mg"]
        mg = float(mg)
        if not 1 <= mg <= 600:
            raise ValueError("caffeine must be between 1 and 600 mg")
        label = drinks[drink]["name"] if drink in drinks else (
            "Coffee" if drink in (None, "") else "Caffeine" if drink == "custom" else str(drink)[:30])
    with _lock:
        d = load_logs()
        day = log_day()
        e = day_entry(d, day)
        times = e["items"].setdefault(item, [])
        if item == "caffeine":
            e["caffeine_drink"] = _caf_names(e)
            e["caffeine_mg"] = _caf_mgs(e)
        if undo:
            if times:
                times.pop()
                if item == "caffeine":
                    e["caffeine_mg"].pop()
                    e["caffeine_drink"].pop()
            msg = f"{ITEMS[item]} removed · {len(times)} today"
            if item == "caffeine":
                msg = f"Removed · {int(round(sum(e['caffeine_mg'])))} mg today"
        else:
            times.append(now().isoformat(timespec="seconds"))
            extra = ""
            if item == "caffeine" and now().hour >= CAFFEINE_LATE_HOUR:
                extra = f" · after {CAFFEINE_LATE_HOUR % 12 or 12} PM"
            msg = f"{ITEMS[item]} logged · {len(times)} today{extra}"
            if item == "caffeine":
                e["caffeine_mg"].append(mg)
                e["caffeine_drink"].append(label if label != "Caffeine" else "Custom")
                msg = f"{label} · {int(round(mg))} mg logged · {int(round(sum(e['caffeine_mg'])))} mg today{extra}"
        save_logs(d)
    write_day_to_influx(day, e)
    drop_cache("hub")
    return {"ok": True, "toast": msg, "logs": entry_summary(e)}


def _drink_label(mg):
    for x in caffeine_drinks():
        if abs(x["mg"] - mg) < 0.5:
            return x["name"]
    return "Custom"


def today_entries():
    """Everything logged today, oldest first, for the edit list."""
    with _lock:
        d = load_logs()
    e = d["days"].get(log_day().isoformat(), {"items": {}})
    e.setdefault("items", {})
    mgs, names = _caf_mgs(e), _caf_names(e)
    out = []
    for item in ITEMS:
        for i, t in enumerate(e["items"].get(item, [])):
            ts = dt.datetime.fromisoformat(t)
            row = {"item": item, "index": i, "name": ITEMS[item], "iso": t, "time": hm(ts)}
            if item == "caffeine":
                row["mg"] = int(round(mgs[i]))
                row["name"] = names[i]
            out.append(row)
    out.sort(key=lambda r: r["iso"])
    return out


def edit_entry(item, index, mg=None, shift_min=None, delete=False):
    """Change or remove one of today's entries. shift_min moves its time."""
    if item not in ITEMS:
        raise ValueError(f"unknown item '{item}'")
    index = int(index)
    with _lock:
        d = load_logs()
        day = log_day()
        e = day_entry(d, day)
        times = e["items"].setdefault(item, [])
        if not 0 <= index < len(times):
            raise ValueError("that entry no longer exists; refresh and try again")
        mgs = _caf_mgs(e) if item == "caffeine" else [None] * len(times)
        names = _caf_names(e) if item == "caffeine" else [None] * len(times)
        if delete:
            times.pop(index)
            mgs.pop(index)
            names.pop(index)
            msg = f"{ITEMS[item]} entry deleted"
        else:
            msg = "Updated"
            if mg not in (None, ""):
                if item != "caffeine":
                    raise ValueError("only caffeine has an amount")
                v = float(mg)
                if not 1 <= v <= 600:
                    raise ValueError("caffeine must be between 1 and 600 mg")
                mgs[index] = v
            if shift_min:
                t = dt.datetime.fromisoformat(times[index]) + dt.timedelta(minutes=int(shift_min))
                start = dt.datetime.combine(day, dt.time(4), core.TZ)
                if t < start:
                    raise ValueError("entries before 4 AM belong to the day before")
                if t > now():
                    raise ValueError("can't move an entry into the future")
                times[index] = t.isoformat(timespec="seconds")
            # keep times in order, with each amount staying beside its time
            rows = sorted(zip(times, mgs, names), key=lambda p: p[0])
            times[:] = [p[0] for p in rows]
            mgs = [p[1] for p in rows]
            names = [p[2] for p in rows]
        if item == "caffeine":
            e["caffeine_mg"] = mgs
            e["caffeine_drink"] = names
            msg += f" · {int(round(sum(mgs)))} mg today"
        save_logs(d)
    write_day_to_influx(day, e)
    drop_cache("hub")
    return {"ok": True, "toast": msg, "logs": entry_summary(e), "entries": today_entries()}


def scale_val(e, scale):
    """Mood/energy as 0-100. Check-ins from before the sliders were 1-5 (3 -> 50)."""
    v = e.get(scale)
    if v is None:
        return None
    if e.get("scale_v") != 2 and 1 <= v <= 5:
        return (int(v) - 1) * 25
    return int(v)


MOOD_WORDS = [(15, "Rough"), (35, "Meh"), (60, "Okay"), (80, "Pretty good"), (101, "Great")]
ENERGY_WORDS = [(15, "Drained"), (35, "Low"), (60, "Okay"), (80, "Good"), (101, "Great")]


def scale_word(scale, v):
    for top, w in (MOOD_WORDS if scale == "mood" else ENERGY_WORDS):
        if v < top:
            return w
    return "Great"


def set_scale(scale, value):
    value = int(round(float(value)))
    if scale not in ("mood", "energy") or not 0 <= value <= 100:
        raise ValueError("scale must be mood or energy, value 0-100")
    with _lock:
        d = load_logs()
        day = log_day()
        e = day_entry(d, day)
        if e.get("scale_v") != 2:  # convert the other scale too, so one day never mixes 1-5 and 0-100
            for k in ("mood", "energy"):
                if k != scale and e.get(k) is not None:
                    e[k] = scale_val(e, k)
            e["scale_v"] = 2
        e[scale] = value
        save_logs(d)
    write_day_to_influx(day, e)
    drop_cache("hub")
    return {"ok": True, "toast": f"{scale.title()}: {scale_word(scale, value).lower()} ({value}) saved",
            "logs": entry_summary(e)}


def toggle_off(tag, on=None):
    if tag not in OFF_TAGS:
        raise ValueError(f"unknown tag '{tag}'")
    with _lock:
        d = load_logs()
        day = log_day()
        e = day_entry(d, day)
        active = tag in e["off"]
        want = (not active) if on is None else bool(on)
        if want and not active:
            e["off"].append(tag)
        if not want and active:
            e["off"].remove(tag)
        save_logs(d)
    write_day_to_influx(day, e)
    drop_cache("hub", "insights")
    word = "marked" if want else "cleared"
    return {"ok": True, "toast": f"{OFF_TAGS[tag]} {word} for today", "logs": entry_summary(e)}


def today_logs():
    with _lock:
        d = load_logs()
        return entry_summary(day_entry(d, log_day()))


# --------------------------------------------------------------------------
# Bedtime + caffeine
# --------------------------------------------------------------------------
def wake_hhmm(day):
    """Alarm time for a date: from the Hatch Restore when it's synced and has one that day, else Settings."""
    try:
        import hatch
        t = hatch.wake_for(day)
        if t:
            return t
    except Exception:  # noqa: BLE001
        pass
    return WAKE_TIME if day.weekday() < 5 else WAKE_TIME_WEEKEND


def next_wake(after=None):
    t = after or now()
    for add in range(0, 3):
        day = (t + dt.timedelta(days=add)).date()
        h, m = parse_hhmm(wake_hhmm(day))
        w = dt.datetime.combine(day, dt.time(h, m), core.TZ)
        if w > t:
            return w
    return t + dt.timedelta(hours=8)


def bedtime_info():
    """Tonight's suggested bedtime: next wake - sleep goal - catch-up."""
    t = now()
    anchor = t if t.hour >= 12 else t - dt.timedelta(hours=12)  # after midnight: still "tonight"
    wake = next_wake(anchor.replace(hour=12, minute=0, second=0, microsecond=0))
    catch = 0
    try:
        sl = core.daily("sleep_seconds", 4)
        last3 = [sl[k] for k in sorted(sl)[-3:]]
        if len(last3) == 3:
            avg_h = core.mean(last3) / 3600
            if avg_h < core.SLEEP_GOAL_H - 1:
                catch = 30
            elif avg_h < core.SLEEP_GOAL_H - 0.5:
                catch = 15
    except Exception:  # noqa: BLE001
        pass
    bed = wake - dt.timedelta(hours=core.SLEEP_GOAL_H, minutes=catch)
    bed = bed.replace(minute=bed.minute - bed.minute % 5, second=0, microsecond=0)
    reason = f"{catch} min early to catch up on sleep" if catch else f"{core.SLEEP_GOAL_H:g}h before your alarm"
    return {"iso": bed.isoformat(), "label": hm(bed), "catchup_min": catch, "reason": reason,
            "wake_iso": wake.isoformat(), "wake_label": hm(wake)}


def caffeine_info(bed_iso=None):
    with _lock:
        d = load_logs()
    t = now()
    servings = []  # (time, mg)
    for k in (log_day() - dt.timedelta(days=1), log_day()):
        e = d["days"].get(k.isoformat(), {})
        e.setdefault("items", {})
        servings += [(dt.datetime.fromisoformat(x), mg) for x, mg in zip(e["items"].get("caffeine", []), _caf_mgs(e))]
    servings = [(s, mg) for s, mg in servings if t - s < dt.timedelta(hours=36)]
    hl = CAFFEINE_HALF_LIFE_H * 3600

    def level(at):
        return sum(mg * 0.5 ** ((at - s).total_seconds() / hl)
                   for s, mg in servings if s <= at)

    bed = dt.datetime.fromisoformat(bed_iso) if bed_iso else dt.datetime.fromisoformat(bedtime_info()["iso"])
    while bed < t:  # after midnight: plan for the coming night
        bed += dt.timedelta(days=1)
    now_mg, bed_mg = level(t), level(bed)
    room = CAFFEINE_BED_LIMIT - bed_mg
    if room <= 0:
        cutoff, cutoff_label = None, "No more today"
    else:
        hours_before = CAFFEINE_HALF_LIFE_H * math.log2(CAFFEINE_MG / room) if CAFFEINE_MG > room else 0
        cutoff = bed - dt.timedelta(hours=hours_before)
        cutoff_label = "Any time" if hours_before == 0 else hm(cutoff)
        if cutoff < t:
            cutoff_label = "No more today"
    return {"now_mg": round(now_mg), "bedtime_mg": round(bed_mg), "limit_mg": round(CAFFEINE_BED_LIMIT),
            "cutoff": cutoff_label, "past_cutoff": cutoff_label == "No more today",
            "servings_today": len(d["days"].get(log_day().isoformat(), {}).get("items", {}).get("caffeine", [])),
            "mg_today": int(round(sum(_caf_mgs(d["days"].get(log_day().isoformat(), {"items": {}}))))),
            "drinks": caffeine_drinks()}


# --------------------------------------------------------------------------
# Display mode (Sleep Focus -> night, alarm -> morning)
# --------------------------------------------------------------------------
def set_mode(mode):
    if mode not in ("night", "morning", "auto"):
        raise ValueError("mode must be night, morning or auto")
    with _lock:
        d = load_logs()
        if mode == "auto":
            d["meta"].pop("mode_override", None)
        else:
            if mode == "night":
                until = next_wake() - dt.timedelta(minutes=30)
            else:
                until = now() + dt.timedelta(hours=2)
            d["meta"]["mode_override"] = {"mode": mode, "until": until.isoformat()}
        save_logs(d)
    drop_cache("hub")
    return {"ok": True, "mode": mode}


def mode_override():
    with _lock:
        d = load_logs()
    o = d["meta"].get("mode_override")
    if o and dt.datetime.fromisoformat(o["until"]) > now():
        return o
    return None


# --------------------------------------------------------------------------
# Workout ratings ("How did that feel?")
# --------------------------------------------------------------------------
def rpe_pending():
    with _lock:
        d = load_logs()
    try:
        acts = core.activities(log_day() - dt.timedelta(days=1), log_day())
    except Exception:  # noqa: BLE001
        return []
    t = now().timestamp()
    out = []
    for a in acts:
        key = str(a["time"])
        end = a["time"] + a["seconds"]
        if key in d["rpe"] or end > t or t - end > 36 * 3600:
            continue
        out.append({"id": key, "name": a["name"],
                    "when": dt.datetime.fromtimestamp(a["time"], core.TZ).strftime("%a %-I:%M %p"),
                    "duration": core.fmt_dur(a["seconds"])})
    return out[-3:]


def save_rpe(activity_id, rpe):
    rpe = int(rpe)
    if not 1 <= rpe <= 10:
        raise ValueError("rpe must be 1-10")
    name = "Workout"
    with _lock:
        d = load_logs()
        for p in rpe_pending():
            if p["id"] == str(activity_id):
                name = p["name"]
        d["rpe"][str(activity_id)] = {"name": name, "rpe": rpe, "at": now().isoformat(timespec="seconds")}
        save_logs(d)
    try:
        safe = re.sub(r"[ ,=]", "_", name)[:40]
        core.influx_write([f"PiHealthRPE,activity={safe} rpe={rpe}i {int(activity_id)}"])
    except Exception as ex:  # noqa: BLE001
        core.log(f"rpe write failed: {ex}")
    drop_cache("hub")
    return {"ok": True, "toast": f"{name}: effort {rpe} of 10 saved"}


def http_action(label, path, body):
    return {"action": "http", "label": label, "url": f"{PUBLIC_URL}{path}", "method": "POST",
            "headers": {"Content-Type": "application/json"}, "body": json.dumps(body), "clear": True}


WATER_CHECK_TIMES = ["14:00", "18:00"]


def water_pace_check():
    """Nudge at 2 PM and 6 PM if you're well behind pace for the daily water minimum."""
    import garmin_water
    t = now()
    due = [x for x in WATER_CHECK_TIMES if (t.hour, t.minute) >= parse_hhmm(x)]
    if not due or t.hour >= 22:
        return
    slot = due[-1]
    key = f"{t.date().isoformat()} {slot}"
    with _lock:
        d = load_logs()
        if d["meta"].get("water_checked") == key:
            return
        d["meta"]["water_checked"] = key
        save_logs(d)
    w = garmin_water.today(force=True)
    if not w.get("connected"):
        return
    goal_oz = garmin_water.GOAL_ML / 29.5735
    oz = (w.get("value_ml") or 0) / 29.5735
    wh, wm = parse_hhmm(wake_hhmm(t.date()))
    wake = t.replace(hour=wh, minute=wm, second=0, microsecond=0)
    bed = dt.datetime.fromisoformat(bedtime_info()["iso"])
    while bed < wake:
        bed += dt.timedelta(days=1)
    pace = max(0.0, min(1.0, (t - wake).total_seconds() / max(1, (bed - wake).total_seconds())))
    behind = goal_oz * pace - oz
    if oz >= goal_oz or behind < 8:
        return
    hours_left = max(0.5, (bed - t).total_seconds() / 3600)
    per_hour = (goal_oz - oz) / hours_left
    actions = None
    if PUBLIC_URL:
        actions = [http_action(f"+{garmin_water._fmt(garmin_water.GLASS_ML)}", "/api/water", {}),
                   http_action(f"+{garmin_water._fmt(garmin_water.GLASS_ML * 2)}", "/api/water", {"ml": garmin_water.GLASS_ML * 2})]
    core.notify(f"Water: {oz:.0f} of {goal_oz:.0f} oz",
                f"About {behind:.0f} oz behind pace. Around {per_hour:.0f} oz an hour gets you there by bedtime.",
                tags=["droplet"], priority=3, click=f"{PUBLIC_URL}/m" if PUBLIC_URL else None,
                actions=actions, kind="water")


STEPS_CHECK_TIME = "18:00"


def wake_music_check():
    """At your alarm, start the chosen Spotify playlist quietly and fade it up over two minutes."""
    import settings
    import spotify
    st = settings.get()
    if not st.get("wake_music") or not st.get("wake_playlist") or not spotify.connected():
        return
    t = now()
    wh, wm = parse_hhmm(wake_hhmm(t.date()))
    wake = t.replace(hour=wh, minute=wm, second=0, microsecond=0)
    if not (wake <= t < wake + dt.timedelta(minutes=5)):
        return
    with _lock:
        d = load_logs()
        if d["meta"].get("wake_music_day") == t.date().isoformat():
            return
        d["meta"]["wake_music_day"] = t.date().isoformat()
        save_logs(d)

    def fade():
        try:
            try:
                spotify.control("volume", {"volume": 8})
            except Exception:  # noqa: BLE001
                pass  # some speakers don't take volume until they're playing
            spotify.control("shuffle", {"on": True})
            spotify.control("playlist", {"uri": st["wake_playlist"]})
            for v in range(12, 46, 4):
                time.sleep(14)
                spotify.control("volume", {"volume": v})
        except Exception as e:  # noqa: BLE001
            core.log(f"wake music: {e}")
    threading.Thread(target=fade, daemon=True).start()


def supp_reminder_check():
    """Morning and evening nudges for supplements on your list that you haven't ticked off yet."""
    import settings
    items = supp_list()
    if not items:
        return
    st = settings.get()
    t = now()
    wh, wm = parse_hhmm(wake_hhmm(t.date()))
    am_at = t.replace(hour=wh, minute=wm, second=0, microsecond=0) + dt.timedelta(minutes=int(st.get("supp_am_after", 60)))
    bed = dt.datetime.fromisoformat(bedtime_info()["iso"])
    pm_at = bed - dt.timedelta(minutes=int(st.get("supp_pm_before", 60)))
    for when, at, word in (("am", am_at, "this morning"), ("pm", pm_at, "tonight")):
        # fire once, any time in the 2 hours after the reminder time
        if not (at <= t < at + dt.timedelta(hours=2)) or at.date() != t.date():
            continue
        key = f"supp_reminded_{when}"
        with _lock:
            d = load_logs()
            if d["meta"].get(key) == t.date().isoformat():
                continue
            d["meta"][key] = t.date().isoformat()
            save_logs(d)
            taken = d["days"].get(log_day().isoformat(), {}).get("supps", {})
        left = [s for s in items if s["when"] in (when, "any") and s["id"] not in taken]
        if not left:
            continue
        names = [s["name"] for s in left]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        core.notify(f"Supplements {word}", f"{listed} {'is' if len(names) == 1 else 'are'} still to take.",
                    tags=["pill"], priority=3, kind="supps",
                    click=f"{PUBLIC_URL}/m?do=supps" if PUBLIC_URL else None,
                    actions=[http_action("Took them", "/api/supplements/take", {"ids": [s["id"] for s in left]})])


def reading_nudge_check():
    """Before bed: a nudge to read, with what tonight's pages get you. Skipped once you've read tonight."""
    import hardcover
    import settings
    if not hardcover.enabled():
        return
    book = (hardcover.current() or [None])[0]
    if not book:
        return
    st = settings.get()
    t = now()
    bed = dt.datetime.fromisoformat(bedtime_info()["iso"])
    at = bed - dt.timedelta(minutes=int(st.get("reading_nudge_before", 45)))
    if not (at <= t < at + dt.timedelta(minutes=90)):
        return
    with _lock:
        d = load_logs()
        if d["meta"].get("reading_nudged") == t.date().isoformat():
            return
        d["meta"]["reading_nudged"] = t.date().isoformat()
        save_logs(d)
    ev = hardcover.reading_evenings() or set()
    if t.date().isoformat() in ev:
        return  # already read tonight
    pages = int(st.get("reading_pages", 20))
    mins = int((bed - t).total_seconds() // 60)
    bits = [f"Bed in {mins} min."]
    if book.get("pages") and book.get("pct") is not None:
        now_page = round(book["pct"] / 100 * book["pages"])
        new = min(100, round((now_page + pages) / book["pages"] * 100))
        left = book["pages"] - now_page
        bits.append(f"{pages} pages of {book['title']} tonight takes you to {new}%" if left > pages
                    else f"{left} pages left: you could finish {book['title']} tonight")
    else:
        bits.append(f"A few pages of {book['title']} before bed?")
    sk = hardcover.streak()
    if sk:
        bits[-1] += f", and keeps your {sk}-day streak going."
    elif not bits[-1].endswith("?"):
        bits[-1] += "."
    core.notify("Time to read", " ".join(bits), tags=["books"], priority=2, kind="reading",
                click=f"{PUBLIC_URL}/m" if PUBLIC_URL else None)


def steps_pace_check():
    """6 PM nudge if you're well behind pace for your daily steps goal."""
    import trends
    t = now()
    if (t.hour, t.minute) < parse_hhmm(STEPS_CHECK_TIME) or t.hour >= 21:
        return
    with _lock:
        d = load_logs()
        if d["meta"].get("steps_checked") == t.date().isoformat():
            return
        d["meta"]["steps_checked"] = t.date().isoformat()
        save_logs(d)
    s = core.latest("steps", 20)
    if not s or dt.datetime.fromtimestamp(s[0], core.TZ).date() != t.date():
        return  # no step data for today yet (watch hasn't synced)
    steps, goal = s[1], trends.GOAL_STEPS
    wh, wm = parse_hhmm(wake_hhmm(t.date()))
    wake = t.replace(hour=wh, minute=wm, second=0, microsecond=0)
    bed = dt.datetime.fromisoformat(bedtime_info()["iso"])
    while bed < wake:
        bed += dt.timedelta(days=1)
    pace = max(0.0, min(1.0, (t - wake).total_seconds() / max(1, (bed - wake).total_seconds())))
    if steps >= goal or steps >= goal * pace - 1500:
        return
    left = goal - steps
    minutes = math.ceil(left / 100 / 5) * 5  # about 100 steps a minute at a normal walk
    core.notify(f"Steps: {steps:,.0f} of {goal:,}",
                f"{left:,.0f} to go. About {minutes} minutes of walking gets you there before bed.",
                tags=["athletic_shoe"], priority=2, click=f"{PUBLIC_URL}/m" if PUBLIC_URL else None, kind="steps")


def rpe_prompt_check():
    """Send one notification per newly synced activity."""
    with _lock:
        d = load_logs()
        first_run = "rpe_started" not in d["meta"]
        d["meta"]["rpe_started"] = True
        pending = rpe_pending()
        new = [p for p in pending if p["id"] not in d["rpe_prompted"]]
        for p in new:
            d["rpe_prompted"].append(p["id"])
        save_logs(d)
    if first_run:
        return  # don't spam about activities from before this feature existed
    for p in new:
        actions = None
        click = None
        if PUBLIC_URL:
            actions = [http_action("Easy (3)", "/api/rpe", {"activity": p["id"], "rpe": 3}),
                       http_action("Moderate (6)", "/api/rpe", {"activity": p["id"], "rpe": 6}),
                       http_action("Hard (9)", "/api/rpe", {"activity": p["id"], "rpe": 9})]
            click = f"{PUBLIC_URL}/m?rate={p['id']}"
        core.notify(f"How did {p['name']} feel?",
                    f"{p['when']} · {p['duration']}. Tap a button, or open to rate 1 to 10.",
                    tags=["runner"], priority=3, click=click, actions=actions, kind="rpe")


def evening_prompt_check():
    if not EVENING_PROMPT:
        return
    t = now()
    h, m = parse_hhmm(EVENING_PROMPT)
    if (t.hour, t.minute) < (h, m) or t.hour >= 23:
        return
    with _lock:
        d = load_logs()
        if d["meta"].get("evening_prompted") == t.date().isoformat():
            return
        d["meta"]["evening_prompted"] = t.date().isoformat()
        save_logs(d)
    actions = None
    if PUBLIC_URL:
        actions = [http_action("Alcohol", "/api/log", {"item": "alcohol"}),
                   http_action("Late meal", "/api/log", {"item": "late_meal"}),
                   http_action("Meditation", "/api/log", {"item": "meditation"})]
    bed = bedtime_info()
    core.notify("Anything to log tonight?", f"Bed by {bed['label']} tonight. Tap to log, or ignore.",
                tags=["crescent_moon"], priority=2,
                click=f"{PUBLIC_URL}/m" if PUBLIC_URL else None, actions=actions, kind="evening")


# --------------------------------------------------------------------------
# Insights: nights after a habit vs nights without
# --------------------------------------------------------------------------
INSIGHT_PLAN = [
    # item, title, metric, metric label
    ("caffeine_late", "Caffeine after {late} PM", "sleep_score", "Sleep score that night"),
    ("alcohol", "Alcohol", "hrv", "HRV the next morning"),
    ("late_meal", "Late meal", "sleep_score", "Sleep score that night"),
    ("meditation", "Meditation", "sleep_seconds", "Sleep that night"),
    ("supplements", "Supplements", "hrv", "HRV the next morning"),
    ("reading", "Reading before bed", "sleep_seconds", "Sleep that night"),
    ("reading_score", "Reading before bed · sleep score", "sleep_score", "Sleep score that night"),
]
MIN_DAYS = 3


def _fmt_metric(metric, v):
    if metric == "sleep_seconds":
        return core.fmt_dur(v)
    if metric == "hrv":
        return f"{v:.0f} ms"
    return f"{v:.0f}"


def build_insights():
    with _lock:
        d = load_logs()
    days = sorted(dt.date.fromisoformat(k) for k in d["days"])
    if not days:
        return {"cards": [], "note": "Start logging and insights appear here after a few days."}
    first, today = days[0], log_day()
    outcomes = {m: core.daily_range(m, first, today + dt.timedelta(days=1))
                for m in ("sleep_score", "hrv", "sleep_seconds")}
    tracked = [first + dt.timedelta(days=i) for i in range((today - first).days)]

    import hardcover
    evenings = hardcover.reading_evenings()

    def has(day, item):
        if item in ("reading", "reading_score"):
            return evenings is not None and day.isoformat() in evenings
        e = d["days"].get(day.isoformat(), {})
        times = e.get("items", {}).get("caffeine" if item == "caffeine_late" else item, [])
        if item == "caffeine_late":
            return any(dt.datetime.fromisoformat(x).hour >= CAFFEINE_LATE_HOUR for x in times)
        return bool(times)

    off_days = {k for k, e in d["days"].items() if e.get("off")}
    cards = []
    for item, title, metric, mlabel in INSIGHT_PLAN:
        if item.startswith("reading") and evenings is None:
            continue  # Hardcover not connected
        title = title.format(late=CAFFEINE_LATE_HOUR % 12 or 12)
        with_v, without_v = [], []
        for day in tracked:
            if day.isoformat() in off_days:
                continue
            v = outcomes[metric].get(day + dt.timedelta(days=1))
            if v is None:
                continue
            (with_v if has(day, item) else without_v).append(v)
        n_with = sum(1 for day in tracked if has(day, item))
        if n_with == 0:
            continue
        card = {"item": item, "title": title, "n": f"{n_with} night{'s' if n_with != 1 else ''}",
                "metric": mlabel}
        if len(with_v) < MIN_DAYS or len(without_v) < MIN_DAYS:
            need = max(MIN_DAYS - len(with_v), 0)
            need_wo = max(MIN_DAYS - len(without_v), 0)
            parts = []
            if need:
                parts.append(f"{need} more night{'s' if need != 1 else ''} with it")
            if need_wo:
                parts.append(f"{need_wo} more without it")
            card.update(ready=False, progress=min(1, len(with_v) / MIN_DAYS),
                        message=("Needs " if item.startswith("reading") else "Log ") + " and ".join(parts)
                        + (" (from Hardcover, evenings you update your progress)" if item.startswith("reading") else "")
                        + " to see the result")
        else:
            a, b = core.mean(with_v), core.mean(without_v)
            top = max(a, b) * 1.15 or 1
            diff = a - b
            if metric == "sleep_seconds":
                txt = f"{abs(round(diff / 60))} minutes {'more' if diff > 0 else 'less'} sleep"
                good = diff > 0
                tiny = abs(diff) < 10 * 60
            elif metric == "hrv":
                pct = diff / b * 100
                txt = f"{abs(pct):.0f}% {'higher' if pct > 0 else 'lower'} HRV"
                good = pct > 0
                tiny = abs(pct) < 3
            else:
                txt = f"{abs(diff):.0f} points {'better' if diff > 0 else 'worse'} sleep"
                good = diff > 0
                tiny = abs(diff) < 2
            card.update(ready=True, with_label=_fmt_metric(metric, a), without_label=_fmt_metric(metric, b),
                        with_pct=round(a / top * 100), without_pct=round(b / top * 100),
                        verdict=("→ No clear difference yet" if tiny else ("▲ " if good else "▼ ") + txt),
                        tone="neutral" if tiny else ("good" if good else "bad"))
        cards.append(card)
    cards.sort(key=lambda c: (not c.get("ready"), c["title"]))

    # Energy vs readiness
    note = None
    ready = {h["date"]: h["score"] for h in core.load_state().get("readiness", [])}
    hi, lo = [], []
    for k, e in d["days"].items():
        if scale_val(e, "energy") is not None and k in ready:
            (hi if ready[k] >= 65 else lo).append(scale_val(e, "energy"))
    if len(hi) >= MIN_DAYS and len(lo) >= MIN_DAYS:
        note = (f"Your energy check-ins average {core.mean(hi):.0f} of 100 on days readiness is 65+, "
                f"and {core.mean(lo):.0f} below that.")
    elif not cards:
        note = "Keep logging. Insights appear once you have a few nights with and without each habit."
    return {"cards": cards[:4], "note": note, "excluded_days": len(off_days)}


# --------------------------------------------------------------------------
# System status
# --------------------------------------------------------------------------
_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE  # Portainer uses a self-signed certificate
_cpu_prev = [None]


def _check(url):
    try:
        with urllib.request.urlopen(url, timeout=4, context=_ctx) as r:
            r.read(64)
        return True
    except urllib.error.HTTPError:
        return True  # it answered
    except Exception:  # noqa: BLE001
        return False


def _cpu_pct():
    try:
        with open("/proc/stat") as f:
            vals = [int(x) for x in f.readline().split()[1:]]
        idle, total = vals[3] + vals[4], sum(vals)
        prev = _cpu_prev[0]
        _cpu_prev[0] = (idle, total)
        if prev:
            di, dt_ = idle - prev[0], total - prev[1]
            return round(100 * (1 - di / dt_)) if dt_ else 0
    except OSError:
        pass
    return None


def pi_stats():
    out = {}
    try:
        mem = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":")
                mem[k] = int(v.split()[0])
        total, avail = mem["MemTotal"] / 1048576, mem["MemAvailable"] / 1048576
        out["memory"] = {"label": f"{total - avail:.1f} / {total:.0f} GB", "pct": round((1 - avail / total) * 100)}
    except (OSError, KeyError, ValueError):
        pass
    c = _cpu_pct()
    if c is not None:
        out["cpu"] = {"label": f"{c}%", "pct": c}
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            tc = int(f.read().strip()) / 1000
        out["temp"] = {"label": f"{tc:.0f}°C", "pct": round(min(100, tc / 85 * 100))}
    except (OSError, ValueError):
        pass
    try:
        s = os.statvfs(DATA_DIR)
        used = 1 - s.f_bavail / s.f_blocks
        out["disk"] = {"label": f"{used * 100:.0f}% used", "pct": round(used * 100)}
    except OSError:
        pass
    return out


def build_status():
    services = []
    age_min = None
    try:
        ts = core.newest_data_ts()
        if ts:
            age_min = round((time.time() - ts) / 60)
    except Exception:  # noqa: BLE001
        pass
    fresh = age_min is not None and age_min < core.STALE_HOURS * 60
    services.append({"name": "Garmin fetcher", "ok": fresh,
                     "status": "Running" if fresh else "No new data"})
    from concurrent.futures import ThreadPoolExecutor
    pairs = [p.split("=", 1) for p in STATUS_URLS.split(",") if "=" in p]
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda nu: _check(nu[1].strip()), pairs))
    for (name, _), ok in zip(pairs, results):
        services.append({"name": name.strip(), "ok": ok, "status": "Running" if ok else "Not responding"})
    services.append({"name": "Homebase", "ok": True, "status": "Running"})
    return {"services": services, "data_age_min": age_min, "fresh": fresh, "stats": pi_stats(),
            "backup": backup_status(), "updates": updates_status()}


def updates_status():
    """What scripts/check-updates.py found last time it ran (weekly, on the host)."""
    try:
        with open(os.path.join(core.REPORT_DIR, "updates.json")) as f:
            u = json.load(f)
    except (OSError, ValueError):
        return {"configured": False}
    apps = [i for i in u.get("images", []) if i.get("update")]
    o = u.get("os", {})
    try:
        when = dt.datetime.fromisoformat(u["checked"])
        checked = f"{when.strftime('%a')} {hm(when)}"
    except (KeyError, ValueError):
        checked = ""
    return {"configured": True, "checked": checked, "checked_iso": u.get("checked"),
            "apps": [{"name": ", ".join(i["apps"]), "image": i["image"], "how": i.get("how", "")} for i in apps],
            "os_upgradable": o.get("upgradable", 0), "os_security": o.get("security", 0), "reboot": bool(o.get("reboot"))}


_sys = {"t": 0.0, "hot": 0, "mem": 0, "down": {}}


def system_check():
    """Every 10 minutes: storage space, temperature, memory, and services that stop answering.

    An alert only counts as sent once it got out, so a failed send is tried again next time."""
    if time.time() - _sys["t"] < 600:
        return
    _sys["t"] = time.time()
    import settings
    if not settings.alert_on("system"):
        return
    st = pi_stats()
    if "sent" not in _sys:  # kept in memory too: on a full drive it can't be saved
        with _lock:
            _sys["sent"] = dict(load_logs()["meta"].get("sys_alerts", {}))
    sent = _sys["sent"]

    def due(key, hours):
        return time.time() - sent.get(key, 0) >= hours * 3600

    def quiet(ts):
        h = dt.datetime.fromtimestamp(ts, core.TZ).hour
        return h >= core.QUIET_START or h < core.QUIET_END

    def mark(*keys):
        return lambda: sent.update({k: time.time() for k in keys})

    alerts = []  # (title, message, priority, what to remember once it's sent)
    disk = st.get("disk", {}).get("pct")
    # Once a day from 85%, and again right away if it reaches 95%. One sent while you sleep is easy
    # to miss, so it comes again in the morning and the daily reminder stays in the daytime.
    level = "disk95" if disk is not None and disk >= 95 else "disk"
    missed = quiet(sent.get(level, 0)) and not quiet(time.time())
    if disk is not None and disk >= 85 and (due(level, 24) or missed):
        alerts.append((f"Pi storage is {disk}% full",
                       "Free some space before things stop saving. Quick wins: docker image prune -a, and old files in ~/Downloads.", 4,
                       mark("disk", "disk95") if disk >= 95 else mark("disk")))
    temp = st.get("temp")
    tc = None
    if temp:
        try:
            tc = float(temp["label"].rstrip("°C"))
        except ValueError:
            pass
    _sys["hot"] = _sys["hot"] + 1 if tc is not None and tc >= 80 else 0
    if _sys["hot"] >= 2 and due("temp", 6):
        alerts.append((f"Pi is running hot ({tc:.0f}°C)",
                       "It slows itself down above about 85°C. Check that the fan is spinning and the vents aren't covered.", 4, mark("temp")))
    mem = st.get("memory", {}).get("pct")
    _sys["mem"] = _sys["mem"] + 1 if mem is not None and mem >= 92 else 0
    if _sys["mem"] >= 2 and due("memory", 6):
        alerts.append((f"Pi memory is {mem}% used",
                       "Something may be using more than usual. Portainer > Containers shows which app; restarting it usually helps.", 3, mark("memory")))
    # services from the System page (Garmin data has its own alert)
    pairs = [p.split("=", 1) for p in STATUS_URLS.split(",") if "=" in p]
    for name, url in pairs:
        name = name.strip()
        ok = _check(url.strip())
        n = 0 if ok else _sys["down"].get(name, 0) + 1
        _sys["down"][name] = n
        key = f"down:{name}"
        if n >= 2 and not sent.get(key):  # 2 checks in a row, about 20 minutes; one alert per outage
            alerts.append((f"{name} isn't responding",
                           f"It's been down for about 20 minutes. In Portainer > Containers, restart it, or check its logs.", 4, mark(key)))
        elif ok and sent.get(key):
            alerts.append((f"{name} is back", "Responding normally again.", 1, partial(sent.pop, key, None)))
    try:
        up = updates_status()
    except Exception as e:  # noqa: BLE001  (a bad updates.json must not hold up the alerts above)
        core.log(f"could not read updates.json: {e}")
        up = {}
    if up.get("configured") and up.get("checked_iso") and sent.get("updates_seen") != up["checked_iso"]:
        seen = partial(sent.update, updates_seen=up["checked_iso"])
        bits = []
        if up["apps"]:
            bits.append(f"New versions for {', '.join(a['name'] for a in up['apps'][:4])}"
                        + (f" and {len(up['apps']) - 4} more" if len(up["apps"]) > 4 else "") + ".")
        if up["reboot"]:
            bits.append("The Pi needs a restart to finish system updates.")
        elif up["os_security"]:
            bits.append(f"{up['os_security']} security update(s) waiting.")
        if bits:
            alerts.append(("Updates available", " ".join(bits) + " Details on the System screen.", 2, seen))
        else:
            seen()
    for title, msg, prio, remember in alerts:
        try:
            if core.notify(title, msg, tags=["rotating_light"] if prio >= 4 else ["computer"], priority=prio, kind="system"):
                remember()
        except Exception as e:  # noqa: BLE001
            core.log(f"alert not sent, trying again in 10 minutes ({title}): {e}")
    if sent != _sys.get("saved"):
        with _lock:
            d = load_logs()
            d["meta"]["sys_alerts"] = dict(sent)
            save_logs(d)
        _sys["saved"] = dict(sent)


def backup_status():
    try:
        with open(os.path.join(DATA_DIR, "backup.json")) as f:
            b = json.load(f)
    except (OSError, ValueError):
        return {"configured": False}
    at = dt.datetime.fromisoformat(b["at"]).astimezone(core.TZ)
    age_h = (now() - at).total_seconds() / 3600
    when = hm(at) if at.date() == now().date() else at.strftime("%a %-I:%M %p")
    healthy = bool(b.get("ok")) and age_h < 30
    if not b.get("uploaded"):
        msg = "Last backup failed to upload"
    elif age_h >= 30:
        msg = "No backup in over a day"
    elif b.get("failed"):
        msg = f"Backed up, but skipped {b['failed']}"
    else:
        msg = "Backed up to Google Drive"
    return {"configured": True, "ok": healthy, "message": msg, "when": when, "size": b.get("size")}


# --------------------------------------------------------------------------
# Everything the touch app needs in one call
# --------------------------------------------------------------------------
def _today_block():
    state = core.load_state()
    t = core.build_today(state)
    hist = state.get("readiness", [])
    entry = next((h for h in hist if h["date"] == now().date().isoformat()), None)
    t["flags"] = (entry or {}).get("flags", [])
    return t


_weather_thread = [None]


def weather_nonblocking():
    """Return the cached forecast now; refresh it in the background when stale."""
    w = core._weather
    stale = time.time() - w["t"] > 1800 or not w["data"]
    th = _weather_thread[0]
    if stale and not (th and th.is_alive()):
        _weather_thread[0] = threading.Thread(target=core.weather_data, daemon=True)
        _weather_thread[0].start()
    return w["data"]


def hub_payload():
    import gcal
    import garmin_water
    import spotify

    def safe(fn, default=None):
        try:
            return fn()
        except Exception as ex:  # noqa: BLE001
            core.log(f"hub: {getattr(fn, '__name__', 'part')} failed: {ex}")
            return default

    bed = safe(bedtime_info, {})
    data = {
        "now": now().isoformat(timespec="seconds"),
        "evening_start": EVENING_START,
        "bedtime": bed,
        "override": safe(mode_override),
        "today": safe(lambda: cached("today", 60, _today_block), {}),
        "weather": safe(weather_nonblocking),
        "caffeine": safe(lambda: caffeine_info(bed.get("iso")), {}),
        "logs": safe(today_logs, {}),
        "supps": safe(supp_state, {"items": [], "taken": {}, "done": 0}),
        "hatch": safe(lambda: __import__("hatch").view(), {"enabled": False}),
        "hardcover": safe(lambda: __import__("hardcover").view(), {"enabled": False}),
        "water": safe(garmin_water.today),
        "calendar": safe(gcal.agenda, {"configured": False}),
        "rpe_pending": safe(lambda: cached("rpe", 120, rpe_pending), []),
        "spotify": {"configured": spotify.configured(), "connected": spotify.connected()},
        "items": ITEMS, "off_tags": OFF_TAGS,
        "idle_return_s": IDLE_RETURN_S,
        "settings": safe(lambda: __import__("settings").get(), {}),
        "truck": safe(lambda: __import__("truck").view(), None),
        "training": safe(lambda: __import__("coach").summary()),
        "pet": safe(lambda: __import__("trends").cached("pet", 600, __import__("trends").pet_view), None),
        "curve": safe(lambda: cached("curve", 300, __import__("trends").today_curve)),
        "quote": safe(lambda: __import__("quotes").quote_for(now().date())),
        "data_age_min": safe(lambda: cached("age", 300, lambda: (
            round((time.time() - core.newest_data_ts()) / 60) if core.newest_data_ts() else None))),
    }
    return data


def calendar_sentence():
    """For the spoken brief: your first event today."""
    try:
        import gcal
        a = gcal.agenda()
    except Exception:  # noqa: BLE001
        return None
    first = next((e for e in a.get("today", []) if not e["all_day"]), None)
    if not first:
        return "Your calendar is clear today." if a.get("configured") else None
    n = sum(1 for e in a.get("today", []) if not e["all_day"])
    more = f" You have {n} events today." if n > 1 else ""
    return f"Your first event is {first['title']} at {first['time']}.{more}"


# --------------------------------------------------------------------------
# Tomorrow's readiness forecast (the Tomorrow card)
# --------------------------------------------------------------------------
FALL_ASLEEP_H = 0.25


def forecast():
    """Rough guess at tomorrow's readiness: your recent average, nudged by tonight's sleep,
    today's effort, alcohol and caffeine. The page recomputes the sleep part as you move the bedtime slider."""
    hist = [h["score"] for h in core.load_state().get("readiness", [])][-14:]
    if len(hist) >= 5:
        base = sum(hist) / len(hist)
    else:
        try:
            r = core.build_readiness()
            base = r["score"] if r else None
        except Exception:  # noqa: BLE001
            base = None
    if base is None:
        return {"score": None}
    t = now()
    b = bedtime_info()
    wake = dt.datetime.fromisoformat(b["wake_iso"])
    bed = dt.datetime.fromisoformat(b["iso"])
    if bed < t:
        bed = t + dt.timedelta(minutes=15 - t.minute % 15)  # past bedtime: start the slider at "now"
    lo = min(bed, wake - dt.timedelta(hours=core.SLEEP_GOAL_H + 1))
    lo = lo.replace(minute=lo.minute - lo.minute % 15, second=0, microsecond=0)
    if lo < t:
        lo = t + dt.timedelta(minutes=15 - t.minute % 15)
        lo = lo.replace(second=0, microsecond=0)
    hi = wake - dt.timedelta(hours=4)

    other, notes = 0.0, []
    # today's effort vs your usual
    today = t.date()
    acts = core.activities(today - dt.timedelta(days=28), today)
    mins_today = sum(a["seconds"] for a in acts if dt.datetime.fromtimestamp(a["time"], core.TZ).date() == today) / 60
    per_day = {}
    for a in acts:
        d = dt.datetime.fromtimestamp(a["time"], core.TZ).date()
        if d < today:
            per_day[d] = per_day.get(d, 0) + a["seconds"] / 60
    usual = sum(per_day.values()) / len(per_day) if per_day else 0  # a typical workout day, not counting rest days
    ratio = (mins_today / usual) if usual else (1.0 if mins_today else 0.0)
    if mins_today < 5:
        label, pts, pct = "Rest day", 2, 4
    elif ratio < 0.7:
        label, pts, pct = "Easy", 1, 25
    elif ratio < 1.4:
        label, pts, pct = "Steady", 0, 45
    elif ratio < 2.2:
        label, pts, pct = "Hard", -4, 72
    else:
        label, pts, pct = "Very hard", -8, 95
    other += pts
    if pts < 0:
        notes.append("a hard day costs a little")
    # alcohol and caffeine
    with _lock:
        e = load_logs()["days"].get(log_day().isoformat(), {})
    drinks = len(e.get("items", {}).get("alcohol", []))
    if drinks:
        hit = min(15, 6 + 4 * (drinks - 1))
        other -= hit
        notes.append(f"{drinks} drink{'s' if drinks > 1 else ''} −{hit}")
    try:
        c = caffeine_info(b["iso"])
        if c["bedtime_mg"] > 2 * c["limit_mg"]:
            other -= 7
            notes.append("caffeine at bedtime −7")
        elif c["bedtime_mg"] > c["limit_mg"]:
            other -= 4
            notes.append("caffeine at bedtime −4")
    except Exception:  # noqa: BLE001
        pass
    per_short, per_extra = 7.0, 3.0
    hours = (wake - bed).total_seconds() / 3600 - FALL_ASLEEP_H
    diff = hours - core.SLEEP_GOAL_H
    sleep_pts = diff * per_short if diff < 0 else min(diff, 1) * per_extra
    return {"score": max(1, min(100, round(base + other + sleep_pts))), "base": round(base, 1), "other": round(other, 1),
            "goal_h": core.SLEEP_GOAL_H, "per_hour_short": per_short, "per_hour_extra": per_extra,
            "fall_asleep_h": FALL_ASLEEP_H, "wake_iso": wake.isoformat(), "bed_iso": bed.isoformat(),
            "slider_from": lo.isoformat(), "slider_to": hi.isoformat(), "notes": notes,
            "effort": {"label": label, "pct": pct, "minutes": round(mins_today), "usual": round(usual)}}


# --------------------------------------------------------------------------
# Supplements: your own list, ticked off one by one
# --------------------------------------------------------------------------
SUPP_SHAPES = ("capsule", "tablet", "oval", "softgel", "gummy", "powder", "drops")
SUPP_FILE = None


def _supp_path():
    return os.path.join(core.REPORT_DIR, "supplements.json")


def supp_list():
    try:
        with open(_supp_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def supp_save(items):
    if not isinstance(items, list) or len(items) > 40:
        raise ValueError("send a list of up to 40 supplements")
    out, seen = [], set()
    for i, s in enumerate(items):
        name = str(s.get("name", "")).strip()[:40]
        if not name:
            continue
        sid = str(s.get("id") or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or f"s{i}")[:40]
        while sid in seen:
            sid += "x"
        seen.add(sid)
        out.append({"id": sid, "name": name, "dose": str(s.get("dose", "")).strip()[:30],
                    "when": s.get("when") if s.get("when") in ("am", "pm", "any") else "any",
                    "shape": s.get("shape") if s.get("shape") in SUPP_SHAPES else "capsule",
                    "color": s.get("color") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(s.get("color", ""))) else "#7cc4ff"})
    os.makedirs(core.REPORT_DIR, exist_ok=True)
    tmp = _supp_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f, indent=1)
    os.replace(tmp, _supp_path())
    drop_cache("hub")
    return {"ok": True, "items": out, "toast": "Supplements saved"}


def supps_done(e, items=None):
    """True when every supplement on your list was taken that day (or, with no list, any was logged)."""
    items = supp_list() if items is None else items
    if not items:
        return bool(e.get("items", {}).get("supplements"))
    taken = e.get("supps", {})
    return all(s["id"] in taken for s in items)


def supp_state():
    items = supp_list()
    with _lock:
        e = load_logs()["days"].get(log_day().isoformat(), {})
    taken = e.get("supps", {})
    return {"items": items, "taken": {k: hm(dt.datetime.fromisoformat(v)) for k, v in taken.items()},
            "done": sum(1 for s in items if s["id"] in taken)}


def supp_take(ids, undo=False):
    items = {s["id"]: s for s in supp_list()}
    ids = [i for i in ids if i in items]
    if not ids:
        raise ValueError("unknown supplement")
    with _lock:
        d = load_logs()
        day = log_day()
        e = day_entry(d, day)
        taken = e.setdefault("supps", {})
        for i in ids:
            if undo:
                taken.pop(i, None)
            else:
                taken.setdefault(i, now().isoformat())
        # keep the plain "Supplements" count in step, so insights and habits keep working
        if taken:
            first = min(taken.values())
            e["items"]["supplements"] = [first]
        else:
            e["items"].pop("supplements", None)
        save_logs(d)
    write_day_to_influx(day, e)
    drop_cache("hub")
    names = ", ".join(items[i]["name"] for i in ids[:3]) + (f" and {len(ids) - 3} more" if len(ids) > 3 else "")
    st = supp_state()
    return {"ok": True, "toast": f"{'Undid' if undo else 'Took'} {names} · {st['done']} of {len(st['items'])} today",
            "supps": st, "logs": entry_summary(e)}
