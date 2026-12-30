"""Web Push straight from Homebase to the phone web app (no ntfy needed).

Uses standard VAPID + aes128gcm (RFC 8291 / 8292), so it works with Safari on
iPhone (16.4+, app added to the Home Screen), Chrome and Firefox. Needs the
`cryptography` package and the phone page opened over HTTPS (tailscale serve).
"""
import base64
import hashlib
import hmac
import json
import os
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

core = None  # set by homebase.wire_modules()
_lock = threading.Lock()

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    HAVE_CRYPTO = True
except ImportError:  # pragma: no cover - reported in the settings screen
    HAVE_CRYPTO = False


def _b64e(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64d(s):
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _path(name):
    return os.path.join(core.REPORT_DIR, name)


# ---------------------------------------------------------------- keys
def _keys():
    p = _path("vapid.json")
    with _lock:
        if os.path.exists(p):
            with open(p) as f:
                d = json.load(f)
            priv = serialization.load_pem_private_key(d["private"].encode(), None)
        else:
            priv = ec.generate_private_key(ec.SECP256R1())
            pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()).decode()
            os.makedirs(core.REPORT_DIR, exist_ok=True)
            with open(p, "w") as f:
                json.dump({"private": pem}, f)
            os.chmod(p, 0o600)
    pub = priv.public_key().public_bytes(serialization.Encoding.X962,
                                         serialization.PublicFormat.UncompressedPoint)
    return priv, pub


def public_key():
    if not HAVE_CRYPTO:
        return None
    return _b64e(_keys()[1])


# ---------------------------------------------------------------- subscriptions
def _load():
    try:
        with open(_path("push_subs.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save(subs):
    tmp = _path("push_subs.json.tmp")
    with open(tmp, "w") as f:
        json.dump(subs, f, indent=1)
    os.replace(tmp, _path("push_subs.json"))


def subscribe(sub, device=""):
    if not (isinstance(sub, dict) and sub.get("endpoint") and (sub.get("keys") or {}).get("p256dh")):
        raise ValueError("That isn't a push subscription")
    with _lock:
        subs = [s for s in _load() if s["endpoint"] != sub["endpoint"]]
        subs.append({"endpoint": sub["endpoint"], "keys": sub["keys"], "device": device[:60],
                     "added": int(time.time())})
        _save(subs)
    return {"ok": True, "devices": len(subs)}


def unsubscribe(endpoint):
    with _lock:
        subs = [s for s in _load() if s["endpoint"] != endpoint]
        _save(subs)
    return {"ok": True, "devices": len(subs)}


def status():
    return {"available": HAVE_CRYPTO, "devices": len(_load()),
            "key": public_key() if HAVE_CRYPTO else None}


# ---------------------------------------------------------------- crypto
def _hkdf(salt, ikm, info, length):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]


def encrypt(payload, p256dh, auth, _salt=None, _eph=None):
    """aes128gcm body for one subscription (RFC 8291)."""
    ua_pub = _b64d(p256dh)
    auth_secret = _b64d(auth)
    eph = _eph or ec.generate_private_key(ec.SECP256R1())
    as_pub = eph.public_key().public_bytes(serialization.Encoding.X962,
                                           serialization.PublicFormat.UncompressedPoint)
    peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub)
    secret = eph.exchange(ec.ECDH(), peer)
    ikm = _hkdf(auth_secret, secret, b"WebPush: info\x00" + ua_pub + as_pub, 32)
    salt = _salt or os.urandom(16)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    ct = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack("!IB", 4096, len(as_pub)) + as_pub + ct


def _vapid_header(endpoint):
    priv, pub = _keys()
    u = urllib.parse.urlparse(endpoint)
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600,
              "sub": os.getenv("VAPID_SUBJECT", "mailto:homebase@example.com")}
    head = _b64e(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    body = _b64e(json.dumps(claims, separators=(",", ":")).encode())
    r, s = decode_dss_signature(priv.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    sig = _b64e(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={head}.{body}.{sig}, k={_b64e(pub)}"


def _send_one(sub, data, urgency="normal"):
    body = encrypt(data, sub["keys"]["p256dh"], sub["keys"]["auth"])
    req = urllib.request.Request(sub["endpoint"], data=body, method="POST", headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
        "TTL": "43200", "Urgency": urgency, "Authorization": _vapid_header(sub["endpoint"])})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def send(title, message, url="/m", actions=None, tag=None, priority=3):
    """Push to every subscribed device. Returns how many got it."""
    if not HAVE_CRYPTO:
        return 0
    subs = _load()
    if not subs:
        return 0
    data = json.dumps({"title": title, "body": message, "url": url or "/m", "tag": tag,
                       "actions": actions or []}).encode()
    urgency = "high" if priority >= 4 else "normal" if priority >= 3 else "low"
    ok, gone = 0, []
    for s in subs:
        try:
            code = _send_one(s, data, urgency)
        except Exception as e:  # noqa: BLE001
            core.log(f"push to {s.get('device') or 'device'} failed: {e}")
            continue
        if code in (404, 410):
            gone.append(s["endpoint"])  # the phone dropped this subscription
        elif 200 <= code < 300:
            ok += 1
        else:
            core.log(f"push to {s.get('device') or 'device'}: HTTP {code}")
    if gone:
        with _lock:
            _save([s for s in _load() if s["endpoint"] not in gone])
    return ok


def actions_from_ntfy(actions):
    """ntfy http buttons -> service-worker actions that POST back to Homebase."""
    out = []
    for a in actions or []:
        if a.get("action") != "http" or not a.get("url"):
            continue
        u = urllib.parse.urlparse(a["url"])
        out.append({"action": f"a{len(out)}", "title": a.get("label", "Do it")[:24],
                    "path": u.path + (f"?{u.query}" if u.query else ""),
                    "body": a.get("body") or ""})
    return out[:2]
