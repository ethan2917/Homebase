"""Training extras built on the workouts in training.py: the next workout with weights to beat,
fresh and overdue muscles, a deload hint, strength per pound, goal pace, recovery patterns,
new-record celebrations and the training part of the weekly recap.

Everything takes the saved data (d) from training.current(), so it also sees synced weigh-ins and food.
"""
import datetime as dt
import statistics
import time

import training as tr

core = None  # set by homebase.wire_modules()
FRESH_AFTER = 2        # days after a session before a muscle counts as fresh again
STALL = 3              # look at up to this many sessions in a row without progress
HRV_DROP = -5          # percent, last 7 nights against the 4 weeks before
LATE_HOUR = 18         # a workout that starts at or after this is a late one
MIN_NIGHTS = 6         # nights needed on each side of a recovery comparison
CELEBRATE_DAYS = 3     # how long the plant wears its medal
PR_MAX_AGE = 14        # records older than this at import aren't news


def _today():
    return dt.datetime.now(core.TZ).date()


def _day(s):
    return dt.date.fromisoformat(s)


def _safe(fn, default=None):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        core.log(f"coach: {type(e).__name__}: {e}")
        return default


def _done(d, today):
    return [k for k in sorted(d["days"]) if d["days"][k]["ex"] and k <= today.isoformat()]


# --------------------------------------------------------------------------
# Next workout
# --------------------------------------------------------------------------
def _matched(program, names):
    """The program workout these exercises belong to, if they cover at least half of the session."""
    w, n = tr._match_workout(program, names)
    return w if w and n * 2 >= len(names) else None


def next_workout(d, program, today):
    """The workout after your last one in program order, with what you lifted last time."""
    days, done = d["days"], _done(d, today)
    if not program or not done:
        return None
    matched = {k: _matched(program, set(days[k]["ex"])) for k in done}
    last = next((k for k in reversed(done) if matched[k]), None)
    if not last:
        return None
    ws = program["workouts"]
    w = ws[(next(i for i, x in enumerate(ws) if x is matched[last]) + 1) % len(ws)]
    ex = []
    for x in w["exercises"]:
        had = [k for k in done if x["name"] in days[k]["ex"]]
        # the same exercise can sit in two workouts with different reps: compare like with like
        k = next((k for k in reversed(had) if matched[k] is w), had[-1] if had else None)
        e = days[k]["ex"][x["name"]] if k else {}
        ex.append({"name": x["name"], "reps": x["reps"].replace(" - ", "–"), "beat": tr._top_label(e, d["unit"]),
                   "when": tr._ago(_day(k), today) if k else None})
    newer = _watch_sessions_after(done[-1], today)
    return {"name": w["name"], "exercises": ex, "done_today": done[-1] == today.isoformat(),
            "after": {"name": matched[last]["name"], "when": tr._ago(_day(last), today)}, "missing": newer,
            "note": (f"{newer} newer workout{'s' if newer != 1 else ''} on your watch {'are' if newer != 1 else 'is'}n't in your export yet"
                     if newer else "")}


def _watch_sessions_after(last, today):
    """Days with a strength activity on the watch since the newest day in the export."""
    import trends
    start = _day(last) + dt.timedelta(days=1)
    if start > today:
        return 0
    acts = _safe(lambda: trends._activity_rows(start, today), {}) or {}
    return len({dt.datetime.fromtimestamp(int(k), core.TZ).date() for k, a in acts.items() if trends._sport(a["type"]) == "strength"})


# --------------------------------------------------------------------------
# Fresh and overdue muscles
# --------------------------------------------------------------------------
def freshness(d, today):
    """{body region: worked, fresh or due} for muscles trained in the last 30 days."""
    last = {}
    for k, day in d["days"].items():
        ago = (today - _day(k)).days
        if 0 <= ago <= 30:
            for r, (muscles, _) in tr.REGIONS.items():
                if tr._group_sets(day["muscles"], muscles) >= 1:
                    last[r] = min(last.get(r, ago), ago)
    return {r: "due" if n >= tr.DUE_DAYS else "fresh" if n >= FRESH_AFTER else "worked" for r, n in last.items()}


