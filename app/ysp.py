"""Listening stats for the Music tab: your Spotify streaming-history export (history.py)
plus Your Spotify's live tracking for anything newer.

setup-yourspotify.sh puts Your Spotify's MongoDB on the Homebase network and
writes reports/yourspotify.json: {"mongo": "mongodb://your_spotify_db:27017/your_spotify"}.
The small pymongo library is installed on first use (nothing to change in .env).
"""
import datetime as dt
import importlib
import json
import os
import subprocess
import sys
import threading
import time

import history

core = None  # set by homebase.wire_modules()
DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
CONF_FILE = os.path.join(DATA_DIR, "yourspotify.json")
DEPS = os.getenv("DEPS_DIR", "/app/.deps")
_cache = {}
_install = {"state": None, "error": None}
RANGES = {"week": 7, "month": 30, "year": 365, "all": None}


def _conf():
    try:
        with open(CONF_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ready():
    return bool(_conf().get("mongo")) or history.status() is not None


def _pymongo():
    try:
        return importlib.import_module("pymongo")
    except ImportError:
        pass
    if _install["state"] is None:
        _install["state"] = "installing"

        def run():
            try:
                subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-cache-dir", "--target", DEPS,
                                "pymongo"], check=True, capture_output=True, timeout=600)
                if DEPS not in sys.path:
                    sys.path.insert(0, DEPS)
                importlib.invalidate_caches()
                _install["state"] = "done"
            except Exception as e:  # noqa: BLE001
                _install.update(state="failed", error=str(e)[:200])
        threading.Thread(target=run, daemon=True).start()
    return None


_client = {"c": None}


def _db():
    pm = _pymongo()
    if pm is None:
        return None
    if _client["c"] is None:
        _client["c"] = pm.MongoClient(_conf()["mongo"], serverSelectionTimeoutMS=5000)
    return _client["c"].get_default_database()


def _f(doc, *names, default=None):
    for n in names:
        if n in doc and doc[n] not in (None, ""):
            return doc[n]
    return default


def _ysp_plays(db, start, end):
    """Your Spotify's own plays as [(utc datetime, ms, track id, artist id)], end exclusive."""
    q = {"played_at": {"$gte": start, "$lt": end}} if start else {"played_at": {"$lt": end}}
    out = []
    proj = {"played_at": 1, "durationMs": 1, "id": 1, "primaryArtistId": 1, "artistIds": 1, "_id": 0}
    for d in db["infos"].find(q, proj):
        t = d.get("played_at")
        if not isinstance(t, dt.datetime):
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        artist = _f(d, "primaryArtistId") or ((d.get("artistIds") or [None])[0])
        out.append((t, int(_f(d, "durationMs", default=0) or 0), d.get("id"), artist))
    return out


def _names(db, coll, ids):
    ids = [i for i in ids if i]
    if not ids:
        return {}
    res = {}
    for d in db[coll].find({"id": {"$in": ids}}, {"id": 1, "name": 1, "_id": 0}):
        res[d["id"]] = d.get("name")
    return res


def _plays(db, start, end):
    """Every play between two UTC datetimes as [(local datetime, ms, song, artist, counts as a play, track id)].

    Your exported streaming history covers everything up to its last entry;
    Your Spotify's live tracking fills in what came after it."""
    out = []
    h_last = history.last_ts()
    for t, ms, song, artist, tid in history.plays(start, end):
        out.append((dt.datetime.fromtimestamp(t, core.TZ), ms, song, artist, ms >= history.MIN_PLAY_MS, tid))
    if db is not None:
        y_start = start
        if h_last is not None:
            cut = dt.datetime.fromtimestamp(h_last + 1, dt.timezone.utc)
            y_start = max(start, cut) if start else cut
        if y_start is None or y_start < end:
            raw = _ysp_plays(db, y_start, end)
            tn = _names(db, "tracks", {r[2] for r in raw})
            an = _names(db, "artists", {r[3] for r in raw})
            for t, ms, tid, aid in raw:
                out.append((t.astimezone(core.TZ), ms, tn.get(tid) or "Unknown track",
                            an.get(aid) or "Unknown artist", True, tid))
    return out


