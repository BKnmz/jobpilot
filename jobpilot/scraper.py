"""
scraper.py — Edge-based job scraper using remote debugging (CDP).

Flow:
  1. UI clicks "Open Browser" → python scraper.py --open
     - Launches Edge with remote debugging on port 9222
     - Opens LinkedIn Jobs and Stepstone in tabs
     - User logs in, sets up searches, leaves tabs open

  2. UI clicks "Ready to Scrape" → python scraper.py
     - Connects to the already-running Edge via CDP
     - Scrapes every open tab that looks like a job search results page
     - Inserts new jobs into jobs.db

Usage:
    python -m jobpilot.scraper --open       # open the browser (Step 1)
    python -m jobpilot.scraper              # scrape open tabs (Step 2)
    python -m jobpilot.scraper --diagnose   # inspect open tabs, write nothing
"""

import argparse
import os
import subprocess
import sys
import time

import requests
from playwright.sync_api import sync_playwright

from urllib.parse import urlparse

from . import linkedin as li
from . import paths
from .db import init_db, insert_job, get_active_searches, get_unopened_searches, mark_searches_opened, _connect

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/microsoft-edge",
    "/usr/bin/google-chrome",
]


def find_browser() -> str:
    """Path to Edge or Chrome. Set JOBPILOT_BROWSER to point at a different one."""
    override = os.environ.get("JOBPILOT_BROWSER", "").strip()
    if override:
        return override
    for candidate in _BROWSER_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    return _BROWSER_CANDIDATES[0]


EDGE_EXE         = find_browser()
EDGE_PROFILE_DIR = str(paths.EDGE_PROFILE_DIR)
DEBUG_PORT       = 9222
CDP_URL          = f"http://localhost:{DEBUG_PORT}"

# Fallback URLs if no searches are configured in DB
FALLBACK_URLS = [
    "https://www.linkedin.com/jobs/search/",
    "https://www.stepstone.de/jobs/",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _match_search(tab_url: str, searches: list) -> dict | None:
    """Find the best matching search record for a tab URL by domain + path prefix."""
    tab = urlparse(tab_url)
    # Pass 0: same LinkedIn search (keywords, location, filters), whatever the layout or page
    if li.is_search_tab_url(tab_url):
        for s in searches:
            if li.is_search_tab_url(s["search_url"]) and li.search_key(s["search_url"]) == li.search_key(tab_url):
                return s
    # Pass 1: exact path-prefix match
    for s in searches:
        s_parsed = urlparse(s["search_url"])
        if tab.netloc == s_parsed.netloc and tab.path.startswith(s_parsed.path):
            return s
    # Pass 2: same hostname fallback (first active match wins)
    for s in searches:
        s_parsed = urlparse(s["search_url"])
        if tab.netloc == s_parsed.netloc:
            return s
    return None


def _already_exists(source_url: str) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT id FROM jobs WHERE source_url=?", (source_url,)
        ).fetchone()
    return row is not None