# --------------------------------------------------------------------------
# Deload hint
# --------------------------------------------------------------------------
def _stalled(vals):
    """How many of the newest sessions in a row (up to STALL) didn't beat the one before them."""
    return max((n for n in range(1, min(STALL, len(vals) - 1) + 1) if max(vals[-n:]) <= vals[-n - 1] * 1.005), default=0)


def _hrv_change(today):
    """Percent: average of the last 7 nights against the 28 before. None without enough nights."""
    h = core.daily_range("hrv", today - dt.timedelta(days=34), today)
    new = [v for k, v in h.items() if (today - k).days < 7]
    old = [v for k, v in h.items() if 7 <= (today - k).days < 35]
    if len(new) < 4 or len(old) < 10:
        return None
    return round((core.mean(new) / core.mean(old) - 1) * 100)


def deload(d, lifts, today):
    done = _done(d, today)
    if not done or (today - _day(done[-1])).days > 14:
        return None  # too old to say anything about this week
    since = (_day(done[-1]) - dt.timedelta(days=28)).isoformat()
    now = [x for x in lifts if x["last"] >= since]
    stalls = [(x["name"], _stalled([p[1] for p in x["points"]])) for x in now]
    stuck = sorted((s for s in stalls if s[1] >= 2), key=lambda s: -s[1])
    hrv = _safe(lambda: _hrv_change(today))

    def sets(a, b):  # total sets between a and b days before the last workout
        end = _day(done[-1])
        return sum(e.get("sets") or 0 for k in done if a <= (end - _day(k)).days < b for e in d["days"][k]["ex"].values())
    easing = 0 < sets(0, 7) < 0.6 * sets(7, 28) / 3
    show = len(stuck) >= 2 and len(stuck) * 2 >= len(now) and hrv is not None and hrv <= HRV_DROP and not easing
    if show:
        more = len(stuck) - 2
        names = f"{stuck[0][0]}, {stuck[1][0]} and {more} more" if more else f"{stuck[0][0]} and {stuck[1][0]}"
        text = (f"Consider a lighter week. {names} haven't gone up in {min(s[1] for s in stuck)} or more sessions, "
                f"and your HRV is {-hrv}% below its usual level.")
    else:
        text = f"{len(stuck)} of {len(now)} lifts have stalled" + (
            "" if hrv is None else ", and HRV is steady" if abs(hrv) < 3 else f", and HRV is {'up' if hrv > 0 else 'down'} {abs(hrv)}%")
        text = f"No deload needed. {text}." if not easing else "Your latest week was already a light one."
    return {"show": show, "text": text, "stalled": [s[0] for s in stuck], "lifts": len(now), "hrv_pct": hrv}


# --------------------------------------------------------------------------
# Strength per pound and goal pace
# --------------------------------------------------------------------------
def weight_trend(d):
    """{date: trend weight}: the app's own trend, carried on with newer weigh-ins."""
    import weight
    out = dict(d["trend"])
    end = max(out, default="")
    t = out.get(end)
    for k in sorted(k for k in d["weight"] if k > end):
        w = d["weight"][k][0]
        if w:
            t = w if t is None else t + weight.SMOOTH * (w - t)
            out[k] = round(t, 2)
    return dict(sorted(out.items()))


def add_per_weight(lifts, trend):
    """Each lift's estimated max as a multiple of body weight that day, as x["rel"]."""
    import bisect
    keys = list(trend)
    for x in lifts:
        rel = []
        for k, v in x["points"]:
            i = bisect.bisect_right(keys, k) - 1
            if i >= 0 and (_day(k) - _day(keys[i])).days <= 14 and trend[keys[i]]:
                rel.append([k, round(v / trend[keys[i]], 3)])
        x["rel"] = rel


