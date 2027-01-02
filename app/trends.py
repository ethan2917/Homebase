"""
Trends for the touch screen: today's Body Battery + stress curve, Year in pixels,
Sleep deep-dive, Workout effort vs. readiness, and Goals.

Garmin-Grafana field names vary by watch and version, so fields are found by
pattern from SHOW FIELD KEYS. Anything your watch doesn't record comes back as
None and its panel is hidden.
"""
import calendar
import datetime as dt
import json
import math
import os
import re
import threading
import time

core = None  # set by homebase

DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
GOAL_STRENGTH_PCT = float(os.getenv("GOAL_STRENGTH_PCT", "80"))
GOAL_STRENGTH_MIN_PCT = float(os.getenv("GOAL_STRENGTH_MIN_PCT", "75"))
GOAL_STRENGTH_WEEK = int(float(os.getenv("GOAL_STRENGTH_WEEK", "5")))  # strength days per week (Mon-Sun) for the streak
GOAL_STEPS = int(os.getenv("GOAL_STEPS", "10000"))
GOAL_WATER_OZ = float(os.getenv("WATER_GOAL_OZ", "128"))
GOAL_INTENSITY_WEEK = int(os.getenv("GOAL_INTENSITY_MINUTES_WEEK", "150"))

_lock = threading.Lock()
_fields = {"t": 0.0, "map": {}}
_cache = {}


