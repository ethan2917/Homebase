"""This week (habit dots, energy), your year (numbers, weeks by energy, yearly goals) and monthly Wrapped."""
import calendar
import datetime as dt
import threading

core = None  # set by homebase.wire_modules()
_lock = threading.Lock()

# weekly habit targets and yearly goals (overridden by Settings)
HABITS = {"strength": 5, "supplements": 7, "meditation": 4, "water": 7, "no_alcohol": 6, "steps": 5, "bed": 6, "reading": 5}
YEAR_GOALS = {"strength": 150, "sleep": 200, "workouts": 250, "books": 12}
GOOD_ENERGY = 60


def _today():
    return dt.datetime.now(core.TZ).date()


def _week_start(d):
    return d - dt.timedelta(days=d.weekday())


def _logs():
    import hub
    with hub._lock:
        return hub.load_logs()


def _scale(e, k):
    import hub
    return hub.scale_val(e, k)


def _count(e, item):
    return len((e or {}).get("items", {}).get(item, []))


def _bed_on_time(start_d, end_d):
    """{evening date: True/False} - asleep within 30 min of the bedtime your alarm and sleep goal imply."""
    import hub
    import trends
    t0 = dt.datetime.combine(start_d, dt.time(12), core.TZ)
    t1 = dt.datetime.combine(end_d + dt.timedelta(days=1), dt.time(14), core.TZ)
    try:
        pts = [(ts, st) for ts, v in trends.series(trends.fld("sleep_stage"), t0, t1)
               if (st := trends._stage_name(v))]
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for n in trends._nights(pts):
        start = dt.datetime.fromtimestamp(n[0][0], core.TZ)
        if n[-1][0] - n[0][0] < 3 * 3600:
            continue  # a nap
        evening = start.date() if start.hour >= 12 else start.date() - dt.timedelta(days=1)
        wake_day = evening + dt.timedelta(days=1)
        wh, wm = hub.parse_hhmm(hub.wake_hhmm(wake_day))
        target = dt.datetime.combine(wake_day, dt.time(wh, wm), core.TZ) - dt.timedelta(hours=core.SLEEP_GOAL_H)
        out[evening] = start <= target + dt.timedelta(minutes=30)
    return out


def _water_days(days):
    import garmin_water
    import settings
    try:
        if not garmin_water.has_tokens():
            return None
        goal_ml = float(settings.get().get("water_goal_oz", 64)) * 29.5735
        h = garmin_water.history(days)
        return {dt.date.fromisoformat(k): v >= goal_ml for k, v in h.items()}
    except Exception as e:  # noqa: BLE001
        core.log(f"habits: water history unavailable ({e})")
        return None


