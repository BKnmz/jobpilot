"""Offline browser test for the LinkedIn JS readers, on small hand-made fixture HTML.

No network and no LinkedIn: the fixtures only mimic the structure we rely on (componentkey on
cards, data-sdui-screen on the detail pane, element ids), with made-up job data.
"""
import pytest

from jobpilot import linkedin as li
from linkedin_fixtures import CARDS_PAGE

pytestmark = pytest.mark.e2e

SEARCH_PAGE = """
<html><head><title>Jobs | LinkedIn</title></head><body>
<div data-sdui-screen="com.example.flagshipnav.jobs.SemanticSearchResults">
  <div data-testid="lazy-column" componentkey="SearchResultsMainContent" style="height:200px;overflow:auto">
    <div><div role="button" tabindex="0" componentkey="job-card-component-ref-1000000001">
      <div componentkey="job-card-component-ref-1000000001"><p>Test Analyst (m/w/d)</p></div></div></div>
    <hr role="presentation">
    <div><div role="button" tabindex="0" componentkey="job-card-component-ref-1000000002">
      <div componentkey="job-card-component-ref-1000000002"><p>Sample Engineer</p></div></div></div>
    <hr role="presentation">
    <div><div role="button" tabindex="0" componentkey="job-card-component-ref-1000000003">
      <div componentkey="job-card-component-ref-1000000003"><p>Demo Manager</p></div></div></div>
    <div componentkey="auto-component-0000"></div>
  </div>
  <div data-sdui-screen="com.example.flagshipnav.jobs.SemanticJobDetails">
    <div>
      <a tabindex="0" href="https://www.linkedin.com/company/example-gmbh/life/" aria-label="Company, Example GmbH.">Example GmbH</a>
      <p><a href="https://www.linkedin.com/jobs/view/1000000002/?trackingId=x">Sample Engineer</a></p>
      <p><span>Berlin, Germany</span><span> · </span><span>2 days ago</span><span> · </span><span>15 applicants</span></p>
    </div>
    <div>
      <h2>About the job</h2>
      <p><span data-testid="expandable-text-box">We need a sample engineer.<br>Python and SQL.</span></p>
    </div>
    <div id="JobDetails_AboutTheCompany_1000000002">
      <h2>About the company</h2>
      <span data-testid="expandable-text-box">Example GmbH makes samples.</span>
    </div>
  </div>
</div>
</body></html>
"""

# The same pane the way LinkedIn built it before 2026-12: the description sits under an AboutTheJob id.
SEARCH_PAGE_OLD_ID = """
<html><body><div data-sdui-screen="com.example.flagshipnav.jobs.SemanticJobDetails">
  <a href="https://www.linkedin.com/company/example-gmbh/" aria-label="Company, Example GmbH.">Example GmbH</a>
  <p><a href="https://www.linkedin.com/jobs/view/1000000002/">Sample Engineer</a></p>
  <p>Berlin, Germany · 2 days ago</p>
  <div id="JobDetails_AboutTheJob_1000000002"><h2>About the job</h2><span>Old layout description.</span></div>
</div></body></html>
"""

VIEW_PAGE = """
<html><head><title>Test Analyst (m/w/d) | Example GmbH | LinkedIn</title></head><body>
<div data-sdui-screen="com.example.flagshipnav.jobs.JobDetails">
  <div>
    <p><a tabindex="0" href="https://www.linkedin.com/company/example-gmbh/" aria-label="Company, Example GmbH.">Example GmbH</a></p>
    <p>Test Analyst (m/w/d)</p>
    <p>Nuremberg, Bavaria, Germany · 5 days ago · Over 100 applicants</p>
    <p>No response insights available yet</p>
  </div>
  <div id="JobDetails_AboutTheJob_1000000001">
    <h2>About the job</h2><span>Check the product. Write test cases.</span>
  </div>
</div>
</body></html>
"""

VIEW_PAGE_NEW = """
<html><head><title>Test Analyst (m/w/d) | Example GmbH | LinkedIn</title></head><body>
<div>
  <p><a href="https://www.linkedin.com/company/example-gmbh/" aria-label="Company, Example GmbH.">Example GmbH</a></p>
  <p>Test Analyst (m/w/d)</p>
  <p>Nuremberg, Bavaria, Germany · 5 days ago</p>
  <p>No response insights available yet</p>
  <h2>About the job</h2>
  <p><span data-testid="expandable-text-box">Check the product.<br>Write test cases.</span></p>
  <div id="JobDetails_AboutTheCompany_1000000001"><span data-testid="expandable-text-box">About us text.</span></div>
</div>
</body></html>
"""

