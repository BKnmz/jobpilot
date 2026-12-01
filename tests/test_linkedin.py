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
    assert li.search_key(a) != li.search_key(a + "&f_TPR=r86400")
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
