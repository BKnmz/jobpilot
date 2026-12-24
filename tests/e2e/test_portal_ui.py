"""Browser tests of the portal picker (2 Searches) and of "Paste a job" / "Add the job from my open tab(s)"
(3 Scrape), on a real Streamlit server with the demo AI. No portal site is contacted."""
import socket

import pytest
from playwright.sync_api import expect

from e2e_helpers import click, open_app, settle, tab, text_of, wait_text

pytestmark = pytest.mark.e2e

WEEK = "Only jobs posted in the past week"
JOB_TEXT = ("Senior Planner (m/w/d)\nExample Works GmbH, Hamburg. Full time.\n"
            "Your tasks: plan production runs, work with SAP, report to the plant manager.\n"
            "Your profile: degree in logistics, three years of experience.")


def panel(page):
    return page.locator('[data-testid="stMain"]')


def pick(page, label: str, option: str) -> None:
    panel(page).get_by_label(label, exact=True).first.click()
    page.get_by_role("option", name=option, exact=True).click()
    settle(page)


def jobs(app):
    return [dict(r) for r in app.query("SELECT * FROM jobs ORDER BY id")]


def browser_is_open() -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", 9222)) == 0


# ---------------------------------------------------------------------------
# 2 Searches: portal picker
# ---------------------------------------------------------------------------

def test_portal_picker_lists_the_five_portals_with_examples(app, page):
    open_app(page, app.url)
    tab(page, "2 Searches")
    p = panel(page)
    p.get_by_label("Platform", exact=True).first.click()
    names = [o.strip() for o in page.get_by_role("option").all_inner_texts()]
    assert names == ["LinkedIn", "Indeed", "StepStone", "Kariyer.net", "InfoJobs"]
    page.get_by_role("option", name="Indeed", exact=True).click()
    settle(page)
    wait_text(page, "copy the whole address from the address bar of your browser")
    p.get_by_text("Example Indeed search URLs").click()
    body = text_of(page)
    for example in ("https://de.indeed.com/jobs?q=project+manager&l=Berlin", "https://es.indeed.com/jobs?q=project+manager&l=Madrid"):
        assert example in body
    assert "Germany" in body and "Turkey" in body


def test_adding_an_indeed_search_with_the_past_week_filter(app, page):
    open_app(page, app.url)
    tab(page, "2 Searches")
    p = panel(page)
    p.get_by_label("Label", exact=True).fill("Indeed Planner Berlin")
    pick(page, "Platform", "Indeed")
    p.get_by_label("Search URL").fill("https://de.indeed.com/jobs?q=planner&l=Berlin")
    p.get_by_text(WEEK).first.click()                                   # the toggle exists for Indeed
    click(page, "Add Search")
    wait_text(page, "Added: Indeed Planner Berlin")
    row = app.query("SELECT * FROM searches")[0]
    assert row["platform"] == "indeed" and row["search_url"] == "https://de.indeed.com/jobs?q=planner&l=Berlin&fromage=7"
    # the toggle of the saved search works too
    p.get_by_text(WEEK).first.click()
    settle(page)
    wait_text(page, "past-week filter off")
    assert app.query("SELECT search_url FROM searches")[0][0] == "https://de.indeed.com/jobs?q=planner&l=Berlin"


def test_the_link_decides_the_platform_and_other_portals_have_no_week_toggle(app, page):
    open_app(page, app.url)
    tab(page, "2 Searches")
    p = panel(page)
    p.get_by_label("Label", exact=True).fill("Info planner")
    p.get_by_label("Search URL").fill("https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword=planner")
    click(page, "Add Search")
    wait_text(page, "platform set to InfoJobs from the link")
    assert app.query("SELECT platform FROM searches")[0][0] == "infojobs"
    assert WEEK not in text_of(page).split("Add a new search")[0]       # no week toggle on the InfoJobs row
    pick(page, "Platform", "Kariyer.net")
    assert WEEK not in text_of(page).split("Add a new search")[1]


