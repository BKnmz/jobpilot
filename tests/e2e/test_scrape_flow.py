"""Offline browser test of the LinkedIn flow: list pass -> pre-rank -> details for the top jobs.

A real Playwright page is served hand-made fixture pages through page.route (three result pages
and one /jobs/view/ page), so URLs, navigation and clicks behave like the real thing. No network.
"""
import json

import pytest

from jobpilot import db, linkedin as li, scraper, stopflag
from linkedin_fixtures import age, result_page, view_page, SEP

pytestmark = pytest.mark.e2e

SEARCH_URL = "https://www.linkedin.com/jobs/search-results/?keywords=analyst&geoId=1&distance=25"

JOBS = {
    0: [
        dict(id="1001", title="Supply Chain Analyst (m/w/d)", company="Example GmbH", location="Berlin (Hybrid)",
             tail=[age("Posted 2 days ago", "2 days ago"), SEP, "<p>Promoted</p>"]),
        dict(id="1002", title="Gardener", company="Plain AG", location="Ulm",
             tail=["<p><span>1 connection works here</span></p>", age("Posted 3 weeks ago", "3 weeks ago")]),
        dict(id="1003", title="Logistics Planner", company="Seen GmbH", location="Bremen",
             tail=["<p>Viewed</p>"]),
    ],
    3: [
        dict(id="1004", title="Operations Analyst Reporting", company="Demo AG", location="Hamburg",
             tail=[age("Posted 1 day ago", "1 day ago"), SEP, "<p>Easy Apply</p>"]),
        dict(id="1005", title="Supply Chain Analyst Saved", company="Kept GmbH", location="Köln", tail=["<p>Saved</p>"]),
        dict(id="1006", title="Supply Chain Analyst (m/w/d)", company="Example GmbH", location="Berlin (Hybrid)",
             tail=[age("Posted 2 days ago", "2 days ago")]),
    ],
    6: [
        dict(id="1007", title="Warehouse Operations Lead", company="Lager SE", location="Kiel",
             tail=[age("Posted 4 days ago", "4 days ago"), SEP, "<p>Reposted 2 days ago</p>"]),
        dict(id="1002", title="Gardener", company="Plain AG", location="Ulm",
             tail=[age("Posted 3 weeks ago", "3 weeks ago")]),
    ],
}
DETAILS = {j["id"]: dict(title=j["title"], company=j["company"], meta=j["location"] + " · 2 days ago",
                         description=f"Description of job {j['id']}. SQL and reporting.")
           for page_jobs in JOBS.values() for j in page_jobs}
PAGES = {start: result_page(jobs, DETAILS) for start, jobs in JOBS.items()}


@pytest.fixture
def served(page, monkeypatch, profiles):
    """(3 cards per result page here, so start=3 and start=6 are pages 2 and 3.)
    The page on result page 1, LinkedIn served from the fixtures; returns the list of requested URLs."""
    requested: list[str] = []

    def handler(route):
        url = route.request.url
        requested.append(url)
        if "/jobs/view/" in url:
            body = view_page("Fallback Role", "Fallback AG", "Essen", "Read through the job page.")
        else:
            body = PAGES[li.get_start(url)]
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    page.route("https://www.linkedin.com/**", handler)
    scraper.STATS.update(listed=0, read=0, attempts=0)
    monkeypatch.setattr(li, "pause", lambda: 0.0)
    monkeypatch.setattr(li, "PAGE_SIZE", 3)                      # small pages: 3 cards fill one
    monkeypatch.setattr(scraper, "_settle", lambda page, pause=2.0, **kw: None)
    page.goto(SEARCH_URL)
    requested.clear()
    return requested


def run_new_layout(page, opts, search_url=SEARCH_URL):
    guard = li.BlockGuard(page)
    try:
        return scraper._scrape_new_layout(page, guard, search_url, 7, "en", 42, opts)
    finally:
        guard.close()


def jobs_by_id():
    with db._connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM jobs")]
    return {li.job_id_from_url(r["source_url"]): r for r in rows}


def test_list_only_pass_stores_listed_jobs_with_fields_and_prerank(page, served):
    added, known, seen = run_new_layout(page, scraper.ScrapeOptions(top_n=0))
    assert (added, known, seen) == (0, 0, 7)                      # 1002 appears twice: one job
    jobs = jobs_by_id()
    assert sorted(jobs) == ["1001", "1002", "1003", "1004", "1005", "1006", "1007"]
    assert {j["status"] for j in jobs.values()} == {"listed"}
    one = jobs["1001"]
    assert (one["title"], one["company"], one["location"]) == ("Supply Chain Analyst (m/w/d)", "Example GmbH", "Berlin (Hybrid)")
    assert one["jd_text"] == "" and one["source_url"] == li.view_url("1001")
    assert (one["search_id"], one["role_profile"], one["language"]) == (42, 7, "en")
    assert one["posted_days"] == 2 and json.loads(one["card_flags"]) == ["promoted"]
    assert jobs["1002"]["posted_days"] == 21 and json.loads(jobs["1002"]["card_flags"]) == []
    assert json.loads(jobs["1003"]["card_flags"]) == ["viewed"] and jobs["1003"]["posted_days"] is None
    assert json.loads(jobs["1007"]["card_flags"]) == ["reposted"]
    assert all(j["prerank"] is not None for j in jobs.values())
    rank = {i: j["prerank"] for i, j in jobs.items()}
    assert rank["1004"] > rank["1002"] and rank["1001"] > rank["1002"]           # profile match beats a gardener
    assert rank["1006"] < rank["1001"]                                           # same title and company: duplicate penalty
    pages_requested = [li.get_start(u) for u in served]
    assert pages_requested == [3, 6]                                             # page 1 was already open
    assert all("keywords=analyst" in u and "geoId=1" in u for u in served)       # other params are kept


