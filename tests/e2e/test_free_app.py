"""Browser end-to-end tests for the free JobPilot app (real Streamlit, real browser, demo AI)."""
import json
from pathlib import Path

import pytest
from docx import Document
from playwright.sync_api import expect

from e2e_helpers import click, nav_labels, open_app, settle, tab, text_of, wait_text

pytestmark = pytest.mark.e2e

PAGES = ["1 Setup", "2 Searches", "3 Scrape", "4 Review & Score", "5 Approved & Applied", "Stats"]


def panel(page):
    """The page content (everything below the top menu)."""
    return page.locator('[data-testid="stMain"]')


def set_status(app, job_id: int, status: str, score: int | None = None) -> None:
    app.execute("UPDATE jobs SET status=?, match_score=?, matched_keywords=?, missing_keywords=? WHERE id=?",
                (status, score, json.dumps(["SAP", "Power BI"]), json.dumps(["Kubernetes"]), job_id))


def select_option(page, label: str, option: str, scope=None) -> None:
    """Pick an option in a Streamlit selectbox by its label."""
    scope = scope or page
    scope.get_by_label(label, exact=True).first.click()
    page.get_by_role("option", name=option, exact=True).click()
    settle(page)


def read_docx_text(path) -> str:
    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs)


# 1 ---------------------------------------------------------------------------

def test_app_loads_with_six_pages(app, page):
    open_app(page, app.url)
    assert nav_labels(page) == PAGES
    assert page.locator(".brand-badge").inner_text().strip() == "Free"
    assert page.locator("img.brand-logo").count() == 1           # logo in the header
    # top bar: tip link and Quit sit above the banner
    top = page.get_by_role("link", name="Buy me a coffee").first
    assert top.get_attribute("href") == "https://ko-fi.com/consultbknmz"
    quit_box = page.get_by_role("button", name="Quit JobPilot").bounding_box()
    banner_box = page.locator(".brand-header").bounding_box()
    assert quit_box["y"] + quit_box["height"] <= banner_box["y"]
    assert quit_box["x"] > 700                                    # right-aligned
    kofi = page.locator('.jp-footer a[href="https://ko-fi.com/consultbknmz"]')
    assert kofi.count() == 1
    # header counters reflect the 3 seeded jobs
    assert "NEW" in page.locator(".stat-row").inner_text().upper()
    assert page.locator(".stat-pill").first.inner_text().split()[0] == "3"


# 1b --------------------------------------------------------------------------

def test_stepper_and_next_buttons_walk_through_the_steps(app, page):
    open_app(page, app.url)
    steps = page.locator(".stepper .st-step")
    expect(steps).to_have_count(5)
    texts = [t.strip() for t in steps.all_inner_texts()]
    assert texts[0].startswith("●") and "1 Setup" in texts[0]       # first step not done
    assert texts[2].startswith("✓")                                  # 3 jobs were scraped
    assert texts[1].startswith("○") and texts[4].startswith("○")
    assert "Add a job search" in text_of(page)                       # the one place for what is missing
    assert "Set up your AI key and your CV" in text_of(page)          # plain sentence on the page

    # Steps 1-4 end with a Next button; step 5 and Stats do not
    for name, target in (("1 Setup", "Next: Step 2 – Searches →"), ("2 Searches", "Next: Step 3 – Scrape →"),
                         ("3 Scrape", "Next: Step 4 – Review & Score →"),
                         ("4 Review & Score", "Next: Step 5 – Approved & Applied →")):
        tab(page, name)
        click(page, target)
        assert page.locator(".stepper .st-viewing").inner_text().strip().endswith(target.split("– ")[1][:-2])
    assert page.get_by_role("button", name="Next:").count() == 0
    tab(page, "Stats")
    assert page.get_by_role("button", name="Next:").count() == 0


