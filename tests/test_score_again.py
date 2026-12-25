"""After a CV change: old scores are recognised, shown as old, and can be made again or kept."""
import sqlite3
import sys

import pytest
from streamlit.testing.v1 import AppTest

from jobpilot import cv_import, db, home_logic, llm, paths, stopflag
from jobpilot.pipeline import score
from jobpilot.ui import common

OLD_CV = "Alex Demo\nPlanner\n" + "Planned the production of three plants. " * 10
NEW_CV = "Alex Demo\nAnalyst\n" + "Built reports for the sales team. " * 10
ANSWER = '{"score": 9, "reason": "better now", "role_profile": 1, "matched": ["SQL"], "missing": []}'


def add_scored(n: int, points: int = 6) -> int:
    db.insert_job(f"Planner {n}", "Acme", "Berlin", "text", f"https://jobs.test/{n}")
    job_id = db.max_job_id()
    db.save_score(job_id, points, "ok", None, scored_cv=db.cv_hash(db.read_cv()))
    return job_id


@pytest.fixture
def new_cv(fake_llm):
    """Two jobs scored for the old CV, then a new CV."""
    cv_import.use_cv(OLD_CV, "old.docx")
    ids = [add_scored(1, 5), add_scored(2, 7)]
    cv_import.use_cv(NEW_CV, "new.docx")
    return ids


def old_ids() -> list[int]:
    return [j["id"] for j in db.get_old_scores(db.cv_hash(db.read_cv()))]


def test_only_scores_for_another_cv_are_old(new_cv):
    fresh = add_scored(3)
    assert old_ids() == [new_cv[1], new_cv[0]]                 # best first
    db.save_score(fresh, 5, "scored by an add-on that does not say for which CV", None)
    assert fresh not in old_ids()
    db.set_status(new_cv[1], "rejected")
    assert old_ids() == [new_cv[0]]
    cv_import.use_cv(OLD_CV, "old.docx")                       # back to the first CV: its scores are right again
    assert old_ids() == []


def test_scoring_again_replaces_the_scores(new_cv, fake_llm, capsys):
    fake_llm.answers += [ANSWER] * 2
    assert score.run_again() == 0
    assert old_ids() == [] and [db.get_job(i)["match_score"] for i in new_cv] == [9, 9]
    assert "Built reports" in fake_llm.prompts[0]
    log = capsys.readouterr().out
    assert common.progress_from_log(log)["scored"] == 2
    assert home_logic.run_summary(log) == ("success", "2 jobs scored again for your new CV.")
    assert stopflag.lock_holder() is None


def test_a_failure_keeps_the_old_score(new_cv, fake_llm, capsys):
    fake_llm.answers += ["not json", ANSWER]
    assert score.run_again() == 1
    assert db.get_job(new_cv[1])["match_score"] == 7 and old_ids() == [new_cv[1]]
    kind, text = home_logic.run_summary(capsys.readouterr().out)
    assert kind == "warning" and text.startswith("1 job scored again") and "1 problem while scoring" in text


def test_the_ai_limit_ends_the_run(new_cv, fake_llm, monkeypatch, capsys):
    def limit(*args, **kwargs):
        fake_llm.prompts.append("call")
        raise llm.QuotaError("quota")
    monkeypatch.setattr(llm, "generate", limit)
    assert score.run_again() == 1
    assert len(fake_llm.prompts) == 1 and "left=2" in capsys.readouterr().out


def test_stop_and_the_cap(new_cv, fake_llm, monkeypatch, capsys):
    stopflag.request_stop()
    score.run_again()
    log = capsys.readouterr().out
    assert fake_llm.prompts == [] and home_logic.run_summary(log)[1].startswith("Stopped.")
    monkeypatch.setattr(score, "MAX_AGAIN", 1)
    fake_llm.answers.append(ANSWER)
    score.run_again()
    assert old_ids() == [new_cv[0]] and "left=1" in capsys.readouterr().out


def test_it_does_not_run_beside_another_run(new_cv, fake_llm, monkeypatch, capsys):
    monkeypatch.setattr(stopflag, "acquire_lock", lambda: False)
    assert score.run_again() == 1 and fake_llm.prompts == []
    assert home_logic.run_summary(capsys.readouterr().out)[0] == "warning"


def test_the_command_line_option(new_cv, monkeypatch):
    monkeypatch.setattr(score, "run_again", lambda: 7)
    monkeypatch.setattr(sys, "argv", ["score", "--again"])
    with pytest.raises(SystemExit) as end:
        score.main()
    assert end.value.code == 7


def test_scores_from_an_older_version_count_for_the_cv_in_use():
    cv_import.use_cv(OLD_CV, "old.docx")
    job = add_scored(1)
    with sqlite3.connect(paths.DB_PATH) as conn:
        conn.execute("ALTER TABLE jobs DROP COLUMN scored_cv")
    conn.close()
    db.init_db()
    assert old_ids() == []
    cv_import.use_cv(NEW_CV, "new.docx")
    assert old_ids() == [job]


def page_script():
    from jobpilot.ui.app import main
    main()


@pytest.fixture
def page(new_cv, monkeypatch):
    monkeypatch.setattr(common, "scrape_running", lambda: False)
    db.set_setting("data_notice_seen", "fake")
    home_logic.keep_titles()
    at = AppTest.from_function(page_script, default_timeout=30).run()
    assert not at.exception
    return at


def shown(at) -> str:
    return " ".join(m.value for m in at.markdown)


def test_the_page_offers_to_score_again(page, monkeypatch):
    started = []
    monkeypatch.setattr(common, "start_score_again", lambda: started.append(1))
    assert "The scores of 2 jobs still belong to the old one." in shown(page)
    assert shown(page).count("score from your old CV") == 2
    page.button(key="score_again").click().run()
    assert started == [1] and not page.exception


def test_the_page_can_keep_the_scores(page):
    page.button(key="keep_scores").click().run()
    assert "old CV" not in shown(page) and "keep_scores" not in {b.key for b in page.button}
    assert old_ids() == []
