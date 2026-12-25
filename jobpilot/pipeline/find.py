"""
find.py - one run that opens the searches, lists the results, reads the best ones and scores them.

Usage:
    python -m jobpilot.pipeline.find              # read the best 15 new jobs and score them
    python -m jobpilot.pipeline.find --top 25     # max 40

The browser is read in the main thread (Playwright's sync API stays in one thread). A second thread
scores every job with status 'new' as soon as its description is there: jobs read in this run first,
older ones once reading has finished.

Lines the app reads:
    Listing page n/3, Reading k/N, Scored k/N
    Blocked: site=<portal name> label=<site>      one per site that showed a login or security check
    Find: listed=L read=R scored=S errors=E blocked=<names with commas, or ->
Running it again continues: known jobs are skipped and jobs that are only listed are read.
"""
import argparse
import contextlib
import os
import sys
import threading
import time

from .. import db, llm, portals, scraper, stopflag
from . import score

MAX_SCORES = 40              # AI scoring calls per run
MAX_ERRORS_IN_ROW = 3
POLL_SECONDS = 1.0           # how often the scorer looks for new jobs while reading goes on


class _WholeLines:
    """stdout for two threads: each thread's text is written only as complete lines."""

    def __init__(self, out):
        self.out = out
        self.lock = threading.Lock()
        self.local = threading.local()

    def write(self, text: str) -> int:
        head, newline, tail = (getattr(self.local, "buffer", "") + text).rpartition("\n")
        self.local.buffer = tail
        if newline:
            with self.lock:
                self.out.write(head + newline)
                self.out.flush()
        return len(text)

    def flush(self) -> None:
        with self.lock:
            self.out.flush()


def _one_line(text) -> str:
    return " ".join(str(text or "").split())


def _plain_reason(exc: Exception) -> str:
    if isinstance(exc, llm.QuotaError):
        return "the AI service's rate limit or daily quota is reached. Try again later."
    return _one_line(exc)[:250]


def _score_while_reading(reading_done: threading.Event, older: set[int], totals: dict) -> None:
    """The scorer thread. older: ids that were 'new' before this run; they are scored last.
    Ends on Stop, after MAX_SCORES calls, at the AI limit, after MAX_ERRORS_IN_ROW errors, or when reading is done
    and nothing is left."""
    failed: set[int] = set()
    errors_in_row = calls = 0
    next_call = 0.0
    last_reason = None
    master_cv = None
    try:
        while calls < MAX_SCORES and not stopflag.stop_requested():
            finished = reading_done.is_set()          # before the query, so the last job is not missed
            waiting = [j for j in db.get_jobs_by_status("new") if j["id"] not in failed]
            queue = [j for j in waiting if j["id"] not in older] or (waiting if finished else [])
            if not queue:
                if finished:
                    break
                reading_done.wait(POLL_SECONDS)
                continue
            if master_cv is None:
                master_cv = score.load_master_cv()
                if master_cv is None:
                    totals["errors"] += 1
                    break
                provider = llm.active_provider()
                profiles = db.get_role_profiles()
            pause = next_call - time.monotonic()
            if pause > 0:
                time.sleep(pause)
                continue                              # look again: Stop, or a newer job
            job = queue[0]
            calls += 1
            try:
                result = score.score_one(job, master_cv, profiles)
            except Exception as exc:
                if stopflag.stop_requested():          # Stop cut the retries short: not an AI error
                    break
                failed.add(job["id"])
                totals["errors"] += 1
                errors_in_row += 1
                print(f"  Not scored: {_one_line(job['title'])} @ {_one_line(job['company'])}")
                reason = _plain_reason(exc)
                if reason != last_reason:
                    print(f"  AI error: {reason}")
                    last_reason = reason
                quota = isinstance(exc, llm.QuotaError)
                if quota or errors_in_row >= MAX_ERRORS_IN_ROW:
                    why = "at the AI limit" if quota else f"after {MAX_ERRORS_IN_ROW} AI errors in a row"
                    print(f"Scoring stopped {why}. Reading goes on; "
                          "the jobs without a score are kept for the next run.", flush=True)
                    break
            else:
                errors_in_row = 0
                totals["scored"] += 1
                total = totals["scored"] + min(len(waiting) - 1, MAX_SCORES - calls)
                print(f"  [{result['score']}/10] {_one_line(job['title'])} @ {_one_line(job['company'])}")
                print(f"Scored {totals['scored']}/{total}", flush=True)
            next_call = time.monotonic() + provider.min_interval
    except Exception as exc:                          # e.g. no AI key: reading must go on
        totals["errors"] += 1
        print(f"Scoring stopped: {_plain_reason(exc)}", flush=True)


