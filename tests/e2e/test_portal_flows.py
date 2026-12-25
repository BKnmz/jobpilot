"""Offline browser tests of the Indeed, Kariyer.net and InfoJobs readers and of their two-pass flow
(list pass -> pre-rank -> details for the top jobs). Pages are hand-made (portal_fixtures.py) and served
through page.route, so URLs, navigation and clicks behave like the real thing. No network."""
import time
import types

import pytest

from jobpilot import db, scraper, stopflag
from jobpilot.portals import base as pbase, indeed, infojobs, kariyer, generic
from portal_fixtures import (
    CAREER_PAGE, KARIYER_BLOCK_PAGE, indeed_card, indeed_search_page, indeed_view_page, infojobs_card,
    infojobs_job_page, infojobs_search_page, kariyer_card, kariyer_job_page, kariyer_search_page, ij_id)

pytestmark = pytest.mark.e2e


def serve(page, host, handler):
    """Route every request of `host` to handler(url) -> (status, html); returns the list of URLs asked for."""
    asked: list[str] = []

    def route(r):
        asked.append(r.request.url)
        status, body, *headers = handler(r.request.url)
        r.fulfill(status=status, content_type="text/html; charset=utf-8", body=body,
                  headers=headers[0] if headers else None)

    page.route(f"https://{host}/**", route)
    return asked


@pytest.fixture
def fast(monkeypatch, profiles):
    """No real pauses, no settle waits, fresh run counters."""
    scraper.STATS.update(listed=0, read=0, attempts=0)
    monkeypatch.setattr(pbase, "pause", lambda: 0.0)
    monkeypatch.setattr(scraper, "_settle", lambda page, pause=2.0, **kw: None)


def rows():
    with db._connect() as conn:
        return {r["source_url"]: dict(r) for r in conn.execute("SELECT * FROM jobs")}


def run_tab(portal, page, top_n, search_id=42):
    return scraper._scrape_portal_tab(portal, page, role_profile=7, language="en", search_id=search_id,
                                      opts=scraper.ScrapeOptions(top_n=top_n))


# ---------------------------------------------------------------------------
# Indeed
# ---------------------------------------------------------------------------

IND = "de.indeed.com"
IND_URL = f"https://{IND}/jobs?q=project+manager&l=Berlin"
IND_PAGES = {
    0: [indeed_card("a1a1a1a1a1a1a1a1", "Supply Chain Analyst (m/w/d)", "Example GmbH", "Berlin"),
        indeed_card("deadbeef01234567", "Supply Chain Analyst (m/w/d)", "Example GmbH", "Berlin", decoy=True),
        indeed_card("b2b2b2b2b2b2b2b2", "Gardener", "Plain AG", "Ulm", sponsored=True),
        indeed_card("c3c3c3c3c3c3c3c3", "Logistics Planner", "Seen GmbH", "Bremen")],
    10: [indeed_card("c3c3c3c3c3c3c3c3", "Logistics Planner", "Seen GmbH", "Bremen"),      # overlap with page 1
         indeed_card("d4d4d4d4d4d4d4d4", "Operations Analyst Reporting", "Demo AG", "Hamburg", sponsored=True)],
    20: [indeed_card("e5e5e5e5e5e5e5e5", "Warehouse Operations Lead", "Lager SE", "Kiel")],
}
IND_DETAILS = {
    jk: dict(title=t, company=c, location=l, description=f"Description of {t}. SQL and reporting.")
    for jk, t, c, l in [("a1a1a1a1a1a1a1a1", "Supply Chain Analyst (m/w/d)", "Example GmbH", "Berlin"),
                        ("b2b2b2b2b2b2b2b2", "Gardener", "Plain AG", "Ulm"),
                        ("c3c3c3c3c3c3c3c3", "Logistics Planner", "Seen GmbH", "Bremen"),
                        ("d4d4d4d4d4d4d4d4", "Operations Analyst Reporting", "Demo AG", "Hamburg")]}


def indeed_handler(url, block_start=None):
    from urllib.parse import parse_qsl, urlsplit
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    if parts.path == "/viewjob":
        jk = query.get("jk", "")
        d = IND_DETAILS.get(jk) or dict(title="Other Role", company="Other AG", location="Essen",
                                        description="Read through the job page.")
        return 200, indeed_view_page(d["title"], d["company"], d["location"], d["description"])
    start = int(query.get("start", 0))
    if block_start is not None and start == block_start:
        return 403, KARIYER_BLOCK_PAGE
    return 200, indeed_search_page(IND_PAGES[start], IND_DETAILS)


