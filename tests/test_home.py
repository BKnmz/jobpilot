"""The logic behind the one-page screen: what is missing, card order, result sentence, job titles,
and contact details from a CV."""
import ast
from datetime import date

import pytest

from jobpilot import cv_import, db, home_logic, paths


def test_missing_setup_lists_what_is_needed():
    assert home_logic.missing_setup(False, False, [], "", False) == ["your AI key", "your CV", "a job title", "a place"]
    assert home_logic.missing_setup(True, True, [{"name": "Planner"}], "Berlin", False) == []
    assert home_logic.missing_setup(True, True, [], "", True) == []          # pasted links are enough
    assert home_logic.and_list(["a", "b", "c"]) == "a, b and c" and home_logic.and_list(["a"]) == "a"


def test_cards_are_best_first_then_the_unscored():
    scored = [{"id": 1, "match_score": 4}, {"id": 2, "match_score": 9}]
    writing = [{"id": 3, "match_score": 7}]
    unscored = [{"id": 5, "match_score": None}, {"id": 4, "match_score": None}]
    assert [j["id"] for j in home_logic.order_cards(scored, writing, unscored)] == [2, 3, 1, 4, 5]


def test_age_counts_the_days_since_the_job_was_found():
    job = {"posted_days": 1, "date_found": "2026-01-01"}
    assert home_logic.age_text(job, date(2026, 1, 2)) == "2 days"
    assert home_logic.age_text({"posted_days": 0, "date_found": "2026-01-01"}, date(2026, 1, 1)) == "today"
    assert home_logic.age_text({"posted_days": None}) == ""


@pytest.mark.parametrize("log, kind, text", [
    ("Find: listed=12 read=8 scored=8 errors=0 blocked=-", "success", "12 new jobs found, 8 read, 8 scored."),
    ("Find: listed=0 read=0 scored=0 errors=0 blocked=-", "info", "No new jobs this time."),
    ("Find: listed=0 read=5 scored=5 errors=0 blocked=-", "success", "5 more jobs read, 5 scored."),
    ("Stopped: you pressed Stop.\nFind: listed=3 read=1 scored=1 errors=0 blocked=-", "success", "Stopped. 3 new jobs"),
    ("  AI error: the daily quota is reached.\nFind: listed=2 read=2 scored=0 errors=1 blocked=-",
     "warning", "1 problem while scoring: the daily quota is reached."),
    ("Another run is already active (process 3).", "warning", "already running"),
    ("Listing page 1/3", "warning", "did not finish"),
    ("The browser did not start in time.\nFind: listed=0 read=0 scored=0 errors=0 blocked=-",
     "warning", "could not open a browser"),
])
def test_run_summary(log, kind, text):
    got_kind, sentence = home_logic.run_summary(log)
    assert got_kind == kind and text in sentence


@pytest.mark.parametrize("title, company, name", [
    ("Scrum master", "EME Group", "Sam_Example_CV_Scrum_master_EME_Group.docx"),
    ("Logistikanalyst/in (m/w/d)", "Müller & Söhne GmbH", "Sam_Example_CV_Logistikanalyst_Müller_Söhne_GmbH.docx"),
    ("Project Manager - Departamento de Proyectos de empresa", "ACME S.L.",
     "Sam_Example_CV_Project_Manager_Departamento_de_ACME_SL.docx"),
    (None, "../..\\x:y", "Sam_Example_CV_x_y.docx"),
])
def test_a_downloaded_cv_has_a_name_fit_for_an_employer(title, company, name):
    db.set_profile_fields({"full_name": "Sam Example"})
    assert home_logic.cv_download_name({"title": title, "company": company}) == name


def test_blocked_sites_are_read_from_the_log():
    log = "Blocked: site=linkedin label=LinkedIn\nBlocked: site=kariyer label=Kariyer.net\n"
    assert home_logic.blocked_sites(log) == ["LinkedIn", "Kariyer.net"]


def test_cv_failure_is_plain():
    assert "limit" in home_logic.cv_failure("ERROR: 429 quota exceeded")
    assert "Settings" in home_logic.cv_failure("ERROR: the key was rejected")
    assert home_logic.cv_failure("") == "The AI did not return a CV."


