"""Signs up and resets a password through a real mail server on the internet (ethereal.email, a free test service that never delivers anything)."""
import email
import imaplib
import os
import re
import tempfile
import time

import httpx

box = httpx.post("https://api.nodemailer.com/user", json={"requestor": "freevox-tests", "version": "1"}, timeout=30).json()
assert box["status"] == "success", box.get("error")
os.environ |= {"FREEVOX_DATA": tempfile.mkdtemp(), "FREEVOX_SMTP_HOST": box["smtp"]["host"], "FREEVOX_SMTP_PORT": str(box["smtp"]["port"]), "FREEVOX_SMTP_SECURITY": "starttls",
               "FREEVOX_SMTP_USER": box["user"], "FREEVOX_SMTP_PASSWORD": box["pass"], "FREEVOX_SMTP_FROM": box["user"], "FREEVOX_PUBLIC_URL": "https://voice.test"}

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402


def token(kind: str) -> str:
    for _ in range(30):
        with imaplib.IMAP4_SSL(box["imap"]["host"], box["imap"]["port"]) as m:
            m.login(box["user"], box["pass"])
            m.select()
            for n in reversed(m.search(None, "ALL")[1][0].split()):
                body = email.message_from_bytes(m.fetch(n, "(RFC822)")[1][0][1]).get_payload(decode=True).decode()
                if hit := re.search(rf"voice\.test/#/{kind}/([\w-]+)", body):
                    return hit[1]
        time.sleep(2)
    raise AssertionError(f"no {kind} email arrived")


with TestClient(main.app) as c:
    who = {"email": box["user"], "password": "correct horse"}
    assert c.post("/api/auth/signup", json=who).status_code == 200
    assert c.post("/api/auth/login", json=who).status_code >= 400, "signed in before confirming"
    assert c.post("/api/auth/verify", json={"token": token("verify")}).status_code == 200
    assert c.post("/api/auth/forgot", json={"email": who["email"]}).status_code == 200
    assert c.post("/api/auth/reset", json={"token": token("reset"), "password": "battery staple"}).status_code == 200
    assert c.post("/api/auth/login", json=who | {"password": "battery staple"}).status_code == 200
    print("ok  confirmation and reset emails arrived and worked")