def test_stepper_marks_progress(app_factory, page):
    def prepare(a):
        a.execute("INSERT INTO searches (platform, role_profile, search_url, label, language, active) "
                  "VALUES ('linkedin', 2, 'https://example.com/s', 'S', 'en', 1)")
        a.execute("DELETE FROM profile")
        set_status(a, 1, "scored", 7)
        set_status(a, 2, "approved", 7)

    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    steps = [t.strip() for t in page.locator(".stepper .st-step").all_inner_texts()]
    assert steps[1].startswith("✓") and steps[2].startswith("✓") and steps[3].startswith("✓")
    assert steps[4].startswith("✓")
    assert steps[0].startswith("●")                                  # the sample CV is still in place


def test_quit_button_stops_the_server(app, page):
    open_app(page, app.url)
    page.get_by_role("button", name="Quit JobPilot").click()
    wait_text(page, "JobPilot has stopped. You can close this tab.")
    app.proc.wait(timeout=15)                                        # the server process ends
    assert app.proc.returncode is not None


# 2 ---------------------------------------------------------------------------

def test_settings_provider_contact_profile_languages(app, page):
    open_app(page, app.url)
    tab(page, "1 Setup")
    body = text_of(page)
    assert f"Your files are in {app.home}" in " ".join(body.split())
    assert page.get_by_role("button", name="📂 Open", exact=True).count() == 1
    assert page.get_by_role("link", name="Stats → Manage data").count() == 1
    assert "Demo (offline)" in body
    assert "key is set" in body                       # demo provider is considered ready
    assert "CV found" in body                         # master_cv.md copied into the temp home

    # contact details
    p = panel(page)
    p.get_by_label("Full name").fill("Sam Example")
    p.get_by_label("Email").fill("sam.example@example.com")
    p.get_by_label("Phone").fill("+49 160 111 2222")
    click(page, "Save contact details")
    saved = {r["field_name"]: r["field_value"] for r in app.query("SELECT * FROM profile")}
    assert saved["full_name"] == "Sam Example" and saved["email"] == "sam.example@example.com"
    open_app(page, app.url)
    tab(page, "1 Setup")
    expect(panel(page).get_by_label("Full name")).to_have_value("Sam Example")

    # add a role profile
    expander = page.locator('[data-testid="stExpander"]').filter(has_text="Add a role profile")
    expander.locator("summary").first.click()
    expander.get_by_label("Name", exact=True).fill("Demand Planner")
    expander.get_by_role("textbox", name="Keywords that identify this kind of job").fill("SQL, dashboards")
    expander.get_by_label("CV headline").fill("Demand Planner | Retail")
    click(page, "Add role profile")
    rows = app.query("SELECT name FROM role_profiles ORDER BY id")
    assert [r["name"] for r in rows][-1] == "Demand Planner"
    assert len(rows) == 3
    expect(page.locator("summary").filter(has_text="Demand Planner")).to_have_count(1)

    # CV languages: drop Turkish
    remove = panel(page).get_by_role("button", name="Remove Türkçe")
    expect(remove).to_have_count(1)
    remove.click()
    settle(page)
    assert app.query("SELECT value FROM settings WHERE key='cv_languages'")[0]["value"] == "en,de,es"


# 3 ---------------------------------------------------------------------------

def _add_search(page, label: str, url: str, platform: str | None = None) -> None:
    p = panel(page)
    p.get_by_label("Label", exact=True).fill(label)
    if platform:
        select_option(page, "Platform", platform, scope=p)
    p.get_by_label("Search URL").fill(url)
    click(page, "Add Search")