def test_removing_a_job_title_keeps_its_details_and_makes_searches(profiles):
    db.set_setting("search_place", "Berlin")
    home_logic.set_roles(["supply chain analyst", "Planner"])
    assert [r["name"] for r in home_logic.real_roles()] == ["Supply Chain Analyst", "Planner"]
    kept = {p["name"]: p for p in db.get_role_profiles(active_only=False)}
    assert kept["Operations Analyst"]["active"] == 0 and kept["Operations Analyst"]["headline"]
    labels = [s["label"] for s in db.get_active_searches()]
    assert any(x.startswith("Planner - LinkedIn") for x in labels)
    assert not any(x.startswith("Operations Analyst") for x in labels)


@pytest.mark.parametrize("cv, phone", [
    ("Alex Demo\nMadrid | 612 345 678 | alex@example.com\nPlanner, Acme, 03/2019 - 05/2021", "612 345 678"),
    ("Alex Demo\nBerlin | alex@example.com\nPlaner, Acme, 01.2018 - 03.2020", None),
    ("Alex Demo\nMadrid\nPlanner 2018-01 - 2020-03\nAnalyst 2015 - 2017", None),
    ("Alex Demo\nlinkedin.com/in/alex-123456789\nPlanner", None),
    ("Alex Demo\nBerlin | 030 2012-3456\nPlanner", "030 2012-3456"),
    ("Alex Demo\n" + "Planner\n" * 12 + "612 345 678 units\n+49 151 000 0000", "+49 151 000 0000"),
])
def test_dates_in_a_cv_are_not_its_phone_number(cv, phone):
    assert cv_import.guess_contact(cv).get("phone") == phone


def test_only_an_ai_on_this_computer_is_called_local():
    class Ollama:
        name, label, is_local = "openai_compat", "Ollama", True
        preset = {"label": "Ollama (local)"}

        def __init__(self, url):
            self.base_url = lambda: url

    assert "do not leave it" in home_logic.data_notice(Ollama("http://localhost:11434/v1"))
    assert "sent to Ollama" in home_logic.data_notice(Ollama("https://ai.example.com/v1"))


def test_the_sample_profile_is_never_the_users_and_goes_once_there_is_a_real_one():
    db.save_role_profile(name=paths.SAMPLE_PROFILE_NAME)
    assert home_logic.real_roles() == []
    home_logic.set_roles(["Planner"])
    assert [p["name"] for p in db.get_role_profiles(active_only=False)] == ["Planner"]


def test_roles_are_suggested_once_per_cv(fake_llm, master_cv):
    fake_llm.answers.append('{"profiles": [{"name": "Planner", "keywords": "planning"}]}')
    assert home_logic.needs_suggestion()
    home_logic.suggest_roles()
    assert [r["name"] for r in home_logic.real_roles()] == ["Planner"]
    home_logic.set_roles([])
    assert not home_logic.needs_suggestion()              # the user removed them: do not bring them back


def test_contact_details_from_a_cv():
    found = cv_import.guess_contact("# Alex Demo\nBerlin | +49 151 000 0000 | alex@example.com | "
                                    "linkedin.com/in/alexdemo\nAnalyst, 2018 - 2024")
    assert found == {"full_name": "Alex Demo", "location": "Berlin", "email": "alex@example.com", "phone": "+49 151 000 0000",
                     "linkedin_url": "linkedin.com/in/alexdemo"}
    assert cv_import.guess_contact("ALEX DEMO\t[Photo, optional]\nPlanner")["full_name"] == "ALEX DEMO"
    assert cv_import.guess_contact("Alex Demo | Planner\nBerlin")["full_name"] == "Alex Demo"
    assert cv_import.guess_contact("Curriculum Vitae\nworked 2018 - 2024") == {}


ALEX = "# Alex Demo\nBerlin | +49 151 000 0000 | alex@example.com | linkedin.com/in/alexdemo\nPlanner"
ROBIN = "# Robin Sample\nMadrid, Spain | +34 600 000 000 | robin@example.com\nAnalyst"


def test_a_new_cv_brings_its_own_contact_details():
    cv_import.use_cv(ALEX, "alex.docx")
    assert db.get_profile()["full_name"] == "Alex Demo"
    cv_import.use_cv(ALEX.replace("+49 151 000 0000", "+49 151 111 1111"), "alex2.docx")
    assert db.get_profile()["phone"] == "+49 151 111 1111"