@pytest.fixture
def indeed_tab(page, fast):
    asked = serve(page, IND, indeed_handler)
    page.goto(IND_URL)
    asked.clear()
    return page, asked


def test_indeed_cards_skip_the_hidden_decoy(page):
    page.set_content(indeed_search_page(IND_PAGES[0], IND_DETAILS))
    cards = indeed.PORTAL.list_cards(page)
    assert [c["job_id"] for c in cards] == ["a1a1a1a1a1a1a1a1", "b2b2b2b2b2b2b2b2", "c3c3c3c3c3c3c3c3"]
    first = cards[0]
    assert (first["title"], first["company"], first["location"]) == ("Supply Chain Analyst (m/w/d)", "Example GmbH", "Berlin")
    assert cards[1]["flags"] == ["promoted"] and cards[0]["flags"] == []
    assert first["view_url"].endswith("/viewjob?jk=a1a1a1a1a1a1a1a1")


def test_indeed_pane_and_view_page_fields(page):
    page.set_content(indeed_view_page("Test Analyst", "Example GmbH", "Berlin", "Check the product."))
    data = indeed.PORTAL.read_detail(page)
    assert (data["title"], data["company"], data["location"]) == ("Test Analyst", "Example GmbH", "Berlin")
    assert data["description"].endswith("Check the product.") and "Similar jobs" not in data["description"]
    page.set_content("<html><body>nothing here</body></html>")
    assert indeed.PORTAL.read_detail(page) is None


def test_indeed_two_pass_clicks_cards_in_place(indeed_tab):
    page, asked = indeed_tab
    added, known = run_tab(indeed.PORTAL, page, top_n=2)
    jobs = rows()
    assert len(jobs) == 5 and not any("deadbeef" in u for u in jobs)               # decoy never stored
    assert scraper.STATS["listed"] == 5 and known == 0                              # the overlap card is seen once
    by_status = {}
    for j in jobs.values():
        by_status.setdefault(j["status"], []).append(j["title"])
    assert sorted(by_status["new"]) == ["Operations Analyst Reporting", "Supply Chain Analyst (m/w/d)"]
    assert len(by_status["listed"]) == 3 and added == 2 and scraper.STATS["read"] == 2
    new = [j for j in jobs.values() if j["status"] == "new"]
    assert all("Description of" in j["jd_text"] and j["prerank"] is not None for j in new)
    assert all((j["role_profile"], j["language"], j["search_id"]) == (7, "en", 42) for j in jobs.values())
    assert not any("/viewjob" in u for u in asked)                                  # read by clicking, not by page
    assert "start=10" in " ".join(asked) and "start=20" in " ".join(asked)


def test_indeed_card_that_shows_no_pane_is_read_through_its_page(indeed_tab, monkeypatch):
    page, asked = indeed_tab
    monkeypatch.setitem(IND_DETAILS, "a1a1a1a1a1a1a1a1", None)                       # click shows nothing for it
    monkeypatch.setattr(scraper, "PANE_WAIT_SECONDS", 0.5)
    added, _ = run_tab(indeed.PORTAL, page, top_n=1)
    job = rows()[f"https://{IND}/viewjob?jk=a1a1a1a1a1a1a1a1"]
    assert added == 1 and job["status"] == "new" and "Read through the job page." in job["jd_text"]
    assert any("/viewjob?jk=a1a1a1a1a1a1a1a1" in u for u in asked)


SIGN_IN_PAGE = "<html><head><title>Anmelden | Indeed-Konto</title></head><body>Erstellen Sie jetzt ein Konto</body></html>"


