"""Working in the browser the user has open: finding it, the one permission per run, own tabs only."""
import contextlib
import json
import socket
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from streamlit.testing.v1 import AppTest

from jobpilot import browser, db, home_logic, paths, scraper
from jobpilot.pipeline import find

IND = "https://de.indeed.com/jobs?q="


@pytest.fixture
def edge(tmp_path, monkeypatch):
    """An installed Edge with an empty data folder, in the mode that uses the open browser."""
    monkeypatch.setenv("JOBPILOT_BROWSER_MODE", "own")
    exe = tmp_path / "msedge.exe"
    exe.write_text("")
    b = browser.Installed("Edge", "edge", exe, tmp_path)
    monkeypatch.setattr(browser, "_known", lambda: [b])
    return b


def turn_switch_on(b):
    state = {"devtools": {"remote_debugging": {"user-enabled": True}}}
    (b.data_dir / "Local State").write_text(json.dumps(state), encoding="utf-8")


def test_the_state_follows_the_switch_and_the_port(edge):
    assert browser.find() == (browser.SWITCH_OFF, edge)
    turn_switch_on(edge)
    assert browser.find() == (browser.CLOSED, edge)
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        (edge.data_dir / "DevToolsActivePort").write_text(f"{port}\n/devtools/browser/abc")
        assert edge.endpoint() == f"ws://127.0.0.1:{port}/devtools/browser/abc"
        assert browser.find() == (browser.READY, edge)
    assert browser.find() == (browser.CLOSED, edge)          # the file of a closed browser stays behind


def test_no_browser_installed(edge, monkeypatch):
    monkeypatch.setattr(browser, "_known", lambda: [])
    assert browser.find() == (browser.MISSING, None)
    assert scraper.start_browser() is False


def test_with_the_switch_off_nothing_is_started(edge, monkeypatch, capsys):
    monkeypatch.setattr(browser.subprocess, "Popen", MagicMock(side_effect=AssertionError))
    assert scraper.start_browser() is False
    assert "edge://inspect/#remote-debugging" in capsys.readouterr().out


def test_a_closed_browser_is_started_the_normal_way(edge, monkeypatch):
    turn_switch_on(edge)
    started = []
    monkeypatch.setattr(browser.subprocess, "Popen", started.append)
    states = iter([(browser.CLOSED, edge), (browser.CLOSED, edge), (browser.READY, edge)])
    monkeypatch.setattr(browser, "find", lambda: next(states))
    assert scraper.start_browser() is True
    assert started == [[str(edge.exe)]]                       # no other profile, no extra options


class Tab:
    def __init__(self, url="about:blank"):
        self.url, self.closed = url, False

    def goto(self, url, **kw):
        self.url = url

    def is_closed(self):
        return self.closed

    def close(self):
        self.closed = True

    def reload(self, **kw):
        raise AssertionError("a tab was reloaded")


