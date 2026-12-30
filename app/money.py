"""Money tab: this month's budget from Actual Budget, subscriptions from Wallos,
and a daily automatic bank sync.

Actual is read through the actual-http-api sidecar (set up by setup-money.sh).
Wallos is read from a copy of its SQLite database that a cron job refreshes
every hour, so nothing in .env has to change.
Settings live in reports/money.json (written by setup-money.sh).
"""
import calendar
import datetime as dt
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request

core = None  # set by homebase.wire_modules()
DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
CONF_FILE = os.path.join(DATA_DIR, "money.json")
STATE_FILE = os.path.join(DATA_DIR, "money-state.json")
WALLOS_DB = os.path.join(DATA_DIR, "wallos.db")
SYNC_TIME = os.getenv("BANK_SYNC_TIME", "06:00")
_lock = threading.Lock()
_cache = {"t": 0.0, "v": None}


# ---------------------------------------------------------------- helpers
def _conf():
    try:
        with open(CONF_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(s):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(STATE_FILE + ".tmp", "w") as f:
        json.dump(s, f)
    os.replace(STATE_FILE + ".tmp", STATE_FILE)


def _now():
    return dt.datetime.now(core.TZ)


def _api(path, method="GET", body=None, timeout=20):
    c = _conf()
    base = (c.get("api_url") or "http://actual-api:5007").rstrip("/")
    headers = {"x-api-key": c.get("api_key", ""), "Content-Type": "application/json"}
    if c.get("encryption_password"):
        headers["budget-encryption-password"] = c["encryption_password"]
    data = json.dumps(body or {}).encode() if method != "GET" else None
    req = urllib.request.Request(f"{base}/v1/budgets/{c.get('sync_id', '')}{path}", data=data,
                                 headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read().decode() or "{}")
        _stuck(False)
        return out
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        try:
            detail = json.loads(detail).get("error") or detail
        except ValueError:
            pass
        if e.code >= 500:
            _stuck(True, detail)
        raise RuntimeError(f"{e.code}: {detail}") from None


def _stuck(on, detail=""):
    """Leave a note for scripts/actual-watchdog.sh, which restarts the actual-api container on the host.
    (Homebase can't restart other containers itself without full Docker access.)"""
    p = os.path.join(core.REPORT_DIR, "actual-api-stuck")
    try:
        if on:
            with open(p, "w") as f:
                f.write(f"{int(time.time())} {detail[:200]}\n")
            core.log(f"Actual helper returned an error; flagged for restart ({detail[:80]})")
        elif os.path.exists(p):
            os.remove(p)
            core.log("Actual helper is answering again")
    except OSError:
        pass


def _dollars(cents):
    """Actual stores money as whole cents."""
    return (cents or 0) / 100


def money_fmt(v, decimals=0):
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.{decimals}f}"


# ---------------------------------------------------------------- Actual
def actual_ready():
    c = _conf()
    return bool(c.get("api_key") and c.get("sync_id"))


def budget_month():
    t = _now()
    month = t.strftime("%Y-%m")
    raw = _api(f"/months/{month}")
    m = raw.get("data", raw)
    cats = []
    for g in m.get("categoryGroups", []):
        if g.get("is_income"):
            continue
        for c in g.get("categories", []):
            if c.get("hidden"):
                continue
            budgeted, spent, bal = _dollars(c.get("budgeted")), -_dollars(c.get("spent")), _dollars(c.get("balance"))
            if budgeted == 0 and spent == 0:
                continue
            cats.append({"name": c.get("name", ""), "group": g.get("name", ""), "budgeted": round(budgeted, 2),
                         "spent": round(spent, 2), "left": round(bal, 2),
                         "pct": round(min(150, spent / budgeted * 100)) if budgeted > 0 else (150 if spent > 0 else 0)})
    cats.sort(key=lambda c: (c["left"] >= 0, -c["spent"]))  # overspent first, then biggest spend
    dim = calendar.monthrange(t.year, t.month)[1]
    budgeted = _dollars(m.get("totalBudgeted"))
    spent = -_dollars(m.get("totalSpent"))
    if budgeted < 0:  # some versions report budgeted as negative
        budgeted = -budgeted
    return {
        "month": t.strftime("%B"),
        "to_budget": round(_dollars(m.get("toBudget")), 2),
        "income": round(_dollars(m.get("totalIncome")), 2),
        "budgeted": round(budgeted, 2),
        "spent": round(spent, 2),
        "month_pct": round(t.day / dim * 100),
        "spent_pct": round(spent / budgeted * 100) if budgeted else None,
        "overspent": [c["name"] for c in cats if c["left"] < 0],
        "categories": cats[:8],
    }


