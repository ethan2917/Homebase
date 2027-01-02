#!/usr/bin/env python3
"""
Homebase - a self-hosted bedside hub for your health, habits, music and money,
built on a Garmin-Grafana setup (InfluxDB 1.x). Serves the touch screen (/hub),
the phone page (/m), push notifications through ntfy and the weekly reports.

Usage (inside the container):
  python homebase.py              # run forever: scheduler + report web server
  python homebase.py --discover   # list what's in your InfluxDB and which metrics were found
  python homebase.py --morning-now [--dry-run]
  python homebase.py --weekly-now  [--dry-run]
  python homebase.py --wrapped-now [YEAR] [--dry-run]
  python homebase.py --today      # print the widget feed (today.json)
  python homebase.py --data-age   # how old the newest Garmin data is
  python homebase.py --brief      # print the spoken wake-up brief
  python homebase.py --garmin-login   # one-time Garmin sign-in for water syncing
  python homebase.py --stale-check [--dry-run]  # run the stale-data check now
"""

import datetime as dt
import html
import json
import math
import os
import re
import statistics
import sys
import threading
import time
import urllib.parse
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

# --------------------------------------------------------------------------
# Settings (starting values from .env; the Settings screen overrides them)
# --------------------------------------------------------------------------
def _load_local_env():
    """Read local.env next to this file (KEY=value lines). It holds your own settings so updates
    from GitHub never overwrite them. Real environment variables still win."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "local.env")
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except OSError:
        pass


_load_local_env()

INFLUX_URL = os.getenv("INFLUX_URL", "http://influxdb:8086").rstrip("/")
INFLUX_DB = os.getenv("INFLUX_DB", "GarminStats")
INFLUX_USER = os.getenv("INFLUX_USER", "")
INFLUX_PASS = os.getenv("INFLUX_PASS", "")
NTFY_SERVER = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "")
TZ_NAME = os.getenv("TZ", "UTC")
TZ = ZoneInfo(TZ_NAME)
SLEEP_GOAL_H = float(os.getenv("SLEEP_GOAL_HOURS", "8"))
MORNING_START = int(os.getenv("MORNING_START_HOUR", "5"))
MORNING_END = int(os.getenv("MORNING_END_HOUR", "12"))
WEEKLY_DAY = int(os.getenv("WEEKLY_DAY", "6"))  # 0=Mon ... 6=Sun
WEEKLY_HOUR = int(os.getenv("WEEKLY_HOUR", "18"))
REPORT_DIR = os.getenv("REPORT_DIR", "/app/reports")
REPORT_URL = os.getenv("REPORT_URL", "").rstrip("/")
PORT = int(os.getenv("PORT", "8095"))
CHECK_EVERY_S = int(os.getenv("CHECK_EVERY_SECONDS", "300"))
STALE_HOURS = float(os.getenv("STALE_HOURS", "12"))
BRIEF_DAYS = {int(x) for x in os.getenv("BRIEF_DAYS", "0,1,2,3,4").split(",") if x.strip()}  # 0=Mon
WEATHER_LAT = os.getenv("WEATHER_LAT", "40.71")    # New York until you set yours in Settings
WEATHER_LON = os.getenv("WEATHER_LON", "-74.01")
WEATHER_PLACE = os.getenv("WEATHER_PLACE", "New York")
TEMP_UNIT = "C" if os.getenv("TEMP_UNIT", "F").strip().upper().startswith("C") else "F"
BRIEF_QUOTE = os.getenv("BRIEF_QUOTE", "on") != "off"
QUIET_START = int(os.getenv("QUIET_START_HOUR", "22"))  # no stale alerts from 10pm...
QUIET_END = int(os.getenv("QUIET_END_HOUR", "8"))       # ...until 8am
STATE_FILE = os.path.join(REPORT_DIR, "state.json")

DRY_RUN = "--dry-run" in sys.argv

# Logical metric -> candidate (measurement, field, aggregation) in priority order.
# The first candidate that has data in your database is used.
METRICS = {
    "sleep_seconds": [("SleepSummary", "sleepTimeSeconds", "last"),
                      ("DailyStats", "sleepingSeconds", "last")],
    "sleep_score": [("SleepSummary", "sleepScore", "last")],
    "deep_seconds": [("SleepSummary", "deepSleepSeconds", "last")],
    "rem_seconds": [("SleepSummary", "remSleepSeconds", "last")],
    "hrv": [("SleepSummary", "avgOvernightHrv", "last"),
            ("HRV_Intraday", "hrvValue", "mean")],
    "rhr": [("DailyStats", "restingHeartRate", "last"),
            ("SleepSummary", "restingHeartRate", "last")],
    "bb_wake": [("DailyStats", "bodyBatteryAtWakeTime", "last")],
    "bb_now": [("DailyStats", "bodyBatteryMostRecentValue", "last"),
               ("BodyBatteryIntraday", "BodyBatteryLevel", "last")],
    "stress": [("DailyStats", "averageStressLevel", "last")],
    "steps": [("DailyStats", "totalSteps", "last")],
    "garmin_readiness": [("TrainingReadiness", "score", "last")],
    # fitness numbers for Trends > Fitness (each tried in order; missing ones are skipped)
    "vo2max": [("VO2_Max", "VO2_max_value", "last"), ("MaxMetrics", "vo2MaxPreciseValue", "last"),
               ("MaxMetrics", "vo2MaxValue", "last"), ("VO2Max", "vo2MaxValue", "last")],
    "vo2max_cycling": [("VO2_Max", "VO2_max_value_cycling", "last")],
    "load_acute": [("TrainingStatus", "dailyTrainingLoadAcute", "last"), ("TrainingStatus", "acuteTrainingLoad", "last"),
                   ("TrainingLoad", "acuteLoad", "last")],
    "load_chronic": [("TrainingStatus", "dailyTrainingLoadChronic", "last"), ("TrainingStatus", "chronicTrainingLoad", "last"),
                     ("TrainingLoad", "chronicLoad", "last")],
    "race_5k": [("RacePredictions", "time5K", "last")],
    "race_10k": [("RacePredictions", "time10K", "last")],
    "race_half": [("RacePredictions", "timeHalfMarathon", "last")],
    "race_marathon": [("RacePredictions", "timeMarathon", "last")],
    "fitness_age": [("FitnessAge", "fitnessAge", "last")],
    "endurance": [("EnduranceScore", "overallScore", "last")],
    "hill": [("HillScore", "overallScore", "last")],
    "spo2": [("DailyStats", "averageSpo2", "last")],
    "respiration": [("DailyStats", "avgWakingRespirationValue", "last"), ("BreathingRateIntraday", "BreathingRate", "mean")],
    "fitness_age_best": [("FitnessAge", "achievableFitnessAge", "last")],
    "age_real": [("FitnessAge", "chronologicalAge", "last")],
}

LABELS = {
    "sleep_seconds": "Sleep", "sleep_score": "Sleep score", "hrv": "HRV",
    "rhr": "Resting HR", "bb_wake": "Body Battery at wake", "bb_now": "Body Battery now", "stress": "Avg stress",
    "steps": "Steps", "deep_seconds": "Deep sleep", "rem_seconds": "REM sleep",
    "garmin_readiness": "Garmin Training Readiness",
}


def log(msg):
    print(f"{dt.datetime.now(TZ):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


# --------------------------------------------------------------------------
# InfluxDB
# --------------------------------------------------------------------------
def q(query):
    params = {"db": INFLUX_DB, "q": query, "epoch": "s"}
    if INFLUX_USER:
        params["u"] = INFLUX_USER
        params["p"] = INFLUX_PASS
    url = f"{INFLUX_URL}/query?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=30) as r:
        payload = json.loads(r.read().decode())
    if payload.get("error"):
        raise RuntimeError(payload["error"])
    res = (payload.get("results") or [{}])[0]
    if res.get("error"):
        raise RuntimeError(res["error"])
    return res.get("series", [])


def influx_write(lines):
    """Write line-protocol points (second precision) to InfluxDB."""
    params = {"db": INFLUX_DB, "precision": "s"}
    if INFLUX_USER:
        params["u"] = INFLUX_USER
        params["p"] = INFLUX_PASS
    req = urllib.request.Request(f"{INFLUX_URL}/write?{urllib.parse.urlencode(params)}",
                                 data="\n".join(lines).encode(), method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def save_readiness(entries):
    """Store readiness scores as PiHealth,readiness=<score> at local midnight (idempotent)."""
    lines = []
    for e in entries:
        d = dt.date.fromisoformat(e["date"])
        ts = int(dt.datetime.combine(d, dt.time(), TZ).timestamp())
        lines.append(f"PiHealth readiness={int(e['score'])}i {ts}")
    if lines and not DRY_RUN:
        influx_write(lines)


def rows(series):
    for s in series:
        cols = s["columns"]
        for v in s.get("values", []):
            yield dict(zip(cols, v))


_resolved = {}


def resolve(metric):
    """Find which measurement/field holds this metric in your database."""
    if metric in _resolved:
        return _resolved[metric]
    found = None
    for m, f, agg in METRICS[metric]:
        try:
            s = q(f'SELECT last("{f}") AS v FROM "{m}" WHERE time > now() - 400d')
            if any(r.get("v") is not None for r in rows(s)):
                found = (m, f, agg)
                break
        except Exception as e:  # noqa: BLE001
            log(f"lookup {m}.{f} failed: {e}")
    _resolved[metric] = found
    return found


def valid(metric, v):
    if v is None:
        return False
    try:
        v = float(v)
    except (TypeError, ValueError):
        return False
    return v > 0  # Garmin uses 0 / negative numbers for "not measured"


def latest(metric, hours=24):
    """(timestamp, value) of the most recent point within `hours`, or None."""
    c = resolve(metric)
    if not c:
        return None
    m, f, _ = c
    s = q(f'SELECT "{f}" AS v FROM "{m}" WHERE time > now() - {int(hours)}h '
          f'ORDER BY time DESC LIMIT 20')
    for r in rows(s):
        if valid(metric, r.get("v")):
            return int(r["time"]), float(r["v"])
    return None


def daily_range(metric, start_date, end_date):
    """{local date: value} from start_date to end_date (inclusive)."""
    c = resolve(metric)
    if not c:
        return {}
    m, f, agg = c
    t0 = int(dt.datetime.combine(start_date, dt.time(), TZ).timestamp())
    t1 = int(dt.datetime.combine(end_date + dt.timedelta(days=1), dt.time(), TZ).timestamp())
    s = q(f'SELECT {agg}("{f}") AS v FROM "{m}" WHERE time >= {t0}s AND time < {t1}s '
          f"GROUP BY time(1d) fill(none) tz('{TZ_NAME}')")
    out = {}
    for r in rows(s):
        if valid(metric, r.get("v")):
            out[dt.datetime.fromtimestamp(int(r["time"]), TZ).date()] = float(r["v"])
    return out


def daily(metric, days):
    """{local date: value} for the last `days` days (including today)."""
    today = dt.datetime.now(TZ).date()
    return daily_range(metric, today - dt.timedelta(days=int(days)), today)


def activities(start_date, end_date):
    """Activities from start_date to end_date (inclusive, local dates)."""
    t0 = int(dt.datetime.combine(start_date, dt.time(), TZ).timestamp())
    t1 = int(dt.datetime.combine(end_date + dt.timedelta(days=1), dt.time(), TZ).timestamp())
    try:
        s = q(f'SELECT * FROM "ActivitySummary" WHERE time >= {t0}s AND time < {t1}s')
    except Exception as e:  # noqa: BLE001
        log(f"activities query failed: {e}")
        return []
    out, seen = [], set()
    for r in rows(s):
        name = r.get("activityName")
        if not name or str(name).upper() == "END":
            continue
        dur = next((r[k] for k in ("elapsedDuration", "movingDuration", "duration")
                    if r.get(k) not in (None, "")), None)
        key = (r["time"], name)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "time": int(r["time"]),
            "name": str(name),
            "type": str(r.get("activityType") or ""),
            "seconds": float(dur) if dur not in (None, "") else 0.0,
            "meters": float(r.get("distance") or 0.0),
            "load": next((float(r[k]) for k in ("activityTrainingLoad", "trainingLoad", "training_load")
                          if r.get(k) not in (None, "")), None),
        })
    return sorted(out, key=lambda a: a["time"])


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def fmt_dur(seconds):
    if seconds is None:
        return "-"
    m = int(round(seconds / 60))
    if m < 60:
        return f"{m}m"
    return f"{m // 60}h {m % 60:02d}m"


def mean(vals):
    vals = [v for v in vals if v is not None]
    return statistics.fmean(vals) if vals else None


def clamp(x, lo=0, hi=100):
    return max(lo, min(hi, x))


def baseline(series, before):
    vals = [v for d, v in series.items() if d < before]
    if len(vals) < 5:
        return None, None
    return statistics.fmean(vals), statistics.pstdev(vals)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(REPORT_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)


PUBLIC_URL = os.getenv("REPORT_URL", "").rstrip("/")


def notify(title, message, tags=None, priority=3, click=None, actions=None, kind=None):
    """Send to the phone. Returns True if it got out, False if that kind is off or nothing is set up
    to receive it. Raises if ntfy can't be reached and no device got it another way."""
    if kind:
        try:
            import settings
            if not settings.alert_on(kind):
                log(f"skipped ({kind} alerts are off): {title}")
                return False
        except Exception:  # noqa: BLE001
            pass
    via = "both"
    try:
        import settings
        via = settings.get().get("alerts_via", "both")
    except Exception:  # noqa: BLE001
        pass
    pushed = 0
    if not DRY_RUN and via in ("both", "app"):
        try:
            import webpush
            local = click.replace(PUBLIC_URL, "") if click and PUBLIC_URL and click.startswith(PUBLIC_URL) else None
            pushed = webpush.send(title, message, url=local or "/m", priority=priority,
                                  actions=webpush.actions_from_ntfy(actions), tag=kind)
            if pushed:
                log(f"pushed to {pushed} device(s): {title}")
        except Exception as e:  # noqa: BLE001
            log(f"web push error: {e}")
    if via == "app" and pushed:
        return True
    if DRY_RUN or not NTFY_TOPIC:
        if pushed:
            return True
        print(f"\n--- notification (not sent{'' if NTFY_TOPIC else ': NTFY_TOPIC not set'}) ---")
        print(title)
        print(message)
        if click:
            print(f"[link] {click}")
        print("---\n")
        return False
    body = {"topic": NTFY_TOPIC, "title": title, "message": message,
            "tags": tags or [], "priority": priority}
    if click:
        body["click"] = click
    if actions:
        body["actions"] = actions[:3]
    req = urllib.request.Request(NTFY_SERVER, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()
    except OSError as e:
        if not pushed:
            raise
        log(f"ntfy error: {e} (the app got it): {title}")
        return True
    log(f"sent: {title}")
    return True


# --------------------------------------------------------------------------
# Morning readiness
# --------------------------------------------------------------------------
def build_readiness():
    today = dt.datetime.now(TZ).date()
    yesterday = today - dt.timedelta(days=1)

    sleep_s = latest("sleep_seconds", 18)
    sleep_score = latest("sleep_score", 18)
    hrv = latest("hrv", 18)
    rhr = latest("rhr", 24)
    bb = latest("bb_wake", 24)
    garmin_ready = latest("garmin_readiness", 18)

    d_sleep = daily("sleep_seconds", 32)
    d_hrv = daily("hrv", 32)
    d_rhr = daily("rhr", 32)

    parts, lines, flags = [], [], []

    # Sleep (35%)
    if sleep_score or sleep_s:
        if sleep_score:
            s_val = sleep_score[1]
        else:
            s_val = clamp(sleep_s[1] / 3600 / SLEEP_GOAL_H * 100)
        parts.append((s_val, 0.35))
        txt = f"Sleep {fmt_dur(sleep_s[1]) if sleep_s else '-'}"
        if sleep_score:
            txt += f" (score {sleep_score[1]:.0f})"
        lines.append(txt)

    # HRV vs personal baseline (30%)
    if hrv:
        mu, sd = baseline(d_hrv, today)
        if mu:
            sd = max(sd, 0.05 * mu)
            z = (hrv[1] - mu) / sd
            parts.append((clamp(70 + 20 * z), 0.30))
            pct = (hrv[1] - mu) / mu * 100
            lines.append(f"HRV {hrv[1]:.0f} ms ({pct:+.0f}% vs 30-day avg)")
        else:
            lines.append(f"HRV {hrv[1]:.0f} ms (building baseline)")

    # Resting HR vs baseline, lower is better (20%)
    if rhr:
        mu, sd = baseline(d_rhr, today)
        if mu:
            sd = max(sd, 1.5)
            z = (mu - rhr[1]) / sd
            parts.append((clamp(70 + 20 * z), 0.20))
            lines.append(f"Resting HR {rhr[1]:.0f} bpm ({rhr[1] - mu:+.0f} vs avg)")
        else:
            lines.append(f"Resting HR {rhr[1]:.0f} bpm")

    # Body Battery at wake (15%)
    if bb:
        parts.append((clamp(bb[1]), 0.15))
        lines.append(f"Body Battery at wake {bb[1]:.0f}")

    if garmin_ready:
        lines.append(f"Garmin Training Readiness {garmin_ready[1]:.0f}")

    if not parts:
        return None

    total_w = sum(w for _, w in parts)
    score = round(sum(v * w for v, w in parts) / total_w)

    # Early warning: RHR up and HRV down two days running
    mu_r, _ = baseline(d_rhr, yesterday)
    mu_h, _ = baseline(d_hrv, yesterday)
    if mu_r and mu_h:
        def strained(day):
            return (d_rhr.get(day, 0) >= mu_r + 5 and 0 < d_hrv.get(day, 1e9) <= mu_h * 0.9)
        if strained(today) and strained(yesterday):
            flags.append("Resting HR up and HRV down 2 days running. "
                         "Possible illness or overreaching - consider rest.")
            score = min(score, 45)

    # Very short night: cap the verdict at "Keep it easy"
    if sleep_s and sleep_s[1] / 3600 < 5.5 and score >= 65:
        score = 64
        flags.append(f"Short night ({fmt_dur(sleep_s[1])}). Capped at an easy day "
                     f"even though your other numbers look good.")

    # Sleep debt: last 3 nights well under goal
    last3 = [d_sleep.get(today - dt.timedelta(days=i)) for i in range(3)]
    last3 = [v for v in last3 if v]
    if len(last3) == 3 and mean(last3) / 3600 < SLEEP_GOAL_H - 1:
        flags.append(f"Sleep debt: averaging {fmt_dur(mean(last3))} over 3 nights "
                     f"(goal {SLEEP_GOAL_H:g}h). Aim for an earlier night.")

    if score >= 80:
        verdict, tag = "Go hard", "muscle"
    elif score >= 65:
        verdict, tag = "Train as planned", "white_check_mark"
    elif score >= 50:
        verdict, tag = "Keep it easy", "turtle"
    else:
        verdict, tag = "Recovery day", "zzz"

    return {"date": today.isoformat(), "score": score, "verdict": verdict,
            "tag": tag, "lines": lines, "flags": flags,
            "sleep_ts": sleep_s[0] if sleep_s else (sleep_score[0] if sleep_score else None)}


def send_morning(r):
    msg = "\n".join(r["lines"])
    if r["flags"]:
        msg += "\n\n" + "\n".join(f"⚠️ {f}" for f in r["flags"])
    tags = [r["tag"]] + (["warning"] if r["flags"] else [])
    notify(f"Readiness {r['score']} · {r['verdict']}", msg, tags=tags, kind="morning",
           priority=4 if r["flags"] else 3)


def morning_check(state, force=False):
    now = dt.datetime.now(TZ)
    today = now.date().isoformat()
    if not force:
        if state.get("last_morning") == today:
            return
        if not (MORNING_START <= now.hour < MORNING_END):
            return
        newest = latest("sleep_seconds", 18) or latest("sleep_score", 18)
        if not newest or newest[0] == state.get("last_sleep_ts"):
            return  # last night's sleep hasn't synced yet
    r = build_readiness()
    if not r:
        log("morning: no data yet")
        return
    send_morning(r)
    if not DRY_RUN:
        state["last_morning"] = today
        state["last_sleep_ts"] = r["sleep_ts"]
        hist = [h for h in state.get("readiness", []) if h["date"] != today]
        hist.append({"date": today, "score": r["score"], "flags": r["flags"]})
        state["readiness"] = hist[-400:]
        save_state(state)
        try:
            save_readiness([{"date": today, "score": r["score"]}])
        except Exception as e:  # noqa: BLE001
            log(f"could not save readiness to InfluxDB: {e}")


# --------------------------------------------------------------------------
# Weekly report
# --------------------------------------------------------------------------
# metric, label, formatter, higher_is_better
WEEK_TILES = [
    ("sleep_seconds", "Avg sleep", fmt_dur, True),
    ("sleep_score", "Sleep score", lambda v: f"{v:.0f}", True),
    ("hrv", "HRV", lambda v: f"{v:.0f} ms", True),
    ("rhr", "Resting HR", lambda v: f"{v:.0f} bpm", False),
    ("stress", "Avg stress", lambda v: f"{v:.0f}", False),
    ("steps", "Steps per day", lambda v: f"{v:,.0f}", True),
    ("bb_wake", "Body Battery at wake", lambda v: f"{v:.0f}", True),
]


def delta_html(cur, prev, higher_better, kind):
    if cur is None or prev is None or prev == 0:
        return '<div class="delta muted">no data last week</div>'
    diff = cur - prev
    if kind == "sleep_seconds":
        mins = round(diff / 60)
        txt = f"{abs(mins)} min"
        tiny = abs(mins) < 5
    elif kind == "pct":
        pct = diff / prev * 100
        txt = f"{abs(pct):.0f}%"
        tiny = abs(pct) < 2
    else:
        txt = f"{abs(diff):,.0f}"
        tiny = abs(diff) < 1
    if tiny:
        return '<div class="delta muted">→ same as last week</div>'
    up = diff > 0
    good = up == higher_better
    arrow = "▲" if up else "▼"
    word = "better" if good else "worse"
    return (f'<div class="delta {"good" if good else "bad"}">{arrow} {txt} '
            f'<span class="muted">vs last week · {word}</span></div>')


def nice_step(top, target=4):
    raw = max(top, 1e-9) / target
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def vbars(labels, values, tips, aria, tick_fmt, value_fmt, goal=None, goal_label="",
          step=None, w=340, h=170):
    """Single-series vertical bar chart (SVG) with hover/tap tooltips.
    Only the highest and lowest bars get direct labels."""
    pad_l, pad_b, pad_t = 34, 22, 16
    present = [v for v in values if v]
    top = max(present + [goal or 0]) if present else (goal or 1)
    step = step or nice_step(top)
    top = math.ceil(top * 1.08 / step) * step
    plot_h = h - pad_b - pad_t
    slot = (w - pad_l) / len(labels)
    bar_w = min(26, slot * 0.6)

    def y(v):
        return pad_t + plot_h - v / top * plot_h

    hi = max(present) if present else None
    lo = min(present) if present else None
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="{html.escape(aria)}">']
    t = 0
    while t <= top + 1e-9:
        out.append(f'<line x1="{pad_l}" x2="{w}" y1="{y(t):.1f}" y2="{y(t):.1f}" class="grid"/>'
                   f'<text x="{pad_l - 6}" y="{y(t) + 3:.1f}" class="tick" text-anchor="end">'
                   f'{tick_fmt(t)}</text>')
        t += step
    if goal:
        gy = y(goal)
        out.append(f'<line x1="{pad_l}" x2="{w}" y1="{gy:.1f}" y2="{gy:.1f}" class="goal"/>'
                   f'<text x="{w}" y="{gy - 4:.1f}" class="tick" text-anchor="end">{goal_label}</text>')
    for i, (lab, v, tip) in enumerate(zip(labels, values, tips)):
        cx = pad_l + slot * i + slot / 2
        out.append(f'<text x="{cx:.1f}" y="{h - 6}" class="tick" text-anchor="middle">{lab}</text>')
        if not v:
            continue
        top_y, base = y(v), y(0)
        r = min(4, (base - top_y) / 2, bar_w / 2)
        x0 = cx - bar_w / 2
        path = (f"M{x0:.1f},{base:.1f} V{top_y + r:.1f} "
                f"Q{x0:.1f},{top_y:.1f} {x0 + r:.1f},{top_y:.1f} "
                f"H{x0 + bar_w - r:.1f} Q{x0 + bar_w:.1f},{top_y:.1f} {x0 + bar_w:.1f},{top_y + r:.1f} "
                f"V{base:.1f} Z")
        out.append(f'<g class="hit" data-tip="{html.escape(tip)}">'
                   f'<rect x="{cx - slot / 2:.1f}" y="{pad_t}" width="{slot:.1f}" '
                   f'height="{plot_h}" fill="transparent"/><path d="{path}" class="bar"/></g>')
        if v in (hi, lo) and hi != lo:
            out.append(f'<text x="{cx:.1f}" y="{top_y - 5:.1f}" class="dlabel" '
                       f'text-anchor="middle">{value_fmt(v)}</text>')
    out.append("</svg>")
    return "".join(out)


def sleep_chart(days, d_sleep):
    hrs = [d_sleep[d] / 3600 if d in d_sleep else None for d in days]
    tips = [f"{d:%a %b %-d}: {fmt_dur(d_sleep[d])}" if d in d_sleep else "" for d in days]
    return vbars([f"{d:%a}" for d in days], hrs, tips, "Hours of sleep per night this week",
                 tick_fmt=lambda t: f"{t:g}h", value_fmt=lambda v: fmt_dur(v * 3600),
                 goal=SLEEP_GOAL_H, goal_label=f"goal {SLEEP_GOAL_H:g}h", step=2)


def build_weekly(state):
    today = dt.datetime.now(TZ).date()
    days = [today - dt.timedelta(days=6 - i) for i in range(7)]
    prev_days = [d - dt.timedelta(days=7) for d in days]

    data = {m: daily(m, 15) for m, *_ in WEEK_TILES}
    data["sleep_score"] = data.get("sleep_score", {})

    def avg(metric, ds):
        return mean([data[metric].get(d) for d in ds])

    acts = activities(days[0], today)
    prev_acts = activities(prev_days[0], prev_days[-1])
    act_s = sum(a["seconds"] for a in acts)
    prev_act_s = sum(a["seconds"] for a in prev_acts)
    act_km = sum(a["meters"] for a in acts) / 1000

    readiness = {h["date"]: h["score"] for h in state.get("readiness", [])}
    r_this = mean([readiness.get(d.isoformat()) for d in days])
    r_prev = mean([readiness.get(d.isoformat()) for d in prev_days])

    # Hero: average sleep
    sleep_avg = avg("sleep_seconds", days)
    sleep_prev = avg("sleep_seconds", prev_days)

    tiles = []
    if r_this is not None:
        tiles.append(("Avg readiness", f"{r_this:.0f}",
                      delta_html(r_this, r_prev, True, "abs")))
    for m, label, f, hib in WEEK_TILES[1:]:
        cur, prev = avg(m, days), avg(m, prev_days)
        if cur is None:
            continue
        kind = "pct" if m in ("steps", "hrv") else "abs"
        tiles.append((label, f(cur), delta_html(cur, prev, hib, kind)))
    tiles.append(("Active time", fmt_dur(act_s) if acts else "0m",
                  delta_html(act_s, prev_act_s, True, "sleep_seconds")
                  if prev_acts else '<div class="delta muted">no activities last week</div>'))

    # Highlights + watch-outs
    wins, watch = [], []
    ds = data["sleep_seconds"]
    if ds:
        best = max((d for d in days if d in ds), key=lambda d: ds[d], default=None)
        if best:
            wins.append(f"Longest sleep: {fmt_dur(ds[best])} on {best:%A}")
    if data["hrv"]:
        dh = data["hrv"]
        best = max((d for d in days if d in dh), key=lambda d: dh[d], default=None)
        if best:
            wins.append(f"Highest HRV: {dh[best]:.0f} ms on {best:%A}")
    if data["steps"]:
        dst = data["steps"]
        best = max((d for d in days if d in dst), key=lambda d: dst[d], default=None)
        if best:
            wins.append(f"Most steps: {dst[best]:,.0f} on {best:%A}")
    if acts:
        wins.append(f"{len(acts)} activit{'y' if len(acts) == 1 else 'ies'}"
                    + (f", {act_km:.1f} km total" if act_km else ""))
    if sleep_avg and sleep_avg / 3600 < SLEEP_GOAL_H - 0.5:
        watch.append(f"Average sleep is {fmt_dur(SLEEP_GOAL_H * 3600 - sleep_avg)} "
                     f"short of your {SLEEP_GOAL_H:g}h goal")
    rhr_c, rhr_p = avg("rhr", days), avg("rhr", prev_days)
    if rhr_c and rhr_p and rhr_c - rhr_p >= 2:
        watch.append(f"Resting HR up {rhr_c - rhr_p:.0f} bpm from last week")
    hrv_c, hrv_p = avg("hrv", days), avg("hrv", prev_days)
    if hrv_c and hrv_p and (hrv_c - hrv_p) / hrv_p <= -0.05:
        watch.append(f"HRV down {abs(hrv_c - hrv_p) / hrv_p * 100:.0f}% from last week")
    st_c, st_p = avg("stress", days), avg("stress", prev_days)
    if st_c and st_p and st_c - st_p >= 5:
        watch.append(f"Average stress up {st_c - st_p:.0f} points")

    # Daily table
    def cell(m, d, f):
        v = data.get(m, {}).get(d)
        return f(v) if v is not None else "-"

    trs = []
    for d in days:
        trs.append(
            f"<tr><td>{d:%a %-d}</td>"
            f"<td>{cell('sleep_seconds', d, fmt_dur)}</td>"
            f"<td>{cell('sleep_score', d, lambda v: f'{v:.0f}')}</td>"
            f"<td>{cell('hrv', d, lambda v: f'{v:.0f}')}</td>"
            f"<td>{cell('rhr', d, lambda v: f'{v:.0f}')}</td>"
            f"<td>{cell('stress', d, lambda v: f'{v:.0f}')}</td>"
            f"<td>{cell('steps', d, lambda v: f'{v:,.0f}')}</td></tr>")

    def act_li(a):
        km = f" · {a['meters'] / 1000:.1f} km" if a["meters"] else ""
        day = dt.datetime.fromtimestamp(a["time"], TZ).strftime("%a")
        return (f"<li><span>{day}</span> {html.escape(a['name'])}"
                f"<span class='muted'> · {fmt_dur(a['seconds'])}{km}</span></li>")

    act_rows = "".join(act_li(a) for a in acts) or "<li class='muted'>No activities logged</li>"

    tile_html = "".join(
        f'<div class="tile"><div class="label">{html.escape(lbl)}</div>'
        f'<div class="value">{val}</div>{dl}</div>' for lbl, val, dl in tiles)

    def li(items, empty):
        return "".join(f"<li>{html.escape(i)}</li>" for i in items) or f"<li class='muted'>{empty}</li>"

    money_card, money_line = "", ""
    try:
        import money
        ms = money.weekly_summary(days)
    except Exception as e:  # noqa: BLE001
        log(f"weekly money section skipped: {e}")
        ms = {}
    if ms:
        parts = []
        if ms.get("this_week") is not None:
            tw, lw = ms["this_week"], ms.get("last_week")
            diff = "" if not lw else (f'<span class="delta {"bad" if tw > lw else "good"}"> '
                                      f'{"▲" if tw > lw else "▼"} ${abs(tw - lw):,.0f} vs last week</span>')
            parts.append(f'<div class="tile"><div class="label">Spent this week</div><div class="value">${tw:,.0f}</div>{diff}</div>')
            money_line = f"Spent ${tw:,.0f}" + (f" ({'up' if tw > lw else 'down'} ${abs(tw - lw):,.0f})" if lw else "")
        ren = ms.get("renewals") or []
        if ren:
            items = "".join(f"<li><span>{html.escape(r['name'])}</span><span class='muted'> · "
                            f"{dt.date.fromisoformat(r['next']):%a %b %-d} · {html.escape(r['symbol'])}{r['price']:.2f}</span></li>"
                            for r in ren)
            ren_html = f"<ul class='acts'>{items}</ul>"
        else:
            ren_html = "<ul><li class='muted'>Nothing renews next week</li></ul>"
        money_card = (f'<div class="card"><h2>Money</h2><div class="tiles" style="margin-bottom:10px">{"".join(parts)}</div>'
                      f'<div class="label" style="margin-bottom:4px">Renewing in the next 7 days</div>{ren_html}</div>')

    title = f"Week of {days[0]:%b %-d} – {days[-1]:%b %-d, %Y}"
    page = PAGE.format(
        title=html.escape(title),
        hero_value=fmt_dur(sleep_avg) if sleep_avg else "-",
        hero_delta=delta_html(sleep_avg, sleep_prev, True, "sleep_seconds"),
        tiles=tile_html,
        chart=sleep_chart(days, ds),
        wins=li(wins, "Not enough data yet"),
        watch=li(watch, "Nothing stands out - nice week"),
        acts=act_rows,
        rows="".join(trs),
        generated=f"{dt.datetime.now(TZ):%a %b %-d, %-I:%M %p}",
        script=TIP_SCRIPT,
    )

    if money_card:
        page = page.replace('<div class="card"><h2>Activities</h2>', money_card + '<div class="card"><h2>Activities</h2>', 1)
    os.makedirs(REPORT_DIR, exist_ok=True)
    fname = f"weekly-{today.isoformat()}.html"
    for name in (fname, "latest.html"):
        with open(os.path.join(REPORT_DIR, name), "w") as f:
            f.write(page)
    write_index()

    summary = [f"Avg sleep {fmt_dur(sleep_avg) if sleep_avg else '-'}"]
    if hrv_c:
        summary.append(f"HRV {hrv_c:.0f} ms")
    if rhr_c:
        summary.append(f"RHR {rhr_c:.0f}")
    if acts:
        summary.append(f"{len(acts)} activities, {fmt_dur(act_s)}")
    if money_line:
        summary.append(money_line)
    msg = " · ".join(summary)
    if watch:
        msg += "\nWatch: " + watch[0]
    return title, msg, fname


def write_index():
    names = os.listdir(REPORT_DIR)
    weekly = sorted((f for f in names if f.startswith("weekly-") and f.endswith(".html")), reverse=True)
    wrapped = sorted((f for f in names if f.startswith("wrapped-") and f.endswith(".html")), reverse=True)
    monthly = sorted((f for f in names if f.startswith("monthly-") and f.endswith(".html")), reverse=True)
    items = "".join(f'<li><a href="{f}">{f[8:12]} Garmin Wrapped</a></li>' for f in wrapped)
    items += "".join(f'<li><a href="{f}">{dt.date(int(f[8:12]), int(f[13:15]), 1):%B %Y} monthly report</a></li>'
                     for f in monthly)
    items += "".join(f'<li><a href="{f}">Week ending {f[7:17]}</a></li>' for f in weekly)
    with open(os.path.join(REPORT_DIR, "index.html"), "w") as fh:
        fh.write(INDEX.format(items=items or "<li>No reports yet</li>"))


def weekly_check(state, force=False):
    now = dt.datetime.now(TZ)
    today = now.date().isoformat()
    if not force:
        if now.weekday() != WEEKLY_DAY or now.hour < WEEKLY_HOUR:
            return
        if state.get("last_weekly") == today:
            return
    title, msg, fname = build_weekly(state)
    link = f"{REPORT_URL}/{fname}" if REPORT_URL else None
    notify(f"Weekly health report · {title}", msg, tags=["bar_chart"], click=link, kind="weekly")
    if not DRY_RUN:
        state["last_weekly"] = today
        save_state(state)


# --------------------------------------------------------------------------
# today.json - feed for the iPhone widget (and anything else)
# --------------------------------------------------------------------------
def build_today(state):
    now = dt.datetime.now(TZ)
    today = now.date()
    sleep_s = latest("sleep_seconds", 30)
    sleep_score = latest("sleep_score", 30)
    hrv = latest("hrv", 30)
    rhr = latest("rhr", 30)
    bb_now = latest("bb_now", 24)
    bb_wake = latest("bb_wake", 30)
    steps = latest("steps", 20)

    hrv_pct = rhr_delta = None
    if hrv:
        mu, _ = baseline(daily("hrv", 32), today)
        if mu:
            hrv_pct = round((hrv[1] - mu) / mu * 100)
    if rhr:
        mu, _ = baseline(daily("rhr", 32), today)
        if mu:
            rhr_delta = round(rhr[1] - mu)

    hist = state.get("readiness", [])
    ready = next((h for h in hist if h["date"] == today.isoformat()), None) or (hist[-1] if hist else None)
    readiness = None
    if ready:
        sc = ready["score"]
        verdict = ("Go hard" if sc >= 80 else "Train as planned" if sc >= 65
                   else "Keep it easy" if sc >= 50 else "Recovery day")
        readiness = {"score": sc, "verdict": verdict, "date": ready["date"],
                     "is_today": ready["date"] == today.isoformat()}

    steps_today = None
    if steps and dt.datetime.fromtimestamp(steps[0], TZ).date() == today:
        steps_today = int(steps[1])

    return {
        "updated": now.isoformat(timespec="seconds"),
        "updated_label": now.strftime("%-I:%M %p"),
        "readiness": readiness,
        "sleep": {"seconds": int(sleep_s[1]) if sleep_s else None,
                  "label": fmt_dur(sleep_s[1]) if sleep_s else None,
                  "score": int(sleep_score[1]) if sleep_score else None},
        "hrv": {"value": round(hrv[1]) if hrv else None, "pct_vs_avg": hrv_pct},
        "rhr": {"value": round(rhr[1]) if rhr else None, "vs_avg": rhr_delta},
        "body_battery": {"now": int(bb_now[1]) if bb_now else None,
                         "wake": int(bb_wake[1]) if bb_wake else None},
        "steps": {"today": steps_today, "goal": _goal_steps()},
        "water": _water_today(),
        "money": _money_today(),
        **_widget_extras(),
    }


def _widget_extras():
    """Small extras for the large widget: caffeine at bedtime, next event, streaks, vehicle."""
    out = {}
    try:
        import hub
        bed = hub.bedtime_info() or {}
        c = hub.caffeine_info(bed.get("iso")) or {}
        out["caffeine"] = {"now_mg": c.get("now_mg"), "bedtime_mg": c.get("bedtime_mg"),
                           "limit_mg": hub.CAFFEINE_BED_LIMIT, "bedtime": bed.get("label")}
    except Exception:  # noqa: BLE001
        pass
    try:
        import gcal
        nx = (gcal.agenda() or {}).get("next")
        if nx:
            out["next_event"] = {"title": nx.get("title"), "time": nx.get("time"), "day": nx.get("day")}
    except Exception:  # noqa: BLE001
        pass
    try:
        import trends
        p = trends.cached("pet", 600, trends.pet_view) or {}
        out["streaks"] = {"plant": p.get("stage_name"), "points": p.get("points"),
                          "list": [{"label": x.get("label"), "value": x.get("value")} for x in (p.get("streaks") or [])][:4]}
    except Exception:  # noqa: BLE001
        pass
    try:
        import hardcover
        if hardcover.enabled() and hardcover.current():
            b = hardcover.current()[0]
            out["reading"] = {"title": b["title"], "pct": b.get("pct"), "streak": hardcover.streak()}
    except Exception:  # noqa: BLE001
        pass
    try:
        import coach
        c = coach.summary()
        if c:
            n = c["next"]
            out["training"] = {"due_text": c["due_text"], "next": n and {
                "name": n["name"], "done_today": n["done_today"],
                "lifts": [{"name": x["name"], "beat": x["beat"]} for x in n["exercises"]]}}
    except Exception:  # noqa: BLE001
        pass
    try:
        import truck
        t = truck.view() or {}
        if t.get("ready") and t.get("next"):
            out["vehicle"] = {"name": t.get("name"), "what": t["next"].get("what"), "when": t["next"].get("when"),
                              "urgency": t["next"].get("urgency")}
    except Exception:  # noqa: BLE001
        pass
    return out


def _goal_steps():
    try:
        import trends
        return int(trends.GOAL_STEPS)
    except Exception:  # noqa: BLE001
        return None


def _water_today():
    """Water from the last Garmin read (refreshed by the screen and phone), no extra Garmin calls."""
    try:
        import garmin_water
        v = garmin_water._cache.get("v")
        if not v or not v.get("connected"):
            return None
        oz = (v.get("value_ml") or 0) / 29.5735
        goal = garmin_water.GOAL_ML / 29.5735
        return {"oz": round(oz), "goal_oz": round(goal), "pct": round(min(100, oz / goal * 100)) if goal else None}
    except Exception:  # noqa: BLE001
        return None


def _money_today():
    try:
        import money
        if not money.actual_ready():
            return None
        b = money.view().get("budget")
        if not b:
            return None
        return {"month": b["month"], "left": round(b["budgeted"] - b["spent"]), "spent": round(b["spent"]),
                "budgeted": round(b["budgeted"]), "pace_pct": b["month_pct"], "spent_pct": b["spent_pct"]}
    except Exception:  # noqa: BLE001
        return None


def write_today(state):
    data = build_today(state)
    os.makedirs(REPORT_DIR, exist_ok=True)
    tmp = os.path.join(REPORT_DIR, "today.json.tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, os.path.join(REPORT_DIR, "today.json"))
    return data


# --------------------------------------------------------------------------
# Garmin Wrapped - year in review
# --------------------------------------------------------------------------
def nice_type(t):
    t = (t or "other").replace("_", " ").strip()
    return t[:1].upper() + t[1:] if t else "Other"


def longest_streak(dates_ok):
    best = cur = 0
    prev = None
    for d in sorted(dates_ok):
        cur = cur + 1 if prev and (d - prev).days == 1 else 1
        best = max(best, cur)
        prev = d
    return best


def build_wrapped(year, state):
    today = dt.datetime.now(TZ).date()
    start = dt.date(year, 1, 1)
    end = min(dt.date(year, 12, 31), today)
    full_year = end == dt.date(year, 12, 31)

    d = {m: daily_range(m, start, end)
         for m in ("sleep_seconds", "sleep_score", "hrv", "rhr", "stress", "steps")}
    acts = activities(start, end)

    def first_last(series, n=30):
        ks = sorted(series)
        if len(ks) < n * 2:
            return None, None
        return mean([series[k] for k in ks[:n]]), mean([series[k] for k in ks[-n:]])

    stories = []  # (eyebrow, big, caption)

    # Activities
    act_s = sum(a["seconds"] for a in acts)
    act_km = sum(a["meters"] for a in acts) / 1000
    by_type = {}
    for a in acts:
        t = nice_type(a["type"])
        b = by_type.setdefault(t, {"n": 0, "s": 0.0, "m": 0.0})
        b["n"] += 1
        b["s"] += a["seconds"]
        b["m"] += a["meters"]
    months = [0.0] * 12
    for a in acts:
        months[dt.datetime.fromtimestamp(a["time"], TZ).month - 1] += a["seconds"]

    if acts:
        stories.append(("You moved", f"{act_s / 3600:,.0f} hours",
                        f"across {len(acts)} activities" + (f" and {act_km:,.0f} km" if act_km else "")))
        top_type = max(by_type.items(), key=lambda kv: kv[1]["s"])
        stories.append(("Your go-to", html.escape(top_type[0]),
                        f"{top_type[1]['n']} sessions · {fmt_dur(top_type[1]['s'])}"))
        best_m = max(range(12), key=lambda i: months[i])
        stories.append(("Most active month", dt.date(year, best_m + 1, 1).strftime("%B"),
                        f"{fmt_dur(months[best_m])} of activity"))
        far = max(acts, key=lambda a: a["meters"])
        long_ = max(acts, key=lambda a: a["seconds"])
        if far["meters"]:
            stories.append(("Farthest effort", f"{far['meters'] / 1000:.1f} km",
                            f"{html.escape(far['name'])} on "
                            f"{dt.datetime.fromtimestamp(far['time'], TZ):%b %-d}"))
        if long_ is not far:
            stories.append(("Longest session", fmt_dur(long_["seconds"]),
                            f"{html.escape(long_['name'])} on "
                            f"{dt.datetime.fromtimestamp(long_['time'], TZ):%b %-d}"))
        hours = [dt.datetime.fromtimestamp(a["time"], TZ).hour for a in acts]
        early = sum(h < 9 for h in hours)
        late = sum(h >= 17 for h in hours)
        if early / len(hours) >= 0.4:
            persona = ("Early bird", f"{early / len(hours) * 100:.0f}% of your workouts started before 9am")
        elif late / len(hours) >= 0.4:
            persona = ("Night owl", f"{late / len(hours) * 100:.0f}% of your workouts started after 5pm")
        else:
            persona = ("Anytime athlete", "You trained morning, noon and night")
        stories.append(("Your training personality", persona[0], persona[1]))

    # Steps
    st = d["steps"]
    if st:
        total = sum(st.values())
        best_day = max(st, key=st.get)
        k10 = sum(v >= 10000 for v in st.values())
        stories.append(("You walked", f"{total / 1e6:.2f}M steps" if total >= 1e6 else f"{total:,.0f} steps",
                        f"{total / len(st):,.0f} a day · {k10} days over 10K"))
        stories.append(("Biggest day", f"{st[best_day]:,.0f}", f"steps on {best_day:%A, %B %-d}"))

    # Sleep
    sl = d["sleep_seconds"]
    if sl:
        goal_nights = [k for k, v in sl.items() if v / 3600 >= SLEEP_GOAL_H]
        stories.append(("You slept", f"{sum(sl.values()) / 3600:,.0f} hours",
                        f"averaging {fmt_dur(mean(sl.values()))} a night"))
        stories.append(("Nights at your goal", f"{len(goal_nights)}",
                        f"of {len(sl)} hit {SLEEP_GOAL_H:g}h+ · best streak "
                        f"{longest_streak(goal_nights)} nights in a row"))
        sc = d["sleep_score"]
        if sc:
            best = max(sc, key=sc.get)
            stories.append(("Best night's sleep", f"{sc[best]:.0f}", f"sleep score on {best:%B %-d}"))

    # Recovery trends
    rhr, hrv = d["rhr"], d["hrv"]
    trend_lines = []
    if rhr:
        lo_day = min(rhr, key=rhr.get)
        stories.append(("Lowest resting heart rate", f"{rhr[lo_day]:.0f} bpm", f"on {lo_day:%B %-d}"))
        a, b = first_last(rhr)
        if a:
            trend_lines.append(f"Resting HR went from {a:.0f} to {b:.0f} bpm "
                               f"({b - a:+.0f}) between your first and last 30 days"
                               + (" - a sign of improving fitness." if b < a - 0.5 else "."))
    if hrv:
        a, b = first_last(hrv)
        if a:
            trend_lines.append(f"HRV moved from {a:.0f} to {b:.0f} ms ({(b - a) / a * 100:+.0f}%).")
        hi_day = max(hrv, key=hrv.get)
        trend_lines.append(f"Peak HRV: {hrv[hi_day]:.0f} ms on {hi_day:%B %-d}.")
    stx = d["stress"]
    if stx:
        by_m = {}
        for k, v in stx.items():
            by_m.setdefault(k.month, []).append(v)
        calm = min(by_m, key=lambda m: mean(by_m[m]))
        trend_lines.append(f"Calmest month: {dt.date(year, calm, 1):%B} "
                           f"(average stress {mean(by_m[calm]):.0f}).")

    ready = [h["score"] for h in state.get("readiness", []) if h["date"].startswith(str(year))]
    if len(ready) >= 7:
        trend_lines.append(f"Average morning readiness {mean(ready):.0f} · "
                           f"{sum(r >= 80 for r in ready)} go-hard days.")

    # Charts
    month_chart = ""
    if acts:
        labels = [dt.date(year, i + 1, 1).strftime("%b")[0] for i in range(12)]
        tips = [f"{dt.date(year, i + 1, 1):%B}: {fmt_dur(months[i])}" for i in range(12)]
        month_chart = vbars(labels, [m / 3600 for m in months], tips,
                            "Hours of activity per month",
                            tick_fmt=lambda t: f"{t:g}h", value_fmt=lambda v: f"{v:.0f}h")
    type_rows = ""
    if by_type:
        tops = sorted(by_type.items(), key=lambda kv: kv[1]["s"], reverse=True)[:6]
        mx = tops[0][1]["s"] or 1
        type_rows = "".join(
            f'<div class="hrow"><div class="hname">{html.escape(t)}</div>'
            f'<div class="htrack"><div class="hbar" style="width:{max(2, b["s"] / mx * 100):.0f}%"></div></div>'
            f'<div class="hval">{b["s"] / 3600:.0f}h · {b["n"]}</div></div>' for t, b in tops)

    cards = "".join(
        f'<section class="story"><div class="eyebrow">{e}</div><div class="big">{big}</div>'
        f'<div class="cap">{cap}</div></section>' for e, big, cap in stories)
    if not cards:
        cards = '<section class="story"><div class="big">No data yet</div></section>'

    period = f"{year}" if full_year else f"{year} so far (through {end:%B %-d})"
    page = WRAPPED.format(
        year=year, period=html.escape(period), cards=cards,
        month_chart=(f'<section class="card"><h2>Active hours by month</h2>{month_chart}</section>'
                     if month_chart else ""),
        types=(f'<section class="card"><h2>What you did</h2><div class="hlegend">hours · sessions</div>'
               f'{type_rows}</section>' if type_rows else ""),
        trends=("".join(f"<li>{html.escape(t)}</li>" for t in trend_lines) or
                "<li>Not enough data yet</li>"),
        script=TIP_SCRIPT,
        generated=f"{dt.datetime.now(TZ):%b %-d, %Y}",
    )
    os.makedirs(REPORT_DIR, exist_ok=True)
    fname = f"wrapped-{year}.html"
    with open(os.path.join(REPORT_DIR, fname), "w") as f:
        f.write(page)
    write_index()

    msg = []
    if acts:
        msg.append(f"{act_s / 3600:,.0f} hours across {len(acts)} activities")
    if st:
        msg.append(f"{sum(st.values()):,.0f} steps")
    if sl:
        msg.append(f"avg sleep {fmt_dur(mean(sl.values()))}")
    return fname, " · ".join(msg) or "Tap to see your year"


def wrapped_check(state, force=False, year=None):
    now = dt.datetime.now(TZ)
    year = year or now.year
    if not force:
        if not (now.month == 12 and now.day == 31 and now.hour >= 19):
            return
        if state.get("last_wrapped") == year:
            return
    fname, msg = build_wrapped(year, state)
    link = f"{REPORT_URL}/{fname}" if REPORT_URL else None
    notify(f"Your {year} Garmin Wrapped is ready", msg, tags=["tada"], click=link)
    if not DRY_RUN and not force:
        state["last_wrapped"] = year
        save_state(state)


# --------------------------------------------------------------------------
# Stale data alert
# --------------------------------------------------------------------------
_meas = {"t": 0.0, "names": []}
_stale_last_check = [0.0]


def newest_data_ts():
    """Timestamp of the newest Garmin point in any measurement (last 7 days)."""
    if time.time() - _meas["t"] > 3600 or not _meas["names"]:
        _meas["names"] = [r["name"] for r in rows(q("SHOW MEASUREMENTS"))]
        _meas["t"] = time.time()
    newest = None
    for m in _meas["names"]:
        if m == "PiHealth":
            continue
        try:
            s = q(f'SELECT * FROM "{m}" WHERE time > now() - 7d AND time < now() + 1h '
                  f"ORDER BY time DESC LIMIT 1")
        except Exception:  # noqa: BLE001
            continue
        for r in rows(s):
            newest = max(newest or 0, int(r["time"]))
    return newest


def wait_for_influx(limit_s=180):
    """After a reboot InfluxDB can take a minute to start. Wait quietly instead of
    logging a page of 'connection refused' errors."""
    start, said = time.time(), False
    while time.time() - start < limit_s:
        try:
            q("SHOW DATABASES")
            if said:
                log(f"InfluxDB is up after {int(time.time() - start)}s")
            return True
        except Exception:  # noqa: BLE001
            if not said:
                log("waiting for InfluxDB to start...")
                said = True
            time.sleep(5)
    log("InfluxDB still not answering after 3 minutes; carrying on and retrying in the background")
    return False


def stale_check(state, force=False):
    if not force and time.time() - _stale_last_check[0] < 900:  # every 15 min
        return
    _stale_last_check[0] = time.time()
    ts = newest_data_ts()
    if ts is None:
        return
    now = dt.datetime.now(TZ)
    age_s = now.timestamp() - ts
    last_seen = dt.datetime.fromtimestamp(ts, TZ)
    when = last_seen.strftime("%-I:%M %p" if last_seen.date() == now.date() else "%a %-I:%M %p")
    quiet = now.hour >= QUIET_START or now.hour < QUIET_END
    if age_s >= STALE_HOURS * 3600:
        if state.get("stale_alerted") == ts or (quiet and not force):
            return
        notify("Garmin data has stopped updating",
               f"No new Garmin data for {fmt_dur(age_s)} (last at {when}).\n"
               "1. Open Garmin Connect on your phone so your watch syncs.\n"
               "2. If it's up to date there, check the garmin-fetch-data logs in Portainer. "
               "It may need you to sign in to Garmin again.",
               tags=["warning"], priority=4, kind="stale")
        if not DRY_RUN:
            state["stale_alerted"] = ts
            save_state(state)
    elif state.get("stale_alerted"):
        # priority 1 = lands silently in the ntfy list, no buzz
        notify("Garmin data is flowing again", f"Latest data from {when}.",
               tags=["white_check_mark"], priority=1, kind="stale")
        if not DRY_RUN:
            state.pop("stale_alerted", None)
            save_state(state)


def data_age_report():
    ts = newest_data_ts()
    if ts is None:
        print("No Garmin data found in the last 7 days.")
        return
    age = time.time() - ts
    print(f"Newest Garmin data: {dt.datetime.fromtimestamp(ts, TZ):%a %b %-d %-I:%M %p} "
          f"({fmt_dur(age)} ago). Alert threshold: {STALE_HOURS:g}h.")


# --------------------------------------------------------------------------
# Spoken wake-up brief (served live at /brief.txt)
# --------------------------------------------------------------------------
WMO = {0: "clear skies", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain",
       65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow",
       75: "heavy snow", 77: "snow grains", 80: "rain showers", 81: "rain showers",
       82: "heavy rain showers", 85: "snow showers", 86: "heavy snow showers",
       95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}
_weather = {"t": 0.0, "data": None}
WMO_ICON = {0: "☀️", 1: "🌤️", 2: "⛅", 3: "☁️", 45: "🌫️", 48: "🌫️", 51: "🌦️", 53: "🌦️", 55: "🌧️",
            61: "🌦️", 63: "🌧️", 65: "🌧️", 66: "🌧️", 67: "🌧️", 71: "🌨️", 73: "🌨️", 75: "❄️",
            77: "🌨️", 80: "🌦️", 81: "🌧️", 82: "🌧️", 85: "🌨️", 86: "❄️", 95: "⛈️", 96: "⛈️", 99: "⛈️"}


def weather_data():
    """Today's forecast as a dict (cached 30 min, last good forecast reused for 6h)."""
    if time.time() - _weather["t"] < 1800 and _weather["data"]:
        return _weather["data"]
    params = urllib.parse.urlencode({
        "latitude": WEATHER_LAT, "longitude": WEATHER_LON, "timezone": TZ_NAME,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
        "current": "temperature_2m,weather_code",
        "temperature_unit": "celsius" if TEMP_UNIT == "C" else "fahrenheit", "forecast_days": 1})
    last_err = None
    for _ in range(2):
        try:
            with urllib.request.urlopen(f"https://api.open-meteo.com/v1/forecast?{params}",
                                        timeout=15) as r:
                j = json.loads(r.read().decode())
            d = j["daily"]
            code = d["weather_code"][0]
            cur = j.get("current") or {}
            data = {"place": WEATHER_PLACE,
                    "hi": round(d["temperature_2m_max"][0]), "lo": round(d["temperature_2m_min"][0]),
                    "now": round(cur["temperature_2m"]) if cur.get("temperature_2m") is not None else None,
                    "sky": WMO.get(code, "mixed weather"), "icon": WMO_ICON.get(code, "🌡️"),
                    "rain": d.get("precipitation_probability_max", [None])[0]}
            _weather.update(t=time.time(), data=data)
            return data
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(1)
    log(f"weather failed: {last_err}")
    if _weather["data"] and time.time() - _weather["t"] < 6 * 3600:
        return _weather["data"]
    return None


def weather_sentence():
    w = weather_data()
    if not w:
        return None
    text = f"In {w['place']} today: {w['sky']}, a high of {w['hi']} and a low of {w['lo']} degrees."
    if w["rain"] is not None and w["rain"] >= 30:
        text += f" {w['rain']} percent chance of precipitation."
    return text


def speakify(text):
    """Turn '6h 28m' / '8h' into words Siri reads naturally."""
    text = re.sub(r"(\d+)h (\d+)m", lambda m: spoken_dur(int(m[1]) * 3600 + int(m[2]) * 60), text)
    text = re.sub(r"\b(\d+)m\b", lambda m: spoken_dur(int(m[1]) * 60), text)
    text = re.sub(r"\b(\d+(?:\.\d+)?)h\b", lambda m: f"{m[1]} hours", text)
    text = re.sub(r"\bHR\b", "heart rate", text)
    return text.replace(" - ", ", ")


def spoken_dur(seconds):
    m = int(round(seconds / 60))
    h, m = divmod(m, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    return " ".join(parts) or "0 minutes"


def build_brief(force=False):
    """Text for Siri to read. Empty on days the brief is switched off."""
    now = dt.datetime.now(TZ)
    if not force and now.weekday() not in BRIEF_DAYS:
        return ""
    today = now.date().isoformat()
    state = load_state()
    greeting = "Good morning" if now.hour < 12 else "Hi"
    out = [f"{greeting}! It's {now:%A}."]

    hist = state.get("readiness", [])
    stored = next((h for h in hist if h["date"] == today), None)
    r = None
    if latest("sleep_seconds", 18) or latest("sleep_score", 18):
        r = build_readiness()

    if r or stored:
        score = stored["score"] if stored else r["score"]
        verdict = ("go hard" if score >= 80 else "train as planned" if score >= 65
                   else "keep it easy" if score >= 50 else "make it a recovery day")
        out.append(f"Your readiness is {score}, so {verdict}.")
        sleep_s, sleep_score = latest("sleep_seconds", 18), latest("sleep_score", 18)
        if sleep_s:
            line = f"You slept {spoken_dur(sleep_s[1])}"
            line += f", with a sleep score of {sleep_score[1]:.0f}." if sleep_score else "."
            out.append(line)
        hrv, rhr, bb = latest("hrv", 18), latest("rhr", 24), latest("bb_wake", 24)
        bits = []
        if hrv:
            mu, _ = baseline(daily("hrv", 32), now.date())
            if mu:
                pct = round((hrv[1] - mu) / mu * 100)
                rel = ("right at" if abs(pct) < 3 else
                       f"{abs(pct)} percent {'above' if pct > 0 else 'below'}")
                bits.append(f"HRV is {hrv[1]:.0f}, {rel} your average")
            else:
                bits.append(f"HRV is {hrv[1]:.0f}")
        if rhr:
            bits.append(f"resting heart rate is {rhr[1]:.0f}")
        if bb:
            bits.append(f"Body Battery is at {bb[1]:.0f}")
        if bits:
            out.append(", ".join(bits)[0].upper() + ", ".join(bits)[1:] + ".")
        if r and r["flags"]:
            out.extend(r["flags"])
    else:
        out.append("Your watch hasn't synced last night's sleep yet. "
                   "Open Garmin Connect and your readiness will arrive in a few minutes.")

    try:
        import hub
        cal = hub.calendar_sentence()
        if cal:
            out.append(cal)
    except Exception as e:  # noqa: BLE001
        log(f"brief calendar failed: {e}")
    w = weather_sentence()
    if w:
        out.append(w)
    if BRIEF_QUOTE:
        try:
            import quotes
            qt = quotes.quote_for(now.date())
            out.append(f"Today's thought, from {qt['author']}: {qt['text']}")
        except Exception as e:  # noqa: BLE001
            log(f"brief quote failed: {e}")
    out.append("Have a great day.")
    return speakify(" ".join(out))


# --------------------------------------------------------------------------
# Discover
# --------------------------------------------------------------------------
def discover():
    print(f"Connecting to {INFLUX_URL}, database '{INFLUX_DB}' ...")
    try:
        ms = [r["name"] for r in rows(q("SHOW MEASUREMENTS"))]
    except Exception as e:  # noqa: BLE001
        print(f"\nCould not connect: {e}\nCheck INFLUX_URL / INFLUX_USER / INFLUX_PASS / INFLUX_DB.")
        return
    print(f"\nMeasurements ({len(ms)}): {', '.join(ms)}\n")
    print("Metrics used by Homebase:")
    for metric in METRICS:
        c = resolve(metric)
        if c:
            lt = latest(metric, 24 * 7)
            when = (dt.datetime.fromtimestamp(lt[0], TZ).strftime("%b %-d %-I:%M %p")
                    if lt else "no recent value")
            val = f"{lt[1]:g}" if lt else ""
            print(f"  OK   {LABELS.get(metric, metric):28} {c[0]}.{c[1]}  {val}  ({when})")
        else:
            print(f"  --   {LABELS.get(metric, metric):28} not found")
    n = len(activities(dt.date.today() - dt.timedelta(days=14), dt.date.today()))
    print(f"\nActivities in the last 14 days: {n}")


# --------------------------------------------------------------------------
# Web server + scheduler
# --------------------------------------------------------------------------
APP_DIR = os.path.dirname(os.path.abspath(__file__))
PAGES = {"/hub": "hub.html", "/m": "m.html"}
STATIC = {"/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
          "/icon-192.png": ("icon-192.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png"),
          "/apple-touch-icon.png": ("icon-180.png", "image/png"),
          "/checkin.js": ("checkin.js", "text/javascript; charset=utf-8"),
          "/training.js": ("training.js", "text/javascript; charset=utf-8"),
          "/body.json": ("body.json", "application/json; charset=utf-8"),
          "/fonts.css": ("fonts.css", "text/css; charset=utf-8")}
FONT_PATH = re.compile(r"/fonts/([a-z-]+\.woff2)")


def app_version():
    """What scripts/self-update.sh last installed (commit, date), if it's in use."""
    try:
        with open(os.path.join(APP_DIR, "VERSION")) as f:
            commit, when, *subject = f.read().strip().split("\n")
        return {"commit": commit[:7], "date": when, "subject": subject[0] if subject else ""}
    except (OSError, ValueError):
        return None


def ui_version():
    """Changes whenever the page files change, so open screens reload after an update."""
    v = 0
    for n in ("hub.html", "m.html", "sw.js", "training.js"):
        try:
            v = max(v, int(os.path.getmtime(os.path.join(APP_DIR, n))))
        except OSError:
            pass
    return v


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else (
            json.dumps(body).encode() if not isinstance(body, str) else body.encode())
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in {"Cache-Control": "no-store", **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        raw = self.rfile.read(n).decode("utf-8", "replace").strip()
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return dict(urllib.parse.parse_qsl(raw))  # also accept form posts

    def do_GET(self):
        import hub
        import spotify
        url = urllib.parse.urlparse(self.path)
        path = url.path.rstrip("/") or "/"
        try:
            if path == "/brief.txt":
                force = "force=1" in (url.query or "")
                try:
                    body = build_brief(force=force)
                except Exception as e:  # noqa: BLE001
                    log(f"brief error: {e}")
                    body = "Sorry, I couldn't put your morning brief together."
                return self._send(200, body, "text/plain; charset=utf-8")
            if path in PAGES:
                with open(os.path.join(APP_DIR, PAGES[path]), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if path in STATIC:
                name, ctype = STATIC[path]
                with open(os.path.join(APP_DIR, name), "rb") as f:
                    extra = {"Service-Worker-Allowed": "/"} if name == "sw.js" else None
                    return self._send(200, f.read(), ctype, extra)
            font = FONT_PATH.fullmatch(path)
            if font:  # fonts never change under the same name, so browsers may keep them
                with open(os.path.join(APP_DIR, "fonts", font[1]), "rb") as f:
                    return self._send(200, f.read(), "font/woff2", {"Cache-Control": "public, max-age=2592000"})
            if path in ("/api/week", "/api/year", "/api/wrapped"):
                import life
                import trends
                if path == "/api/week":
                    return self._send(200, trends.cached("life_week", 300, life.week_view))
                if path == "/api/year":
                    return self._send(200, trends.cached("life_year", 900, life.year_view))
                ym = (urllib.parse.parse_qs(url.query or "").get("month") or [""])[0]
                return self._send(200, trends.cached(f"wrapped_{ym}", 3600, lambda: life.wrapped_view(ym or None)))
            if path == "/api/supplements":
                return self._send(200, hub.supp_state())
            if path in ("/sleep.bmp", "/api/eink"):
                import eink
                qs = urllib.parse.parse_qs(url.query or "")
                view = (qs.get("view") or [None])[0]
                if path == "/sleep.bmp" and not view:
                    return self._send(200, eink.sleep_bmp(), "image/bmp")
                pg = eink.render(view)
                if (qs.get("png") or ["1" if path == "/api/eink" else ""])[0]:
                    return self._send(200, pg.png(), "image/png")
                return self._send(200, pg.bmp(), "image/bmp")
            if path == "/api/hardcover":
                import hardcover
                if "sync=1" in (url.query or ""):
                    hardcover.sync()
                return self._send(200, hardcover.view())
            if path == "/api/hatch":
                import hatch
                if "sync=1" in (url.query or ""):
                    hatch.sync()
                    hub.drop_cache("hub")
                return self._send(200, hatch.view())
            if path == "/api/forecast":
                return self._send(200, hub.cached("forecast", 120, hub.forecast))
            if path == "/api/push":
                import webpush
                return self._send(200, webpush.status())
            if path == "/api/recap":
                import trends
                return self._send(200, trends.cached("recap", 1800, trends.recap_view))
            if path == "/api/health":
                ok = True
                try:
                    q("SHOW MEASUREMENTS LIMIT 1")
                except Exception:  # noqa: BLE001
                    ok = False
                return self._send(200 if ok else 503, {"ok": ok, "influx": ok, "service": "homebase"})
            if path == "/api/hub":
                return self._send(200, {**hub.hub_payload(), "ui_version": ui_version(), "version": app_version()})
            if path.startswith("/api/trends/"):
                import trends
                qs = urllib.parse.parse_qs(url.query or "")
                part = path.rsplit("/", 1)[1]
                if part == "year":
                    metric = qs.get("metric", ["readiness"])[0]
                    if metric not in trends.METRICS:
                        metric = "readiness"
                    return self._send(200, trends.cached(f"year:{metric}", 900, lambda: trends.year_grid(metric)))
                if part == "weight":
                    import weight
                    try:
                        days = max(14, min(730, int(qs.get("days", ["90"])[0])))
                    except ValueError:
                        days = 90
                    return self._send(200, weight.view(days))
                if part == "day":
                    return self._send(200, trends.day_detail(qs.get("date", [""])[0]))
                fns = {"sleep": (trends.sleep_view, 600), "effort": (trends.effort_view, 300),
                       "records": (trends.records_view, 3600 * 6), "pet": (trends.pet_view, 600),
                       "goals": (trends.goals_view, 300), "today": (trends.today_curve, 300),
                       "fitness": (trends.fitness_view, 1800)}
                if part in fns:
                    fn, ttl = fns[part]
                    return self._send(200, trends.cached(part, ttl, fn) or {"empty": True})
                return self._send(404, {"ok": False, "error": "not found"})
            if path == "/api/training":
                import training
                import trends
                return self._send(200, trends.cached("training", 300, training.view))
            if path in ("/shortcut/training", "/shortcut/health"):
                with open(os.path.join(APP_DIR, path[1:].replace("/", "-") + ".html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if path == "/api/settings":
                import settings
                return self._send(200, settings.get())
            if path == "/api/geocode":
                import settings
                qs = urllib.parse.parse_qs(url.query or "")
                return self._send(200, {"items": settings.geocode(qs.get("q", [""])[0])})
            if path == "/api/music/stats":
                import ysp
                qs = urllib.parse.parse_qs(url.query or "")
                return self._send(200, ysp.view(qs.get("range", ["month"])[0]))
            if path == "/api/truck":
                import truck
                return self._send(200, truck.view(force="force" in (url.query or "")))
            if path == "/api/money":
                import money
                qs = urllib.parse.parse_qs(url.query or "")
                return self._send(200, money.view(force="force" in qs))
            if path == "/api/log/today":
                return self._send(200, {"entries": hub.today_entries()})
            if path == "/api/insights":
                return self._send(200, hub.cached("insights", 600, hub.build_insights))
            if path == "/api/status":
                return self._send(200, hub.cached("status", 20, hub.build_status))
            if path == "/api/spotify/state":
                return self._send(200, spotify.state())
            if path == "/api/spotify/playlists":
                return self._send(200, {"items": spotify.playlists()})
            if path == "/api/spotify/devices":
                return self._send(200, {"items": spotify.devices()})
            if path == "/spotify/login":
                if not spotify.configured():
                    return self._send(200, "Add SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET to the "
                                      ".env first.", "text/plain; charset=utf-8")
                return self._send(302, b"", extra={"Location": spotify.login_url()})
            if path == "/spotify/callback":
                spotify.handle_callback(url.query)
                return self._send(200, "<link rel='stylesheet' href='/fonts.css'><h2 style='font-family:Inter,sans-serif'>Spotify connected. "
                                  "<a href='/hub'>Back to Homebase</a></h2>", "text/html; charset=utf-8")
        except Exception as e:  # noqa: BLE001
            log(f"GET {path} failed: {e}")
            return self._send(getattr(e, "status", 500) if isinstance(getattr(e, "status", None), int) else 500,
                              {"ok": False, "error": str(e)})
        super().do_GET()

    def do_POST(self):
        import garmin_water
        import hub
        import spotify
        path = urllib.parse.urlparse(self.path).path.rstrip("/")
        try:
            if path == "/api/training/import":  # a file, not JSON
                import training
                try:
                    return self._send(200, training.import_file(*training.upload(self.headers, self.rfile)))
                except ValueError as e:  # the Shortcut shows "toast" either way
                    return self._send(400, {"ok": False, "error": str(e), "toast": str(e)})
            if path == "/api/body":  # plain text from the Apple Health Shortcut
                import applehealth
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > applehealth.MAX_BYTES:
                        raise ValueError("That's too much at once. Set each Find Health Samples to the last 7 days.")
                    return self._send(200, applehealth.add(self.rfile.read(n).decode("utf-8", "replace")))
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e), "toast": str(e)})
            b = self._json_body()
            if path == "/api/supplements/take":
                ids = b.get("ids") or ([b["id"]] if b.get("id") else [])
                if b.get("when"):
                    ids = [s["id"] for s in hub.supp_list() if s["when"] in (b["when"], "any")]
                res = hub.supp_take(ids, undo=bool(b.get("undo")))
            elif path == "/api/supplements/save":
                res = hub.supp_save(b.get("items"))
            elif path == "/api/hardcover/connect":
                import hardcover
                res = hardcover.connect(b.get("token"))
                hub.drop_cache("hub")
            elif path == "/api/hardcover/disconnect":
                import hardcover
                res = hardcover.disconnect()
                hub.drop_cache("hub")
            elif path == "/api/hatch/connect":
                import hatch
                res = hatch.connect(b.get("email"), b.get("password"))
                hub.drop_cache("hub")
            elif path == "/api/hatch/disconnect":
                import hatch
                res = hatch.disconnect()
                hub.drop_cache("hub")
            elif path == "/api/books":
                import life
                res = life.add_book(int(b.get("delta", 1)))
            elif path == "/api/push/subscribe":
                import webpush
                res = webpush.subscribe(b.get("sub"), b.get("device", ""))
            elif path == "/api/push/unsubscribe":
                import webpush
                res = webpush.unsubscribe(b.get("endpoint", ""))
            elif path == "/api/push/test":
                import webpush
                n = webpush.send("Homebase", "Notifications from the app are working.", url="/m",
                                 actions=[{"action": "a0", "title": "Log water", "path": "/api/water", "body": "{}"}])
                res = {"ok": bool(n), "toast": f"Sent to {n} device(s)" if n else "No devices got it. Turn notifications on again."}
            elif path == "/api/log":
                res = hub.add_item(b.get("item", ""), undo=str(b.get("undo", "")).lower() in ("1", "true"),
                                   mg=b.get("mg"), drink=b.get("drink"))
            elif path == "/api/money/sync":
                import money
                if not money.actual_ready():
                    raise ValueError("Actual Budget isn't connected yet. Run setup-money.sh on the Pi.")
                threading.Thread(target=money.run_bank_sync, args=("manual",), daemon=True).start()
                res = {"ok": True, "toast": "Syncing your banks. This takes up to a minute."}
            elif path == "/api/weight":
                import weight
                res = weight.add(b)
            elif path == "/api/log/edit":
                res = hub.edit_entry(b.get("item", ""), b.get("index", -1), mg=b.get("mg"),
                                     shift_min=b.get("shift"), delete=bool(b.get("delete")))
            elif path == "/api/rate":
                res = hub.set_scale(b.get("scale", ""), int(b.get("value", 0)))
            elif path == "/api/off":
                on = b.get("on")
                res = hub.toggle_off(b.get("tag", ""), None if on is None else str(on).lower() in ("1", "true"))
            elif path == "/api/water":
                res = garmin_water.add(b.get("ml"))
            elif path == "/api/rpe":
                res = hub.save_rpe(b["activity"], b["rpe"])
            elif path == "/api/mode":
                res = hub.set_mode(b.get("mode", "auto"))
            elif path == "/api/settings":
                import settings
                res = settings.reset(b.get("keys")) if b.get("reset") else settings.update(b)
            elif path.startswith("/api/spotify/"):
                res = spotify.control(path.rsplit("/", 1)[1], b)
            else:
                return self._send(404, {"ok": False, "error": "not found"})
            return self._send(200, res)
        except ValueError as e:
            return self._send(400, {"ok": False, "error": str(e)})
        except Exception as e:  # noqa: BLE001
            log(f"POST {path} failed: {e}")
            code = getattr(e, "status", 500)
            return self._send(code if isinstance(code, int) and 400 <= code < 600 else 500,
                              {"ok": False, "error": str(e)})


def serve():
    os.makedirs(REPORT_DIR, exist_ok=True)
    write_index()
    httpd = ThreadingHTTPServer(("", PORT), partial(QuietHandler, directory=REPORT_DIR))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log(f"reports at http://<pi>:{PORT}/  ·  touch screen at http://localhost:{PORT}/hub  ·  phone at /m")


def wire_modules():
    me = sys.modules[__name__]
    sys.path.insert(0, APP_DIR)
    import coach
    import garmin_water
    import gcal
    import hub
    import trends
    import money
    import monthly
    import settings
    import truck
    import eink
    import hardcover
    import hatch
    import life
    import training
    import webpush
    import applehealth
    import weight
    import ysp
    for m in (applehealth, hub, gcal, garmin_water, trends, settings, weight, monthly, money, truck, ysp, webpush, life, hatch, eink, hardcover, training, coach):
        m.core = me
    try:
        settings.apply()
    except Exception as e:  # noqa: BLE001
        log(f"settings: could not apply ({e}); using .env defaults")


def hub_jobs(state):
    import hardcover
    import hatch
    import hub
    import money
    import monthly
    import training
    import truck
    for fn in (hub.rpe_prompt_check, hub.evening_prompt_check, hub.water_pace_check, hub.steps_pace_check, hub.system_check, hub.wake_music_check, hatch.check, hardcover.check, hub.supp_reminder_check, hub.reading_nudge_check,
               money.bank_sync_check, money.renewal_check, money.overspend_check, truck.reminder_check, training.reminder_check,
               lambda: monthly.monthly_check(state)):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            log(f"{getattr(fn, '__name__', 'job')} error: {e}")


def main():
    wire_modules()
    if "--garmin-login" in sys.argv:
        import garmin_water
        garmin_water.interactive_login()
        return
    if "--discover" in sys.argv:
        discover()
        return
    state = load_state()
    if "--morning-now" in sys.argv:
        morning_check(state, force=True)
        return
    if "--weekly-now" in sys.argv:
        weekly_check(state, force=True)
        return
    if "--monthly-now" in sys.argv:
        import monthly
        i = sys.argv.index("--monthly-now")
        arg = sys.argv[i + 1] if len(sys.argv) > i + 1 else ""
        if len(arg) == 7 and arg[4] == "-":
            monthly.monthly_check(state, force=True, year=int(arg[:4]), month=int(arg[5:]))
        else:
            monthly.monthly_check(state, force=True)
        return
    if "--wrapped-now" in sys.argv:
        i = sys.argv.index("--wrapped-now")
        yr = int(sys.argv[i + 1]) if len(sys.argv) > i + 1 and sys.argv[i + 1].isdigit() else None
        wrapped_check(state, force=True, year=yr)
        return
    if "--data-age" in sys.argv:
        data_age_report()
        return
    if "--stale-check" in sys.argv:
        stale_check(state, force=True)
        return
    if "--brief" in sys.argv:
        print(build_brief(force=True) or "(empty)")
        return
    if "--today" in sys.argv:
        print(json.dumps(write_today(state), indent=2))
        return

    serve()
    log(f"Homebase running. Morning window {MORNING_START}:00-{MORNING_END}:00, "
        f"weekly report day {WEEKLY_DAY} at {WEEKLY_HOUR}:00 ({TZ_NAME}).")
    if not NTFY_TOPIC:
        log("WARNING: NTFY_TOPIC is not set - notifications will only be printed.")
    wait_for_influx()
    try:  # make sure past scores are in InfluxDB for the Grafana dashboard
        save_readiness(state.get("readiness", []))
    except Exception as e:  # noqa: BLE001
        log(f"could not sync readiness history to InfluxDB: {e}")
    while True:
        for fn in (morning_check, weekly_check, wrapped_check, write_today, stale_check, hub_jobs):
            try:
                fn(state)
            except Exception as e:  # noqa: BLE001
                log(f"{fn.__name__} error: {e}")
        time.sleep(CHECK_EVERY_S)


# --------------------------------------------------------------------------
# HTML templates
# --------------------------------------------------------------------------
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="/fonts.css">
<style>
.viz-root{{color-scheme:light;--surface-0:#f4f3f0;--surface-1:#fcfcfb;--text-primary:#0b0b0b;
--text-secondary:#52514e;--text-muted:#7a7974;--border:rgba(11,11,11,.10);--grid:rgba(11,11,11,.08);
--series-1:#2a78d6;--good:#0b8a0b;--bad:#d03b3b}}
@media (prefers-color-scheme:dark){{.viz-root{{color-scheme:dark;--surface-0:#111110;--surface-1:#1a1a19;
--text-primary:#f0efec;--text-secondary:#c3c2b7;--text-muted:#8f8e86;--border:rgba(255,255,255,.10);
--grid:rgba(255,255,255,.08);--series-1:#3987e5;--good:#0ca30c;--bad:#e66767}}}}
*{{box-sizing:border-box}}
body{{margin:0;font:15px/1.45 Inter,system-ui,sans-serif}}
.viz-root{{background:var(--surface-0);color:var(--text-primary);min-height:100vh;padding:20px 16px 40px}}
main{{max-width:720px;margin:0 auto}}
h1{{font-size:20px;margin:0 0 2px}} h2{{font-size:15px;margin:0 0 10px}}
.sub,.muted{{color:var(--text-muted)}} .sub{{font-size:13px;margin-bottom:18px}}
.card{{background:var(--surface-1);border:1px solid var(--border);border-radius:14px;padding:16px;margin-bottom:14px}}
.hero .label{{color:var(--text-secondary);font-size:13px}}
.value{{font-family:'Space Grotesk',Inter,sans-serif}}
.hero .value{{font-size:48px;font-weight:600;line-height:1.1;margin:4px 0}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin-bottom:14px}}
.tile{{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;padding:12px}}
.tile .label{{color:var(--text-secondary);font-size:12px}}
.tile .value{{font-size:22px;font-weight:600;margin:2px 0}}
.delta{{font-size:12px}} .delta.good{{color:var(--good)}} .delta.bad{{color:var(--bad)}}
.delta .muted{{color:var(--text-muted)}}
.chart{{width:100%;height:auto;display:block}}
.chart .grid{{stroke:var(--grid);stroke-width:1}}
.chart .goal{{stroke:var(--text-muted);stroke-width:1;stroke-dasharray:4 4}}
.chart .tick{{fill:var(--text-muted);font-size:10px}}
.chart .dlabel{{fill:var(--text-secondary);font-size:10px;font-weight:600}}
.chart .bar{{fill:var(--series-1)}} .chart .hit{{cursor:pointer}}
.chart .hit:hover .bar,.chart .hit.on .bar{{opacity:.8}}
#tip{{position:fixed;pointer-events:none;background:var(--text-primary);color:var(--surface-1);
font-size:12px;padding:4px 8px;border-radius:6px;opacity:0;transition:opacity .1s}}
ul{{margin:0;padding-left:18px}} li{{margin:4px 0}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}
@media (max-width:560px){{.two{{grid-template-columns:1fr}}}}
.two .card{{margin-bottom:0}}
.acts{{list-style:none;padding:0}} .acts span:first-child{{display:inline-block;width:38px;color:var(--text-secondary)}}
table{{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}}
th,td{{padding:6px 4px;white-space:nowrap;text-align:right;border-bottom:1px solid var(--border)}}
th:first-child,td:first-child{{text-align:left}} th{{color:var(--text-secondary);font-weight:500}}
.scroll{{overflow-x:auto}}
</style></head>
<body><div class="viz-root"><main>
<h1>{title}</h1>
<div class="sub">Generated {generated}</div>

<div class="card hero">
  <div class="label">Average sleep</div>
  <div class="value">{hero_value}</div>
  {hero_delta}
</div>

<div class="tiles">{tiles}</div>

<div class="card">
  <h2>Sleep per night</h2>
  {chart}
</div>

<div class="two" style="margin-bottom:14px">
  <div class="card"><h2>Highlights</h2><ul>{wins}</ul></div>
  <div class="card"><h2>Watch-outs</h2><ul>{watch}</ul></div>
</div>

<div class="card"><h2>Activities</h2><ul class="acts">{acts}</ul></div>

<div class="card"><h2>Day by day</h2><div class="scroll"><table>
<thead><tr><th>Day</th><th>Sleep</th><th>Score</th><th>HRV</th><th>RHR</th><th>Stress</th><th>Steps</th></tr></thead>
<tbody>{rows}</tbody></table></div></div>

<div class="sub" style="text-align:center"><a href="index.html" style="color:inherit">All reports</a></div>
</main></div>
<div id="tip"></div>
{script}
</body></html>
"""

TIP_SCRIPT = """<script>
(function(){
  var tip=document.getElementById('tip'), on=null;
  function show(g,x,y){ if(on) on.classList.remove('on'); on=g; g.classList.add('on');
    tip.textContent=g.dataset.tip; tip.style.left=(x+12)+'px'; tip.style.top=(y-30)+'px'; tip.style.opacity=1; }
  function hide(){ if(on) on.classList.remove('on'); on=null; tip.style.opacity=0; }
  document.querySelectorAll('.hit').forEach(function(g){
    g.addEventListener('pointermove',function(e){show(g,e.clientX,e.clientY);});
    g.addEventListener('pointerleave',hide);
    g.addEventListener('click',function(e){e.stopPropagation();show(g,e.clientX,e.clientY);});
  });
  document.addEventListener('click',hide);
})();
</script>"""

WRAPPED = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{year} Garmin Wrapped</title>
<link rel="stylesheet" href="/fonts.css">
<style>
.viz-root{{color-scheme:light;--surface-0:#f4f3f0;--surface-1:#fcfcfb;--text-primary:#0b0b0b;
--text-secondary:#52514e;--text-muted:#7a7974;--border:rgba(11,11,11,.10);--grid:rgba(11,11,11,.08);
--series-1:#2a78d6;--track:#dbe8f8;--hero-a:#2a78d6;--hero-b:#6250d6}}
@media (prefers-color-scheme:dark){{.viz-root{{color-scheme:dark;--surface-0:#111110;--surface-1:#1a1a19;
--text-primary:#f0efec;--text-secondary:#c3c2b7;--text-muted:#8f8e86;--border:rgba(255,255,255,.10);
--grid:rgba(255,255,255,.08);--series-1:#3987e5;--track:#1f3550;--hero-a:#1d5fae;--hero-b:#4b3cb0}}}}
*{{box-sizing:border-box}}
body{{margin:0;font:15px/1.45 Inter,system-ui,sans-serif}}
.viz-root{{background:var(--surface-0);color:var(--text-primary);min-height:100vh;padding:0 0 40px}}
main{{max-width:620px;margin:0 auto;padding:0 16px}}
.hero{{background:linear-gradient(135deg,var(--hero-a),var(--hero-b));color:#fff;
padding:48px 24px 40px;text-align:center;margin-bottom:18px}}
.hero .y,.big{{font-family:'Space Grotesk',Inter,sans-serif}}
.hero .y{{font-size:72px;font-weight:700;line-height:1;letter-spacing:-2px}}
.hero .t{{font-size:20px;font-weight:600;margin-top:6px}}
.hero .p{{opacity:.85;font-size:13px;margin-top:8px}}
.story{{background:var(--surface-1);border:1px solid var(--border);border-radius:18px;
padding:26px 22px;margin-bottom:12px}}
.eyebrow{{color:var(--text-secondary);font-size:13px;font-weight:500;text-transform:uppercase;letter-spacing:.06em}}
.big{{font-size:44px;font-weight:700;line-height:1.1;margin:6px 0 4px;letter-spacing:-1px}}
.cap{{color:var(--text-secondary)}}
.card{{background:var(--surface-1);border:1px solid var(--border);border-radius:18px;padding:18px;margin-bottom:12px}}
h2{{font-size:15px;margin:0 0 12px}}
.chart{{width:100%;height:auto;display:block}}
.chart .grid{{stroke:var(--grid);stroke-width:1}}
.chart .goal{{stroke:var(--text-muted);stroke-width:1;stroke-dasharray:4 4}}
.chart .tick{{fill:var(--text-muted);font-size:10px}}
.chart .dlabel{{fill:var(--text-secondary);font-size:10px;font-weight:600}}
.chart .bar{{fill:var(--series-1)}} .chart .hit{{cursor:pointer}}
.chart .hit:hover .bar,.chart .hit.on .bar{{opacity:.8}}
#tip{{position:fixed;pointer-events:none;background:var(--text-primary);color:var(--surface-1);
font-size:12px;padding:4px 8px;border-radius:6px;opacity:0;transition:opacity .1s}}
.hlegend{{color:var(--text-muted);font-size:12px;text-align:right;margin:-28px 0 10px}}
.hrow{{display:grid;grid-template-columns:132px 1fr 70px;align-items:center;gap:10px;margin:8px 0;font-size:14px}}
.hname{{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.htrack{{background:var(--track);border-radius:4px;height:10px}}
.hbar{{background:var(--series-1);height:10px;border-radius:4px}}
.hval{{text-align:right;color:var(--text-secondary);font-variant-numeric:tabular-nums}}
ul{{margin:0;padding-left:18px}} li{{margin:6px 0}}
.foot{{color:var(--text-muted);font-size:13px;text-align:center;margin-top:18px}}
.foot a{{color:inherit}}
</style></head>
<body><div class="viz-root">
<div class="hero"><div class="y">{year}</div><div class="t">Your Garmin Wrapped</div>
<div class="p">{period}</div></div>
<main>
{cards}
{month_chart}
{types}
<section class="card"><h2>How your body changed</h2><ul>{trends}</ul></section>
<div class="foot">Made on your Raspberry Pi · {generated} · <a href="index.html">All reports</a></div>
</main></div>
<div id="tip"></div>
{script}
</body></html>
"""

INDEX = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Health reports</title>
<link rel="stylesheet" href="/fonts.css">
<style>body{{font:16px/1.5 Inter,system-ui,sans-serif;
max-width:600px;margin:0 auto;padding:24px 16px}} a{{color:#2a78d6}}
@media (prefers-color-scheme:dark){{body{{background:#1a1a19;color:#f0efec}} a{{color:#3987e5}}}}</style>
</head><body><h1>Weekly health reports</h1>
<p><a href="latest.html">Latest report →</a></p><ul>{items}</ul></body></html>
"""

if __name__ == "__main__":
    main()
