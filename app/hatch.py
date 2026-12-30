"""Read your Hatch Restore alarms so Homebase's alarm times follow them.

Read-only: Homebase only fetches the alarm list (time, days, on/off) from Hatch's
servers, the same request the Hatch app makes. It never changes anything on the Restore.
Set HATCH_EMAIL and HATCH_PASSWORD in .env to turn it on.
"""
import datetime as dt
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

core = None  # set by homebase.wire_modules()
API = os.getenv("HATCH_API", "https://data.hatchbaby.com/")
EMAIL = os.getenv("HATCH_EMAIL", "")
PASSWORD = os.getenv("HATCH_PASSWORD", "")
DEVICE = os.getenv("HATCH_DEVICE", "")  # name of the Restore to follow, if you have more than one
RESTORES = ("restoreIot", "restoreV4", "restoreV5")
DAY_BITS = [2, 4, 8, 16, 32, 64, 1]  # Monday..Sunday, as Hatch stores them
SYNC_EVERY = 30 * 60

_lock = threading.Lock()
_token = None
_state = None


def _login_path():
    return os.path.join(core.REPORT_DIR, "hatch_login.json")


def creds():
    """From .env (HATCH_EMAIL / HATCH_PASSWORD) or from signing in on the phone's Settings."""
    if EMAIL and PASSWORD:
        return EMAIL, PASSWORD
    try:
        with open(_login_path()) as f:
            d = json.load(f)
        return d.get("email", ""), d.get("password", "")
    except (OSError, ValueError):
        return "", ""


def enabled():
    return all(creds())


def connect(email, password):
    """Check the login works, then save it (readable only by Homebase) and sync."""
    global _token, _state
    email, password = (email or "").strip(), password or ""
    if not email or not password:
        raise ValueError("Enter your Hatch email and password")
    try:
        tok = _req("public/v1/login", body={"email": email, "password": password}, auth=False)["token"]
    except urllib.error.HTTPError as e:
        raise ValueError("Hatch didn't accept that email and password" if e.code in (400, 401, 403)
                         else f"Hatch said {e.code}") from None
    os.makedirs(core.REPORT_DIR, exist_ok=True)
    with open(_login_path(), "w") as f:
        json.dump({"email": email, "password": password}, f)
    os.chmod(_login_path(), 0o600)
    _token, _state = tok, None
    s = sync()
    return {"ok": True, "hatch": view(), "toast": "Hatch connected" if s and not s.get("error") else "Signed in, but couldn't read the alarms yet"}


def disconnect():
    global _token, _state
    for p in (_login_path(), _path()):
        try:
            os.remove(p)
        except OSError:
            pass
    _token, _state = None, None
    return {"ok": True, "hatch": view(), "toast": "Hatch disconnected"}


def _path():
    return os.path.join(core.REPORT_DIR, "hatch.json")


def _req(path, params=None, body=None, auth=True):
    global _token
    url = API + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
    headers = {"User-Agent": "homebase", "Content-Type": "application/json"}
    if auth:
        headers["X-HatchBaby-Auth"] = _token or ""
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode() or "{}")


def _login():
    global _token
    email, password = creds()
    _token = _req("public/v1/login", body={"email": email, "password": password}, auth=False)["token"]


def _get(path, params):
    for attempt in (0, 1):
        try:
            if not _token:
                _login()
            return _req(path, params)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403) and attempt == 0:
                globals()["_token"] = None  # expired: sign in again once
                continue
            raise


def _hm(s):
    try:
        t = dt.datetime.fromisoformat(s)
        return f"{t.hour:02d}:{t.minute:02d}", t
    except (TypeError, ValueError):
        return None, None


