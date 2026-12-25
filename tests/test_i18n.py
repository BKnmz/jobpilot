"""The app's own texts in every language: complete, with the same {values}, and shown on the page."""
import ast
import json
import string

import pytest
from streamlit.testing.v1 import AppTest

from jobpilot import applications, db, home_logic, i18n, languages, paths, search_builder

FOREIGN = [code for code in languages.codes() if code != "en"]


def used_texts() -> set[str]:
    """Every literal inside t(), tn() and later() in the package, plus the country names."""
    found = set(search_builder.country_names().values())
    for path in paths.PKG_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            name = isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name in ("t", "later", "tn"):
                texts = node.args[1:3] if name == "tn" else node.args[:1]
                found |= {a.value for a in texts if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    return found


def fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.mark.parametrize("code", FOREIGN)
def test_every_text_is_translated(code):
    texts, catalog = used_texts(), i18n.catalog(code)
    assert len(texts) > 100
    assert sorted(texts - set(catalog)) == [], "missing"
    assert sorted(set(catalog) - texts) == [], "no longer used"


@pytest.mark.parametrize("code", FOREIGN)
def test_translations_keep_values_and_markup(code):
    for text, translated in i18n.catalog(code).items():
        assert translated.strip(), text
        assert fields(translated) == fields(text), text
        assert translated.count("**") == text.count("**"), text
        assert translated.count(":material/") == text.count(":material/"), text


def test_first_start_takes_the_language_of_the_browser_and_keeps_the_choice():
    i18n.start("de-DE")
    assert i18n.language() == "de" and i18n.t("Find jobs") != "Find jobs"
    i18n.start("tr-TR")
    assert i18n.language() == "de"
    db.set_setting(i18n.SETTING, "")
    i18n.start("fr-FR")
    assert i18n.language() == "en"


@pytest.mark.parametrize("code", FOREIGN)
def test_status_words_can_be_saved_in_every_language(code):
    db.set_setting(i18n.SETTING, code)
    labels = [applications.status_label(s) for s in db.TRACKED_STATUSES]
    assert len(set(labels)) == len(labels)
    db.insert_listed_job("Planner", "Acme", "Berlin", "https://jobs.test/1", role_profile=None, language="en")
    job_id = db.get_jobs_by_status("listed")[0]["id"]
    db.set_status(job_id, "approved")
    db.set_status(job_id, "applied")
    applications.save_edits([job_id], {0: {"status": applications.status_label("interview")}})
    assert db.get_job(job_id)["status"] == "interview"


@pytest.mark.parametrize("code", FOREIGN)
def test_the_run_summary_and_the_card_age_are_translated(code):
    db.set_setting(i18n.SETTING, code)
    _, text = home_logic.run_summary("Find: listed=1 read=1 scored=1 errors=2 blocked=-")
    assert "found" not in text and "problem" not in text.replace("Problem", "").replace("problema", "")
    assert home_logic.age_text({"posted_days": 3, "date_found": "x"}) != "3 days"


def page_script():
    from jobpilot.ui.app import main
    main()


@pytest.mark.parametrize("code", languages.codes())
def test_the_main_page_opens_in_every_language(code):
    db.set_setting(i18n.SETTING, code)
    at = AppTest.from_function(page_script, default_timeout=60).run()
    assert not at.exception
    assert i18n.t("Find jobs") in [b.label for b in at.button]
