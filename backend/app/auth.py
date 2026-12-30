"""Layer 2: passcode hashing and signed HTTP-only session cookies."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

COOKIE_NAME = "alumnx_session"
ADMIN_COOKIE_NAME = "alumnx_admin"
SESSION_TTL = 7 * 24 * 3600


def get_session_secret() -> str:
    return os.getenv("SESSION_SECRET") or "dev-insecure-session-secret-change-me"


def hash_passcode(passcode: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(passcode.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"{salt.hex()}:{dk.hex()}"


def verify_passcode(passcode: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
    except ValueError:
        return False
    actual = hashlib.scrypt(passcode.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return hmac.compare_digest(actual, expected)


def sign_session(user_id: str, secret: str) -> str:
    exp = int(time.time()) + SESSION_TTL
    payload = base64.urlsafe_b64encode(f"{user_id}:{exp}".encode("utf-8")).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session(token: str | None, secret: str) -> str | None:
    if not token or "." not in token:
        return None
    payload, sig = token.rsplit(".", 1)
    expected = hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        raw = base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8")
        user_id, exp_str = raw.rsplit(":", 1)
        if int(exp_str) < int(time.time()):
            return None
        return user_id
    except Exception:
        return None
