"""All settings come from environment variables, with defaults that suit a home machine."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")  # real environment variables win over the file


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


DATA = Path(os.environ.get("FREEVOX_DATA", ROOT / "data")).resolve()
MODELS = Path(os.environ.get("FREEVOX_MODELS", ROOT / "models")).resolve()
FILES = DATA / "files"        # generated audio, one file per generation
UPLOADS = DATA / "uploads"    # source files for jobs and voice clone samples
PREVIEWS = DATA / "previews"  # cached voice samples, shared by everyone
DB_PATH = DATA / "freevox.db"

CPU = os.cpu_count() or 2
THREADS = _int("FREEVOX_THREADS", max(1, min(CPU, 8)))      # threads per inference call
PARALLEL = _int("FREEVOX_PARALLEL", 1)                      # inference calls at the same time
MAX_CHARS = _int("FREEVOX_MAX_CHARS", 20_000)               # per request; protects the machine, not a paywall
MAX_UPLOAD_MB = _int("FREEVOX_MAX_UPLOAD_MB", 200)
MAX_AUDIO_MINUTES = _int("FREEVOX_MAX_AUDIO_MINUTES", 60)
MAX_ACTIVE_JOBS = _int("FREEVOX_MAX_ACTIVE_JOBS", 5)        # per user
ALLOW_SIGNUP = _bool("FREEVOX_ALLOW_SIGNUP", True)
SECURE_COOKIES = _bool("FREEVOX_SECURE_COOKIES", False)     # turn on when served over HTTPS

# Account email. Leave FREEVOX_SMTP_HOST empty for a private server: no email is sent and none is verified.
SMTP_HOST = os.environ.get("FREEVOX_SMTP_HOST", "").strip()
SMTP_PORT = _int("FREEVOX_SMTP_PORT", 587)
SMTP_SECURITY = os.environ.get("FREEVOX_SMTP_SECURITY", "starttls").strip().lower()  # starttls, ssl or none
SMTP_USER = os.environ.get("FREEVOX_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("FREEVOX_SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("FREEVOX_SMTP_FROM", "") or SMTP_USER
PUBLIC_URL = os.environ.get("FREEVOX_PUBLIC_URL", "").strip().rstrip("/")  # links never trust the request's Host header
EMAIL_ON = bool(SMTP_HOST)
if EMAIL_ON:
    if not SMTP_FROM or not PUBLIC_URL.startswith(("http://", "https://")):
        raise SystemExit("Email needs FREEVOX_SMTP_FROM and FREEVOX_PUBLIC_URL (such as https://voice.example.com) as well as FREEVOX_SMTP_HOST.")
    if SMTP_SECURITY not in ("starttls", "ssl", "none"):
        raise SystemExit("FREEVOX_SMTP_SECURITY must be starttls, ssl or none.")

for _d in (FILES, UPLOADS, PREVIEWS):
    _d.mkdir(parents=True, exist_ok=True)
