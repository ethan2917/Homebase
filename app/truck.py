"""Truck card: service reminders, mileage and fuel economy from LubeLogger.

LubeLogger is reached on the Homebase Docker network (set up by
setup-lubelogger.sh). Config lives in reports/truck.json:
  {"url": "http://lubelogger:8080", "api_key": "", "vehicle_id": null}
If LubeLogger has login turned on, create a Viewer API key in its settings
and put it in api_key.
"""
import datetime as dt
import json
import os
import re
import statistics
import threading
import time
import urllib.parse
import urllib.request

core = None  # set by homebase.wire_modules()
DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
CONF_FILE = os.path.join(DATA_DIR, "truck.json")
_cache = {"t": 0.0, "v": None}
_lock = threading.Lock()
URGENCY = {"noturgent": 0, "urgent": 1, "veryurgent": 2, "pastdue": 3}
URGENCY_WORD = {0: "Upcoming", 1: "Due soon", 2: "Due very soon", 3: "Overdue"}


def _conf():
    try:
        with open(CONF_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ready():
    return bool(_conf().get("url"))


def _get(path, **params):
    c = _conf()
    if c.get("api_key"):
        params["apiKey"] = c["api_key"]
    url = c["url"].rstrip("/") + path + ("?" + urllib.parse.urlencode(params) if params else "")
    with urllib.request.urlopen(url, timeout=15) as r:
        return json.loads(r.read().decode() or "null")


def _k(d, *names):
    """Case-insensitive field lookup (the API's casing has varied by version)."""
    low = {str(k).lower(): v for k, v in (d or {}).items()}
    for n in names:
        if n.lower() in low and low[n.lower()] not in (None, ""):
            return low[n.lower()]
    return None


def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d[\d,]*\.?\d*", str(v))
    return float(m.group().replace(",", "")) if m else None


def _date(v):
    if not v:
        return None
    s = str(v).strip()[:19]
    for f in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%Y %I:%M:%S %p", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(s if "T" in f or "%I" in f else s[:10], f).date()
        except ValueError:
            continue
    return None


def _vehicle():
    c = _conf()
    vs = _get("/api/vehicles") or []
    if not vs:
        return None
    if c.get("vehicle_id"):
        for v in vs:
            if str(_k(v, "id")) == str(c["vehicle_id"]):
                return v
    return vs[0]


def build():
    v = _vehicle()
    if not v:
        return {"ready": True, "empty": True}
    vid = _k(v, "id")
    name = " ".join(str(x) for x in (_k(v, "year"), _k(v, "make"), _k(v, "model")) if x) or "Your vehicle"
    # latest odometer: the highest reading across odometer and fuel records
    odo = None
    try:
        latest = _get("/api/vehicle/odometerrecords/latest", vehicleId=vid)
        odo = _num(latest if not isinstance(latest, dict) else _k(latest, "odometer", "value"))
    except Exception:  # noqa: BLE001
        pass
    gas = []
    try:
        for g in _get("/api/vehicle/gasrecords", vehicleId=vid) or []:
            gas.append({"date": _date(_k(g, "date")), "odometer": _num(_k(g, "odometer")),
                        "mpg": _num(_k(g, "fuelEconomy", "fuelMileage", "mpg")), "cost": _num(_k(g, "cost")),
                        "gallons": _num(_k(g, "fuelConsumed", "gallons"))})
    except Exception:  # noqa: BLE001
        pass
    gas = [g for g in gas if g["date"]]
    gas.sort(key=lambda g: (g["date"], g["odometer"] or 0))
    for g in gas:
        if g["odometer"]:
            odo = max(odo or 0, g["odometer"])
    mpgs = [g["mpg"] for g in gas if g["mpg"] and 3 < g["mpg"] < 80]
    recent = mpgs[-5:]
    before = mpgs[-10:-5]
    avg = round(statistics.mean(recent), 1) if recent else None
    change = round((statistics.mean(recent) - statistics.mean(before)) / statistics.mean(before) * 100) if recent and len(before) >= 3 else None
    last_fill = gas[-1] if gas else None

    rems = []
    try:
        for r in _get("/api/vehicle/reminders", vehicleId=vid) or []:
            urg = _k(r, "urgency")
            u = URGENCY.get(urg.replace("_", "").lower(), 0) if isinstance(urg, str) else int(urg or 0)
            due_date = _date(_k(r, "dueDate"))
            due_odo = _num(_k(r, "dueOdometer", "dueMileage"))
            rems.append({"what": _k(r, "description") or "Reminder", "urgency": u, "urgency_word": URGENCY_WORD.get(u, ""),
                         "due_date": due_date.isoformat() if due_date else None,
                         "days": (due_date - core.dt.datetime.now(core.TZ).date()).days if due_date else None,
                         "due_odometer": due_odo,
                         "miles": round(due_odo - odo) if due_odo and odo else None})
    except Exception:  # noqa: BLE001
        pass
    rems.sort(key=lambda r: (-r["urgency"], r["miles"] if r["miles"] is not None else 1e9,
                             r["days"] if r["days"] is not None else 1e9))

    def when(r):
        bits = []
        if r["miles"] is not None:
            bits.append(f"{abs(r['miles']):,} mi {'over' if r['miles'] < 0 else 'to go'}")
        if r["days"] is not None:
            d = r["days"]
            bits.append("today" if d == 0 else f"{abs(d)} day{'s' if abs(d) != 1 else ''} {'late' if d < 0 else 'left'}")
        return " · ".join(bits) or r["urgency_word"]

    for r in rems:
        r["when"] = when(r)
    return {
        "ready": True, "name": name, "odometer": round(odo) if odo else None,
        "mpg": avg, "mpg_change": change, "mpg_points": [round(m, 1) for m in mpgs[-12:]],
        "last_fill": ({"date": last_fill["date"].isoformat(), "label": f"{last_fill['date']:%b %-d}",
                       "cost": last_fill["cost"], "gallons": last_fill["gallons"]} if last_fill else None),
        "fuel_month": round(sum(g["cost"] or 0 for g in gas if g["date"] >= core.dt.datetime.now(core.TZ).date().replace(day=1)), 2),
        "reminders": rems[:6], "next": rems[0] if rems else None,
    }


def view(force=False):
    if not ready():
        return {"ready": False}
    if not force and _cache["v"] and time.time() - _cache["t"] < 600:
        return _cache["v"]
    try:
        v = build()
    except Exception as e:  # noqa: BLE001
        v = {"ready": True, "error": str(e)[:200]}
    _cache.update(t=time.time(), v=v)
    return v


def reminder_check():
    """Hourly: alert when a reminder becomes due soon or overdue (once per level)."""
    if not ready():
        return
    st_file = os.path.join(DATA_DIR, "truck-state.json")
    try:
        with open(st_file) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    if time.time() - st.get("checked", 0) < 3600:
        return
    st["checked"] = time.time()
    v = view(force=True)
    sent = st.setdefault("sent", {})
    live = set()
    for r in v.get("reminders", []):
        key = f"{r['what']}|{r['due_date']}|{r['due_odometer']}"
        live.add(key)
        if r["urgency"] >= 1 and sent.get(key, -1) < r["urgency"]:
            sent[key] = r["urgency"]
            core.notify(f"{v.get('name', 'Vehicle')}: {r['what']} {r['urgency_word'].lower()}",
                        f"{r['when']}. Log it in LubeLogger when it's done and the reminder resets.",
                        tags=["red_car"], priority=4 if r["urgency"] >= 3 else 3, kind="truck")
    for k in [k for k in sent if k not in live]:  # done or deleted reminders
        sent.pop(k)
    with open(st_file, "w") as f:
        json.dump(st, f)