def test_searches_add_validate_toggle_delete(app, page):
    open_app(page, app.url)
    tab(page, "2 Searches")
    assert "No searches configured yet" in text_of(page)

    _add_search(page, "Demo Planner Hamburg", "https://example.com/search?q=planner", platform="stepstone")
    wait_text(page, "Demo Planner Hamburg")
    row = app.query("SELECT * FROM searches")[0]
    assert row["platform"] == "stepstone" and row["active"] == 1 and row["language"] == "en"

    # invalid URL shows an error and does not add anything
    _add_search(page, "Broken", "ftp://x")
    wait_text(page, "The URL must start with http")
    assert len(app.query("SELECT * FROM searches")) == 1

    # toggle off and on
    click(page, "✅ On")
    assert app.query("SELECT active FROM searches")[0]["active"] == 0
    expect(page.get_by_role("button", name="⏸ Off")).to_be_visible()
    click(page, "⏸ Off")
    assert app.query("SELECT active FROM searches")[0]["active"] == 1

    # delete (no jobs came from it, so there is nothing to ask)
    click(page, "🗑")
    assert app.query("SELECT * FROM searches") == []
    wait_text(page, "No searches configured yet")


def _search_with_jobs(app):
    """A search that found 3 jobs: one new, one rejected, one applied."""
    app.execute("INSERT INTO searches (platform, role_profile, search_url, label, language, active) "
                "VALUES ('linkedin', 2, 'https://example.com/s', 'Found three', 'en', 1)")
    sid = app.query("SELECT id FROM searches")[0]["id"]
    app.execute("UPDATE jobs SET search_id=?", (sid,))
    app.execute("UPDATE jobs SET status='rejected' WHERE id=2")
    app.execute("UPDATE jobs SET status='applied' WHERE id=3")


def test_delete_search_asks_about_its_jobs_yes(app_factory, page):
    app = app_factory(prepare=_search_with_jobs)
    open_app(page, app.url)
    tab(page, "2 Searches")
    click(page, "🗑")
    wait_text(page, "Also delete the 2 jobs this search found that you have not applied to?")
    assert len(app.query("SELECT * FROM searches")) == 1                  # asked first, nothing deleted
    click(page, "Yes, delete them")
    assert app.query("SELECT * FROM searches") == []
    assert [r["id"] for r in app.query("SELECT id FROM jobs")] == [3]    # the applied job stays
    wait_text(page, "Deleted the search Found three and 2 jobs.")


def test_delete_search_asks_about_its_jobs_no_and_cancel(app_factory, page):
    app = app_factory(prepare=_search_with_jobs)
    open_app(page, app.url)
    tab(page, "2 Searches")
    click(page, "🗑")
    click(page, "Cancel")
    assert len(app.query("SELECT * FROM searches")) == 1 and len(app.query("SELECT * FROM jobs")) == 3
    click(page, "🗑")
    click(page, "No, keep the jobs")
    assert app.query("SELECT * FROM searches") == [] and len(app.query("SELECT * FROM jobs")) == 3


def test_searches_form_keeps_input_after_validation_error(app, page):
    """A failed submit should not wipe what the user typed."""
    open_app(page, app.url)
    tab(page, "2 Searches")
    _add_search(page, "Keep my text", "ftp://x")
    wait_text(page, "The URL must start with http")
    expect(panel(page).get_by_label("Label", exact=True)).to_have_value("Keep my text")


def test_searches_success_message_is_visible(app, page):
    """After adding a search the user should see a confirmation, not only a changed list."""
    open_app(page, app.url)
    tab(page, "2 Searches")
    _add_search(page, "Confirm me", "https://example.com/search?q=1")
    wait_text(page, "Confirm me")
    assert "Added: Confirm me" in text_of(page)


# 4 ---------------------------------------------------------------------------

def test_review_score_approve_reject(app, page):
    open_app(page, app.url)
    tab(page, "4 Review & Score")
    assert "3 unscored job(s)" in text_of(page)
    click(page, "Score 3 job(s) with Demo (offline)", timeout=120000)

    wait_text(page, "3 scored job(s) awaiting your decision")
    assert [r["match_score"] for r in app.query("SELECT match_score FROM jobs")] == [7, 7, 7]
    badges = page.locator(".score-badge")
    expect(badges).to_have_count(3)
    assert badges.first.inner_text() == "7"
    expect(page.locator(".kw-hit").first).to_contain_text("SAP")
    expect(page.locator(".kw-miss").first).to_contain_text("Kubernetes")
    page.get_by_text("Last scoring run").click()
    assert "Scored 3/3 jobs (0 errors)" in text_of(page)

    click(page, "✅ Approve")
    click(page, "❌ Reject")
    statuses = sorted(r["status"] for r in app.query("SELECT status FROM jobs"))
    assert statuses == ["approved", "rejected", "scored"]
    wait_text(page, "1 scored job(s) awaiting your decision")


