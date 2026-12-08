"""Browser tests of the Scrape and Searches pages for the list pass flow (real Streamlit, demo AI)."""
import json

import pytest
from playwright.sync_api import expect

from e2e_helpers import click, open_app, settle, tab, text_of, wait_text

pytestmark = pytest.mark.e2e

WEEK = "Only jobs posted in the past week"
LI_URL = "https://www.linkedin.com/jobs/search-results/?keywords=analyst&geoId=1"


def panel(page):
    return page.locator('[data-testid="stMain"]')


def _listed_jobs(app):
    """Job 1 scored, job 2 listed, job 3 listed (viewed on LinkedIn), plus one more listed card."""
    app.execute("UPDATE jobs SET status='scored', match_score=8, matched_keywords='[]', missing_keywords='[]' WHERE id=1")
    app.execute("UPDATE jobs SET status='listed', jd_text='', prerank=5.5, card_flags='[]' WHERE id=2")
    app.execute("UPDATE jobs SET status='listed', jd_text='', prerank=9.9, card_flags=? WHERE id=3",
                (json.dumps(["viewed"]),))
    app.execute("INSERT INTO jobs (title, company, location, jd_text, source_url, status, prerank, card_flags) "
                "VALUES ('Listed Only Planner', 'Cardco', 'Ulm', '', 'https://example.com/listed', 'listed', 7.0, '[]')")


def test_scrape_page_slider_eta_and_tips(app, page):
    open_app(page, app.url)
    tab(page, "3 Scrape")
    expect(panel(page).get_by_text("Read details for the top N jobs")).to_be_visible()
    slider = panel(page).get_by_role("slider")
    assert slider.input_value() == "15"
    assert slider.get_attribute("min") == "5" and slider.get_attribute("max") == "40"
    wait_text(page, "Estimated time: about 2 min (20 s listing + 15 × 7 s reading).")
    assert not panel(page).get_by_role("checkbox", name="Use AI to pre-rank").is_checked()          # AI pre-rank is off by default
    assert "posted in the past week" in text_of(page) and "2 Searches" in text_of(page)

    slider.focus()
    slider.press("Home")
    settle(page)
    wait_text(page, "Estimated time: about 55 s (20 s listing + 5 × 7 s reading).")
    slider.press("End")
    settle(page)
    wait_text(page, "Estimated time: about 5 min (20 s listing + 40 × 7 s reading).")


def test_slider_value_survives_a_visit_to_another_page(app, page):
    open_app(page, app.url)
    tab(page, "3 Scrape")
    slider = panel(page).get_by_role("slider")
    slider.focus()
    slider.press("Home")
    settle(page)
    tab(page, "Stats")
    tab(page, "3 Scrape")
    assert panel(page).get_by_role("slider").input_value() == "5"


def test_listed_jobs_are_hidden_from_review_and_counted_on_scrape(app_factory, page):
    app = app_factory(prepare=_listed_jobs)
    open_app(page, app.url)

    tab(page, "4 Review & Score")
    wait_text(page, "1 scored job(s) awaiting your decision")
    body = text_of(page)
    assert "Listed Only Planner" not in body and "Logistikanalyst" not in body and "Tedarik Zinciri" not in body
    assert "unscored job(s)" not in body                       # listed jobs are not "new": nothing to score yet
    expect(page.get_by_role("button", name="✅ Approve")).to_have_count(1)

    tab(page, "3 Scrape")
    # No browser is open here, so no listed job can be read: no count and no button, only a hint.
    wait_text(page, "Some listed jobs are waiting to be read.")
    assert "more jobs listed but not read yet" not in text_of(page)
    expect(page.get_by_role("button", name="Read details for next", exact=False)).to_have_count(0)
    assert "Listed Only Planner" not in text_of(page)

    tab(page, "Stats")
    wait_text(page, "Listed")


def test_scrape_run_shows_the_log_and_never_blocks_the_page(app, page):
    """No browser is open, so the scraper says so; the page runs it in the background and shows the log."""
    open_app(page, app.url)
    tab(page, "3 Scrape")
    page.get_by_role("button", name="⚡ Ready to Scrape").click()
    wait_text(page, "Edge is not running with remote debugging.", timeout=60000)
    settle(page)
    expect(page.get_by_role("button", name="⚡ Ready to Scrape")).to_be_enabled()
    assert not app.query("SELECT * FROM jobs WHERE status='listed'")


def test_past_week_toggle_sets_and_removes_the_filter(app_factory, page):
    def prepare(a):
        a.execute("INSERT INTO searches (platform, role_profile, search_url, label, language, active, last_opened_at) "
                  "VALUES ('linkedin', 2, ?, 'Analyst search', 'en', 1, '2026-01-01T00:00:00')", (LI_URL,))
    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    tab(page, "2 Searches")
    row_toggle = panel(page).get_by_text(WEEK).first
    row_toggle.click()
    settle(page)
    row = app.query("SELECT * FROM searches")[0]
    assert row["search_url"] == LI_URL + "&f_TPR=r604800" and row["last_opened_at"] is None   # opens again with the filter
    wait_text(page, "past-week filter on")
    panel(page).get_by_text(WEEK).first.click()
    settle(page)
    assert app.query("SELECT search_url FROM searches")[0]["search_url"] == LI_URL
    wait_text(page, "past-week filter off")


def test_add_search_with_the_past_week_toggle(app, page):
    open_app(page, app.url)
    tab(page, "2 Searches")
    p = panel(page)
    p.get_by_label("Label", exact=True).fill("Fresh jobs")
    p.get_by_label("Search URL").fill(LI_URL)
    p.get_by_text(WEEK).click()
    click(page, "Add Search")
    wait_text(page, "Fresh jobs")
    assert app.query("SELECT search_url FROM searches")[0]["search_url"] == LI_URL + "&f_TPR=r604800"