# ---------------------------------------------------------------------------
# 3 Scrape: Paste a job
# ---------------------------------------------------------------------------

def test_paste_a_job_with_text_adds_a_new_job_and_clears_the_form(app, page):
    open_app(page, app.url)
    tab(page, "3 Scrape")
    p = panel(page)
    expect(p.get_by_role("button", name="➕ Add the job from my open tab(s)")).to_be_visible()
    p.get_by_label("Link of the job (optional)").fill("https://careers.example.org/jobs/42?utm_source=x")
    p.get_by_label("Text of the job posting").fill(JOB_TEXT)
    click(page, "Add this job")
    wait_text(page, "Added: Senior Planner (m/w/d) at Demo Company GmbH")
    row = jobs(app)[-1]
    assert (row["title"], row["status"], row["language"]) == ("Senior Planner (m/w/d)", "new", "en")
    assert row["source_url"] == "https://careers.example.org/jobs/42"
    assert "plan production runs" in row["jd_text"]
    assert p.get_by_label("Text of the job posting").input_value() == ""          # the form is empty again

    p.get_by_label("Link of the job (optional)").fill("https://careers.example.org/jobs/42")
    p.get_by_label("Text of the job posting").fill(JOB_TEXT)
    click(page, "Add this job")
    wait_text(page, "That job is already in your list.")
    assert len(app.query("SELECT id FROM jobs WHERE source_url='https://careers.example.org/jobs/42'")) == 1

    tab(page, "4 Review & Score")                                                 # the new job waits to be scored
    new_jobs = len(app.query("SELECT id FROM jobs WHERE status='new'"))
    wait_text(page, f"{new_jobs} unscored job(s)")                                # includes the pasted one


def test_paste_a_job_without_a_link_uses_a_text_key(app, page):
    open_app(page, app.url)
    tab(page, "3 Scrape")
    panel(page).get_by_label("Text of the job posting").fill(JOB_TEXT)
    click(page, "Add this job")
    wait_text(page, "Added: Senior Planner (m/w/d)")
    assert jobs(app)[-1]["source_url"].startswith("pasted://")


def test_paste_a_job_validation_messages(app, page):
    open_app(page, app.url)
    tab(page, "3 Scrape")
    p = panel(page)
    click(page, "Add this job")
    wait_text(page, "Paste the link of the job, or its text.")
    p.get_by_label("Link of the job (optional)").fill("ftp://x")
    click(page, "Add this job")
    wait_text(page, "The link must start with http:// or https://")
    p.get_by_label("Link of the job (optional)").fill("https://careers.example.org/jobs/1")
    p.get_by_label("Text of the job posting").fill("too short")
    click(page, "Add this job")
    wait_text(page, "The text is too short to be a job posting.")
    assert jobs(app) == [] or all("careers.example.org/jobs/1" not in j["source_url"] for j in jobs(app))


@pytest.mark.skipif(browser_is_open(), reason="a browser with remote debugging is open on port 9222")
def test_a_link_alone_needs_the_browser_else_it_asks_for_the_text(app, page):
    open_app(page, app.url)
    tab(page, "3 Scrape")
    panel(page).get_by_label("Link of the job (optional)").fill("https://careers.example.org/jobs/7")
    click(page, "Add this job")
    wait_text(page, "No browser is open.")
    assert "paste the text of the job as well" in text_of(page)
    assert not [j for j in jobs(app) if "careers.example.org" in j["source_url"]]


@pytest.mark.skipif(browser_is_open(), reason="a browser with remote debugging is open on port 9222")
def test_add_open_tabs_without_a_browser_says_what_to_do(app, page):
    open_app(page, app.url)
    tab(page, "3 Scrape")
    click(page, "➕ Add the job from my open tab(s)")
    wait_text(page, "No open tab to offer.")                       # nothing was read or sent anywhere
    assert "Read the selected tabs" not in text_of(page)