# 5 ---------------------------------------------------------------------------

def _approve_two(app):
    set_status(app, 1, "approved", 7)
    set_status(app, 2, "approved", 7)


def test_approved_build_base_cv_tailor_download_apply(app_factory, page, tmp_path):
    app = app_factory(prepare=_approve_two)
    open_app(page, app.url)
    tab(page, "5 Approved")
    wait_text(page, "2 approved job(s)")
    assert "Build a CV for each approved job" in text_of(page)
    assert "✗ EN" in text_of(page)

    click(page, "Build 2 base CV(s) with Demo (offline)", timeout=120000)
    wait_text(page, "Last base CV build")
    page.get_by_text("Last base CV build").click()
    assert "Built 2/2 base CVs" in text_of(page)
    expect(page.get_by_text("✓ EN").first).to_be_visible()
    assert len(app.query("SELECT * FROM role_cvs")) == 2

    # tailor job 1 (EN)
    cards = page.get_by_role("button", name="Tailor CV for this job")
    cards.first.click()
    settle(page, 120000)
    page.get_by_text("Last tailoring run").click()
    assert "Saved to cv_outputs/" in text_of(page)
    expect(page.locator("strong", has_text="Tailored").first).to_be_visible(timeout=60000)
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download .docx").first.click()
    out = tmp_path / dl.value.suggested_filename
    dl.value.save_as(out)
    assert out.name.endswith("_tailored.docx")
    assert "Alex Demo" in read_docx_text(out)
    assert "Operations Analyst" in read_docx_text(out)

    cv_dir = str(app.home / "cv_outputs")
    assert cv_dir in text_of(page) and "_tailored.docx" in text_of(page)      # the full path is shown
    assert page.get_by_role("button", name="Open folder").count() >= 2        # per CV and for base CVs

    click(page, "Mark as applied")
    wait_text(page, "1 approved job(s)")
    assert "Applied (1)" in text_of(page)
    assert sorted(r["status"] for r in app.query("SELECT status FROM jobs WHERE id IN (1,2)")) == \
        ["applied", "approved"]


def test_approved_german_tailor_uses_german_headings(app_factory, page, tmp_path):
    app = app_factory(prepare=lambda a: set_status(a, 2, "approved", 7))
    open_app(page, app.url)
    tab(page, "5 Approved")
    wait_text(page, "1 approved job(s)")
    click(page, "Tailor CV for this job", timeout=120000)
    expect(page.locator("strong", has_text="Tailored").first).to_be_visible(timeout=60000)
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download .docx").first.click()
    out = tmp_path / dl.value.suggested_filename
    dl.value.save_as(out)
    text = read_docx_text(out)
    assert "BERUFSERFAHRUNG" in text and "Alex Demo" in text


# 6 ---------------------------------------------------------------------------