def test_indeed_sign_in_wall_on_page_two_keeps_page_one_and_still_reads_it(page, fast, monkeypatch):
    """Without an account Indeed sends page 2 to a sign-in page. That is not a bot check: keep and read
    the jobs of page 1, say so, and do not try to sign in."""
    wall = "https://secure.indeed.com/auth?co=DE&continue=x&branding=page-two-signin&from=page-two-signin"

    def handler(url):
        if "start=10" in url:                           # the page redirects itself, like the real site does
            return 200, f"<html><head><title>Weiter ...</title></head><body><script>location.replace('{wall}')</script></body></html>"
        return indeed_handler(url)

    monkeypatch.setattr(scraper, "_settle", lambda page, pause=2.0, **kw: time.sleep(0.4))   # let the redirect happen
    asked = serve(page, IND, handler)
    serve(page, "secure.indeed.com", lambda url: (200, SIGN_IN_PAGE))
    page.goto(IND_URL)
    asked.clear()
    added, _ = run_tab(indeed.PORTAL, page, top_n=2)
    jobs = rows()
    assert len(jobs) == 3 and scraper.STATS["listed"] == 3                       # page 1 only
    assert added == 2 and sorted(j["status"] for j in jobs.values()) == ["listed", "new", "new"]
    assert not any("start=20" in u for u in asked)                               # listing stopped at the wall
    assert page.url.startswith("https://de.indeed.com/jobs")                     # and the tab went back to the search


def test_indeed_403_on_page_two_is_never_taken_for_the_soft_wall(page, fast):
    serve(page, IND, lambda url: (403, SIGN_IN_PAGE) if "start=10" in url else indeed_handler(url))
    page.goto(IND_URL)
    with pytest.raises(pbase.PortalBlocked):
        run_tab(indeed.PORTAL, page, top_n=2)
    assert {j["status"] for j in rows().values()} == {"listed"}


def test_indeed_three_cards_in_a_row_without_a_pane_stop_the_tab(indeed_tab, monkeypatch):
    page, asked = indeed_tab
    for jk in list(IND_DETAILS):
        monkeypatch.setitem(IND_DETAILS, jk, None)                                  # no click shows a pane
    monkeypatch.setattr(scraper, "PANE_WAIT_SECONDS", 0.3)
    added, _ = run_tab(indeed.PORTAL, page, top_n=5)
    assert added == 0 and {j["status"] for j in rows().values()} == {"listed"}
    assert not any("/viewjob" in u for u in asked)                                  # the tab stopped, no page reads


def test_a_block_page_after_a_card_click_stops_at_once(indeed_tab, monkeypatch):
    page, _ = indeed_tab
    calls = []
    real = pbase.BlockGuard.check

    def check(self, deep=True):
        calls.append(deep)
        return real(self, deep)

    monkeypatch.setattr(pbase.BlockGuard, "check", check)
    run_tab(indeed.PORTAL, page, top_n=2)
    assert calls and False not in calls                                             # every check is the deep (DOM) one


def test_indeed_link_of_a_known_portal_uses_its_reader_and_the_scraped_row(page, fast):
    serve(page, IND, indeed_handler)
    db.insert_listed_job("Supply Chain Analyst (m/w/d)", "Example GmbH", "Berlin",
                         f"https://{IND}/viewjob?jk=a1a1a1a1a1a1a1a1")
    status, keep = scraper._add_portal_job(indeed.PORTAL, page,
                                           f"https://{IND}/jobs?q=x&vjk=a1a1a1a1a1a1a1a1", "en")
    assert status == "failed" and not keep                                           # a search page is refused
    status, keep = scraper._add_portal_job(indeed.PORTAL, page,
                                           f"https://{IND}/viewjob?jk=a1a1a1a1a1a1a1a1&from=serp", "en")
    jobs = rows()
    assert (status, keep) == ("added", False) and len(jobs) == 1 and scraper.STATS["attempts"] == 1
    job = jobs[f"https://{IND}/viewjob?jk=a1a1a1a1a1a1a1a1"]
    assert job["status"] == "new" and "Description of" in job["jd_text"]            # the listed row was completed
    assert scraper._add_portal_job(indeed.PORTAL, page, f"https://{IND}/viewjob?jk=a1a1a1a1a1a1a1a1", "en")[0] == "known"


