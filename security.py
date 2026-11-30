"""Passwords, signed session tokens, reset tokens, rate limiting and password rules."""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time

# Same format the old Node app used ("salt:hash", scrypt N=16384 r=8 p=1), so existing logins keep working.
_N, _R, _P = 16384, 8, 1


def _scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt.encode(), n=_N, r=_R, p=_P, dklen=64, maxmem=64 * 1024 * 1024).hex()


def hash_password(password):
    salt = secrets.token_hex(16)
    return f"{salt}:{_scrypt(password, salt)}"


DUMMY_HASH = hash_password("dummy-password-for-timing")


def verify_password(password, stored):
    """Always does one scrypt computation so response time does not reveal whether an account exists."""
    stored = stored or DUMMY_HASH
    salt, _, good = stored.partition(":")
    test = _scrypt(password, salt)
    ok = hmac.compare_digest(test, good)
    return ok and stored is not DUMMY_HASH


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign(secret, data, ttl_seconds):
    payload = dict(data, exp=int(time.time()) + ttl_seconds)
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    mac = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{mac}"


def unsign(secret, token):
    try:
        body, mac = token.split(".")
        good = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mac, good):
            return None
        data = json.loads(_unb64(body))
        return data if data.get("exp", 0) > time.time() else None
    except Exception:
        return None


def new_reset_token():
    raw = secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def sha256(s):
    return hashlib.sha256(s.encode()).hexdigest()


COMMON = {"password", "password1", "password123", "123456789", "1234567890", "qwertyuiop", "iloveyou123", "changeme123", "letmein1234"}


def password_error(pw, email="", name=""):
    if len(pw) < 10:
        return "Use at least 10 characters."
    if len(pw) > 200:
        return "Use 200 characters or fewer."
    if not (re.search(r"[A-Za-z]", pw) and re.search(r"\d", pw)):
        return "Include at least one letter and one number."
    low = pw.lower()
    if low in COMMON or (email and low == email.lower()) or (email and email.split("@")[0].lower() in low and len(email.split("@")[0]) > 3):
        return "That password is too easy to guess."
    return None


_hits = {}


def rate_limit(key, max_hits, window_s):
    """In-memory sliding window. Returns (allowed, retry_after_seconds)."""
    now = time.time()
    recent = [t for t in _hits.get(key, []) if now - t < window_s]
    if len(recent) >= max_hits:
        _hits[key] = recent
        return False, int(window_s - (now - recent[0])) + 1
    recent.append(now)
    _hits[key] = recent
    if len(_hits) > 5000:
        for k in [k for k, v in _hits.items() if not any(now - t < window_s for t in v)]:
            _hits.pop(k, None)
    return True, 0