def _is_edge_running() -> bool:
    """Check if Edge is already running with remote debugging on our port."""
    try:
        r = requests.get(f"{CDP_URL}/json/version", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


def _scroll_and_wait(page, times=3, pause=2.0):
    for _ in range(times):
        page.evaluate("window.scrollBy(0, window.innerHeight)")
        time.sleep(pause)


def _scroll_linkedin_panel(page, max_rounds=25, pause=1.5) -> list[str]:
    """
    Scroll LinkedIn's left job-list panel using mouse wheel (simulates real user scroll)
    and collect all unique /jobs/view/ URLs as they load.
    """
    collected: set[str] = set()

    # Position mouse over the left panel (left quarter of the viewport)
    vp = page.viewport_size or {"width": 1280, "height": 800}
    left_x = max(200, vp["width"] // 4)
    mid_y  = vp["height"] // 2

    # Move mouse to left panel and click once to make sure it has focus
    page.mouse.move(left_x, mid_y)
    page.mouse.click(left_x, mid_y)
    time.sleep(0.5)

    stable_rounds = 0
    for i in range(max_rounds):
        # Collect URLs visible now
        links: list[str] = page.evaluate("""() =>
            [...document.querySelectorAll('a[href*="/jobs/view/"]')]
                .map(a => a.href.split('?')[0])
                .filter(h => /\\/jobs\\/view\\/\\d/.test(h))
        """)
        before = len(collected)
        collected.update(links)
        after = len(collected)
        print(f"  Scroll {i+1}: {after} job URL(s)")

        if after == before:
            stable_rounds += 1
            if stable_rounds >= 3:
                break
        else:
            stable_rounds = 0

        # Scroll the left panel with mouse wheel — 3 wheel ticks per round
        for _ in range(3):
            page.mouse.wheel(0, 500)
            time.sleep(0.3)
        time.sleep(pause)

    return list(collected)


# ---------------------------------------------------------------------------
# Step 1 — Open browser
# ---------------------------------------------------------------------------

def open_browser():
    """Launch Edge with remote debugging and open new (never-opened) search tabs."""
    new_searches = get_unopened_searches()
    if new_searches:
        searches_to_open = new_searches
        print(f"Opening {len(new_searches)} new search URL(s) (never opened before).")
    else:
        all_active = get_active_searches()
        if all_active:
            searches_to_open = all_active
            print(f"All searches have been opened before — opening all {len(all_active)} active search(es).")
        else:
            searches_to_open = []

    if searches_to_open:
        urls_to_open = [s["search_url"] for s in searches_to_open]
    else:
        urls_to_open = FALLBACK_URLS
        print("No searches configured in DB — opening default homepages.")
        print("Add searches in the UI (Searches tab) for role-based scraping.")

    opened_ids = [s["id"] for s in searches_to_open] if searches_to_open else []

    if _is_edge_running():
        print("Edge is already running with remote debugging.")
        print("Opening new tabs in the existing window...")
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.connect_over_cdp(CDP_URL)
                ctx = browser.contexts[0] if browser.contexts else None
                if ctx:
                    for url in urls_to_open:
                        page = ctx.new_page()
                        page.goto(url, wait_until="domcontentloaded", timeout=15_000)
                        print(f"  Opened: {url}")
            if opened_ids:
                mark_searches_opened(opened_ids)
        except Exception as e:
            print(f"Could not open tabs: {e}")
        return

    if not os.path.isfile(EDGE_EXE):
        print(f"Could not find Edge or Chrome at: {EDGE_EXE}")
        print("Set the JOBPILOT_BROWSER environment variable to your browser's .exe path.")
        return

    os.makedirs(EDGE_PROFILE_DIR, exist_ok=True)
    print(f"Launching Edge with remote debugging on port {DEBUG_PORT}...")

    cmd = [
        EDGE_EXE,
        f"--remote-debugging-port={DEBUG_PORT}",
        f"--user-data-dir={EDGE_PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
    ] + urls_to_open

    subprocess.Popen(cmd)
    if opened_ids:
        mark_searches_opened(opened_ids)
    print("Edge launched.")
    print()
    print("In the browser:")
    print("  1. Log in to LinkedIn / Stepstone (if prompted)")
    print("  2. Verify filters are set correctly on each tab")
    print("  3. Leave all tabs open")
    print("  4. Go back to the UI and click 'Ready to Scrape'")


# ---------------------------------------------------------------------------
# Step 2 — Scrape open tabs
# ---------------------------------------------------------------------------

def scrape_open_tabs() -> tuple[int, int]:
    """Connect to running Edge and scrape all open job search tabs."""
    if not _is_edge_running():
        print("Edge is not running with remote debugging.")
        print("Click 'Open Browser' first, then set up your searches.")
        return 0, 0

    total_added = total_skipped = 0
    active_searches = get_active_searches()

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(CDP_URL)
        contexts = browser.contexts

        if not contexts:
            print("No browser context found.")
            return 0, 0

        # Read every tab's URL once and pick tabs by URL; tab order does not matter
        tabs = [(p, p.url) for ctx in contexts for p in ctx.pages if not p.is_closed()]
        print(f"Found {len(tabs)} open tab(s).")

        seen_searches: set[str] = set()
        linkedin_blocked = False

        for page, url in tabs:
            print(f"\nTab: {url[:80]}")

            # Find the matching search config for this tab
            search = _match_search(url, active_searches)
            role_profile = search["role_profile"] if search else None
            language = search["language"] if search else None
            search_id = search["id"] if search else None
            if search:
                print(f"  -> Matched search: {search['label']} (profile={role_profile}, lang={language})")

            if li.is_search_tab_url(url):
                key = li.search_key(url)
                if key in seen_searches:
                    print("  Same search as another open tab — skipping the duplicate.")
                    continue
                seen_searches.add(key)
                if linkedin_blocked:
                    print("  Skipping: LinkedIn asked for a login or security check earlier in this run.")
                    continue
                try:
                    a, s = _scrape_linkedin_tab(page, role_profile=role_profile, language=language, search_id=search_id)
                except li.LinkedInBlocked as e:
                    linkedin_blocked = True
                    print(f"  Stopped: {e}")
                    print(li.BLOCK_MESSAGE)
                    continue
                total_added += a
                total_skipped += s

            elif "stepstone.de/jobs" in url or "stepstone.de/stellenangebote" in url:
                a, s = _scrape_stepstone_tab(page, role_profile=role_profile, language=language, search_id=search_id)
                total_added += a
                total_skipped += s

            else:
                print("  Not a job search tab — skipping.")

    return total_added, total_skipped


# ---------------------------------------------------------------------------
# LinkedIn tab scraper
# ---------------------------------------------------------------------------
# Selectors and JS readers live in linkedin.py (new AI search layout first, old layout as fallback).

def _settle(page, pause: float = 2.0) -> None:
    """Wait for the page to finish loading (LinkedIn redirects and renders late)."""
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15_000)
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=10_000)
    except Exception:
        pass
    time.sleep(pause)