def cached(key, seconds, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < seconds:
        return hit[1]
    v = fn()
    _cache[key] = (time.time(), v)
    return v


def now():
    return dt.datetime.now(core.TZ)


def local_midnight(d):
    return dt.datetime.combine(d, dt.time(), core.TZ)


def epoch(t):
    return int(t.timestamp())


# --------------------------------------------------------------------------
# Field discovery
# --------------------------------------------------------------------------
def field_map():
    with _lock:
        if time.time() - _fields["t"] < 3600 and _fields["map"]:
            return _fields["map"]
        out = {}
        for s in core.q("SHOW FIELD KEYS"):
            out[s["name"]] = [v[0] for v in s.get("values", [])]
        _fields.update(t=time.time(), map=out)
        return out


def find(meas_pat, field_pat, exclude=None):
    """First (measurement, field) whose names match the patterns (case-insensitive)."""
    fm = field_map()
    for m in sorted(fm):
        if not re.search(meas_pat, m, re.I):
            continue
        for f in fm[m]:
            if re.search(field_pat, f, re.I) and not (exclude and re.search(exclude, f, re.I)):
                return m, f
    return None


def series(mf, start, end, agg=None, group=None, fill="none"):
    """[(epoch, value)] for a measurement/field between two datetimes."""
    if not mf:
        return []
    m, f = mf
    sel = f'{agg}("{f}")' if agg else f'"{f}"'
    gb = f" GROUP BY time({group}) fill({fill}) tz('{core.TZ_NAME}')" if group else ""
    s = core.q(f'SELECT {sel} AS v FROM "{m}" WHERE time >= {epoch(start)}s AND time < {epoch(end)}s{gb}')
    return [(int(r["time"]), r["v"]) for r in core.rows(s) if r.get("v") is not None]


def daily_values(mf, start_d, end_d, agg="last"):
    out = {}
    for ts, v in series(mf, local_midnight(start_d), local_midnight(end_d + dt.timedelta(days=1)), agg, "1d"):
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        out[dt.datetime.fromtimestamp(ts, core.TZ).date()] = v
    return out


F = {  # name -> (measurement pattern, field pattern, exclude)
    "bb_intraday": (r"bodybattery", r"level|value|bodybattery", None),
    "stress_intraday": (r"stress.*intraday|intraday.*stress", r"stress|level|value", None),
    "sleep_stage": (r"sleep.*intraday|sleepstage|sleeplevel", r"stage|level", r"movement|activitylevel"),
    "deep": (r"^sleepsummary$", r"deep.*seconds", None),
    "light": (r"^sleepsummary$", r"light.*seconds", None),
    "rem": (r"^sleepsummary$", r"rem.*seconds", None),
    "awake": (r"^sleepsummary$", r"awake.*seconds", None),
    "spo2": (r"^sleepsummary$", r"average.*spo2|avg.*spo2", None),
    "spo2_low": (r"^sleepsummary$", r"lowest.*spo2|min.*spo2", None),
    "resp": (r"^sleepsummary$", r"average.*respiration|avg.*respiration", None),
    "intensity_mod": (r"^dailystats$", r"moderateintensity", None),
    "intensity_vig": (r"^dailystats$", r"vigorousintensity", None),
    "stress_avg": (r"^dailystats$", r"averagestress", None),
    "bb_wake": (r"^dailystats$", r"bodybatteryatwake", None),
}


def fld(name):
    return cached(f"fld:{name}", 3600, lambda: find(*F[name]))


def safe(fn, default=None):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        core.log(f"trends: {getattr(fn, '__name__', 'part')} failed: {e}")
        return default


# --------------------------------------------------------------------------
# Today: Body Battery + stress, last 24 hours
# --------------------------------------------------------------------------
def today_curve():
    end = now()
    start = end - dt.timedelta(hours=24)
    bb = [(t, round(float(v))) for t, v in series(fld("bb_intraday"), start, end, "mean", "15m") if float(v) >= 0]
    st = [(t, round(float(v))) for t, v in series(fld("stress_intraday"), start, end, "mean", "30m") if float(v) >= 0]
    if not bb and not st:
        return None
    summary = None
    if bb:
        vals = [v for _, v in bb]
        lo_i = min(range(len(vals)), key=lambda i: vals[i])
        after = vals[lo_i:]
        gained = max(after) - vals[lo_i] if after else 0
        lo_t = dt.datetime.fromtimestamp(bb[lo_i][0], core.TZ).strftime("%-I %p")
        summary = (f"Recharged {gained} overnight · drained to {vals[lo_i]} by {lo_t}" if gained >= 10
                   else f"Body Battery {vals[-1]} now · low of {vals[lo_i]} at {lo_t}")
    return {"start": epoch(start), "end": epoch(end), "bb": bb, "stress": st,
            "bb_now": bb[-1][1] if bb else None, "summary": summary}


# --------------------------------------------------------------------------
# Year in pixels
# --------------------------------------------------------------------------
METRICS = {"readiness": "Readiness", "sleep": "Sleep score", "bb": "Body Battery", "stress": "Stress"}


def _year_values(metric, year):
    start, end = dt.date(year, 1, 1), min(dt.date(year, 12, 31), now().date())
    if metric == "readiness":
        return {dt.date.fromisoformat(h["date"]): h["score"] for h in core.load_state().get("readiness", [])
                if h["date"].startswith(str(year))}
    if metric == "sleep":
        return core.daily_range("sleep_score", start, end)
    if metric == "bb":
        return daily_values(fld("bb_wake"), start, end) or core.daily_range("bb_wake", start, end)
    if metric == "stress":
        return {d: v for d, v in daily_values(fld("stress_avg"), start, end).items() if v > 0}
    return {}


def year_grid(metric="readiness", year=None):
    year = year or now().year
    vals = _year_values(metric, year)
    if not vals:
        return {"metric": metric, "label": METRICS[metric], "year": year, "days": {}, "empty": True}
    xs = sorted(vals.values())
    cuts = [xs[min(len(xs) - 1, int(len(xs) * q))] for q in (0.2, 0.4, 0.6, 0.8)]
    invert = metric == "stress"  # lower stress = better = brighter

    def level(v):
        lv = sum(v > c for c in cuts)
        return 4 - lv if invert else lv

    days = {d.isoformat(): {"v": round(v), "l": level(v)} for d, v in vals.items()}
    by_month, by_wd = {}, {}
    for d, v in vals.items():
        by_month.setdefault(d.month, []).append(v)
        by_wd.setdefault(d.weekday(), []).append(v)
    pick = min if invert else max
    bm = pick(by_month, key=lambda m: core.mean(by_month[m]))
    bw = pick(by_wd, key=lambda w: core.mean(by_wd[w]))
    stats = [("Year average", f"{core.mean(xs):.0f}"),
             ("Best month", f"{calendar.month_name[bm]} · {core.mean(by_month[bm]):.0f}"),
             ("Best weekday", calendar.day_name[bw])]
    if metric == "readiness":
        stats.insert(2, ("Go-hard days", str(sum(v >= 80 for v in xs))))
    else:
        stats.insert(2, ("Days tracked", str(len(xs))))
    return {"metric": metric, "label": METRICS[metric], "year": year, "days": days,
            "stats": [{"label": a, "value": b} for a, b in stats], "invert": invert}


def day_detail(date_str):
    import hub
    d = dt.date.fromisoformat(date_str)
    ready = next((h for h in core.load_state().get("readiness", []) if h["date"] == date_str), None)
    sl = core.daily_range("sleep_seconds", d, d).get(d)
    sc = core.daily_range("sleep_score", d, d).get(d)
    hrv = core.daily_range("hrv", d, d).get(d)
    bbw = (daily_values(fld("bb_wake"), d, d) or {}).get(d)
    stv = (daily_values(fld("stress_avg"), d, d) or {}).get(d)
    acts = core.activities(d, d)
    logs = hub.load_logs()["days"].get(date_str, {})
    logged = ", ".join(f"{hub.ITEMS[k]} ×{len(v)}" for k, v in logs.get("items", {}).items() if v and k in hub.ITEMS)
    rows = [("Sleep", (core.fmt_dur(sl) if sl else "-") + (f" · {sc:.0f}" if sc else "")),
            ("HRV", f"{hrv:.0f} ms" if hrv else "-"),
            ("Body Battery", f"woke at {bbw:.0f}" if bbw else "-"),
            ("Stress", f"avg {stv:.0f}" if stv and stv > 0 else "-"),
            ("Workout", ", ".join(a["name"] for a in acts[:2]) or "Rest day"),
            ("Logged", logged or "-")]
    if logs.get("off"):
        rows.append(("Feeling off", ", ".join(hub.OFF_TAGS.get(t, t) for t in logs["off"])))
    score = ready["score"] if ready else None
    verdict = ("Go hard" if score >= 80 else "Train as planned" if score >= 65 else
               "Keep it easy" if score >= 50 else "Recovery day") if score is not None else "No readiness score"
    return {"date": date_str, "label": d.strftime("%A, %b %-d"), "score": score, "verdict": verdict,
            "rows": [{"label": a, "value": b} for a, b in rows]}


# --------------------------------------------------------------------------
# Sleep deep-dive
# --------------------------------------------------------------------------
STAGE_NAMES = {0: "deep", 1: "light", 2: "rem", 3: "awake"}


def _stage_name(v):
    try:
        return STAGE_NAMES.get(int(round(float(v))))
    except (TypeError, ValueError):
        s = str(v).lower()
        return next((n for n in ("deep", "light", "rem", "awake") if n in s), None)


def _nights(points, gap_h=3):
    """Split stage points [(ts, stage)] into nights separated by long gaps."""
    nights, cur = [], []
    for ts, st in points:
        if cur and ts - cur[-1][0] > gap_h * 3600:
            nights.append(cur)
            cur = []
        cur.append((ts, st))
    if cur:
        nights.append(cur)
    return nights


def _clock_minutes(t, pivot=12):
    """Minutes after noon, so 10 PM and 1 AM sit next to each other."""
    m = t.hour * 60 + t.minute
    return (m - pivot * 60) % 1440


def sleep_view():
    end = now()
    start = end - dt.timedelta(days=15)
    stage_mf = fld("sleep_stage")
    pts = []
    for ts, v in series(stage_mf, start, end):
        st = _stage_name(v)
        if st:
            pts.append((ts, st))
    nights = _nights(pts)
    out = {"has_stages": bool(nights)}

    # Last night's timeline
    if nights and end.timestamp() - nights[-1][-1][0] < 30 * 3600:
        n = nights[-1]
        segs = []
        for i, (ts, st) in enumerate(n):
            nxt = n[i + 1][0] if i + 1 < len(n) else ts + 60
            if segs and segs[-1]["stage"] == st:
                segs[-1]["end"] = nxt
            else:
                segs.append({"stage": st, "start": ts, "end": nxt})
        out["last"] = {"start": n[0][0], "end": n[-1][0], "segments": segs,
                       "start_label": dt.datetime.fromtimestamp(n[0][0], core.TZ).strftime("%-I:%M %p"),
                       "end_label": dt.datetime.fromtimestamp(n[-1][0], core.TZ).strftime("%-I:%M %p")}

    today = now().date()
    sl = core.latest("sleep_seconds", 20)
    scr = core.latest("sleep_score", 20)
    out["title"] = " · ".join(x for x in [core.fmt_dur(sl[1]) if sl else None,
                                          f"score {scr[1]:.0f}" if scr else None] if x) or None
    totals = {}
    for k in ("deep", "light", "rem", "awake"):
        lt = series(fld(k), end - dt.timedelta(hours=20), end)
        if lt:
            totals[k] = float(lt[-1][1])
    out["totals"] = totals

    def last_val(name, hours=20):
        s = series(fld(name), end - dt.timedelta(hours=hours), end)
        return float(s[-1][1]) if s else None

    hrv, rhr = core.latest("hrv", 20), core.latest("rhr", 24)
    mu_h, _ = core.baseline(core.daily("hrv", 32), today)
    mu_r, _ = core.baseline(core.daily("rhr", 32), today)
    out["overnight"] = {
        "hrv": round(hrv[1]) if hrv else None,
        "hrv_pct": round((hrv[1] - mu_h) / mu_h * 100) if hrv and mu_h else None,
        "spo2": last_val("spo2"), "spo2_low": last_val("spo2_low"), "resp": last_val("resp"),
        "rhr": round(rhr[1]) if rhr else None, "rhr_delta": round(rhr[1] - mu_r) if rhr and mu_r else None,
    }

    # 14 nights of stage totals
    first = today - dt.timedelta(days=13)
    per = {k: daily_values(fld(k), first, today) for k in ("deep", "light", "rem", "awake")}
    out["nights"] = [{"date": (first + dt.timedelta(days=i)).isoformat(),
                      "label": (first + dt.timedelta(days=i)).strftime("%a")[0],
                      **{k: per[k].get(first + dt.timedelta(days=i)) for k in per}} for i in range(14)]
    if not any(any(n[k] for k in per) for n in out["nights"]):
        # no stage totals: fall back to plain sleep duration
        sd = core.daily_range("sleep_seconds", first, today)
        for n in out["nights"]:
            n["total"] = sd.get(dt.date.fromisoformat(n["date"]))

    # Consistency (needs stage timeline for bed/wake times)
    cons = {}
    if len(nights) >= 4:
        beds = [dt.datetime.fromtimestamp(n[0][0], core.TZ) for n in nights[-14:]]
        wakes = [dt.datetime.fromtimestamp(n[-1][0], core.TZ) for n in nights[-14:]]

        def avg_sd(ts):
            mins = [_clock_minutes(t) for t in ts]
            mu = core.mean(mins)
            sd = (sum((m - mu) ** 2 for m in mins) / len(mins)) ** 0.5
            clock = (dt.datetime(2000, 1, 1, 12) + dt.timedelta(minutes=mu)).strftime("%-I:%M %p")
            return clock, round(sd)

        cons["bed"], cons["bed_sd"] = avg_sd(beds)
        cons["wake"], cons["wake_sd"] = avg_sd(wakes)
        wk = [_clock_minutes(b) for b in beds if b.weekday() in (4, 5)]
        wd = [_clock_minutes(b) for b in beds if b.weekday() not in (4, 5)]
        if wk and wd:
            cons["weekend_shift"] = round(core.mean(wk) - core.mean(wd))
    sd7 = core.daily_range("sleep_seconds", today - dt.timedelta(days=6), today)
    if sd7:
        cons["debt_min"] = round(sum(max(0, core.SLEEP_GOAL_H * 3600 - v) for v in sd7.values()) / 60)
    if cons.get("bed_sd") is not None:
        cons["tip"] = ("Your bedtime is steady. Keep it up." if cons["bed_sd"] <= 30 else
                       f"Your bedtime varies by {cons['bed_sd']} minutes. Under 30 usually means deeper, steadier sleep.")
    out["consistency"] = cons
    out["goal_h"] = core.SLEEP_GOAL_H
    return out


# --------------------------------------------------------------------------
# Workout effort vs. readiness
# --------------------------------------------------------------------------
def _num(r, *keys):
    for k in keys:
        v = r.get(k)
        if v not in (None, ""):
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return None


def _activity_rows(start_d, end_d):
    t0, t1 = epoch(local_midnight(start_d)), epoch(local_midnight(end_d + dt.timedelta(days=1)))
    try:
        s = core.q(f'SELECT * FROM "ActivitySummary" WHERE time >= {t0}s AND time < {t1}s')
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for r in core.rows(s):
        if not r.get("activityName") or str(r["activityName"]).upper() == "END":
            continue
        zones = []
        for i in range(1, 6):
            z = None
            for k, v in r.items():
                if v is not None and re.search(rf"zone.?{i}\b|zone_{i}|timeinzone_?{i}", k, re.I):
                    z = _num(r, k)
                    break
            zones.append(z or 0)
        out[str(int(r["time"]))] = {
            "name": str(r["activityName"]), "type": str(r.get("activityType") or ""),
            "seconds": _num(r, "elapsedDuration", "movingDuration", "duration") or 0,
            "meters": _num(r, "distance") or 0,
            "hr": _num(r, "averageHR", "avgHR", "averageHeartRate"),
            "calories": _num(r, "calories", "activeKilocalories"),
            "load": _num(r, "activityTrainingLoad", "trainingLoad", "training_load"),
            "te_aer": _num(r, "aerobicTrainingEffect"), "te_ana": _num(r, "anaerobicTrainingEffect"),
            "zones": zones if sum(zones) > 0 else None,
        }
    return out


def _sport(t):
    t = t.lower()
    if "strength" in t or "weight" in t:
        return "strength"
    if "cycl" in t or "bik" in t or "ride" in t:
        return "ride"
    if "run" in t:
        return "run"
    return "other"


def effort_view():
    import hub
    d = hub.load_logs()
    rated = d.get("rpe", {})
    if not rated:
        return {"empty": True}
    ready = {h["date"]: h["score"] for h in core.load_state().get("readiness", [])}
    ids = sorted(rated, key=int)
    first = dt.datetime.fromtimestamp(int(ids[0]), core.TZ).date()
    acts = _activity_rows(first, now().date())
    pts, rows = [], []
    for aid in ids:
        when = dt.datetime.fromtimestamp(int(aid), core.TZ)
        a = acts.get(aid, {"name": rated[aid].get("name", "Workout"), "type": "", "seconds": 0, "meters": 0,
                           "hr": None, "te_aer": None, "te_ana": None, "zones": None})
        r = ready.get(when.date().isoformat())
        item = {"id": aid, "name": a["name"], "sport": _sport(a["type"] or a["name"]),
                "when": when.strftime("%a %-I:%M %p") if (now() - when).days < 6 else when.strftime("%b %-d"),
                "rpe": rated[aid]["rpe"], "ready": r, "hr": round(a["hr"]) if a["hr"] else None,
                "te": (f"Aerobic {a['te_aer']:.1f}" if a["te_aer"] else None),
                "zones": a["zones"], "distance_mi": round(a["meters"] / 1609.34, 1) if a["meters"] else None,
                "minutes": round(a["seconds"] / 60) if a["seconds"] else None}
        rows.append(item)
        if r is not None:
            pts.append({"ready": r, "rpe": item["rpe"], "sport": item["sport"]})
    insight = None
    by = {}
    for p in pts:
        by.setdefault(p["sport"], {"lo": [], "hi": []})["lo" if p["ready"] < 50 else "hi"].append(p["rpe"])
    best = None
    for sport, g in by.items():
        if len(g["lo"]) >= 2 and len(g["hi"]) >= 3:
            diff = core.mean(g["lo"]) - core.mean(g["hi"])
            if best is None or abs(diff) > abs(best[1]):
                best = (sport, diff)
    if best:
        word = {"run": "runs", "ride": "rides", "strength": "strength sessions"}.get(best[0], "workouts")
        insight = (f"Similar {word} felt {abs(best[1]):.1f} points {'harder' if best[1] > 0 else 'easier'} "
                   f"on mornings your readiness was under 50.")
    elif len(pts) < 8:
        insight = f"Rate {8 - len(pts)} more workouts to see how readiness changes how hard they feel."
    else:
        hi = [p["rpe"] for p in pts if p["ready"] >= 65]
        lo = [p["rpe"] for p in pts if p["ready"] < 65]
        if len(hi) >= 3 and len(lo) >= 3:
            diff = core.mean(lo) - core.mean(hi)
            insight = (f"Workouts felt {abs(diff):.1f} points {'harder' if diff > 0 else 'easier'} on mornings "
                       f"readiness was under 65 ({core.mean(lo):.1f} vs {core.mean(hi):.1f} out of 10)."
                       if abs(diff) >= 0.5 else "So far, readiness hasn't changed how hard workouts feel.")
    return {"empty": False, "points": pts, "recent": rows[::-1][:4], "insight": insight, "count": len(rows)}


# --------------------------------------------------------------------------
# Goals
# --------------------------------------------------------------------------
def _strength_days(start_d, end_d):
    days = set()
    for a in core.activities(start_d, end_d):
        if _sport(a["type"] or a["name"]) == "strength":
            days.add(dt.datetime.fromtimestamp(a["time"], core.TZ).date())
    return days


def _streak(ok_dates, today, include_today=True):
    d = today if include_today and today in ok_dates else today - dt.timedelta(days=1)
    n = 0
    while d in ok_dates:
        n += 1
        d -= dt.timedelta(days=1)
    return n


# --------------------------------------------------------------------------
# Personal records (all-time bests) and the streak pet
# --------------------------------------------------------------------------
def _week_start(d):
    """The Monday that starts d's week."""
    return d - dt.timedelta(days=d.weekday())


def _strength_week_streak(sdays, today, goal):
    """Strength streak counted by week instead of by day.

    Weeks run Monday to Sunday. Every completed week with at least `goal`
    strength days keeps the streak alive, in any order, so rest days never
    break it. The current week never breaks it while it's still going.
    Returns (strength days across the streak, days so far this week)."""
    goal = max(1, goal)
    cur = _week_start(today)
    this_week = sum(1 for d in sdays if cur <= d <= today)
    total = this_week
    w = cur - dt.timedelta(days=7)
    first = min(sdays) if sdays else today
    while w >= _week_start(first):
        n = sum(1 for d in sdays if w <= d < w + dt.timedelta(days=7))
        if n < goal:
            break
        total += n
        w -= dt.timedelta(days=7)
    return total, this_week


def _best_streak(dates):
    best = run = 0
    prev = None
    for d in sorted(dates):
        run = run + 1 if prev and d - prev == dt.timedelta(days=1) else 1
        best = max(best, run)
        prev = d
    return best


def _streak_end(dates, length):
    run, prev = 0, None
    for d in sorted(dates):
        run = run + 1 if prev and d - prev == dt.timedelta(days=1) else 1
        if run == length:
            return d
        prev = d
    return None


def records_view():
    today = now().date()
    start = today - dt.timedelta(days=3650)
    recent = today - dt.timedelta(days=30)
    out = []

    def add(label, value, date, unit="", ties=1):
        if date is None:
            return
        out.append({"label": label, "value": value, "unit": unit, "date": date.isoformat(),
                    "date_label": f"{date:%b %-d, %Y}", "new": date >= recent, "ties": ties})

    def best(metric, label, fmt, unit="", low=False):
        d = core.daily_range(metric, start, today)
        d = {k: v for k, v in d.items() if v}
        if not d:
            return
        v = (min if low else max)(d.values())
        hits = sorted(k for k, x in d.items() if x == v)
        add(label, fmt(v), hits[-1], unit, len(hits))

    best("steps", "Most steps in a day", lambda v: f"{v:,.0f}")
    best("sleep_seconds", "Longest sleep", core.fmt_dur)
    best("sleep_score", "Best sleep score", lambda v: f"{v:.0f}")
    best("hrv", "Highest overnight HRV", lambda v: f"{v:.0f}", "ms")
    best("rhr", "Lowest resting HR", lambda v: f"{v:.0f}", "bpm", low=True)
    best("bb_wake", "Best Body Battery at wake", lambda v: f"{v:.0f}")
    hist = core.load_state().get("readiness", [])
    if hist:
        top = max(h["score"] for h in hist)
        hits = sorted(h["date"] for h in hist if h["score"] == top)
        add("Best readiness", str(top), dt.date.fromisoformat(hits[-1]), "", len(hits))

    acts = core.activities(start, today)
    by = {"run": None, "ride": None}
    longest = None
    for a in acts:
        sp = _sport(a["type"] or a["name"])
        if sp in by and a["meters"] and (by[sp] is None or a["meters"] > by[sp]["meters"]):
            by[sp] = a
        if a["seconds"] and (longest is None or a["seconds"] > longest["seconds"]):
            longest = a
    km_to_mi = 0.621371
    for sp, label in (("run", "Longest run"), ("ride", "Longest ride")):
        a = by[sp]
        if a:
            add(label, f"{a['meters'] / 1000 * km_to_mi:.1f}", dt.datetime.fromtimestamp(a["time"], core.TZ).date(), "mi")
    if longest:
        add("Longest workout", core.fmt_dur(longest["seconds"]), dt.datetime.fromtimestamp(longest["time"], core.TZ).date(),
            "", 1)
        out[-1]["sub"] = longest["name"]

    # all-time streaks
    sl = core.daily_range("sleep_seconds", start, today)
    st = core.daily_range("steps", start, today)
    sets = [(f"Longest {core.SLEEP_GOAL_H:g}h sleep streak", {d for d, v in sl.items() if v >= core.SLEEP_GOAL_H * 3600}, "nights"),
            (f"Longest {GOAL_STEPS // 1000}K steps streak", {d for d, v in st.items() if v >= GOAL_STEPS}, "days"),
            ("Longest strength streak", _strength_days(start, today), "days")]
    for label, dates, unit in sets:
        n = _best_streak(dates)
        if n:
            add(label, str(n), _streak_end(dates, n), unit)
    # most strength days in one calendar month
    months = {}
    for d in _strength_days(start, today):
        months[(d.year, d.month)] = months.get((d.year, d.month), 0) + 1
    if months:
        (y, m), n = max(months.items(), key=lambda kv: (kv[1], kv[0]))
        add("Most strength days in a month", str(n), dt.date(y, m, 1), "days")
        out[-1]["date_label"] = f"{dt.date(y, m, 1):%B %Y}"
    first = min(sl) if sl else None
    return {"records": out, "since": f"{first:%b %Y}" if first else None}


PET_STAGES = [(0, "Seed"), (3, "Sprout"), (7, "Seedling"), (14, "Young plant"), (25, "Budding"), (40, "In bloom")]


def pet_view():
    g = goals_view() or {}
    streaks = g.get("streaks", [])
    vals = {s["label"]: s["value"] for s in streaks}
    pts = 0
    for s in streaks:
        pts += s["value"] * (2 if s["label"] == "Strength" else 1)
    stage = max(i for i, (need, _) in enumerate(PET_STAGES) if pts >= need)
    nxt = PET_STAGES[stage + 1][0] if stage + 1 < len(PET_STAGES) else None
    active = sum(1 for v in vals.values() if v > 0)
    mood = "happy" if active >= 2 else "okay" if active == 1 else "droopy"
    if mood == "droopy":
        line = "Feeling droopy. Hit any goal today to perk me up."
    elif nxt is None:
        line = "In full bloom. Keep the streaks going!"
    else:
        line = f"{nxt - pts} more streak point{'s' if nxt - pts != 1 else ''} until I grow."
    return {"stage": stage, "stage_name": PET_STAGES[stage][1], "points": pts, "next_at": nxt, "mood": mood,
            "line": line, "streaks": streaks}


def _strength_streak_row(today):
    sdays = _strength_days(today - dt.timedelta(days=400), today)
    total, this_week = _strength_week_streak(sdays, today, GOAL_STRENGTH_WEEK)
    return {"label": "Strength", "value": total,
            "unit": f"days · {min(this_week, GOAL_STRENGTH_WEEK)}/{GOAL_STRENGTH_WEEK} this week"}


def goals_view():
    import garmin_water
    import hub
    t = now()
    today = t.date()
    m_start = today.replace(day=1)
    dim = calendar.monthrange(today.year, today.month)[1]
    month_pace = today.day / dim
    goals = []

    # Strength training: share of the month's days
    sdays = _strength_days(m_start, today)
    target = math.ceil(dim * GOAL_STRENGTH_PCT / 100)
    minimum = math.ceil(dim * GOAL_STRENGTH_MIN_PCT / 100)
    left = dim - today.day
    need = max(0, target - len(sdays))
    ahead = len(sdays) >= target * month_pace - 0.5
    goals.append({"name": "Strength training",
                  "period": f"{t:%b} · {GOAL_STRENGTH_MIN_PCT:.0f}–{GOAL_STRENGTH_PCT:.0f}% of days",
                  "value": str(len(sdays)), "target": f"{target} days",
                  "pct": min(100, round(len(sdays) / target * 100)), "pace": round(month_pace * 100), "ahead": ahead,
                  "note": ("Goal reached" if need == 0 else
                           f"{need} more by {t:%b} {dim}" + (" · out of reach" if need > left + 1 else
                                                             f" · minimum is {minimum}" if len(sdays) < minimum else ""))})

    # Steps: daily average this month
    steps = core.daily_range("steps", m_start, today)
    if steps:
        avg = core.mean(steps.values())
        goals.append({"name": "Steps", "period": "Daily average this month",
                      "value": f"{avg:,.0f}", "target": f"{GOAL_STEPS:,}",
                      "pct": min(100, round(avg / GOAL_STEPS * 100)), "pace": 100, "ahead": avg >= GOAL_STEPS,
                      "note": "On target this month" if avg >= GOAL_STEPS else f"{GOAL_STEPS - avg:,.0f} a day short this month"})

    # Sleep: nights at goal this month
    sl = core.daily_range("sleep_seconds", m_start, today)
    if sl:
        hit = sum(v >= core.SLEEP_GOAL_H * 3600 for v in sl.values())
        n = len(sl)
        goals.append({"name": "Sleep", "period": f"Nights at {core.SLEEP_GOAL_H:g}h+ · {t:%b}",
                      "value": str(hit), "target": f"{n} nights", "pct": round(hit / n * 100), "pace": 100,
                      "ahead": hit == n,
                      "note": f"Hit {core.SLEEP_GOAL_H:g} hours on {hit} of {n} nights so far"})

    # Water: today vs a fixed minimum, paced across your waking day
    w = safe(garmin_water.today, None) or {}
    if w.get("connected"):
        oz = (w.get("value_ml") or 0) / 29.5735
        bed = hub.bedtime_info()
        wake_h, wake_m = hub.parse_hhmm(hub.wake_hhmm(today))
        wk = dt.datetime.combine(today, dt.time(wake_h, wake_m), core.TZ)
        bd = dt.datetime.fromisoformat(bed["iso"])
        if bd < wk:
            bd += dt.timedelta(days=1)
        pace = max(0.0, min(1.0, (t - wk).total_seconds() / max(1, (bd - wk).total_seconds())))
        goals.append({"name": "Water", "period": f"Today · {GOAL_WATER_OZ:.0f} oz minimum",
                      "value": f"{oz:.0f} oz", "target": f"{GOAL_WATER_OZ:.0f} oz",
                      "pct": min(100, round(oz / GOAL_WATER_OZ * 100)), "pace": round(pace * 100),
                      "ahead": oz >= GOAL_WATER_OZ * pace - 4,
                      "note": ("Minimum reached" if oz >= GOAL_WATER_OZ else
                               f"{GOAL_WATER_OZ - oz:.0f} oz to go · " +
                               ("on pace" if oz >= GOAL_WATER_OZ * pace - 4 else "behind pace")) + " · synced with Garmin"})

    # Intensity minutes this week (vigorous counts double, like Garmin)
    wk_start = today - dt.timedelta(days=today.weekday())
    mod = daily_values(fld("intensity_mod"), wk_start, today) if fld("intensity_mod") else {}
    vig = daily_values(fld("intensity_vig"), wk_start, today) if fld("intensity_vig") else {}
    if mod or vig:
        mins = round(sum(mod.values()) + 2 * sum(vig.values()))
        pace = (today.weekday() + 1) / 7
        goals.append({"name": "Intensity minutes", "period": "This week", "value": str(mins),
                      "target": str(GOAL_INTENSITY_WEEK), "pct": min(100, round(mins / GOAL_INTENSITY_WEEK * 100)),
                      "pace": round(pace * 100), "ahead": mins >= GOAL_INTENSITY_WEEK * pace,
                      "note": ("Goal reached" if mins >= GOAL_INTENSITY_WEEK else
                               f"{'On pace' if mins >= GOAL_INTENSITY_WEEK * pace else 'Behind pace'} · "
                               f"{GOAL_INTENSITY_WEEK - mins} to go by Sunday")})

    # Streaks
    look = today - dt.timedelta(days=60)
    sl60 = core.daily_range("sleep_seconds", look, today)
    st60 = core.daily_range("steps", look, today)
    streaks = [
        {"label": f"{core.SLEEP_GOAL_H:g}h sleep", "value": _streak({d for d, v in sl60.items() if v >= core.SLEEP_GOAL_H * 3600}, today), "unit": "nights"},
        {"label": "10K steps" if GOAL_STEPS == 10000 else f"{GOAL_STEPS:,} steps",
         "value": _streak({d for d, v in st60.items() if v >= GOAL_STEPS}, today), "unit": "days"},
        _strength_streak_row(today),
    ]
    hist = safe(lambda: garmin_water.history(14), {}) or {}
    if hist:
        streaks.append({"label": "Water minimum", "unit": "days",
                        "value": _streak({dt.date.fromisoformat(k) for k, ml in hist.items()
                                          if ml / 29.5735 >= GOAL_WATER_OZ}, today)})
    return {"goals": goals, "streaks": streaks}


# ---------- Fitness: VO2 max, training load, race predictions, stress ----------
def _series(metric, days):
    end = dt.date.today()
    try:
        d = core.daily_range(metric, end - dt.timedelta(days=days), end)
    except Exception:  # noqa: BLE001
        return []
    return [(k, float(v)) for k, v in sorted(d.items()) if core.valid(metric, v)]


def _race(sec):
    sec = int(round(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _activity_load(out):
    """Training load from your workouts when Garmin's daily load isn't stored: last 7 days vs your 4-week average."""
    today = dt.date.today()
    acts = core.activities(today - dt.timedelta(days=55), today)
    if not acts:
        return None
    use_load = any(a.get("load") for a in acts)
    val = (lambda a: a.get("load") or 0) if use_load else (lambda a: a["seconds"] / 60)
    daily = {}
    for a in acts:
        d = dt.datetime.fromtimestamp(a["time"], core.TZ).date()
        daily[d] = daily.get(d, 0) + val(a)
    def window(end, days):
        return sum(v for d, v in daily.items() if end - dt.timedelta(days=days) < d <= end)
    acute = window(today, 7)
    chronic = window(today, 28) / 4
    enough = min(daily) <= today - dt.timedelta(days=21)  # need ~4 weeks before "usual" means anything
    ratio = acute / chronic if chronic and enough else None
    word = ("building your baseline" if ratio is None else "Detraining" if ratio < 0.8 else "Productive" if ratio <= 1.3
            else "High, ease off soon" if ratio <= 1.5 else "Overreaching")
    pts = [round(window(today - dt.timedelta(days=i), 7)) for i in range(27, -1, -1)]
    line = [round(window(today - dt.timedelta(days=i), 28) / 4) for i in range(27, -1, -1)]
    out["charts"].append({"label": f"{'Training load' if use_load else 'Training time (min)'} · rolling 7 days", "points": pts, "line": line})
    if use_load:
        value, unit = round(acute), ""
    else:
        value, unit = (f"{int(acute // 60)}h {int(acute % 60):02d}m" if acute >= 60 else f"{round(acute)}m"), ""
    return {"key": "load", "label": "Training load" if use_load else "Training time", "value": value, "unit": unit,
            "note": f"7 days · {word}" + (f" ({ratio:.2f}× usual)" if ratio else "")}


def fitness_view():
    """Garmin fitness numbers Garmin-Grafana stores, for Trends > Fitness. Only what's found is shown."""
    out = {"cards": [], "races": [], "charts": []}
    vo = _series("vo2max", 400)
    if vo:
        last_d = vo[-1][0]
        first = next((v for d, v in vo if d >= last_d - dt.timedelta(days=90)), vo[0][1])
        age = (dt.date.today() - last_d).days
        if age > 14:
            note = f"Last updated {last_d.strftime('%b')} {last_d.day}. Needs an outdoor run with GPS"
        elif len(vo) > 1 and round(vo[-1][1] - first, 1):
            note = f"{'+' if vo[-1][1] - first >= 0 else ''}{round(vo[-1][1] - first, 1)} in 90 days"
        else:
            note = "Running"
        out["cards"].append({"key": "vo2max", "label": "VO2 max", "value": round(vo[-1][1], 1), "unit": "", "note": note})
        if len(vo) > 2:
            out["charts"].append({"label": "VO2 max · past year", "points": [round(v, 1) for _, v in vo[-60:]]})
    vc = _series("vo2max_cycling", 90)
    if vc:
        out["cards"].append({"key": "vo2c", "label": "VO2 max (cycling)", "value": round(vc[-1][1], 1), "unit": "", "note": ""})
    acute, chronic = _series("load_acute", 60), _series("load_chronic", 60)
    if acute:
        a = acute[-1][1]
        c = chronic[-1][1] if chronic else None
        ratio = a / c if c else None
        word = ("" if ratio is None else "Detraining" if ratio < 0.8 else "Productive" if ratio <= 1.3
                else "High, ease off soon" if ratio <= 1.5 else "Overreaching")
        out["cards"].append({"key": "load", "label": "Training load", "value": round(a), "unit": "",
                             "note": f"7-day · {word}" + (f" ({ratio:.2f}× usual)" if ratio else "")})
        out["charts"].append({"label": "Training load · 60 days", "points": [round(v) for _, v in acute],
                              "line": [round(v) for _, v in chronic] if chronic else None})
    if not acute:
        out["cards"].extend(c for c in [_activity_load(out)] if c)
    fa = _series("fitness_age", 120)
    if fa:
        real, best = _series("age_real", 120), _series("fitness_age_best", 120)
        bits = []
        if real and real[-1][1] - fa[-1][1] >= 0.5:
            bits.append(f"{round(real[-1][1] - fa[-1][1])} years under your age")
        if best and best[-1][1] < fa[-1][1] - 0.5:
            bits.append(f"{round(best[-1][1])} possible")
        out["cards"].append({"key": "fitness_age", "label": "Fitness age", "value": round(fa[-1][1], 1), "unit": "",
                             "note": " · ".join(bits)})
    for key, label in (("endurance", "Endurance score"), ("hill", "Hill score"),
                       ("spo2", "Avg SpO2"), ("respiration", "Breathing rate")):
        sr = _series(key, 60)
        if sr:
            unit = {"spo2": "%", "respiration": "brpm"}.get(key, "")
            avg = sum(v for _, v in sr[-30:]) / len(sr[-30:])
            note = f"30-day avg {round(avg, 1) if key == 'respiration' else round(avg)}" if len(sr) > 3 else ""
            out["cards"].append({"key": key, "label": label, "value": round(sr[-1][1], 1) if key == "respiration" else round(sr[-1][1]),
                                 "unit": unit, "note": note})
    st = _series("stress", 30)
    if st:
        avg = sum(v for _, v in st) / len(st)
        out["cards"].append({"key": "stress", "label": "Avg stress", "value": round(st[-1][1]), "unit": "",
                             "note": f"30-day avg {round(avg)} · {'low' if avg < 26 else 'medium' if avg < 51 else 'high'}"})
        out["charts"].append({"label": "Stress · 30 days", "points": [round(v) for _, v in st]})
    for key, label in (("race_5k", "5K"), ("race_10k", "10K"), ("race_half", "Half marathon"), ("race_marathon", "Marathon")):
        sr = _series(key, 120)
        if sr:
            now_s, old_s = sr[-1][1], sr[0][1]
            ch = round(old_s - now_s) if len(sr) > 1 else 0
            out["races"].append({"label": label, "time": _race(now_s), "change": ch or None,
                                 "change_label": (f"{_race(abs(ch))} {'faster' if ch > 0 else 'slower'}" if abs(ch) >= 5 else "")})
    out["empty"] = not (out["cards"] or out["races"])
    return out


# ---------------------------------------------------------------- weekly recap
def recap_view():
    """Last full Monday-Sunday week, for the shareable recap card."""
    today = now().date()
    end = _week_start(today) - dt.timedelta(days=1)          # last Sunday
    start = end - dt.timedelta(days=6)                       # the Monday before
    p_end, p_start = start - dt.timedelta(days=1), start - dt.timedelta(days=7)

    def rng(metric, a, b):
        try:
            return list(core.daily_range(metric, a, b).values())
        except Exception:  # noqa: BLE001
            return []

    avg = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    out = {"label": f"{start.strftime('%b')} {start.day} – {end.strftime('%b') + ' ' if end.month != start.month else ''}{end.day}",
           "start": start.isoformat(), "end": end.isoformat(), "tiles": []}

    sl, psl = rng("sleep_seconds", start, end), rng("sleep_seconds", p_start, p_end)
    if sl:
        a = avg(sl)
        goal = core.SLEEP_GOAL_H * 3600
        diff = (a - avg(psl)) / 60 if psl else None
        out["tiles"].append({"key": "sleep", "label": "Sleep", "value": f"{int(a // 3600)}h {int(a % 3600 // 60):02d}m",
                             "note": f"{sum(1 for v in sl if v >= goal)} of {len(sl)} nights at goal"
                             + (f" · {'+' if diff >= 0 else '−'}{abs(round(diff))}m vs week before" if diff is not None and abs(diff) >= 1 else "")})
    st = rng("steps", start, end)
    if st:
        out["tiles"].append({"key": "steps", "label": "Steps", "value": f"{round(avg(st)):,}",
                             "note": f"a day · goal hit {sum(1 for v in st if v >= GOAL_STEPS)} of {len(st)} days"})
    hrv, phrv = rng("hrv", start, end), rng("hrv", p_start, p_end)
    if hrv:
        ch = round((avg(hrv) - avg(phrv)) / avg(phrv) * 100) if phrv else None
        out["tiles"].append({"key": "hrv", "label": "HRV", "value": f"{round(avg(hrv))} ms",
                             "note": f"{'+' if ch >= 0 else '−'}{abs(ch)}% vs week before" if ch is not None else "average"})
    try:
        sdays = _strength_days(start, end)
        goal_w = GOAL_STRENGTH_WEEK
        row = safe(lambda: _strength_streak_row(today), {}) or {}
        out["tiles"].append({"key": "strength", "label": "Strength", "value": f"{len(sdays)} of {goal_w}",
                             "note": ("Week counted toward your streak" if len(sdays) >= goal_w else "Short of the weekly goal")
                             + (f" · {row['value']}-day streak" if row.get("value") else "")})
    except Exception:  # noqa: BLE001
        pass
    try:
        import history
        t0 = dt.datetime.combine(start, dt.time(), core.TZ)
        t1 = dt.datetime.combine(end + dt.timedelta(days=1), dt.time(), core.TZ)
        by, total = {}, 0
        for _, ms, _, artist, _ in history.plays(t0, t1):
            by[artist] = by.get(artist, 0) + ms
            total += ms
        if by:
            top = max(by, key=by.get)
            out["tiles"].append({"key": "music", "label": "Top artist", "value": top,
                                 "note": f"{round(by[top] / 3.6e6, 1)}h of {round(total / 3.6e6, 1)}h listened"})
    except Exception:  # noqa: BLE001
        pass
    try:
        import hardcover
        rd = hardcover.read_days_between(start, end)
        fin = hardcover.finished_between(start, end) or []
        if rd is not None:
            out["tiles"].append({"key": "reading", "label": "Reading", "value": f"{rd} of 7 days",
                                 "note": (f"Finished {fin[0]['title']}" if len(fin) == 1 else f"Finished {len(fin)} books" if fin
                                          else f"{hardcover.streak()}-day streak" if hardcover.streak() else "")})
    except Exception as e:  # noqa: BLE001
        core.log(f"recap reading: {e}")
    try:
        import money
        if money.actual_ready():
            spent, prev = money.spending(start, end), money.spending(p_start, p_end)
            out["tiles"].append({"key": "money", "label": "Spent", "value": money.money_fmt(spent),
                                 "note": (f"{money.money_fmt(abs(spent - prev))} {'more' if spent > prev else 'less'} than the week before") if prev else ""})
    except Exception as e:  # noqa: BLE001
        core.log(f"recap money: {e}")

    import coach
    out["training"] = safe(lambda: coach.week_summary(start, end))

    keys = {t["key"]: t for t in out["tiles"]}
    if "sleep" in keys and sl and avg(sl) >= core.SLEEP_GOAL_H * 3600 * 0.97:
        out["headline"] = "A well-rested week."
    elif "strength" in keys and keys["strength"]["value"].startswith(str(GOAL_STRENGTH_WEEK)):
        out["headline"] = "Strength goal hit."
    elif st and avg(st) >= GOAL_STEPS:
        out["headline"] = "You kept moving."
    else:
        out["headline"] = "Your week in review."
    out["empty"] = not out["tiles"]
    return out
