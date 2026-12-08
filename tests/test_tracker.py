"""Application tracker: job_events, follow-up reminders, migration and funnel."""
import sqlite3
from datetime import date, timedelta

from jobpilot import db, paths

OLD_SCHEMA = """
CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, company TEXT, location TEXT,
    jd_text TEXT, source_url TEXT UNIQUE, date_found TEXT, match_score INTEGER,
    status TEXT DEFAULT 'new', cv_path TEXT, notes TEXT);
"""


def _job(n: int, status: str = "approved") -> int:
    db.insert_job(f"Role {n}", "Acme", "Berlin", "jd", f"https://example.com/{n}")
    job_id = [j for j in db.get_jobs_by_status("new") if j["source_url"].endswith(f"/{n}")][0]["id"]
    if status != "new":
        db.set_status(job_id, status)
    return job_id


def test_migration_adds_table_and_column_and_backfills_applied_once():
    paths.DB_PATH.unlink()
    conn = sqlite3.connect(paths.DB_PATH)
    conn.executescript(OLD_SCHEMA)
    conn.executemany("INSERT INTO jobs (title, source_url, status) VALUES (?, ?, ?)",
                     [("A", "u1", "applied"), ("B", "u2", "approved"), ("C", "u3", "applied")])
    conn.commit()
    conn.close()

    db.init_db()
    db.init_db()                                   # idempotent

    events = [(e["job_id"], e["status"], e["at"]) for j in (1, 2, 3) for e in db.get_job_events(j)]
    assert events == [(1, "applied", None), (3, "applied", None)]
    assert all(db.get_job(i)["follow_up_on"] is None for i in (1, 2, 3))
    assert db.get_follow_ups_due() == []
    assert [j["id"] for j in db.get_tracked_jobs()] == [3, 1]


def test_set_status_writes_event_and_follow_up():
    job_id = _job(1)
    assert db.set_status(job_id, "applied", note=" sent by email ")
    job = db.get_job(job_id)
    assert job["status"] == "applied"
    assert job["follow_up_on"] == (date.today() + timedelta(days=7)).isoformat()
    last = db.get_job_events(job_id)[-1]
    assert (last["status"], last["note"]) == ("applied", "sent by email")
    assert last["at"] and last["at"][:10] == date.today().isoformat()
    assert [e["status"] for e in db.get_job_events(job_id)] == ["approved", "applied"]
    assert db.set_status(9999, "applied") is False


def test_update_status_goes_through_set_status():
    job_id = _job(1)
    db.update_status(job_id, "applied")
    assert db.get_job(job_id)["follow_up_on"]
    assert db.get_job_events(job_id)[-1]["status"] == "applied"


def test_follow_up_days_setting_and_bad_values():
    assert db.get_follow_up_days() == 7
    db.set_setting("follow_up_days", "3")
    job_id = _job(1)
    db.set_status(job_id, "applied")
    assert db.get_job(job_id)["follow_up_on"] == (date.today() + timedelta(days=3)).isoformat()
    for bad in ("abc", "0", "-2", ""):
        db.set_setting("follow_up_days", bad)
        assert db.get_follow_up_days() == 7


def test_change_clear_and_postpone_follow_up():
    job_id = _job(1, "applied")
    db.set_follow_up(job_id, date(2030, 1, 5))
    assert db.get_job(job_id)["follow_up_on"] == "2030-01-05"
    db.clear_follow_up(job_id)
    assert db.get_job(job_id)["follow_up_on"] is None
    db.postpone_follow_up(job_id)
    assert db.get_job(job_id)["follow_up_on"] == (date.today() + timedelta(days=7)).isoformat()
    assert db.get_job_events(job_id)[-1]["note"] == "Followed up"
    assert db.add_job_note(job_id, "  ") is False


def test_follow_ups_due_list():
    today = date.today()
    due_today, overdue, future, cleared, interview = (_job(n, "applied") for n in range(1, 6))
    db.set_status(interview, "interview")
    db.set_follow_up(due_today, today)
    db.set_follow_up(overdue, today - timedelta(days=3))
    db.set_follow_up(future, today + timedelta(days=1))
    db.clear_follow_up(cleared)
    db.set_follow_up(interview, today)              # only applied jobs are reminded
    assert [j["id"] for j in db.get_follow_ups_due()] == [overdue, due_today]
    assert [j["id"] for j in db.get_follow_ups_due(today + timedelta(days=1))] == [overdue, due_today, future]