def test_stats_counts_and_manage_data(app_factory, page):
    def prepare(a):
        set_status(a, 1, "scored", 7)
        set_status(a, 2, "rejected", 3)

    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    tab(page, "Stats")
    p = panel(page)
    expect(p.get_by_text("Total jobs in DB")).to_be_visible()
    expect(p.locator('[data-testid="stMetric"]')).to_have_count(10)      # 2 totals + 3 statuses + 5 funnel stages
    metrics = p.locator('[data-testid="stMetric"]').all_inner_texts()
    joined = " | ".join(" ".join(m.split()) for m in metrics)
    assert "Total jobs in DB 3" in joined
    assert "Scored 1" in joined and "Rejected 1" in joined and "New 1" in joined

    wait_text(page, "Manage data")                  # renders below the funnel, after the metrics
    assert "Danger Zone" not in text_of(page)

    # delete rejected: asks first, then removes only the rejected job
    click(page, "Delete rejected jobs")
    wait_text(page, "Delete every job you rejected?")
    assert len(app.query("SELECT * FROM jobs")) == 3
    click(page, "Cancel")
    assert len(app.query("SELECT * FROM jobs")) == 3
    click(page, "Delete rejected jobs")
    click(page, "Yes, delete rejected jobs")
    assert [r["id"] for r in app.query("SELECT id FROM jobs ORDER BY id")] == [1, 3]
    wait_text(page, "Deleted 1 rejected job(s).")

    # delete all
    click(page, "Delete all jobs")
    click(page, "Yes, delete all jobs")
    assert app.query("SELECT * FROM jobs") == []
    wait_text(page, "No jobs in the database yet")
    tab(page, "4 Review & Score")
    assert "No scored jobs yet" in text_of(page)


def test_start_over_keeps_cv_contact_and_role_profiles(app_factory, page):
    def prepare(a):
        a.execute("INSERT INTO searches (platform, role_profile, search_url, label, language, active) "
                  "VALUES ('linkedin', 2, 'https://example.com/s', 'S', 'en', 1)")
        a.execute("INSERT INTO role_cvs (profile_id, language, cv_path) VALUES (2, 'en', 'cv_outputs/base/x.docx')")

    app = app_factory(prepare=prepare)
    open_app(page, app.url)
    tab(page, "Stats")
    click(page, "Start over")
    wait_text(page, "Your master CV, API key, contact details and role profiles are kept")
    assert len(app.query("SELECT * FROM jobs")) == 3                         # nothing happens before the confirm
    click(page, "Yes, start over")
    assert app.query("SELECT * FROM jobs") == [] and app.query("SELECT * FROM searches") == []
    assert app.query("SELECT * FROM role_cvs") == []
    assert len(app.query("SELECT * FROM role_profiles")) == 2
    assert (app.home / "master_cv.md").exists()
    assert {r["field_name"]: r["field_value"] for r in app.query("SELECT * FROM profile")}["full_name"] == "Alex Demo"


# 7 ---------------------------------------------------------------------------

XSS_TITLE = "<img src=x onerror=alert(1)>Dev"


def _seed_xss(app):
    app.execute(
        "INSERT INTO jobs (title, company, location, jd_text, source_url, date_found, match_score, status,"
        " role_profile, language, matched_keywords, missing_keywords, notes) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (XSS_TITLE, "<b>bold</b>Corp", "<i>Nowhere</i>", "text", "https://example.com/xss", "2026-11-01", 8,
         "scored", 2, "en", json.dumps(["<img src=x onerror=alert(2)>kw"]),
         json.dumps(["<script>alert(3)</script>"]), "<img src=y onerror=alert(4)>note"))
    xss_id = app.query("SELECT id FROM jobs WHERE source_url='https://example.com/xss'")[0]["id"]
    app.execute("INSERT INTO jobs (title, company, location, jd_text, source_url, date_found, match_score,"
                " status, role_profile, language) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (XSS_TITLE + " approved", "<u>Corp2</u>", "x", "t", "https://example.com/xss2",
                 "2026-11-01", 8, "approved", 2, "en"))
    app.execute("INSERT INTO searches (platform, role_profile, search_url, label, language, active) "
                "VALUES ('linkedin', 2, 'https://example.com/s', ?, 'en', 1)", (XSS_TITLE + " search",))
    return xss_id


