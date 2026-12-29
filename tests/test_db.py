import json

import pytest

from jobpilot import db, paths


def test_fresh_database_has_no_predefined_role_profiles():
    assert db.get_role_profiles(active_only=False) == []
    assert db.get_profile_name(999) == "Profile 999"
    assert not (paths.PKG_DIR / "data" / "profiles.example.json").exists()


def test_sample_profile_is_seeded_once_and_does_not_come_back():
    with db._connect() as conn:
        conn.execute("DELETE FROM settings WHERE key='sample_profile_seeded'")
    db.init_db()
    profiles = db.get_role_profiles()
    assert [p["name"] for p in profiles] == [paths.SAMPLE_PROFILE_NAME]
    assert "supply chain" in profiles[0]["keywords"]
    db.delete_role_profile(profiles[0]["id"])
    db.init_db()
    assert db.get_role_profiles(active_only=False) == []


def test_sample_profile_never_goes_into_an_existing_database():
    with db._connect() as conn:
        conn.execute("DELETE FROM settings WHERE key='sample_profile_seeded'")
    db.insert_job("Dev", "Acme", "Berlin", "jd", "https://example.com/old")
    db.init_db()
    assert db.get_role_profiles(active_only=False) == []
    assert db.get_setting("sample_profile_seeded") == "1"           # decided once, not retried
    with db._connect() as conn:
        conn.execute("DELETE FROM settings WHERE key='sample_profile_seeded'")
        conn.execute("DELETE FROM jobs")
    db.set_setting("llm_provider", "gemini")                          # any other setting means "in use"
    db.init_db()
    assert db.get_role_profiles(active_only=False) == []


def test_unreadable_sample_file_skips_without_setting_the_flag(monkeypatch, tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(paths, "SAMPLE_PROFILE", broken)
    with db._connect() as conn:
        conn.execute("DELETE FROM settings WHERE key='sample_profile_seeded'")
    db.init_db()
    assert db.get_role_profiles(active_only=False) == []
    assert db.get_setting("sample_profile_seeded") == ""
    monkeypatch.undo()
    db.init_db()                                                      # a later start can still seed it
    assert [p["name"] for p in db.get_role_profiles()] == [paths.SAMPLE_PROFILE_NAME]


def test_user_seed_file_wins_over_examples():
    paths.ROLE_PROFILE_SEED.write_text(json.dumps([
        {"name": "Nurse", "keywords": "care, ward", "headline": "Registered Nurse", "focus": "x"}
    ]), encoding="utf-8")
    with db._connect() as conn:
        conn.execute("DELETE FROM role_profiles")
    db.init_db()
    assert [p["name"] for p in db.get_role_profiles()] == ["Nurse"]


def test_legacy_profile_names_are_ignored():
    with db._connect() as conn:
        conn.execute("DELETE FROM role_profiles")
    db.set_setting("profile_3_name", "Path3")               # leftover from an old test install
    db.init_db()
    assert db.get_role_profiles() == []


def test_role_profile_crud():
    pid = db.save_role_profile(name="Data Analyst", keywords="sql, bi", cert_tags="data")
    assert db.get_role_profile(pid)["slug"] == "data_analyst"
    db.save_role_profile(pid, name="Senior Data Analyst", keywords="sql")
    assert db.get_profile_name(pid) == "Senior Data Analyst"
    db.delete_role_profile(pid)
    assert db.get_role_profile(pid) is None


def test_jobs_scoring_and_keywords_roundtrip():
    db.insert_job("Dev", "O'Reilly & Sons", "Köln", "jd", "https://example.com/1", language="de")
    db.insert_job("Dev", "Dup", "Köln", "jd", "https://example.com/1")  # same URL is ignored
    job = db.get_jobs_by_status("new")[0]
    assert job["company"] == "O'Reilly & Sons"

    db.save_score(job["id"], 8, "It's a strong match", 2, ["SQL", "Forecasting"], ["Müşteri yönetimi"])
    scored = db.get_job(job["id"])
    assert scored["status"] == "scored"
    assert scored["notes"] == "It's a strong match"          # apostrophe stored once, not doubled
    assert scored["role_profile"] == 2
    assert db.job_keywords(scored) == (["SQL", "Forecasting"], ["Müşteri yönetimi"])
    assert db.count_by_status() == {"scored": 1}


def test_score_keeps_search_role_when_model_gives_none():
    db.insert_job("Dev", "Acme", "Berlin", "jd", "https://example.com/2", role_profile=3)
    job = db.get_jobs_by_status("new")[0]
    db.save_score(job["id"], 5, "ok", None)
    assert db.get_job(job["id"])["role_profile"] == 3


def test_certificates_filtered_by_profile_tags():
    with db._connect() as conn:
        conn.executemany(
            "INSERT INTO certificates (filename, cert_name, issuer, year, tags) VALUES (?,?,?,?,?)",
            [("a.pdf", "Logistics Cert", "IHK", 2023, "logistics,trade"),
             ("b.pdf", "Planning Cert", "APICS", 2022, "planning,data"),
             ("c.pdf", "Old Cert", None, None, "logistics")])
    pid = db.save_role_profile(name="Logistics Analyst", cert_tags="logistics, trade")
    names = [c["cert_name"] for c in db.get_certs_for_role(pid)]
    assert "Logistics Cert" in names and "Planning Cert" not in names
    assert db.cert_lines(pid)[0] == "Logistics Cert — IHK (2023)"


def test_contact_details_and_languages():
    db.set_profile_fields({"full_name": " Jane Doe ", "email": "jane@example.com", "location": "Leipzig"})
    assert db.get_profile()["full_name"] == "Jane Doe"
    assert db.contact_line() == "Leipzig | jane@example.com"

    assert db.get_enabled_languages() == ["en", "de", "tr", "es"]
    db.set_setting("cv_languages", "tr, xx, en")
    assert db.get_enabled_languages() == ["en", "tr"]


def test_base_cv_assignment(tmp_path):
    cv = paths.BASE_CV_DIR / "profile_1_x_en.docx"
    cv.parent.mkdir(parents=True)
    cv.write_bytes(b"docx")
    db.upsert_role_cv(1, "en", paths.relative(cv))
    db.insert_job("A", "B", "C", "jd", "https://example.com/3", role_profile=1, language="en")
    job = db.get_jobs_by_status("new")[0]
    db.update_status(job["id"], "approved")
    assert db.assign_base_cvs_to_approved() == 1
    assert db.get_job(job["id"])["cv_path"] == "cv_outputs/base/profile_1_x_en.docx"
    assert paths.resolve(db.get_job(job["id"])["cv_path"]) == cv


# --- search_id and the delete flows -----------------------------------------------

def _job(url, status="new", search_id=None):
    db.insert_job("Dev", "Acme", "Berlin", "jd", url, search_id=search_id)
    job = [j for j in db.get_jobs_by_status("new") if j["source_url"] == url][0]
    if status != "new":
        db.update_status(job["id"], status)
    return job["id"]


def test_search_id_is_stored_and_optional():
    db.insert_job("Dev", "Acme", "Berlin", "jd", "https://example.com/a", search_id=7)
    db.insert_job("Dev", "Acme", "Berlin", "jd", "https://example.com/b")
    by_url = {j["source_url"]: j for j in db.get_jobs_by_status("new")}
    assert by_url["https://example.com/a"]["search_id"] == 7
    assert by_url["https://example.com/b"]["search_id"] is None


def test_init_db_adds_search_id_to_an_old_database():
    import sqlite3

    paths.DB_PATH.unlink()
    conn = sqlite3.connect(paths.DB_PATH)
    conn.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, company TEXT, "
                 "location TEXT, jd_text TEXT, source_url TEXT UNIQUE, date_found TEXT, "
                 "match_score INTEGER, status TEXT DEFAULT 'new', cv_path TEXT, notes TEXT)")
    conn.execute("INSERT INTO jobs (title, source_url) VALUES ('Old', 'https://example.com/old')")
    conn.commit()
    conn.close()
    db.init_db()
    db.init_db()                                   # a second run must not fail
    assert db.get_jobs_by_status("new")[0]["search_id"] is None


