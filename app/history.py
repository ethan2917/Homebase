"""Your Spotify extended streaming history, read straight from Spotify's export files.

Spotify's API no longer lets personal apps look songs up in bulk, so Your
Spotify can't import old history. The export already has every song, artist
and play time, so the Music tab reads it directly instead.

Put the zip from Spotify (my_spotify_data.zip) or the loose
Streaming_History_Audio_*.json files in reports/spotify-history/. They are
read once in the background and kept as a small cache (.cache.json) so
restarts are quick. Adding or replacing files rebuilds the cache.
"""
import bisect
import datetime as dt
import glob
import json
import os
import threading
import zipfile
from array import array

DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
DIR = os.path.join(DATA_DIR, "spotify-history")
CACHE = os.path.join(DIR, ".cache.json")
MIN_PLAY_MS = 30_000
CACHE_VERSION = 2  # Spotify counts a stream once it passes 30 seconds

_lock = threading.Lock()
_state = {"status": None, "error": None, "sig": None, "data": None}


def _files():
    if not os.path.isdir(DIR):
        return []
    out = []
    for p in sorted(glob.glob(os.path.join(DIR, "*"))):
        b = os.path.basename(p)
        if b.startswith("."):
            continue
        if b.lower().endswith(".zip") or (b.startswith("Streaming_History_Audio") and b.endswith(".json")):
            out.append(p)
    return out


def _signature(files):
    sig = []
    for p in files:
        try:
            s = os.stat(p)
            sig.append([os.path.basename(p), s.st_size, int(s.st_mtime)])
        except OSError:
            pass
    return [CACHE_VERSION] + sig


def _rows(files):
    """Yield the raw play records from every history file (zip members included)."""
    for p in files:
        if p.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(p) as z:
                    for name in sorted(z.namelist()):
                        b = os.path.basename(name)
                        if b.startswith("Streaming_History_Audio") and b.endswith(".json"):
                            with z.open(name) as f:
                                yield from json.load(f)
            except zipfile.BadZipFile:
                raise ValueError(f"{os.path.basename(p)} isn't a complete zip file. Copy it again.")
        else:
            with open(p, encoding="utf-8") as f:
                yield from json.load(f)


def _parse(files):
    seen = set()
    recs = []
    for r in _rows(files):
        track = r.get("master_metadata_track_name")
        artist = r.get("master_metadata_album_artist_name")
        ts = r.get("ts")
        if not track or not artist or not ts:
            continue  # podcasts, audiobooks and unknown items
        try:
            t = int(dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
        except ValueError:
            continue
        ms = int(r.get("ms_played") or 0)
        key = (t, track, artist)
        if key in seen:
            continue  # files can overlap
        seen.add(key)
        uri = r.get("spotify_track_uri") or ""
        recs.append((t, ms, track, artist, uri.rsplit(":", 1)[-1] if uri.startswith("spotify:track:") else ""))
    recs.sort()
    artists, a_idx, tracks, t_idx = [], {}, [], {}
    ts, mss, tr, ar = [], [], [], []
    for t, ms, track, artist, tid in recs:
        ai = a_idx.get(artist)
        if ai is None:
            ai = a_idx[artist] = len(artists)
            artists.append(artist)
        ti = t_idx.get((track, ai))
        if ti is None:
            ti = t_idx[(track, ai)] = len(tracks)
            tracks.append([track, ai, tid])
        elif tid and not tracks[ti][2]:
            tracks[ti][2] = tid
        ts.append(t)
        mss.append(ms)
        tr.append(ti)
        ar.append(ai)
    return {"ts": ts, "ms": mss, "tr": tr, "ar": ar, "tracks": tracks, "artists": artists}


def _pack(d):
    return {"ts": array("q", d["ts"]), "ms": array("q", d["ms"]), "tr": array("l", d["tr"]),
            "ar": array("l", d["ar"]), "tracks": d["tracks"], "artists": d["artists"]}


def _load(files, sig):
    try:
        try:
            with open(CACHE) as f:
                c = json.load(f)
            if c.get("sig") != sig:
                raise ValueError("stale")
        except (OSError, ValueError):
            c = _parse(files)
            c["sig"] = sig
            tmp = CACHE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(c, f, separators=(",", ":"))
            os.replace(tmp, CACHE)
        data = _pack(c)
        if not data["ts"]:
            raise ValueError("No songs found in the history files. Use the Extended streaming history export.")
        _state.update(status="ready", data=data, error=None)
    except Exception as e:  # noqa: BLE001
        _state.update(status="error", data=None, error=str(e)[:200])


def status():
    """None (no files), 'loading', 'ready' or 'error'. Starts a (re)load when the files change."""
    files = _files()
    if not files:
        _state.update(status=None, data=None, sig=None)
        return None
    sig = _signature(files)
    with _lock:
        if sig != _state["sig"] and _state["status"] != "loading":
            _state.update(status="loading", sig=sig)
            threading.Thread(target=_load, args=(files, sig), daemon=True).start()
    return _state["status"]


def error():
    return _state["error"]


def summary():
    d = _state["data"]
    if not d:
        return None
    return {"plays": sum(1 for m in d["ms"] if m >= MIN_PLAY_MS), "first": d["ts"][0], "last": d["ts"][-1]}


def first_ts():
    d = _state["data"]
    return d["ts"][0] if d else None


def last_ts():
    d = _state["data"]
    return d["ts"][-1] if d else None


def plays(start, end):
    """[(utc epoch, ms, track name, artist name, spotify track id)], start <= t < end (start None = from the start)."""
    d = _state["data"]
    if not d:
        return []
    ts = d["ts"]
    i = bisect.bisect_left(ts, int(start.timestamp())) if start else 0
    j = bisect.bisect_left(ts, int(end.timestamp()))
    tracks, artists, ms, tr = d["tracks"], d["artists"], d["ms"], d["tr"]
    out = []
    for k in range(i, j):
        name, ai, tid = tracks[tr[k]]
        out.append((ts[k], ms[k], name, artists[ai], tid))
    return out