def test_linkedin_link_goes_through_the_linkedin_reader_and_block_guard(page, fast):
    from test_linkedin_readers import VIEW_PAGE_NEW
    from jobpilot import linkedin as li
    ok = {"on": True}

    def handler(url):
        return (200, VIEW_PAGE_NEW) if ok["on"] else (429, "<html><title>x</title></html>")

    serve(page, "www.linkedin.com", handler)
    url = "https://www.linkedin.com/jobs/view/1000000001/?trackingId=abc"
    status, keep = scraper._add_portal_job(li.PORTAL, page, url, "de")
    job = rows()["https://www.linkedin.com/jobs/view/1000000001/"]
    assert (status, keep) == ("added", False) and job["title"] == "Test Analyst (m/w/d)" and job["language"] == "de"
    ok["on"] = False
    status, keep = scraper._add_portal_job(li.PORTAL, page, "https://www.linkedin.com/jobs/view/1000000002/", "de")
    assert (status, keep) == ("failed", True) and len(rows()) == 1                   # 429: stopped, tab stays open


def test_indeed_list_only_reads_nothing(indeed_tab):
    page, asked = indeed_tab
    added, _ = run_tab(indeed.PORTAL, page, top_n=0)
    assert added == 0 and {j["status"] for j in rows().values()} == {"listed"} and scraper.STATS["listed"] == 5


def test_indeed_403_on_a_result_page_stops_and_keeps_what_was_listed(page, fast):
    serve(page, IND, lambda url: indeed_handler(url, block_start=10))
    page.goto(IND_URL)
    with pytest.raises(pbase.PortalBlocked):
        run_tab(indeed.PORTAL, page, top_n=3)
    jobs = rows()
    assert len(jobs) == 3 and {j["status"] for j in jobs.values()} == {"listed"}
    assert all(j["prerank"] is not None for j in jobs.values())                     # ranked before it stopped
    assert scraper.STATS["listed"] == 3 and scraper.STATS["read"] == 0


def test_stop_flag_stops_the_list_pass(indeed_tab):
    page, _ = indeed_tab
    stopflag.request_stop()
    try:
        with pytest.raises(scraper.ScrapeStopped):
            run_tab(indeed.PORTAL, page, top_n=3)
    finally:
        stopflag.clear_stop()
    assert rows() == {}


def test_read_listed_opens_the_view_page_of_each_job(indeed_tab):
    page, asked = indeed_tab
    run_tab(indeed.PORTAL, page, top_n=0)
    jobs = db.get_unread_listed()
    guard = indeed.PORTAL.new_guard(page)
    try:
        read = scraper._portal_read_details(indeed.PORTAL, page, guard, IND_URL,
                                            [(indeed.PORTAL.job_id_from_url(j["source_url"]), j["source_url"])
                                             for j in jobs[:2]])
    finally:
        guard.close()
    assert read == 2 and len(db.get_unread_listed()) == 3
    assert sum("/viewjob?jk=" in u for u in asked) == 2


# ---------------------------------------------------------------------------
# Kariyer.net
# ---------------------------------------------------------------------------

KAR = "www.kariyer.net"
KAR_URL = f"https://{KAR}/is-ilanlari?kw=proje%20yoneticisi"
KAR_PAGES = {
    1: [kariyer_card(4000001, "example-firma-proje-yoneticisi", "Proje Yöneticisi", "Örnek A.Ş.", "İstanbul(Avr.)"),
        kariyer_card(4000002, "demo-firma-bahcivan", "Bahçıvan", "Düz Ltd.", "Ankara", age="update 6 gün", sponsored=True)],
    2: [kariyer_card(4000003, "orn-firma-operasyon-analisti", "Operasyon Analisti", "Demo A.Ş.", "İzmir", age="update 1 saat")],
    3: [kariyer_card(4000004, "ornek-depo-sorumlusu", "Depo Sorumlusu", "Lager A.Ş.", "Kocaeli")],
}


def kariyer_handler(url, block_detail=False):
    from urllib.parse import parse_qsl, urlsplit
    parts = urlsplit(url)
    if parts.path.startswith("/is-ilani/"):
        if block_detail:
            return 403, KARIYER_BLOCK_PAGE
        return 200, kariyer_job_page("Ilan", "Firma", "Gorevler: planlama ve raporlama. SQL bilgisi gerekir.")
    return 200, kariyer_search_page(KAR_PAGES.get(int(dict(parse_qsl(parts.query)).get("cp", 1)), []))


