"""Google Calendar via secret iCal addresses (read-only)."""
import datetime as dt
import os
import threading
import time
import urllib.request

URLS = [u.strip() for u in os.getenv("GCAL_ICS_URLS", "").split(",") if u.strip()]
REFRESH_S = 15 * 60
_lock = threading.Lock()
_cache = {"t": 0.0, "events": None, "error": None}

core = None  # set by homebase


def _fetch_events(start, end):
    import icalendar
    import recurring_ical_events

    out = []
    for url in URLS:
        url = url.replace("webcal://", "https://", 1)
        with urllib.request.urlopen(url, timeout=20) as r:
            cal = icalendar.Calendar.from_ical(r.read())
        cal_name = str(cal.get("X-WR-CALNAME", ""))
        for ev in recurring_ical_events.of(cal).between(start, end):
            if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                continue
            s = ev.get("DTSTART").dt
            e = ev.get("DTEND").dt if ev.get("DTEND") else s
            all_day = not isinstance(s, dt.datetime)
            if all_day:
                s_dt = dt.datetime.combine(s, dt.time(), core.TZ)
                e_dt = dt.datetime.combine(e, dt.time(), core.TZ)
            else:
                s_dt = (s if s.tzinfo else s.replace(tzinfo=core.TZ)).astimezone(core.TZ)
                e_dt = (e if e.tzinfo else e.replace(tzinfo=core.TZ)).astimezone(core.TZ)
            out.append({"title": str(ev.get("SUMMARY", "Busy")).strip() or "Busy",
                        "location": str(ev.get("LOCATION", "")).strip(),
                        "start": s_dt, "end": e_dt, "all_day": all_day, "calendar": cal_name})
    return sorted(out, key=lambda x: (x["start"], not x["all_day"]))


def _events():
    with _lock:
        if _cache["events"] is not None and time.time() - _cache["t"] < REFRESH_S:
            return _cache["events"]
        today = dt.datetime.now(core.TZ).date()
        start = dt.datetime.combine(today, dt.time(), core.TZ)
        try:
            ev = _fetch_events(start, start + dt.timedelta(days=2))
            _cache.update(t=time.time(), events=ev, error=None)
        except Exception as e:  # noqa: BLE001
            core.log(f"calendar fetch failed: {e}")
            _cache["error"] = str(e)
            if _cache["events"] is None:
                _cache["events"] = []
            _cache["t"] = time.time() - REFRESH_S + 120  # retry in 2 min
        return _cache["events"]


def _fmt(e, now):
    mins = int((e["start"] - now).total_seconds() // 60)
    if e["all_day"]:
        note = "All day"
    elif e["start"] <= now < e["end"]:
        note = "Now"
    elif 0 < mins < 60:
        note = f"in {mins} min"
    elif 0 < mins < 6 * 60:
        note = f"in {mins // 60}h {mins % 60:02d}m"
    else:
        note = ""
    return {"title": e["title"], "location": e["location"], "all_day": e["all_day"],
            "time": "All day" if e["all_day"] else e["start"].strftime("%-I:%M %p"),
            "end": "" if e["all_day"] else e["end"].strftime("%-I:%M %p"),
            "note": note, "past": (not e["all_day"]) and e["end"] <= now,
            "start_iso": e["start"].isoformat()}


def agenda():
    if not URLS:
        return {"configured": False, "today": [], "next": None, "tomorrow_first": None}
    now = dt.datetime.now(core.TZ)
    today, tomorrow = now.date(), now.date() + dt.timedelta(days=1)
    ev = _events()
    t_list = [_fmt(e, now) for e in ev if e["start"].date() == today or (e["all_day"] and e["start"].date() <= today < e["end"].date())]
    upcoming = [e for e in ev if not e["all_day"] and e["end"] > now]
    nxt = _fmt(upcoming[0], now) if upcoming else None
    if nxt:
        nxt["day"] = "Today" if upcoming[0]["start"].date() == today else "Tomorrow"
    tom = next((e for e in ev if not e["all_day"] and e["start"].date() == tomorrow), None)
    return {"configured": True, "today": t_list, "next": nxt,
            "tomorrow_first": _fmt(tom, now) if tom else None, "error": _cache.get("error")}
