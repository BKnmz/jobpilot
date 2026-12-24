"""The form filler must never submit an application or mark one as applied on its own."""
import sys

import pytest

from jobpilot import apply, db, paths


class FakeLocator:
    """Stands for any element: records every click with the selector that found it."""

    def __init__(self, selector, clicks):
        self.selector, self.clicks = selector, clicks
        self.first = self

    def click(self, **_):
        self.clicks.append(self.selector)

    def count(self):
        return 1

    def is_visible(self, **_):
        return True

    def fill(self, *_):
        pass

    def type(self, *_, **__):
        pass

    def set_input_files(self, *_):
        pass

    def inner_text(self):
        return "Submit application"


class FakePage:
    def __init__(self, clicks):
        self.clicks = clicks

    def goto(self, *_, **__):
        pass

    def locator(self, selector):
        return FakeLocator(selector, self.clicks)


class FakeBrowser:
    """Playwright, browser and context in one."""

    def __init__(self):
        self.clicks, self.closed = [], False
        self.chromium = self
        self.pages = [FakePage(self.clicks)]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def launch(self, **_):
        return self

    launch_persistent_context = launch

    def new_page(self):
        return self.pages[0]

    def close(self):
        self.closed = True


def run(monkeypatch, url, answers):
    """Run `python -m jobpilot.apply` for one approved job; answers are typed in order."""
    cv = paths.HOME / "cv.docx"
    cv.write_bytes(b"x")
    db.insert_job("Demand Planner", "Acme", "Berlin", "jd", url)
    job_id = db.get_jobs_by_status("new")[0]["id"]
    db.set_status(job_id, "approved")
    with db._connect() as conn:
        conn.execute("UPDATE jobs SET cv_path=? WHERE id=?", (str(cv), job_id))
    paths.EDGE_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    browser, typed = FakeBrowser(), iter(answers)

    def fake_input(_prompt=""):
        answer = next(typed)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(apply, "sync_playwright", lambda: browser)
    monkeypatch.setattr(apply.time, "sleep", lambda _s: None)
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(sys, "argv", ["apply", "--job-id", str(job_id)])
    try:
        apply.main()
    except SystemExit as exc:
        assert not exc.code
    return browser, db.get_job(job_id)["status"]


URLS = ["https://www.linkedin.com/jobs/view/1/", "https://www.stepstone.de/stellenangebote--x.html",
        "https://jobs.example.com/1"]


@pytest.mark.parametrize("url", URLS)
@pytest.mark.parametrize("answer, status", [("y", "applied"), ("n", "approved"), ("", "approved")])
def test_never_submits_and_marks_only_on_yes(monkeypatch, url, answer, status):
    browser, result = run(monkeypatch, url, ["", answer])
    assert result == status
    assert browser.closed
    # opening the form ("Easy Apply" / "Jetzt bewerben") is the only click allowed
    assert len(browser.clicks) <= 1
    assert not [c for c in browser.clicks if "submit" in c.lower() or "absenden" in c.lower()]


@pytest.mark.parametrize("url", URLS[:2])
def test_cancel_changes_nothing(monkeypatch, url):
    browser, result = run(monkeypatch, url, [KeyboardInterrupt()])
    assert result == "approved" and browser.closed