def test_html_in_scraped_text_is_escaped(app_factory, page):
    app = app_factory(prepare=_seed_xss)
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    open_app(page, app.url)

    for name in ("2 Searches", "4 Review & Score", "5 Approved"):
        tab(page, name)
        body = text_of(page)
        assert "<img src=x onerror=alert(1)>Dev" in body, f"{name}: title is not shown literally"
        assert page.locator('img[src="x"], img[src="y"]').count() == 0, name
        assert page.locator("script:not([src])", has_text="alert").count() == 0, name
    tab(page, "4 Review & Score")
    assert "<b>bold</b>Corp" in text_of(page)
    assert page.locator("strong", has_text="Corp").count() <= 1
    assert page.locator("u", has_text="Corp2").count() == 0
    assert "<script>alert(3)</script>" in text_of(page)
    page.wait_for_timeout(500)
    assert dialogs == [], f"a script ran in the page: {dialogs}"


def test_settings_save_confirmation_is_visible(app, page):
    """After 'Save contact details' the user should see a confirmation, not a silent reload."""
    open_app(page, app.url)
    tab(page, "1 Setup")
    panel(page).get_by_label("Full name").fill("Sam Example")
    click(page, "Save contact details")
    assert "Saved." in text_of(page)


# 8 ---------------------------------------------------------------------------

def test_settings_suggest_role_profiles_from_cv(app_factory, page):
    """With no role profiles, the user can get suggestions from the CV, edit, save and then use them."""
    app = app_factory(profiles=False)
    assert app.query("SELECT * FROM role_profiles") == []
    open_app(page, app.url)

    # Searches and Approved tell the user what is missing instead of showing an empty dropdown
    tab(page, "2 Searches")
    assert "Create your role profiles first: 1 Setup" in text_of(page)

    tab(page, "1 Setup")
    assert "No role profiles yet" in text_of(page)
    click(page, "Suggest role profiles from my CV")
    keep = panel(page).get_by_label("Use this profile")
    expect(keep).to_have_count(2)
    names = panel(page).get_by_role("textbox", name="Name", exact=True)
    expect(names.first).to_have_value("Supply Chain Analyst")
    names.first.fill("Supply Chain Analyst (edited)")
    panel(page).get_by_text("Use this profile").nth(1).click()          # drop the second suggestion
    expect(keep.nth(1)).not_to_be_checked()
    click(page, "Save selected profiles")
    assert [r["name"] for r in app.query("SELECT name FROM role_profiles")] == ["Supply Chain Analyst (edited)"]
    wait_text(page, "Saved 1 role profile(s)")
    expect(page.locator("summary").filter(has_text="Supply Chain Analyst (edited)")).to_have_count(1)

    tab(page, "2 Searches")
    panel(page).get_by_label("Role profile", exact=True).first.click()
    expect(page.get_by_role("option", name="Supply Chain Analyst (edited)")).to_be_visible()


# 9 ---------------------------------------------------------------------------

def _fresh_install(app):
    """No profiles, no seeded flag: the server seeds the sample profile on start, as for a new user."""
    for table in ("role_profiles", "jobs", "searches", "role_cvs", "settings"):   # a brand-new database
        app.execute(f"DELETE FROM {table}")


def test_first_run_checklist_cv_upload_and_sample_profile(app_factory, page, tmp_path):
    app = app_factory(prepare=_fresh_install)
    open_app(page, app.url)
    assert [r["name"] for r in app.query("SELECT name FROM role_profiles")] == ["Supply Chain Analyst (sample)"]
    body = text_of(page)
    assert "Still to do" in body
    assert "Go to 2 Searches" in body and "still the sample" in body
    assert "Add your AI key" not in body                       # the demo provider counts as ready

    tab(page, "1 Setup")
    assert "The profile below is only a sample" in text_of(page)
    cv = tmp_path / "my_cv.md"
    cv.write_text("# Sam Example\n\nSam Example | Bremen\n\n## Summary\n\nPlanner.\n", encoding="utf-8")
    original = (Path(app.home) / "master_cv.md").read_text(encoding="utf-8")
    panel(page).locator('input[type="file"]').set_input_files(str(cv))
    click(page, "Use this file as my master CV")
    wait_text(page, "Your CV is saved as the master CV")
    assert (app.home / "master_cv.md").read_text(encoding="utf-8").startswith("# Sam Example")
    backups = list((app.home / "cv_outputs" / "backups").glob("master_cv-*.md"))
    assert [x.read_text(encoding="utf-8") for x in backups] == [original]
    assert "still the sample" not in text_of(page)

    click(page, "Replace the sample profile with profiles suggested from my CV")
    expect(panel(page).get_by_label("Use this profile")).to_have_count(2)
    assert app.query("SELECT * FROM role_profiles") == []