def _read(top_n: int, blocked: set[str]) -> bool:
    """Open, list and read over one connection. False when the browser cannot be used."""
    if not db.get_active_searches():
        return _read_searches(top_n, blocked)              # nothing to open: no browser needed
    if not scraper.start_browser():
        return False
    with scraper.browser_session():
        return _read_searches(top_n, blocked)


def _read_searches(top_n: int, blocked: set[str]) -> bool:
    if not scraper.open_missing_searches(blocked):
        return False
    if stopflag.stop_requested():
        return True
    scraper.scrape_open_tabs(scraper.ScrapeOptions(top_n=top_n, blocked=blocked, only_searches=True))
    # Jobs listed by an earlier run (stopped or blocked) that still have no description
    left = min(top_n, scraper.li.MAX_NEW_JOBS) - scraper.STATS["attempts"]
    if left > 0 and not stopflag.stop_requested() and db.get_unread_listed():
        scraper.read_listed_jobs(left, blocked=blocked)
    return True


def find_jobs(top_n: int = 15) -> int:
    """One find run (the caller holds the run lock). Returns the exit code."""
    scraper.STATS.update(listed=0, read=0, attempts=0)
    totals = {"scored": 0, "errors": 0}
    blocked: set[str] = set()
    older = {j["id"] for j in db.get_jobs_by_status("new")}
    reading_done = threading.Event()
    scorer = threading.Thread(target=_score_while_reading, args=(reading_done, older, totals), daemon=True)
    scorer.start()
    ok = False
    try:
        ok = _read(max(0, top_n), blocked)
    except Exception as exc:
        print(f"Reading stopped with an error: {_one_line(exc)[:250]}", flush=True)
    finally:
        reading_done.set()
        scorer.join()

    if stopflag.stop_requested():
        print("Stopped: you pressed Stop. Work finished so far is kept.")
    for name in sorted(blocked):
        print(f"Blocked: site={name} label={portals.BY_NAME[name].label}")
    print(f"Find: listed={scraper.STATS['listed']} read={scraper.STATS['read']} scored={totals['scored']} "
          f"errors={totals['errors']} blocked={','.join(sorted(blocked)) or '-'}", flush=True)
    return 0 if ok else 1


def run(top_n: int = 15) -> int:
    """Take the run lock and find jobs. The app clears the stop flag before it starts this."""
    db.init_db()
    if not stopflag.acquire_lock():
        print(f"Another run is already active (process {stopflag.lock_holder()}). "
              "Wait for it to finish, or press Stop.")
        return 1
    try:
        stopflag.FIND_FILE.write_text(str(os.getpid()), encoding="utf-8")
        llm.stop_check = stopflag.stop_requested
        with contextlib.redirect_stdout(_WholeLines(sys.stdout)):
            return find_jobs(top_n)
    finally:
        llm.stop_check = None
        stopflag.FIND_FILE.unlink(missing_ok=True)
        stopflag.clear_stop()
        stopflag.release_lock()


def main():
    parser = argparse.ArgumentParser(description="Open the searches, read the best jobs and score them")
    parser.add_argument("--top", type=int, default=15, metavar="N",
                        help=f"Read the best N new jobs (default 15, max {scraper.li.MAX_NEW_JOBS})")
    sys.exit(run(parser.parse_args().top))


if __name__ == "__main__":
    main()
