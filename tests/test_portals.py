"""Portal readers: URL helpers, card text parsing, block signals, dispatch. No browser."""
from datetime import date
from unittest.mock import MagicMock

import pytest

from jobpilot import db, portals, scraper
from jobpilot.portals import base, indeed, infojobs, kariyer, stepstone
from jobpilot.portals import linkedin as li_portal


# ---------------------------------------------------------------------------
# Registry and dispatch
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url,name,is_search", [
    ("https://www.linkedin.com/jobs/search-results/?keywords=a", "linkedin", True),
    ("https://www.linkedin.com/jobs/view/123/", "linkedin", False),
    ("https://de.indeed.com/jobs?q=project+manager&l=Berlin", "indeed", True),
    ("https://www.indeed.com/jobs?q=x&vjk=abc", "indeed", True),
    ("https://uk.indeed.com/viewjob?jk=abc", "indeed", False),
    ("https://www.indeed.co.uk/jobs?q=x", "indeed", True),
    ("https://www.stepstone.de/jobs/planner", "stepstone", True),
    ("https://www.kariyer.net/is-ilanlari?kw=x", "kariyer", True),
    ("https://www.kariyer.net/is-ilanlari/proje+yoneticisi", "kariyer", True),
    ("https://www.kariyer.net/is-ilani/firma-ilan-4611110", "kariyer", False),
    ("https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword=a", "infojobs", True),
    ("https://www.infojobs.net/madrid/some-job/of-i542f272c6c4a4394a19bdd7aab5d84", "infojobs", False),
])
def test_portal_for_url_and_search_page(url, name, is_search):
    portal = portals.for_url(url)
    assert portal is not None and portal.name == name
    assert bool(portals.search_portal_for(url)) is is_search


@pytest.mark.parametrize("url", ["https://example.com/jobs", "https://careers.example.org/jobs?q=a",
                                 "https://notindeed.com/jobs", "https://indeed.evil.example/jobs", "not a url", ""])
def test_unknown_urls_match_no_portal(url):
    assert portals.for_url(url) is None


def test_every_portal_has_label_name_and_examples_that_belong_to_it():
    assert [p.name for p in portals.PORTALS] == ["linkedin", "indeed", "stepstone", "kariyer", "infojobs"]
    for p in portals.PORTALS:
        assert p.label and p.examples and p.block_message
        for country, example in p.examples:
            assert country and p.matches(example) and p.is_search_page(example), (p.name, example)


def test_linkedin_alias_is_the_same_module_object():
    import jobpilot.linkedin as old
    assert old is li_portal and old.PORTAL is li_portal.PORTAL
    old_attr = old.PAGE_SIZE
    assert old.PAGE_SIZE == li_portal.PAGE_SIZE == old_attr
    from jobpilot import linkedin
    assert linkedin.parse_card is li_portal.parse_card


def test_linkedin_portal_answers_like_the_module_functions():
    p = li_portal.PORTAL
    url = "https://www.linkedin.com/jobs/search-results/?keywords=a&start=25"
    assert p.matches(url) and p.is_search_page(url) and p.search_key(url) == li_portal.search_key(url)
    assert p.next_page_url(url, 1) == li_portal.with_start(url, 50)
    assert p.next_page_url("https://www.linkedin.com/jobs/search-results/?keywords=a", 2).endswith("start=50")
    assert p.view_url("77") == "https://www.linkedin.com/jobs/view/77/" and p.job_id_from_url(p.view_url("77")) == "77"
    assert p.is_past_week(p.with_past_week(url, True)) and not p.is_past_week(p.with_past_week(url, False))
    assert p.block_signals.statuses == (429, 999)
    assert p.card_selector("5") == li_portal.card_selector("5")


# ---------------------------------------------------------------------------
# Indeed
# ---------------------------------------------------------------------------

def test_indeed_page_urls_keep_the_search_and_drop_the_selection():
    url = "https://de.indeed.com/jobs?q=project+manager&l=Berlin&radius=25&vjk=abc123"
    assert indeed.PORTAL.next_page_url(url, 0) == "https://de.indeed.com/jobs?q=project+manager&l=Berlin&radius=25"
    assert indeed.PORTAL.next_page_url(url, 2).endswith("&start=20") and "vjk" not in indeed.PORTAL.next_page_url(url, 2)
    page2 = "https://de.indeed.com/jobs?q=x&start=10"
    assert indeed.PORTAL.next_page_url(page2, 1).endswith("start=20") and indeed.PORTAL.next_page_url(page2, 0).endswith("start=10")


