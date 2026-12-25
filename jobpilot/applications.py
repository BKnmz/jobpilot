"""applications.py - what "My applications" shows and saves: plain status words, the table of jobs
applied for, edits to it, and the history. No Streamlit here."""
from datetime import date

from . import db
from .i18n import later, t

STATUS_LABELS = {"listed": later("Not read"), "new": later("Not scored"), "scored": later("Scored"),
                 "approved": later("Ready to send"), "rejected": later("Not for me"), "applied": later("Applied"),
                 "interview": later("Interview"), "offer": later("Offer"), "declined": later("Declined"),
                 "withdrawn": later("Withdrawn")}


def status_label(status: str) -> str:
    return t(STATUS_LABELS.get(status, status))


def web_link(url: str | None) -> str | None:
    """The link when it is a web address (a pasted job has none)."""
    return url if (url or "").lower().startswith(("http://", "https://")) else None


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def applied_on(events: list[dict]) -> date | None:
    """The day of the first "applied" event; None when unknown."""
    return next((_day(e["at"]) for e in events if e["status"] == "applied"), None)


def ready_jobs() -> list[dict]:
    """Jobs with status "ready to send", the newest first."""
    def approved_at(job: dict) -> tuple:
        ids = [e["id"] for e in db.get_job_events(job["id"]) if e["status"] == "approved"]
        return (ids[-1] if ids else 0, job["id"])
    return sorted(db.get_jobs_by_status("approved"), key=approved_at, reverse=True)


def applied_rows(today: date | None = None) -> list[dict]:
    """One row per job applied for: follow-ups due first, then the newest."""
    today = today or date.today()
    rows = []
    for job in db.get_tracked_jobs():
        events = db.get_job_events(job["id"])
        follow_up = _day(job.get("follow_up_on"))
        rows.append({
            "id": job["id"], "title": job["title"], "company": job["company"],
            "status": status_label(job["status"]), "applied_on": applied_on(events), "follow_up_on": follow_up,
            "note": next((e["note"] for e in reversed(events) if e["note"]), ""),
            "link": web_link(job["source_url"]),
            "due": job["status"] == "applied" and follow_up is not None and follow_up <= today,
        })
    rows.sort(key=lambda r: (r["due"], r["applied_on"] or date.min, r["id"]), reverse=True)
    return rows


def keep_order(previous: list[int], rows: list[dict]) -> list[dict]:
    """Rows in the order they were already shown in; rows not seen before go on top. A row must not
    move while the user edits the table."""
    position = {job_id: i for i, job_id in enumerate(previous)}
    return sorted(rows, key=lambda r: position.get(r["id"], -1))


def save_edits(ids: list[int], edited: dict) -> None:
    """Save the table's edits. `edited`: {row position: {column: value}}; `ids`: the job id of each
    position in the table that was edited."""
    by_label = {status_label(s): s for s in db.TRACKED_STATUSES}
    for position, changes in edited.items():
        job_id = ids[int(position)]
        if changes.get("status") in by_label:
            db.set_status(job_id, by_label[changes["status"]])
        if "follow_up_on" in changes:
            db.set_follow_up(job_id, changes["follow_up_on"] or None)
        if (changes.get("note") or "").strip():
            db.add_job_note(job_id, changes["note"])


def history(job_id: int) -> list[dict]:
    """The events from the application on; what happened before it is of no use to the user."""
    events = db.get_job_events(job_id)
    start = next((i for i, e in enumerate(events) if e["status"] in db.TRACKED_STATUSES), len(events))
    return events[start:]
