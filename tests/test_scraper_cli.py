"""Command line of the scraper: --top, --list-only, --ai-prerank, --read-listed; run lock; limits (no browser)."""
import os
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

from jobpilot import db, scraper, stopflag


@pytest.fixture(autouse=True)
def fresh_stats():
    scraper.STATS.update(listed=0, read=0, attempts=0)
    yield
    scraper.STATS.update(listed=0, read=0, attempts=0)


@pytest.fixture
def seen(monkeypatch):
    calls = {}
    monkeypatch.setattr(scraper, "scrape_open_tabs", lambda opts=None: calls.setdefault("opts", opts) and (0, 0))
    monkeypatch.setattr(scraper, "read_listed_jobs", lambda n: calls.setdefault("read", n) and 0)
    return calls


def run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["scraper", *argv])
    scraper.main()


def test_default_reads_the_top_15(monkeypatch, seen):
    run(monkeypatch)
    assert seen["opts"] == scraper.ScrapeOptions(top_n=15, ai_prerank=False)


def test_top_and_ai_prerank(monkeypatch, seen):
    run(monkeypatch, "--top", "25", "--ai-prerank")
    assert seen["opts"] == scraper.ScrapeOptions(top_n=25, ai_prerank=True)


def test_list_only_reads_no_details_and_says_so_in_the_result_line(monkeypatch, seen, capsys):
    run(monkeypatch, "--list-only", "--top", "30")
    assert seen["opts"].top_n == 0
    assert "Result: listed=0 read=0 unread=0 list_only=1" in capsys.readouterr().out


def test_result_line_counts_listed_and_read(monkeypatch, capsys):
    def fake(opts=None):
        scraper.STATS.update(listed=75, read=12)
        return 12, 3
    monkeypatch.setattr(scraper, "scrape_open_tabs", fake)
    run(monkeypatch)
    out = capsys.readouterr().out
    assert "Result: listed=75 read=12 unread=0" in out and "12 new jobs added, 3 duplicates skipped" in out


def test_read_listed_goes_to_its_own_function(monkeypatch, seen):
    run(monkeypatch, "--read-listed", "12")
    assert seen["read"] == 12 and "opts" not in seen


def test_main_leaves_a_stop_flag_alone_at_start_and_clears_it_at_the_end(monkeypatch):
    stopflag.request_stop()
    seen_flag = {}
    monkeypatch.setattr(scraper, "scrape_open_tabs",
                        lambda opts=None: seen_flag.setdefault("at_start", stopflag.stop_requested()) and (0, 0))
    run(monkeypatch)
    assert seen_flag["at_start"] is True                         # the app clears it before starting us, not we
    assert not stopflag.stop_requested()


def test_main_holds_the_lock_while_it_runs_and_releases_it_after(monkeypatch):
    held = {}
    monkeypatch.setattr(scraper, "scrape_open_tabs",
                        lambda opts=None: held.setdefault("pid", stopflag.lock_holder()) and (0, 0))
    run(monkeypatch)
    assert held["pid"] == os.getpid()
    assert not stopflag.LOCK_FILE.exists()


def test_main_releases_the_lock_when_the_run_crashes(monkeypatch):
    def boom(opts=None):
        raise RuntimeError("boom")
    monkeypatch.setattr(scraper, "scrape_open_tabs", boom)
    with pytest.raises(RuntimeError):
        run(monkeypatch)
    assert not stopflag.LOCK_FILE.exists()


def test_main_refuses_to_start_while_another_scrape_lives(monkeypatch, seen, capsys):
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        stopflag.LOCK_FILE.write_text(str(other.pid), encoding="utf-8")
        with pytest.raises(SystemExit) as exc:
            run(monkeypatch)
        assert exc.value.code == 1 and "already running" in capsys.readouterr().out
        assert "opts" not in seen
        assert stopflag.LOCK_FILE.read_text() == str(other.pid)  # the other run keeps its lock
    finally:
        other.kill()
        other.wait()


def test_read_listed_with_nothing_to_read_needs_no_browser(capsys):
    db.init_db()
    assert scraper.read_listed_jobs(15) == 0
    assert "No listed jobs" in capsys.readouterr().out


# --- Read next N: only searches that are open in a tab -----------------------------------

LI = "https://www.linkedin.com/jobs/search-results/?keywords={}&geoId=1"


def fake_browser(monkeypatch, tab_urls):
    pages = [MagicMock(url=u, **{"is_closed.return_value": False}) for u in tab_urls]
    pw = MagicMock()
    pw.chromium.connect_over_cdp.return_value.contexts = [MagicMock(pages=pages)]
    manager = MagicMock()
    manager.__enter__.return_value = pw
    monkeypatch.setattr(scraper, "sync_playwright", lambda: manager)
    monkeypatch.setattr(scraper, "_is_edge_running", lambda: True)
    monkeypatch.setattr(scraper, "_settle", lambda page, pause=2.0, **kw: None)
    monkeypatch.setattr(scraper.li, "BlockGuard", MagicMock())
    return pages