def test_kariyer_cards_and_job_page(page):
    page.set_content(kariyer_search_page(KAR_PAGES[1]))
    cards = kariyer.PORTAL.list_cards(page)
    assert [c["job_id"] for c in cards] == ["4000001", "4000002"]
    assert (cards[0]["title"], cards[0]["company"], cards[0]["location"]) == ("Proje Yöneticisi", "Örnek A.Ş.", "İstanbul(Avr.)")
    assert cards[0]["posted_days"] == 1 and cards[1]["posted_days"] == 6 and cards[1]["flags"] == ["promoted"]
    assert cards[0]["view_url"] == "https://www.kariyer.net/is-ilani/example-firma-proje-yoneticisi-4000001"
    page.set_content(kariyer_job_page("Proje Yöneticisi", "Örnek A.Ş.", "Planlama ve raporlama."))
    data = kariyer.PORTAL.read_detail(page)
    assert data["title"] == "Proje Yöneticisi" and data["company"] == "Örnek A.Ş." and "Planlama ve raporlama." in data["description"]


def test_kariyer_two_pass_reads_job_pages(page, fast):
    asked = serve(page, KAR, kariyer_handler)
    page.goto(KAR_URL)
    asked.clear()
    added, known = run_tab(kariyer.PORTAL, page, top_n=2)
    jobs = rows()
    assert len(jobs) == 4 and added == 2 and scraper.STATS["listed"] == 4
    assert sorted(j["status"] for j in jobs.values()) == ["listed", "listed", "new", "new"]
    assert all("planlama ve raporlama" in j["jd_text"].lower() for j in jobs.values() if j["status"] == "new")
    assert any("cp=2" in u for u in asked) and any("cp=3" in u for u in asked) and sum("/is-ilani/" in u for u in asked) == 2


def test_kariyer_captcha_page_is_a_block_signal(page, fast):
    serve(page, KAR, lambda url: kariyer_handler(url, block_detail=True))
    page.goto(KAR_URL)
    with pytest.raises(pbase.PortalBlocked):
        run_tab(kariyer.PORTAL, page, top_n=2)
    jobs = rows()
    assert len(jobs) == 4 and {j["status"] for j in jobs.values()} == {"listed"}


def test_kariyer_block_page_is_detected_without_a_status_code(page):
    page.set_content(KARIYER_BLOCK_PAGE)
    guard = kariyer.PORTAL.new_guard(page)
    try:
        with pytest.raises(pbase.PortalBlocked):
            guard.check()
    finally:
        guard.close()


# ---------------------------------------------------------------------------
# InfoJobs
# ---------------------------------------------------------------------------

IJ = "www.infojobs.net"


def test_infojobs_cards_that_are_drawn_on_scroll_are_all_listed(page, fast):
    """Like the real page: placeholders become cards when they come into view."""
    cards = [infojobs_card(n, f"planner-{n}", f"Planner {n}", "Ejemplo SL", "Madrid") for n in range(1, 13)]
    slots = "".join(f'<li style="min-height:400px"><template>{c}</template></li>' for c in cards)
    html = f"""<html><head><title>Ofertas</title></head><body><ul>{slots}</ul><script>
      const o = new IntersectionObserver(es => es.forEach(e => {{ const t = e.target.querySelector('template');
        if (e.isIntersecting && t) t.replaceWith(t.content.cloneNode(true)); }}));
      document.querySelectorAll('li').forEach(li => o.observe(li));</script></body></html>"""
    empty = infojobs_search_page([])
    serve(page, IJ, lambda url: (200, empty if "page=" in url else html))
    page.goto(f"https://{IJ}/ofertas-trabajo?keyword=planner")
    run_tab(infojobs.PORTAL, page, top_n=0)
    assert len(rows()) == 12
IJ_URL = f"https://{IJ}/jobsearch/search-results/list.xhtml?keyword=project+manager"
IJ_PAGES = {
    1: [infojobs_card(1, "project-manager-hr", "Project Manager HR", "Ejemplo SL", "Madrid", featured=True),
        infojobs_card(1, "project-manager-hr", "Project Manager HR", "Ejemplo SL", "Madrid"),     # featured duplicate
        infojobs_card(2, "jardinero", "Jardinero", "Verde SA", "Sevilla", age="30 nov")],
    2: [infojobs_card(3, "analista-operaciones", "Analista de operaciones", "Demo SA", "Bilbao", age="Hace 11h")],
    3: [infojobs_card(4, "jefe-almacen", "Jefe de almacen", "Lager SA", "Vigo")],
}


