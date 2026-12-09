"""Package tracker: add a tracking number from your phone, get an alert on every update.

Tracking data comes from 17TRACK's API (free account, about 100 new packages a
month). The Pi checks active packages every 30 minutes; checking doesn't use up
the monthly allowance, only adding a new number does.
Token lives in reports/17track.json: {"token": "..."} (setup-packages.sh writes it).
"""
import datetime as dt
import json
import os
import re
import threading
import time
import urllib.request

core = None  # set by homebase.wire_modules()
DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
CONF_FILE = os.path.join(DATA_DIR, "17track.json")
STORE = os.path.join(DATA_DIR, "packages.json")
API = os.getenv("TRACK17_API", "https://api.17track.net/track/v2.2")
POLL_S = 30 * 60
KEEP_DELIVERED_DAYS = 3
_lock = threading.Lock()
_poll = {"t": 0.0}

STATUS_WORD = {
    "NotFound": "Waiting for the carrier", "InfoReceived": "Label created", "InTransit": "In transit",
    "AvailableForPickup": "Ready for pickup", "OutForDelivery": "Out for delivery", "DeliveryFailure": "Delivery attempt failed",
    "Delivered": "Delivered", "Exception": "Problem with delivery", "Expired": "No longer updating",
}
STATUS_RANK = {"NotFound": 0, "InfoReceived": 1, "InTransit": 2, "Expired": 2, "AvailableForPickup": 3,
               "OutForDelivery": 4, "DeliveryFailure": 4, "Exception": 4, "Delivered": 5}


def _token():
    try:
        with open(CONF_FILE) as f:
            return json.load(f).get("token", "")
    except (OSError, ValueError):
        return ""


def ready():
    return bool(_token())


def _load():
    try:
        with open(STORE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"packages": []}


def _save(d):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(STORE + ".tmp", "w") as f:
        json.dump(d, f, indent=1)
    os.replace(STORE + ".tmp", STORE)


def _call(path, body):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"17token": _token(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.loads(r.read().decode())
    if res.get("code") not in (0, None):
        raise RuntimeError(f"17TRACK error {res.get('code')}: {res.get('data') or res}")
    return res.get("data") or {}


def _clean(number):
    return re.sub(r"[^A-Za-z0-9]", "", str(number or "")).upper()


def add(number, name=""):
    if not ready():
        raise ValueError("Package tracking isn't set up yet. Run setup-packages.sh on the Pi.")
    num = _clean(number)
    if len(num) < 8:
        raise ValueError("That doesn't look like a tracking number")
    name = (name or "").strip()[:40]
    with _lock:
        d = _load()
        if any(p["number"] == num for p in d["packages"]):
            return {"ok": True, "toast": "Already tracking that one", "packages": public()}
    data = _call("/register", [{"number": num}])
    rej = [r for r in data.get("rejected", []) if _clean(r.get("number")) == num]
    if rej:
        err = (rej[0].get("error") or {})
        msg = str(err.get("message") or err)
        if "register" not in msg.lower() and "exist" not in msg.lower():  # already registered is fine
            raise ValueError(f"17TRACK couldn't add it: {msg}")
    with _lock:
        d = _load()
        d["packages"].append({"number": num, "name": name or f"Package …{num[-4:]}", "added": time.time(),
                              "status": "NotFound", "event": "", "event_time": None, "location": "",
                              "carrier": "", "eta": None, "delivered_at": None})
        _save(d)
    _poll["t"] = 0  # check soon
    threading.Thread(target=lambda: refresh(force=True), daemon=True).start()
    return {"ok": True, "toast": f"Tracking {name or num}. You'll get an alert on every update.", "packages": public()}


def remove(number):
    num = _clean(number)
    with _lock:
        d = _load()
        d["packages"] = [p for p in d["packages"] if p["number"] != num]
        _save(d)
    try:
        _call("/stoptrack", [{"number": num}])
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "toast": "Stopped tracking", "packages": public()}


def rename(number, name):
    num = _clean(number)
    with _lock:
        d = _load()
        for p in d["packages"]:
            if p["number"] == num:
                p["name"] = (name or "").strip()[:40] or p["name"]
        _save(d)
    return {"ok": True, "packages": public()}