LEGACY_VIEW_PAGE = """
<html><head><title>Old Layout Role | Legacy AG | LinkedIn</title></head><body>
<h1>Old Layout Role</h1>
<div class="job-details-jobs-unified-top-card__company-name"><a href="/company/legacy-ag/">Legacy AG</a></div>
<span class="job-details-jobs-unified-top-card__bullet">Hamburg, Germany</span>
<div id="job-details">Legacy description text.</div>
</body></html>
"""

NO_PANE_PAGE = "<html><head><title>Jobs | LinkedIn</title></head><body><div>nothing here</div></body></html>"


def test_card_ids_are_unique_and_numeric(page):
    page.set_content(SEARCH_PAGE)
    ids = page.evaluate(li.JS_CARD_IDS, li.CARD_ID_PREFIX)
    assert ids == ["1000000001", "1000000002", "1000000003"]    # nested duplicates and non-cards ignored
    assert page.locator(li.NEW_CARD_SELECTOR).count() == 3
    assert page.locator(li.LIST_SELECTOR).count() == 1
    assert page.locator(li.LEGACY_CARD_SELECTORS[0]).count() == 0


def test_detail_pane_fields(page):
    page.set_content(SEARCH_PAGE)
    data = li.read_detail_pane(page)
    assert data["job_id"] == "1000000002"
    assert data["title"] == "Sample Engineer"
    assert data["company"] == "Example GmbH"
    assert data["location"] == "Berlin, Germany"
    assert "We need a sample engineer." in data["description"]
    assert "Python and SQL." in data["description"]


def test_detail_pane_absent(page):
    page.set_content(NO_PANE_PAGE)
    assert li.read_detail_pane(page) is None


def test_view_page_fields(page):
    page.set_content(VIEW_PAGE)
    data = li.read_view_page(page)
    assert data["title"] == "Test Analyst (m/w/d)"
    assert data["company"] == "Example GmbH"
    assert data["location"] == "Nuremberg, Bavaria, Germany"
    assert "Write test cases." in data["description"]


def test_view_page_legacy_fallback(page):
    page.set_content(LEGACY_VIEW_PAGE)
    data = li.read_view_page(page)
    assert data["title"] == "Old Layout Role"
    assert data["company"] == "Legacy AG"
    assert data["location"] == "Hamburg, Germany"
    assert data["description"] == "Legacy description text."


def test_block_snippet_reads_page_text(page):
    page.set_content("<html><head><title>Security Verification | LinkedIn</title></head>"
                     "<body>Let's do a quick security check</body></html>")
    snippet = page.evaluate(li.JS_TEXT_SNIPPET)
    assert li.detect_linkedin_block("https://www.linkedin.com/jobs/", page.title(), snippet)


def test_detail_pane_description_is_the_first_box_outside_the_company_block(page):
    page.set_content(SEARCH_PAGE)
    data = li.read_detail_pane(page)
    assert data["description"] == "We need a sample engineer.\nPython and SQL."
    assert "makes samples" not in data["description"]


def test_detail_pane_falls_back_to_the_about_the_job_id(page):
    page.set_content(SEARCH_PAGE_OLD_ID)
    data = li.read_detail_pane(page)
    assert "Old layout description." in data["description"]


def test_view_page_new_layout_description(page):
    page.set_content(VIEW_PAGE_NEW)
    data = li.read_view_page(page)
    assert data["description"] == "Check the product.\nWrite test cases."
    assert data["title"] == "Test Analyst (m/w/d)" and data["company"] == "Example GmbH"


def test_read_cards_splits_title_company_location_age_and_flags(page):
    page.set_content(CARDS_PAGE)
    cards = {c["job_id"]: c for c in li.read_cards(page)}
    assert list(cards) == ["2000000001", "2000000002", "2000000003", "2000000004", "2000000005", "2000000006"]
    first = cards["2000000001"]
    assert (first["title"], first["company"], first["location"]) == ("Test Analyst (m/w/d)", "Example GmbH", "Berlin (Hybrid)")
    assert first["age_text"] == "5 days ago" and first["posted_days"] == 5 and first["flags"] == ["promoted"]
    second = cards["2000000002"]                 # salary p before the age p; two flags
    assert second["posted_days"] == 7 and second["flags"] == ["easy_apply"]
    assert second["location"] == "Hamburg"
    assert cards["2000000003"]["flags"] == ["viewed", "promoted"] and cards["2000000003"]["posted_days"] is None
    german = cards["2000000004"]
    assert german["posted_days"] == 2 and german["flags"] == ["promoted"] and german["location"] == "München"
    assert cards["2000000005"]["flags"] == ["saved"]
    assert cards["2000000006"]["flags"] == [] and cards["2000000006"]["posted_days"] is None
    assert all(c["title"] and c["company"] and c["location"] for c in cards.values())
