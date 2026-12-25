"""Limits and failure handling of a find run: pacing, quota, timeouts, unreadable jobs, tabs, locks."""
import sys
from unittest.mock import MagicMock

import pytest

from jobpilot import db, llm, scraper, stopflag
from jobpilot.pipeline import find, score
from jobpilot.portals import base as pbase, indeed

from test_find import GOOD, add_job, fake_scraper  # noqa: F401  (fixture)

IND = "https://de.indeed.com/jobs?q="


class Tab:
    """A fake browser tab; `fail` is raised by goto."""

    def __init__(self, url="about:blank", title="Jobs", fail=None, log=None):
        self.url, self._title, self.fail = url, title, fail
        self.log = [] if log is None else log

    def goto(self, url, **kwargs):
        self.log.append(("goto", url))
        self.url = url
        if self.fail:
            raise self.fail
        return MagicMock(status=200)

    def title(self):
        return self._title

    def evaluate(self, *args):
        return ""

    def is_closed(self):
        return False


@pytest.fixture
def browser(monkeypatch):
    """A fake CDP browser: browser.pages are the open tabs, browser.new() makes the next one."""
    fake = MagicMock()
    fake.pages, fake.log = [], []
    fake.new = lambda: Tab(log=fake.log)
    ctx = MagicMock(pages=fake.pages)

    def new_page():
        tab = fake.new()
        fake.pages.append(tab)
        return tab

    ctx.new_page = new_page
    pw = MagicMock()
    pw.chromium.connect_over_cdp.return_value.contexts = [ctx]
    manager = MagicMock()
    manager.__enter__.return_value = pw
    monkeypatch.setattr(scraper, "sync_playwright", lambda: manager)
    monkeypatch.setattr(scraper, "_is_edge_running", lambda: True)
    monkeypatch.setattr(scraper, "_wait_for_results", lambda *a: None)
    monkeypatch.setattr(pbase, "pause", lambda: 3.0)
    monkeypatch.setattr(scraper.time, "sleep", lambda s: fake.log.append(("sleep", s)))
    return fake


def add_searches(*words):
    for word in words:
        db.insert_search("indeed", 1, IND + word, word, "en")


def test_a_pause_comes_before_each_further_search(browser):
    add_searches("a", "b", "c")
    scraper.open_missing_searches(set())
    assert browser.log == [("goto", IND + "a"), ("sleep", 3.0), ("goto", IND + "b"),
                           ("sleep", 3.0), ("goto", IND + "c")]


def test_stop_during_that_pause_opens_nothing_more(browser, monkeypatch):
    add_searches("a", "b")
    monkeypatch.setattr(scraper.time, "sleep", lambda s: stopflag.request_stop())
    scraper.open_missing_searches(set())
    assert browser.log == [("goto", IND + "a")]


def test_a_tab_on_a_later_page_is_left_alone_and_the_new_tab_is_scraped(browser, monkeypatch):
    add_searches("a")
    moved = Tab(IND + "a&start=20", log=browser.log)
    browser.pages.append(moved)
    scraper.open_missing_searches(set())
    assert moved.url == IND + "a&start=20" and [t.url for t in browser.pages] == [moved.url, IND + "a"]
    scraped = []
    monkeypatch.setattr(scraper, "_scrape_portal_tab",
                        lambda portal, page, **kw: scraped.append(page.url) or (0, 0))
    scraper.scrape_open_tabs()
    assert scraped == [IND + "a"]
    scraper.open_missing_searches(set())                  # the first-page tab counts: no third tab
    assert len(browser.pages) == 2


def test_a_tab_left_open_is_loaded_again_once_per_run(browser):
    add_searches("a", "b")
    scraper.open_missing_searches(set())
    browser.log.clear()
    scraper.open_missing_searches(set())                  # the tabs still show the last run's results
    assert browser.log == [("goto", IND + "a"), ("sleep", 3.0), ("goto", IND + "b")]
    assert len(browser.pages) == 2


def test_a_find_run_reads_only_tabs_of_active_searches(browser, monkeypatch):
    add_searches("madrid", "off")
    db.toggle_search(next(s["id"] for s in db.get_all_searches() if s["label"] == "off"))
    browser.pages += [Tab(IND + "berlin", log=browser.log), Tab(IND + "off", log=browser.log)]
    scraped = []
    monkeypatch.setattr(scraper, "_scrape_portal_tab",
                        lambda portal, page, **kw: scraped.append((page.url, kw["search_id"])) or (0, 0))
    scraper.open_missing_searches(set())
    scraper.scrape_open_tabs(scraper.ScrapeOptions(only_searches=True))
    assert scraped == [(IND + "madrid", db.get_active_searches()[0]["id"])]


