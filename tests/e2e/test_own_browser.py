"""The find run inside a browser that is already open, over a real debugging connection. The browser is
headless with a throwaway profile; sites are hand-made fixtures. No network, no window."""
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from jobpilot import browser, db, linkedin as li, scraper
from jobpilot.pipeline import find
from jobpilot.portals import base as pbase
from linkedin_fixtures import result_page
from portal_fixtures import indeed_search_page
from test_find_flow import GOOD, IND_CARDS, IND_DETAILS, IND_URL, LI_DETAILS, LI_JOBS, LI_URL

pytestmark = pytest.mark.e2e
USER_TAB = "data:text/html,<title>Mine</title><p>my own page</p>"


@pytest.fixture
def open_edge(tmp_path, monkeypatch):
    found = browser.installed()
    if not found:
        pytest.skip("Edge or Chrome is not installed")
    b = browser.Installed(found[0].label, found[0].scheme, found[0].exe, tmp_path / "profile")
    proc = subprocess.Popen([str(b.exe), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={b.data_dir}",
                             "--no-first-run", "--disable-extensions", "--disable-sync",
                             "--disable-features=msImplicitSignin",
                             "--edge-skip-compat-layer-relaunch",   # else Edge restarts itself and outlives kill()
                             USER_TAB])
    deadline = time.time() + 20
    while not b.endpoint():
        assert time.time() < deadline, "the browser did not open its port"
        time.sleep(0.2)
    monkeypatch.setenv("JOBPILOT_BROWSER_MODE", "own")
    monkeypatch.setattr(browser, "_known", lambda: [b])
    yield b
    proc.kill()
    proc.wait(10)


def in_thread(function):
    """Playwright's sync API runs once per thread, and the other browser tests keep theirs open in this one."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(function).result()


def test_a_find_run_uses_its_own_tabs_and_leaves_the_users_tab(open_edge, monkeypatch, profiles, master_cv,
                                                               fake_llm, capsys):
    def handler(route):
        body = (indeed_search_page(IND_CARDS, IND_DETAILS) if "indeed.com" in route.request.url
                else result_page(LI_JOBS, LI_DETAILS))
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    connects, seen = [], []
    real_connect, real_new_tab = browser.connect, browser.new_tab

    def connect(pw):
        connection = real_connect(pw)
        connects.append(connection)
        connection.contexts[0].route("**/*", handler)
        return connection

    def new_tab(connection):
        page = real_new_tab(connection)
        seen.append((page.evaluate("document.visibilityState"), page.evaluate("document.hasFocus()")))
        return page

    monkeypatch.setattr(browser, "connect", connect)
    monkeypatch.setattr(browser, "new_tab", new_tab)
    monkeypatch.setattr(scraper, "_settle", lambda page, pause=2.0, **kw: None)
    monkeypatch.setattr(li, "pause", lambda: 0.0)
    monkeypatch.setattr(pbase, "pause", lambda: 0.0)
    monkeypatch.setattr(li, "PAGE_SIZE", 3)
    monkeypatch.setattr(find, "POLL_SECONDS", 0.01)
    db.insert_search("linkedin", profiles[0]["id"], LI_URL, "LI", "en")
    db.insert_search("indeed", profiles[0]["id"], IND_URL, "IND", "de")
    fake_llm.answers += [GOOD] * 4

    assert in_thread(lambda: find.run(top_n=4)) == 0
    out = capsys.readouterr().out
    assert "Find: listed=4 read=4 scored=4 errors=0 blocked=-" in out
    assert len(connects) == 1 and seen == [("visible", True)] * 2

    assert open_edge.endpoint(), "the user's browser was closed"
    monkeypatch.setattr(browser, "connect", real_connect)

    def tabs():
        with scraper.browser_session() as connection:
            return [(t.url, t.title()) for t in browser.tab_infos(connection)]

    assert in_thread(tabs) == [(USER_TAB, "Mine")]