def test_a_new_cv_keeps_the_contact_details_the_user_typed():
    cv_import.use_cv(ALEX, "alex.docx")
    db.set_profile_fields({"email": "mine@example.com", "website": "alex.example.com"})
    cv_import.use_cv(ALEX.replace("Berlin", "Hamburg"), "alex2.docx")
    profile = db.get_profile()
    assert (profile["email"], profile["website"], profile["location"]) == ("mine@example.com", "alex.example.com", "Hamburg")


def test_contact_details_of_two_people_are_never_mixed():
    db.set_profile_fields({"full_name": "Alex Demo", "email": "typed@example.com", "website": "alex.example.com",
                           "linkedin_url": "linkedin.com/in/alexdemo"})
    cv_import.use_cv(ROBIN, "robin.docx")
    assert db.get_profile() == {"full_name": "Robin Sample", "email": "robin@example.com", "phone": "+34 600 000 000",
                                "location": "Madrid, Spain", "linkedin_url": "", "website": ""}


def test_a_cv_file_in_another_folder(tmp_path):
    file = tmp_path / "robin.md"
    file.write_text(ROBIN, encoding="utf-8")
    cv_import.use_cv_file(f'"{file}"')                    # as Windows "Copy as path" gives it
    assert db.get_cv_path() == str(file) and db.get_profile()["full_name"] == "Robin Sample"
    for bad in (str(tmp_path / "missing.md"), "robin.md", str(tmp_path)):
        with pytest.raises(cv_import.CVImportError):
            cv_import.use_cv_file(bad)
    assert db.get_cv_path() == str(file)


def test_suggested_titles_follow_the_cv_but_typed_ones_stay(fake_llm, master_cv):
    fake_llm.answers += ['{"profiles": [{"name": "Planner"}, {"name": "Buyer"}]}', '{"profiles": [{"name": "Analyst"}]}',
                         '{"profiles": [{"name": "Controller"}]}']
    home_logic.suggest_roles()
    cv_import.use_cv(ROBIN, "robin.docx")
    assert home_logic.needs_suggestion()                  # only suggestions there: replaced without a question
    home_logic.suggest_roles()
    assert [r["name"] for r in home_logic.real_roles()] == ["Analyst"]
    home_logic.set_roles(["Analyst", "Teacher"])
    cv_import.use_cv(ALEX, "alex.docx")
    assert not home_logic.needs_suggestion() and home_logic.titles_from_other_cv()
    home_logic.suggest_roles()                            # the user clicked "Suggest from my CV"
    assert {r["name"] for r in home_logic.real_roles()} == {"Teacher", "Controller"}
    assert not home_logic.titles_from_other_cv()


CONTROLS = {"button", "download_button", "link_button", "text_input", "text_area", "selectbox", "multiselect",
            "file_uploader", "checkbox", "toggle", "number_input", "form_submit_button", "kept"}


@pytest.mark.parametrize("file, functions", [
    ("app.py", None), ("tabs/home.py", None), ("tabs/home_setup.py", None), ("tabs/home_jobs.py", None),
    ("tabs/home_applications.py", None), ("tabs/scrape.py", {"_paste_job", "_tab_offer", "add_job_controls"}),
    ("tabs/settings.py", None), ("tabs/searches.py", None), ("tabs/approved.py", None), ("tabs/stats.py", None),
])
def test_every_control_explains_itself(file, functions):
    """A hover text on each button and field, so a new one without it fails here."""
    tree = ast.parse((paths.PKG_DIR / "ui" / file).read_text(encoding="utf-8"))
    scopes = [tree] if functions is None else [n for n in tree.body if getattr(n, "name", "") in functions]
    assert functions is None or len(scopes) == len(functions)
    calls = [n for scope in scopes for n in ast.walk(scope) if isinstance(n, ast.Call)]
    controls = [c for c in calls if getattr(c.func, "attr", getattr(c.func, "id", "")) in CONTROLS]
    assert controls
    silent = [f"{file}:{c.lineno}" for c in controls if "help" not in {k.arg for k in c.keywords}]
    assert not silent
