"""Shared rules for running models: load each once, on first use, and limit how many run at a time."""
import threading
from functools import wraps

from .. import config

# Held for one short inference call, never for a whole job, so that several users' jobs take turns.
slot = threading.BoundedSemaphore(config.PARALLEL)
_load_lock = threading.RLock()


def once(fn):
    """Build a model the first time it is needed and keep it."""
    cache: dict = {}

    @wraps(fn)
    def get(*args):
        if args not in cache:
            with _load_lock:
                if args not in cache:
                    cache[args] = fn(*args)
        return cache[args]
    return get


def path(rel: str) -> str:
    p = config.MODELS / rel
    if not p.exists():
        raise RuntimeError(f"Model file missing: {rel}. Run: python -m app.models")
    return str(p)
