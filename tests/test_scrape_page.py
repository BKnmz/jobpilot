"""The Scrape page while a scrape runs, driven in-process with Streamlit's AppTest (no browser).

A fake process stands in for the scraper; its log file is what the page reads progress from."""
import pytest
from streamlit.testing.v1 import AppTest

from jobpilot import db, stopflag
from jobpilot.ui import common


class FakeProc:
    def __init__(self, running=True):
        self.running = running

    def poll(self):
        return None if self.running else 0


def page_script():
    from jobpilot.ui.tabs import scrape
    scrape.render()


def run_page():
    at = AppTest.from_function(page_script, default_timeout=30)
    at.run()
    return at


def test_running_scrape_shows_progress_and_a_stop_button(monkeypatch):
    common.SCRAPE_LOG.write_text("Listing page 1/3\n  Page 1: 25 cards, 25 new\nReading 7/15\n  + A @ B\n", encoding="utf-8")
    monkeypatch.setitem(common.SCRAPE_RUN, "proc", FakeProc())
    at = run_page()
    assert not at.exception
    assert [b.label for b in at.button if b.key == "scrape_stop"] == ["⏹ Stop"]
    ready = [b for b in at.button if b.label == "⚡ Ready to Scrape"][0]
    assert ready.disabled                                       # no second run while one is going
    progress = at.get("progress")[0].proto
    assert progress.value == 46 and "Reading 7/15" in progress.text      # 7/15, as a percentage


def test_stop_button_drops_the_stop_flag(monkeypatch):
    common.SCRAPE_LOG.write_text("Reading 2/15\n", encoding="utf-8")
    monkeypatch.setitem(common.SCRAPE_RUN, "proc", FakeProc())
    at = run_page()
    assert not stopflag.stop_requested()
    [b for b in at.button if b.key == "scrape_stop"][0].click().run()
    assert stopflag.stop_requested()
    stopflag.clear_stop()


def test_finished_scrape_shows_its_log_and_the_block_message(monkeypatch):
    common.SCRAPE_LOG.write_text("Listing page 1/3\nLinkedIn is asking for a login or security check. Open it.\n",
                                 encoding="utf-8")
    monkeypatch.setitem(common.SCRAPE_RUN, "proc", FakeProc(running=False))
    at = run_page()
    assert any("asked for a login or security check" in w.value for w in at.warning)
    assert common.SCRAPE_RUN["proc"] is None
    assert not at.get("progress")


def add_listed(search_id, count, flags=()):
    tag = 5 if flags else 1
    for n in range(count):
        db.insert_listed_job(f"T{search_id}-{n}", "Acme", "Berlin", f"https://www.linkedin.com/jobs/view/{search_id or 0}{tag}{n}/",
                             search_id=search_id, card_flags=list(flags))


def test_read_next_counts_only_jobs_of_searches_open_in_a_tab(monkeypatch):
    add_listed(1, 2); add_listed(1, 1, flags=["viewed"]); add_listed(2, 5); add_listed(None, 4); add_listed(99, 4)
    monkeypatch.setattr(common, "open_search_ids", lambda: {1})
    at = run_page()
    assert any("3 more jobs listed but not read yet" in m.value for m in at.markdown)   # viewed ones count too
    assert [b.label for b in at.button if b.key == "read_next"] == ["Read details for next 3"]


def test_read_next_is_not_offered_when_no_search_is_open(monkeypatch):
    add_listed(1, 2); add_listed(None, 3)
    monkeypatch.setattr(common, "open_search_ids", lambda: set())
    at = run_page()
    assert not [b for b in at.button if b.key == "read_next"]
    assert not any("listed but not read yet" in m.value for m in at.markdown)
    assert any("Open their searches in the browser" in c.value for c in at.caption)


@pytest.mark.parametrize("result, kind, text", [
    ("Result: listed=75 read=12 unread=3", "success", "Read 12 job(s)"),
    ("Result: listed=75 read=0 unread=75", "warning", "could not read any description"),
    ("Result: listed=0 read=0 unread=0", "warning", "No new jobs were found"),
    ("Result: listed=9 read=0 unread=9 list_only=1", "success", "Listed 9 job(s)"),
    ("Another scrape is already running (process 5).", "warning", "Another scrape is already running"),
    ("Listing page 1/3", "warning", "ended without a result"),
])
def test_finished_run_shows_success_only_when_something_was_read(monkeypatch, result, kind, text):
    common.SCRAPE_LOG.write_text(result + "\n", encoding="utf-8")
    monkeypatch.setitem(common.SCRAPE_RUN, "proc", FakeProc(running=False))
    at = run_page()
    shown = [e.value for e in getattr(at, kind)]
    assert any(text in v for v in shown), (kind, shown)


def test_ready_to_scrape_passes_top_n_and_the_ai_choice(monkeypatch):
    started = []
    monkeypatch.setattr(common, "start_scrape", lambda args: started.append(args))
    at = run_page()
    [b for b in at.button if b.label == "⚡ Ready to Scrape"][0].click().run()
    assert started == [["--top", "15"]]
    at.slider[0].set_value(25).run()
    at.checkbox[0].check().run()
    [b for b in at.button if b.label == "⚡ Ready to Scrape"][0].click().run()
    assert started[-1] == ["--top", "25", "--ai-prerank"]


def test_read_next_starts_the_read_listed_run(monkeypatch):
    add_listed(1, 3)
    monkeypatch.setattr(common, "open_search_ids", lambda: {1})
    started = []
    monkeypatch.setattr(common, "start_scrape", lambda args: started.append(args))
    at = run_page()
    at.slider[0].set_value(5).run()                              # next 5, but only 3 are waiting
    [b for b in at.button if b.key == "read_next"][0].click().run()
    assert started == [["--read-listed", "3"]]
