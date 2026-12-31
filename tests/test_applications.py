"""My applications, the Excel export, undoing "applied", and a brand-new installation."""
import io
import os
from datetime import date, timedelta

from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from jobpilot import applications, db, export_xlsx, home_logic, launcher, paths


def job(title="Planner", url="https://jobs.invalid/1", status=None, company="Acme"):
    db.insert_job(title, company, "Berlin", "A description", url)
    job_id = db.max_job_id()
    for step in {None: [], "approved": ["approved"], "applied": ["approved", "applied"]}[status]:
        db.set_status(job_id, step)
    return job_id


def test_rows_due_first_and_stable_while_editing():
    old, due = job(url="https://jobs.invalid/1", status="applied"), job(url="https://jobs.invalid/2", status="applied")
    newest = job(url="pasted://3", status="applied")
    db.set_follow_up(due, date.today() - timedelta(days=1))
    rows = applications.applied_rows()
    assert [r["id"] for r in rows] == [due, newest, old]
    assert rows[0]["due"] and rows[1]["link"] is None and rows[2]["applied_on"] == date.today()
    assert [r["id"] for r in applications.keep_order([old, due], rows)] == [newest, old, due]


def test_edits_are_saved_by_job_id():
    first, second = job(url="https://jobs.invalid/1", status="applied"), job(url="https://jobs.invalid/2", status="applied")
    applications.save_edits([second, first], {"0": {"status": "Interview", "note": "Call on Monday"},
                                              "1": {"follow_up_on": "2030-01-02"}})
    assert db.get_job(second)["status"] == "interview" and db.get_job(first)["follow_up_on"] == "2030-01-02"
    assert [e["note"] for e in db.get_job_events(second) if e["note"]] == ["Call on Monday"]
    assert [e["status"] for e in applications.history(second)] == ["applied", "interview", "interview"]


def test_undo_applied_only_while_nothing_happened_since():
    job_id = job(status="applied")
    assert db.undo_applied(job_id)
    row = db.get_job(job_id)
    assert row["status"] == "approved" and row["follow_up_on"] is None
    assert [e["status"] for e in db.get_job_events(job_id)] == ["approved"]
    db.set_status(job_id, "applied")
    db.add_job_note(job_id, "sent by mail")
    assert not db.undo_applied(job_id) and db.get_job(job_id)["status"] == "applied"


def test_export_writes_text_never_formulas_and_real_dates():
    sent = job('=HYPERLINK("x")', "pasted://1", "applied", company="+Acme")
    db.add_job_note(sent, "@first\x07")
    job("Buyer", "https://jobs.invalid/2", "approved")
    sheet = load_workbook(io.BytesIO(export_xlsx.build())).active
    head = [c.value for c in sheet[1]]
    rows = {r[3].value: dict(zip(head, r)) for r in sheet.iter_rows(min_row=2)}
    applied = rows["Applied"]
    assert applied["Job title"].value == '=HYPERLINK("x")' and applied["Job title"].data_type == "s"
    assert applied["Company"].data_type == "s" and applied["Link"].value is None
    assert applied["Date applied"].value.date() == date.today() and applied["Date applied"].is_date
    assert applied["Notes"].value == f"{date.today().isoformat()}: @first"
    ready = rows["Ready to send"]
    assert ready["Link"].hyperlink.target == "https://jobs.invalid/2"
    assert sheet.freeze_panes == "A2" and sheet["A1"].font.bold
    assert export_xlsx.file_name(date(2026, 1, 2)) == "JobPilot applications 2026-01-02.xlsx"


def test_weak_matches_are_only_scored_jobs():
    assert home_logic.is_weak({"status": "scored", "match_score": 4})
    assert not home_logic.is_weak({"status": "scored", "match_score": 5})
    assert not home_logic.is_weak({"status": "new", "match_score": None})


def page_script():
    from jobpilot.ui.app import main
    main()


def test_a_new_installation_shows_nothing_made_up(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    paths.DB_PATH.unlink()                                  # as it really starts: sample profile and all
    launcher.first_run_setup(paths.HOME, paths.REPO_ROOT)
    at = AppTest.from_function(page_script, default_timeout=60).run()
    assert not at.exception
    assert not db.count_by_status() and not db.get_all_searches() and not db.get_tracked_jobs()
    elements = [*at.markdown, *at.caption, *at.info, *at.success]
    shown = " ".join([e.value for e in elements] + [e.label for e in at.expander])
    for made_up in (paths.SAMPLE_PROFILE_NAME, "Marcus Vance", "example.com", "master_cv"):
        assert made_up not in shown
    assert at.multiselect[0].value == [] and "My applications (0)" in shown


def test_the_folder_of_a_cv_opens_from_the_history(monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    cv = paths.HOME / "history" / "cv.docx"
    cv.parent.mkdir()
    cv.write_bytes(b"x")
    job_id = job(status="applied")
    db.update_cv_path(job_id, paths.relative(cv))
    at = AppTest.from_function(page_script, default_timeout=60).run()
    at.button(key=f"hist_open_{job_id}").click().run()
    assert not at.exception and opened == [str(cv.parent)]

