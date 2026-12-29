"""Browser end-to-end tests for the free JobPilot app (real Streamlit, real browser, demo AI).

Only what needs a real browser is here; the page logic is tested with AppTest in tests/test_*.py.
No test starts the scraper or a browser ("Find jobs", "Continue", "Read more", "Open the browser")."""
import json
from datetime import date, timedelta

import pytest
from docx import Document
from playwright.sync_api import expect

from e2e_helpers import (back_home, button, enter, expand, keyed, open_app, open_settings, press, reload,
                         select_option, settle, upload, wait_text)
from jobpilot import i18n, languages
from jobpilot.db import cv_hash

pytestmark = pytest.mark.e2e

NEW_CV = """# Sam Example

Bremen, Germany | +49 160 000 0000 | sam.example@example.com

## Professional Summary

Planner with four years of experience in production planning and reporting.
"""
JOB_TEXT = ("Senior Planner (m/w/d)\nExample Works GmbH, Hamburg. Full time.\n"
            "Your tasks: plan production runs, work with SAP, report to the plant manager.\n"
            "Your profile: degree in logistics, three years of experience.")


def set_status(app, job_id: int, status: str, score: int) -> None:
    app.execute("UPDATE jobs SET status=?, match_score=?, matched_keywords=?, missing_keywords=?, notes=? "
                "WHERE id=?", (status, score, json.dumps(["SAP"]), json.dumps(["Kubernetes"]), "Good fit", job_id))


def scored(app) -> None:
    """The three seeded jobs, scored 6, 9 and 3."""
    for job_id, score in ((1, 6), (2, 9), (3, 3)):
        set_status(app, job_id, "scored", score)


def applied(app, job_id: int, follow_up: date) -> None:
    set_status(app, job_id, "applied", 7)
    app.execute("UPDATE jobs SET follow_up_on=? WHERE id=?", (follow_up.isoformat(), job_id))
    app.execute("INSERT INTO job_events (job_id, status, at, note) VALUES (?, 'applied', NULL, '')", (job_id,))


def status_of(app, job_id: int) -> str:
    return app.query("SELECT status FROM jobs WHERE id=?", (job_id,))[0][0]


def job_ids(app) -> list[int]:
    return [r[0] for r in app.query("SELECT id FROM jobs ORDER BY id")]


def profile(app) -> dict:
    return {r["field_name"]: r["field_value"] for r in app.query("SELECT * FROM profile")}


def new_cv_file(tmp_path):
    path = tmp_path / "my_cv.md"
    path.write_text(NEW_CV, encoding="utf-8")
    return path


# --- the main page ---------------------------------------------------------------

def test_first_start_to_find_jobs(app_factory, page, tmp_path):
    app = app_factory(empty=True)
    open_app(page, app.url)
    find = keyed(page, "find_jobs").get_by_role("button")
    wait_text(page, "First add your CV, a job title and a place.")
    expect(find).to_be_disabled()

    upload(page, keyed(page, "home_cv_0"), new_cv_file(tmp_path))
    expect(keyed(page, "change_edit_you")).to_be_visible()                   # "You" folded to one line
    wait_text(page, "CV: my_cv.md")
    wait_text(page, "On your CVs: Sam Example, sam.example@example.com")
    assert profile(app)["location"] == "Bremen, Germany"

    wait_text(page, "Suggested from your CV.")                               # the demo AI, on its own
    titles = keyed(page, "home_roles").get_by_role("combobox")
    titles.fill("Planner")
    titles.press("Enter")
    settle(page)
    page.keyboard.press("Escape")
    enter(page, keyed(page, "home_place").get_by_role("textbox"), "Berlin")
    expect(find).to_be_enabled()
    assert "Planner" in [r[0] for r in app.query("SELECT name FROM role_profiles WHERE active=1")]
    assert app.query("SELECT * FROM searches WHERE active=1")