def _retry_once(page, fn):
    """Run fn(). If LinkedIn redirected the tab meanwhile ("Execution context was destroyed",
    /jobs/search/ -> /jobs/search-results/), let the page settle and run it once more."""
    try:
        return fn()
    except li.LinkedInBlocked:
        raise
    except Exception as e:
        msg = str(e).lower()
        if "context was destroyed" in msg or "navigat" in msg:
            _settle(page)
            return fn()
        raise


def _goto_checked(page, guard, url: str) -> None:
    """Navigate the tab, then look for 429/999 and login/checkpoint pages."""
    resp = _retry_once(page, lambda: page.goto(url, wait_until="domcontentloaded", timeout=25_000))
    if resp is not None and li.is_blocking_status(resp.status):
        raise li.LinkedInBlocked(f"HTTP {resp.status} from linkedin.com")
    _settle(page, 1.5)
    guard.check()


def _viewport_size(page) -> tuple[int, int]:
    try:
        w, h = page.evaluate("() => [innerWidth, innerHeight]")
        return int(w), int(h)
    except Exception:
        return 1280, 800


def _list_center(page) -> tuple[float, float]:
    """A point over the scrollable results list (the wheel only scrolls what is under the mouse)."""
    try:
        box = page.locator(li.LIST_SELECTOR).first.bounding_box(timeout=2_000)
        if box:
            return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    except Exception:
        pass
    w, h = _viewport_size(page)
    return max(200, w // 4), h // 2


def _collect_card_ids(page, max_rounds: int = 8) -> list[str]:
    """Wheel-scroll the results list and collect the job ids of all cards (about 25 per page)."""
    ids: list[str] = []
    page.mouse.move(*_list_center(page))
    stable = 0
    for i in range(max_rounds):
        before = len(ids)
        for jid in page.evaluate(li.JS_CARD_IDS, li.CARD_ID_PREFIX):
            if jid not in ids:
                ids.append(jid)
        print(f"  Scroll {i+1}: {len(ids)} job ID(s)")
        stable = stable + 1 if len(ids) == before else 0
        if (ids and stable >= 2) or (not ids and i >= 2):
            break
        for _ in range(3):
            page.mouse.wheel(0, 500)
            time.sleep(0.3)
        time.sleep(1.5)
    return ids


def _read_card(page, job_id: str) -> dict | None:
    """Click the card of job_id and read the right-hand pane; None if the pane does not show it."""
    card = page.locator(li.card_selector(job_id)).first
    card.scroll_into_view_if_needed(timeout=5_000)
    card.click(timeout=5_000)
    deadline = time.time() + 8
    while time.time() < deadline:
        time.sleep(0.6)
        data = li.read_detail_pane(page)
        if data and data["job_id"] == job_id and data["title"] and data["description"]:
            return data
    return None


def _scrape_new_layout(page, guard, search_url, role_profile, language, search_id=None) -> tuple[int, int, int]:
    """Strategy C: AI search layout. Cards carry the job id in componentkey; click each card and
    read the pane, fall back to /jobs/view/<id>/. Returns (added, skipped, found)."""
    print("  Strategy C: new search layout (job ids from card componentkey)")
    added = skipped = 0
    seen: set[str] = set()
    failures = 0
    base_start = li.get_start(search_url)
    left_search = False

    for n in range(li.MAX_RESULT_PAGES):
        if n:
            time.sleep(li.pause())
            _goto_checked(page, guard, li.with_start(search_url, base_start + n * li.PAGE_SIZE))
            left_search = True
        ids = _retry_once(page, lambda: _collect_card_ids(page))
        guard.check()
        new_ids = [j for j in ids if j not in seen]
        seen.update(ids)
        print(f"  Page {n+1}: {len(ids)} cards")
        if not ids:
            break

        fallback: list[str] = []
        for k, jid in enumerate(new_ids):
            if _already_exists(li.view_url(jid)):
                skipped += 1
                continue
            if added + len(fallback) >= li.MAX_NEW_JOBS:
                print(f"  Reached the limit of {li.MAX_NEW_JOBS} new jobs per run.")
                break
            data = None
            try:
                data = _read_card(page, jid)
            except Exception as e:
                print(f"  Warning: card {jid} — {str(e).splitlines()[0]}")
            if data:
                insert_job(data["title"], data["company"], data["location"], data["description"],
                           li.view_url(jid), role_profile=role_profile, language=language, search_id=search_id)
                added += 1
                failures = 0
                print(f"  + {data['title']} @ {data['company']}")
            else:
                fallback.append(jid)
            guard.check(deep=(k % 5 == 4))
            time.sleep(li.pause())

        for jid in fallback:
            if failures >= li.MAX_FAILURES_IN_ROW:
                break
            left_search = True
            try:
                _goto_checked(page, guard, li.view_url(jid))
                data = li.read_view_page(page)
            except li.LinkedInBlocked:
                raise
            except Exception as e:
                print(f"  Warning: {jid} — {str(e).splitlines()[0]}")
                data = None
            if data and data["title"]:
                insert_job(data["title"], data["company"], data["location"], data["description"],
                           li.view_url(jid), role_profile=role_profile, language=language, search_id=search_id)
                added += 1
                failures = 0
                print(f"  + {data['title']} @ {data['company']}")
            else:
                failures += 1
            time.sleep(li.pause())

        if failures >= li.MAX_FAILURES_IN_ROW:
            print(f"  Stopping this tab: {li.MAX_FAILURES_IN_ROW} jobs in a row could not be read.")
            break
        if added >= li.MAX_NEW_JOBS:
            break

    if left_search:
        try:
            page.goto(search_url, wait_until="domcontentloaded", timeout=15_000)
        except Exception:
            pass
    return added, skipped, len(seen)


def _scrape_legacy_cards(page, cards, role_profile, language, search_id=None) -> tuple[int, int, int]:
    """Strategy A: old layout, cards in DOM. Click each to load the detail panel, read the JD in place."""
    added = skipped = 0
    # Scroll to load more cards first
    _scroll_linkedin_panel(page, max_rounds=15, pause=1.2)
    # Re-query after scrolling
    for sel in li.LEGACY_CARD_SELECTORS:
        more = page.query_selector_all(sel)
        if more:
            cards = more
            break
    print(f"  After scroll: {len(cards)} cards")

    for card in cards:
        try:
            # Extract job ID → build canonical /jobs/view/ URL
            job_id = (
                card.get_attribute("data-occludable-job-id")
                or card.get_attribute("data-job-id")
                or ""
            )
            if job_id:
                job_url = li.view_url(job_id)
            else:
                link_el = card.query_selector("a[href*='/jobs/view/']")
                if not link_el:
                    skipped += 1
                    continue
                job_url = link_el.get_attribute("href").split("?")[0]

            if _already_exists(job_url):
                skipped += 1
                continue

            # Click card → wait for right panel to load
            card.scroll_into_view_if_needed()
            card.click()
            time.sleep(2.0)

            # Read all fields from the right detail panel (works regardless of obfuscated card CSS)
            title = ""
            for sel in li.LEGACY_TITLE_SELECTORS:
                el = page.query_selector(sel)
                if el:
                    t = el.inner_text().strip().splitlines()[0]
                    if t:
                        title = t
                        break
            if not title:
                skipped += 1
                continue

            company = ""
            for sel in li.LEGACY_COMPANY_SELECTORS:
                el = page.query_selector(sel)
                if el:
                    company = el.inner_text().strip().splitlines()[0]
                    break

            location = ""
            for sel in li.LEGACY_LOCATION_SELECTORS:
                el = page.query_selector(sel)
                if el:
                    location = el.inner_text().strip().splitlines()[0]
                    break

            jd_el = page.query_selector(li.LEGACY_JD_SELECTORS)
            jd_text = jd_el.inner_text().strip() if jd_el else ""

            insert_job(title, company, location, jd_text, job_url,
                       role_profile=role_profile, language=language, search_id=search_id)
            added += 1
            print(f"  + {title} @ {company}")

        except Exception as e:
            print(f"  Warning: skipped card — {e}")
    return added, skipped, len(cards)


def _scrape_by_ids(page, guard, search_url, role_profile, language, search_id=None) -> tuple[int, int, int]:
    """Strategy B (fallback): scroll to collect job IDs, then visit each /jobs/view/<id>/."""
    print("  Strategy B: collecting job IDs via scroll...")
    added = skipped = 0
    job_ids: set[str] = set()

    w, h = _viewport_size(page)
    lx, ly = max(200, w // 4), h // 2
    page.mouse.move(lx, ly)
    page.mouse.click(lx, ly)
    time.sleep(0.5)

    for i in range(25):
        ids = page.evaluate("""() => {
            const els = document.querySelectorAll('[data-occludable-job-id],[data-job-id]');
            return [...new Set([...els].map(e =>
                e.getAttribute('data-occludable-job-id') ||
                e.getAttribute('data-job-id')
            ).filter(Boolean))];
        }""")
        ids += page.evaluate(li.JS_CARD_IDS, li.CARD_ID_PREFIX)
        before = len(job_ids)
        job_ids.update(ids)
        print(f"  Scroll {i+1}: {len(job_ids)} job ID(s)")
        for _ in range(3):
            page.mouse.wheel(0, 500)
            time.sleep(0.3)
        time.sleep(1.2)
        if len(job_ids) == before and i > 3:
            break

    print(f"  Collected {len(job_ids)} unique job ID(s)")
    failures = 0
    for jid in job_ids:
        if added >= li.MAX_NEW_JOBS or failures >= li.MAX_FAILURES_IN_ROW:
            break
        job_url = li.view_url(jid)
        try:
            if _already_exists(job_url):
                skipped += 1
                continue
            _goto_checked(page, guard, job_url)
            data = li.read_view_page(page)
            if not data["title"]:
                failures += 1
                continue
            insert_job(data["title"], data["company"], data["location"], data["description"],
                       job_url, role_profile=role_profile, language=language, search_id=search_id)
            added += 1
            failures = 0
            print(f"  + {data['title']} @ {data['company']}")
            time.sleep(li.pause())
        except li.LinkedInBlocked:
            raise
        except Exception as e:
            failures += 1
            print(f"  Warning: {e}")
    try:
        page.goto(search_url, wait_until="domcontentloaded", timeout=15_000)
    except Exception:
        pass
    return added, skipped, len(job_ids)


def _scrape_linkedin_tab(page, role_profile=None, language=None, search_id=None) -> tuple[int, int]:
    """
    Scrape a LinkedIn job search tab.
    Strategy C (new AI search layout): job ids from card componentkey, click each card, read the pane.
    Strategy A (old layout, fast): cards in DOM — click each to load detail panel, read JD in-place.
    Strategy B (fallback): scroll panel to collect job IDs, visit each page individually.
    Raises li.LinkedInBlocked when LinkedIn shows a login, security check or rate limit.
    """
    print("[LinkedIn] Scraping...")
    added = skipped = found = 0
    guard = li.BlockGuard(page)

    try:
        _settle(page)       # LinkedIn may still be redirecting /jobs/search/ -> /jobs/search-results/
        guard.check()
        search_url = page.url

        new_cards = _retry_once(page, lambda: page.locator(li.NEW_CARD_SELECTOR).count())
        is_new = (new_cards > 0 or li.is_new_layout_url(search_url)
                  or _retry_once(page, lambda: page.locator(li.LIST_SELECTOR).count()) > 0)

        if is_new:
            added, skipped, found = _scrape_new_layout(page, guard, search_url, role_profile, language, search_id)
        else:
            cards = []
            for sel in li.LEGACY_CARD_SELECTORS:
                cards = _retry_once(page, lambda: page.query_selector_all(sel))
                if cards:
                    print(f"  Strategy A: {len(cards)} cards via '{sel}'")
                    break
            if cards:
                added, skipped, found = _scrape_legacy_cards(page, cards, role_profile, language, search_id)
            else:
                added, skipped, found = _scrape_by_ids(page, guard, search_url, role_profile, language, search_id)

    except li.LinkedInBlocked:
        print(f"  {added} added, {skipped} skipped")
        raise
    except Exception as e:
        print(f"  Error: {e}")
    finally:
        guard.close()

    print(f"  {added} added, {skipped} skipped")
    if added == 0:
        if skipped > 0:
            print(f"  0 new jobs: all {skipped} job(s) on this tab are already in the database. "
                  "Next step: change the search or filters, or scrape a different tab.")
        elif found == 0:
            print("  0 new jobs: no job cards were found on this tab. Next step: make sure the tab shows "
                  "a LinkedIn job search with results (scroll the list once by hand), then scrape again. "
                  "Run Diagnose if it keeps happening.")
        else:
            print(f"  0 new jobs: {found} job(s) were found but none could be read. LinkedIn may have "
                  "changed its page. Next step: run Diagnose and report the output.")
    return added, skipped



# ---------------------------------------------------------------------------
# Stepstone tab scraper
# ---------------------------------------------------------------------------

def _scrape_stepstone_tab(page, role_profile=None, language=None, search_id=None) -> tuple[int, int]:
    print("[Stepstone] Scraping...")
    added = skipped = 0

    try:
        _scroll_and_wait(page, times=3, pause=2)

        cards = page.query_selector_all("article[data-at='job-item']")
        if not cards:
            cards = page.query_selector_all("article.res-1vkl8ot")

        print(f"  Found {len(cards)} job cards")

        # --- Pass 1: collect all metadata while still on the listing page ---
        jobs_to_visit = []
        for card in cards:
            try:
                link_el = card.query_selector("a[href*='/stellenangebote--']") or card.query_selector("a")
                if not link_el:
                    skipped += 1
                    continue

                href = link_el.get_attribute("href") or ""
                job_url = href if href.startswith("http") else f"https://www.stepstone.de{href}"
                job_url = job_url.split("?")[0]

                if _already_exists(job_url):
                    skipped += 1
                    continue

                title_el = card.query_selector("[data-at='job-item-title'], h2.res-nehv70")
                title = title_el.inner_text().strip() if title_el else "Unknown"

                company_el = card.query_selector("[data-at='job-item-company-name'], span.res-1foufh")
                company = company_el.inner_text().strip() if company_el else ""

                location_el = card.query_selector("[data-at='job-item-location'], span.res-1btlclk")
                location = location_el.inner_text().strip() if location_el else ""

                jobs_to_visit.append((job_url, title, company, location))

            except Exception as e:
                print(f"  Warning: skipped card metadata — {e}")

        # --- Pass 2: visit each job page to get full JD ---
        listing_url = page.url
        for job_url, title, company, location in jobs_to_visit:
            try:
                page.goto(job_url, wait_until="domcontentloaded", timeout=20_000)
                time.sleep(1.5)
                jd_el = page.query_selector(
                    "[data-at='job-ad-content'], .at-section-text-description, "
                    ".jobdescription, [class*='jobDescription']"
                )
                jd_text = jd_el.inner_text().strip() if jd_el else ""
                insert_job(title, company, location, jd_text, job_url,
                           role_profile=role_profile, language=language, search_id=search_id)
                added += 1
                print(f"  + {title} @ {company}")
            except Exception as e:
                print(f"  Warning: could not get JD for {title} — {e}")

        # Return to the original listing page
        page.goto(listing_url, wait_until="domcontentloaded", timeout=20_000)

    except Exception as e:
        print(f"  Error: {e}")

    print(f"  {added} added, {skipped} skipped")
    return added, skipped


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def diagnose():
    """Print what tabs are open and whether the scraper can see job cards — no data written."""
    print("\n=== Scraper Diagnosis ===\n")
    if not _is_edge_running():
        print("FAIL: Edge is not running with remote debugging on port 9222.")
        print("      Click 'Open Browser' in the app first.")
        return

    print("OK: Edge is running with remote debugging.\n")
    active_searches = get_active_searches()
    print(f"Active searches in DB: {len(active_searches)}")
    for s in active_searches:
        print(f"  [{s['id']}] {s['label']}  ({s['platform']}, profile={s['role_profile']}, lang={s['language']})")
        print(f"       {s['search_url'][:90]}")

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(CDP_URL)
        all_pages = [p for ctx in browser.contexts for p in ctx.pages]
        print(f"\nOpen tabs: {len(all_pages)}")

        for i, page in enumerate(all_pages):
            url = page.url
            title = page.title()
            print(f"\n  Tab {i+1}: {title[:60]}")
            print(f"          {url[:100]}")

            search = _match_search(url, active_searches)
            if search:
                print(f"          -> Matched: '{search['label']}'")
            else:
                print(f"          -> No matching search config")

            is_li = li.is_search_tab_url(url)
            is_ss = "stepstone.de/jobs" in url or "stepstone.de/stellenangebote" in url

            if is_li:
                print("          -> LinkedIn job page detected")
                layout = "new AI search layout (/jobs/search-results/)" if li.is_new_layout_url(url) else "old layout"
                print(f"          -> Layout by URL: {layout}")
                try:
                    snippet = page.evaluate(li.JS_TEXT_SNIPPET)
                except Exception:
                    snippet = ""
                reason = li.detect_linkedin_block(url, title, snippet)
                print(f"          -> Block signal: {reason or 'none'}")
                cards = []
                for sel in li.CARD_SELECTORS:
                    found = page.query_selector_all(sel)
                    print(f"          -> Selector '{sel}': {len(found)} result(s)")
                    if found and not cards:
                        cards = found
                print(f"          -> New layout list container: {page.locator(li.LIST_SELECTOR).count()}, "
                      f"detail pane: {page.locator(li.PANE_ROOT_SELECTOR).count()}, "
                      f"card ids: {len(page.evaluate(li.JS_CARD_IDS, li.CARD_ID_PREFIX))}")
                if not cards:
                    print("          -> NO JOB CARDS FOUND — running scroll test + DOM dump:")
                    # Try mouse scroll on left panel and recount links
                    lx, ly = _list_center(page)
                    page.mouse.move(lx, ly)
                    time.sleep(0.5)
                    for _ in range(5):
                        page.mouse.wheel(0, 500)
                        time.sleep(0.4)
                    time.sleep(1.5)
                    after_scroll = page.evaluate("""() =>
                        [...document.querySelectorAll('a[href*="/jobs/view/"]')]
                            .map(a => a.href.split('?')[0])
                            .filter(h => /\\/jobs\\/view\\/\\d/.test(h)).length
                    """)
                    print(f"          -> After mouse scroll: {after_scroll} job link(s) found")
                    dom_info = page.evaluate("""() => {
                        const info = {};
                        // Count likely job list containers
                        const selectors = [
                            'ul.scaffold-layout__list-container',
                            'div.scaffold-layout__list',
                            'div[class*="jobs-search"]',
                            'ul[class*="jobs"]',
                            'li[class*="job"]',
                            'div[class*="job-card"]',
                            'a[href*="/jobs/view/"]',
                            '[data-job-id]',
                            'li[data-occludable-job-id]',
                            '[data-occludable-job-id]',
                            '[data-view-name]',
                        ];
                        for (const sel of selectors) {
                            const count = document.querySelectorAll(sel).length;
                            if (count > 0) info[sel] = count;
                        }
                        // Sample first job link href
                        const link = document.querySelector('a[href*="/jobs/view/"]');
                        if (link) info['sample_job_link'] = link.href.substring(0, 80);
                        // First 3 unique data-* attributes on any element
                        const el = document.querySelector('li');
                        if (el) info['first_li_classes'] = el.className.substring(0, 120);
                        return info;
                    }""")
                    for k, v in dom_info.items():
                        print(f"             {k}: {v}")
            elif is_ss:
                print("          -> Stepstone job page detected")
            else:
                print("          -> Not a recognised job search page (will be skipped)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open",     action="store_true", help="Open the browser (Step 1)")
    parser.add_argument("--diagnose", action="store_true", help="Diagnose open tabs without scraping")
    args = parser.parse_args()

    init_db()

    if args.open:
        open_browser()
        return

    if args.diagnose:
        diagnose()
        return

    # Step 2 — scrape
    added, skipped = scrape_open_tabs()
    print(f"\nDone — {added} new jobs added, {skipped} duplicates skipped.")


if __name__ == "__main__":
    main()
