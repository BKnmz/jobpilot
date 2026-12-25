"""
score.py — Score new jobs against the master CV.

Usage:
    python -m jobpilot.pipeline.score              # up to 10 jobs
    python -m jobpilot.pipeline.score --limit 25
    python -m jobpilot.pipeline.score --again      # jobs whose score belongs to an earlier CV

Lines the app reads from an --again run: Scored k/N, AI error: <reason>, Rescored: done=D errors=E left=L
"""
import argparse
import os
import sys
import time

from .. import db, llm, stopflag

MAX_AGAIN = 40               # AI calls in one --again run
MAX_ERRORS_IN_ROW = 3


def _one_line(text) -> str:
    return " ".join(str(text or "").split())


def _plain_reason(exc: Exception) -> str:
    if isinstance(exc, llm.QuotaError):
        return "the AI service's rate limit or daily quota is reached. Try again later."
    return _one_line(exc)[:250]


def load_master_cv() -> str | None:
    """Text of the master CV, or None (with the reason printed) when it cannot be used."""
    cv_path = db.get_cv_path()
    if not os.path.exists(cv_path):
        print(f"ERROR: master CV not found at: {cv_path}")
        return None
    with open(cv_path, encoding="utf-8") as f:
        master_cv = f.read()
    if len(master_cv.strip()) < 200:
        print("ERROR: the master CV looks empty. Fill it in first.")
        return None
    return master_cv


def score_one(job: dict, master_cv: str, profiles: list[dict]) -> dict:
    """Score one job row and save the result. Returns the score (see llm.score_job).

    Raises when the AI call fails; the job then stays 'new'."""
    result = llm.score_job(job["title"], job["company"], job["location"],
                           job["jd_text"] or "", master_cv, profiles)
    db.save_score(job["id"], result["score"], result["reason"], result["role_profile"],
                  result["matched"], result["missing"], scored_cv=db.cv_hash(master_cv))
    return result


def score_new_jobs(limit: int = 10, pause: float | None = None) -> tuple[int, int]:
    """Score up to `limit` jobs with status 'new'. Returns (scored, errors)."""
    db.init_db()
    master_cv = load_master_cv()
    if master_cv is None:
        return 0, 1

    total_new = db.count_by_status().get("new", 0)
    rows = db.get_jobs_by_status("new", limit=limit)
    if not rows:
        print("No new jobs to score.")
        return 0, 0

    provider = llm.active_provider()
    model = llm.model_for("score", provider)
    wait = provider.min_interval if pause is None else pause
    profiles = db.get_role_profiles()
    names = {p["id"]: p["name"] for p in profiles}

    remaining = total_new - len(rows)
    suffix = f" ({remaining} more waiting)" if remaining > 0 else ""
    print(f"Scoring {len(rows)} of {total_new} new job(s) with {model}{suffix} ...")

    scored = errors = 0
    top: tuple | None = None

    for i, job in enumerate(rows):
        try:
            result = score_one(job, master_cv, profiles)
            scored += 1
            role = names.get(result["role_profile"], "?")
            print(f"  [{result['score']}/10] {role}  {job['title']} @ {job['company']}  — {result['reason']}")
            if top is None or result["score"] > top[0]:
                top = (result["score"], job["title"], job["company"], role)
        except Exception as exc:
            errors += 1
            print(f"  ERROR scoring [{job['id']}] {job['title']}: {exc}")

        if wait and i < len(rows) - 1:
            time.sleep(wait)

    print(f"\nDone. Scored {scored}/{len(rows)} jobs ({errors} errors).")
    if top:
        print(f"Top match: {top[1]} at {top[2]} (score {top[0]}, {top[3]})")
    return scored, errors


def score_again() -> int:
    """Score the jobs again whose score belongs to an earlier CV, best first. A job keeps its old score
    until the new one is there. Returns the exit code."""
    master_cv = load_master_cv()
    if master_cv is None:
        return 1
    old = db.get_old_scores(db.cv_hash(master_cv))
    rows = old[:MAX_AGAIN]
    done = errors = errors_in_row = 0
    try:
        provider = llm.active_provider()
        profiles = db.get_role_profiles()
        if rows:
            print(f"Scored 0/{len(rows)}", flush=True)
        for i, job in enumerate(rows):
            if i:
                llm._wait(provider.min_interval)
            if stopflag.stop_requested():
                break
            try:
                result = score_one(job, master_cv, profiles)
            except Exception as exc:
                if stopflag.stop_requested():          # Stop cut the retries short: not an AI error
                    break
                errors += 1
                errors_in_row += 1
                print(f"  Not scored: {_one_line(job['title'])} @ {_one_line(job['company'])}")
                print(f"  AI error: {_plain_reason(exc)}", flush=True)
                if isinstance(exc, llm.QuotaError) or errors_in_row >= MAX_ERRORS_IN_ROW:
                    break
            else:
                errors_in_row = 0
                done += 1
                print(f"  [{result['score']}/10] {_one_line(job['title'])} @ {_one_line(job['company'])}")
                print(f"Scored {done}/{len(rows)}", flush=True)
    finally:
        if stopflag.stop_requested():
            print("Stopped: you pressed Stop. Work finished so far is kept.")
        print(f"Rescored: done={done} errors={errors} left={len(old) - done}", flush=True)
    return 1 if errors else 0


def run_again() -> int:
    """Take the run lock and score again. The app clears the stop flag before it starts this."""
    db.init_db()
    if not stopflag.acquire_lock():
        print(f"Another run is already active (process {stopflag.lock_holder()}). "
              "Wait for it to finish, or press Stop.")
        return 1
    try:
        llm.stop_check = stopflag.stop_requested
        return score_again()
    finally:
        llm.stop_check = None
        stopflag.clear_stop()
        stopflag.release_lock()


def main():
    parser = argparse.ArgumentParser(description="Score new jobs against your CV")
    parser.add_argument("--limit", type=int, default=10, help="Max jobs to score (default 10)")
    parser.add_argument("--again", action="store_true",
                        help=f"Score up to {MAX_AGAIN} jobs again whose score belongs to an earlier CV")
    args = parser.parse_args()
    if args.again:
        sys.exit(run_again())
    holder = stopflag.lock_holder(stopflag.FIND_FILE)
    if holder:
        print(f"A find run is active (process {holder}) and scores the jobs itself. "
              "Wait for it to finish, or press Stop.")
        sys.exit(1)
    _, errors = score_new_jobs(limit=args.limit)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
