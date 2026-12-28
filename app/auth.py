"""Accounts, browser sessions and API keys. Only hashes of secrets are stored."""
import hashlib
import hmac
import re
import secrets
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, Response

from . import config, db

COOKIE = "freevox_session"
SESSION_DAYS = 30
_attempts: dict[str, deque] = defaultdict(deque)


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _scrypt(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt)}"


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), digest)


_DUMMY = hash_password("not a real password")


def _throttle(request: Request) -> None:
    """At most 10 sign-in or sign-up attempts per address each minute."""
    q, now = _attempts[request.client.host if request.client else "?"], time.time()
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= 10:
        raise HTTPException(429, "Too many attempts. Wait a minute and try again.")
    q.append(now)


def _start_session(user_id: str, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    db.insert("sessions", token_hash=_sha(token), user_id=user_id, expires_at=time.time() + SESSION_DAYS * 86400)
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=config.SECURE_COOKIES)


def signup(email: str, password: str, request: Request, response: Response) -> dict:
    _throttle(request)
    if not config.ALLOW_SIGNUP:
        raise HTTPException(403, "Sign-ups are turned off on this server.")
    email = email.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "Enter a valid email address.")
    if not 8 <= len(password) <= 200:
        raise HTTPException(400, "Use a password of at least 8 characters.")
    if db.one("SELECT id FROM users WHERE email=?", email):
        raise HTTPException(409, "An account with that email already exists. Sign in instead.")
    uid = db.new_id()
    db.insert("users", id=uid, email=email, password=hash_password(password), created_at=time.time())
    _start_session(uid, response)
    return {"id": uid, "email": email}


def login(email: str, password: str, request: Request, response: Response) -> dict:
    _throttle(request)
    u = db.one("SELECT * FROM users WHERE email=?", email.strip().lower())
    ok = check_password(password, u["password"] if u else _DUMMY)  # same work whether or not the account exists
    if not (u and ok):
        raise HTTPException(401, "That email and password don't match.")
    _start_session(u["id"], response)
    return {"id": u["id"], "email": u["email"]}


def logout(request: Request, response: Response) -> None:
    if t := request.cookies.get(COOKIE):
        db.run("DELETE FROM sessions WHERE token_hash=?", _sha(t))
    response.delete_cookie(COOKIE)


def create_key(user_id: str, name: str) -> dict:
    key = "fv_" + secrets.token_urlsafe(30)
    kid = db.new_id()
    db.insert("api_keys", id=kid, user_id=user_id, name=name.strip()[:60] or "API key", key_hash=_sha(key),
              hint=key[:6] + "…" + key[-4:], created_at=time.time())
    return {"id": kid, "key": key}


def session_user(request: Request) -> dict:
    """The signed-in browser user. Account management accepts only this, never an API key."""
    if t := request.cookies.get(COOKIE):
        u = db.one("SELECT u.id, u.email FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?",
                   _sha(t), time.time())
        if u:
            return u
    raise HTTPException(401, "Please sign in.")


def any_user(request: Request) -> dict:
    """A browser session, or an API key in `xi-api-key` / `Authorization: Bearer`."""
    key = request.headers.get("xi-api-key")
    if not key and (a := request.headers.get("authorization", "")).lower().startswith("bearer "):
        key = a[7:].strip()
    if key:
        u = db.one("SELECT u.id, u.email, k.id AS key_id FROM api_keys k JOIN users u ON u.id=k.user_id WHERE k.key_hash=?", _sha(key))
        if not u:
            raise HTTPException(401, "Invalid API key.")
        db.run("UPDATE api_keys SET last_used=? WHERE id=?", time.time(), u.pop("key_id"))
        return u
    return session_user(request)