def add_search(keywords):
    db.insert_search("linkedin", 1, LI.format(keywords), keywords, "en")
    return [s for s in db.get_all_searches() if s["label"] == keywords][0]["id"]


def list_jobs(search_id, count, start=0):
    for n in range(start, start + count):
        url = f"https://www.linkedin.com/jobs/view/{search_id or 0}{n:03d}/"
        db.insert_listed_job(f"T{search_id}-{n}", "Acme", "Berlin", url, search_id=search_id)
        db.set_prerank(url, 10 - n)                              # job 0 of each search is its best


def test_read_listed_reads_only_jobs_of_open_searches_in_each_tab_and_takes_turns(monkeypatch):
    a, b, closed = add_search("a"), add_search("b"), add_search("closed")
    list_jobs(a, 3); list_jobs(b, 3); list_jobs(closed, 3); list_jobs(None, 2); list_jobs(777, 2)
    pages = fake_browser(monkeypatch, [LI.format("a") + "&f_TPR=r604800&currentJobId=5",   # filter and selection differ
                                       LI.format("b") + "&start=25", "https://example.com/other"])
    read = []
    monkeypatch.setattr(scraper, "_read_details",
                        lambda page, guard, url, jobs, page_start=None: read.append((page, [u for _, u in jobs])) or len(jobs))
    assert scraper.read_listed_jobs(4) == 4
    by_page = {pages.index(p): urls for p, urls in read}
    assert by_page == {0: [f"https://www.linkedin.com/jobs/view/{a}000/", f"https://www.linkedin.com/jobs/view/{a}001/"],
                       1: [f"https://www.linkedin.com/jobs/view/{b}000/", f"https://www.linkedin.com/jobs/view/{b}001/"]}


def test_read_listed_does_nothing_when_no_listed_search_is_open(monkeypatch, capsys):
    a = add_search("a")
    list_jobs(a, 2); list_jobs(None, 2)
    fake_browser(monkeypatch, [LI.format("other")])
    called = []
    monkeypatch.setattr(scraper, "_read_details", lambda *args, **kw: called.append(1) or 0)
    assert scraper.read_listed_jobs(5) == 0 and not called
    assert "None of the listed jobs belong to a search that is open" in capsys.readouterr().out


def test_open_search_ids_lists_active_searches_with_a_tab(monkeypatch):
    a, b = add_search("a"), add_search("b")
    db.toggle_search(b)                                          # inactive
    fake_browser(monkeypatch, [LI.format("a") + "&f_TPR=r604800", LI.format("b"), "https://example.com"])
    assert scraper.open_search_ids() == {a}
    monkeypatch.setattr(scraper, "_is_edge_running", lambda: False)
    assert scraper.open_search_ids() == set()


def test_strict_match_ignores_the_past_week_filter_but_never_guesses():
    searches = [{"id": 1, "search_url": LI.format("a")}, {"id": 2, "search_url": LI.format("b") + "&f_TPR=r604800"}]
    assert scraper._match_search(LI.format("a") + "&f_TPR=r604800", searches, strict=True)["id"] == 1
    assert scraper._match_search(LI.format("b") + "&currentJobId=9&start=25", searches, strict=True)["id"] == 2
    assert scraper._match_search(LI.format("c"), searches, strict=True) is None
    assert scraper._match_search(LI.format("c"), searches)["id"] == 1        # the loose match still guesses by path


# --- limits are per run ---------------------------------------------------------------

def test_reads_left_is_one_budget_for_all_tabs_capped_at_40():
    opts = scraper.ScrapeOptions(top_n=15)
    assert scraper._reads_left(opts) == 15
    scraper.STATS["attempts"] = 10
    assert scraper._reads_left(opts) == 5
    scraper.STATS["attempts"] = 15
    assert scraper._reads_left(opts) == 0
    scraper.STATS["attempts"] = 0
    assert scraper._reads_left(scraper.ScrapeOptions(top_n=500)) == scraper.li.MAX_NEW_JOBS
    assert scraper._reads_left(scraper.ScrapeOptions(top_n=0)) == 0


def test_next_unread_takes_the_best_of_each_search_in_turn():
    rows = {1: [{"id": "1a"}, {"id": "1b"}, {"id": "1c"}], 2: [{"id": "2a"}], 3: [{"id": "3a"}, {"id": "3b"}]}
    assert [r["id"] for r in scraper._next_unread(rows, 5)] == ["1a", "2a", "3a", "1b", "3b"]
    assert [r["id"] for r in scraper._next_unread(rows, 2)] == ["1a", "2a"]