# ---------------------------------------------------------------- this week
def week_view():
    import hub
    import trends
    today = _today()
    ws = _week_start(today)
    days = [ws + dt.timedelta(days=i) for i in range(7)]
    d = _logs()["days"]
    e_of = lambda day: d.get(day.isoformat(), {})  # noqa: E731

    strength = trends._strength_days(ws, today)
    steps = core.daily_range("steps", ws, today)
    beds = _bed_on_time(ws - dt.timedelta(days=1), today)
    water = _water_days((today - ws).days + 1)

    def row(key, name, target, done_fn, every=False, pending_today=True):
        dots = []
        for day in days:
            if day > today:
                dots.append(None)
            else:
                ok = done_fn(day)
                dots.append(1 if ok else (None if day == today and pending_today else 0) if ok is not None else None)
        done = sum(1 for x in dots if x == 1)
        return {"key": key, "name": name, "target": target, "done": done, "dots": dots,
                "every": "every day" if target >= 7 else f"{target} a week", "met": done >= target}

    supp_items = hub.supp_list()
    rows = [
        row("strength", "Strength", HABITS["strength"], lambda day: day in strength),
        row("supplements", "Supplements", HABITS["supplements"], lambda day: hub.supps_done(e_of(day), supp_items)),
        row("meditation", "Meditation", HABITS["meditation"], lambda day: _count(e_of(day), "meditation") > 0),
    ]
    if water is not None:
        rows.append(row("water", "Water goal", HABITS["water"], lambda day: water.get(day)))
    rows.append(row("no_alcohol", "No alcohol", HABITS["no_alcohol"], lambda day: None if day == today and _count(e_of(day), "alcohol") == 0
                    else _count(e_of(day), "alcohol") == 0))
    if steps:
        rows.append(row("steps", "Steps goal", HABITS["steps"], lambda day: steps.get(day, 0) >= trends.GOAL_STEPS))
    if beds:
        # tonight hasn't happened yet, so today's dot stays open
        rows.append(row("bed", "Bed on time", HABITS["bed"], lambda day: beds.get(day) if day < today else None))

    import hardcover
    rdays = hardcover.reading_days()
    if rdays is not None:
        rows.append(row("reading", "Reading", HABITS["reading"], lambda day: day.isoformat() in rdays))
    rows = [r for r in rows if r["target"]]
    # energy check-ins
    en = [_scale(e_of(day), "energy") if day <= today else None for day in days]
    have = [v for v in en if v is not None]
    prev = [_scale(e_of(ws - dt.timedelta(days=7 - i)), "energy") for i in range(7)]
    prev = [v for v in prev if v is not None]
    energy = {"days": en, "avg": round(sum(have) / len(have)) if have else None,
              "last_week": round(sum(prev) / len(prev)) if prev else None, "best": None}
    if have:
        bi = max(range(7), key=lambda i: en[i] if en[i] is not None else -1)
        sl = core.daily_range("sleep_seconds", days[bi], days[bi])
        energy["best"] = {"day": days[bi].strftime("%A"),
                          "sleep": core.fmt_dur(list(sl.values())[0]) if sl else None}
    label = f"{ws.strftime('%b')} {ws.day} – {days[-1].strftime('%b') + ' ' if days[-1].month != ws.month else ''}{days[-1].day}"
    out = {"label": label, "today": today.weekday(), "habits": rows, "energy": energy,
           "on_track": sum(1 for r in rows if r["done"] + sum(1 for x in r["dots"] if x is None) >= r["target"])}
    w = wrapped_ready()
    if w:
        out["wrapped"] = w
    return out


# ---------------------------------------------------------------- your year
def books(year=None):
    year = str(year or _today().year)
    return int(_logs()["meta"].get("books", {}).get(year, 0))


def add_book(delta=1):
    import hub
    year = str(_today().year)
    with hub._lock:
        d = hub.load_logs()
        b = d["meta"].setdefault("books", {})
        b[year] = max(0, int(b.get(year, 0)) + int(delta))
        hub.save_logs(d)
    hub.drop_cache("hub")
    import trends
    trends._cache.pop("life_year", None)
    return {"ok": True, "books": b[year], "toast": f"Books this year: {b[year]}"}