def _first(db):
    firsts = []
    if history.first_ts() is not None:
        firsts.append(dt.datetime.fromtimestamp(history.first_ts(), dt.timezone.utc))
    if db is not None:
        try:
            f = next(iter(db["infos"].find({}, {"played_at": 1, "_id": 0}).sort("played_at", 1).limit(1)), {})
            t = f.get("played_at")
            if isinstance(t, dt.datetime):
                firsts.append(t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc))
        except Exception:  # noqa: BLE001
            pass
    return min(firsts) if firsts else None


# ---- artwork ----------------------------------------------------------------
# The export has no pictures, so look each top song up once through the Music
# tab's Spotify login (single-item lookups still work for personal apps) and
# keep the image links in reports/spotify-history/.art.json forever.
ART_FILE = os.path.join(history.DIR, ".art.json")
_art = {"d": None, "queue": set(), "busy": False, "retry_at": 0}


def _art_data():
    if _art["d"] is None:
        try:
            with open(ART_FILE) as f:
                _art["d"] = json.load(f)
        except (OSError, ValueError):
            _art["d"] = {"tracks": {}, "artists": {}}
    return _art["d"]


def _img(images, small=True):
    imgs = sorted((i for i in images or [] if i.get("url")), key=lambda i: i.get("width") or 0)
    if not imgs:
        return ""
    for i in imgs:  # smallest that's still sharp on the screen
        if (i.get("width") or 0) >= 160:
            return i["url"]
    return imgs[-1]["url"]


def _fetch_art():
    import spotify  # noqa: PLC0415
    d = _art_data()
    try:
        while _art["queue"]:
            tid = _art["queue"].pop()
            try:
                t = spotify.api("GET", f"/tracks/{tid}")
            except spotify.SpotifyError as e:
                if e.args and e.args[0] in (401, 429):
                    _art["retry_at"] = time.time() + 900
                    break  # not connected yet, or asked to slow down: try again on a later visit
                d["tracks"][tid] = {"img": "", "artist": ""}
                continue
            aid = ((t.get("artists") or [{}])[0]).get("id") or ""
            d["tracks"][tid] = {"img": _img((t.get("album") or {}).get("images")), "artist": aid}
            if aid and aid not in d["artists"]:
                try:
                    a = spotify.api("GET", f"/artists/{aid}")
                    d["artists"][aid] = _img(a.get("images"))
                except spotify.SpotifyError:
                    d["artists"][aid] = ""
            time.sleep(0.3)
        os.makedirs(history.DIR, exist_ok=True)
        tmp = ART_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, ART_FILE)
    except Exception:  # noqa: BLE001
        pass
    finally:
        _art["busy"] = False
        for c in list(_cache):  # show the new pictures on the next refresh
            _cache.pop(c, None)


def _want(tid):
    if tid and tid not in _art_data()["tracks"]:
        _art["queue"].add(tid)
        if not _art["busy"] and time.time() >= _art["retry_at"]:
            _art["busy"] = True
            threading.Timer(0.1, _fetch_art).start()


def art_for_track(tid):
    if not tid:
        return ""
    t = _art_data()["tracks"].get(tid)
    if t is None:
        _want(tid)
        return ""
    return t.get("img", "")


def art_for_artist(tid):
    """An artist's photo, found through one of their songs."""
    if not tid:
        return ""
    t = _art_data()["tracks"].get(tid)
    if t is None:
        _want(tid)
        return ""
    return _art_data()["artists"].get(t.get("artist", ""), "") or ""


def _hrs(ms):
    return ms / 3_600_000


