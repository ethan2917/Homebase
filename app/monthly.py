"""Monthly report: goal results, averages vs the month before, best days.

Sent on the 1st at 9 AM for the month that just ended. Uses the same page
style as the weekly report and shows up in the reports index.
"""
import calendar
import datetime as dt
import html
import math
import os

core = None  # set by homebase.wire_modules()
SEND_HOUR = int(os.getenv("MONTHLY_REPORT_HOUR", "9"))


def _month_days(year, month):
    n = calendar.monthrange(year, month)[1]
    return [dt.date(year, month, d) for d in range(1, n + 1)]


def _prev(year, month):
    return (year - 1, 12) if month == 1 else (year, month - 1)


def _km(m):
    return f" · {m / 1000:.0f} km" if m else ""


def _goal_rows(days, year, month):
    """[(name, result text, met: True/False/None, detail)]"""
    import garmin_water
    import trends
    out = []
    n = len(days)
    first, last = days[0], days[-1]

    s_days = trends._strength_days(first, last)
    target = math.ceil(n * trends.GOAL_STRENGTH_PCT / 100)
    minimum = math.ceil(n * trends.GOAL_STRENGTH_MIN_PCT / 100)
    k = len(s_days)
    out.append(("Strength training", f"{k} of {n} days",
                True if k >= target else (None if k >= minimum else False),
                f"goal {target}, minimum {minimum}"))

    steps = core.daily_range("steps", first, last)
    if steps:
        avg = core.mean(steps.values())
        out.append(("Steps", f"{avg:,.0f} a day", avg >= trends.GOAL_STEPS, f"goal {trends.GOAL_STEPS:,}"))

    sl = core.daily_range("sleep_seconds", first, last)
    if sl:
        hit = sum(v >= core.SLEEP_GOAL_H * 3600 for v in sl.values())
        out.append((f"Sleep {core.SLEEP_GOAL_H:g}h+", f"{hit} of {len(sl)} nights",
                    hit >= 0.8 * len(sl), f"average {core.fmt_dur(core.mean(sl.values()))}"))

    try:
        if garmin_water.has_tokens():
            today = dt.datetime.now(core.TZ).date()
            hist = garmin_water.history(min(62, (today - first).days + 1))
            vals = {d: hist.get(d.isoformat()) for d in days if d.isoformat() in hist and d < today}
            if vals:
                goal_ml = garmin_water.GOAL_ML
                hit = sum(v >= goal_ml - 1 for v in vals.values())
                avg_oz = core.mean(vals.values()) / 29.5735
                out.append((f"Water {goal_ml / 29.5735:.0f} oz", f"{hit} of {len(vals)} days",
                            hit >= 0.8 * len(vals), f"average {avg_oz:.0f} oz"))
    except Exception as e:  # noqa: BLE001
        core.log(f"monthly: water history unavailable ({e})")

    mod = trends.daily_values(trends.fld("intensity_mod"), first, last) if trends.fld("intensity_mod") else {}
    vig = trends.daily_values(trends.fld("intensity_vig"), first, last) if trends.fld("intensity_vig") else {}
    if mod or vig:
        weeks = {}
        for d in days:
            wk = d - dt.timedelta(days=d.weekday())
            weeks[wk] = weeks.get(wk, 0) + mod.get(d, 0) + 2 * vig.get(d, 0)
        full = [v for wk, v in weeks.items() if wk >= first and wk + dt.timedelta(days=6) <= last] or list(weeks.values())
        hit = sum(v >= trends.GOAL_INTENSITY_WEEK for v in full)
        out.append(("Intensity minutes", f"{hit} of {len(full)} weeks", hit == len(full),
                    f"goal {trends.GOAL_INTENSITY_WEEK} a week"))
    return out


