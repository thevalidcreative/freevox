"""Sends account emails through any SMTP server. Off unless FREEVOX_SMTP_HOST is set."""
import logging
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage

from . import config

log = logging.getLogger("freevox")
_pool = ThreadPoolExecutor(2, "mail")


def _send(to: str, subject: str, body: str) -> None:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = config.SMTP_FROM, to, subject
    m.set_content(body)
    try:
        if config.SMTP_SECURITY == "ssl":
            s = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, local_hostname="localhost", timeout=20, context=ssl.create_default_context())
        else:
            s = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, local_hostname="localhost", timeout=20)
        with s:
            if config.SMTP_SECURITY == "starttls":
                s.starttls(context=ssl.create_default_context())
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(m)
    except Exception:
        log.exception("could not send an account email")


def send(to: str, subject: str, body: str) -> None:
    """Sent in the background, so response times don't reveal whether an account exists."""
    _pool.submit(_send, to, subject, body)


def _link(kind: str, token: str) -> str:
    # After the #, so the token never reaches server or proxy logs.
    return f"{config.PUBLIC_URL}/#/{kind}/{token}"


def verify(to: str, token: str) -> None:
    send(to, "Confirm your email for Freevox", f"Open this link to confirm your email address:\n\n{_link('verify', token)}\n\n"
         "It works for 24 hours. If you didn't create a Freevox account, ignore this email and don't open the link.\n")


def reset(to: str, token: str) -> None:
    send(to, "Reset your Freevox password", f"Open this link to choose a new password:\n\n{_link('reset', token)}\n\n"
         "It works once, for one hour. If you didn't ask for this, ignore this email. Your password hasn't changed.\n")


def already_registered(to: str) -> None:
    send(to, "You already have a Freevox account", f"Someone tried to create a Freevox account with this email, but you already have one.\n\n"
         f"Sign in, or choose \"Forgot your password?\", at {config.PUBLIC_URL}\n\nIf this wasn't you, you don't need to do anything.\n")