def build(rng):
    hs = history.status()
    if hs == "loading":
        return {"ready": True, "installing": True,
                "msg": "Reading your Spotify streaming history. The first time takes a minute or two."}
    db = None
    if _conf().get("mongo"):
        db = _db()
        if db is None and hs != "ready":
            return {"ready": True, "installing": _install["state"] == "installing",
                    "error": _install["error"] if _install["state"] == "failed" else None}
    days = RANGES.get(rng, 30)
    now = dt.datetime.now(core.TZ)
    end = now.astimezone(dt.timezone.utc)
    start = (now - dt.timedelta(days=days)).astimezone(dt.timezone.utc) if days else None
    plays = _plays(db, start, end)
    prev = _plays(db, start - dt.timedelta(days=days), start) if days else []
    total = sum(p[1] for p in plays)
    prev_total = sum(p[1] for p in prev)

    art, trk = {}, {}
    n_plays = 0
    for _, ms, song, artist, counts, tid in plays:
        a = art.setdefault(artist, [0, 0, {}])
        a[0] += ms
        t = trk.setdefault((song, artist), [0, 0, tid])
        t[0] += ms
        if tid:
            t[2] = t[2] or tid
            a[2][tid] = a[2].get(tid, 0) + 1
        if counts:
            n_plays += 1
            a[1] += 1
            t[1] += 1
    top_a = sorted(art.items(), key=lambda kv: -kv[1][0])[:5]
    top_t = sorted(trk.items(), key=lambda kv: (-kv[1][1], -kv[1][0]))[:5]

    hours = [0] * 24
    for t, ms, *_ in plays:
        hours[t.hour] += ms
    peak = max(range(24), key=lambda h: hours[h]) if total else None
    # minutes per day (week/month), per month (year), per year (all time, once there's more than a year)
    series = []
    if days and days <= 30:
        per = {}
        for t, ms, *_ in plays:
            per[t.date()] = per.get(t.date(), 0) + ms
        for i in range(days - 1, -1, -1):
            d = now.date() - dt.timedelta(days=i)
            label = f"{d:%a}" if days <= 7 else (f"{d:%b %-d}" if i % 7 == 0 else "")
            series.append({"label": label, "full": f"{d:%a %b %-d}",
                           "minutes": round(per.get(d, 0) / 60000)})
    else:
        per = {}
        for t, ms, *_ in plays:
            k = (t.year, t.month)
            per[k] = per.get(k, 0) + ms
        years = sorted({y for y, _ in per})
        if not days and len(years) > 1:
            for y in years[-12:]:
                series.append({"label": f"'{y % 100:02d}", "full": str(y),
                               "minutes": round(sum(v for (yy, _), v in per.items() if yy == y) / 60000)})
        else:
            keys = sorted(per)[-12:]
            for y, m in keys:
                d = dt.date(y, m, 1)
                series.append({"label": f"{d:%b}"[:1] if len(keys) > 8 else f"{d:%b}", "full": f"{d:%B %Y}",
                               "minutes": round(per[(y, m)] / 60000)})

    def hour_word(h):
        part = "Mornings" if 5 <= h < 12 else "Afternoons" if 12 <= h < 17 else "Evenings" if 17 <= h < 22 else "Late nights"
        return f"{part} · {h % 12 or 12} {'AM' if h < 12 else 'PM'}"

    first = _first(db)
    # only compare with the period before if your history covers all of it
    if days and first and first > start - dt.timedelta(days=days):
        prev_total = 0
    return {
        "ready": True, "range": rng,
        "hours": round(_hrs(total), 1), "minutes_per_day": round(total / 60000 / days) if days else None,
        "change_pct": round((total - prev_total) / prev_total * 100) if prev_total else None,
        "plays": n_plays, "artists": len(art), "tracks": len(trk),
        "peak": hour_word(peak) if peak is not None else None,
        "top_artists": [{"name": k, "hours": round(_hrs(v[0]), 1), "plays": v[1],
                         "img": art_for_artist(max(v[2], key=v[2].get) if v[2] else None)} for k, v in top_a],
        "top_tracks": [{"name": k[0], "artist": k[1], "plays": v[1], "img": art_for_track(v[2])} for k, v in top_t],
        "series": series, "series_unit": "year" if series and series[0]["label"].startswith("'") else None,
        "since": f"{first.astimezone(core.TZ):%b %Y}" if first else None,
        "history_error": history.error() if hs == "error" else None,
    }


def view(rng="month"):
    if not ready():
        return {"ready": False}
    rng = rng if rng in RANGES else "month"
    c = _cache.get(rng)
    ttl = 600 if rng in ("week", "month") else 3600
    hsig = history.status() and json.dumps(history._state["sig"])
    if c and time.time() - c[0] < ttl and c[2] == hsig:
        return c[1]
    try:
        v = build(rng)
    except Exception as e:  # noqa: BLE001
        v = {"ready": True, "error": str(e)[:200]}
    if not v.get("installing") and not v.get("error"):
        _cache[rng] = (time.time(), v, hsig)
    return v