def test_delete_role_profile_asks_for_confirmation(app, page):
    open_app(page, app.url)
    tab(page, "1 Setup")
    first = page.locator('[data-testid="stExpander"]').filter(has_text="Supply Chain Analyst").first
    first.locator("summary").first.click()
    first.get_by_role("button", name="Delete").first.click()
    wait_text(page, "Delete the role profile")
    assert len(app.query("SELECT * FROM role_profiles")) == 2          # asked first, nothing deleted yet
    click(page, "Yes, delete it")
    expect(page.locator("summary").filter(has_text="Supply Chain Analyst")).to_have_count(0, timeout=20000)
    assert [r["name"] for r in app.query("SELECT name FROM role_profiles")] == ["Operations Analyst"]


# 10 --------------------------------------------------------------------------

def _type(page, locator, text: str) -> None:
    """Type and leave the field, as a user does (Streamlit commits a text field on blur)."""
    locator.fill(text)
    locator.press("Tab")
    settle(page)


def test_typed_input_survives_visits_to_other_pages(app, page):
    open_app(page, app.url)
    tab(page, "2 Searches")
    _type(page, panel(page).get_by_label("Label", exact=True), "Draft search")
    _type(page, panel(page).get_by_label("Search URL"), "https://example.com/draft")
    tab(page, "Stats")
    tab(page, "2 Searches")
    expect(panel(page).get_by_label("Label", exact=True)).to_have_value("Draft search")
    expect(panel(page).get_by_label("Search URL")).to_have_value("https://example.com/draft")
    click(page, "Add Search")                                            # saving clears the draft
    wait_text(page, "Added: Draft search")
    tab(page, "Stats")
    tab(page, "2 Searches")
    expect(panel(page).get_by_label("Label", exact=True)).to_have_value("")

    tab(page, "1 Setup")
    _type(page, panel(page).get_by_label("Full name"), "Draft Person")
    expander = page.locator('[data-testid="stExpander"]').filter(has_text="Add a role profile")
    expander.locator("summary").first.click()
    _type(page, expander.get_by_label("Name", exact=True), "Draft Role")
    tab(page, "3 Scrape")
    tab(page, "1 Setup")
    expect(panel(page).get_by_label("Full name")).to_have_value("Draft Person")
    expander = page.locator('[data-testid="stExpander"]').filter(has_text="Add a role profile")
    expect(expander.get_by_label("Name", exact=True)).to_have_value("Draft Role")
    assert app.query("SELECT field_value FROM profile WHERE field_name='full_name'")[0]["field_value"] \
        != "Draft Person"                                                # nothing was saved by leaving


# 5b: application tracker ----------------------------------------------------------

def _two_applied(app):
    """Job 1 applied with an overdue reminder, job 2 applied with a reminder in the future."""
    from datetime import date, timedelta
    for job_id in (1, 2):
        set_status(app, job_id, "approved", 7)
    # Go through the real code path in a throwaway process is overkill: write what set_status writes.
    app.execute("UPDATE jobs SET status='applied', follow_up_on=? WHERE id=1",
                ((date.today() - timedelta(days=1)).isoformat(),))
    app.execute("UPDATE jobs SET status='applied', follow_up_on=? WHERE id=2",
                ((date.today() + timedelta(days=5)).isoformat(),))
    app.execute("INSERT INTO job_events (job_id, status, at, note) VALUES (1, 'applied', NULL, '')")
    app.execute("INSERT INTO job_events (job_id, status, at, note) VALUES (2, 'applied', NULL, '')")


