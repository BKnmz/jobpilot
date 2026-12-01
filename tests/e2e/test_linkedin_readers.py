"""Offline browser test for the LinkedIn JS readers, on small hand-made fixture HTML.

No network and no LinkedIn: the fixtures only mimic the structure we rely on (componentkey on
cards, data-sdui-screen on the detail pane, element ids), with made-up job data.
"""
import pytest

from jobpilot import linkedin as li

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
    <div id="JobDetails_AboutTheJob_1000000002" componentkey="JobDetails_AboutTheJob_1000000002">
      <h2>About the job</h2>
      <span data-testid="expandable-text-box">We need a sample engineer.<br>Python and SQL.</span>
    </div>
  </div>
</div>
</body></html>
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
