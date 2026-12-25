"""CVs being written in the background, one AI writing call at a time.

The state lives in this process (like the background search run): after a restart, approved jobs
without a CV simply offer "Create CV" again."""
import queue
import threading

from .. import db, home_logic
from . import common

STATES: dict[int, dict] = {}          # job id -> {"state": "queued"|"writing"|"ready"|"failed", "reason"}
_WAITING: "queue.Queue[tuple[int, str]]" = queue.Queue()
_worker: threading.Thread | None = None


def add(job_id: int, lang: str) -> None:
    global _worker
    if STATES.get(job_id, {}).get("state") in ("queued", "writing"):
        return
    STATES[job_id] = {"state": "queued"}
    _WAITING.put((job_id, lang))
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_work, daemon=True)
        _worker.start()


def busy() -> bool:
    return any(s["state"] in ("queued", "writing") for s in list(STATES.values()))


def write(job_id: int, lang: str) -> dict:
    """Write one CV (no time limit) and return the finished state."""
    try:
        out = common.run_module("jobpilot.pipeline.tailor", ["--job-id", str(job_id), "--lang", lang],
                                timeout=None)
        job = db.get_job(job_id)
        if job and job["cv_path"] and "\nERROR:" not in "\n" + out:
            return {"state": "ready"}
        return {"state": "failed", "reason": home_logic.cv_failure(out)}
    except Exception as exc:                       # the worker must survive anything
        return {"state": "failed", "reason": str(exc)[:200]}


def _work() -> None:
    while True:
        job_id, lang = _WAITING.get()
        STATES[job_id] = {"state": "writing"}
        STATES[job_id] = write(job_id, lang)
