"""The find run (open, list, read, score) with a fake scraper and a fake AI. No browser."""
import json
import time
from unittest.mock import MagicMock

import pytest

from jobpilot import db, scraper, stopflag
from jobpilot.pipeline import find
from jobpilot.ui import common

GOOD = json.dumps({"score": 7, "reason": "fits", "role_profile": None, "matched": [], "missing": []})


def add_job(n: int) -> None:
    db.insert_job(f"Planner {n}", "Example GmbH", "Berlin", "Planning and reporting.", f"https://example.com/{n}")


def wait_for(condition, seconds: float = 5.0) -> None:
    deadline = time.time() + seconds
    while not condition():
        assert time.time() < deadline, "condition not reached"
        time.sleep(0.01)


def scored() -> int:
    return db.count_by_status().get("scored", 0)


@pytest.fixture
def fake_scraper(monkeypatch, fake_llm, master_cv, profiles):
    """Set fake_scraper.read to what the reading phase does; it gets the run's ScrapeOptions."""
    fake = MagicMock()
    fake.read = lambda opts: None
    monkeypatch.setattr(find, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(scraper, "open_missing_searches", lambda blocked: True)
    monkeypatch.setattr(scraper, "scrape_open_tabs", lambda opts: fake.read(opts))
    monkeypatch.setattr(scraper, "read_listed_jobs", fake.read_listed)
    fake.llm = fake_llm
    return fake


def test_scores_appear_while_reading_is_still_running(fake_scraper, capsys):
    add_job(0)                                            # older job: scored after the ones of this run
    fake_scraper.llm.answers += [GOOD] * 3

    def read(opts):
        add_job(1)
        wait_for(lambda: scored() == 1)                   # scored before the next job is read
        assert db.job_status_by_url("https://example.com/0") == "new"
        add_job(2)
        wait_for(lambda: scored() == 2)

    fake_scraper.read = read
    assert find.run(top_n=5) == 0
    out = capsys.readouterr().out
    assert scored() == 3
    assert "Scored 3/3" in out and "Find: listed=0 read=0 scored=3 errors=0 blocked=-" in out
    assert common.progress_from_log(out) == {"phase": "score", "done": 3, "total": 3, "line": "Scored 3/3",
                                             "scored": 3, "score_total": 3}
    assert stopflag.lock_holder() is None


def test_progress_keeps_the_reading_phase_and_adds_the_scores():
    log = "Listing page 1/3\nReading 4/10\nScored 2/5\n"
    assert common.progress_from_log(log) == {"phase": "read", "done": 4, "total": 10, "line": "Reading 4/10",
                                             "scored": 2, "score_total": 5}


def test_pause_between_ai_calls(fake_scraper, monkeypatch):
    called: list[float] = []
    generate = fake_scraper.llm.generate
    monkeypatch.setattr(fake_scraper.llm, "generate",
                        lambda *a, **kw: called.append(time.monotonic()) or generate(*a, **kw))
    monkeypatch.setattr(fake_scraper.llm, "min_interval", 0.2)
    fake_scraper.llm.answers += [GOOD] * 3
    fake_scraper.read = lambda opts: [add_job(n) for n in range(3)]
    find.run()
    assert len(called) == 3 and min(b - a for a, b in zip(called, called[1:])) >= 0.18


def test_three_errors_stop_scoring_but_not_reading(fake_scraper, capsys):
    fake_scraper.llm.answers += ["not json"] * 3

    def read(opts):
        for n in range(3):
            add_job(n)
        wait_for(lambda: not fake_scraper.llm.answers)
        add_job(3)

    fake_scraper.read = read
    assert find.run() == 0
    out = capsys.readouterr().out
    assert db.count_by_status() == {"new": 4} and len(fake_scraper.llm.prompts) == 3
    assert out.count("Scoring stopped after 3 AI errors") == 1 and out.count("AI error:") == 1
    assert "scored=0 errors=3" in out


def test_at_most_forty_scoring_calls(fake_scraper, monkeypatch):
    monkeypatch.setattr(find, "MAX_SCORES", 2)
    fake_scraper.llm.answers += [GOOD] * 2
    fake_scraper.read = lambda opts: [add_job(n) for n in range(4)]
    find.run()
    assert scored() == 2 and db.count_by_status()["new"] == 2


def test_stop_keeps_finished_work(fake_scraper, capsys):
    add_job(0)
    fake_scraper.llm.answers.append(GOOD)

    def read(opts):
        add_job(1)
        wait_for(lambda: scored() == 1)
        stopflag.request_stop()
        add_job(2)

    fake_scraper.read = read
    find.run()
    assert scored() == 1 and db.count_by_status()["new"] == 2
    assert "Stopped: you pressed Stop" in capsys.readouterr().out
    assert not stopflag.stop_requested()
    fake_scraper.read_listed.assert_not_called()


def test_a_stop_pressed_before_the_process_started_is_not_cleared_away(fake_scraper):
    stopflag.request_stop()                               # the app clears the flag BEFORE it starts a run
    add_job(0)
    find.run()
    assert scored() == 0 and fake_scraper.llm.prompts == []


def test_scraper_exception_still_ends_the_scorer(fake_scraper, capsys):
    fake_scraper.llm.answers.append(GOOD)

    def read(opts):
        add_job(1)
        raise RuntimeError("browser went away")

    fake_scraper.read = read
    assert find.run() == 1                                # returns: the scorer thread has ended
    out = capsys.readouterr().out
    assert "Reading stopped with an error: browser went away" in out and "scored=1" in out
    assert stopflag.lock_holder() is None


def test_blocked_sites_get_one_line_each(fake_scraper, capsys):
    fake_scraper.read = lambda opts: opts.blocked.update({"linkedin", "kariyer"})
    find.run()
    out = capsys.readouterr().out.splitlines()
    assert "Blocked: site=kariyer label=Kariyer.net" in out and "Blocked: site=linkedin label=LinkedIn" in out
    assert out[-1].endswith("blocked=kariyer,linkedin")


def test_listed_jobs_left_over_are_read_within_the_top_n(fake_scraper):
    db.insert_listed_job("Planner", "Example GmbH", "Berlin", "https://example.com/l")

    def read(opts):
        scraper.STATS["attempts"] = 2

    fake_scraper.read = read
    find.run(top_n=5)
    assert fake_scraper.read_listed.call_args.args == (3,)


def test_a_second_run_is_refused_while_one_is_active(fake_scraper, monkeypatch, capsys):
    stopflag.LOCK_FILE.write_text("4242", encoding="utf-8")
    monkeypatch.setattr(stopflag, "pid_alive", lambda pid: True)
    stopflag.request_stop()                               # belongs to the other run: leave it
    add_job(0)
    assert find.run() == 1
    assert "Another run is already active (process 4242)" in capsys.readouterr().out
    assert stopflag.stop_requested() and fake_scraper.llm.prompts == []


def test_stepstone_reads_only_the_top_n(monkeypatch, profiles):
    from jobpilot.portals import base as pbase, stepstone
    cards = [{"job_id": f"j{n}", "title": title, "company": "Example GmbH", "location": "Berlin", "age_text": "",
              "posted_days": None, "flags": [], "view_url": f"https://www.stepstone.de/stellenangebote--j{n}"}
             for n, title in enumerate(["Gardener", "Supply Chain Analyst", "Cook", "Operations Analyst"])]
    url = "https://www.stepstone.de/jobs/planner"
    page = MagicMock(url=url)
    page.title.return_value = "Jobs"
    page.evaluate.return_value = ""
    page.goto.return_value.status = 200
    monkeypatch.setattr(pbase, "pause", lambda: 0.0)
    monkeypatch.setattr(scraper, "_settle", lambda *a, **kw: None)
    monkeypatch.setattr(scraper, "_scroll_and_wait", lambda *a, **kw: None)
    monkeypatch.setattr(scraper, "_portal_read_cards", lambda portal, page: cards)
    monkeypatch.setattr(stepstone.PORTAL, "read_detail",
                        lambda page: {"job_id": "", "title": "", "company": "", "location": "", "description": "Text"})
    scraper.STATS.update(listed=0, read=0, attempts=0)
    added, _ = scraper._scrape_stepstone_tab(page, search_id=1, opts=scraper.ScrapeOptions(top_n=2))
    assert added == 2 and scraper.STATS == {"listed": 4, "read": 2, "attempts": 2}
    assert sorted(j["title"] for j in db.get_jobs_by_status("new")) == ["Operations Analyst", "Supply Chain Analyst"]
    assert len(db.get_unread_listed()) == 2
    assert [c.args[0] for c in page.goto.call_args_list][-1] == url         # back on the results page
