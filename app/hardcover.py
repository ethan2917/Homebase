"""Reading from Hardcover (hardcover.app): what you're reading, books finished this year, reading days.

Read-only. Uses your personal API token from hardcover.app/account/api, entered in the phone
app's Settings or set as HARDCOVER_TOKEN in .env. Syncs every 30 minutes (4 small requests;
Hardcover allows 60 a minute).
"""
import datetime as dt
import json
import os
import threading
import time
import urllib.error
import urllib.request

core = None  # set by homebase.wire_modules()
API = os.getenv("HARDCOVER_API", "https://api.hardcover.app/v1/graphql")
TOKEN = os.getenv("HARDCOVER_TOKEN", "")
SYNC_EVERY = 30 * 60
_lock = threading.Lock()
_state = None


def _path(name):
    return os.path.join(core.REPORT_DIR, name)


def token():
    t = TOKEN
    if not t:
        try:
            with open(_path("hardcover_login.json")) as f:
                t = json.load(f).get("token", "")
        except (OSError, ValueError):
            t = ""
    t = t.strip()
    return t[7:].strip() if t.lower().startswith("bearer ") else t


def enabled():
    return bool(token())


def _gql(query, variables=None, tok=None):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(API, data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {tok or token()}", "User-Agent": "homebase"})
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.loads(r.read().decode())
    if out.get("errors"):
        raise RuntimeError(out["errors"][0].get("message", "query failed"))
    return out["data"]


def _me(tok=None):
    me = _gql("query { me { id username } }", tok=tok)["me"]
    me = me[0] if isinstance(me, list) else me
    if not me or not me.get("id"):
        raise RuntimeError("Hardcover didn't return your account")
    return me


CURRENT = """query($u: Int!) {
  user_books(where: {user_id: {_eq: $u}, status_id: {_eq: 2}}, order_by: {updated_at: desc}, limit: 5) {
    book { title pages }
    user_book_reads(order_by: {id: desc}, limit: 1) { progress progress_pages started_at }
  }
}"""
FINISHED = """query($u: Int!, $since: date!) {
  user_books(where: {user_id: {_eq: $u}, status_id: {_eq: 3}, last_read_date: {_gte: $since}}, order_by: {last_read_date: desc}) {
    last_read_date
    book { title }
  }
}"""
JOURNAL = """query($u: Int!, $since: timestamptz!) {
  reading_journals(where: {user_id: {_eq: $u}, event: {_in: ["progress_updated", "status_read"]}, action_at: {_gte: $since}},
                   order_by: {action_at: desc}, limit: 1000) {
    action_at
    event
    book_id
  }
}"""


def sync():
    global _state
    if not enabled():
        return None
    with _lock:
        errors = {}
        old = _load() or {}
        try:
            me = _me()
        except Exception as e:  # noqa: BLE001
            _state = {**old, "error": _err(e), "tried_at": int(time.time())}
            _save(_state)
            core.log(f"hardcover: sync failed ({_state['error']})")
            return _state
        out = {"user": me.get("username"), "tried_at": int(time.time()), "synced_at": int(time.time()), "error": None}
        today = dt.datetime.now(core.TZ).date()
        try:
            rows = _gql(CURRENT, {"u": me["id"]})["user_books"]
            cur = []
            for r in rows:
                rd = (r.get("user_book_reads") or [{}])[0] if r.get("user_book_reads") else {}
                pages = (r.get("book") or {}).get("pages")
                pct = rd.get("progress")
                if pct is None and rd.get("progress_pages") and pages:
                    pct = rd["progress_pages"] / pages * 100
                cur.append({"title": (r.get("book") or {}).get("title") or "A book", "pages": pages,
                            "pct": round(pct) if pct is not None else None, "page": rd.get("progress_pages")})
            out["reading"] = cur
        except Exception as e:  # noqa: BLE001
            errors["reading"] = _err(e)
            out["reading"] = old.get("reading", [])
        try:
            rows = _gql(FINISHED, {"u": me["id"], "since": f"{today.year}-01-01"})["user_books"]
            out["finished"] = [{"title": (r.get("book") or {}).get("title"), "date": r.get("last_read_date")} for r in rows]
        except Exception as e:  # noqa: BLE001
            errors["finished"] = _err(e)
            out["finished"] = old.get("finished")
        try:
            since = (dt.datetime.now(core.TZ) - dt.timedelta(days=400)).isoformat()
            rows = _gql(JOURNAL, {"u": me["id"], "since": since})["reading_journals"]
            days, evenings = set(), set()
            for r in rows:
                try:
                    t = dt.datetime.fromisoformat(r["action_at"].replace("Z", "+00:00")).astimezone(core.TZ)
                except (KeyError, ValueError, AttributeError):
                    continue
                days.add(t.date().isoformat())
                if t.hour >= 18 or t.hour < 3:  # read in the evening: counts for that night
                    evenings.add((t.date() - dt.timedelta(days=1 if t.hour < 3 else 0)).isoformat())
            out["days"] = sorted(days)
            out["evenings"] = sorted(evenings)
        except Exception as e:  # noqa: BLE001
            errors["days"] = _err(e)
            out["days"] = old.get("days")
            out["evenings"] = old.get("evenings")
        out["errors"] = errors
        _state = out
        _save(out)
        core.log(f"hardcover: synced ({len(out.get('reading') or [])} reading, "
                 f"{len(out.get('finished') or [])} finished this year, {len(out.get('days') or [])} reading days)"
                 + (f"; problems: {errors}" if errors else ""))
        return out


def _err(e):
    if isinstance(e, urllib.error.HTTPError):
        return "Hardcover didn't accept the token" if e.code in (401, 403) else f"HTTP {e.code}"
    return str(e)[:160]


def _load():
    try:
        with open(_path("hardcover.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(s):
    try:
        tmp = _path("hardcover.json.tmp")
        with open(tmp, "w") as f:
            json.dump(s, f, indent=1)
        os.replace(tmp, _path("hardcover.json"))
    except OSError:
        pass


def state():
    global _state
    if _state is None:
        _state = _load()
    return _state if enabled() else None


def check():
    """Scheduler job: refresh every half hour."""
    if not enabled():
        return
    s = state()
    if not s or time.time() - (s.get("tried_at") or 0) >= SYNC_EVERY:
        sync()
        for k in ("life_week", "life_year"):
            try:
                import trends
                trends._cache.pop(k, None)
            except Exception:  # noqa: BLE001
                pass


def connect(tok):
    global _state
    tok = (tok or "").strip()
    if tok.lower().startswith("bearer "):
        tok = tok[7:].strip()
    if len(tok) < 20:
        raise ValueError("Paste the API token from hardcover.app/account/api")
    try:
        _me(tok)
    except urllib.error.HTTPError as e:
        raise ValueError("Hardcover didn't accept that token" if e.code in (401, 403) else f"Hardcover said {e.code}") from None
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Couldn't reach Hardcover: {e}") from None
    os.makedirs(core.REPORT_DIR, exist_ok=True)
    with open(_path("hardcover_login.json"), "w") as f:
        json.dump({"token": tok}, f)
    os.chmod(_path("hardcover_login.json"), 0o600)
    _state = None
    s = sync()
    return {"ok": True, "hardcover": view(), "toast": f"Hardcover connected as {s.get('user')}" if s and s.get("user") else "Hardcover connected"}


def disconnect():
    global _state
    for n in ("hardcover_login.json", "hardcover.json"):
        try:
            os.remove(_path(n))
        except OSError:
            pass
    _state = None
    return {"ok": True, "hardcover": view(), "toast": "Hardcover disconnected"}


# ---------------------------------------------------------------- used by the rest of Homebase
def reading_days():
    s = state()
    return set(s.get("days") or []) if s and s.get("days") is not None else None


def reading_evenings():
    """Dates whose evening (6 PM to 3 AM) had a reading progress update."""
    s = state()
    return set(s.get("evenings") or []) if s and s.get("evenings") is not None else None


def finished_between(start, end):
    s = state()
    if not s or s.get("finished") is None:
        return None
    return [b for b in s["finished"] if b.get("date") and start.isoformat() <= b["date"] <= end.isoformat()]


def read_days_between(start, end):
    days = reading_days()
    if days is None:
        return None
    return sum(1 for d in days if start.isoformat() <= d <= end.isoformat())


def finished_this_year():
    s = state()
    if not s or s.get("finished") is None:
        return None
    y = str(dt.datetime.now(core.TZ).year)
    return [b for b in s["finished"] if str(b.get("date") or "").startswith(y)]


def streak():
    """Consecutive reading days ending today (or yesterday, if you haven't read yet today)."""
    days = reading_days()
    if not days:
        return 0
    d = dt.datetime.now(core.TZ).date()
    if d.isoformat() not in days:
        d -= dt.timedelta(days=1)
    n = 0
    while d.isoformat() in days:
        n += 1
        d -= dt.timedelta(days=1)
    return n


def current():
    s = state()
    return (s or {}).get("reading") or []


def view():
    if not enabled():
        return {"enabled": False, "from_env": False}
    s = state() or {}
    ago = int((time.time() - s["synced_at"]) / 60) if s.get("synced_at") else None
    fin = finished_this_year()
    return {"enabled": True, "from_env": bool(TOKEN), "user": s.get("user"), "error": s.get("error"),
            "problems": s.get("errors") or {}, "reading": current(), "finished_count": len(fin) if fin is not None else None,
            "streak": streak(), "synced": f"{ago} min ago" if ago is not None and ago < 120 else (f"{ago // 60}h ago" if ago else None)}