def test_cards_are_best_first_and_not_for_me_can_be_undone(app_factory, page):
    app = app_factory(prepare=scored)
    open_app(page, app.url)
    titles = page.locator(".jp-card .jp-title")
    expect(titles).to_have_count(2)                                          # the 3 is a weaker match
    assert titles.all_inner_texts() == ["Logistikanalyst/in (m/w/d)", "Supply Chain Analyst"]
    weak = keyed(page, "row_3")
    expect(weak).to_be_hidden()
    expand(page, "Weaker matches (1)")
    expect(weak).to_contain_text("Tedarik Zinciri Analisti")

    press(page, "no_2")
    wait_text(page, "Removed: Logistikanalyst/in (m/w/d)")
    expect(titles).to_have_count(1)
    assert status_of(app, 2) == "rejected"
    press(page, "undo_jobs_2")
    expect(titles).to_have_count(2)
    assert status_of(app, 2) == "scored"


def test_all_weaker_matches_can_be_removed_and_undone_step_by_step(app_factory, page):
    def prepare(a):
        for job_id, score in ((1, 2), (2, 9), (3, 3)):
            set_status(a, job_id, "scored", score)

    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    press(page, "no_2")
    expand(page, "Weaker matches (2)")
    press(page, "no_weak")
    wait_text(page, "Removed: 2 jobs · 1 more to undo")
    assert [status_of(app, i) for i in (1, 2, 3)] == ["rejected"] * 3
    expect(page.get_by_role("button", name="Undo")).to_have_count(1)

    page.get_by_role("button", name="Undo").click()
    wait_text(page, "Removed: Logistikanalyst/in (m/w/d)")
    assert [status_of(app, i) for i in (1, 2, 3)] == ["scored", "rejected", "scored"]
    press(page, "undo_jobs_2")
    expect(page.get_by_role("button", name="Undo")).to_have_count(0)
    assert status_of(app, 2) == "scored"


def create_and_download(page, tmp_path, job_id: int) -> list[str]:
    """"Create CV" on a card, then "Download CV". Returns the paragraphs of the saved Word file."""
    press(page, f"cv_{job_id}")
    download = keyed(page, f"dl_{job_id}").get_by_role("button", name="Download CV")
    expect(download).to_be_visible(timeout=120000)
    with page.expect_download() as info:
        download.click()
    out = tmp_path / info.value.suggested_filename
    assert "_CV_" in out.name and "tailored" not in out.name
    info.value.save_as(out)
    assert out.suffix == ".docx"
    return [p.text for p in Document(str(out)).paragraphs if p.text.strip()]


def test_create_cv_download_and_mark_applied(app_factory, page, tmp_path):
    app = app_factory(prepare=scored)
    open_app(page, app.url)
    text = "\n".join(create_and_download(page, tmp_path, 1))
    assert "Alex Demo" in text and "PROFESSIONAL EXPERIENCE" in text.upper()
    wait_text(page, "Check your CV before sending.")

    press(page, "applied_1")
    wait_text(page, "Moved to applied: Supply Chain Analyst")
    job = app.query("SELECT status, follow_up_on FROM jobs WHERE id=1")[0]
    assert tuple(job) == ("applied", (date.today() + timedelta(days=7)).isoformat())
    expand(page, "My applications (1)")
    expect(page.locator('[data-testid="stDataFrame"]')).to_contain_text(
        "Hafenlicht Logistics GmbH", timeout=60000)                          # the first table loads pandas


def test_german_cv_has_german_headings_and_closes_with_month_and_year(app_factory, page, tmp_path):
    app = app_factory(prepare=scored)
    open_app(page, app.url)
    paragraphs = create_and_download(page, tmp_path, 2)
    assert "BERUFSERFAHRUNG" in "\n".join(paragraphs).upper()
    today = date.today()
    assert paragraphs[-1] == f"Hamburg, {languages.get('de').months[today.month - 1]} {today.year}"


def test_due_follow_ups_are_shown_and_handled(app_factory, page):
    def prepare(a):
        for job_id in (1, 2):
            applied(a, job_id, date.today() - timedelta(days=1))

    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    wait_text(page, "Follow-ups due (2)")                                    # the section opened by itself

    press(page, "fu_done_1")
    wait_text(page, "Follow-ups due (1)")
    assert app.query("SELECT follow_up_on FROM jobs WHERE id=1")[0][0] > date.today().isoformat()
    press(page, "fu_interview_2")
    expect(page.get_by_text("Follow-ups due")).to_have_count(0)
    assert status_of(app, 2) == "interview"
    assert app.query("SELECT status FROM job_events WHERE job_id=2 ORDER BY id DESC LIMIT 1")[0][0] == "interview"


