"""
db.py — SQLite storage (jobs.db under JOBPILOT_HOME) and all database helpers.
"""
import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from . import languages, paths

CONTACT_FIELDS = ("full_name", "email", "phone", "location", "linkedin_url", "website")


@contextmanager
def _connect():
    """Open the database, commit on success, roll back on error, always close."""
    paths.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(paths.DB_PATH, timeout=30)    # reader and scorer write at the same time
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _add_column(conn, table: str, column: str, decl: str) -> bool:
    """Add a column to an older database. True when it was missing."""
    existing = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if column in existing:
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    return True


# Statuses once you have applied. "declined" = the company said no, "withdrawn" = you pulled out.
TRACKED_STATUSES = ("applied", "interview", "offer", "declined", "withdrawn")
_TRACKED_SQL = ",".join(f"'{s}'" for s in TRACKED_STATUSES)
DEFAULT_FOLLOW_UP_DAYS = 7
PRE_APPLY_STATUSES = ("listed", "new", "scored", "approved", "rejected")


def init_db():
    with _connect() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                company TEXT,
                location TEXT,
                jd_text TEXT,
                source_url TEXT UNIQUE,
                date_found TEXT,
                match_score INTEGER,
                status TEXT DEFAULT 'new',
                cv_path TEXT,
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS profile (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                field_name TEXT UNIQUE,
                field_value TEXT
            );

            CREATE TABLE IF NOT EXISTS certificates (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                filename   TEXT UNIQUE,
                category   TEXT,
                cert_name  TEXT,
                issuer     TEXT,
                year       INTEGER,
                tags       TEXT,
                is_active  INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS job_events (
                id     INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                status TEXT,
                at     TEXT,
                note   TEXT
            );

            CREATE TABLE IF NOT EXISTS searches (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                platform     TEXT,
                role_profile INTEGER,
                search_url   TEXT UNIQUE,
                label        TEXT,
                language     TEXT,
                active       INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS role_cvs (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id   INTEGER,
                language     TEXT,
                cv_path      TEXT,
                generated_at TEXT,
                UNIQUE(profile_id, language)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );

            CREATE TABLE IF NOT EXISTS role_profiles (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                name      TEXT NOT NULL,
                slug      TEXT,
                keywords  TEXT,
                headline  TEXT,
                focus     TEXT,
                cert_tags TEXT,
                cv_path   TEXT,
                active    INTEGER DEFAULT 1
            );
        """)
        _add_column(conn, "jobs", "role_profile", "INTEGER")
        _add_column(conn, "jobs", "language", "TEXT")
        _add_column(conn, "jobs", "matched_keywords", "TEXT")
        _add_column(conn, "jobs", "missing_keywords", "TEXT")
        _add_column(conn, "jobs", "search_id", "INTEGER")     # the search that found the job
        _add_column(conn, "jobs", "posted_days", "INTEGER")   # age on the result card (list pass)
        _add_column(conn, "jobs", "card_flags", "TEXT")       # JSON list: viewed, saved, promoted ...
        _add_column(conn, "jobs", "prerank", "REAL")          # zero-cost rank used to pick what to read
        _add_column(conn, "jobs", "follow_up_on", "TEXT")     # ISO date: when to follow up
        _add_column(conn, "jobs", "read_failures", "INTEGER") # failed tries to read the description
        _add_column(conn, "jobs", "cv_report", "TEXT")        # JSON: what cv_check found in the tailored CV
        no_cv_noted = _add_column(conn, "jobs", "scored_cv", "TEXT")   # cv_hash of the CV behind the score
        _add_column(conn, "searches", "last_opened_at", "TEXT")
        _add_column(conn, "searches", "auto", "INTEGER DEFAULT 0")   # see sync_auto_searches
        conn.execute("CREATE INDEX IF NOT EXISTS idx_job_events_job ON job_events(job_id)")

        for field in CONTACT_FIELDS:
            conn.execute(
                "INSERT OR IGNORE INTO profile (field_name, field_value) VALUES (?, ?)",
                (field, ""),
            )

        _seed_role_profiles(conn)
        _backfill_events(conn)
        _purge_orphan_events(conn)
    if no_cv_noted:                   # scores from before this column: made for the CV in use, as far as we know
        if cv := read_cv().strip():
            with _connect() as conn:
                conn.execute("UPDATE jobs SET scored_cv=? WHERE match_score IS NOT NULL", (cv_hash(cv),))


_BACKFILL_FLAG = "tracker_backfilled"


def _backfill_events(conn) -> None:
    """Once: jobs tracked before job_events existed get one event with an unknown date (NULL)."""
    if conn.execute("SELECT 1 FROM settings WHERE key=?", (_BACKFILL_FLAG,)).fetchone():
        return
    conn.execute(
        f"INSERT INTO job_events (job_id, status, at, note) "
        f"SELECT id, status, NULL, '' FROM jobs WHERE status IN ({_TRACKED_SQL}) "
        f"AND NOT EXISTS (SELECT 1 FROM job_events e WHERE e.job_id = jobs.id)")
    conn.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (_BACKFILL_FLAG,))


def _purge_orphan_events(conn) -> None:
    """Delete events of jobs that no longer exist."""
    conn.execute("DELETE FROM job_events WHERE job_id NOT IN (SELECT id FROM jobs)")


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

def insert_job(title, company, location, jd_text, source_url, role_profile=None, language=None,
               search_id=None):
    """Store a job as 'new'. True when it was stored, False when that source URL is already known.

    The description decides the language when it is clear; else `language` is kept."""
    language = languages.detect(jd_text) or language
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO jobs
                (title, company, location, jd_text, source_url, date_found, status,
                 role_profile, language, search_id)
            VALUES (?, ?, ?, ?, ?, ?, 'new', ?, ?, ?)
            """,
            (title, company, location, jd_text, source_url, date.today().isoformat(),
             role_profile, language, search_id),
        )
        return cur.rowcount > 0


def job_status_by_url(source_url: str) -> str | None:
    """Status of the job stored for this source URL, or None when there is none."""
    with _connect() as conn:
        row = conn.execute("SELECT status FROM jobs WHERE source_url=?", (source_url,)).fetchone()
    return row["status"] if row else None


def job_exists(source_url: str) -> bool:
    """True when a job (in any status) is stored for this source URL."""
    with _connect() as conn:
        return conn.execute("SELECT 1 FROM jobs WHERE source_url=?", (source_url,)).fetchone() is not None


# A job found by the list pass (title, company, location only) has status 'listed'. Reading its
# description makes it 'new', which is what scoring and Review work with.
LISTED = "listed"


def insert_listed_job(title, company, location, source_url, role_profile=None, language=None,
                      search_id=None, posted_days=None, card_flags=None) -> bool:
    """Store a result card as a 'listed' job without a description. False if the URL is known."""
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO jobs
                (title, company, location, jd_text, source_url, date_found, status,
                 role_profile, language, search_id, posted_days, card_flags)
            VALUES (?, ?, ?, '', ?, ?, 'listed', ?, ?, ?, ?, ?)
            """,
            (title, company, location, source_url, date.today().isoformat(),
             role_profile, language, search_id, posted_days,
             json.dumps(card_flags or [], ensure_ascii=False)),
        )
        return cur.rowcount > 0


def set_prerank(source_url: str, rank: float) -> None:
    with _connect() as conn:
        conn.execute("UPDATE jobs SET prerank=? WHERE source_url=?", (rank, source_url))


def complete_listed_job(source_url: str, jd_text: str) -> bool:
    """Add the description to a listed job and make it 'new'. False if there is no such listed job
    or the description is empty (an empty read must not turn a card into a scorable job)."""
    if not (jd_text or "").strip():
        return False
    with _connect() as conn:
        cur = conn.execute("UPDATE jobs SET jd_text=?, status='new', language=COALESCE(?, language) "
                           "WHERE source_url=? AND status='listed'",
                           (jd_text, languages.detect(jd_text), source_url))
        return cur.rowcount > 0


def card_flags_of(job: dict) -> list[str]:
    try:
        data = json.loads(job.get("card_flags") or "[]")
        return [str(x) for x in data] if isinstance(data, list) else []
    except (TypeError, ValueError):
        return []


MAX_READ_FAILURES = 2     # then a listed job is no longer picked for automatic reading


def add_read_failure(source_url: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE jobs SET read_failures=COALESCE(read_failures, 0) + 1 WHERE source_url=?",
                     (source_url,))


def get_unread_listed(search_ids=None, limit: int | None = None) -> list[dict]:
    """Listed jobs still without a description, best pre-rank first. Jobs that could not be read
    MAX_READ_FAILURES times are left out.

    search_ids: only the jobs of these searches (rows without a search stay out); None = every
    listed job. Ranks are only comparable inside one search."""
    sql = f"SELECT * FROM jobs WHERE status='listed' AND COALESCE(read_failures, 0) < {MAX_READ_FAILURES}"
    params: tuple = ()
    if search_ids is not None:
        ids = [int(i) for i in search_ids]
        if not ids:
            return []
        sql += f" AND search_id IN ({','.join('?' * len(ids))})"
        params = tuple(ids)
    with _connect() as conn:
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY COALESCE(prerank, -999) DESC, id", params)]
    return rows[:limit] if limit else rows


def get_job(job_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return dict(row) if row else None


def get_jobs_by_status(status, limit: int | None = None):
    sql = "SELECT * FROM jobs WHERE status=? ORDER BY match_score DESC, id"
    params: tuple = (status,)
    if limit:
        sql += " LIMIT ?"
        params += (int(limit),)
    with _connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def count_by_status() -> dict:
    with _connect() as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
    return {r["status"]: r["n"] for r in rows}


def save_score(job_id: int, score: int, reason: str, role_profile: int | None,
               matched: list[str] | None = None, missing: list[str] | None = None,
               scored_cv: str | None = None):
    """Store the score. `scored_cv`: cv_hash of the CV it was made for. Only a 'new' job becomes 'scored': the user may have rejected or approved it
    while the AI was working."""
    with _connect() as conn:
        conn.execute(
            """UPDATE jobs
               SET match_score=?, notes=?, role_profile=COALESCE(?, role_profile),
                   matched_keywords=?, missing_keywords=?, scored_cv=?,
                   status=CASE WHEN status='new' THEN 'scored' ELSE status END
               WHERE id=?""",
            (score, reason, role_profile,
             json.dumps(matched or [], ensure_ascii=False),
             json.dumps(missing or [], ensure_ascii=False),
             scored_cv, job_id),
        )


def has_old_score(job: dict, cv: str) -> bool:
    """True when the job was scored against another CV than the one with this cv_hash ("" = no CV)."""
    return bool(cv and job.get("scored_cv")) and job["scored_cv"] != cv


def get_old_scores(cv: str) -> list[dict]:
    """Jobs still to decide on whose score belongs to another CV, best first."""
    return [job for job in get_jobs_by_status("scored") if has_old_score(job, cv)]


def keep_old_scores(cv: str) -> None:
    """The user is fine with the scores as they are: count them as made for this CV."""
    with _connect() as conn:
        conn.execute("UPDATE jobs SET scored_cv=? WHERE status='scored'", (cv,))


def job_keywords(job: dict) -> tuple[list[str], list[str]]:
    """Return (matched, missing) keyword lists stored by the scorer."""
    def _load(value):
        try:
            data = json.loads(value) if value else []
            return [str(x) for x in data] if isinstance(data, list) else []
        except (TypeError, ValueError):
            return []
    return _load(job.get("matched_keywords")), _load(job.get("missing_keywords"))


def get_follow_up_days() -> int:
    """Days after applying until the follow-up reminder (setting follow_up_days, default 7)."""
    try:
        days = int(get_setting("follow_up_days", str(DEFAULT_FOLLOW_UP_DAYS)))
    except ValueError:
        return DEFAULT_FOLLOW_UP_DAYS
    return days if 1 <= days <= 365 else DEFAULT_FOLLOW_UP_DAYS


def set_status(job_id: int, status: str, note: str = "") -> bool:
    """Change a job's status and record an event. False if nothing was changed.

    Refused (False): an unknown job, a status JobPilot does not know, and a move from a tracked
    status (applied, interview, ...) back to a pre-apply one. The follow-up date is set only when
    a job moves INTO applied from a pre-apply status (today + follow_up_days) and cleared for
    every other status. This is the one way to change the status: add-ons (e.g. auto-apply)
    call it too, once you confirmed."""
    if status not in PRE_APPLY_STATUSES + TRACKED_STATUSES:
        return False
    now = datetime.now().isoformat(timespec="seconds")
    with _connect() as conn:
        row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return False
        was_tracked = row["status"] in TRACKED_STATUSES
        if was_tracked and status not in TRACKED_STATUSES:
            return False
        conn.execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
        if status != "applied":
            conn.execute("UPDATE jobs SET follow_up_on=NULL WHERE id=?", (job_id,))
        elif not was_tracked:
            due = (date.today() + timedelta(days=get_follow_up_days())).isoformat()
            conn.execute("UPDATE jobs SET follow_up_on=? WHERE id=?", (due, job_id))
        conn.execute("INSERT INTO job_events (job_id, status, at, note) VALUES (?, ?, ?, ?)",
                     (job_id, status, now, note.strip()))
    return True


def undo_applied(job_id: int) -> bool:
    """Take back a mistaken "applied" while it is still the newest event: the job is "approved" again,
    the event is removed and the reminder cleared. False when anything happened since.

    set_status() refuses to leave a tracked status; this is the one, narrow exception."""
    with _connect() as conn:
        job = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        events = conn.execute("SELECT id, status FROM job_events WHERE job_id=? ORDER BY id DESC",
                              (job_id,)).fetchall()
        if not job or job["status"] != "applied" or not events or events[0]["status"] != "applied":
            return False
        if any(e["status"] in TRACKED_STATUSES for e in events[1:]):
            return False
        conn.execute("DELETE FROM job_events WHERE id=?", (events[0]["id"],))
        conn.execute("UPDATE jobs SET status='approved', follow_up_on=NULL WHERE id=?", (job_id,))
    return True


def max_job_id() -> int:
    with _connect() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM jobs").fetchone()[0]


def update_status(job_id, status) -> bool:
    """Older name of set_status()."""
    return set_status(job_id, status)


def add_job_note(job_id: int, note: str) -> bool:
    """Record a note in the job's history under its current status."""
    note = (note or "").strip()
    job = get_job(job_id)
    if not note or not job:
        return False
    with _connect() as conn:
        conn.execute("INSERT INTO job_events (job_id, status, at, note) VALUES (?, ?, ?, ?)",
                     (job_id, job["status"], datetime.now().isoformat(timespec="seconds"), note))
    return True


def get_job_events(job_id: int) -> list[dict]:
    """The history of a job, oldest first. `at` is None when the date is unknown."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM job_events WHERE job_id=? ORDER BY id", (job_id,))
        return [dict(r) for r in rows]


def set_follow_up(job_id: int, on: date | datetime | str | None) -> None:
    """Set the follow-up date, or clear it with None.

    Accepts a date, a datetime or an ISO string and stores it as YYYY-MM-DD.
    Raises ValueError for anything else."""
    if on is None or on == "":
        value = None
    elif isinstance(on, datetime):
        value = on.date().isoformat()
    elif isinstance(on, date):
        value = on.isoformat()
    elif isinstance(on, str):
        text = on.strip()
        try:
            value = date.fromisoformat(text).isoformat()
        except ValueError:
            value = datetime.fromisoformat(text).date().isoformat()   # ValueError if malformed
    else:
        raise ValueError(f"Not a date: {on!r}")
    with _connect() as conn:
        conn.execute("UPDATE jobs SET follow_up_on=? WHERE id=?", (value, job_id))


def clear_follow_up(job_id: int) -> None:
    set_follow_up(job_id, None)


def postpone_follow_up(job_id: int, note: str = "Followed up") -> None:
    """You followed up: note it and set the next reminder to today + follow_up_days."""
    add_job_note(job_id, note)
    set_follow_up(job_id, date.today() + timedelta(days=get_follow_up_days()))


def get_follow_ups_due(today: date | None = None) -> list[dict]:
    """Applied jobs whose follow-up date is today or earlier, oldest reminder first."""
    day = (today or date.today()).isoformat()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status='applied' AND follow_up_on IS NOT NULL "
            "AND follow_up_on<=? ORDER BY follow_up_on, id", (day,)).fetchall()
    return [dict(r) for r in rows]


def get_tracked_jobs() -> list[dict]:
    """Jobs you applied to (any status after approved), newest status change first."""
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM jobs WHERE status IN ({_TRACKED_SQL}) ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def funnel_counts() -> dict:
    """How far the jobs got: scraped (all but 'listed'), approved, applied, interview, offer.

    Each stage counts the jobs that reached it, so a declined job that had an interview still
    counts as interview."""
    with _connect() as conn:
        def n(where: str) -> int:
            return conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {where}").fetchone()[0]
        reached = "EXISTS (SELECT 1 FROM job_events e WHERE e.job_id=jobs.id AND e.status IN ({}))"
        return {
            "scraped": n("status<>'listed'"),
            "approved": n(f"status='approved' OR status IN ({_TRACKED_SQL})"),
            "applied": n(f"status IN ({_TRACKED_SQL})"),
            "interview": n("status IN ('interview','offer') OR " + reached.format("'interview','offer'")),
            "offer": n("status='offer' OR " + reached.format("'offer'")),
        }


def update_cv_path(job_id, cv_path, report: dict | None = None):
    """Store the CV of a job. report: what cv_check.check found in it."""
    with _connect() as conn:
        conn.execute("UPDATE jobs SET cv_path=?, cv_report=? WHERE id=?",
                     (cv_path, json.dumps(report, ensure_ascii=False) if report else None, job_id))


def cv_report_of(job: dict) -> dict:
    try:
        report = json.loads(job.get("cv_report") or "{}")
    except (TypeError, ValueError):
        return {}
    return report if isinstance(report, dict) else {}


def delete_all_jobs() -> int:
    """Delete every job. Returns how many were removed."""
    with _connect() as conn:
        count = conn.execute("DELETE FROM jobs").rowcount
        _purge_orphan_events(conn)
        return count


def delete_rejected_jobs() -> int:
    """Delete the jobs you rejected. Returns how many were removed."""
    with _connect() as conn:
        count = conn.execute("DELETE FROM jobs WHERE status='rejected'").rowcount
        _purge_orphan_events(conn)
        return count


def count_unapplied_jobs_of_search(search_id: int) -> int:
    """Jobs a search found that you have not applied to."""
    with _connect() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM jobs WHERE search_id=? AND status NOT IN ({_TRACKED_SQL})",
                            (search_id,)).fetchone()[0]


def delete_unapplied_jobs_of_search(search_id: int) -> int:
    """Delete the jobs a search found, except those marked as applied. Returns how many."""
    with _connect() as conn:
        count = conn.execute(f"DELETE FROM jobs WHERE search_id=? AND status NOT IN ({_TRACKED_SQL})",
                             (search_id,)).rowcount
        _purge_orphan_events(conn)
        return count


def start_over() -> None:
    """Remove all jobs, searches and base CV records.

    Kept: the master CV file, API key, contact details, role profiles and settings."""
    with _connect() as conn:
        for table in ("jobs", "searches", "role_cvs"):
            conn.execute(f"DELETE FROM {table}")
        _purge_orphan_events(conn)


# ---------------------------------------------------------------------------
# Contact details (table "profile": name, email, phone, ...)
# ---------------------------------------------------------------------------

def get_profile() -> dict:
    with _connect() as conn:
        rows = conn.execute("SELECT field_name, field_value FROM profile").fetchall()
    return {r["field_name"]: r["field_value"] or "" for r in rows}


def set_profile_fields(values: dict) -> None:
    with _connect() as conn:
        for key, value in values.items():
            conn.execute(
                "INSERT INTO profile (field_name, field_value) VALUES (?, ?) "
                "ON CONFLICT(field_name) DO UPDATE SET field_value=excluded.field_value",
                (key, (value or "").strip()),
            )


def contact_line(profile: dict | None = None) -> str:
    p = profile if profile is not None else get_profile()
    parts = [p.get("location", ""), p.get("phone", ""), p.get("email", ""),
             p.get("linkedin_url", ""), p.get("website", "")]
    return " | ".join(x for x in parts if x)


# ---------------------------------------------------------------------------
# Searches
# ---------------------------------------------------------------------------

def insert_search(platform: str, role_profile: int, search_url: str, label: str, language: str):
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO searches (platform, role_profile, search_url, label, language)
            VALUES (?, ?, ?, ?, ?)
            """,
            (platform, role_profile, search_url, label, language),
        )