def accounts():
    raw = _api("/accounts")
    out = []
    for a in raw.get("data", raw if isinstance(raw, list) else []):
        if a.get("closed"):
            continue
        try:
            b = _api(f"/accounts/{a['id']}/balance")
            bal = _dollars(b.get("data", b) if isinstance(b, dict) else b)
        except Exception:  # noqa: BLE001
            bal = None
        out.append({"name": a.get("name", ""), "balance": bal, "offbudget": bool(a.get("offbudget"))})
    return out


# ---------------------------------------------------------------- bank sync
def run_bank_sync(reason="scheduled"):
    """Ask Actual to pull new transactions from every linked bank."""
    st = _state()
    started = _now()
    try:
        res = _api("/accounts/banksync", method="POST", timeout=180)
        errors = []
        # The API reports per-account problems in a few shapes depending on version
        for key in ("errors", "failures"):
            for e in (res.get(key) or []) if isinstance(res, dict) else []:
                errors.append(e.get("message") or e.get("error") or str(e) if isinstance(e, dict) else str(e))
        ok = not errors
        st["last_sync"] = {"at": started.isoformat(timespec="seconds"), "ok": ok, "reason": reason,
                           "errors": errors[:5]}
    except Exception as e:  # noqa: BLE001
        ok = False
        st["last_sync"] = {"at": started.isoformat(timespec="seconds"), "ok": False, "reason": reason,
                           "errors": [str(e)[:300]]}
    if ok:
        st["last_ok"] = started.isoformat(timespec="seconds")
    _save_state(st)
    _cache["t"] = 0
    if not ok:
        msg = st["last_sync"]["errors"][0] if st["last_sync"]["errors"] else "unknown error"
        reauth = any(w in msg.lower() for w in ("auth", "login", "credential", "reconnect", "expired", "mfa"))
        core.notify("Bank sync needs you" if reauth else "Bank sync failed",
                    (f"{msg}\nOpen SimpleFIN Bridge and reconnect that bank, then tap Sync now on the Money tab."
                     if reauth else f"{msg}\nIt will try again tomorrow morning, or tap Sync now on the Money tab."),
                    tags=["bank"], priority=4, kind="bank")
    return {"ok": ok, "toast": "Bank sync finished" if ok else "Bank sync had a problem. Check the Money tab.",
            "last_sync": st["last_sync"]}


def bank_sync_check():
    if not actual_ready():
        return
    t = _now()
    h, m = (int(x) for x in SYNC_TIME.split(":"))
    if (t.hour, t.minute) < (h, m):
        return
    st = _state()
    if st.get("sync_day") == t.date().isoformat():
        return
    st["sync_day"] = t.date().isoformat()
    _save_state(st)
    threading.Thread(target=run_bank_sync, daemon=True).start()


# ---------------------------------------------------------------- alerts
RENEWAL_TIME = os.getenv("RENEWAL_ALERT_TIME", "18:00")


def _sent(st, key):
    month = _now().strftime("%Y-%m")
    box = st.setdefault("sent", {})
    for k in [k for k in box if k != month]:  # forget older months
        box.pop(k)
    if key in box.setdefault(month, []):
        return True
    box[month].append(key)
    return False


