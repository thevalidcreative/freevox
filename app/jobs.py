"""Background work. Every feature is a job that writes one row in `generations`, which is also the user's history."""
import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from fastapi import HTTPException

from . import audio, config, db

log = logging.getLogger("freevox")
# Short speech requests get their own workers so they never queue behind an hour-long file.
_pools = {"quick": ThreadPoolExecutor(4, "quick"), "long": ThreadPoolExecutor(2, "long")}
_cancelled: set[str] = set()
_futures: dict[str, Future] = {}
_submit_lock = threading.Lock()


class Cancelled(Exception):
    pass


class Context:
    """Handed to the job function to report progress and notice cancellation."""

    def __init__(self, gen_id: str):
        self.id, self._last = gen_id, 0.0

    def progress(self, p: float, step: str | None = None) -> None:
        if self.id in _cancelled:
            raise Cancelled
        now = time.time()
        if step is not None:
            db.update("generations", self.id, progress=round(p, 3), step=step)
        elif now - self._last > 0.3:
            db.update("generations", self.id, progress=round(p, 3))
        else:
            return
        self._last = now

    def part(self, lo: float, hi: float):
        """A progress function covering only part of the bar."""
        return lambda p: self.progress(lo + (hi - lo) * p)

    def file(self, ext: str):
        name = f"{self.id}.{ext}"
        return name, config.FILES / name


def submit(user_id: str, kind: str, title: str, fn, *, pool: str = "long", params: dict | None = None, source: str | None = None,
           file: str | None = None) -> str:
    """fn(ctx) returns a dict of columns to save, such as file, duration or result."""
    gid = db.new_id()
    with _submit_lock:
        active = db.one("SELECT COUNT(*) n FROM generations WHERE user_id=? AND status IN ('queued','running')", user_id)["n"]
        if active >= config.MAX_ACTIVE_JOBS:
            raise HTTPException(429, f"You already have {active} jobs running. Wait for one to finish.")
        db.insert("generations", id=gid, user_id=user_id, kind=kind, title=" ".join(title.split())[:200] or "Untitled", status="queued",
                  params=params or {}, source=source, file=f"{gid}.{file}" if file else None, created_at=time.time())

    def work():
        ctx = Context(gid)
        try:
            ctx.progress(0, "Starting")
            db.update("generations", gid, status="running")
            done = fn(ctx) or {}
            ctx.progress(1, "")
            db.update("generations", gid, status="done", progress=1, step="", **done)
        except Cancelled:
            _fail(gid, "cancelled", None)
        except audio.AudioError as e:
            _fail(gid, "error", str(e))
        except Exception:
            log.exception("job %s (%s) failed", gid, kind)
            _fail(gid, "error", "Something went wrong while processing this. The server log has the details.")
        finally:
            _cancelled.discard(gid)
            _futures.pop(gid, None)
    fut: Future = Future()
    _futures[gid] = fut

    def run():
        try:
            work()
        finally:
            fut.set_result(None)
    _pools[pool].submit(run)
    return gid


def _fail(gid: str, status: str, error: str | None) -> None:
    db.update("generations", gid, status=status, error=error, step="", file=None)
    for f in config.FILES.glob(gid + ".*"):
        f.unlink(missing_ok=True)


def wait(gid: str) -> Future | None:
    return _futures.get(gid)


def cancel(gid: str) -> None:
    if gid in _futures:
        _cancelled.add(gid)


def get(user_id: str, gid: str) -> dict:
    g = db.one("SELECT * FROM generations WHERE id=? AND user_id=?", gid, user_id)
    if not g:
        raise HTTPException(404, "That item doesn't exist.")
    return g


def delete(user_id: str, gid: str) -> None:
    g = get(user_id, gid)
    if g["status"] in ("queued", "running"):
        raise HTTPException(409, "This is still running. Cancel it first.")
    db.run("DELETE FROM generations WHERE id=?", gid)
    for f in config.FILES.glob(gid + ".*"):
        f.unlink(missing_ok=True)
    if g["source"]:
        # A dub render shares its source with the draft it came from.
        if not db.one("SELECT id FROM generations WHERE source=?", g["source"]):
            (config.UPLOADS / g["source"]).unlink(missing_ok=True)