def test_funnel_counts_and_conversion_inputs():
    db.insert_listed_job("L", "Acme", "Berlin", "https://example.com/listed")
    _job(1, "new")
    _job(2, "rejected")
    _job(3, "approved")
    _job(4, "applied")
    declined_after_interview = _job(5, "applied")
    db.set_status(declined_after_interview, "interview")
    db.set_status(declined_after_interview, "declined")
    offer = _job(6, "applied")
    db.set_status(offer, "interview")
    db.set_status(offer, "offer")
    assert db.funnel_counts() == {"scraped": 6, "approved": 4, "applied": 3, "interview": 2, "offer": 1}


def test_deleting_jobs_removes_their_events_but_tracked_jobs_stay_with_search_cleanup():
    keep = _job(1, "applied")
    drop = _job(2, "approved")
    with db._connect() as conn:
        conn.execute("UPDATE jobs SET search_id=5")
    assert db.delete_unapplied_jobs_of_search(5) == 1
    assert db.get_job_events(drop) == [] and db.get_job_events(keep)
    db.set_status(keep, "withdrawn")
    assert db.count_unapplied_jobs_of_search(5) == 0
    db.delete_all_jobs()
    assert db.get_job_events(keep) == []


def test_set_status_rejects_unknown_status_and_backwards_moves():
    job_id = _job(1)
    assert db.set_status(job_id, "banana") is False
    assert db.get_job(job_id)["status"] == "approved"
    db.set_status(job_id, "applied")
    events = len(db.get_job_events(job_id))
    for back in ("approved", "new", "scored", "rejected", "listed"):
        assert db.set_status(job_id, back) is False
    assert db.get_job(job_id)["status"] == "applied"
    assert len(db.get_job_events(job_id)) == events            # refused moves leave no event
    assert db.set_status(job_id, "withdrawn") is True           # moves inside the tracked set are fine


def test_follow_up_cleared_unless_applied_and_set_only_on_entering_applied():
    job_id = _job(1)
    db.set_status(job_id, "applied")
    assert db.get_job(job_id)["follow_up_on"]
    db.set_status(job_id, "interview")
    assert db.get_job(job_id)["follow_up_on"] is None
    db.set_status(job_id, "applied")                            # interview -> applied: no new reminder
    assert db.get_job(job_id)["follow_up_on"] is None
    other = _job(2, "scored")
    db.set_status(other, "applied")                             # from before approved: reminder set
    assert db.get_job(other)["follow_up_on"]
    db.set_status(other, "applied")                             # applied -> applied keeps it
    assert db.get_job(other)["follow_up_on"]


def test_funnel_is_monotonic_even_for_jobs_without_events():
    for n, status in enumerate(("approved", "applied", "interview", "offer"), start=1):
        _job(n, status)
    with db._connect() as conn:
        conn.execute("DELETE FROM job_events")
        conn.execute("UPDATE jobs SET status='offer' WHERE id=4")
    funnel = db.funnel_counts()
    stages = [funnel[k] for k in ("scraped", "approved", "applied", "interview", "offer")]
    assert stages == sorted(stages, reverse=True)
    assert funnel["interview"] >= funnel["offer"] == 1


def test_backfill_runs_once_only():
    job_id = _job(1, "applied")
    with db._connect() as conn:
        conn.execute("DELETE FROM job_events")
        conn.execute("DELETE FROM settings WHERE key='tracker_backfilled'")
    db.init_db()
    assert [e["at"] for e in db.get_job_events(job_id)] == [None]
    with db._connect() as conn:
        conn.execute("DELETE FROM job_events")
    db.init_db()                                                # flag set: no second backfill
    assert db.get_job_events(job_id) == []


def test_set_follow_up_normalises_and_rejects():
    from datetime import datetime
    job_id = _job(1, "applied")
    for value in (date(2030, 1, 5), datetime(2030, 1, 5, 14, 30), "2030-01-05", "2030-01-05T14:30:00"):
        db.set_follow_up(job_id, value)
        assert db.get_job(job_id)["follow_up_on"] == "2030-01-05"
    for bad in ("tomorrow", 5, ["2030-01-05"]):
        try:
            db.set_follow_up(job_id, bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad!r}")
    assert db.get_job(job_id)["follow_up_on"] == "2030-01-05"


def test_init_db_purges_orphan_events():
    job_id = _job(1, "applied")
    with db._connect() as conn:
        conn.execute("DELETE FROM jobs")
    db.init_db()
    assert db.get_job_events(job_id) == []