def renewal_check():
    """The evening before, one alert listing everything that renews tomorrow."""
    t = _now()
    h, m = (int(x) for x in RENEWAL_TIME.split(":"))
    if (t.hour, t.minute) < (h, m) or t.hour >= 22:
        return
    st = _state()
    if st.get("renewal_day") == t.date().isoformat():
        return
    st["renewal_day"] = t.date().isoformat()
    _save_state(st)
    subs = subscriptions()
    if not subs:
        return
    due = [s for s in subs["items"] if s["days"] == 1]
    if not due:
        return
    total = sum(s["price"] for s in due)
    if len(due) == 1:
        s = due[0]
        title = f"{s['name']} renews tomorrow, {s['symbol']}{s['price']:.2f}"
        msg = f"Billed every {s['every']}. Cancel today if you don't want it to renew."
    else:
        title = f"{len(due)} subscriptions renew tomorrow, ${total:.2f}"
        msg = "\n".join(f"{s['name']}: {s['symbol']}{s['price']:.2f} / {s['every']}" for s in due)
    core.notify(title, msg, tags=["credit_card"], priority=3, kind="renewal")


def overspend_check():
    """Alert once per category per month when it goes over, or hits 90% before day 20."""
    if not actual_ready():
        return
    st = _state()
    if time.time() - st.get("overspend_checked", 0) < 3600:
        return
    st["overspend_checked"] = time.time()
    _save_state(st)
    try:
        b = budget_month()
    except Exception as e:  # noqa: BLE001
        core.log(f"overspend check: {e}")
        return
    t = _now()
    st = _state()
    over, close = [], []
    for c in b["categories"]:
        if c["budgeted"] <= 0:
            continue
        if c["left"] < 0 and not _sent(st, f"over:{c['name']}"):
            over.append(c)
        elif t.day <= 20 and c["spent"] >= 0.9 * c["budgeted"] and c["left"] >= 0 and not _sent(st, f"90:{c['name']}"):
            close.append(c)
    _save_state(st)
    for c in over:
        core.notify(f"{c['name']} is over budget",
                    f"{money_fmt(c['spent'])} spent of {money_fmt(c['budgeted'])}, {money_fmt(-c['left'])} over for {b['month']}. "
                    "Cover it by moving money from another category in Actual.",
                    tags=["warning"], priority=3, kind="overspend")
    for c in close:
        core.notify(f"{c['name']} is at {round(c['spent'] / c['budgeted'] * 100)}% already",
                    f"{money_fmt(c['left'])} left of {money_fmt(c['budgeted'])} with {calendar.monthrange(t.year, t.month)[1] - t.day} days to go in {b['month']}.",
                    tags=["chart_with_upwards_trend"], priority=2, kind="overspend")


def spending(start, end):
    """Money spent (outflows, not transfers) in on-budget accounts between two dates, inclusive."""
    raw = _api("/accounts")
    total = 0.0
    for a in raw.get("data", []):
        if a.get("closed") or a.get("offbudget"):
            continue
        tx = _api(f"/accounts/{a['id']}/transactions?since_date={start.isoformat()}&until_date={end.isoformat()}")
        for x in tx.get("data", []):
            d = str(x.get("date", ""))[:10]
            if not (start.isoformat() <= d <= end.isoformat()):
                continue
            if x.get("transfer_id") or x.get("is_parent"):
                continue
            amt = x.get("amount") or 0
            if amt < 0:
                total += -amt / 100
    return round(total, 2)


def weekly_summary(days):
    """For the weekly report: spending this week vs last, and renewals in the next 7 days."""
    out = {}
    if actual_ready():
        try:
            out["this_week"] = spending(days[0], days[-1])
            out["last_week"] = spending(days[0] - dt.timedelta(days=7), days[-1] - dt.timedelta(days=7))
        except Exception as e:  # noqa: BLE001
            core.log(f"weekly money: {e}")
    try:
        subs = subscriptions()
    except Exception:  # noqa: BLE001
        subs = None
    if subs:
        out["renewals"] = [s for s in subs["items"] if s["days"] is not None and 1 <= s["days"] <= 7]
    return out


# ---------------------------------------------------------------- Wallos
_CYCLE_PER_MONTH = {1: 30.44, 2: 4.345, 3: 1.0, 4: 1 / 12}  # daily, weekly, monthly, yearly
_CYCLE_WORD = {1: "day", 2: "week", 3: "month", 4: "year"}


