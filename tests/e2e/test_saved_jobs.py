"""Offline browser test of the saved-jobs list: all pages are listed, then the jobs are read.

The fixture copies the structure of /jobs-tracker/?stage=saved (two links per row, the second is Apply;
pages change with a button, not with the address). Made-up jobs, no network.
"""
import pytest

from jobpilot import db, linkedin as li, scraper
from linkedin_fixtures import view_page

pytestmark = pytest.mark.e2e

SAVED_URL = "https://www.linkedin.com/jobs-tracker/?stage=saved"
LIST_PAGE = """<html><head><title>Job tracker | LinkedIn</title></head><body><main id="workspace"><section></section>
<button data-testid="pagination-controls-next-button-visible" type="button">Next</button></main><script>
window.forbidden = 0;
const all = [...Array(%d).keys()].map(i => 2001 + i), size = 10;
let n = 0;
const row = id => `<div><button componentkey="opportunityTrackerOverflowMenuButton_card_${id}" onclick="forbidden++">...</button>
  <a href="https://www.linkedin.com/jobs/view/${id}/" onclick="forbidden++"><div><figure aria-hidden="true"></figure>` +
  (id %% 2 ? `<p>Sample Planner ${id}</p>` : `<p><span>Sample Planner ${id} (Verified job)</span><span aria-hidden="true">Sample Planner ${id}</span></p>`) +
  `<p>Example GmbH · Berlin (Hybrid)</p><p>Posted 3d ago</p></div></a>
  <a href="https://www.linkedin.com/jobs/view/${id}/" aria-label="Apply to Sample Planner" onclick="forbidden++"><span>Apply</span></a></div>`;
const next = document.querySelector('[data-testid^="pagination"]');
const draw = () => { document.querySelector('section').innerHTML = all.slice(n * size, (n + 1) * size).map(row).join('');
  if ((n + 1) * size >= all.length) next.remove(); };
next.onclick = () => { n++; document.querySelector('section').innerHTML = ''; setTimeout(draw, 300); };
draw();
</script></body></html>"""


@pytest.fixture
def saved(page, monkeypatch, profiles):
    """Open a saved list of `count` jobs; returns the addresses of the job pages that were opened."""
    def start(count):
        opened = []

        def handler(route):
            url = route.request.url
            if "/jobs/view/" in url:
                opened.append(li.job_id_from_url(url))
                body = view_page("Sample Planner", "Example GmbH", "Berlin", "Plan the samples.")
            else:
                body = LIST_PAGE % count
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

        page.route("https://www.linkedin.com/**", handler)
        page.goto(SAVED_URL)
        return opened

    scraper.STATS.update(listed=0, read=0, attempts=0)
    monkeypatch.setattr(li, "pause", lambda: 0.0)
    monkeypatch.setattr(scraper, "_settle", lambda page, pause=2.0, **kw: None)
    return start


def test_every_page_is_listed_and_only_the_next_button_is_clicked(page, saved):
    opened = saved(23)
    added, _ = scraper._scrape_linkedin_tab(page, 7, "en", 42, scraper.ScrapeOptions(top_n=0))
    jobs = db.get_jobs_by_status("listed")
    assert added == 0 and len(jobs) == 23 and opened == []
    assert {(j["company"], j["location"], j["posted_days"], j["search_id"]) for j in jobs} == {("Example GmbH", "Berlin (Hybrid)", 3, 42)}
    assert sorted(j["title"] for j in jobs) == [f"Sample Planner {i}" for i in range(2001, 2024)]
    assert page.evaluate("forbidden") == 0                       # not a job, a menu or Apply


def test_a_run_reads_up_to_its_limit_and_the_next_run_goes_on(page, saved, monkeypatch):
    monkeypatch.setattr(li, "MAX_NEW_JOBS", 8)
    opened = saved(12)
    db.insert_listed_job("Not saved", "Other AG", "Ulm", li.view_url("999"), search_id=42)
    added, _ = scraper._scrape_linkedin_tab(page, 7, "en", 42, scraper.ScrapeOptions(top_n=3))
    assert added == 8 and len(set(opened)) == 8                  # more than top_n: the user chose these jobs
    scraper.STATS.update(listed=0, read=0, attempts=0)
    added, _ = scraper._scrape_linkedin_tab(page, 7, "en", 42, scraper.ScrapeOptions(top_n=3))
    assert added == 4 and len(set(opened)) == 12
    assert [j["title"] for j in db.get_jobs_by_status("listed")] == ["Not saved"]