HTML_TITLE = "<img src=x onerror=alert(1)>Dev **bold** [click](javascript:alert(2))"


def test_scraped_titles_are_text_not_html_or_markdown(app_factory, page):
    def prepare(a):
        scored(a)                                   # job 1 card, job 3 weaker match
        set_status(a, 2, "approved", 9)             # ready to send
        a.execute("UPDATE jobs SET title=?, company=?", (HTML_TITLE, "<u>Acme</u>"))

    app = app_factory(prepare=prepare)
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    open_app(page, app.url)
    expand(page, "Weaker matches (1)")
    expand(page, "My applications (1)")

    for place in (page.locator(".jp-card"), keyed(page, "row_3"),
                  page.locator('[data-testid="stExpander"]').filter(has_text="My applications")):
        expect(place.first).to_contain_text(HTML_TITLE)
        expect(place.first).to_contain_text("<u>Acme</u>")
    press(page, "no_1")                             # the "Removed: <title>" line
    expect(page.get_by_text("Removed: " + HTML_TITLE)).to_be_visible()

    assert page.locator('img[src="x"], a[href^="javascript:"]').count() == 0
    assert page.locator('[data-testid="stMain"] u').count() == 0
    assert dialogs == [], f"a script ran in the page: {dialogs}"


def test_a_web_address_in_a_scraped_title_does_not_become_a_link(app_factory, page):
    def prepare(a):
        scored(a)
        a.execute("UPDATE jobs SET title='Dev https://evil.example.com www.evil.example.com' WHERE id=3")

    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    expand(page, "Weaker matches (1)")
    expect(keyed(page, "row_3")).to_contain_text("Dev https")
    assert keyed(page, "row_3").locator('a[href*="evil"]').count() == 0


def test_paste_a_job_adds_it_to_the_list(app, page):
    open_app(page, app.url)
    expand(page, "Add a job yourself")
    text = page.get_by_label("Text of the job posting", exact=True)
    text.fill(JOB_TEXT)
    press(page, "paste_btn_0")
    wait_text(page, "Added: Senior Planner (m/w/d)")
    row = app.query("SELECT * FROM jobs ORDER BY id DESC LIMIT 1")[0]
    assert (row["title"], row["status"]) == ("Senior Planner (m/w/d)", "new")
    assert row["source_url"].startswith("pasted://") and "plan production runs" in row["jd_text"]
    expect(page.locator(".jp-card .jp-title").filter(has_text="Senior Planner")).to_be_visible()


def test_new_cv_offers_to_score_again_and_scores_can_be_kept(app_factory, page, tmp_path):
    def prepare(a):
        scored(a)
        a.execute("UPDATE jobs SET scored_cv=?", (cv_hash((a.home / "master_cv.md").read_text(encoding="utf-8")),))

    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    expect(keyed(page, "score_again")).to_have_count(0)
    press(page, "change_edit_you")
    upload(page, keyed(page, "home_cv_0"), new_cv_file(tmp_path))
    wait_text(page, "You have a new CV. The scores of 3 jobs still belong to the old one.")
    expect(keyed(page, "score_again").get_by_role("button")).to_be_enabled()      # not clicked: a real run

    press(page, "keep_scores")
    expect(keyed(page, "score_again")).to_have_count(0)
    new_hash = cv_hash((app.home / "master_cv.md").read_text(encoding="utf-8"))
    assert {r[0] for r in app.query("SELECT scored_cv FROM jobs")} == {new_hash}
    assert not (app.home / "scrape.log").exists()


# --- Settings ----------------------------------------------------------------------

def test_contact_details_are_saved_and_typed_input_survives_the_main_page(app, page):
    open_app(page, app.url)
    open_settings(page)
    name = page.get_by_label("Full name", exact=True)
    name.fill("Sam Example")
    press(page, "save_contact")
    wait_text(page, "Your contact details are saved.")
    assert profile(app)["full_name"] == "Sam Example"
    reload(page)                                                  # still on Settings, a new session
    expect(name).to_have_value("Sam Example")

    enter(page, page.get_by_label("Location", exact=True), "Draft City")
    back_home(page)
    open_settings(page)
    expect(page.get_by_label("Location", exact=True)).to_have_value("Draft City")
    assert profile(app)["location"] == "Hamburg, Germany"         # leaving saved nothing