def sync():
    """Fetch the Restore's alarms and work out the wake time for each day of the week."""
    global _state
    if not enabled():
        return None
    with _lock:
        try:
            devices = _get("service/app/iotDevice/v2/fetch", {"iotProducts": list(RESTORES)})["payload"]
            devices = [d for d in devices if d.get("product") in RESTORES]
            if DEVICE:
                devices = [d for d in devices if d.get("name", "").lower() == DEVICE.lower()] or devices
            if not devices:
                raise RuntimeError("No Hatch Restore found on this account")
            dev = devices[0]
            routines = _get("service/app/routine/v3/fetch", {"macAddress": dev["macAddress"], "types": ["alarm"]})["payload"]
        except Exception as e:  # noqa: BLE001
            msg = f"{e.code}: {e.reason}" if isinstance(e, urllib.error.HTTPError) else str(e)
            core.log(f"hatch: sync failed ({msg})")
            old = _load()
            _state = {**(old or {}), "error": msg, "tried_at": int(time.time())}
            _save(_state)
            return _state
        alarms = []
        for r in routines:
            if r.get("type") != "alarm":
                continue
            wake, wake_dt = _hm(r.get("endTime"))
            start, start_dt = _hm(r.get("startTime"))
            alarms.append({"name": r.get("name") or "Alarm", "on": bool(r.get("enabled")) and r.get("active") is not False,
                           "wake": wake or start, "sunrise_start": start if wake else None,
                           "sunrise_min": round((wake_dt - start_dt).total_seconds() / 60) if wake_dt and start_dt else None,
                           "days": int(r.get("daysOfWeek") or 0),
                           "date": (wake_dt or start_dt).date().isoformat() if (wake_dt or start_dt) and not r.get("daysOfWeek") else None})
        by_day = []
        for bit in DAY_BITS:
            times = sorted(a["wake"] for a in alarms if a["on"] and a["wake"] and a["days"] & bit)
            by_day.append(times[0] if times else None)  # earliest alarm that day
        once = {}
        for a in alarms:
            if a["on"] and a["date"] and a["wake"]:
                once[a["date"]] = min(once.get(a["date"], "99:99"), a["wake"])
        _state = {"device": dev.get("name") or "Hatch Restore", "alarms": alarms, "by_day": by_day, "once": once,
                  "synced_at": int(time.time()), "tried_at": int(time.time()), "error": None}
        _save(_state)
        core.log(f"hatch: synced {len(alarms)} alarm(s) from {_state['device']}")
        return _state


def _load():
    try:
        with open(_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(s):
    try:
        tmp = _path() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(s, f, indent=1)
        os.replace(tmp, _path())
    except OSError:
        pass


def state():
    global _state
    if _state is None:
        _state = _load()
    return _state


def wake_for(day):
    """'HH:MM' from the Hatch for this date, or None (no alarm that day, or Hatch not set up)."""
    s = state() if enabled() else None
    if not s or not s.get("by_day"):
        return None
    once = (s.get("once") or {}).get(day.isoformat())
    weekly = s["by_day"][day.weekday()]
    if once and (not weekly or once < weekly):
        return once
    return weekly


def check():
    """Scheduler job: refresh the alarms every half hour."""
    if not enabled():
        return
    s = state()
    if not s or time.time() - (s.get("tried_at") or 0) >= SYNC_EVERY:
        if sync():
            try:
                import hub
                hub.drop_cache("hub")
            except Exception:  # noqa: BLE001
                pass


def view():
    s = state() if enabled() else None
    if not enabled():
        return {"enabled": False, "from_env": False}
    if not s:
        return {"enabled": True, "status": "Connecting…"}
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    bd = s.get("by_day") or [None] * 7

    def label(t):
        if not t:
            return "no alarm"
        h, m = map(int, t.split(":"))
        return dt.time(h, m).strftime("%-I:%M %p")
    if bd[:5] and len(set(bd[:5])) == 1 and len(set(bd[5:])) == 1:
        summary = f"Weekdays {label(bd[0])} · weekends {label(bd[5])}"
    else:
        summary = " · ".join(f"{n} {label(t)}" for n, t in zip(names, bd))
    ago = int((time.time() - (s.get("synced_at") or 0)) / 60) if s.get("synced_at") else None
    return {"enabled": True, "from_env": bool(EMAIL and PASSWORD), "device": s.get("device"), "summary": summary, "error": s.get("error"),
            "synced": (f"{ago} min ago" if ago is not None and ago < 120 else f"{ago // 60}h ago" if ago else None),
            "days": [{"day": n, "time": t, "label": label(t)} for n, t in zip(names, bd)]}
