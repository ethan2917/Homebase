"""Weight from Apple Health (sent by an iPhone Shortcut) with a smoothed trend.

Daily weigh-ins bounce around by a few pounds from water and food, so the
trend line is an exponential moving average (each day moves the trend 10%
of the way toward that day's weight), the same idea as The Hacker's Diet.
"""
import datetime as dt
import json
import os
import threading

core = None  # set by homebase.wire_modules()
DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
FILE = os.path.join(DATA_DIR, "weight.json")
UNIT = os.getenv("WEIGHT_UNIT", "lb")  # lb or kg, for display
LB_PER_KG = 2.2046226
SMOOTH = 0.1
_lock = threading.Lock()

_DATE_FORMATS = [
    "%b %d, %Y at %I:%M %p", "%b %d, %Y at %I:%M:%S %p", "%B %d, %Y at %I:%M %p",
    "%b %d, %Y at %H:%M", "%b %d, %Y at %H:%M:%S", "%m/%d/%Y, %I:%M %p", "%m/%d/%y, %I:%M %p", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
]


def _parse_date(s):
    """ISO 8601 from Shortcuts' Format Date, or the default date text if it was skipped."""
    if isinstance(s, (int, float)):
        return dt.datetime.fromtimestamp(float(s), core.TZ)
    s = str(s or "").strip().replace("\u202f", " ").replace("\u00a0", " ")
    s = s.splitlines()[0].strip() if s else s  # a whole sample sends start and end dates; use the start
    if not s:
        return dt.datetime.now(core.TZ)
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        t = None
        for f in _DATE_FORMATS:
            try:
                t = dt.datetime.strptime(s, f)
                break
            except ValueError:
                continue
        if t is None:
            raise ValueError(f"couldn't read the date '{s}'. In the Shortcut, use Format Date > ISO 8601")
    return t if t.tzinfo else t.replace(tzinfo=core.TZ)


def _load():
    try:
        with open(FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"samples": {}}


def _to_kg(value, unit):
    import re
    m = re.search(r"\d+(?:\.\d+)?", str(value).replace(",", ""))
    if not m:
        raise ValueError(f"couldn't read a weight from '{value}'")
    v = float(m.group())
    u = (unit or UNIT).lower().strip()
    kg = v / LB_PER_KG if u.startswith("lb") or u == "pounds" else v
    if not 20 <= kg <= 350:
        raise ValueError(f"{value} {unit or UNIT} doesn't look like a body weight")
    return kg


def _show(kg):
    return kg * LB_PER_KG if UNIT == "lb" else kg


def add(body):
    """Accepts one sample {value, unit, date} or {"samples": [...]}. Repeats are ignored."""
    items = body.get("samples") if isinstance(body.get("samples"), list) else [body]
    added = 0
    lines = []
    with _lock:
        d = _load()
        for it in items:
            kg = _to_kg(it.get("value", it.get("weight")), it.get("unit"))
            t = _parse_date(it.get("date"))
            key = t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M")
            if key not in d["samples"]:
                added += 1
            d["samples"][key] = round(kg, 3)
            lines.append(f"PiHealthWeight weight_kg={kg:.3f} {int(t.timestamp())}")
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(FILE + ".tmp", "w") as f:
            json.dump(d, f)
        os.replace(FILE + ".tmp", FILE)
    try:
        core.influx_write(lines)
    except Exception as e:  # noqa: BLE001
        core.log(f"weight write to InfluxDB failed: {e}")
    v = view(90)
    last = v.get("trend_now")
    msg = f"{added} new weigh-in{'s' if added != 1 else ''} saved" if len(items) > 1 else (
        "Weigh-in saved" if added else "Already had that weigh-in")
    if last:
        msg += f" · trend {last} {UNIT}"
    return {"ok": True, "added": added, "toast": msg}


def daily():
    """{date: kg}, using the first weigh-in of each day (usually the morning one)."""
    out, first = {}, {}
    for key, kg in _load()["samples"].items():
        t = dt.datetime.strptime(key, "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc).astimezone(core.TZ)
        day = t.date()
        if day not in first or t < first[day]:
            first[day], out[day] = t, kg
    return dict(sorted(out.items()))


def trend_series():
    """[(date, kg weighed or None, trend kg)] for every day from the first weigh-in to today."""
    d = daily()
    if not d:
        return []
    day, end = min(d), dt.datetime.now(core.TZ).date()
    tr, out = None, []
    while day <= end:
        w = d.get(day)
        if w is not None:
            tr = w if tr is None else tr + SMOOTH * (w - tr)
        out.append((day, w, tr))
        day += dt.timedelta(days=1)
    return out


def view(days=90):
    s = trend_series()
    if not s:
        return {"empty": True, "unit": UNIT}
    today = s[-1][0]
    shown = [r for r in s if r[0] > today - dt.timedelta(days=days)]

    def at(n):  # trend n days ago
        tgt = today - dt.timedelta(days=n)
        prior = [r for r in s if r[0] <= tgt]
        return prior[-1][2] if prior and prior[0][0] <= tgt else None

    now_t = s[-1][2]
    ch7, ch30 = at(7), at(30)
    weighed = [r for r in s if r[1] is not None]
    last = weighed[-1]
    r1 = lambda kg: round(_show(kg), 1)  # noqa: E731
    week_rate = (now_t - ch30) / 30 * 7 if ch30 is not None else ((now_t - ch7) if ch7 is not None else None)
    return {
        "unit": UNIT,
        "points": [{"date": r[0].isoformat(), "w": r1(r[1]) if r[1] is not None else None, "t": r1(r[2])} for r in shown],
        "trend_now": r1(now_t),
        "change_7": round(_show(now_t) - _show(ch7), 1) if ch7 is not None else None,
        "change_30": round(_show(now_t) - _show(ch30), 1) if ch30 is not None else None,
        "per_week": round(_show(week_rate), 2) if week_rate is not None else None,
        "last": {"date": last[0].isoformat(), "label": f"{last[0]:%a %b %-d}", "value": r1(last[1])},
        "count_30": sum(1 for r in weighed if r[0] > today - dt.timedelta(days=30)),
        "days": days,
    }


def month_change(start, end):
    """Trend change between two dates (for the monthly report), in display units."""
    s = {r[0]: r[2] for r in trend_series()}
    if not s:
        return None
    a = next((s[d] for d in sorted(s) if d >= start), None)
    b = next((s[d] for d in sorted(s, reverse=True) if d <= end), None)
    if a is None or b is None:
        return None
    return {"start": round(_show(a), 1), "end": round(_show(b), 1), "change": round(_show(b) - _show(a), 1)}