def subscriptions():
    if not os.path.exists(WALLOS_DB):
        return None
    con = sqlite3.connect(f"file:{WALLOS_DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {r["name"] for r in con.execute("PRAGMA table_info(subscriptions)")}
        rows = con.execute("SELECT * FROM subscriptions").fetchall()
        cur = {}
        try:
            for r in con.execute("SELECT * FROM currencies"):
                cur[r["id"]] = {"symbol": r["symbol"], "rate": float(r["rate"] or 1) if "rate" in r.keys() else 1.0}
        except sqlite3.Error:
            pass
        cats = {}
        try:
            cats = {r["id"]: r["name"] for r in con.execute("SELECT id, name FROM categories")}
        except sqlite3.Error:
            pass
    finally:
        con.close()
    today = _now().date()
    subs = []
    for r in rows:
        if "inactive" in cols and r["inactive"]:
            continue
        price = float(r["price"] or 0)
        c = cur.get(r["currency_id"]) if "currency_id" in cols else None
        rate = (c or {}).get("rate") or 1.0
        main_price = price / rate if rate else price
        cycle = int(r["cycle"] or 3) if "cycle" in cols else 3
        freq = max(1, int(r["frequency"] or 1)) if "frequency" in cols else 1
        monthly = main_price * _CYCLE_PER_MONTH.get(cycle, 1.0) / freq
        nxt = None
        if "next_payment" in cols and r["next_payment"]:
            try:
                nxt = dt.date.fromisoformat(str(r["next_payment"])[:10])
            except ValueError:
                pass
        every = _CYCLE_WORD.get(cycle, "month")
        subs.append({"name": r["name"], "price": round(price, 2), "symbol": (c or {}).get("symbol") or "$",
                     "every": every if freq == 1 else f"{freq} {every}s", "monthly": round(monthly, 2),
                     "next": nxt.isoformat() if nxt else None,
                     "days": (nxt - today).days if nxt else None,
                     "category": cats.get(r["category_id"], "") if "category_id" in cols else ""})
    subs.sort(key=lambda s: (s["days"] is None, s["days"] if s["days"] is not None else 0))
    total = sum(s["monthly"] for s in subs)
    week = [s for s in subs if s["days"] is not None and 0 <= s["days"] <= 7]
    try:
        age_h = (time.time() - os.path.getmtime(WALLOS_DB)) / 3600
    except OSError:
        age_h = None
    return {"monthly": round(total, 2), "yearly": round(total * 12, 2), "count": len(subs),
            "next_week": round(sum(s["price"] for s in week), 2), "next_week_count": len(week),
            "items": subs, "copied_hours_ago": round(age_h, 1) if age_h is not None else None}


# ---------------------------------------------------------------- view
def view(force=False):
    try:
        wallos_changed = os.path.getmtime(WALLOS_DB) > _cache["t"]
    except OSError:
        wallos_changed = False
    if not force and not wallos_changed and _cache["v"] and time.time() - _cache["t"] < 300:
        return _cache["v"]
    out = {"actual": actual_ready(), "wallos": os.path.exists(WALLOS_DB)}
    if out["actual"]:
        try:
            out["budget"] = budget_month()
        except Exception as e:  # noqa: BLE001
            out["budget_error"] = str(e)[:200]
        try:
            accts = accounts()
            on = [a for a in accts if not a["offbudget"] and a["balance"] is not None]
            out["accounts"] = {"on_budget": round(sum(a["balance"] for a in on), 2), "items": accts}
        except Exception as e:  # noqa: BLE001
            out["accounts_error"] = str(e)[:200]
    try:
        out["subs"] = subscriptions()
    except Exception as e:  # noqa: BLE001
        out["subs_error"] = str(e)[:200]
    st = _state()
    ls = st.get("last_sync")
    if ls:
        at = dt.datetime.fromisoformat(ls["at"])
        ls = dict(ls, label=(at.strftime("%-I:%M %p") if at.date() == _now().date() else at.strftime("%a %-I:%M %p")))
    out["last_sync"] = ls
    out["sync_time"] = SYNC_TIME
    _cache.update(t=time.time(), v=out)
    return out
