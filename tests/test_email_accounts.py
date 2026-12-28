"""Verification and password reset, through a real local SMTP server."""
import re
import sqlite3
import time

import pytest
from aiosmtpd.controller import Controller
from fastapi.testclient import TestClient

from app import admin, auth, config, db, main


class Inbox:
    def __init__(self):
        self.mail = []

    async def handle_DATA(self, server, session, envelope):
        self.mail.append((envelope.rcpt_tos[0], envelope.content.decode()))
        return "250 OK"

    def next(self, to):
        for _ in range(100):
            for m in self.mail:
                if m[0] == to:
                    self.mail.remove(m)
                    return m[1].replace("=\r\n", "").replace("=3D", "=")
            time.sleep(0.05)
        raise AssertionError(f"no mail for {to}")

    def token(self, to, kind):
        return re.search(rf"https://voice\.test/#/{kind}/([\w-]+)", self.next(to))[1]


@pytest.fixture
def inbox(app, monkeypatch):
    auth._attempts.clear()
    box = Inbox()
    c = Controller(box, hostname="127.0.0.1", port=8425, server_hostname="localhost", ready_timeout=30)
    c.start()
    for k, v in dict(EMAIL_ON=True, SMTP_HOST="127.0.0.1", SMTP_PORT=8425, SMTP_SECURITY="none", SMTP_FROM="fv@voice.test", PUBLIC_URL="https://voice.test").items():
        monkeypatch.setattr(config, k, v)
    yield box
    c.stop()
    auth._attempts.clear()


def post(c, path, **body):
    auth._attempts.pop("ip:testclient", None)
    return c.post("/api/auth/" + path, json=body)


def test_verify_then_reset(inbox):
    c, who = TestClient(main.app), "vera@example.com"
    assert post(c, "signup", email=who, password="first password").json() == {"check_email": True}
    assert c.get("/api/me").status_code == 401
    old = inbox.token(who, "verify")
    assert post(c, "login", email=who, password="first password").status_code == 403
    t = inbox.token(who, "verify")
    assert post(c, "reset", token=t, password="stolen password").status_code == 400  # a verify link can't reset
    assert post(c, "verify", token=t).status_code == 200
    assert post(c, "verify", token=t).status_code == 400
    assert post(c, "login", email=who, password="first password").status_code == 200
    assert post(c, "forgot", email=who).status_code == 200
    r = inbox.token(who, "reset")
    assert r not in str(db.all("SELECT * FROM email_tokens"))
    assert post(c, "reset", token=r, password="short").status_code == 400
    assert post(c, "reset", token=r, password="second password").status_code == 200
    assert c.get("/api/me").status_code == 401  # signed out everywhere
    assert post(c, "reset", token=r, password="third password").status_code == 400
    assert post(c, "verify", token=old).status_code == 400  # earlier links died with the old password
    assert post(c, "login", email=who, password="first password").status_code == 401
    assert post(c, "login", email=who, password="second password").status_code == 200


def test_answers_do_not_reveal_accounts(inbox, ana):
    db.run("UPDATE users SET verified=1 WHERE email='ana@example.com'")
    c = TestClient(main.app)
    known, new = (post(c, "signup", email=e, password="long enough") for e in ("ana@example.com", "newbie@example.com"))
    assert (known.status_code, known.json()) == (new.status_code, new.json())
    assert "already have" in inbox.next("ana@example.com")
    assert auth.check_password("correct horse", db.one("SELECT password FROM users WHERE email='ana@example.com'")["password"])
    assert post(c, "forgot", email="ana@example.com").json() == post(c, "forgot", email="nobody@example.com").json()
    inbox.next("ana@example.com")
    time.sleep(0.3)
    assert not [m for m in inbox.mail if m[0] == "nobody@example.com"]


def test_second_signup_cancels_the_first(inbox):
    c, who = TestClient(main.app), "race@example.com"
    post(c, "signup", email=who, password="someone elses")
    first = inbox.token(who, "verify")
    post(c, "signup", email=who, password="the real owner")
    second = inbox.token(who, "verify")
    assert post(c, "verify", token=first).status_code == 400
    assert post(c, "verify", token=second).status_code == 200
    assert post(c, "login", email=who, password="someone elses").status_code == 401


def test_expiry_and_mail_limit(inbox, ana):
    c = TestClient(main.app)
    for _ in range(8):
        assert post(c, "forgot", email="ana@example.com").status_code == 200
    t = inbox.token("ana@example.com", "reset")
    time.sleep(0.5)
    assert len(inbox.mail) == 3
    db.run("UPDATE email_tokens SET expires_at=1")
    assert post(c, "reset", token=t, password="long enough").status_code == 400


def test_owner_command_without_email(app, ben, monkeypatch):
    monkeypatch.setattr("getpass.getpass", lambda _: "owner chose this")
    assert post(app, "forgot", email="ben@example.com").status_code == 400
    c = TestClient(main.app)
    assert post(c, "signup", email="lost@example.com", password="forgotten one").status_code == 200
    assert admin.main(["reset-password", "Lost@example.com"]) is None
    assert c.get("/api/me").status_code == 401
    assert post(c, "login", email="lost@example.com", password="owner chose this").status_code == 200
    assert admin.main(["reset-password", "nobody@example.com"])


def test_old_databases_are_upgraded(tmp_path, monkeypatch):
    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE users(id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL, created_at REAL NOT NULL)")
    con.execute("INSERT INTO users VALUES('1','old@example.com','x',1)")
    con.commit()
    con.close()
    monkeypatch.setattr(config, "DB_PATH", p)
    db.init()
    db.init()
    assert db.one("SELECT verified FROM users")["verified"] == 1
