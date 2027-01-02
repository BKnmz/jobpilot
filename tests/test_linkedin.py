"""Unit tests for the pure LinkedIn helpers (no browser)."""
import pytest

from jobpilot import linkedin as li


# --- block detection --------------------------------------------------------

@pytest.mark.parametrize("url", [
    "https://www.linkedin.com/authwall?trk=bf",
    "https://www.linkedin.com/login?session_redirect=x",
    "https://www.linkedin.com/uas/login?fromSignIn=true",
    "https://www.linkedin.com/checkpoint/challenge/abc",
    "https://www.linkedin.com/checkpoint/lg/login-submit",
])
def test_block_by_url(url):
    assert li.detect_linkedin_block(url, "Jobs | LinkedIn", "") is not None


@pytest.mark.parametrize("title", [
    "LinkedIn Login, Sign in | LinkedIn",
    "Security Verification | LinkedIn",
    "Let's do a quick security check | LinkedIn",
    "Please complete the CAPTCHA",
])
def test_block_by_title(title):
    assert li.detect_linkedin_block("https://www.linkedin.com/jobs/search-results/", title, "") is not None


@pytest.mark.parametrize("text", [
    "We noticed unusual activity from your network",
    "Let's do a quick security check to confirm you're not a robot",
    "Security verification required",
])
def test_block_by_text(text):
    assert li.detect_linkedin_block("https://www.linkedin.com/jobs/search-results/", "Jobs | LinkedIn", text)


def test_normal_pages_are_not_blocked():
    assert li.detect_linkedin_block(
        "https://www.linkedin.com/jobs/search-results/?currentJobId=123&keywords=AI",
        "Test Analyst (m/w/d) | Example GmbH | LinkedIn",
        "Test Analyst Example GmbH Berlin 2 days ago About the job") is None
    # a job whose title merely contains a risky word must not trip the check
    assert li.detect_linkedin_block(
        "https://www.linkedin.com/jobs/view/123/", "Challenge Manager | Example GmbH | LinkedIn", "") is None


def test_blocking_status():
    assert li.is_blocking_status(429)
    assert li.is_blocking_status(999)
    assert not li.is_blocking_status(200)
    assert not li.is_blocking_status(404)
    assert not li.is_blocking_status(None)


# --- parsing helpers --------------------------------------------------------

def test_split_location():
    assert li.split_location("Berlin, Germany · 2 days ago · 15 people clicked apply") == "Berlin, Germany"
    assert li.split_location("Berlin, Germany") == "Berlin, Germany"
    assert li.split_location("") == ""


def test_title_and_company_from_document_title():
    t = "Test Analyst (m/w/d) | Example GmbH | LinkedIn"
    assert li.title_from_document_title(t) == "Test Analyst (m/w/d)"
    assert li.company_from_document_title(t) == "Example GmbH"
    assert li.title_from_document_title("LinkedIn") == ""
    assert li.company_from_document_title("Jobs | LinkedIn") == ""


def test_job_id_from_componentkey():
    assert li.job_id_from_componentkey("job-card-component-ref-4489765754") == "4489765754"
    assert li.job_id_from_componentkey("auto-component-83a8bcea") == ""
    assert li.job_id_from_componentkey("") == ""


def test_clean_company():
    assert li.clean_company("Company, Example GmbH.") == "Example GmbH"
    assert li.clean_company("Example GmbH\n9,000 followers") == "Example GmbH"
    assert li.clean_company("") == ""


# --- URLs -------------------------------------------------------------------

SEARCH = "https://www.linkedin.com/jobs/search-results/?currentJobId=111&keywords=AI&geoId=106523486&distance=25"


def test_with_start_sets_param_and_keeps_others():
    url = li.with_start(SEARCH, 25)
    assert "start=25" in url
    assert "keywords=AI" in url and "geoId=106523486" in url and "distance=25" in url
    assert "currentJobId" not in url
    assert url.startswith("https://www.linkedin.com/jobs/search-results/?")


def test_with_start_replaces_existing_start():
    url = li.with_start(SEARCH + "&start=25", 50)
    assert url.count("start=") == 1 and "start=50" in url
    assert "start=" not in li.with_start(SEARCH + "&start=25", 0)