def _cutting(d, trend):
    g = d.get("goal")
    if g and g.get("start_weight"):
        return g["weight"] < g["start_weight"]
    if not trend:
        return False
    end = max(trend)
    was = [v for k, v in trend.items() if 21 <= (_day(end) - _day(k)).days <= 35]
    return bool(was) and trend[end] < core.mean(was) * 0.99


def relative(d, lifts, trend):
    """While cutting: how strength has moved against body weight over 8 weeks."""
    if not _cutting(d, trend):
        return None
    end = max((x["rel"][-1][0] for x in lifts if x["rel"]), default=None)
    if not end:
        return None
    since = (_day(end) - dt.timedelta(days=56)).isoformat()
    rel, raw = [], []
    for x in lifts:
        a, b = [p for p in x["rel"] if p[0] >= since], dict(x["points"])
        if len(a) >= 3 and (_day(a[-1][0]) - _day(a[0][0])).days >= 21:
            rel.append(a[-1][1] / a[0][1] - 1)
            raw.append(b[a[-1][0]] / b[a[0][0]] - 1)
    if len(rel) < 2:
        return None
    r, w = round(statistics.median(rel) * 100, 1), round(statistics.median(raw) * 100, 1)
    unit = "pound" if d["unit"] == "lb" else "kilo"
    how = "is holding steady" if abs(r) < 1 else f"is {'up' if r > 0 else 'down'} {abs(r):g}%"
    return {"pct": r, "max_pct": w, "lifts": len(rel),
            "text": f"Strength per {unit} of body weight {how} over 8 weeks, across {len(rel)} lifts."}


def cut(d, body, trend, today):
    """Trend weight against the straight line from your goal's start to its planned finish."""
    g, shown = d.get("goal"), (body or {}).get("goal")
    if not g or not shown or shown["reached"] or not g.get("start") or not g.get("start_weight") or not trend:
        return None
    start, w0, goal, end = _day(g["start"]), g["start_weight"], g["weight"], _day(max(trend))
    if end < start:
        return None
    w0 = trend.get(g["start"], w0)  # the plan starts from your trend, not that morning's scale reading
    now, unit = trend[end.isoformat()], d["unit"]
    out = {"start": g["start"], "start_weight": round(w0, 1), "goal": shown["weight"], "now": round(now, 1), "unit": unit,
           "losing": goal < w0, "date": shown["date"], "plan_date": None, "diff": None,
           "points": [[k, round(v, 1)] for k, v in trend.items() if k >= g["start"]]}
    days = g.get("days") or (abs(w0 - goal) / (w0 * g["rate"] / 100) * 7 if g.get("rate") else None)
    likely = f"Likely {tr._short(_day(shown['date']))}" if shown["date"] else "No finish date while your weight isn't moving toward the goal"
    if not days:
        out["text"] = f"{likely}. Send a new MacroFactor export to compare with your planned pace."
        return out
    finish = start + dt.timedelta(days=round(days))
    planned = w0 + (goal - w0) * min(1, (end - start).days / max(1, (finish - start).days))
    diff = (now - planned) * (1 if goal < w0 else -1)  # above zero = behind
    out.update(plan_date=finish.isoformat(), planned=round(planned, 1), diff=round(diff, 1))
    state = "Right on plan" if abs(diff) < 0.3 else f"{abs(diff):.1f} {unit} {'behind' if diff > 0 else 'ahead of'} plan"
    out["state"] = state
    out["text"] = f"{state}. {likely}, planned {tr._short(finish)}."
    return out


# --------------------------------------------------------------------------
# Recovery patterns
# --------------------------------------------------------------------------
def _gap(a, b):
    """Difference of two averages, or 0 when it could easily be chance (Welch's t under 2)."""
    diff = core.mean(a) - core.mean(b)
    se = (statistics.variance(a) / len(a) + statistics.variance(b) / len(b)) ** .5
    return diff if se == 0 or abs(diff) / se >= 2 else 0