def year_view():
    import hardcover
    import trends
    hc_books = hardcover.finished_this_year()
    today = _today()
    y0 = dt.date(today.year, 1, 1)
    d = _logs()["days"]
    ydays = {k: v for k, v in d.items() if k >= y0.isoformat()}

    strength = trends._strength_days(y0, today)
    acts = core.activities(y0, today)
    sleep = core.daily_range("sleep_seconds", y0, today)
    goal_s = core.SLEEP_GOAL_H * 3600
    nights = sum(1 for v in sleep.values() if v >= goal_s * 0.97)
    steps = core.daily_range("steps", y0, today)
    good = sum(1 for e in ydays.values() if (_scale(e, "energy") or 0) >= GOOD_ENERGY)
    logged = sum(1 for e in ydays.values() if any(e.get("items", {}).values()) or e.get("mood") is not None
                 or e.get("energy") is not None)
    med = sum(_count(e, "meditation") for e in ydays.values())
    music = None
    try:
        import history
        t0 = dt.datetime.combine(y0, dt.time(), core.TZ)
        ms = sum(p[1] for p in history.plays(t0, dt.datetime.now(core.TZ)))
        music = ms / 3.6e6 if ms else None
    except Exception:  # noqa: BLE001
        pass

    def big(n):
        return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}K" if n >= 1e4 else f"{round(n):,}"
    nums = [{"value": big(len(strength)), "label": "strength days"},
            {"value": big(len(acts)), "label": "workouts"},
            {"value": big(good), "label": "good days"},
            {"value": big(nights), "label": "nights at goal"}]
    if music:
        nums.append({"value": big(music), "label": "hours of music"})
    nums.append({"value": big(sum(steps.values())), "label": "steps"})
    nums.append({"value": big(logged), "label": "days logged"})
    nums.append({"value": big(med), "label": "meditations"})
    if hc_books is not None:
        nums.insert(4, {"value": big(len(hc_books)), "label": "books finished"})
    nums = nums[:8]

    # 52-ish weeks coloured by average energy check-in
    weeks = []
    ws = _week_start(y0)
    while ws <= dt.date(today.year, 12, 31):
        vals = [_scale(d.get((ws + dt.timedelta(days=i)).isoformat(), {}), "energy") for i in range(7)]
        vals = [v for v in vals if v is not None]
        weeks.append({"start": ws.isoformat(), "energy": round(sum(vals) / len(vals)) if vals else None,
                      "now": ws <= today < ws + dt.timedelta(days=7), "future": ws > today})
        ws += dt.timedelta(days=7)

    # yearly goals
    days_in = 366 if calendar.isleap(today.year) else 365
    frac = ((today - y0).days + 1) / days_in
    weeks_left = max(1, (dt.date(today.year, 12, 31) - today).days / 7)
    have = {"strength": len(strength), "sleep": nights, "workouts": len(acts),
            "books": len(hc_books) if hc_books is not None else books(today.year)}
    names = {"strength": "Strength days", "sleep": "Nights at sleep goal", "workouts": "Workouts", "books": "Books"}
    goals = []
    for k, target in YEAR_GOALS.items():
        if not target:
            continue
        v = have[k]
        on = v >= target * frac - (0.5 if k == "books" else target * 0.02)
        need = (target - v) / weeks_left
        note = ("Done!" if v >= target else "On track" if on
                else (f"Behind · {need:.1f} a week to catch up" if need < 7 else "Behind"))
        goals.append({"key": k, "name": names[k], "value": v, "target": target, "pct": min(100, round(v / target * 100)),
                      "on_track": on or v >= target, "note": note + (" · from Hardcover" if k == "books" and hc_books is not None else ""),
                      "can_add": k == "books" and hc_books is None})
    left = (dt.date(today.year, 12, 31) - today).days
    return {"year": today.year, "numbers": nums, "weeks": weeks, "goals": goals,
            "left": f"{left} day{'s' if left != 1 else ''} left" if left < 60 else f"{round(left / 7)} weeks left"}


# ---------------------------------------------------------------- Wrapped
def _month_bounds(ym):
    y, m = map(int, ym.split("-"))
    start = dt.date(y, m, 1)
    end = dt.date(y, m, calendar.monthrange(y, m)[1])
    return start, end


def wrapped_ready():
    """Last month's Wrapped, offered for the first week of a new month."""
    today = _today()
    if today.day > 7:
        return None
    last = (today.replace(day=1) - dt.timedelta(days=1))
    return {"month": last.strftime("%Y-%m"), "name": last.strftime("%B")}