def test_mark_applied_sets_follow_up_and_history(app_factory, page):
    from datetime import date, timedelta
    app = app_factory(prepare=lambda a: set_status(a, 1, "approved", 7))
    open_app(page, app.url)
    tab(page, "5 Approved")
    wait_text(page, "1 approved job(s)")
    click(page, "Mark as applied")
    wait_text(page, "Applied (1)")
    job = app.query("SELECT status, follow_up_on FROM jobs WHERE id=1")[0]
    assert job["status"] == "applied"
    assert job["follow_up_on"] == (date.today() + timedelta(days=7)).isoformat()
    assert [r["status"] for r in app.query("SELECT status FROM job_events WHERE job_id=1 ORDER BY id")] == ["applied"]
    assert "Follow-ups due" not in text_of(page)           # the reminder is in 7 days
    assert "applied" in panel(page).inner_text()           # history line


def test_follow_up_due_buttons_and_status_change(app_factory, page):
    app = app_factory(prepare=_two_applied)
    open_app(page, app.url)
    tab(page, "5 Approved")
    wait_text(page, "Follow-ups due (1)")
    for label in ("Followed up (+7 days)", "Interview", "Declined", "Clear reminder"):
        assert page.get_by_role("button", name=label).count() >= 1

    # Followed up: next reminder is in the future, so the list empties
    click(page, "Followed up (+7 days)")
    assert "Follow-ups due" not in text_of(page)
    assert app.query("SELECT follow_up_on FROM jobs WHERE id=1")[0][0] > "2000"
    assert app.query("SELECT note FROM job_events WHERE job_id=1 ORDER BY id DESC LIMIT 1")[0][0] == "Followed up"

    # Change the status of job 2 with the select in the Applied list
    box = page.locator('[data-testid="stSelectbox"]').filter(has_text="Status").first
    option = page.get_by_role("option", name="interview", exact=True)
    for _ in range(4):            # the list sometimes needs a second click while the toast animates
        box.click()
        try:
            option.wait_for(state="visible", timeout=2500)
            break
        except Exception:
            page.keyboard.press("Escape")
    option.click()
    settle(page)
    statuses = {r["id"]: r["status"] for r in app.query("SELECT id, status FROM jobs WHERE id IN (1,2)")}
    assert sorted(statuses.values()) == ["applied", "interview"]
    changed = [i for i, s in statuses.items() if s == "interview"][0]
    assert app.query("SELECT status FROM job_events WHERE job_id=? ORDER BY id DESC LIMIT 1", (changed,))[0][0] == "interview"


def test_due_follow_up_declined_and_clear(app_factory, page):
    app = app_factory(prepare=_two_applied)
    open_app(page, app.url)
    tab(page, "5 Approved")
    wait_text(page, "Follow-ups due (1)")
    click(page, "Clear reminder")
    assert "Follow-ups due" not in text_of(page)
    assert app.query("SELECT follow_up_on FROM jobs WHERE id=1")[0][0] is None
    assert app.query("SELECT status FROM jobs WHERE id=1")[0][0] == "applied"


def test_stats_funnel_and_follow_up_setting(app_factory, page):
    app = app_factory(prepare=_two_applied)
    app.execute("INSERT INTO job_events (job_id, status, at, note) VALUES (2, 'interview', '2026-01-01T10:00:00', '')")
    open_app(page, app.url)
    tab(page, "Stats")
    wait_text(page, "Application funnel")
    body = text_of(page)
    for stage in ("Scraped", "Approved", "Applied", "Interview", "Offer"):
        assert stage in body
    page.get_by_test_id("stNumberInputField").fill("10")
    page.keyboard.press("Enter")
    settle(page)
    assert app.query("SELECT value FROM settings WHERE key='follow_up_days'")[0][0] == "10"