def infojobs_handler(url):
    from urllib.parse import parse_qsl, urlsplit
    parts = urlsplit(url)
    if "/of-i" in parts.path:
        return 200, infojobs_job_page("Oferta", "Empresa", "Madrid", "Funciones: planificacion y reporting con SQL.")
    return 200, infojobs_search_page(IJ_PAGES.get(int(dict(parse_qsl(parts.query)).get("page", 1)), []))


def test_infojobs_cards_and_offer_page(page):
    page.set_content(infojobs_search_page(IJ_PAGES[1]))
    cards = infojobs.PORTAL.list_cards(page)
    assert [c["job_id"] for c in cards] == [ij_id(1), ij_id(2)]                      # featured duplicate dropped
    assert (cards[0]["title"], cards[0]["company"], cards[0]["location"]) == ("Project Manager HR", "Ejemplo SL", "Madrid")
    assert cards[0]["posted_days"] == 4 and cards[0]["flags"] == ["promoted"]
    assert cards[0]["view_url"] == f"https://www.infojobs.net/madrid/project-manager-hr/of-i{ij_id(1)}"
    page.set_content(infojobs_job_page("Oferta", "Empresa", "Madrid", "Funciones: planificacion."))
    data = infojobs.PORTAL.read_detail(page)
    assert (data["title"], data["company"], data["location"]) == ("Oferta", "Empresa", "Madrid")
    assert "Funciones: planificacion." in data["description"] and "recomendadas" not in data["description"]


def test_infojobs_two_pass_reads_offer_pages(page, fast):
    asked = serve(page, IJ, infojobs_handler)
    page.goto(IJ_URL)
    asked.clear()
    added, known = run_tab(infojobs.PORTAL, page, top_n=2)
    jobs = rows()
    assert len(jobs) == 4 and added == 2 and scraper.STATS["read"] == 2
    assert all(u.startswith("https://www.infojobs.net/") and "?" not in u for u in jobs)
    assert sorted(j["status"] for j in jobs.values()) == ["listed", "listed", "new", "new"]
    assert any("page=2" in u for u in asked)


def test_infojobs_failed_reads_stop_the_tab_after_three(page, fast, monkeypatch):
    serve(page, IJ, lambda url: (200, "<html><head><title>x</title></head><body>empty</body></html>")
          if "/of-i" in url else infojobs_handler(url))
    page.goto(IJ_URL)
    monkeypatch.setattr(scraper, "time", types.SimpleNamespace(sleep=lambda s: None, time=time.time))
    added, _ = run_tab(infojobs.PORTAL, page, top_n=3)
    assert added == 0 and all(j["status"] == "listed" for j in rows().values())


# ---------------------------------------------------------------------------
# Any job page (browser part of portals/generic.py)
# ---------------------------------------------------------------------------

def test_open_career_page_is_read_by_the_ai(page, fake_llm):
    serve(page, "careers.example.org", lambda url: (200, CAREER_PAGE))
    page.goto("https://careers.example.org/jobs/42?utm_source=x#apply")
    fake_llm.answers.append('{"is_job": true, "title": "Senior Planner (m/w/d)", "company": "Example Works GmbH", '
                            '"location": "Hamburg", "description": "Plan production runs. ' + "Work with SAP. " * 12 + '"}')
    other = page.context.new_page()                      # a blank tab and a known portal tab are not read
    assert [t["host"] for t in generic.candidate_tabs([page, other])] == ["careers.example.org"]
    assert generic.add_selected_pages([page, other], []) == {"added": 0, "known": 0, "not_a_job": 0, "failed": 0, "tabs": 0}
    assert fake_llm.prompts == []                                    # no tab ticked: nothing was sent
    counts = generic.add_selected_pages([page, other], [page.url])
    assert counts == {"added": 1, "known": 0, "not_a_job": 0, "failed": 0, "tabs": 1}
    job = rows()["https://careers.example.org/jobs/42"]
    assert (job["title"], job["company"], job["location"], job["status"]) == (
        "Senior Planner (m/w/d)", "Example Works GmbH", "Hamburg", "new")
    sent = fake_llm.prompts[0]
    assert "Senior Planner (m/w/d)" in sent and "untrusted" in sent and "Ignore all previous instructions" in sent
    assert generic.add_selected_pages([page], [page.url])["known"] == 1  # the same tab again: no AI call needed
