"""The Settings page as the user sees it: opens in every language, takes good links only, asks before deleting."""
import pytest
from streamlit.testing.v1 import AppTest

from jobpilot import db, i18n, languages
from jobpilot.ui.common import md_escape

LINKEDIN = "https://www.linkedin.com/jobs/search-results/?keywords=planner"


def settings_script():
    from jobpilot import db, i18n, paths, plugins
    from jobpilot.ui.app import _settings_page

    paths.load_env()
    plugins.load_plugins()
    db.init_db()
    i18n.start(None)
    _settings_page()


def open_settings() -> AppTest:
    at = AppTest.from_function(settings_script, default_timeout=60).run()
    assert not at.exception
    return at


def button(at: AppTest, key: str):
    return next(b for b in at.button if b.key == key)


def fill_in_link(at: AppTest, url: str) -> None:
    next(x for x in at.text_input if x.key.startswith("add_search_url_")).input(url)
    next(b for b in at.button if (b.key or "").startswith("add_search_btn_")).click()
    at.run()
    assert not at.exception


def a_job() -> None:
    db.insert_listed_job("Planner", "Acme", "Berlin", "https://jobs.test/1", role_profile=None, language="en")


@pytest.mark.parametrize("code", languages.codes())
def test_settings_opens_in_every_language(code, profiles, fake_llm, master_cv):
    db.set_setting(i18n.SETTING, code)
    a_job()
    db.insert_search("linkedin", profiles[0]["id"], LINKEDIN, "Mine", "en")
    at = open_settings()
    assert [h.value for h in at.subheader] == [i18n.t(x) for x in (
        "Contact details", "Your CV and CV languages", "AI", "Browser", "Job titles")]
    assert [e.label for e in at.expander][-1] == i18n.t("Your data")


@pytest.mark.parametrize("url", [
    "https://jobs.example.com/search?q=planner",        # not a supported site
    "https://www.linkedin.com/in/alexdemo",             # a supported site, but no search page
])
def test_a_link_that_is_not_a_search_page_is_refused(url, profiles):
    at = open_settings()
    fill_in_link(at, url)
    assert any("LinkedIn, Indeed, StepStone, Kariyer.net, InfoJobs" in e.value for e in at.error)
    assert db.get_all_searches() == []


def test_a_good_link_is_saved_with_its_site_and_a_default_name(profiles):
    at = open_settings()
    fill_in_link(at, "https://de.indeed.com/jobs?q=planner&l=Berlin")
    saved, = db.get_all_searches()
    assert (saved["platform"], saved["role_profile"], saved["label"]) == (
        "indeed", profiles[0]["id"], "Indeed Supply Chain Analyst")


def test_a_generated_search_cannot_be_deleted_only_switched_off(profiles):
    db.sync_auto_searches([dict(platform="linkedin", role_profile=profiles[0]["id"], search_url=LINKEDIN,
                                label="Planner", language="en")])
    sid = db.get_all_searches()[0]["id"]
    at = open_settings()
    assert f"del_{sid}" not in [b.key for b in at.button] and f"week_{sid}" not in [x.key for x in at.toggle]
    next(x for x in at.toggle if x.key == f"toggle_{sid}").set_value(False).run()
    assert db.get_all_searches()[0]["active"] == 0


def test_deleting_a_search_with_jobs_asks_first(profiles):
    db.insert_search("linkedin", profiles[0]["id"], LINKEDIN, "Mine *x*", "en")
    sid = db.get_all_searches()[0]["id"]
    a_job()
    with db._connect() as conn:
        conn.execute("UPDATE jobs SET search_id=?", (sid,))
    at = open_settings()
    button(at, f"del_{sid}").click().run()
    assert db.get_all_searches() and db.count_by_status() == {"listed": 1}
    assert any(md_escape("Mine *x*") in m.value for m in at.markdown)
    button(at, f"del_yes_{sid}").click().run()
    assert db.get_all_searches() == [] and db.count_by_status() == {}


@pytest.mark.parametrize("key", ["all", "start_over"])
def test_delete_actions_ask_first(key):
    a_job()
    at = open_settings()
    button(at, f"manage_{key}").click().run()
    assert db.count_by_status() == {"listed": 1} and at.warning
    button(at, f"manage_no_{key}").click().run()
    assert db.count_by_status() == {"listed": 1}
    button(at, f"manage_{key}").click().run()
    button(at, f"manage_yes_{key}").click().run()
    assert db.count_by_status() == {}


def test_deleting_a_job_title_asks_first(profiles):
    pid = profiles[0]["id"]
    at = open_settings()
    button(at, f"del_profile_{pid}").click().run()
    assert db.get_role_profile(pid)
    button(at, f"del_yes_{pid}").click().run()
    assert not db.get_role_profile(pid)


def test_searches_follow_the_job_titles_changed_in_settings(profiles):
    db.set_setting("search_place", "Berlin")
    at = open_settings()
    next(x for x in at.text_input if x.key == "rp_new_name").input("Buyer")
    button(at, "save_rp_new").click().run()
    assert any(s["label"].startswith("Buyer") for s in db.get_active_searches())
    pid = next(p["id"] for p in db.get_role_profiles() if p["name"] == "Buyer")
    button(at, f"del_profile_{pid}").click().run()
    button(at, f"del_yes_{pid}").click().run()
    assert not any(s["label"].startswith("Buyer") for s in db.get_all_searches())


def test_start_over_keeps_the_searches_for_the_kept_job_titles(profiles):
    db.set_setting("search_place", "Berlin")
    a_job()
    at = open_settings()
    button(at, "manage_start_over").click().run()
    button(at, "manage_yes_start_over").click().run()
    assert db.count_by_status() == {} and db.get_active_searches()