def wrapped_view(ym=None):
    import trends
    today = _today()
    if not ym:
        ym = (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    start, end = _month_bounds(ym)
    end = min(end, today)
    p_end = start - dt.timedelta(days=1)
    p_start = p_end.replace(day=1)
    name = start.strftime("%B")
    cards = []

    sl = core.daily_range("sleep_seconds", start, end)
    psl = core.daily_range("sleep_seconds", p_start, p_end)
    if sl:
        avg = sum(sl.values()) / len(sl)
        goal = core.SLEEP_GOAL_H * 3600
        at = sum(1 for v in sl.values() if v >= goal * 0.97)
        diff = (avg - sum(psl.values()) / len(psl)) / 60 if psl else None
        cards.append({"kind": "sleep", "kicker": "SLEEP", "big": f"{int(avg // 3600)}h {int(avg % 3600 // 60):02d}m",
                      "sub": f"Your average night. {at} night{'s' if at != 1 else ''} at your goal"
                             + (f", {abs(round(diff))} min {'more' if diff > 0 else 'less'} than {p_start.strftime('%B')}." if diff and abs(diff) >= 3 else ".")})
    d = _logs()["days"]
    en = {k: _scale(v, "energy") for k, v in d.items() if start.isoformat() <= k <= end.isoformat() and _scale(v, "energy") is not None}
    if en:
        avg = round(sum(en.values()) / len(en))
        best = max(en, key=en.get)
        good = sum(1 for v in en.values() if v >= GOOD_ENERGY)
        cards.append({"kind": "energy", "kicker": "ENERGY", "big": f"{avg} avg",
                      "sub": f"{good} good-energy day{'s' if good != 1 else ''}. You felt best on "
                             f"{dt.date.fromisoformat(best).strftime('%A, %B')} {dt.date.fromisoformat(best).day}."})
    sd = trends._strength_days(start, end)
    acts = core.activities(start, end)
    if acts:
        hrs = sum(a["seconds"] for a in acts) / 3600
        cards.append({"kind": "training", "kicker": "TRAINING", "big": f"{len(sd)} strength days",
                      "sub": f"{len(acts)} workouts and {hrs:.0f} hours of training in {name}."})
    st = core.daily_range("steps", start, end)
    if st:
        tot = sum(st.values())
        best_d = max(st, key=st.get)
        cards.append({"kind": "steps", "kicker": "STEPS", "big": f"{tot / 1000:.0f}K" if tot < 1e6 else f"{tot / 1e6:.2f}M",
                      "sub": f"About {round(tot / len(st)):,} a day. Your biggest day was {best_d.strftime('%B')} {best_d.day} with {round(st[best_d]):,}."})
    try:
        import history
        t0 = dt.datetime.combine(start, dt.time(), core.TZ)
        t1 = dt.datetime.combine(end + dt.timedelta(days=1), dt.time(), core.TZ)
        by, songs, total = {}, {}, 0
        for _, ms, track, artist, _ in history.plays(t0, t1):
            by[artist] = by.get(artist, 0) + ms
            songs[(track, artist)] = songs.get((track, artist), 0) + 1
            total += ms
        if by:
            top = max(by, key=by.get)
            song = max(songs, key=songs.get)
            cards.append({"kind": "music", "kicker": "MUSIC", "big": top,
                          "sub": f"Your top artist, {by[top] / 3.6e6:.1f} hours. Most played song: {song[0]} ({songs[song]} plays).",
                          "foot": f"{total / 3.6e6:.0f} hours of music in total"})
    except Exception:  # noqa: BLE001
        pass
    try:
        import hardcover
        rd = hardcover.read_days_between(start, end)
        fin = hardcover.finished_between(start, end) or []
        if rd is not None:
            days_in = (end - start).days + 1
            names = [b["title"] for b in fin if b.get("title")]
            sub = f"You read on {rd} of {days_in} days"
            if names:
                sub += ", and finished " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]) + "."
            else:
                sub += "."
            cards.insert(1 if cards else 0, {"kind": "reading", "kicker": "READING",
                                             "big": f"{len(fin)} book{'s' if len(fin) != 1 else ''}" if fin else f"{rd} days",
                                             "sub": sub})
    except Exception as e:  # noqa: BLE001
        core.log(f"wrapped reading: {e}")
    try:
        import money
        if money.actual_ready():
            spent = money.spending(start, end)
            prev = money.spending(p_start, p_end)
            cards.append({"kind": "money", "kicker": "MONEY", "big": money.money_fmt(spent),
                          "sub": "Spent this month" + (f", {money.money_fmt(abs(spent - prev))} {'more' if spent > prev else 'less'} than {p_start.strftime('%B')}." if prev else ".")})
    except Exception as e:  # noqa: BLE001
        core.log(f"wrapped money: {e}")
    return {"month": ym, "name": name, "year": start.year, "cards": cards, "empty": not cards}