def recovery(d, today):
    """What the night after looks like: high protein, late workouts and hard days."""
    import hub
    import trends
    start = today - dt.timedelta(days=180)
    hrv = core.daily_range("hrv", start - dt.timedelta(days=28), today)
    score = core.daily_range("sleep_score", start, today)
    with hub._lock:
        off = {k for k, e in hub.load_logs()["days"].items() if e.get("off")}
    # HRV drifts over months, so each night is compared with the 4 weeks before it
    hrv_rel = {}
    for k, v in hrv.items():
        base = [hrv[x] for x in (k - dt.timedelta(days=i) for i in range(1, 29)) if x in hrv]
        if k >= start and len(base) >= 10:
            hrv_rel[k] = (v / core.mean(base) - 1) * 100
    acts = {}
    for k, a in trends._activity_rows(start, today).items():
        t = dt.datetime.fromtimestamp(int(k), core.TZ)
        x = acts.setdefault(t.date(), {"late": False, "load": 0, "min": 0})
        x["late"] |= t.hour >= LATE_HOUR
        x["load"] += a.get("load") or 0
        x["min"] += a["seconds"] / 60
    days = [start + dt.timedelta(days=i) for i in range((today - start).days)]
    days = [x for x in days if x.isoformat() not in off]
    splits = []
    full = d.get("food_through") or max(d["food"], default="")  # today's food is still being logged
    prot = {_day(k): v["protein"] for k, v in d["food"].items() if v.get("protein") and _day(k) >= start and k <= full}
    mid = round(statistics.median(prot.values())) if prot else 0
    if prot and mid <= min(prot.values()):  # most days are the same: split above it instead
        mid = min((v for v in prot.values() if v > mid), default=0)
    splits.append(("protein", "Higher-protein days", f"{mid} g or more, against days under that",
                   [x for x in days if prot.get(x, 0) >= mid > 0], [x for x in days if x in prot and prot[x] < mid], "days with protein logged"))
    late = f"{LATE_HOUR % 12 or 12} PM"
    splits.append(("late", f"Workouts after {late}", "against days you trained earlier",
                   [x for x in days if x in acts and acts[x]["late"]], [x for x in days if x in acts and not acts[x]["late"]], "workouts at each time of day"))
    key = "load" if any(a["load"] for a in acts.values()) else "min"
    size = sorted(a[key] for a in acts.values())
    top = size[len(size) * 2 // 3] if size else 0
    splits.append(("load", "Your hardest days", "top third by training load, against all other days" if key == "load" else "your longest training days, against all other days",
                   [x for x in days if x in acts and acts[x][key] >= top > 0], [x for x in days if x not in acts or acts[x][key] < top], "training days"))
    out = []
    for kind, title, versus, yes, no, need in splits:
        bits, n = [], 0
        for data, least, say in ((hrv_rel, 2, lambda g: f"HRV {abs(g):.0f}% {'higher' if g > 0 else 'lower'}"),
                                 (score, 2, lambda g: f"sleep score {abs(g):.0f} {'higher' if g > 0 else 'lower'}")):
            night = lambda ds: [data[x + dt.timedelta(days=1)] for x in ds if x + dt.timedelta(days=1) in data]  # noqa: B023,E731
            a, b = night(yes), night(no)
            if len(a) < MIN_NIGHTS or len(b) < MIN_NIGHTS:
                continue
            n, g = max(n, len(a)), _gap(a, b)
            if abs(g) >= least:
                bits.append((g, say(g)))
        if not n:
            out.append({"key": kind, "title": title, "versus": versus, "ready": False, "text": f"Needs more {need}", "tone": "neutral", "nights": 0})
            continue
        s = ", ".join(b[1] for b in bits) or "No clear difference"
        tone = "neutral" if not bits or len({b[0] > 0 for b in bits}) > 1 else "good" if bits[0][0] > 0 else "bad"
        out.append({"key": kind, "title": title, "versus": versus, "ready": True, "text": s[0].upper() + s[1:], "tone": tone, "nights": n})
    return out


# --------------------------------------------------------------------------
# New records
# --------------------------------------------------------------------------
def new_records(old, new):
    """Records this import added, newest first. Nothing on the very first import, when everything is new."""
    if not old:
        return []
    was, prs = tr.find_prs(old["days"]), tr.find_prs(new["days"])
    oldest = (_today() - dt.timedelta(days=PR_MAX_AGE)).isoformat()
    out = [{"name": ex, "date": k, "detail": tr._top_label(new["days"][k]["ex"][ex], new["unit"]), "gain": gain}
           for k in sorted(prs, reverse=True) if k >= oldest for ex, gain in sorted(prs[k].items(), key=lambda x: -x[1])
           if ex not in was.get(k, {})]
    return out[:6]


def celebration(d):
    """The latest new records, while they're still news."""
    c = d.get("celebrate")
    if not c or not c.get("prs") or time.time() - c["at"] > CELEBRATE_DAYS * 86400:
        return None
    n = len(c["prs"])
    return {"id": c["at"], "count": n, "unit": d["unit"], "prs": c["prs"],
            "title": "New personal record" if n == 1 else f"{n} new personal records"}


# --------------------------------------------------------------------------
# For the screens
# --------------------------------------------------------------------------
def extend(v, d, program, today):
    """Adds the extras to the Train tab's data."""
    trend = _safe(lambda: weight_trend(d), {}) or {}
    _safe(lambda: add_per_weight(v["lifts"], trend))
    for x in v["lifts"]:
        x.setdefault("rel", [])
    return {**v, "next": _safe(lambda: next_workout(d, program, today)), "fresh": _safe(lambda: freshness(d, today), {}),
            "deload": _safe(lambda: deload(d, v["lifts"], today)), "relative": _safe(lambda: relative(d, v["lifts"], trend)),
            "cut": _safe(lambda: cut(d, v["body"], trend, today)), "recovery": _safe(lambda: recovery(d, today), []),
            "celebrate": _safe(lambda: celebration(d))}


def summary():
    """The small part the Today screen and the widget need."""
    import trends
    v = trends.cached("training", 300, tr.view)
    if v.get("empty"):
        return None
    return {"next": v["next"], "fresh": v["fresh"], "due_text": v["due_text"], "celebrate": v["celebrate"],
            "deload": v["deload"]["text"] if v["deload"] and v["deload"]["show"] else None}


def week_summary(start, end):
    """One Monday to Sunday week for the recap. None when the export has no workouts in it."""
    d = tr.current()
    if not d:
        return None
    keys = [k for k in d["days"] if start.isoformat() <= k <= end.isoformat() and (d["days"][k]["ex"] or d["days"][k]["muscles"])]
    if not keys:
        return None
    mu, tg, prs = tr._sum_muscles(d["days"], keys), tr._targets(), tr.find_prs(d["days"])
    groups = [{"name": n, "sets": tr._nice(s), "ok": s >= tg[size][0]} for n, ms, size in tr.GROUPS if (s := tr._group_sets(mu, ms)) >= 1]
    a = tr._adherence(d, tr._current_program(d, end), {"start": start.isoformat()})
    names = [ex for k in sorted(keys) for ex in prs.get(k, {})]
    return {"sessions": len(keys), "sets": tr._nice(sum(e.get("sets") or 0 for k in keys for e in d["days"][k]["ex"].values())),
            "muscles": sorted(groups, key=lambda g: -g["sets"]), "prs": list(dict.fromkeys(names)),
            "program": {"done": sum(w["done"] for w in a["workouts"]), "total": sum(w["total"] for w in a["workouts"])} if a else None}
