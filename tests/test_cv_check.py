"""The check of a tailored CV against its source: no skill from the ad that the source does not name."""
import json

import pytest

from jobpilot import cv_check, db, paths
from jobpilot.pipeline import tailor

SOURCE = """Alex Demo
Product planner with 6+ years in logistics. Cut delays by 15% for the warehouse team.

Planner, Example GmbH
Coordinated ISO 17025 audits and change control for two sites.
Ran acceptance tests with the pallet scanners of the team.
Tech Skills: SAP, SQL, Power BI, ISO 17025, Regression analysis, C++
"""
AD = """We need a planner who knows route and pallet change management.
You run pallet pressure tests, know ISO 14001 and WMS servers, and write SQL.
Regression analysis is part of the work."""


def cv(skills: str, summary: str = "Planner with 6+ years, cut delays by 15%.") -> str:
    return f"Alex Demo\nBerlin\nPlanner\n\n## Professional Summary\n\n{summary}\n\n## Skills\n\n{skills}\n\n## Languages\n\nEnglish\n"


def test_skills_copied_from_the_ad_are_taken_out():
    text, report = cv_check.check(cv("Tools: SAP, SQL, Regression analysis\nLab: Pallet pressure testing, ISO 14001\n"
                                     "Control: Change control, Route and pallet change management"), SOURCE, AD, [], "en")
    assert report == {"removed": ["Pallet pressure testing", "ISO 14001", "Route and pallet change management"]}
    assert "Tools: SAP, SQL, Regression analysis\n" in text and "Control: Change control\n" in text
    assert "Lab:" not in text and "\n\n\n" not in text                            # an empty group goes as well


@pytest.mark.parametrize("skill", ["ISO/IEC 17025", "Acceptance testing", "Microsoft Power BI", "C++", "Change control", "audit"])
def test_other_forms_of_a_skill_of_the_source_stay(skill):
    assert "removed" not in cv_check.check(cv(f"Tools: {skill}, SQL, Regression analysis"), SOURCE, AD, [], "en")[1]


def test_a_certificate_counts_as_a_source():
    assert cv_check.check(cv("SQL, Regression analysis, Scrum"), SOURCE, AD, ["Professional Scrum Master (2022)"], "en")[1] == {}


def test_a_lost_skill_the_ad_names_comes_back_and_other_lost_ones_do_not():
    text, report = cv_check.check(cv("**Tools:** SQL"), SOURCE, AD, [], "en")
    assert report == {"restored": ["Regression analysis"]}                       # not SAP, Power BI or C++
    assert "**Tools:** SQL, Regression analysis\n" in text


def test_short_forms_from_the_ad_and_lost_figures_are_reported():
    _, report = cv_check.check(cv("SQL, Regression analysis", "Planner who reviews WMS servers."), SOURCE, AD, [], "en")
    assert report == {"check": ["WMS"], "figures": ["6+ years", "15%"]}


def test_in_a_translated_cv_only_codes_are_compared():
    source = SOURCE + "I have worked with the team and we are responsible for the planning of all our sites and their stock.\n"
    german = ("Alex Demo\n\n## Kernkompetenzen\n\nMethoden: Änderungskontrolle, Abnahmetests, KI, ISO 17025, ISO 14001\n\n"
              "## Berufsprofil\n\nPlaner mit über 6 Jahren Erfahrung, 15 % weniger Verspätungen.\n")
    text, report = cv_check.check(german, source, AD, [], "de")
    assert report == {"removed": ["ISO 14001"]} and "Änderungskontrolle, Abnahmetests, KI, ISO 17025\n" in text


def test_tailoring_corrects_the_file_and_keeps_the_report(fake_llm, profiles):
    paths.DEFAULT_MASTER_CV.write_text(SOURCE, encoding="utf-8")
    db.insert_job("Planner", "Acme", "Berlin", AD, "https://example.com/1", role_profile=profiles[0]["id"], language="en")
    job_id = db.get_jobs_by_status("new")[0]["id"]
    fake_llm.answers.append(cv("SQL, Regression analysis, Pallet pressure testing"))
    tailor.tailor_job(job_id, "en")
    job = db.get_job(job_id)
    written = paths.resolve(job["cv_path"]).with_suffix(".md").read_text(encoding="utf-8")
    assert "pressure" not in written and db.cv_report_of(job) == {"removed": ["Pallet pressure testing"]}
    db.update_cv_path(job_id, job["cv_path"])                                    # another writer: the old report is gone
    assert db.get_job(job_id)["cv_report"] is None and db.cv_report_of({"cv_report": "{"}) == {}
    assert json.dumps(db.cv_report_of(db.get_job(job_id))) == "{}"


def test_misspelled_names_are_written_like_the_source():
    source = SOURCE.replace("Planner, Example GmbH", "Planner | Heidelberg") + "Tools: Google Analytics, SAP, SQL\n"
    text, report = cv_check.check(cv("Google Analitycs, SQL, Regression analysis").replace(
        "## Languages", "## Professional Experience\n\nExample GmbH | Heidelburg\nPlanner | 2020\n\n## Languages"), source, AD, [], "en")
    assert report == {} and "Google Analytics, SQL" in text and "Example GmbH | Heidelberg\n" in text


def test_python_is_enough_for_python_scripting():
    source, ad = SOURCE.replace("SAP, SQL", "Python scripting, SQL"), AD + "\nPython scripting is a plus."
    assert cv_check.check(cv("Python, SQL, Regression analysis"), source, ad, [], "en")[1] == {}


def test_claims_of_headline_and_summary_are_reported():
    text = cv("SQL, Regression analysis", "Expert planner with 6+ years, cut delays by 15%.")
    _, report = cv_check.check(text.replace("Berlin\nPlanner", "Berlin\nProduct planner | SQL Governance"), SOURCE, AD, [], "en")
    assert report == {"check": ["SQL Governance", "expert"]}


def test_the_page_shows_the_report_as_plain_text(profiles):
    def page():
        from jobpilot import db
        from jobpilot.ui.tabs import home_jobs
        home_jobs.cv_report(db.get_jobs_by_status("new")[0])

    from streamlit.testing.v1 import AppTest
    db.insert_job("Planner", "Acme", "Berlin", AD, "https://example.com/1", role_profile=profiles[0]["id"], language="en")
    job_id = db.get_jobs_by_status("new")[0]["id"]
    db.update_cv_path(job_id, "cv_outputs/x.docx", {"removed": ["WMS", "[x](http://evil.example)"], "figures": ["15%"]})
    app = AppTest.from_function(page).run()
    assert not app.exception and len(app.caption) == 2
    assert app.caption[0].value.startswith("Taken out") and "WMS" in app.caption[0].value
    assert "[x](http" not in app.caption[0].value and "15%" in app.caption[1].value


def test_a_headline_is_not_cut_inside_brackets():
    text = cv("SQL, Regression analysis").replace("Berlin\nPlanner", "Berlin\nCertified planner (CAPM, PSM I) for depots")
    assert cv_check.check(text, SOURCE, AD, [], "en")[1] == {"check": ["Certified planner (CAPM, PSM I) for depots"]}