def test_get_start():
    assert li.get_start(SEARCH) == 0
    assert li.get_start(SEARCH + "&start=50") == 50
    assert li.get_start(SEARCH + "&start=abc") == 0


def test_search_key_ignores_layout_page_and_selection():
    a = "https://www.linkedin.com/jobs/search/?keywords=AI&geoId=1&distance=25"
    b = "https://www.linkedin.com/jobs/search-results/?currentJobId=9&keywords=AI&geoId=1&distance=25&start=25"
    c = "https://www.linkedin.com/jobs/search-results?skipRedirect=true&distance=25&geoId=1&keywords=AI&lipi=x"
    assert li.search_key(a) == li.search_key(b) == li.search_key(c)
    assert li.search_key(a) == li.search_key(a + "&f_TPR=r604800&trk=x&refId=y")     # past-week filter and tracking do not matter
    assert li.search_key(a) != li.search_key(a + "&f_WT=2")                         # another filter is another search
    assert li.search_key(a) != li.search_key(a.replace("keywords=AI", "keywords=data"))


def test_tab_url_helpers():
    assert li.is_search_tab_url(SEARCH)
    assert not li.is_search_tab_url("https://www.linkedin.com/jobs/view/123/")
    assert not li.is_search_tab_url("https://www.linkedin.com/jobs/collections/recommended/")
    assert not li.is_search_tab_url("https://www.stepstone.de/jobs/")
    assert li.is_new_layout_url(SEARCH)
    assert not li.is_new_layout_url("https://www.linkedin.com/jobs/search/?keywords=AI")


def test_selector_helpers():
    assert li.card_selector("42") == 'div[role="button"][componentkey="job-card-component-ref-42"]'
    assert li.view_url("42") == "https://www.linkedin.com/jobs/view/42/"
    assert li.CARD_SELECTORS[0] == li.NEW_CARD_SELECTOR
    assert li.LEGACY_CARD_SELECTORS[0] == "li[data-occludable-job-id]"


# --- card parsing (list pass) -------------------------------------------------

@pytest.mark.parametrize("text, days", [
    ("5 days ago", 5), ("1 day ago", 1), ("2 weeks ago", 14), ("1 week ago", 7), ("3 months ago", 90),
    ("1 month ago", 30), ("1 year ago", 365), ("4 hours ago", 0), ("30 minutes ago", 0), ("Just now", 0),
    ("vor 2 Tagen", 2), ("vor 1 Woche", 7), ("vor 3 Wochen", 21), ("vor 1 Monat", 30), ("vor 5 Stunden", 0),
    ("5 gün önce", 5), ("2 hafta önce", 14), ("1 ay önce", 30), ("3 saat önce", 0),
    ("hace 2 días", 2), ("hace 1 semana", 7), ("hace 2 meses", 60), ("hace 3 horas", 0),
    ("Posted 6 days ago", 6),
])
def test_parse_age_days(text, days):
    assert li.parse_age_days(text) == days


@pytest.mark.parametrize("text", ["", "Viewed", "Promoted", "yesterday-ish", None])
def test_parse_age_days_unknown_is_none(text):
    assert li.parse_age_days(text) is None


def _p(text, *spans):
    return {"text": text, "spans": [{"text": t, "hidden": h} for t, h in spans]}


def _raw(job_id, *tail, title="Test Role"):
    return {"id": job_id, "ps": [
        _p(title, ("", False), (title, True)), _p("Example GmbH"), _p("Berlin (Hybrid)"), *tail]}


def test_parse_card_reads_by_structure_not_line_order():
    age = _p("Posted 2 weeks ago\n2 weeks ago", ("Posted 2 weeks ago", False), ("2 weeks ago", True))
    card = li.parse_card(_raw("7", _p("12 company alumni work here", ("12 company alumni work here", False)),
                              age, _p("·"), _p("Promoted"), _p("·"), _p("Easy Apply")))
    assert card == {"job_id": "7", "title": "Test Role", "company": "Example GmbH", "location": "Berlin (Hybrid)",
                    "age_text": "2 weeks ago", "posted_days": 14, "flags": ["promoted", "easy_apply"]}


def test_parse_card_salary_line_is_not_the_age_and_viewed_replaces_the_age():
    card = li.parse_card(_raw("8", _p("48K EUR/yr - 60K EUR/yr", ("48K EUR/yr - 60K EUR/yr", False)),
                              _p("Viewed"), _p("·"), _p("Be an early applicant")))
    assert card["posted_days"] is None and card["age_text"] == "" and card["flags"] == ["viewed"]