@pytest.fixture
def open_browser(edge, monkeypatch):
    """The user's browser with two tabs of their own; .connects counts the permission questions."""
    fake = SimpleNamespace(connects=0, opened=[], users=[Tab(IND + "planner"), Tab("https://www.linkedin.com/login")])
    connection = SimpleNamespace(contexts=[SimpleNamespace(pages=fake.users)])

    def connect(pw):
        fake.connects += 1
        return connection

    def new_tab(conn):
        fake.opened.append(Tab())
        return fake.opened[-1]

    monkeypatch.setattr(scraper, "sync_playwright", lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(scraper, "_is_edge_running", lambda: True)
    monkeypatch.setattr(browser, "connect", connect)
    monkeypatch.setattr(browser, "new_tab", new_tab)
    monkeypatch.setattr(scraper, "_wait_for_results", lambda *a: None)
    monkeypatch.setattr(scraper, "_block_reason", lambda page, portal: None)
    monkeypatch.setattr(scraper.time, "sleep", lambda s: None)
    return fake


def test_one_permission_per_run_and_the_users_tabs_are_left_alone(open_browser, monkeypatch, profiles):
    db.insert_search("indeed", 1, IND + "planner", "planner", "en")
    db.insert_search("indeed", 1, IND + "analyst", "analyst", "en")
    db.insert_listed_job("Planner", "Acme", "Berlin", "https://de.indeed.com/viewjob?jk=a1", search_id=1)
    before = [t.url for t in open_browser.users]
    scraped, read = [], []
    monkeypatch.setattr(scraper, "_scrape_portal_tab", lambda portal, page, **kw: scraped.append(page) or (0, 0))
    monkeypatch.setattr(scraper, "_settle", lambda *a, **kw: None)
    monkeypatch.setattr(scraper, "_portal_read_details", lambda portal, page, *a: read.append(page) or 1)
    monkeypatch.setattr(scraper.portals.for_url(IND), "new_guard", lambda page: MagicMock())
    monkeypatch.setitem(scraper.STATS, "attempts", 0)
    assert find._read(5, set()) is True
    assert open_browser.connects == 1
    assert scraped == open_browser.opened and len(scraped) == 2 and read == [scraped[0]]
    assert all(t.closed for t in open_browser.opened)
    assert [t.url for t in open_browser.users] == before and not any(t.closed for t in open_browser.users)


def test_one_tab_stays_open_for_a_site_that_wants_a_login(open_browser, monkeypatch):
    with scraper.browser_session() as conn:
        for word in ("a", "b"):
            scraper._new_tab(conn).goto(IND + word)
        monkeypatch.setattr(scraper, "_block_reason", lambda page, portal: "captcha")
    assert [t.closed for t in open_browser.opened] == [False, True]
    assert scraper._OWN_TABS == [] and scraper._SESSION is None


def test_nothing_to_search_asks_for_no_permission(open_browser):
    db.insert_listed_job("Planner", "Acme", "Berlin", "https://de.indeed.com/viewjob?jk=a1")
    assert find._read(5, set()) is True
    assert open_browser.connects == 0


def test_a_refused_permission_is_explained(edge, monkeypatch, capsys):
    monkeypatch.setattr(browser, "find", lambda: (browser.READY, edge))
    monkeypatch.setattr(browser.Installed, "endpoint", lambda self: "ws://127.0.0.1:1/x")
    pw = MagicMock()
    pw.chromium.connect_over_cdp.side_effect = RuntimeError("WebSocket error: 403 Forbidden\nmore")
    with pytest.raises(browser.BrowserError) as error:
        browser.connect(pw)
    log = capsys.readouterr().out
    assert log.startswith(browser.WAITING)
    kind, text = home_logic.run_summary(f"{log}Reading stopped with an error: {error.value}\n"
                                        "Find: listed=0 read=0 scored=0 errors=0 blocked=-")
    assert kind == "warning" and "Allow" in text


def test_the_tab_picker_reads_titles_without_touching_the_pages(open_browser, monkeypatch):
    infos = [browser.TabInfo("https://careers.example.org/1", "Planner"), browser.TabInfo("https://mail.google.com/", "x")]
    monkeypatch.setattr(browser, "tab_infos", lambda conn: infos)
    assert [t["title"] for t in scraper.list_candidate_tabs()] == ["Planner"]


def open_page(monkeypatch):
    monkeypatch.setattr(home_logic, "missing_setup", lambda *a: [])
    return AppTest.from_file(str(paths.REPO_ROOT / "app.py"), default_timeout=60).run()


def test_the_page_explains_the_switch_once_and_offers_the_other_way(edge, monkeypatch):
    at = open_page(monkeypatch)
    assert not at.exception
    assert [c.value for c in at.code] == ["edge://inspect/#remote-debugging"]
    assert at.button(key="find_jobs").disabled
    assert "open_browser" not in [b.key for b in at.button]
    monkeypatch.delenv("JOBPILOT_BROWSER_MODE")
    at.button(key="separate_window").click().run()
    assert db.get_setting("browser_mode") == "separate"
    assert not at.code and not at.button(key="find_jobs").disabled


def test_with_the_switch_on_the_page_shows_no_setup(edge, monkeypatch):
    turn_switch_on(edge)
    at = open_page(monkeypatch)
    assert not at.exception and not at.code and not at.button(key="find_jobs").disabled
