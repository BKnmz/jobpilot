"""Listed jobs: stored by the list pass without a description, hidden from Review until read."""
import json
import os
import sqlite3

from jobpilot import db, paths, stopflag
from jobpilot.ui import common


def listed(n, **kw):
    return db.insert_listed_job(f"Title {n}", "Acme", "Berlin", f"https://www.linkedin.com/jobs/view/{n}/", **kw)


def test_listed_job_has_no_description_and_keeps_card_fields():
    assert listed(1, role_profile=3, language="de", search_id=9, posted_days=4, card_flags=["promoted"])
    job = db.get_jobs_by_status("listed")[0]
    assert job["jd_text"] == "" and job["status"] == "listed" and job["prerank"] is None
    assert (job["role_profile"], job["language"], job["search_id"], job["posted_days"]) == (3, "de", 9, 4)
    assert db.card_flags_of(job) == ["promoted"]


def test_duplicates_are_skipped_by_source_url():
    assert listed(1) is True
    assert listed(1) is False
    db.insert_job("Other", "Acme", "Berlin", "jd", "https://www.linkedin.com/jobs/view/2/")
    assert listed(2) is False                                    # known as a full job
    assert db.count_by_status() == {"listed": 1, "new": 1}


def test_status_flow_listed_to_new_to_scored():
    listed(1)
    url = "https://www.linkedin.com/jobs/view/1/"
    assert db.get_jobs_by_status("new") == []
    assert db.complete_listed_job(url, "Full description") is True
    job = db.get_jobs_by_status("new")[0]
    assert job["status"] == "new" and job["jd_text"] == "Full description"
    assert db.complete_listed_job(url, "again") is False         # only listed jobs are completed
    db.save_score(job["id"], 7, "ok", None)
    assert db.get_jobs_by_status("scored")[0]["id"] == job["id"]


def test_listed_jobs_are_not_scored_and_not_in_review(fake_llm):
    listed(1)
    assert db.count_by_status().get("new", 0) == 0
    assert db.get_jobs_by_status("new") == [] and db.get_jobs_by_status("scored") == []


def test_unread_listed_is_best_rank_first_and_viewed_or_saved_stay_in():
    for n, flags in ((1, []), (2, ["viewed"]), (3, ["promoted"]), (4, ["saved", "promoted"]), (5, [])):
        listed(n, card_flags=flags)
    for n, rank in ((1, 3.0), (2, 2.5), (3, 7.5), (4, 2.0), (5, None)):
        if rank is not None:
            db.set_prerank(f"https://www.linkedin.com/jobs/view/{n}/", rank)
    titles = [j["title"] for j in db.get_unread_listed()]
    assert titles == ["Title 3", "Title 1", "Title 2", "Title 4", "Title 5"]     # unranked last, nothing skipped
    assert [j["title"] for j in db.get_unread_listed(limit=2)] == ["Title 3", "Title 1"]


def test_unread_listed_only_for_the_given_searches_and_never_for_rows_without_one():
    listed(1, search_id=1)
    listed(2, search_id=2)
    listed(3)                                                    # no search
    listed(4, search_id=99)                                      # its search was deleted
    assert [j["title"] for j in db.get_unread_listed([2])] == ["Title 2"]
    assert sorted(j["title"] for j in db.get_unread_listed([1, 2])) == ["Title 1", "Title 2"]
    assert db.get_unread_listed([]) == []
    assert len(db.get_unread_listed()) == 4                      # None = every listed job (for counting)


def test_complete_listed_job_refuses_an_empty_description():
    listed(1)
    url = "https://www.linkedin.com/jobs/view/1/"
    assert db.complete_listed_job(url, "") is False
    assert db.complete_listed_job(url, "   \n ") is False
    assert db.get_jobs_by_status("listed")[0]["jd_text"] == "" and db.get_jobs_by_status("new") == []


def test_old_database_gets_the_new_columns_on_init():
    paths.DB_PATH.unlink()
    conn = sqlite3.connect(paths.DB_PATH)
    conn.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, company TEXT, location TEXT,"
                 " jd_text TEXT, source_url TEXT UNIQUE, date_found TEXT, match_score INTEGER,"
                 " status TEXT DEFAULT 'new', cv_path TEXT, notes TEXT)")
    conn.execute("INSERT INTO jobs (title, source_url) VALUES ('Old', 'u')")
    conn.commit()
    conn.close()
    db.init_db()
    db.init_db()                                                 # idempotent
    with db._connect() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(jobs)")]
        assert {"posted_days", "card_flags", "prerank"} <= set(cols)
        assert c.execute("SELECT posted_days, card_flags, prerank, status FROM jobs").fetchone()[:] == (None, None, None, "new")