def test_indeed_search_key_ignores_page_selection_and_week_filter():
    a = "https://de.indeed.com/jobs?q=project+manager&l=Berlin"
    b = "https://de.indeed.com/jobs?l=Berlin&q=project+manager&start=20&vjk=abc&fromage=7"
    assert indeed.PORTAL.search_key(a) == indeed.PORTAL.search_key(b)
    assert indeed.PORTAL.search_key(a) != indeed.PORTAL.search_key("https://de.indeed.com/jobs?q=gardener&l=Berlin")


def test_indeed_past_week_filter():
    url = "https://de.indeed.com/jobs?q=x&l=Berlin"
    week = indeed.PORTAL.with_past_week(url, True)
    assert week.endswith("fromage=7") and indeed.PORTAL.is_past_week(week) and not indeed.PORTAL.is_past_week(url)
    assert indeed.PORTAL.with_past_week(week, False) == url
    assert indeed.PORTAL.with_past_week(week, True) == week                       # idempotent


def test_indeed_view_url_job_key_and_card_selector():
    assert indeed.PORTAL.view_url("abc", "https://de.indeed.com/jobs?q=x") == "https://de.indeed.com/viewjob?jk=abc"
    assert indeed.PORTAL.view_url("abc") == "https://www.indeed.com/viewjob?jk=abc"
    assert indeed.PORTAL.job_id_from_url("https://de.indeed.com/viewjob?jk=abc&from=serp") == "abc"
    assert indeed.PORTAL.job_id_from_url("https://de.indeed.com/jobs?q=x&vjk=abc") == ""
    assert indeed.job_key_of("https://de.indeed.com/jobs?q=x&vjk=abc") == "abc"
    assert indeed.PORTAL.card_selector("abc") == 'a[data-jk="abc"]'


def test_indeed_card_parsing():
    card = indeed.parse_card({"jk": "abc", "title": "  Test   Analyst (m/w/d) ", "company": "Example GmbH\n",
                              "location": "10553 Berlin", "href": "/pagead/clk?mo=r", "origin": "https://de.indeed.com"})
    assert card == {"job_id": "abc", "title": "Test Analyst (m/w/d)", "company": "Example GmbH",
                    "location": "10553 Berlin", "age_text": "", "posted_days": None, "flags": ["promoted"],
                    "view_url": "https://de.indeed.com/viewjob?jk=abc"}
    organic = indeed.parse_card({"jk": "x", "title": "T", "href": "/rc/clk?jk=x", "origin": "https://www.indeed.com"})
    assert organic["flags"] == [] and set(organic) == set(base.CARD_KEYS)


@pytest.mark.parametrize("meta,expected", [
    ("Example GmbH\n·\n3.9\nBerlin", ("Example GmbH", "Berlin")),
    ("Example GmbH\n3,9\nHomeoffice in Deutschland", ("Example GmbH", "Homeoffice in Deutschland")),
    ("Example GmbH\nBerlin", ("Example GmbH", "Berlin")),
    ("Example GmbH", ("Example GmbH", "")),
    ("", ("", "")),
])
def test_indeed_company_and_location_from_the_header_lines(meta, expected):
    assert indeed.parse_meta(meta) == expected


# ---------------------------------------------------------------------------
# Kariyer.net
# ---------------------------------------------------------------------------

def test_kariyer_job_id_and_card_parsing():
    assert kariyer.job_id_from_href("/is-ilani/example-firma-proje-yoneticisi-4611110") == "4611110"
    assert kariyer.job_id_from_href("/is-ilani/x-4611110?utm=1") == "4611110"
    assert kariyer.job_id_from_href("/is-ilanlari?cp=2") == "" and kariyer.job_id_from_href("") == ""
    card = kariyer.parse_card({"href": "/is-ilani/example-firma-ilan-99?x=1", "title": " Proje  Yöneticisi ",
                               "company": "Örnek A.Ş.", "location": "İstanbul(Avr.)", "age": "update 6 gün",
                               "sponsored": True})
    assert card["job_id"] == "99" and card["title"] == "Proje Yöneticisi" and card["posted_days"] == 6
    assert card["age_text"] == "6 gün" and card["flags"] == ["promoted"]
    assert card["view_url"] == "https://www.kariyer.net/is-ilani/example-firma-ilan-99"


@pytest.mark.parametrize("text,days", [("update 1 gün", 1), ("6 gün", 6), ("update 1 saat", 0), ("2 hafta", 14),
                                       ("Update 3 ay", 90), ("", None), ("update", None)])
