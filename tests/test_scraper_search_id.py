"""The id of the matched search reaches insert_job (no browser: the page and Playwright are faked)."""
import inspect
from unittest.mock import MagicMock

import pytest

from jobpilot import db, scraper


@pytest.mark.parametrize("name", ["_scrape_linkedin_tab", "_scrape_stepstone_tab", "_scrape_new_layout",
                                  "_scrape_legacy_cards", "_scrape_by_ids"])
def test_strategy_functions_accept_search_id(name):
    assert "search_id" in inspect.signature(getattr(scraper, name)).parameters


def _fake_playwright(urls):
    pages = [MagicMock(url=u, **{"is_closed.return_value": False}) for u in urls]
    pw = MagicMock()
    pw.chromium.connect_over_cdp.return_value.contexts = [MagicMock(pages=pages)]
    manager = MagicMock()
    manager.__enter__.return_value = pw
    return lambda: manager


def test_scrape_open_tabs_passes_the_matched_search_id(monkeypatch):
    li_url = "https://www.linkedin.com/jobs/search-results/?keywords=planner&location=Berlin"
    st_url = "https://www.stepstone.de/jobs/planner"
    db.insert_search("linkedin", 5, li_url, "LI", "en")
    db.insert_search("stepstone", 6, st_url, "ST", "de")
    ids = {s["label"]: s["id"] for s in db.get_all_searches()}
    seen = []
    monkeypatch.setattr(scraper, "_is_edge_running", lambda: True)
    monkeypatch.setattr(scraper, "sync_playwright", _fake_playwright([li_url, st_url, "https://example.com"]))
    monkeypatch.setattr(scraper, "_scrape_linkedin_tab",
                        lambda page, **kw: seen.append(("li", {k: v for k, v in kw.items() if k != "opts"})) or (0, 0))
    monkeypatch.setattr(scraper, "_scrape_stepstone_tab",
                        lambda page, **kw: seen.append(("st", {k: v for k, v in kw.items() if k != "opts"})) or (0, 0))
    scraper.scrape_open_tabs()
    assert seen == [("li", {"role_profile": 5, "language": "en", "search_id": ids["LI"]}),
                    ("st", {"role_profile": 6, "language": "de", "search_id": ids["ST"]})]


def test_linkedin_tab_hands_search_id_to_the_strategy(monkeypatch):
    got = {}
    page = MagicMock(url="https://www.linkedin.com/jobs/search-results/?keywords=x")
    monkeypatch.setattr(scraper, "_settle", lambda page, pause=2.0, **kw: None)
    monkeypatch.setattr(scraper, "_retry_once", lambda page, fn: 1)
    monkeypatch.setattr(scraper.li, "BlockGuard", MagicMock())
    monkeypatch.setattr(scraper, "_scrape_new_layout",
                        lambda *args, **kw: got.setdefault("args", args) and (0, 0, 0))
    scraper._scrape_linkedin_tab(page, role_profile=3, language="de", search_id=42)
    assert got["args"][3:6] == (3, "de", 42)