# searches.auto: 0 = pasted by the user, 1 = generated, 2 = generated, no longer wanted but kept
# because jobs point to it.
def sync_auto_searches(wanted: list[dict]) -> None:
    """Make the generated searches match `wanted` (from search_builder.build_searches).

    Searches the user pasted are never changed or deleted, also when `wanted` has the same URL.
    A generated search that no longer applies is deleted, or only deactivated when it has jobs,
    so their search_id stays valid. A search the user switched off stays off, and a site where all
    of them are off stays off for new job titles too (unless no site would be left)."""
    by_url = {s["search_url"]: s for s in wanted}
    with _connect() as conn:
        off = {r[0] for r in conn.execute(
            "SELECT platform FROM searches WHERE auto=1 GROUP BY platform HAVING MAX(active)=0")}
        if not {s["platform"] for s in wanted} - off:
            off = set()
        for row in conn.execute("SELECT id, search_url, auto FROM searches").fetchall():
            new = by_url.pop(row["search_url"], None)
            if not row["auto"]:
                continue
            if new:
                conn.execute("UPDATE searches SET platform=?, role_profile=?, label=?, language=? WHERE id=?",
                             (new["platform"], new["role_profile"], new["label"], new["language"], row["id"]))
                if row["auto"] == 2:
                    conn.execute("UPDATE searches SET auto=1, active=?, last_opened_at=NULL WHERE id=?",
                                 (int(new["platform"] not in off), row["id"]))
            elif conn.execute("SELECT 1 FROM jobs WHERE search_id=?", (row["id"],)).fetchone():
                if row["auto"] == 1:
                    conn.execute("UPDATE searches SET auto=2, active=0 WHERE id=?", (row["id"],))
            else:
                conn.execute("DELETE FROM searches WHERE id=?", (row["id"],))
        conn.executemany(
            "INSERT INTO searches (platform, role_profile, search_url, label, language, auto, active) "
            "VALUES (:platform, :role_profile, :search_url, :label, :language, 1, :active)",
            [{**s, "active": int(s["platform"] not in off)} for s in by_url.values()])