def test_delete_search_jobs_keeps_applied_and_other_searches():
    db.insert_search("linkedin", 1, "https://example.com/s1", "One", "en")
    sid = db.get_all_searches()[0]["id"]
    keep_other = _job("https://example.com/o", search_id=sid + 1)
    keep_applied = _job("https://example.com/p", status="applied", search_id=sid)
    gone = [_job("https://example.com/n", search_id=sid), _job("https://example.com/r", "rejected", sid),
            _job("https://example.com/q", "approved", sid)]
    assert db.count_unapplied_jobs_of_search(sid) == 3
    assert db.delete_unapplied_jobs_of_search(sid) == 3
    assert all(db.get_job(j) is None for j in gone)
    assert db.get_job(keep_applied) and db.get_job(keep_other)
    assert db.count_unapplied_jobs_of_search(sid) == 0


def test_delete_rejected_and_all_jobs():
    _job("https://example.com/1")
    _job("https://example.com/2", "rejected")
    _job("https://example.com/3", "rejected")
    _job("https://example.com/4", "applied")
    assert db.delete_rejected_jobs() == 2
    assert db.count_by_status() == {"new": 1, "applied": 1}
    assert db.delete_all_jobs() == 2
    assert db.count_by_status() == {}


def test_start_over_keeps_cv_key_contact_and_profiles(profiles, master_cv):
    paths.save_env_value("GEMINI_API_KEY", "secret-key")
    db.set_profile_fields({"full_name": "Jane Doe"})
    db.set_setting("cv_languages", "en,de")
    db.insert_search("linkedin", profiles[0]["id"], "https://example.com/s", "One", "en")
    _job("https://example.com/1")
    db.upsert_role_cv(profiles[0]["id"], "en", "cv_outputs/base/x.docx")

    db.start_over()

    assert db.count_by_status() == {} and db.get_all_searches() == [] and db.get_role_cvs() == {}
    assert [p["name"] for p in db.get_role_profiles()] == [p["name"] for p in profiles]
    assert db.get_profile()["full_name"] == "Jane Doe"
    assert db.get_setting("cv_languages") == "en,de"
    assert "secret-key" in paths.ENV_PATH.read_text(encoding="utf-8")
    assert paths.DEFAULT_MASTER_CV.read_text(encoding="utf-8") == master_cv


@pytest.mark.parametrize("status", ["rejected", "approved", "applied"])
def test_a_late_score_does_not_undo_what_the_user_did(status):
    db.insert_job("Planner", "Acme", "Berlin", "JD", "https://example.com/late")
    job = db.get_jobs_by_status("new")[0]
    db.set_status(job["id"], status)
    db.save_score(job["id"], 8, "ok", None)
    after = db.get_job(job["id"])
    assert (after["status"], after["match_score"]) == (status, 8)


@pytest.mark.parametrize("name, slug", [
    ("Business Operations Analyst", "business_operations"),          # never cut inside a word
    ("Data Analyst", "data_analyst"),
    ("Donaudampfschifffahrtskapitaen", "donaudampfschifffahrtska"),
    ("!!!", "profile"),
])
def test_slugs_end_with_a_whole_word(name, slug):
    assert db.slugify(name) == slug