def test_own_search_link_can_be_added_and_deleted(app, page):
    url = "https://de.indeed.com/jobs?q=planner&l=Berlin"
    open_app(page, app.url)
    open_settings(page)
    expand(page, "Search links")
    page.get_by_label("Search link", exact=True).fill(url)
    press(page, "add_search_btn_0")
    wait_text(page, "Added: Indeed Supply Chain Analyst")
    sid, saved = app.query("SELECT id, search_url FROM searches")[0]
    assert saved == url
    press(page, f"del_{sid}")
    expect(keyed(page, f"del_{sid}")).to_have_count(0)
    assert app.query("SELECT * FROM searches") == []


def test_deleting_data_asks_first_and_keeps_what_it_promises(app_factory, page):
    def prepare(a):
        set_status(a, 2, "rejected", 3)
        a.execute("INSERT INTO searches (platform, role_profile, search_url, label, language, active) "
                  "VALUES ('linkedin', 2, 'https://example.com/s', 'S', 'en', 1)")

    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    open_settings(page)

    expand(page, "Your data")
    press(page, "manage_rejected")
    wait_text(page, "Delete every job you marked Not for me?")
    assert job_ids(app) == [1, 2, 3]
    press(page, "manage_yes_rejected")
    wait_text(page, "Deleted 1 job.")
    assert job_ids(app) == [1, 3]

    if not keyed(page, "manage_start_over").is_visible():
        expand(page, "Your data")
    press(page, "manage_start_over")
    wait_text(page, "Your CV, AI key, contact details and job titles are kept.")
    press(page, "manage_no_start_over")
    if not keyed(page, "manage_start_over").is_visible():
        expand(page, "Your data")
    assert job_ids(app) == [1, 3]
    press(page, "manage_start_over")
    press(page, "manage_yes_start_over")
    wait_text(page, "Started over.")
    assert job_ids(app) == [] and app.query("SELECT * FROM searches") == []
    assert len(app.query("SELECT * FROM role_profiles WHERE active=1")) == 2
    assert profile(app)["full_name"] == "Alex Demo" and (app.home / "master_cv.md").exists()


# --- the whole app -----------------------------------------------------------------

def test_german_changes_the_page_and_stays_after_a_reload(app, page):
    german = i18n.catalog("de")
    open_app(page, app.url)
    expect(button(page, "Find jobs")).to_be_visible()
    select_option(page, "Language", "Deutsch")
    for _ in range(2):
        expect(button(page, german["Find jobs"])).to_be_visible()
        expect(page.get_by_role("link", name=german["Settings"])).to_be_visible()
        reload(page)
    assert app.query("SELECT value FROM settings WHERE key='ui_language'")[0][0] == "de"


def test_quit_stops_the_server(app, page):
    open_app(page, app.url)
    press(page, "quit_jobpilot")
    keyed(page, "quit_yes").get_by_role("button").click()      # no settle: the server goes away
    wait_text(page, "JobPilot has stopped. You can close this tab.")
    app.proc.wait(timeout=15)
    dialog = page.get_by_text("Is Streamlit still running?")
    dialog.wait_for(state="attached", timeout=30000)
    expect(dialog).to_be_hidden()                              # it would cover the message


# --- Firefox and WebKit ------------------------------------------------------------

def test_smoke_in_another_browser(app_factory, other_page, tmp_path):
    page = other_page
    app = app_factory(prepare=scored)
    open_app(page, app.url)
    open_settings(page)
    wait_text(page, "Contact details")
    back_home(page)
    press(page, "change_edit_you")
    upload(page, keyed(page, "home_cv_0"), new_cv_file(tmp_path))
    wait_text(page, "CV: my_cv.md")
    assert "Sam Example" in (app.home / "master_cv.md").read_text(encoding="utf-8")
    text = "\n".join(create_and_download(page, tmp_path, 1))
    assert "Sam Example" in text