def test_kariyer_age(text, days):
    assert kariyer.parse_age(text) == days


def test_kariyer_page_urls_search_and_key():
    url = "https://www.kariyer.net/is-ilanlari?kw=proje%20yoneticisi"
    assert kariyer.PORTAL.next_page_url(url, 0) == url
    assert kariyer.PORTAL.next_page_url(url, 1) == "https://www.kariyer.net/is-ilanlari?kw=proje%20yoneticisi&cp=2"
    assert kariyer.PORTAL.next_page_url("https://www.kariyer.net/is-ilanlari?cp=2&kw=a", 1).endswith("cp=3")
    assert kariyer.PORTAL.search_key(url) == kariyer.PORTAL.search_key(kariyer.PORTAL.next_page_url(url, 2))
    assert kariyer.PORTAL.job_id_from_url("https://www.kariyer.net/is-ilani/a-b-77") == "77"


def test_kariyer_has_no_past_week_filter():
    assert not kariyer.PORTAL.has_past_week and kariyer.PORTAL.with_past_week("https://www.kariyer.net/is-ilanlari", True) is None


# ---------------------------------------------------------------------------
# InfoJobs
# ---------------------------------------------------------------------------

def test_infojobs_ids_and_links():
    href = "//www.infojobs.net/madrid/project-manager-hr/of-i542f272c6c4a4394a19bdd7aab5d84?applicationOrigin=search-new&page=1"
    assert infojobs.job_id_from_href(href) == "542f272c6c4a4394a19bdd7aab5d84"
    assert infojobs.absolute(href) == "https://www.infojobs.net/madrid/project-manager-hr/of-i542f272c6c4a4394a19bdd7aab5d84"
    assert infojobs.absolute("/barcelona/x/of-iabcdef0123456789?z=1") == "https://www.infojobs.net/barcelona/x/of-iabcdef0123456789"
    assert infojobs.job_id_from_href("https://www.infojobs.net/ofertas-trabajo") == ""
    assert infojobs.PORTAL.job_id_from_url(href) == "542f272c6c4a4394a19bdd7aab5d84"


def test_infojobs_card_parsing():
    card = infojobs.parse_card({"href": "//www.infojobs.net/madrid/x/of-iabcdef0123456789?q=1", "title": "Project  Manager",
                                "company": "Ejemplo SL", "location": "Madrid", "age": "Hace 4d", "featured": True})
    assert card["job_id"] == "abcdef0123456789" and card["posted_days"] == 4 and card["flags"] == ["promoted"]
    assert card["view_url"] == "https://www.infojobs.net/madrid/x/of-iabcdef0123456789"
    assert infojobs.parse_card({"href": "", "title": "T"})["job_id"] == ""


def test_infojobs_page_urls_and_key():
    url = "https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword=project+manager"
    assert infojobs.PORTAL.next_page_url(url, 0) == url
    assert infojobs.PORTAL.next_page_url(url, 2).endswith("keyword=project+manager&page=3")
    assert infojobs.PORTAL.next_page_url(url + "&page=2", 1).endswith("page=3")
    assert infojobs.PORTAL.search_key(url) == infojobs.PORTAL.search_key(infojobs.PORTAL.next_page_url(url, 1) + "&sortBy=DATE")


# ---------------------------------------------------------------------------
# StepStone (ported unchanged)
# ---------------------------------------------------------------------------

def test_stepstone_keeps_its_old_selectors_and_url_rules():
    assert stepstone.CARD_SELECTORS == ["article[data-at='job-item']", "article.res-1vkl8ot"]
    assert stepstone.absolute_job_url("/stellenangebote--x--123-inline.html?foo=1") == \
        "https://www.stepstone.de/stellenangebote--x--123-inline.html"
    assert stepstone.absolute_job_url("https://www.stepstone.de/a?b=1") == "https://www.stepstone.de/a"
    p = stepstone.PORTAL
    assert p.flow == "legacy" and p.is_search_page("https://www.stepstone.de/jobs/planner")
    assert p.is_search_page("https://www.stepstone.de/stellenangebote--x--1-inline.html")
    assert not p.is_search_page("https://www.stepstone.de/")


# ---------------------------------------------------------------------------
# Age, block signals
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,days", [
    ("Hace 4d", 4), ("Hace 11h", 0), ("Hace 3 semanas", 21), ("30 nov", 8), ("5 dic", 3), ("Hoy", 0),
    ("vor 3 Tagen", 3), ("1 Woche", 7), ("", None), ("sometime", None), ("31 xyz", None)])