def test_details_only_for_the_top_n_and_viewed_or_saved_cards_are_still_candidates(page, served):
    added, known, seen = run_new_layout(page, scraper.ScrapeOptions(top_n=3))
    assert added == 3 and scraper.STATS["attempts"] == 3
    jobs = jobs_by_id()
    expected = sorted(jobs, key=lambda i: -jobs[i]["prerank"])[:3]
    assert sorted(i for i, j in jobs.items() if j["status"] == "new") == sorted(expected)
    for i in expected:
        assert jobs[i]["jd_text"] == f"Description of job {i}. SQL and reporting."
    assert sorted(j["source_url"] for j in db.get_unread_listed()) == sorted(
        li.view_url(i) for i in jobs if i not in expected)
    assert db.count_by_status() == {"new": 3, "listed": 4}
    # viewed and saved cards only lose a little rank (0.5) against an otherwise identical card
    same = {"job_id": "x", "title": "Logistics Planner", "company": "Seen GmbH", "location": "Bremen",
            "posted_days": None, "flags": []}
    from jobpilot import prerank
    clean = prerank.rank_cards([same], db.get_role_profiles())["x"]
    assert clean - jobs["1003"]["prerank"] == pytest.approx(0.5)


def test_viewed_and_saved_cards_are_read_when_they_rank_in_the_top(page, served):
    added, _, _ = run_new_layout(page, scraper.ScrapeOptions(top_n=7))
    assert added == 7
    jobs = jobs_by_id()
    assert jobs["1003"]["status"] == "new" and jobs["1005"]["status"] == "new"
    assert jobs["1003"]["jd_text"].startswith("Description of job 1003")


def test_the_read_budget_is_per_run_not_per_tab(page, served):
    scraper.STATS["attempts"] = 14                                # an earlier tab of this run read 14 of 15
    added, _, _ = run_new_layout(page, scraper.ScrapeOptions(top_n=15))
    assert added == 1 and scraper.STATS["attempts"] == 15
    scraper.STATS["attempts"] = 15
    assert scraper._reads_left(scraper.ScrapeOptions(top_n=15)) == 0


def test_stop_during_the_list_pass_still_ranks_and_counts_the_stored_rows(page, served, monkeypatch):
    calls = []

    def stop_after_page_one():
        calls.append(1)
        stopflag.request_stop()                                   # pressed while page 1 was listed
        return 0.0

    monkeypatch.setattr(li, "pause", stop_after_page_one)
    with pytest.raises(scraper.ScrapeStopped):
        run_new_layout(page, scraper.ScrapeOptions(top_n=5))
    jobs = jobs_by_id()
    assert sorted(jobs) == ["1001", "1002", "1003"]               # page 1 only
    assert all(j["status"] == "listed" and j["prerank"] is not None for j in jobs.values())
    assert scraper.STATS["listed"] == 3 and scraper.STATS["read"] == 0


def test_listed_job_reads_through_its_view_page_when_the_card_is_gone(page, served):
    run_new_layout(page, scraper.ScrapeOptions(top_n=0))
    guard = li.BlockGuard(page)
    try:                                                         # 1099 is on no result page
        db.insert_listed_job("Ghost Role", "Ghost AG", "Nowhere", li.view_url("1099"), search_id=42)
        read = scraper._read_details(page, guard, SEARCH_URL, [("1099", li.view_url("1099"))])
    finally:
        guard.close()
    assert read == 1
    job = jobs_by_id()["1099"]
    assert job["status"] == "new" and job["jd_text"] == "Read through the job page."
    assert any("/jobs/view/1099/" in u for u in served)


def test_stop_flag_stops_between_jobs_and_keeps_what_was_read(page, served, monkeypatch):
    real_read_card = scraper._read_card

    def read_then_stop(page, job_id):
        data = real_read_card(page, job_id)
        stopflag.request_stop()                                  # the Stop button, pressed during the first job
        return data

    monkeypatch.setattr(scraper, "_read_card", read_then_stop)
    with pytest.raises(scraper.ScrapeStopped):
        run_new_layout(page, scraper.ScrapeOptions(top_n=4))
    jobs = jobs_by_id()
    assert sum(1 for j in jobs.values() if j["status"] == "new") == 1       # that job was kept, the next one not started
    assert sum(1 for j in jobs.values() if j["status"] == "listed") == 6
    assert scraper.STATS["read"] == 1 and scraper.STATS["attempts"] == 1


def test_stop_flag_set_before_the_run_stops_it_at_once(page, served):
    stopflag.request_stop()
    with pytest.raises(scraper.ScrapeStopped):
        run_new_layout(page, scraper.ScrapeOptions(top_n=3))
    assert db.count_by_status() == {}


def test_block_page_stops_the_list_pass_and_stores_nothing(page, monkeypatch):
    page.route("https://www.linkedin.com/**", lambda route: route.fulfill(
        status=200, content_type="text/html",
        body="<html><head><title>Security Verification | LinkedIn</title></head><body>"
             "Let's do a quick security check</body></html>"))
    page.goto(SEARCH_URL)
    with pytest.raises(li.LinkedInBlocked):
        run_new_layout(page, scraper.ScrapeOptions(top_n=3))
    assert db.count_by_status() == {}


def test_http_429_is_a_block(page, monkeypatch, profiles):
    page.route("https://www.linkedin.com/**", lambda route: route.fulfill(status=429, body="slow down"))
    guard = li.BlockGuard(page)
    page.goto(SEARCH_URL)
    with pytest.raises(li.LinkedInBlocked):
        guard.check(deep=False)
    guard.close()