def test_update_search_url_marks_it_new_and_refuses_duplicates():
    db.insert_search("linkedin", 1, "https://www.linkedin.com/jobs/search/?keywords=a", "A", "en")
    db.insert_search("linkedin", 1, "https://www.linkedin.com/jobs/search/?keywords=b", "B", "en")
    a, b = db.get_all_searches()
    db.mark_searches_opened([a["id"]])
    assert db.update_search_url(a["id"], a["search_url"] + "&f_TPR=r604800") is True
    changed = [s for s in db.get_all_searches() if s["id"] == a["id"]][0]
    assert changed["search_url"].endswith("f_TPR=r604800") and changed["last_opened_at"] is None
    assert db.update_search_url(a["id"], b["search_url"]) is False


def test_start_over_and_delete_all_also_remove_listed_jobs():
    listed(1)
    assert db.delete_all_jobs() == 1


# --- stop flag --------------------------------------------------------------

def test_run_lock_blocks_a_second_run_while_the_first_lives(tmp_path):
    import subprocess, sys
    assert stopflag.lock_holder() is None
    assert stopflag.acquire_lock() is True and stopflag.lock_holder() == os.getpid()
    assert stopflag.acquire_lock() is True                       # our own lock is fine
    stopflag.release_lock()
    assert not stopflag.LOCK_FILE.exists()
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        stopflag.LOCK_FILE.write_text(str(other.pid), encoding="utf-8")
        assert stopflag.lock_holder() == other.pid
        assert stopflag.acquire_lock() is False                  # someone else lives behind the lock
        stopflag.release_lock()
        assert stopflag.LOCK_FILE.exists()                       # not ours: left alone
    finally:
        other.kill()
        other.wait()
    assert stopflag.lock_holder() is None                        # a dead holder is a stale lock
    assert stopflag.acquire_lock() is True
    stopflag.release_lock()


def test_lock_file_with_garbage_is_ignored():
    stopflag.LOCK_FILE.write_text("not a pid", encoding="utf-8")
    assert stopflag.lock_holder() is None and stopflag.acquire_lock() is True
    stopflag.release_lock()


def test_scrape_running_sees_the_lock_of_another_process(monkeypatch):
    assert common.scrape_running() is False
    monkeypatch.setattr(stopflag, "lock_holder", lambda: 4242)
    assert common.scrape_running() is True


def test_start_scrape_clears_a_stale_stop_flag_before_the_process_exists(monkeypatch):
    seen = {}
    def fake_start(module, args=None, log_path=None):
        seen["flag_at_start"] = stopflag.stop_requested()
        return object()
    monkeypatch.setattr(common, "start_module_logged", fake_start)
    stopflag.request_stop()
    common.start_scrape(["--top", "5"])
    assert seen == {"flag_at_start": False}
    common.SCRAPE_RUN["proc"] = None


def test_scrape_result_line():
    assert common.scrape_result("x") is None
    assert common.scrape_result("Result: listed=75 read=15 unread=27") == {
        "listed": 75, "read": 15, "unread": 27, "list_only": False}
    assert common.scrape_result("Result: listed=3 read=0 unread=3 list_only=1")["list_only"] is True


def test_stop_flag_roundtrip():
    assert not stopflag.stop_requested()
    stopflag.request_stop()
    assert stopflag.stop_requested() and stopflag.STOP_FILE.parent == paths.HOME
    stopflag.clear_stop()
    assert not stopflag.stop_requested()
    stopflag.clear_stop()                                        # clearing twice is fine


# --- Scrape page helpers ------------------------------------------------------

def test_eta_is_20_seconds_plus_7_per_job():
    assert common.scrape_eta_seconds(15) == 125 and common.scrape_eta_seconds(5) == 55
    assert common.format_eta(55) == "about 55 s" and common.format_eta(125) == "about 2 min"
    assert common.format_eta(common.scrape_eta_seconds(40)) == "about 5 min"


def test_progress_from_log_reads_the_last_progress_line():
    assert common.progress_from_log("") is None
    assert common.progress_from_log("Found 1 open tab(s).\n[LinkedIn] Scraping...") is None
    log = "Listing page 1/3\n  Page 1: 25 cards, 25 new\nListing page 2/3\n"
    assert common.progress_from_log(log) == {"phase": "list", "done": 1, "total": 3, "line": "Listing page 2/3"}
    log += "  Strategy...\nReading 1/15\n  + A @ B\nReading 7/15\n"
    assert common.progress_from_log(log) == {"phase": "read", "done": 7, "total": 15, "line": "Reading 7/15"}


def test_step_review_is_not_done_by_listed_or_new_jobs_alone():
    ok = [{"key": k, "ok": True} for k in ("ai_key", "master_cv", "role_profile", "search")]
    review = lambda counts: [s for s in common.step_states(ok, counts) if s["key"] == "review"][0]["done"]
    assert review({"listed": 5}) is False and review({"listed": 5, "new": 2}) is False
    assert review({"listed": 5, "scored": 1}) is True


def test_card_flags_of_survives_bad_json():
    assert db.card_flags_of({"card_flags": "not json"}) == [] and db.card_flags_of({}) == []
    assert db.card_flags_of({"card_flags": json.dumps(["viewed"])}) == ["viewed"]