def test_age_days(text, days):
    assert base.parse_age_days(text, today=date(2026, 12, 8)) == days


def test_a_date_in_the_future_means_last_year():
    assert base.parse_age_days("30 dic", today=date(2026, 12, 8)) == 343


NORMAL_PAGES = [
    ("https://de.indeed.com/jobs?q=robotics+engineer", "Robotics Engineer Jobs in Berlin | Indeed", "Jobs Berlin"),
    ("https://www.kariyer.net/is-ilanlari", "İş İlanları - Güncel İş Fırsatları", "Giriş Yap / Üye Ol İş Ara"),
    ("https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword=captain",
     "Ofertas de trabajo de Project manager", "431 ofertas de project manager"),
]


@pytest.mark.parametrize("url,title,text", NORMAL_PAGES)
def test_normal_result_pages_are_not_blocks(url, title, text):
    assert portals.for_url(url).block_signals.detect(url, title, text) is None


@pytest.mark.parametrize("url,title,text", [
    ("https://www.kariyer.net/is-ilanlari?kw=x", "Access to this page has been denied",
     "Kısa bir güvenlik doğrulaması yapacağız…"),
    ("https://www.kariyer.net/is-ilanlari?kw=x", "Kariyer", "Aşağıdaki butona basılı tutarak doğrulamayı gerçekleştirebilirsin."),
    ("https://de.indeed.com/jobs?q=x", "Just a moment...", "Performing security verification"),
    ("https://de.indeed.com/jobs?q=x", "Indeed", "Verify you are human by completing the action below."),
    ("https://secure.indeed.com/auth?x=1", "Sign in", ""),
    ("https://www.infojobs.net/x", "Attention Required! | Cloudflare", ""),
    ("https://www.infojobs.net/captcha/check", "InfoJobs", ""),
])
def test_block_pages_are_detected(url, title, text):
    assert portals.for_url(url).block_signals.detect(url, title, text)


def test_block_guard_turns_403_and_captcha_pages_into_portal_blocked():
    page = MagicMock(url="https://www.kariyer.net/is-ilanlari")
    page.title.return_value = "Access to this page has been denied"
    page.evaluate.return_value = ""
    guard = kariyer.PORTAL.new_guard(page)
    with pytest.raises(base.PortalBlocked) as exc:
        guard.check()
    assert exc.value.portal == "kariyer" and "access denied" in str(exc.value)
    page.title.return_value = "İş İlanları"
    guard.check()                                                      # clean page: no error
    resp = MagicMock(url="https://www.kariyer.net/is-ilanlari", status=403)
    resp.request.is_navigation_request.return_value = True
    guard._on_response(resp)
    with pytest.raises(base.PortalBlocked):
        guard.check(deep=False)
    other = MagicMock(url="https://tracker.example.com/x", status=403)  # a tracker's 403 does not count
    other.request.is_navigation_request.return_value = True
    fresh = kariyer.PORTAL.new_guard(page)
    fresh._on_response(other)
    fresh.check(deep=False)
    sub = MagicMock(url="https://www.kariyer.net/img.png", status=403)  # neither does an image of the portal
    sub.request.is_navigation_request.return_value = False
    fresh._on_response(sub)
    fresh.check(deep=False)


# ---------------------------------------------------------------------------
# scraper dispatch
# ---------------------------------------------------------------------------

def _fake_playwright(urls):
    pages = [MagicMock(url=u, **{"is_closed.return_value": False}) for u in urls]
    pw = MagicMock()
    pw.chromium.connect_over_cdp.return_value.contexts = [MagicMock(pages=pages)]
    manager = MagicMock()
    manager.__enter__.return_value = pw
    return lambda: manager


def test_scrape_open_tabs_sends_each_tab_to_its_portal(monkeypatch):
    ind = "https://de.indeed.com/jobs?q=planner&l=Berlin"
    kar = "https://www.kariyer.net/is-ilanlari?kw=planlama"
    infoj = "https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword=planner"
    db.insert_search("indeed", 5, ind, "IND", "en")
    db.insert_search("kariyer", 6, kar, "KAR", "tr")
    db.insert_search("infojobs", 7, infoj, "IJ", "es")
    ids = {s["label"]: s["id"] for s in db.get_all_searches()}
    seen = []
    monkeypatch.setattr(scraper, "_is_edge_running", lambda: True)
    monkeypatch.setattr(scraper, "sync_playwright", _fake_playwright(
        [ind, ind + "&start=10", kar, infoj, "https://example.com/job/1", "https://www.indeed.com/viewjob?jk=a"]))
    monkeypatch.setattr(scraper, "_scrape_portal_tab",
                        lambda portal, page, **kw: seen.append((portal.name, {k: v for k, v in kw.items() if k != "opts"})) or (0, 0))
    scraper.scrape_open_tabs()
    assert seen == [("indeed", {"role_profile": 5, "language": "en", "search_id": ids["IND"]}),     # 2nd Indeed tab = same search
                    ("kariyer", {"role_profile": 6, "language": "tr", "search_id": ids["KAR"]}),
                    ("infojobs", {"role_profile": 7, "language": "es", "search_id": ids["IJ"]})]