def test_a_search_is_found_again_when_the_site_rewrites_its_address(browser, monkeypatch):
    class Rewriting(Tab):
        def goto(self, url, **kwargs):
            super().goto(url, **kwargs)
            self.url = "https://de.indeed.com/jobs?q=rewritten"

    add_searches("a")
    browser.new = lambda: Rewriting(log=browser.log)
    scraped = []
    monkeypatch.setattr(scraper, "_scrape_portal_tab",
                        lambda portal, page, **kw: scraped.append(kw["search_id"]) or (0, 0))
    scraper.open_missing_searches(set())
    scraper.scrape_open_tabs(scraper.ScrapeOptions(only_searches=True))
    assert scraped == [db.get_active_searches()[0]["id"]]


LI = "https://www.linkedin.com/jobs/search/?keywords="


class LinkedInTab(Tab):
    """`logged_in` is shared by all tabs; a tab shows the state it was loaded in."""
    logged_in = False

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.public = True

    def _load(self):
        self.public = not LinkedInTab.logged_in
        if self.public:
            self.url += "&position=1&pageNum=0"

    def goto(self, url, **kwargs):
        response = super().goto(url, **kwargs)
        self._load()
        return response

    def reload(self, **kwargs):
        self.log.append(("reload", self.url))
        self.url = self.url.split("&position")[0]
        self._load()

    def evaluate(self, script, *args):
        return self.public if script == scraper.li.JS_SIGNED_OUT else ""


def test_linkedin_without_a_login_asks_for_it_and_goes_on_afterwards(browser, monkeypatch):
    for word in ("planner", "analyst"):
        db.insert_search("linkedin", 1, LI + word, word, "en")
    monkeypatch.setattr(LinkedInTab, "logged_in", False)
    browser.new = lambda: LinkedInTab(log=browser.log)
    monkeypatch.setattr(scraper, "_wait_for_results", lambda page, portal, response, blocked:
                        blocked.add(portal.name) if scraper._block_reason(page, portal) else None)
    blocked: set[str] = set()
    scraper.open_missing_searches(blocked)
    assert blocked == {"linkedin"} and [t.url for t in browser.pages] == [LI + "planner&position=1&pageNum=0"]

    blocked = set()                                       # "Continue" without a login: asked again, one page load
    browser.log.clear()
    scraper.open_missing_searches(blocked)
    assert blocked == {"linkedin"} and [x[0] for x in browser.log if x[0] != "sleep"] == ["reload"]

    monkeypatch.setattr(LinkedInTab, "logged_in", True)
    blocked = set()
    scraper.open_missing_searches(blocked)
    assert blocked == set() and [t.url for t in browser.pages] == [LI + "planner", LI + "analyst"]


def test_a_signed_out_linkedin_tab_does_not_matter_when_linkedin_is_switched_off(browser, monkeypatch):
    monkeypatch.setattr(LinkedInTab, "logged_in", False)
    add_searches("a")
    browser.pages.append(LinkedInTab(url=LI + "planner", log=browser.log))
    blocked: set[str] = set()
    scraper.open_missing_searches(blocked)
    assert blocked == set() and browser.log == [("goto", IND + "a")]


def test_a_public_linkedin_tab_belongs_to_its_own_search():
    searches = [dict(id=n, search_url=LI + word + "&f_TPR=r604800") for n, word in enumerate(("planner", "analyst"))]
    tab = LI + "analyst&f_TPR=r604800&position=1&pageNum=0&original_referer="
    assert scraper._match_search(tab, searches)["id"] == 1


def test_the_tab_goes_back_to_where_the_list_pass_found_it(monkeypatch):
    monkeypatch.setattr(scraper.time, "sleep", lambda s: None)
    tab = Tab(IND + "a&start=20")
    scraper._restore_page(tab, IND + "a", 0)
    assert tab.url == IND + "a"
    tab.log.clear()
    scraper._restore_page(tab, IND + "a", 0)
    assert tab.log == []


def test_after_a_timeout_the_site_gets_no_further_search(browser):
    add_searches("a", "b")
    browser.new = lambda: Tab(fail=scraper.PlaywrightTimeout("Timeout 25000ms"), log=browser.log)
    blocked: set[str] = set()
    scraper.open_missing_searches(blocked)
    assert browser.log == [("goto", IND + "a")] and blocked == set()


def test_a_failed_goto_is_still_checked_for_a_block(browser):
    add_searches("a", "b")
    browser.new = lambda: Tab(title="Just a moment...", fail=RuntimeError("net::ERR_ABORTED"), log=browser.log)
    blocked: set[str] = set()
    scraper.open_missing_searches(blocked)
    assert blocked == {"indeed"} and browser.log == [("goto", IND + "a")]


