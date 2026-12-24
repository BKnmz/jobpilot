"""Offline browser test of the find run: open the searches, list, read and score, then continue after a
security check. The real scraper drives a real page; sites are hand-made fixtures. No network."""
import contextlib
import json
from types import SimpleNamespace

import pytest

from jobpilot import db, linkedin as li, scraper
from jobpilot.pipeline import find
from jobpilot.portals import base as pbase
from linkedin_fixtures import result_page
from portal_fixtures import indeed_card, indeed_search_page

pytestmark = pytest.mark.e2e

LI_URL = "https://www.linkedin.com/jobs/search-results/?keywords=analyst"
IND_URL = "https://de.indeed.com/jobs?q=planner&l=Berlin"
LOGIN_PAGE = "<html><head><title>Just a moment...</title></head><body>Verify you are human</body></html>"
LI_JOBS = [dict(id=str(1000 + n), title=title, company="Example GmbH", location="Berlin", tail=[])
           for n, title in enumerate(["Supply Chain Analyst", "Operations Analyst", "Logistics Planner"], 1)]
LI_DETAILS = {j["id"]: dict(title=j["title"], company=j["company"], meta="Berlin",
                            description="Planning and reporting.") for j in LI_JOBS}
IND_DETAILS = {"a1a1a1a1a1a1a1a1": dict(title="Demand Planner", company="Demo AG", location="Ulm",
                                        description="Forecasting.")}
IND_CARDS = [indeed_card("a1a1a1a1a1a1a1a1", "Demand Planner", "Demo AG", "Ulm")]
GOOD = json.dumps({"score": 8, "reason": "fits", "role_profile": None, "matched": [], "missing": []})


def test_find_opens_reads_scores_and_continues_after_a_check(page, monkeypatch, profiles, master_cv,
                                                             fake_llm, capsys):
    check = {"on": True}

    def handler(route):
        url = route.request.url
        if "indeed.com" in url:
            body = LOGIN_PAGE if check["on"] else indeed_search_page(IND_CARDS, IND_DETAILS)
        else:
            body = result_page(LI_JOBS, LI_DETAILS)          # every page repeats them: nothing new
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    ctx = page.context
    ctx.route("**/*", handler)
    # the test browser stands in for the CDP one
    browser = SimpleNamespace(contexts=[ctx])
    pw = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=lambda url: browser))
    monkeypatch.setattr(scraper, "sync_playwright", lambda: contextlib.nullcontext(pw))
    monkeypatch.setattr(scraper, "_is_edge_running", lambda: True)
    monkeypatch.setattr(scraper, "_settle", lambda page, pause=2.0, **kw: None)
    monkeypatch.setattr(li, "pause", lambda: 0.0)
    monkeypatch.setattr(pbase, "pause", lambda: 0.0)
    monkeypatch.setattr(li, "PAGE_SIZE", 3)
    monkeypatch.setattr(find, "POLL_SECONDS", 0.01)
    db.insert_search("linkedin", profiles[0]["id"], LI_URL, "LI", "en")
    db.insert_search("indeed", profiles[0]["id"], IND_URL, "IND", "de")
    fake_llm.answers += [GOOD] * 4

    assert find.run(top_n=2) == 0
    out = capsys.readouterr().out
    assert "Blocked: site=indeed label=Indeed" in out
    assert "Find: listed=3 read=2 scored=2 errors=0 blocked=indeed" in out
    assert db.count_by_status() == {"scored": 2, "listed": 1}

    assert not any(scraper._on_later_page(p.url) for p in ctx.pages)        # listed tabs are put back
    check["on"] = False                                   # the user solved the check in the open tab
    for p in ctx.pages:
        if "indeed.com" in p.url:
            p.reload()
    assert find.run(top_n=2) == 0
    out = capsys.readouterr().out
    assert "Find: listed=1 read=2 scored=2 errors=0 blocked=-" in out       # the new card and the left-over one
    assert db.count_by_status() == {"scored": 4}
    assert sum("indeed.com" in p.url for p in ctx.pages) == 1               # no second tab for the same search
    assert sum("linkedin.com" in p.url for p in ctx.pages) == 1