def _parse(info):
    """Pull the bits we show out of 17TRACK's track_info."""
    ti = info.get("track_info") or {}
    ls = ti.get("latest_status") or {}
    le = ti.get("latest_event") or {}
    status = ls.get("status") or "NotFound"
    eta = None
    tm = (ti.get("time_metrics") or {}).get("estimated_delivery_date") or {}
    if tm.get("from") or tm.get("to"):
        eta = (tm.get("to") or tm.get("from"))[:10]
    carrier = ""
    for prov in (ti.get("tracking") or {}).get("providers") or []:
        carrier = ((prov.get("provider") or {}).get("name")) or carrier
        if carrier:
            break
    loc = le.get("location") or ""
    if isinstance(loc, dict):
        loc = ", ".join(x for x in (loc.get("city"), loc.get("state")) if x)
    return {"status": status, "event": (le.get("description") or "").strip(),
            "event_time": le.get("time_iso") or le.get("time_utc"), "location": loc, "carrier": carrier, "eta": eta}


def refresh(force=False):
    if not ready():
        return
    if not force and time.time() - _poll["t"] < POLL_S:
        return
    _poll["t"] = time.time()
    with _lock:
        d = _load()
    now = time.time()
    # forget delivered packages after a few days
    d["packages"] = [p for p in d["packages"]
                     if not (p.get("delivered_at") and now - p["delivered_at"] > KEEP_DELIVERED_DAYS * 86400)]
    active = [p for p in d["packages"] if p["status"] != "Delivered"]
    changes = []
    for i in range(0, len(active), 40):
        batch = active[i:i + 40]
        try:
            data = _call("/gettrackinfo", [{"number": p["number"]} for p in batch])
        except Exception as e:  # noqa: BLE001
            core.log(f"package check failed: {e}")
            return
        by = {_clean(a.get("number")): a for a in data.get("accepted", [])}
        for p in batch:
            a = by.get(p["number"])
            if not a:
                continue
            new = _parse(a)
            moved = (new["event_time"] and new["event_time"] != p.get("event_time")) or new["status"] != p["status"]
            if moved and (new["event"] or new["status"] != "NotFound"):
                changes.append((p["name"], dict(p), new))
            p.update(new)
            if new["status"] == "Delivered" and not p.get("delivered_at"):
                p["delivered_at"] = now
    with _lock:
        cur = _load()
        names = {p["number"]: p for p in cur["packages"]}
        for p in d["packages"]:  # keep renames/adds made while we were checking
            if p["number"] in names:
                p["name"] = names[p["number"]]["name"]
        extra = [p for p in cur["packages"] if p["number"] not in {x["number"] for x in d["packages"]}
                 and not p.get("delivered_at")]
        d["packages"] += extra
        _save(d)
    for name, old, new in changes:
        word = STATUS_WORD.get(new["status"], new["status"])
        title = f"📦 {name}: {word}"
        bits = [new["event"]] if new["event"] and new["event"].lower() != word.lower() else []
        if new["location"]:
            bits.append(new["location"])
        if new["eta"] and new["status"] not in ("Delivered",):
            try:
                bits.append(f"Expected {dt.date.fromisoformat(new['eta']):%a %b %-d}")
            except ValueError:
                pass
        prio = 4 if new["status"] in ("Delivered", "OutForDelivery", "DeliveryFailure", "Exception", "AvailableForPickup") else 3
        core.notify(title, " · ".join(bits) or word, tags=["package"], priority=prio, kind="package")


def _ago(t):
    if not t:
        return ""
    try:
        when = dt.datetime.fromisoformat(str(t).replace("Z", "+00:00")).astimezone(core.TZ)
    except ValueError:
        return ""
    now = dt.datetime.now(core.TZ)
    if when.date() == now.date():
        return when.strftime("%-I:%M %p")
    if (now.date() - when.date()).days == 1:
        return "Yesterday " + when.strftime("%-I:%M %p")
    return when.strftime("%a %b %-d")


def public():
    out = []
    for p in sorted(_load()["packages"], key=lambda p: (p["status"] == "Delivered", -STATUS_RANK.get(p["status"], 0), -p["added"])):
        eta = None
        if p.get("eta") and p["status"] != "Delivered":
            try:
                e = dt.date.fromisoformat(p["eta"])
                today = dt.datetime.now(core.TZ).date()
                eta = "Today" if e == today else "Tomorrow" if e == today + dt.timedelta(days=1) else f"{e:%a %b %-d}"
            except ValueError:
                pass
        out.append({"number": p["number"], "name": p["name"], "status": p["status"],
                    "status_word": STATUS_WORD.get(p["status"], p["status"]), "event": p.get("event", ""),
                    "location": p.get("location", ""), "when": _ago(p.get("event_time")), "carrier": p.get("carrier", ""),
                    "eta": eta, "rank": STATUS_RANK.get(p["status"], 0)})
    return out


def view():
    return {"ready": ready(), "packages": public()}
