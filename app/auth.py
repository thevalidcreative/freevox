"""Accounts, browser sessions and API keys. Only hashes of secrets are stored."""
import hashlib
import hmac
import re
import secrets
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, Response

from . import config, db, mail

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


def _allow(key: str, limit: int, seconds: int) -> bool:
    q, now = _attempts[key], time.time()
    while q and q[0] < now - seconds:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def _throttle(request: Request) -> None:
    """At most 10 account requests per address each minute."""
    if not _allow("ip:" + (request.client.host if request.client else "?"), 10, 60):
        raise HTTPException(429, "Too many attempts. Wait a minute and try again.")


def _may_email(email: str) -> bool:
    """At most 4 emails an hour to one address, so the forms can't be used to flood an inbox."""
    return _allow("mail:" + email, 4, 3600)


def _start_session(user_id: str, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    db.insert("sessions", token_hash=_sha(token), user_id=user_id, expires_at=time.time() + SESSION_DAYS * 86400)
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=config.SECURE_COOKIES)


def password_problem(password: str) -> str | None:
    return None if 8 <= len(password) <= 200 else "Use a password of at least 8 characters."


def set_password(user_id: str, password: str) -> None:
    """Also signs the account out everywhere and cancels any emailed links."""
    db.update("users", user_id, password=hash_password(password))
    db.run("DELETE FROM sessions WHERE user_id=?", user_id)
    db.run("DELETE FROM email_tokens WHERE user_id=?", user_id)


def _new_token(user_id: str, kind: str, hours: int) -> str:
    token = secrets.token_urlsafe(32)
    db.insert("email_tokens", token_hash=_sha(token), user_id=user_id, kind=kind, expires_at=time.time() + hours * 3600)
    return token


def _use_token(token: str, kind: str) -> str:
    """Deletes the token as it reads it, so a link works once."""
    t = db.one("DELETE FROM email_tokens WHERE token_hash=? AND kind=? AND expires_at>? RETURNING user_id", _sha(token), kind, time.time())
    if not t:
        raise HTTPException(400, "This link has expired or was already used. Ask for a new one.")
    return t["user_id"]


def signup(email: str, password: str, request: Request, response: Response) -> dict:
    _throttle(request)
    if not config.ALLOW_SIGNUP:
        raise HTTPException(403, "Sign-ups are turned off on this server.")
    email = email.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "Enter a valid email address.")
    if problem := password_problem(password):
        raise HTTPException(400, problem)
    old = db.one("SELECT id, verified FROM users WHERE email=?", email)
    if not config.EMAIL_ON:
        if old:
            raise HTTPException(409, "An account with that email already exists. Sign in instead.")
        uid = db.new_id()
        db.insert("users", id=uid, email=email, password=hash_password(password), created_at=time.time())
        _start_session(uid, response)
        return {"id": uid, "email": email}
    # The answer is the same whether or not the address has an account.
    if old and old["verified"]:
        hash_password(password)
        if _may_email(email):
            mail.already_registered(email)
    elif _may_email(email):
        if old:  # never confirmed: the newest sign-up wins and older links stop working
            uid = old["id"]
            set_password(uid, password)
        else:
            uid = db.new_id()
            db.insert("users", id=uid, email=email, password=hash_password(password), created_at=time.time())
        mail.verify(email, _new_token(uid, "verify", 24))
    return {"check_email": True}


def login(email: str, password: str, request: Request, response: Response) -> dict:
    _throttle(request)
    email = email.strip().lower()
    u = db.one("SELECT * FROM users WHERE email=?", email)
    ok = check_password(password, u["password"] if u else _DUMMY)  # same work whether or not the account exists
    if not (u and ok):
        raise HTTPException(401, "That email and password don't match.")
    if config.EMAIL_ON and not u["verified"]:
        if _may_email(email):
            mail.verify(email, _new_token(u["id"], "verify", 24))
        raise HTTPException(403, "Confirm your email first. Check your inbox and spam folder for our link.")
    _start_session(u["id"], response)
    return {"id": u["id"], "email": u["email"]}


def verify_email(token: str, request: Request) -> None:
    _throttle(request)
    db.update("users", _use_token(token, "verify"), verified=1)


def forgot_password(email: str, request: Request) -> None:
    """Always succeeds, so it can't be used to find out who has an account."""
    _throttle(request)
    if not config.EMAIL_ON:
        raise HTTPException(400, "This server doesn't send email. Ask its owner to reset your password.")
    email = email.strip().lower()
    u = db.one("SELECT id FROM users WHERE email=?", email)
    if u and _may_email(email):
        mail.reset(email, _new_token(u["id"], "reset", 1))


def reset_password(token: str, password: str, request: Request) -> None:
    _throttle(request)
    if problem := password_problem(password):  # checked first, so a typo doesn't use up the link
        raise HTTPException(400, problem)
    uid = _use_token(token, "reset")
    set_password(uid, password)
    db.update("users", uid, verified=1)  # opening the link proved they own the address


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