def test_a_blocked_portal_is_skipped_for_the_rest_of_the_run_but_others_go_on(monkeypatch, capsys):
    kar1 = "https://www.kariyer.net/is-ilanlari?kw=a"
    kar2 = "https://www.kariyer.net/is-ilanlari?kw=b"
    ind = "https://de.indeed.com/jobs?q=planner"
    monkeypatch.setattr(scraper, "_is_edge_running", lambda: True)
    monkeypatch.setattr(scraper, "sync_playwright", _fake_playwright([kar1, kar2, ind]))
    calls = []

    def fake(portal, page, **kw):
        calls.append(portal.name)
        if portal.name == "kariyer":
            raise base.PortalBlocked("captcha (/is-ilanlari)", "kariyer")
        return 1, 0

    monkeypatch.setattr(scraper, "_scrape_portal_tab", fake)
    assert scraper.scrape_open_tabs() == (1, 0)
    assert calls == ["kariyer", "indeed"]                               # second Kariyer.net tab never tried
    out = capsys.readouterr().out
    assert "Kariyer.net is showing a security check" in out and "showed a security check earlier" in out


def test_match_search_knows_every_portal_and_never_guesses_in_strict_mode():
    db.insert_search("indeed", 5, "https://de.indeed.com/jobs?q=planner&l=Berlin", "IND", "en")
    db.insert_search("infojobs", 7, "https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword=a", "IJ", "es")
    searches = db.get_active_searches()
    got = scraper._match_search("https://de.indeed.com/jobs?l=Berlin&q=planner&start=10&vjk=zz", searches, strict=True)
    assert got["label"] == "IND"
    assert scraper._match_search("https://de.indeed.com/jobs?q=other", searches, strict=True) is None
    assert scraper._match_search("https://de.indeed.com/jobs?q=other", searches)["label"] == "IND"   # loose: same host
    assert scraper._match_search("https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword=a&page=3",
                                 searches, strict=True)["label"] == "IJ"


def test_only_results_pages_of_listable_portals_count_for_reading_later():
    assert scraper._listable_portal("https://de.indeed.com/jobs?q=x").name == "indeed"
    assert scraper._listable_portal("https://www.linkedin.com/jobs/search-results/?keywords=a").name == "linkedin"
    assert scraper._listable_portal("https://www.stepstone.de/jobs/planner") is None            # one-pass portal
    assert scraper._listable_portal("https://de.indeed.com/viewjob?jk=a") is None
    assert scraper._listable_portal("https://example.com/") is None


def test_indeed_sign_in_wall_is_told_apart_from_a_bot_check():
    wall = "https://secure.indeed.com/auth?co=DE&branding=page-two-signin&from=page-two-signin"
    assert indeed.PORTAL.is_sign_in_wall(wall) and not indeed.PORTAL.is_sign_in_wall("https://de.indeed.com/jobs?q=x")
    assert indeed.PORTAL.block_signals.detect(wall, "Anmelden | Indeed-Konto", "")     # still a block signal for the guard
    assert not kariyer.PORTAL.is_sign_in_wall(wall)
    assert "security check" in indeed.PORTAL.block_message and "login" in indeed.PORTAL.block_message


def test_sign_in_wall_needs_the_auth_page_and_the_marker_as_a_value():
    wall = "https://secure.indeed.com/auth?co=DE&branding=page-two-signin"
    assert indeed.PORTAL.is_sign_in_wall(wall)
    assert not indeed.PORTAL.is_sign_in_wall("https://de.indeed.com/jobs?q=page-two-signin")          # not the auth page
    assert not indeed.PORTAL.is_sign_in_wall("https://secure.indeed.com/auth?continue=x-page-two-signin-y")  # only inside a value
    assert not indeed.PORTAL.is_sign_in_wall("https://secure.indeed.com/captcha?branding=page-two-signin")