def test_parse_card_strips_the_verified_suffix_when_there_is_no_clean_span():
    raw = {"id": "9", "ps": [_p("Test Role (Verified job)", ("Test Role (Verified job)", False)),
                             _p("Acme"), _p("Ulm")]}
    assert li.parse_card(raw)["title"] == "Test Role"


@pytest.mark.parametrize("flag_text, flag", [
    ("Saved", "saved"), ("Gespeichert", "saved"), ("Viewed", "viewed"), ("Angesehen", "viewed"),
    ("Gesponsert", "promoted"), ("Sponsorlu", "promoted"), ("Reposted 1 day ago", "reposted"),
    ("Einfach bewerben", "easy_apply"),
])
def test_parse_card_flags_in_other_languages(flag_text, flag):
    assert li.parse_card(_raw("1", _p(flag_text)))["flags"] == [flag]


def test_parse_card_with_too_few_paragraphs_is_empty():
    card = li.parse_card({"id": "5", "ps": [_p("Only title")]})
    assert card["job_id"] == "5" and card["title"] == "" and card["flags"] == []


def test_job_id_from_url():
    assert li.job_id_from_url("https://www.linkedin.com/jobs/view/12345/?x=1") == "12345"
    assert li.job_id_from_url("https://example.com/a") == ""


# --- past week filter -----------------------------------------------------------

def test_past_week_filter_is_set_and_removed_and_keeps_other_params():
    url = "https://www.linkedin.com/jobs/search-results/?keywords=AI&geoId=106523486&distance=25"
    on = li.with_past_week(url, True)
    assert li.is_past_week(on) and not li.is_past_week(url)
    assert "f_TPR=r604800" in on and "keywords=AI" in on and "geoId=106523486" in on and "distance=25" in on
    assert li.with_past_week(on, True).count("f_TPR") == 1                       # not added twice
    assert li.with_past_week(on, False) == url
    assert li.with_past_week(url + "&f_TPR=r86400", True).count("f_TPR") == 1    # another period is replaced
    assert li.with_past_week(url + "&f_TPR=r86400", True).endswith("f_TPR=r604800")


SAVED = "https://www.linkedin.com/jobs-tracker/?stage=saved"


def test_saved_list_is_a_search_page_but_the_other_tracker_tabs_are_not():
    assert li.is_saved_list_url(SAVED) and li.is_search_tab_url(SAVED) and li.PORTAL.is_search_page(SAVED)
    for url in ("https://www.linkedin.com/jobs-tracker/?stage=applied", "https://www.linkedin.com/jobs-tracker/",
                "https://notlinkedin.com/jobs-tracker/?stage=saved", "https://www.linkedin.com/jobs/search/?stage=saved"):
        assert not li.is_saved_list_url(url), url
    assert li.PORTAL.with_past_week(SAVED, True) is None                         # no such filter there


@pytest.mark.parametrize("title, lines, expected", [
    ("Test Analyst (m/w/d)", ["Test Analyst (m/w/d)", "Example GmbH · Berlin (Hybrid)", "Posted 3d ago"],
     ("Test Analyst (m/w/d)", "Example GmbH", "Berlin (Hybrid)", 3)),
    ("Planner (Verified job)", ["Planner (Verified job)\nPlanner", "A · B AG · Ulm (Remote)", "Reposted 2w ago"],
     ("Planner", "A · B AG", "Ulm (Remote)", 14)),
    ("Planner", ["Planner", "Demo AG · Ulm", "Posted 1mo ago"], ("Planner", "Demo AG", "Ulm", 30)),
    ("Planner", ["Planner", "Demo AG · Ulm", "Posted 25m ago"], ("Planner", "Demo AG", "Ulm", 0)),
    ("Planner", ["Planner", "Demo AG · Ulm"], ("Planner", "Demo AG", "Ulm", None)),
])
def test_parse_saved_job(title, lines, expected):
    job = li.parse_saved_job({"id": "1", "title": title, "lines": lines})
    assert (job["title"], job["company"], job["location"], job["posted_days"]) == expected
    assert set(job) == set(li.parse_card({}))                                    # the same dict as a search card
