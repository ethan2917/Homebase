"""Two-way Garmin Connect hydration (unofficial API via python-garminconnect)."""
import getpass
import os
import threading
import time

DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
TOKEN_DIR = os.path.join(DATA_DIR, "garmin-tokens")
GLASS_ML = float(os.getenv("WATER_GLASS_ML", "237"))   # 8 oz
UNIT = os.getenv("WATER_UNIT", "oz")                     # oz or ml
GOAL_ML = float(os.getenv("WATER_GOAL_OZ", "128")) * 29.5735  # fixed daily minimum (1 gallon)
HIST_FILE = os.path.join(DATA_DIR, "water-history.json")

core = None  # set by homebase
_lock = threading.Lock()
_client = {"c": None, "err": None, "t": 0.0}
_cache = {"t": 0.0, "v": None}


def _fmt(ml):
    if ml is None:
        return None
    return f"{ml / 29.5735:.0f} oz" if UNIT == "oz" else f"{ml:.0f} ml"


def has_tokens():
    return os.path.isdir(TOKEN_DIR) and any(os.scandir(TOKEN_DIR))


def _get_client():
    with _lock:
        if _client["c"]:
            return _client["c"]
        if not has_tokens():
            raise RuntimeError("Garmin isn't connected. Run --garmin-login once.")
        if _client["err"] and time.time() - _client["t"] < 600:
            raise RuntimeError(_client["err"])  # don't hammer Garmin after a failure
        from garminconnect import Garmin
        try:
            g = Garmin()
            g.login(tokenstore=TOKEN_DIR)
            _client.update(c=g, err=None)
            return g
        except Exception as e:  # noqa: BLE001
            _client.update(err=f"Garmin sign-in failed: {e}", t=time.time())
            raise RuntimeError(_client["err"]) from None


def today(force=False):
    if not has_tokens():
        return {"connected": False, "glass_label": _fmt(GLASS_ML)}
    if not force and _cache["v"] and time.time() - _cache["t"] < 120:
        return _cache["v"]
    g = _get_client()
    cdate = core.dt.datetime.now(core.TZ).date().isoformat()
    d = g.get_hydration_data(cdate) or {}
    value = d.get("valueInML") or 0
    goal = GOAL_ML
    v = {"connected": True, "value_ml": value, "goal_ml": goal,
         "value_label": _fmt(value), "goal_label": _fmt(goal),
         "pct": round(min(100, value / goal * 100)) if goal else None,
         "glasses": round(value / GLASS_ML, 1), "glass_ml": GLASS_ML, "glass_label": _fmt(GLASS_ML)}
    _cache.update(t=time.time(), v=v)
    return v


def history(days=14):
    """{date: ml} for past days. Finished days are cached so Garmin is asked once per day."""
    import json
    try:
        with open(HIST_FILE) as f:
            h = json.load(f)
    except (OSError, ValueError):
        h = {}
    today = core.dt.datetime.now(core.TZ).date()
    g = None
    for i in range(1, days + 1):
        k = (today - core.dt.timedelta(days=i)).isoformat()
        if k in h:
            continue
        g = g or _get_client()
        d = g.get_hydration_data(k) or {}
        h[k] = d.get("valueInML") or 0
    t = today.isoformat()
    h[t] = (_cache["v"] or {}).get("value_ml", h.get(t, 0))
    keep = sorted(h)[-60:]
    h = {k: h[k] for k in keep}
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(HIST_FILE, "w") as f:
        json.dump(h, f)
    return h


def add(ml=None):
    ml = GLASS_ML if ml is None else float(ml)
    g = _get_client()
    g.add_hydration_data(value_in_ml=ml)
    time.sleep(0.5)
    v = today(force=True)
    word = "added" if ml > 0 else "removed"
    v["toast"] = f"{_fmt(abs(ml))} water {word} · {v['value_label']} today (synced to Garmin)"
    return v


def interactive_login():
    """docker exec -it homebase python /app/homebase.py --garmin-login"""
    from garminconnect import Garmin
    os.makedirs(TOKEN_DIR, exist_ok=True)
    email = input("Garmin email: ").strip()
    password = getpass.getpass("Garmin password: ")
    g = Garmin(email, password, prompt_mfa=lambda: input("Code from Garmin (email or app): ").strip())
    g.login(tokenstore=TOKEN_DIR)
    os.chmod(TOKEN_DIR, 0o700)
    d = g.get_hydration_data(core.dt.datetime.now(core.TZ).date().isoformat()) or {}
    print(f"Connected. Water today: {_fmt(d.get('valueInML') or 0)}. "
          "Your password was not saved, only a login token.")
