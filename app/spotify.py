"""Spotify playback for the Homebase touch screen (needs Spotify Premium for controls)."""
import base64
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DATA_DIR = os.getenv("REPORT_DIR", "/app/reports")
CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET", "")
REDIRECT_URI = os.getenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8095/spotify/callback")
TOKEN_FILE = os.path.join(DATA_DIR, "spotify.json")
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
          "user-library-read user-library-modify playlist-read-private user-read-recently-played")
API = "https://api.spotify.com/v1"

_lock = threading.Lock()
_tok = {"access": None, "exp": 0.0}
_pending_state = {"value": None}
_liked = {}
_playlists = {"t": 0.0, "items": []}


class SpotifyError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


def configured():
    return bool(CLIENT_ID and CLIENT_SECRET)


def _load():
    try:
        with open(TOKEN_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(d):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = TOKEN_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, TOKEN_FILE)


def connected():
    return configured() and bool(_load().get("refresh_token"))


def login_url():
    state = secrets.token_urlsafe(16)
    _pending_state["value"] = state
    return "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID, "response_type": "code", "redirect_uri": REDIRECT_URI,
        "scope": SCOPES, "state": state})


def _token_request(form):
    auth = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token",
                                 data=urllib.parse.urlencode(form).encode(),
                                 headers={"Authorization": f"Basic {auth}",
                                          "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


def handle_callback(query):
    q = urllib.parse.parse_qs(query)
    if q.get("error"):
        raise SpotifyError(400, q["error"][0])
    if not _pending_state["value"] or q.get("state", [""])[0] != _pending_state["value"]:
        raise SpotifyError(400, "Sign-in expired. Open /spotify/login again.")
    tok = _token_request({"grant_type": "authorization_code", "code": q["code"][0],
                          "redirect_uri": REDIRECT_URI})
    _save({"refresh_token": tok["refresh_token"]})
    with _lock:
        _tok.update(access=tok["access_token"], exp=time.time() + tok.get("expires_in", 3600) - 60)
    _pending_state["value"] = None


def _access():
    with _lock:
        if _tok["access"] and time.time() < _tok["exp"]:
            return _tok["access"]
        rt = _load().get("refresh_token")
        if not rt:
            raise SpotifyError(401, "Spotify isn't connected yet")
        tok = _token_request({"grant_type": "refresh_token", "refresh_token": rt})
        if tok.get("refresh_token"):
            _save({"refresh_token": tok["refresh_token"]})
        _tok.update(access=tok["access_token"], exp=time.time() + tok.get("expires_in", 3600) - 60)
        return _tok["access"]


def api(method, path, body=None, params=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else (b"" if method in ("PUT", "POST") else None)
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"Bearer {_access()}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode())["error"]["message"]
        except Exception:  # noqa: BLE001
            msg = str(e)
        raise SpotifyError(e.code, msg) from None


def _is_liked(track_id):
    hit = _liked.get(track_id)
    if hit is not None:
        return hit
    try:
        res = api("GET", "/me/tracks/contains", params={"ids": track_id})
        _liked[track_id] = bool(res and res[0])
    except SpotifyError:
        _liked[track_id] = False
    return _liked[track_id]


def state():
    if not connected():
        return {"connected": False, "configured": configured()}
    p = api("GET", "/me/player", params={"additional_types": "episode"})
    if not p or not p.get("item"):
        return {"connected": True, "active": False}
    it = p["item"]
    if it.get("type") == "episode":
        artist = it.get("show", {}).get("name", "")
        images = it.get("images") or it.get("show", {}).get("images", [])
        album = ""
    else:
        artist = ", ".join(a["name"] for a in it.get("artists", []))
        images = it.get("album", {}).get("images", [])
        album = it.get("album", {}).get("name", "")
    art = images[1]["url"] if len(images) > 1 else (images[0]["url"] if images else None)
    dev = p.get("device") or {}
    return {
        "connected": True, "active": True, "playing": p.get("is_playing", False),
        "id": it.get("id"), "title": it.get("name", ""), "artist": artist, "album": album, "art": art,
        "progress_ms": p.get("progress_ms") or 0, "duration_ms": it.get("duration_ms") or 0,
        "shuffle": p.get("shuffle_state", False),
        "liked": _is_liked(it["id"]) if it.get("type") == "track" and it.get("id") else False,
        "device": {"id": dev.get("id"), "name": dev.get("name", ""), "type": dev.get("type", ""),
                   "volume": dev.get("volume_percent")},
    }


def devices():
    res = api("GET", "/me/player/devices") or {}
    return [{"id": d["id"], "name": d["name"], "type": d["type"], "active": d["is_active"]}
            for d in res.get("devices", [])]


def playlists():
    if time.time() - _playlists["t"] < 600 and _playlists["items"]:
        return _playlists["items"]
    res = api("GET", "/me/playlists", params={"limit": 6}) or {}
    items = []
    for p in res.get("items", []):
        if not p:
            continue
        imgs = p.get("images") or []
        items.append({"name": p["name"], "uri": p["uri"],
                      "image": imgs[-1]["url"] if imgs else None,
                      "sub": f"Playlist · {p.get('tracks', {}).get('total', 0)} songs"})
    _playlists.update(t=time.time(), items=items)
    return items


def _play(body=None):
    try:
        api("PUT", "/me/player/play", body=body or {})
    except SpotifyError as e:
        if e.status != 404:
            raise
        devs = devices()
        if not devs:
            raise SpotifyError(404, "Open Spotify on your phone or speaker first") from None
        api("PUT", "/me/player/play", body=body or {}, params={"device_id": devs[0]["id"]})


def control(action, data=None):
    data = data or {}
    if action == "play":
        _play()
    elif action == "pause":
        api("PUT", "/me/player/pause")
    elif action == "toggle":
        s = state()
        if s.get("playing"):
            api("PUT", "/me/player/pause")
        else:
            _play()
    elif action == "next":
        api("POST", "/me/player/next")
    elif action == "previous":
        api("POST", "/me/player/previous")
    elif action == "volume":
        api("PUT", "/me/player/volume", params={"volume_percent": max(0, min(100, int(data["volume"])))})
    elif action == "shuffle":
        api("PUT", "/me/player/shuffle", params={"state": "true" if data.get("on") else "false"})
    elif action == "like":
        tid = data["id"]
        if data.get("on", True):
            api("PUT", "/me/tracks", params={"ids": tid})
        else:
            api("DELETE", "/me/tracks", params={"ids": tid})
        _liked[tid] = bool(data.get("on", True))
    elif action == "playlist":
        _play({"context_uri": data["uri"]})
    elif action == "transfer":
        api("PUT", "/me/player", body={"device_ids": [data["device_id"]], "play": True})
    else:
        raise SpotifyError(400, f"unknown action {action}")
    time.sleep(0.35)  # let Spotify catch up before reading the new state
    return state()