def get_all_searches() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM searches ORDER BY platform, role_profile").fetchall()
    return [dict(r) for r in rows]


def get_active_searches() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM searches WHERE active=1 ORDER BY platform, role_profile"
        ).fetchall()
    return [dict(r) for r in rows]


def update_search_url(search_id: int, search_url: str) -> bool:
    """Change the URL of a search and mark it as new, so 'Open Browser' opens it again.
    False if another search already has that URL."""
    try:
        with _connect() as conn:
            conn.execute("UPDATE searches SET search_url=?, last_opened_at=NULL WHERE id=?",
                         (search_url, search_id))
    except sqlite3.IntegrityError:
        return False
    return True


def delete_search(search_id: int):
    with _connect() as conn:
        conn.execute("DELETE FROM searches WHERE id=?", (search_id,))


def toggle_search(search_id: int):
    with _connect() as conn:
        conn.execute(
            "UPDATE searches SET active = CASE WHEN active=1 THEN 0 ELSE 1 END WHERE id=?",
            (search_id,),
        )


def get_unopened_searches() -> list[dict]:
    """Active searches that have never been opened in the browser."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM searches WHERE active=1 AND last_opened_at IS NULL "
            "ORDER BY platform, role_profile"
        ).fetchall()
    return [dict(r) for r in rows]


def mark_searches_opened(ids: list[int]) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with _connect() as conn:
        conn.executemany(
            "UPDATE searches SET last_opened_at=? WHERE id=?",
            [(now, sid) for sid in ids],
        )


def reset_search_opened(search_id: int) -> None:
    with _connect() as conn:
        conn.execute("UPDATE searches SET last_opened_at=NULL WHERE id=?", (search_id,))


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def get_setting(key: str, default: str = "") -> str:
    with _connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def set_setting(key: str, value: str) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def get_cv_path() -> str:
    """Return the global master CV path, falling back to master_cv.md under HOME."""
    stored = get_setting("master_cv_path", "")
    if stored and os.path.isabs(stored):
        return stored
    return str(paths.DEFAULT_MASTER_CV)


def read_cv() -> str:
    """The text of the master CV, "" when there is none."""
    try:
        with open(get_cv_path(), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def cv_hash(text: str) -> str:
    """A short fingerprint, to notice that the CV was replaced."""
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:12]


def get_enabled_languages() -> list[str]:
    """Languages the user wants CVs in (setting 'cv_languages'), in a stable order."""
    stored = get_setting("cv_languages", "")
    chosen = [c.strip().lower() for c in stored.split(",") if c.strip()]
    valid = [c for c in languages.codes() if c in chosen]
    return valid or languages.codes()


# ---------------------------------------------------------------------------
# Role profiles (the kinds of job you apply for)
# ---------------------------------------------------------------------------

def cut_words(name: str, max_len: int) -> str:
    """A name with underscores, shortened between words (inside one only if the first is too long)."""
    if len(name) > max_len:
        name = name[:max_len + 1].rpartition("_")[0] or name[:max_len]
    return name.strip("_")


def slugify(text: str, max_len: int = 24) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return cut_words(slug, max_len) or "profile"


_SAMPLE_FLAG = "sample_profile_seeded"


def _seed_role_profiles(conn) -> None:
    """Fill an empty role_profiles table, but only from what the user defined themselves.

    JobPilot ships no career paths: each user creates their own, by hand or with
    "Suggest role profiles from my CV" in Setup. The sources are HOME/profiles.seed.json, a
    private file the user may keep in their data folder, and otherwise one neutral sample
    profile (sample_profile.json) so a first-time user sees how a profile looks.
    Profile names older versions kept in settings (profile_1_name ...) are ignored:
    they were often test placeholders.
    """
    if conn.execute("SELECT COUNT(*) FROM role_profiles").fetchone()[0]:
        return
    source = paths.ROLE_PROFILE_SEED
    sample = not source.exists()
    if sample:
        # The sample goes into a brand-new database once: never into an existing one, and
        # a user who deletes it must not see it come back.
        if conn.execute("SELECT 1 FROM settings WHERE key=?", (_SAMPLE_FLAG,)).fetchone():
            return
        in_use = any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()
                     for t in ("jobs", "searches", "role_cvs"))
        if in_use or conn.execute("SELECT 1 FROM settings WHERE key NOT IN (?, ?)",
                                                (_SAMPLE_FLAG, _BACKFILL_FLAG)).fetchone():
            conn.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (_SAMPLE_FLAG,))
            return
        source = paths.SAMPLE_PROFILE
    try:
        loaded = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return        # unreadable: skip without the flag, so a later start can try again
    items = [i for i in loaded if isinstance(i, dict) and i.get("name")] if isinstance(loaded, list) else []

    for pos, item in enumerate(items, start=1):
        pid = int(item.get("id") or pos)
        name = item["name"]
        conn.execute(
            "INSERT INTO role_profiles (id, name, slug, keywords, headline, focus, cert_tags, cv_path) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, name, item.get("slug") or slugify(name), item.get("keywords", ""),
             item.get("headline", ""), item.get("focus", ""), item.get("cert_tags", ""),
             item.get("cv_path", "")),
        )
    if sample and items:
        conn.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (_SAMPLE_FLAG,))


def get_role_profiles(active_only: bool = True) -> list[dict]:
    sql = "SELECT * FROM role_profiles"
    if active_only:
        sql += " WHERE active=1"
    with _connect() as conn:
        rows = conn.execute(sql + " ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def get_role_profile(profile_id: int | None) -> dict | None:
    if not profile_id:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM role_profiles WHERE id=?", (profile_id,)).fetchone()
    return dict(row) if row else None


def save_role_profile(profile_id: int | None = None, *, name: str, keywords: str = "",
                      headline: str = "", focus: str = "", cert_tags: str = "",
                      cv_path: str = "", slug: str = "") -> int:
    """Insert a role profile (profile_id=None) or update an existing one. Returns its id."""
    name = name.strip()
    if not name:
        raise ValueError("A role profile needs a name.")
    values = (name, slug.strip() or slugify(name), keywords.strip(), headline.strip(),
              focus.strip(), cert_tags.strip(), cv_path.strip())
    with _connect() as conn:
        if profile_id is None:
            cur = conn.execute(
                "INSERT INTO role_profiles (name, slug, keywords, headline, focus, cert_tags, cv_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", values)
            return int(cur.lastrowid)
        conn.execute(
            "UPDATE role_profiles SET name=?, slug=?, keywords=?, headline=?, focus=?, "
            "cert_tags=?, cv_path=? WHERE id=?", values + (profile_id,))
    return int(profile_id)


def delete_role_profile(profile_id: int) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM role_profiles WHERE id=?", (profile_id,))
        conn.execute("DELETE FROM role_cvs WHERE profile_id=?", (profile_id,))


def set_role_profile_active(profile_id: int, active: bool) -> None:
    with _connect() as conn:
        conn.execute("UPDATE role_profiles SET active=? WHERE id=?", (int(active), profile_id))


def retire_role_profile(profile_id: int) -> None:
    """Remove a role profile, or only switch it off when jobs still point to it."""
    with _connect() as conn:
        in_use = conn.execute("SELECT 1 FROM jobs WHERE role_profile=?", (profile_id,)).fetchone()
    if in_use:
        set_role_profile_active(profile_id, False)
    else:
        delete_role_profile(profile_id)


def get_profile_name(profile_id: int | None) -> str:
    row = get_role_profile(profile_id)
    if row:
        return row["name"]
    return f"Profile {profile_id}" if profile_id else "—"


def get_profile_cv_path(profile_id: int | None) -> str:
    """Source CV for a role profile, falling back to the global master CV."""
    row = get_role_profile(profile_id)
    stored = (row or {}).get("cv_path") or ""
    if stored and os.path.isabs(stored):
        return stored
    return get_cv_path()


# ---------------------------------------------------------------------------
# Base CVs per (role profile, language)
# ---------------------------------------------------------------------------

def upsert_role_cv(profile_id: int, language: str, cv_path: str):
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO role_cvs (profile_id, language, cv_path, generated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(profile_id, language) DO UPDATE SET
                cv_path=excluded.cv_path,
                generated_at=excluded.generated_at
            """,
            (profile_id, language, cv_path, datetime.now().isoformat(timespec="seconds")),
        )