def test_an_unreadable_job_is_dropped_from_automatic_reading_after_two_failures(monkeypatch, profiles):
    url = indeed.PORTAL.view_url("abc", IND)
    db.insert_listed_job("Planner", "Example GmbH", "Berlin", url)
    monkeypatch.setattr(pbase, "pause", lambda: 0.0)
    monkeypatch.setattr(scraper, "_settle", lambda *a, **kw: None)
    tab = Tab(IND + "a", fail=RuntimeError("boom"))
    for expected in (1, 0):
        scraper.STATS.update(listed=0, read=0, attempts=0)
        scraper._portal_read_details(indeed.PORTAL, tab, MagicMock(), IND + "a", [("abc", url)])
        assert len(db.get_unread_listed()) == expected
    assert db.count_by_status() == {"listed": 1}          # still there


def test_the_old_linkedin_readers_respect_the_top_n(monkeypatch, profiles):
    monkeypatch.setattr(scraper.time, "sleep", lambda s: None)
    monkeypatch.setattr(scraper.li, "pause", lambda: 0.0)
    monkeypatch.setattr(scraper, "_goto_checked", lambda *a, **kw: None)
    monkeypatch.setattr(scraper.li, "read_view_page",
                        lambda page: {"title": "Planner", "company": "E", "location": "B", "description": "Text"})
    page = MagicMock()
    page.evaluate.side_effect = lambda script, *a: ["1", "2", "3"]
    scraper.STATS.update(listed=0, read=0, attempts=0)
    added, _, _ = scraper._scrape_by_ids(page, MagicMock(), "u", None, "en", opts=scraper.ScrapeOptions(top_n=1))
    assert added == 1 and scraper.STATS["attempts"] == 1

    cards = [MagicMock(**{"get_attribute.return_value": str(n)}) for n in (7, 8, 9)]
    monkeypatch.setattr(scraper, "_scroll_linkedin_panel", lambda *a, **kw: [])
    detail = MagicMock(**{"inner_text.return_value": "Planner"})
    page = MagicMock(**{"query_selector_all.return_value": cards, "query_selector.return_value": detail})
    scraper.STATS.update(listed=0, read=0, attempts=0)
    added, _, _ = scraper._scrape_legacy_cards(page, cards, None, "en", opts=scraper.ScrapeOptions(top_n=2))
    assert added == 2 and scraper.STATS["attempts"] == 2
    assert not cards[2].click.called


def test_the_first_quota_error_stops_scoring(fake_scraper, monkeypatch, capsys):
    calls = []

    def exhausted(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("429 RESOURCE_EXHAUSTED quota")

    monkeypatch.setattr(llm, "RETRY_DELAY", 0)
    monkeypatch.setattr(fake_scraper.llm, "generate", exhausted)
    fake_scraper.read = lambda opts: [add_job(n) for n in range(3)]
    find.run()
    out = capsys.readouterr().out
    assert len(calls) == 3 and "errors=1" in out          # one job, three tries
    assert out.count("Scoring stopped at the AI limit") == 1 and db.count_by_status() == {"new": 3}


def test_a_working_fallback_model_replaces_the_dead_one_for_the_process(fake_llm, monkeypatch):
    tried = []

    def generate(prompt, *, model, **kwargs):
        tried.append(model)
        if model == "dead":
            raise RuntimeError("404 NOT_FOUND")
        return "ok"

    monkeypatch.setattr(fake_llm, "generate", generate)
    db.set_setting("model_write_fake", "dead")
    assert llm.generate("a") == "ok" and llm.generate("b") == "ok"
    assert tried == ["dead", "fake-1", "fake-1"]
    assert db.get_setting("model_write_fake") == "dead"   # the saved choice is kept


def test_stop_ends_the_retry_wait(fake_llm, monkeypatch):
    waited, pressed, calls = [], [], []

    def generate(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("429 rate limit")

    monkeypatch.setattr(fake_llm, "generate", generate)
    monkeypatch.setattr(llm.time, "sleep", lambda s: waited.append(s) or pressed.append(1))
    monkeypatch.setattr(llm, "stop_check", lambda: bool(pressed))
    with pytest.raises(llm.QuotaError):
        llm.generate("a")
    assert waited == [0.5] and len(calls) == 1            # no 15 s wait, no retry, no fallback


def test_gemini_requests_have_a_timeout(monkeypatch):
    import google.genai as genai

    client = MagicMock()
    client.return_value.__enter__.return_value.models.generate_content.return_value.text = "ok"
    monkeypatch.setattr(genai, "Client", client)
    provider = llm.GeminiProvider()
    monkeypatch.setattr(provider, "require_key", lambda: "k")
    provider.generate("hi", model="m")
    assert client.call_args.kwargs["http_options"].timeout == llm.GEMINI_TIMEOUT_MS == 120_000


def test_score_alone_refuses_during_a_find_run(fake_scraper, monkeypatch, capsys):
    seen = []

    def read(opts):
        monkeypatch.setattr(sys, "argv", ["score"])
        with pytest.raises(SystemExit) as exit_:
            score.main()
        seen.append(exit_.value.code)

    fake_scraper.read = read
    find.run()
    assert seen == [1] and "A find run is active" in capsys.readouterr().out
    assert not stopflag.FIND_FILE.exists() and llm.stop_check is None