def build_monthly(state, year, month):
    import weight
    days = _month_days(year, month)
    py, pm = _prev(year, month)
    prev_days = _month_days(py, pm)
    metrics = [m for m, *_ in core.WEEK_TILES]
    data = {m: core.daily_range(m, prev_days[0], days[-1]) for m in metrics}

    def avg(m, ds):
        return core.mean([data[m].get(d) for d in ds])

    readiness = {h["date"]: h["score"] for h in state.get("readiness", [])}
    r_this = core.mean([readiness.get(d.isoformat()) for d in days])
    r_prev = core.mean([readiness.get(d.isoformat()) for d in prev_days])
    acts = core.activities(days[0], days[-1])
    prev_acts = core.activities(prev_days[0], prev_days[-1])
    act_s = sum(a["seconds"] for a in acts)
    prev_s = sum(a["seconds"] for a in prev_acts)

    def delta(cur, prev, hib, kind):
        return core.delta_html(cur, prev, hib, kind).replace("last week", "last month")

    tiles = []
    if r_this is not None:
        tiles.append(("Avg readiness", f"{r_this:.0f}", delta(r_this, r_prev, True, "abs")))
    for m, label, f, hib in core.WEEK_TILES[1:]:
        cur = avg(m, days)
        if cur is None:
            continue
        tiles.append((label, f(cur), delta(cur, avg(m, prev_days), hib, "pct" if m in ("steps", "hrv") else "abs")))
    tiles.append(("Active time", core.fmt_dur(act_s) if acts else "0m", delta(act_s, prev_s, True, "sleep_seconds")))
    wc = weight.month_change(days[0], days[-1])
    if wc:
        sign = "+" if wc["change"] > 0 else ""
        tiles.append(("Weight trend", f"{wc['end']} {weight.UNIT}",
                      f'<div class="delta muted">{sign}{wc["change"]} {weight.UNIT} this month</div>'))

    goals = _goal_rows(days, year, month)
    mark = {True: ("good", "Met"), None: ("warn", "Minimum"), False: ("bad", "Missed")}
    goal_html = "".join(
        f'<tr><td>{html.escape(n)}</td><td><b>{html.escape(r)}</b> <span class="muted">· {html.escape(det)}</span></td>'
        f'<td class="{mark[ok][0]}" style="text-align:right">{mark[ok][1]}</td></tr>' for n, r, ok, det in goals)
    goal_card = (f'<div class="card"><h2>Goals</h2><table>{goal_html}</table></div>' if goals else "")

    wins, watch = [], []
    for name, res, ok, det in goals:
        if ok is True:
            wins.append(f"{name}: {res}")
        elif ok is False:
            watch.append(f"{name}: {res} ({det})")
    if readiness:
        rd = {d: readiness.get(d.isoformat()) for d in days if readiness.get(d.isoformat()) is not None}
        if rd:
            b = max(rd, key=rd.get)
            w = min(rd, key=rd.get)
            wins.append(f"Best readiness: {rd[b]:.0f} on {b:%a %b %-d}")
            if rd[w] < 50:
                watch.append(f"Lowest readiness: {rd[w]:.0f} on {w:%a %b %-d}")
    ds = data["sleep_seconds"]
    best = max((d for d in days if d in ds), key=lambda d: ds[d], default=None)
    if best:
        wins.append(f"Longest sleep: {core.fmt_dur(ds[best])} on {best:%a %b %-d}")
    dst = data["steps"]
    best = max((d for d in days if d in dst), key=lambda d: dst[d], default=None)
    if best:
        wins.append(f"Most steps: {dst[best]:,.0f} on {best:%a %b %-d}")
    rc, rp = avg("rhr", days), avg("rhr", prev_days)
    if rc and rp and rc - rp >= 2:
        watch.append(f"Resting HR up {rc - rp:.0f} bpm from last month")

    # Activities grouped by sport
    import trends
    groups = {}
    for a in acts:
        sp = trends._sport(a["type"] or a["name"])
        g = groups.setdefault(sp, {"n": 0, "s": 0.0, "m": 0.0})
        g["n"] += 1
        g["s"] += a["seconds"]
        g["m"] += a["meters"]
    names = {"strength": "Strength", "run": "Running", "ride": "Cycling", "other": "Other"}
    act_rows = "".join(
        f"<li><span>{g['n']}×</span> {html.escape(names.get(sp, sp.title()))}"
        f"<span class='muted'> · {core.fmt_dur(g['s'])}{_km(g['m'])}</span></li>"
        for sp, g in sorted(groups.items(), key=lambda kv: -kv[1]["n"])) or "<li class='muted'>No activities logged</li>"

    def cell(m, d, f):
        v = data.get(m, {}).get(d)
        return f(v) if v is not None else "-"

    rows = "".join(
        f"<tr><td>{d:%a %-d}</td><td>{cell('sleep_seconds', d, core.fmt_dur)}</td>"
        f"<td>{cell('sleep_score', d, lambda v: f'{v:.0f}')}</td><td>{cell('hrv', d, lambda v: f'{v:.0f}')}</td>"
        f"<td>{cell('rhr', d, lambda v: f'{v:.0f}')}</td><td>{cell('stress', d, lambda v: f'{v:.0f}')}</td>"
        f"<td>{cell('steps', d, lambda v: f'{v:,.0f}')}</td></tr>" for d in days)

    hrs = [ds[d] / 3600 if d in ds else None for d in days]
    tips = [f"{d:%a %b %-d}: {core.fmt_dur(ds[d])}" if d in ds else "" for d in days]
    labels = [str(d.day) if d.day in (1, 8, 15, 22, 29) else "" for d in days]
    chart = core.vbars(labels, hrs, tips, "Hours of sleep per night this month", tick_fmt=lambda t: f"{t:g}h",
                       value_fmt=lambda v: core.fmt_dur(v * 3600), goal=core.SLEEP_GOAL_H,
                       goal_label=f"goal {core.SLEEP_GOAL_H:g}h", step=2, w=680, h=220)

    def li(items, empty):
        return "".join(f"<li>{html.escape(i)}</li>" for i in items) or f"<li class='muted'>{empty}</li>"

    sleep_avg, sleep_prev = avg("sleep_seconds", days), avg("sleep_seconds", prev_days)
    title = f"{days[0]:%B %Y}"
    tile_html = "".join(f'<div class="tile"><div class="label">{html.escape(lbl)}</div>'
                        f'<div class="value">{val}</div>{dl}</div>' for lbl, val, dl in tiles)
    page = core.PAGE.format(
        title=html.escape(title), hero_value=core.fmt_dur(sleep_avg) if sleep_avg else "-",
        hero_delta=delta(sleep_avg, sleep_prev, True, "sleep_seconds"), tiles=tile_html, chart=chart,
        wins=li(wins, "Not enough data yet"), watch=li(watch, "Nothing stands out - nice month"),
        acts=act_rows, rows=rows, generated=f"{dt.datetime.now(core.TZ):%a %b %-d, %-I:%M %p}",
        script=core.TIP_SCRIPT)
    page = page.replace('<div class="tiles">', goal_card + '<div class="tiles">', 1)
    page = page.replace("</style>", "td.good{color:var(--good)}td.bad{color:var(--bad)}td.warn{color:#d9a43a}</style>", 1)

    os.makedirs(core.REPORT_DIR, exist_ok=True)
    fname = f"monthly-{year}-{month:02d}.html"
    with open(os.path.join(core.REPORT_DIR, fname), "w") as f:
        f.write(page)
    core.write_index()

    parts = []
    for name, res, ok, _ in goals:
        parts.append(f"{'✓' if ok else '•'} {name}: {res}")
    msg = "\n".join(parts) or f"Avg sleep {core.fmt_dur(sleep_avg) if sleep_avg else '-'}"
    return title, msg, fname


def monthly_check(state, force=False, year=None, month=None):
    now = dt.datetime.now(core.TZ)
    if not force and (now.day != 1 or now.hour < SEND_HOUR):
        return
    if year is None:
        year, month = _prev(now.year, now.month)
    key = f"{year}-{month:02d}"
    if not force and state.get("last_monthly") == key:
        return
    title, msg, fname = build_monthly(state, year, month)
    link = f"{core.REPORT_URL}/{fname}" if core.REPORT_URL else None
    core.notify(f"Monthly report · {title}", msg, tags=["calendar"], click=link, kind="monthly")
    if not core.DRY_RUN:
        state["last_monthly"] = key
        core.save_state(state)