def get_role_cvs() -> dict:
    """Returns dict keyed by (profile_id, language) -> full row dict."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM role_cvs").fetchall()
    return {(r["profile_id"], r["language"]): dict(r) for r in rows}


def assign_base_cv_to_job(job_id: int) -> bool:
    """Give an approved job the base CV matching its role profile and language."""
    with _connect() as conn:
        job = conn.execute(
            "SELECT role_profile, language FROM jobs WHERE id=?", (job_id,)
        ).fetchone()
        if not job or not job["role_profile"] or not job["language"]:
            return False
        rec = conn.execute(
            "SELECT cv_path FROM role_cvs WHERE profile_id=? AND language=?",
            (job["role_profile"], job["language"]),
        ).fetchone()
        if not rec or not paths.resolve(rec["cv_path"]).exists():
            return False
        conn.execute("UPDATE jobs SET cv_path=? WHERE id=?", (rec["cv_path"], job_id))
    return True


def assign_base_cvs_to_approved() -> int:
    """Give every approved job without a CV its matching base CV. Returns how many changed."""
    with _connect() as conn:
        cur = conn.execute("""
            UPDATE jobs
            SET cv_path = (
                SELECT cv_path FROM role_cvs
                WHERE profile_id = jobs.role_profile AND language = jobs.language
            )
            WHERE status = 'approved' AND cv_path IS NULL
              AND role_profile IS NOT NULL AND language IS NOT NULL
              AND EXISTS (
                SELECT 1 FROM role_cvs
                WHERE profile_id = jobs.role_profile AND language = jobs.language
              )
        """)
        return cur.rowcount


# ---------------------------------------------------------------------------
# Certificates
# ---------------------------------------------------------------------------

def get_certs_for_role(profile_id: int | None, limit: int = 6) -> list[dict]:
    """Newest active certificates whose tags overlap the role profile's cert_tags."""
    row = get_role_profile(profile_id)
    tags = [t.strip().lower() for t in ((row or {}).get("cert_tags") or "").split(",") if t.strip()]
    sql = "SELECT cert_name, issuer, year FROM certificates WHERE is_active=1"
    params: list = []
    if tags:
        sql += " AND (" + " OR ".join("LOWER(tags) LIKE ?" for _ in tags) + ")"
        params = [f"%{t}%" for t in tags]
    sql += " ORDER BY year DESC LIMIT ?"
    params.append(limit)
    with _connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def cert_lines(profile_id: int | None) -> list[str]:
    """Certificates formatted for a CV: 'Name — Issuer (Year)'."""
    out = []
    for c in get_certs_for_role(profile_id):
        if c["issuer"] and c["year"]:
            out.append(f"{c['cert_name']} — {c['issuer']} ({c['year']})")
        elif c["issuer"]:
            out.append(f"{c['cert_name']} — {c['issuer']}")
        else:
            out.append(c["cert_name"])
    return out
