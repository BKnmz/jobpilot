"""
scraper.py — Edge-based job scraper using remote debugging (CDP).

JobPilot normally works in the browser the user has open (browser.py): the find run opens its own tabs
there and closes them at the end. The steps below describe the other mode, a separate window
(setting browser_mode = "separate", or JOBPILOT_BROWSER_MODE=separate).

Flow:
  1. UI clicks "Open Browser" → python scraper.py --open
     - Launches Edge with remote debugging on port 9222
     - Opens your saved search URLs (LinkedIn, Indeed, StepStone, Kariyer.net, InfoJobs) in tabs
     - User logs in, sets up searches, leaves tabs open

  2. UI clicks "Ready to Scrape" → python scraper.py
     - Connects to the already-running Edge via CDP
     - Scrapes every open tab that looks like a job search results page
     - LinkedIn: list pass over up to 3 result pages (no clicks, about 5 s a page) stores every card
       as a 'listed' job, a free pre-rank (profile keywords + newer is better) picks the best N, and
       only those are clicked to read the description; they become 'new' and can be scored.
       Viewed or saved cards only get a small rank penalty. The Stop button drops a scrape.stop
       file in HOME that is checked between jobs; scrape.lock (the PID) allows one run at a time.
       Limits are per run: at most --top (max 40) detail reads over all tabs together.
     - Indeed, Kariyer.net and InfoJobs (jobpilot/portals/) use the same two passes through the common
       portal interface; a captcha, "access denied" page or 403/429 stops that portal for the run.
       StepStone uses the same two passes on the open results page (no further result pages).
       Any other job page: --add-open-pages / --add-url (AI reader).
  `python -m jobpilot.pipeline.find` does open, list, read and score in one run.

Usage:
    python -m jobpilot.scraper --open          # open the browser (Step 1)
    python -m jobpilot.scraper                 # scrape open tabs, read the top 15 (Step 2)
    python -m jobpilot.scraper --top 25        # read the best 25 jobs (max 40)
    python -m jobpilot.scraper --list-only     # only list the jobs, read no descriptions
    python -m jobpilot.scraper --ai-prerank    # rate titles with one AI call instead of keywords
    python -m jobpilot.scraper --read-listed 15  # read the next 15 best jobs that are only listed
    python -m jobpilot.scraper --diagnose      # inspect open tabs, write nothing
    python -m jobpilot.scraper --add-open-pages --tab-url URL  # AI-read the open tab(s) you name
    python -m jobpilot.scraper --add-url URL     # open URL in the browser and AI-read the job
"""

import argparse
import contextlib
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field

import requests
from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright

from urllib.parse import urlparse

from . import linkedin as li
from . import browser as own_browser
from . import db, paths, portals, prerank, stopflag
from .portals import base as pbase
from .portals import stepstone as ss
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

def _match_search(tab_url: str, searches: list, strict: bool = False) -> dict | None:
    """Find the best matching search record for a tab URL by domain + path prefix.

    strict=True only accepts the same search of the same portal (see Portal.search_key: page, selected
    job, tracking and the past-week filter do not count), never a guess by host or path."""
    tab = urlparse(tab_url)
    # Pass 0: same search (keywords, location, filters) on the same portal, whatever the page
    tab_portal = portals.search_portal_for(tab_url)
    if tab_portal:
        key = tab_portal.search_key(tab_url)
        for s in searches:
            if portals.search_portal_for(s["search_url"]) is tab_portal and tab_portal.search_key(s["search_url"]) == key:
                return s
    if strict:
        return None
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
    """The browser JobPilot uses can be reached: the user's own one, or our window on our port."""
    if own_browser.own_window():
        return own_browser.find()[0] == own_browser.READY
    try:
        r = requests.get(f"{CDP_URL}/json/version", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


def _scroll_and_wait(page, times=3, pause=2.0):
    for _ in range(times):
        page.evaluate("window.scrollBy(0, window.innerHeight)")
        time.sleep(pause)


def _scroll_to_end(page, max_steps: int = 30) -> None:
    """Scroll down step by step until the end of the page, for lists that draw a card only when it
    comes into view."""
    for _ in range(max_steps):
        _check_stop()
        if page.evaluate("window.scrollY + window.innerHeight >= document.body.scrollHeight - 5"):
            return
        page.evaluate("window.scrollBy(0, Math.max(300, window.innerHeight * 0.8))")
        time.sleep(0.8)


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
# The connection to the browser
# ---------------------------------------------------------------------------

_SESSION = None                  # the open connection of this process
_OWN_TABS: list = []             # tabs JobPilot opened in the user's own window


@contextlib.contextmanager
def browser_session():
    """The connection to the browser. Steps inside one session share it, because the user's own browser
    asks for permission at every new connection. In that browser the tabs JobPilot opened are closed at
    the end, except one per site that waits for a login or security check."""
    global _SESSION
    if _SESSION is not None:
        yield _SESSION
        return
    own = own_browser.own_window()
    with sync_playwright() as pw:
        _SESSION = own_browser.connect(pw) if own else pw.chromium.connect_over_cdp(CDP_URL)
        try:
            yield _SESSION
        finally:
            _close_own_tabs()
            _SESSION = None


def _pages(browser) -> list:
    """The tabs a run may use. In the user's own window only those JobPilot opened: their other tabs are
    never read, reloaded or closed."""
    pages = _OWN_TABS if own_browser.own_window() else [p for ctx in browser.contexts for p in ctx.pages]
    return [p for p in pages if not p.is_closed()]


def _new_tab(browser):
    if not own_browser.own_window():
        return browser.contexts[0].new_page()
    page = own_browser.new_tab(browser)
    _OWN_TABS.append(page)
    return page


def _close_own_tabs() -> None:
    kept = set()
    for page in _OWN_TABS:
        try:
            portal = portals.for_url(page.url)
            if portal and portal.name not in kept and _block_reason(page, portal):
                kept.add(portal.name)
            else:
                page.close()
        except Exception:                            # closed by the user, or the connection is gone
            pass
    _OWN_TABS.clear()


def start_browser() -> bool:
    """Make sure the browser can be reached; start it if needed. False when it cannot be used."""
    if _is_edge_running():
        return True
    if own_browser.own_window():
        state, found = own_browser.find()
        if state == own_browser.MISSING:
            print("Could not find Edge or Chrome.")
            return False
        if state == own_browser.SWITCH_OFF:
            print(f"The switch for JobPilot is off in {found.label}: {found.switch_address}")
            return False
        own_browser.start(found)
    elif not _launch_browser([]):
        return False
    deadline = time.time() + BROWSER_WAIT_SECONDS
    while not _is_edge_running():
        if time.time() >= deadline:
            print("The browser did not start in time.")
            return False
        time.sleep(0.5)
    return True


# ---------------------------------------------------------------------------
# Step 1 — Open browser
# ---------------------------------------------------------------------------

def _launch_browser(urls: list[str]) -> bool:
    """Start Edge/Chrome with remote debugging on our profile. False when no browser is installed."""
    if not os.path.isfile(EDGE_EXE):
        print(f"Could not find Edge or Chrome at: {EDGE_EXE}")
        print("Set the JOBPILOT_BROWSER environment variable to your browser's .exe path.")
        return False

    os.makedirs(EDGE_PROFILE_DIR, exist_ok=True)
    print(f"Launching Edge with remote debugging on port {DEBUG_PORT}...")

    cmd = [
        EDGE_EXE,
        f"--remote-debugging-port={DEBUG_PORT}",
        f"--user-data-dir={EDGE_PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        # Edge would sign this window in to the Windows account and start the user's extensions in it
        "--disable-extensions",
        "--disable-sync",
        "--disable-features=msImplicitSignin",
    ] + urls

    subprocess.Popen(cmd)
    return True


BROWSER_WAIT_SECONDS = 30        # a freshly started browser may take this long to accept a connection
CARD_WAIT_SECONDS = 20           # longest wait for the result cards of a tab we just opened


def _block_reason(page, portal) -> str | None:
    """Why the page looks like a login or security check of this portal, else None."""
    try:
        url, title = page.url, page.title()
        snippet = page.evaluate(pbase.JS_TEXT_SNIPPET)
    except Exception:
        return None                                  # mid-navigation: the scraper's guard checks again
    if portal.name == "linkedin":
        return li.detect_linkedin_block(url, title, snippet) or ("not logged in" if li.is_signed_out(page) else None)
    if portal.is_sign_in_wall(url):                  # "sign in to see more pages" is not a block
        return None
    return portal.block_signals.detect(url, title, snippet)


def _has_cards(page, portal) -> bool:
    try:
        if portal.name == "linkedin":
            return any(page.locator(sel).count() for sel in li.CARD_SELECTORS)
        return bool(portal.list_cards(page))
    except Exception:
        return False


def _wait_for_results(page, portal, response, blocked: set[str]) -> None:
    """Wait until a newly opened search shows result cards, a block page, or the time is up."""
    status = response.status if response is not None else None
    if portal.name == "linkedin":
        refused = li.is_blocking_status(status)
    else:
        refused = status in portal.block_signals.statuses
    deadline = time.time() + CARD_WAIT_SECONDS
    while not refused:
        if _block_reason(page, portal):
            break
        if _has_cards(page, portal) or stopflag.stop_requested():
            return
        if time.time() >= deadline:
            print(f"  No result cards showed up yet on {portal.label}.")
            return
        time.sleep(0.5)
    blocked.add(portal.name)


_PAGE_PARAMS = (("start", 0), ("page", 1), ("cp", 1))     # parameter, its value on the first page


def _result_page(url: str) -> tuple:
    return tuple(pbase.get_int_param(url, name, first) for name, first in _PAGE_PARAMS)


def _on_later_page(url: str) -> bool:
    """A results tab on page 2 or later (start, page or cp in the URL)."""
    return any(n > first for n, (_, first) in zip(_result_page(url), _PAGE_PARAMS))


def _restore_page(page, search_url: str, pause: float, moved: bool = False) -> None:
    """Put a tab the scraper paged through back where it found it."""
    if moved or _result_page(page.url) != _result_page(search_url):
        time.sleep(pause)
        try:
            page.goto(search_url, wait_until="domcontentloaded", timeout=15_000)
        except Exception:
            pass


def open_missing_searches(blocked: set[str]) -> bool:
    """Start the browser if needed and load every active search once: in its open tab, which still shows
    the results of an earlier run, or in a new one. A matching tab on a later result page was moved by
    the user (or an interrupted run): it is never navigated, the search gets a new tab, which
    scrape_open_tabs prefers.

    Sites that show a login or security check are added to `blocked` (portal names) and no further
    page of them is opened. False when the browser cannot be used."""
    searches = get_active_searches()
    OPENED.clear()
    if not searches:
        print("No searches are set up yet, so there is nothing new to list.")
        return True
    if not start_browser():
        return False

    with browser_session() as browser:
        if not browser.contexts:
            print("No browser context found.")
            return False
        fresh = []                                   # tabs loaded in this run
        in_use = {portal.name for s in searches if (portal := portals.for_url(s["search_url"]))}
        for page in _pages(browser):
            portal = portals.for_url(page.url)
            if not portal or portal.name not in in_use:
                continue
            if portal is li.PORTAL and portal.name not in blocked and li.is_signed_out(page):
                if not _match_search(page.url, searches, strict=True):
                    continue                         # left over from an old search
                # The user may have logged in since: only a fresh load shows it.
                try:
                    page.reload(wait_until="domcontentloaded", timeout=25_000)
                except Exception:
                    pass
                fresh.append(page)
                time.sleep(portal.pause())
            if _block_reason(page, portal):
                blocked.add(portal.name)

        loaded = False
        slow: set[str] = set()                       # sites that timed out in this run
        for s in searches:
            if stopflag.stop_requested():
                break
            url = s["search_url"]
            portal = portals.for_url(url)
            site = portal.name if portal else urlparse(url).netloc
            if site in blocked or site in slow:
                continue
            tabs = [p for p in _pages(browser)
                    if (p.url.split("#")[0] == url.split("#")[0] or _match_search(p.url, [s], strict=True))
                    and (_on_later_page(url) or not _on_later_page(p.url))]
            if tabs and (portal is None or any(p in fresh for p in tabs)):
                continue
            if loaded:
                time.sleep(portal.pause() if portal else pbase.pause())
                if stopflag.stop_requested():
                    break
            loaded = True
            print(f"Opening search: {s['label']}", flush=True)
            page = tabs[0] if tabs else None
            try:
                page = page or _new_tab(browser)
                fresh.append(page)
                response = page.goto(url, wait_until="domcontentloaded", timeout=25_000)
            except Exception as e:
                print(f"  Could not open it: {str(e).splitlines()[0]}")
                if page and portal and _block_reason(page, portal):
                    blocked.add(site)
                elif isinstance(e, PlaywrightTimeout):
                    slow.add(site)
                continue
            mark_searches_opened([s["id"]])
            if portal:
                _wait_for_results(page, portal, response, blocked)
                OPENED[page.url] = s["id"]
    return True


def open_browser():
    """Launch Edge with remote debugging and open new (never-opened) search tabs."""
    if own_browser.own_window():
        print("JobPilot uses the browser you have open. Open any page there yourself.")
        return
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
            with browser_session() as browser:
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

    if not _launch_browser(urls_to_open):
        return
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

def scrape_open_tabs(opts: "ScrapeOptions | None" = None) -> tuple[int, int]:
    """Connect to running Edge and scrape all open job search tabs.

    On LinkedIn: list pass, free pre-rank, then the descriptions of the best opts.top_n jobs."""
    opts = opts or ScrapeOptions()
    if opts.only_searches and not get_active_searches():
        return 0, 0
    if not _is_edge_running():
        print("Edge is not running with remote debugging.")
        print("Click 'Open Browser' first, then set up your searches.")
        return 0, 0

    total_added = total_skipped = 0
    active_searches = get_active_searches()

    with browser_session() as browser:
        contexts = browser.contexts

        if not contexts:
            print("No browser context found.")
            return 0, 0

        # Read every tab's URL once and pick tabs by URL; tab order does not matter
        tabs = [(p, p.url) for p in _pages(browser)]
        print(f"Found {len(tabs)} open tab(s).")
        # The jobs the user saved come first; of two tabs of a search, the first page wins
        tabs.sort(key=lambda t: (not li.is_saved_list_url(t[1]), _on_later_page(t[1])))

        seen_searches: set[str] = set()
        blocked = opts.blocked

        for page, url in tabs:
            print(f"\nTab: {url[:80]}")

            # Find the matching search config for this tab
            search = _match_search(url, active_searches, strict=opts.only_searches)
            if opts.only_searches and not search:
                search = next((s for s in active_searches if s["id"] == OPENED.get(url)), None)
                if not search:
                    print("  Not one of your searches, so it is left alone.")
                    continue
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
                if "linkedin" in blocked:
                    print("  Skipping: LinkedIn asked for a login or security check earlier in this run.")
                    continue
                try:
                    a, s = _scrape_linkedin_tab(page, role_profile=role_profile, language=language,
                                                search_id=search_id, opts=opts)
                except li.LinkedInBlocked as e:
                    blocked.add("linkedin")
                    print(f"  Stopped: {e}")
                    print(li.BLOCK_MESSAGE)
                    continue
                except ScrapeStopped as e:
                    print(f"  {e}")
                    break
                total_added += a
                total_skipped += s

            elif portal := portals.search_portal_for(url):
                key = f"{portal.name}:{portal.search_key(url)}"
                if key in seen_searches:
                    print("  Same search as another open tab — skipping the duplicate.")
                    continue
                seen_searches.add(key)
                if portal.name in blocked:
                    print(f"  Skipping: {portal.label} showed a security check earlier in this run.")
                    continue
                try:
                    if portal is ss.PORTAL:
                        a, s = _scrape_stepstone_tab(page, role_profile=role_profile, language=language,
                                                     search_id=search_id, opts=opts)
                    else:
                        a, s = _scrape_portal_tab(portal, page, role_profile=role_profile, language=language,
                                                  search_id=search_id, opts=opts)
                except pbase.PortalBlocked as e:
                    blocked.add(portal.name)
                    print(f"  Stopped: {e}")
                    print(portal.block_message)
                    continue
                except ScrapeStopped as e:
                    print(f"  {e}")
                    break
                total_added += a
                total_skipped += s

            else:
                print("  Not a job search tab — skipping.")

    return total_added, total_skipped


# ---------------------------------------------------------------------------
# LinkedIn tab scraper
# ---------------------------------------------------------------------------
# Selectors and JS readers live in linkedin.py (new AI search layout first, old layout as fallback).

def _settle(page, pause: float = 2.0, idle: bool = True) -> None:
    """Wait for the page to finish loading (LinkedIn redirects and renders late).

    idle=False skips the network-idle wait: LinkedIn never goes idle, so it only costs 10 s. Use it
    where the caller waits for the content itself (result cards, job description)."""
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15_000)
    except Exception:
        pass
    if idle:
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
    except (li.LinkedInBlocked, pbase.PortalBlocked):
        raise
    except Exception as e:
        msg = str(e).lower()
        if "context was destroyed" in msg or "navigat" in msg:
            _settle(page)
            return fn()
        raise


def _goto_checked(page, guard, url: str, idle: bool = True) -> None:
    """Navigate the tab, then look for 429/999 and login/checkpoint pages."""
    resp = _retry_once(page, lambda: page.goto(url, wait_until="domcontentloaded", timeout=25_000))
    if resp is not None and li.is_blocking_status(resp.status):
        raise li.LinkedInBlocked(f"HTTP {resp.status} from linkedin.com")
    _settle(page, 1.5, idle=idle)
    guard.check()


def _read_view_page_waiting(page) -> dict:
    """read_view_page, retried for up to 8 s until the title and description have rendered."""
    data = li.read_view_page(page)
    for _ in range(16):
        if data["title"] and data["description"]:
            break
        time.sleep(0.5)
        data = li.read_view_page(page)
    return data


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


class ScrapeStopped(Exception):
    """The Stop button was pressed (see stopflag). Work done so far is kept."""


def _check_stop() -> None:
    if stopflag.stop_requested():
        raise ScrapeStopped("Stopped: you pressed Stop. Jobs read so far are kept.")


@dataclass
class ScrapeOptions:
    """What a LinkedIn run does after the list pass."""
    top_n: int = 15              # read the description of the best N new jobs; 0 = list pass only
    ai_prerank: bool = False     # rate the titles with ONE AI call instead of the keyword match
    blocked: set = field(default_factory=set)   # portal names that showed a check; the run adds to it
    only_searches: bool = False  # read only the tabs of active searches, not every open results page


OPENED: dict[str, int] = {}  # tab address after loading -> search id, for sites that rewrite the address
STATS = {"listed": 0, "read": 0, "attempts": 0}   # this run (one process): jobs listed, read, reads tried
# attempts is the per-RUN budget of detail reads, shared by all tabs (see _reads_left)


def _reads_left(opts) -> int:
    """Detail reads still allowed in this run: at most opts.top_n and never more than MAX_NEW_JOBS,
    counted over all tabs together."""
    return max(0, min(opts.top_n, li.MAX_NEW_JOBS) - STATS["attempts"])


def _read_result_cards(page) -> list[dict]:
    """Parsed cards of the loaded result page. All 25 normally render at once, so wait for them to
    fill in and wheel-scroll only when fewer than a full page show up."""
    page.mouse.move(*_list_center(page))
    cards: list[dict] = []
    stable = 0
    for _ in range(30):                                  # up to about 15 s
        current = li.read_cards(page)
        filled = bool(current) and all(c["title"] for c in current)
        stable = stable + 1 if filled and len(current) == len(cards) else 0
        cards = current
        if filled and (len(cards) >= li.PAGE_SIZE or stable >= 3):
            break
        time.sleep(0.5)
    if 0 < len(cards) < li.PAGE_SIZE:                    # a short page: it may be a lazy list
        for _ in range(3):
            known = {c["job_id"] for c in cards}
            for _ in range(3):
                page.mouse.wheel(0, 500)
                time.sleep(0.3)
            time.sleep(1.0)
            cards += [c for c in li.read_cards(page) if c["job_id"] not in known]
            if len(cards) == len(known):
                break
    return cards


def _list_pass(page, guard, search_url, role_profile, language, search_id, opts):
    """Read the cards of up to MAX_RESULT_PAGES result pages (no clicks) and store each new one
    as a 'listed' job, then pre-rank the new ones. Returns (new cards, number already known,
    page start by job id, rank by job id, cards seen)."""
    new_cards: list[dict] = []
    page_start: dict[str, int] = {}
    seen: set[str] = set()
    known = 0
    base_start = li.get_start(search_url)
    ranks: dict[str, float] = {}
    finished = False
    try:
        for n in range(li.MAX_RESULT_PAGES):
            _check_stop()
            print(f"Listing page {n + 1}/{li.MAX_RESULT_PAGES}", flush=True)
            start = base_start + n * li.PAGE_SIZE
            if n:
                time.sleep(li.pause())
                _check_stop()                                 # Stop pressed during the pause
                _goto_checked(page, guard, li.with_start(search_url, start), idle=False)
            cards = _retry_once(page, lambda: _read_result_cards(page))
            guard.check()
            fresh = 0
            for c in cards:
                if c["job_id"] in seen:
                    continue
                seen.add(c["job_id"])
                if db.insert_listed_job(c["title"], c["company"], c["location"], li.view_url(c["job_id"]),
                                        role_profile=role_profile, language=language, search_id=search_id,
                                        posted_days=c["posted_days"], card_flags=c["flags"]):
                    new_cards.append(c)
                    page_start[c["job_id"]] = start
                    fresh += 1
                else:
                    known += 1
            print(f"  Page {n + 1}: {len(cards)} cards, {fresh} new", flush=True)
            if not cards:
                break
        finished = True
    finally:
        # Stop, block or error: the rows already stored are still counted and ranked (keywords only,
        # an interrupted run does not spend an AI call).
        STATS["listed"] += len(new_cards)
        if new_cards:
            profiles = db.get_role_profiles()
            ai = prerank.ai_title_scores(new_cards, profiles) if opts.ai_prerank and finished else None
            ranks = prerank.rank_cards(new_cards, profiles, ai)
            for job_id, rank in ranks.items():
                db.set_prerank(li.view_url(job_id), rank)
    return new_cards, known, page_start, ranks, len(seen)


def _read_details(page, guard, search_url, jobs, page_start=None) -> int:
    """Fill in the description of listed jobs, best first. jobs: [(job_id, source_url)] in rank order.

    Cards are clicked in place on their result page (page_start: which page each is on; without it
    every result page is tried); jobs that cannot be clicked get their /jobs/view/<id>/ page opened.
    Pauses 2-5 s between jobs, stops after 3 failures in a row. Returns how many were read."""
    total, attempted, read, failures = len(jobs), 0, 0, 0
    pending = list(jobs)
    tried: set[str] = set()
    fallback: list[tuple[str, str]] = []
    left_search = False
    starts = sorted({page_start[j] for j, _ in jobs if j in (page_start or {})}) if page_start else \
        [li.get_start(search_url) + n * li.PAGE_SIZE for n in range(li.MAX_RESULT_PAGES)]
    here = li.get_start(page.url)
    starts.sort(key=lambda x: (x != here, x))             # the page that is open first: no extra load
    if li.is_saved_list_url(search_url):                  # its rows open the job page: nothing to click in place
        starts = []

    for start in starts:
        if not pending:
            break
        if start != li.get_start(page.url):
            _check_stop()
            time.sleep(li.pause())
            _check_stop()
            _goto_checked(page, guard, li.with_start(search_url, start), idle=False)
            left_search = True
        _retry_once(page, lambda: _read_result_cards(page))
        on_page = set(_retry_once(page, lambda: page.evaluate(li.JS_CARD_IDS, li.CARD_ID_PREFIX)))
        todo = [(j, u) for j, u in pending if j in on_page]
        pending = [(j, u) for j, u in pending if j not in on_page]
        for k, (jid, url) in enumerate(todo):
            _check_stop()
            if STATS["attempts"] >= li.MAX_NEW_JOBS:
                print(f"  Reached the limit of {li.MAX_NEW_JOBS} detail reads per run.")
                return read
            attempted += 1
            STATS["attempts"] += 1
            tried.add(jid)
            print(f"Reading {attempted}/{total}", flush=True)
            data = None
            try:
                data = _read_card(page, jid)
            except li.LinkedInBlocked:
                raise
            except Exception as e:
                print(f"  Warning: card {jid} - {str(e).splitlines()[0]}")
            if data and db.complete_listed_job(url, data["description"]):
                read += 1
                STATS["read"] += 1
                failures = 0
                print(f"  + {data['title']} @ {data['company']}", flush=True)
            else:
                fallback.append((jid, url))
            guard.check(deep=(k % 5 == 4))
            time.sleep(li.pause())

    fallback += pending                                   # not found on any result page
    for jid, url in fallback:
        if failures >= li.MAX_FAILURES_IN_ROW:
            break
        _check_stop()
        if jid not in tried:                              # never clicked: this is its first attempt
            if STATS["attempts"] >= li.MAX_NEW_JOBS:
                break
            attempted += 1
            STATS["attempts"] += 1
            print(f"Reading {attempted}/{total}", flush=True)
        left_search = True
        data = None
        try:
            _goto_checked(page, guard, li.view_url(jid), idle=False)
            data = _read_view_page_waiting(page)
        except li.LinkedInBlocked:
            raise
        except Exception as e:
            print(f"  Warning: {jid} - {str(e).splitlines()[0]}")
        if data and data["title"] and data["description"] and db.complete_listed_job(url, data["description"]):
            read += 1
            STATS["read"] += 1
            failures = 0
            print(f"  + {data['title']} @ {data['company']}", flush=True)
        else:
            failures += 1
            db.add_read_failure(url)
        time.sleep(li.pause())
    if failures >= li.MAX_FAILURES_IN_ROW:
        print(f"  Stopping this tab: {li.MAX_FAILURES_IN_ROW} jobs in a row could not be read.")

    if left_search:
        try:
            page.goto(search_url, wait_until="domcontentloaded", timeout=15_000)
        except Exception:
            pass
    return read


def _saved_list_pass(page, guard) -> list[dict]:
    """The jobs on every page of the saved list. Only its "Next" button is clicked."""
    jobs: dict[str, dict] = {}
    for n in range(li.MAX_SAVED_PAGES):
        _check_stop()
        print(f"Listing page {n + 1}/{n + 1}", flush=True)
        fresh: list[dict] = []
        deadline = time.time() + CARD_WAIT_SECONDS
        while not fresh and time.time() < deadline:       # the rows are drawn late, also after "Next"
            time.sleep(0.5)
            fresh = [c for c in _retry_once(page, lambda: li.read_saved_jobs(page)) if c["job_id"] not in jobs]
        if fresh:                                         # the page may still be filling up
            time.sleep(1.0)
            fresh = [c for c in li.read_saved_jobs(page) if c["job_id"] not in jobs]
        guard.check()
        jobs.update((c["job_id"], c) for c in fresh)
        print(f"  Page {n + 1}: {len(fresh)} saved jobs", flush=True)
        button = page.locator(li.SAVED_NEXT_SELECTOR).first
        if not fresh or not button.count() or not button.is_visible() or not button.is_enabled():
            break
        time.sleep(li.pause())
        _check_stop()
        button.click(timeout=5_000)
    return list(jobs.values())


def _scrape_saved_list(page, guard, search_url, role_profile, language, search_id=None,
                       opts=None) -> tuple[int, int, int]:
    """The user's saved jobs: list all pages, then read as many as a run may read, not only opts.top_n,
    because the user chose these jobs already. Jobs an earlier run listed but did not read are included.
    Returns (read, already known, jobs seen)."""
    opts = opts or ScrapeOptions()
    print("  Your saved jobs")
    jobs = _saved_list_pass(page, guard)
    new = [c for c in jobs if db.insert_listed_job(c["title"], c["company"], c["location"], li.view_url(c["job_id"]),
                                                   role_profile=role_profile, language=language, search_id=search_id,
                                                   posted_days=c["posted_days"], card_flags=c["flags"])]
    STATS["listed"] += len(new)
    for job_id, rank in prerank.rank_cards(new, db.get_role_profiles()).items():
        db.set_prerank(li.view_url(job_id), rank)
    urls = {li.view_url(c["job_id"]) for c in jobs}
    budget = li.MAX_NEW_JOBS - STATS["attempts"] if opts.top_n else 0
    unread = [j for j in db.get_unread_listed() if j["source_url"] in urls][:max(0, budget)]
    added = 0
    if unread:
        print(f"  Reading {len(unread)} of {len(jobs)} saved jobs.", flush=True)
        added = _read_details(page, guard, search_url,
                              [(li.job_id_from_url(j["source_url"]), j["source_url"]) for j in unread])
    return added, len(jobs) - len(new), len(jobs)


def _scrape_new_layout(page, guard, search_url, role_profile, language, search_id=None,
                       opts=None) -> tuple[int, int, int]:
    """Strategy C: AI search layout. List pass: read the cards of up to 3 result pages without
    clicking (title, company, location, age, flags; job id from the card's componentkey) and store
    them as 'listed'. Pre-rank them for free, then click the best `opts.top_n` cards in place and
    read their descriptions (fallback: /jobs/view/<id>/); those jobs become 'new'.
    Returns (read, already known, cards seen)."""
    opts = opts or ScrapeOptions()
    print("  Strategy C: new search layout (list pass, pre-rank, details for the top jobs)")
    new_cards, known, page_start, ranks, seen = _list_pass(page, guard, search_url, role_profile,
                                                           language, search_id, opts)
    added = 0
    budget = _reads_left(opts)
    if new_cards and budget:
        best = sorted(new_cards, key=lambda c: -ranks[c["job_id"]])[:budget]
        print(f"  Reading the descriptions of the top {len(best)} of {len(new_cards)} new jobs.", flush=True)
        added = _read_details(page, guard, search_url, [(c["job_id"], li.view_url(c["job_id"])) for c in best],
                              page_start)
    return added, known, seen


def _scrape_legacy_cards(page, cards, role_profile, language, search_id=None,
                         opts=None) -> tuple[int, int, int]:
    """Strategy A: old layout, cards in DOM. Click each to load the detail panel, read the JD in place."""
    added = skipped = 0
    opts = opts or ScrapeOptions()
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
        if not _reads_left(opts):                             # the limit is per run, not per tab
            print("  Reached the limit of detail reads for this run.")
            break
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
            STATS["attempts"] += 1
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
            STATS["read"] += 1
            print(f"  + {title} @ {company}")

        except Exception as e:
            print(f"  Warning: skipped card — {e}")
    return added, skipped, len(cards)


def _scrape_by_ids(page, guard, search_url, role_profile, language, search_id=None,
                   opts=None) -> tuple[int, int, int]:
    """Strategy B (fallback): scroll to collect job IDs, then visit each /jobs/view/<id>/."""
    print("  Strategy B: collecting job IDs via scroll...")
    added = skipped = 0
    opts = opts or ScrapeOptions()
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
        if not _reads_left(opts) or failures >= li.MAX_FAILURES_IN_ROW:
            break
        job_url = li.view_url(jid)
        try:
            if _already_exists(job_url):
                skipped += 1
                continue
            STATS["attempts"] += 1
            _goto_checked(page, guard, job_url)
            data = li.read_view_page(page)
            if not data["title"]:
                failures += 1
                continue
            insert_job(data["title"], data["company"], data["location"], data["description"],
                       job_url, role_profile=role_profile, language=language, search_id=search_id)
            added += 1
            STATS["read"] += 1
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


def _scrape_linkedin_tab(page, role_profile=None, language=None, search_id=None, opts=None) -> tuple[int, int]:
    """
    Scrape a LinkedIn job search tab.
    Strategy C (new AI search layout): list pass over the cards (no clicks), free pre-rank, then
    click the best opts.top_n cards in place to read their descriptions.
    Strategy A (old layout, fast): cards in DOM — click each to load detail panel, read JD in-place.
    Strategy B (fallback): scroll panel to collect job IDs, visit each page individually.
    Raises li.LinkedInBlocked when LinkedIn shows a login, security check or rate limit.
    """
    print("[LinkedIn] Scraping...")
    added = skipped = found = 0
    guard = li.BlockGuard(page)

    try:
        # LinkedIn may still be redirecting /jobs/search/ -> /jobs/search-results/
        _settle(page, idle=False)
        guard.check()
        search_url = page.url

        saved = li.is_saved_list_url(search_url)
        new_cards = 0 if saved else _retry_once(page, lambda: page.locator(li.NEW_CARD_SELECTOR).count())
        is_new = (new_cards > 0 or li.is_new_layout_url(search_url)
                  or _retry_once(page, lambda: page.locator(li.LIST_SELECTOR).count()) > 0)

        if saved:
            added, skipped, found = _scrape_saved_list(page, guard, search_url, role_profile, language,
                                                       search_id, opts)
        elif is_new:
            added, skipped, found = _scrape_new_layout(page, guard, search_url, role_profile, language,
                                                       search_id, opts)
            _restore_page(page, search_url, li.pause())
        else:
            cards = []
            for sel in li.LEGACY_CARD_SELECTORS:
                cards = _retry_once(page, lambda: page.query_selector_all(sel))
                if cards:
                    print(f"  Strategy A: {len(cards)} cards via '{sel}'")
                    break
            if cards:
                added, skipped, found = _scrape_legacy_cards(page, cards, role_profile, language, search_id, opts)
            else:
                added, skipped, found = _scrape_by_ids(page, guard, search_url, role_profile, language, search_id, opts)

    except (li.LinkedInBlocked, ScrapeStopped):
        print(f"  {added} added, {skipped} skipped")
        raise
    except Exception as e:
        print(f"  Error: {e}")
    finally:
        guard.close()

    print(f"  {added} added, {skipped} skipped")
    if added == 0 and not (opts and opts.top_n == 0):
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

def _scrape_stepstone_tab(page, role_profile=None, language=None, search_id=None, opts=None) -> tuple[int, int]:
    """StepStone: the two passes of the other portals, on the open results page only."""
    return _scrape_portal_tab(ss.PORTAL, page, role_profile=role_profile, language=language,
                              search_id=search_id, opts=opts)


# ---------------------------------------------------------------------------
# Other portals (Indeed, Kariyer.net, InfoJobs): the same two passes through the portal interface
# ---------------------------------------------------------------------------

def _portal_goto(page, guard, portal, url: str, idle: bool = False) -> None:
    """Navigate the tab, then look for 403/429 and captcha / access-denied pages."""
    resp = _retry_once(page, lambda: page.goto(url, wait_until="domcontentloaded", timeout=25_000))
    if resp is not None and resp.status in portal.block_signals.statuses:
        raise pbase.PortalBlocked(f"HTTP {resp.status} from {urlparse(url).netloc}", portal.name)
    _settle(page, 1.5, idle=idle)
    guard.check()


def _portal_read_cards(portal, page) -> list[dict]:
    """Cards of the loaded result page. They render late, so wait (up to about 12 s) until some are
    there and their number stops growing."""
    cards: list[dict] = []
    stable = 0
    for _ in range(24):
        current = portal.list_cards(page)
        filled = bool(current) and all(c["title"] for c in current)
        stable = stable + 1 if filled and len(current) == len(cards) else 0
        cards = current
        if filled and stable >= 2:
            break
        time.sleep(0.5)
    return [c for c in cards if c["title"]]


def _portal_list_pass(portal, page, guard, search_url, role_profile, language, search_id, opts):
    """Read the cards of up to MAX_RESULT_PAGES result pages (no clicks), store each new one as a
    'listed' job and pre-rank the new ones. Returns (new cards, number already known, result page
    index by job id, rank by job id, cards seen, index of the page the tab ended on or None when it
    is not on a result page)."""
    new_cards: list[dict] = []
    page_of: dict[str, int] = {}
    last_n = 0
    seen: set[str] = set()
    known = 0
    ranks: dict[str, float] = {}
    finished = False
    try:
        for n in range(portal.result_pages):
            _check_stop()
            print(f"Listing page {n + 1}/{portal.result_pages}", flush=True)
            if n:
                time.sleep(portal.pause())
                _check_stop()                                 # Stop pressed during the pause
                try:
                    _portal_goto(page, guard, portal, portal.next_page_url(search_url, n))
                except pbase.PortalBlocked as exc:
                    # Only the plain sign-in wall is soft: never a 403/429 or a captcha / bot check.
                    if guard.hit or not portal.is_sign_in_wall(page.url) or "login" not in str(exc):
                        raise
                    # A soft wall, not a bot check: the site wants an account for more than one page.
                    # Keep what was listed and read it; the user can sign in in their own browser.
                    print(f"  {portal.label} asks you to sign in to see more than one page of results. "
                          "Sign in in your browser to list more. Continuing with the jobs listed so far.", flush=True)
                    last_n = None                             # the tab is on the sign-in page now
                    break
            last_n = n
            cards = _retry_once(page, lambda: _portal_read_cards(portal, page))
            if cards and portal.draws_on_scroll:
                _scroll_to_end(page)
                cards = _retry_once(page, lambda: _portal_read_cards(portal, page))
            guard.check()
            fresh = 0
            for c in cards:
                if c["job_id"] in seen:
                    continue
                seen.add(c["job_id"])
                if db.insert_listed_job(c["title"], c["company"], c["location"], c["view_url"],
                                        role_profile=role_profile, language=language, search_id=search_id,
                                        posted_days=c["posted_days"], card_flags=c["flags"]):
                    new_cards.append(c)
                    page_of[c["job_id"]] = n
                    fresh += 1
                else:
                    known += 1
            print(f"  Page {n + 1}: {len(cards)} cards, {fresh} new", flush=True)
            if not cards:
                break
        finished = True
    finally:
        # Stop, block or error: the rows already stored are still counted and ranked.
        STATS["listed"] += len(new_cards)
        if new_cards:
            profiles = db.get_role_profiles()
            ai = prerank.ai_title_scores(new_cards, profiles) if opts.ai_prerank and finished else None
            ranks = prerank.rank_cards(new_cards, profiles, ai)
            by_id = {c["job_id"]: c["view_url"] for c in new_cards}
            for job_id, rank in ranks.items():
                db.set_prerank(by_id[job_id], rank)
    return new_cards, known, page_of, ranks, len(seen), last_n


PANE_WAIT_SECONDS = 8            # how long a clicked card may take to show its job in the side pane


def _portal_click_card(portal, page, job_id: str) -> dict | None:
    """Click the card of job_id (side pane portals) and read the pane; None if it does not show the job."""
    card = page.locator(portal.card_selector(job_id)).first
    card.scroll_into_view_if_needed(timeout=5_000)
    card.click(timeout=5_000)
    deadline = time.time() + PANE_WAIT_SECONDS
    while time.time() < deadline:
        time.sleep(0.6)
        if not portal.is_search_page(page.url):               # the click left the results: give up on it
            return None
        data = portal.read_detail(page)
        if data and data["job_id"] == job_id and data["description"]:
            return data
    return None


def _portal_read_page(portal, page) -> dict | None:
    """read_detail, retried for up to 8 s until the description has rendered."""
    data = portal.read_detail(page)
    for _ in range(16):
        if data and data["description"]:
            break
        time.sleep(0.5)
        data = portal.read_detail(page)
    return data


def _portal_read_details(portal, page, guard, search_url, jobs, page_of=None, here=None) -> int:
    """Fill in the description of listed jobs, best first. jobs: [(job_id, source_url)] in rank order.

    Side pane portals: a card is clicked in place on its result page (page_of: which page each is on,
    from the list pass); jobs that cannot be clicked, and portals without a side pane, get their own
    page opened. here: index of the result page the tab shows now. Pauses 2-5 s between jobs, stops
    after 3 failures in a row. Returns how many were read."""
    total, attempted, read, failures = len(jobs), 0, 0, 0
    tried: set[str] = set()
    fallback: list[tuple[str, str]] = []
    left_search = False
    pending = list(jobs)
    if portal.side_pane and page_of:
        by_page = sorted({page_of[j] for j, _ in jobs if j in page_of})
        for n in sorted(by_page, key=lambda n: (n != here, n)):   # the page that is open first: no extra load
            if failures >= pbase.MAX_FAILURES_IN_ROW:
                break
            todo = [(j, u) for j, u in pending if page_of.get(j) == n]
            if not todo:
                continue
            pending = [(j, u) for j, u in pending if page_of.get(j) != n]
            if here != n:
                _check_stop()
                time.sleep(portal.pause())
                _check_stop()
                _portal_goto(page, guard, portal, portal.next_page_url(search_url, n))
                left_search = True
            here = n
            _retry_once(page, lambda: _portal_read_cards(portal, page))
            for k, (jid, url) in enumerate(todo):
                _check_stop()
                if STATS["attempts"] >= li.MAX_NEW_JOBS:
                    print(f"  Reached the limit of {li.MAX_NEW_JOBS} detail reads per run.")
                    return read
                attempted += 1
                STATS["attempts"] += 1
                tried.add(jid)
                print(f"Reading {attempted}/{total}", flush=True)
                data = None
                try:
                    data = _portal_click_card(portal, page, jid)
                except pbase.PortalBlocked:
                    raise
                except Exception as e:
                    print(f"  Warning: card {jid} - {str(e).splitlines()[0]}")
                if data and db.complete_listed_job(url, data["description"]):
                    read += 1
                    STATS["read"] += 1
                    failures = 0
                    print(f"  + {data['title'] or jid} @ {data['company']}", flush=True)
                else:
                    failures += 1
                    fallback.append((jid, url))
                guard.check()                                 # after every card: URL, title and top text (DOM only)
                time.sleep(portal.pause())
                if failures >= pbase.MAX_FAILURES_IN_ROW:
                    break
                if not portal.is_search_page(page.url):       # a click left the results page
                    here = None
                    left_search = True
                    fallback += todo[k + 1:]                  # the rest is read through its own pages
                    break

    if failures >= pbase.MAX_FAILURES_IN_ROW:                 # the pane does not work: stop this tab
        for jid, url in fallback:                             # clicked, and not tried any other way
            db.add_read_failure(url)
        fallback, pending = [], []
    fallback += pending                                       # never clicked, or could not be
    for jid, url in fallback:
        if failures >= pbase.MAX_FAILURES_IN_ROW:
            break
        _check_stop()
        if jid not in tried:                                  # never clicked: this is its first attempt
            if STATS["attempts"] >= li.MAX_NEW_JOBS:
                break
            attempted += 1
            STATS["attempts"] += 1
            print(f"Reading {attempted}/{total}", flush=True)
        left_search = True
        data = None
        try:
            _portal_goto(page, guard, portal, url)
            data = _portal_read_page(portal, page)
        except pbase.PortalBlocked:
            raise
        except Exception as e:
            print(f"  Warning: {jid} - {str(e).splitlines()[0]}")
        if data and data["description"] and db.complete_listed_job(url, data["description"]):
            read += 1
            STATS["read"] += 1
            failures = 0
            print(f"  + {data['title'] or jid} @ {data['company']}", flush=True)
        else:
            failures += 1
            db.add_read_failure(url)
        time.sleep(portal.pause())
    if failures >= pbase.MAX_FAILURES_IN_ROW:
        print(f"  Stopping this tab: {pbase.MAX_FAILURES_IN_ROW} jobs in a row could not be read.")

    if left_search:
        try:
            page.goto(search_url, wait_until="domcontentloaded", timeout=15_000)
        except Exception:
            pass
    return read


def _scrape_portal_tab(portal, page, role_profile=None, language=None, search_id=None, opts=None) -> tuple[int, int]:
    """Scrape a results tab of Indeed, Kariyer.net, InfoJobs or StepStone: list pass, free pre-rank, then the
    descriptions of the best opts.top_n jobs. Raises pbase.PortalBlocked on a captcha / access denied."""
    print(f"[{portal.label}] Scraping...")
    opts = opts or ScrapeOptions()
    added = known = seen = 0
    guard = portal.new_guard(page)
    try:
        _settle(page, idle=False)
        guard.check()
        if portal.lazy_list:
            _scroll_and_wait(page, times=3, pause=2)
        search_url = page.url
        new_cards, known, page_of, ranks, seen, last_n = _portal_list_pass(
            portal, page, guard, search_url, role_profile, language, search_id, opts)
        budget = _reads_left(opts)
        if new_cards and budget:
            best = sorted(new_cards, key=lambda c: -ranks[c["job_id"]])[:budget]
            print(f"  Reading the descriptions of the top {len(best)} of {len(new_cards)} new jobs.", flush=True)
            added = _portal_read_details(portal, page, guard, search_url,
                                         [(c["job_id"], c["view_url"]) for c in best], page_of, here=last_n)
        # back to where the user had it; after a sign-in wall the tab is on another address altogether
        _restore_page(page, search_url, portal.pause(), moved=portal.is_sign_in_wall(page.url))
    except (pbase.PortalBlocked, ScrapeStopped):
        print(f"  {added} added, {known} skipped")
        raise
    except Exception as e:
        print(f"  Error: {e}")
    finally:
        guard.close()

    print(f"  {added} added, {known} skipped")
    if added == 0 and not opts.top_n == 0:
        if known > 0 and seen == known:
            print(f"  0 new jobs: all {known} job(s) on this tab are already in the database. "
                  "Next step: change the search or filters, or scrape a different tab.")
        elif seen == 0:
            print(f"  0 new jobs: no job cards were found on this tab. Next step: make sure the tab shows "
                  f"a {portal.label} job search with results, then scrape again. Run Diagnose if it keeps happening.")
        else:
            print(f"  0 new jobs: {seen} job(s) were found but none could be read. {portal.label} may have "
                  "changed its page. Next step: run Diagnose and report the output.")
    return added, known


# ---------------------------------------------------------------------------
# Read more of the listed jobs
# ---------------------------------------------------------------------------

def _listable_portal(url: str):
    """The portal when the URL is a results page whose jobs can be listed and read later, else None."""
    return portals.search_portal_for(url)


def open_search_ids() -> set[int]:
    """Ids of the active searches that are open in the browser right now (for the Scrape page).
    Empty when the browser is not running. Only looks at the tab URLs; nothing is loaded."""
    if own_browser.own_window() or not _is_edge_running():     # its own tabs exist only during a run
        return set()
    active = get_active_searches()
    ids: set[int] = set()
    try:
        with browser_session() as browser:
            for ctx in browser.contexts:
                for page in ctx.pages:
                    if page.is_closed() or not _listable_portal(page.url):
                        continue
                    search = _match_search(page.url, active, strict=True)
                    if search:
                        ids.add(search["id"])
    except Exception:
        return set()
    return ids


def _next_unread(per_search: dict[int, list[dict]], n: int) -> list[dict]:
    """n jobs, taking the best of each search in turn: ranks are only comparable inside a search."""
    queues = [list(rows) for rows in per_search.values()]
    picked: list[dict] = []
    while len(picked) < n and any(queues):
        for q in queues:
            if q and len(picked) < n:
                picked.append(q.pop(0))
    return picked


def read_listed_jobs(n: int, blocked: set | None = None) -> int:
    """Read the descriptions of the next n best unread listed jobs (the "Read details for next N"
    button). Only jobs of an active search that is open in a tab right now are read, each in the tab
    of its own search. Sites in `blocked` (portal names) are left alone; a site that shows a check now
    is added to it. Returns how many were read."""
    blocked = set() if blocked is None else blocked
    n = max(0, min(n, li.MAX_NEW_JOBS))
    if not db.get_unread_listed():
        print("No listed jobs are waiting to be read.")
        return 0
    if not get_active_searches():
        print("No search is switched on, so no listed jobs are read.")
        return 0
    if not _is_edge_running():
        print("Edge is not running with remote debugging.")
        print("Click 'Open Browser' first, then set up your searches.")
        return 0
    active = get_active_searches()
    total = 0
    with browser_session() as browser:
        tabs: dict[int, object] = {}
        for page in sorted(_pages(browser), key=lambda p: _on_later_page(p.url)):
            portal = _listable_portal(page.url)
            if not portal or portal.name in blocked:
                continue
            search = _match_search(page.url, active, strict=True)
            if search and search["id"] not in tabs:
                tabs[search["id"]] = page
        per_search = {sid: db.get_unread_listed([sid]) for sid in tabs}
        wanted = _next_unread({sid: rows for sid, rows in per_search.items() if rows}, n)
        if not wanted:
            print("None of the listed jobs belong to a search that is open in the browser. "
                  "Click 'Open Browser', then try again.")
            return 0
        by_search: dict[int, list[dict]] = {}
        for job in wanted:
            by_search.setdefault(job["search_id"], []).append(job)
        for sid, jobs in by_search.items():
            page = tabs[sid]
            print(f"\nTab: {page.url[:80]}")
            portal = portals.for_url(page.url)
            is_li = portal is None or portal.name == "linkedin"
            if ("linkedin" if is_li else portal.name) in blocked:
                continue
            guard = li.BlockGuard(page) if is_li else portal.new_guard(page)
            try:
                _settle(page, idle=False)
                guard.check()
                if is_li:                             # from page 1: the tab may be on a later one
                    total += _read_details(page, guard, li.with_start(page.url, 0),
                                           [(li.job_id_from_url(j["source_url"]), j["source_url"]) for j in jobs])
                else:
                    total += _portal_read_details(portal, page, guard, page.url,
                                                  [(portal.job_id_from_url(j["source_url"]), j["source_url"])
                                                   for j in jobs])
            except (li.LinkedInBlocked, pbase.PortalBlocked) as e:
                print(f"  Stopped: {e}")
                print(li.BLOCK_MESSAGE if is_li else portal.block_message)
                blocked.add("linkedin" if is_li else portal.name)
                continue
            except ScrapeStopped as e:
                print(f"  {e}")
                break
            finally:
                guard.close()
    return total


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Any job page: read by the AI (portals/generic.py)
# ---------------------------------------------------------------------------

def _print_add_result(counts: dict) -> None:
    """The line the Scrape page reads after an 'add the job' run."""
    print(f"AddResult: added={counts['added']} known={counts['known']} not_a_job={counts['not_a_job']} "
          f"failed={counts['failed']} tabs={counts['tabs']}")


def list_candidate_tabs() -> list[dict]:
    """The open tabs that may be offered for 'Add the job from my open tab(s)': [{url, title, host}].
    Reads titles and URLs only; nothing is sent anywhere. [] when the browser is not running."""
    from .portals import generic
    if not _is_edge_running():
        return []
    try:
        with browser_session() as browser:
            if own_browser.own_window():             # without touching any of the user's pages
                return generic.candidate_tabs(own_browser.tab_infos(browser))
            return generic.candidate_tabs([p for ctx in browser.contexts for p in ctx.pages])
    except own_browser.BrowserError:                 # e.g. the user clicked Cancel: the page says so
        raise
    except Exception:
        return []


def add_selected_tabs(urls: list[str], language: str | None = None) -> dict:
    """AI-read ONLY the open tabs whose URL is in `urls` (the user ticked them, at most 5) and store their
    jobs as 'new'. Without explicit URLs nothing is read."""
    from .portals import generic
    counts = {"added": 0, "known": 0, "not_a_job": 0, "failed": 0, "tabs": 0}
    if not urls:
        print("No tab was selected, so nothing was read. Use the Scrape page to pick tabs, "
              "or pass --tab-url for each tab.")
        return counts
    if not _is_edge_running():
        print("Edge is not running with remote debugging.")
        print("Click 'Open Browser' first, then open the job page in that browser.")
        return counts
    with browser_session() as browser:
        pages = [p for ctx in browser.contexts for p in ctx.pages]
        counts = generic.add_selected_pages(pages, urls, language, check_stop=_check_stop)
    return counts


def _add_portal_job(portal, page, url: str, language: str | None) -> tuple[str, bool]:
    """A link of a portal the scraper knows (LinkedIn, Indeed, ...): read it with that portal's own reader
    and block detection, no AI, and store it under the portal's job URL so it is the same row as the scraped
    one. Counts as one detail read of the run. Returns (status, keep_tab_open)."""
    from .portals import generic
    if portal.is_search_page(url):
        print(f"  That is a search page of {portal.label}. Add it in 2 Searches; Ready to Scrape reads it.")
        return "failed", False
    if portal is ss.PORTAL:
        print(f"  {portal.label} jobs are read from a results page (Ready to Scrape); a single link cannot be read here.")
        return "failed", False
    source = generic.canonical_url(url)
    status = db.job_status_by_url(source)
    if status not in (None, db.LISTED):
        print("  Already in your list.")
        return "known", False
    if STATS["attempts"] >= li.MAX_NEW_JOBS:
        print(f"  Reached the limit of {li.MAX_NEW_JOBS} detail reads per run.")
        return "failed", False
    is_li = portal.name == "linkedin"
    guard = li.BlockGuard(page) if is_li else portal.new_guard(page)
    STATS["attempts"] += 1
    try:
        if is_li:
            _goto_checked(page, guard, source, idle=False)
            data = _read_view_page_waiting(page)
        else:
            _portal_goto(page, guard, portal, source)
            data = _portal_read_page(portal, page)
        guard.check()
    except (li.LinkedInBlocked, pbase.PortalBlocked) as e:
        print(f"  Stopped: {e}")
        print(li.BLOCK_MESSAGE if is_li else portal.block_message)
        return "failed", True
    finally:
        guard.close()
    title = (data or {}).get("title") or ""
    if not data or not data["description"] or not (title or status):
        print(f"  Could not read the job on that page. {portal.label} may have changed its page.")
        return "failed", False
    if status == db.LISTED:
        db.complete_listed_job(source, data["description"])
    else:
        db.insert_job(title, data["company"], data["location"], data["description"], source, language=language)
    STATS["read"] += 1
    print(f"  + {title or source} @ {data['company']}", flush=True)
    return "added", False


def add_url_page(url: str, language: str | None = None) -> dict:
    """Open a URL in the running browser (a new tab) and store the job on it as 'new'. A link of a known
    portal goes through that portal's reader and block checks; any other page is read by the AI.
    The tab is closed when the job was read; on a captcha or login page it stays open for the user."""
    from .portals import generic
    counts = {"added": 0, "known": 0, "not_a_job": 0, "failed": 0, "tabs": 1}
    if not url.lower().startswith(("http://", "https://")):
        print("The link must start with http:// or https://")
        counts["failed"] = 1
        return counts
    if generic.is_private_host(urlparse(url).hostname or ""):
        print("That address looks like a private page (mail, bank, account or intranet) and is not read.")
        counts["failed"] = 1
        return counts
    if not _is_edge_running():
        print("Edge is not running with remote debugging.")
        print("Click 'Open Browser' first, or paste the text of the job instead of the link.")
        counts["failed"] = 1
        return counts
    portal = portals.for_url(url)
    with browser_session() as browser:
        page = own_browser.new_tab(browser) if own_browser.own_window() else _new_tab(browser)
        keep_open = False
        try:
            print(f"Opening {url[:80]}", flush=True)
            if portal is not None:
                status, keep_open = _add_portal_job(portal, page, url, language)
                counts[status] += 1
                return counts
            resp = page.goto(url, wait_until="domcontentloaded", timeout=25_000)
            _settle(page, 2.0)
            try:
                snippet = page.evaluate(pbase.JS_TEXT_SNIPPET)
            except Exception:
                snippet = ""
            reason = pbase.BlockSignals().detect(page.url, page.title(), snippet)
            if reason or (resp is not None and resp.status in (403, 429)):
                keep_open = True
                print(f"  The site is showing a security check or login ({reason or 'HTTP ' + str(resp.status)}). "
                      "Solve it in the open tab yourself, then use 'Add the job from my open tab(s)'.")
                counts["failed"] = 1
            elif generic.is_private_host(urlparse(page.url).hostname or ""):
                print("  The link led to a private page (sign-in, mail or similar); it is not read.")
                counts["failed"] = 1
            else:
                info = generic.read_page(page)
                status, job = generic.add_from_text(url, info["text"], info["title"], language)
                counts[status if status in counts else "failed"] += 1
                print({"added": lambda: f"  + {job['title']} @ {job['company']}",
                       "known": lambda: "  Already in your list.",
                       "not_a_job": lambda: "  Not a single job posting - skipped.",
                       "empty": lambda: "  The page has no text."}[status](), flush=True)
        except Exception as exc:
            keep_open = True
            counts["failed"] += 1
            print(f"  Could not read the page: {str(exc).splitlines()[0][:200]}")
        finally:
            if not keep_open:
                try:
                    page.close()
                except Exception:
                    pass
    return counts


def _diagnose_portal(portal, page, url: str, title: str) -> None:
    """What the scraper sees on a tab of Indeed, Kariyer.net or InfoJobs (writes nothing)."""
    print(f"          -> {portal.label} page detected; results page: {'yes' if portal.is_search_page(url) else 'no'}")
    try:
        snippet = page.evaluate(pbase.JS_TEXT_SNIPPET)
    except Exception:
        snippet = ""
    print(f"          -> Block signal: {portal.block_signals.detect(url, title, snippet) or 'none'}")
    if portal.is_search_page(url):
        try:
            cards = portal.list_cards(page)
        except Exception as e:
            print(f"          -> Reading the cards failed: {str(e).splitlines()[0]}")
            return
        print(f"          -> Cards found: {len(cards)}" + (f" (first: {cards[0]['title'][:50]})" if cards else ""))
        if not cards:
            print("          -> NO JOB CARDS FOUND: scroll the list once by hand, or the page layout changed.")


def diagnose():
    """Print what tabs are open and whether the scraper can see job cards — no data written."""
    print("\n=== Scraper Diagnosis ===\n")
    if not _is_edge_running():
        state, found = own_browser.find()
        print(f"FAIL: the browser cannot be reached (state: {state}).")
        if found:
            print(f"      The switch for JobPilot is on this page of {found.label}: {found.switch_address}")
        return

    print("OK: Edge is running with remote debugging.\n")
    active_searches = get_active_searches()
    print(f"Active searches in DB: {len(active_searches)}")
    for s in active_searches:
        print(f"  [{s['id']}] {s['label']}  ({s['platform']}, profile={s['role_profile']}, lang={s['language']})")
        print(f"       {s['search_url'][:90]}")

    with browser_session() as browser:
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
            elif (portal := portals.for_url(url)):
                _diagnose_portal(portal, page, url, title)
            else:
                print("          -> Not a recognised job search page (will be skipped)")
                from .portals import generic
                if generic.is_candidate_url(url):
                    print("          -> 'Add the job from my open tab(s)' on the Scrape page can read it with the AI")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open",     action="store_true", help="Open the browser (Step 1)")
    parser.add_argument("--diagnose", action="store_true", help="Diagnose open tabs without scraping")
    parser.add_argument("--top", type=int, default=15, metavar="N",
                        help=f"Read the descriptions of the best N new jobs after the list pass "
                             f"(default 15, max {li.MAX_NEW_JOBS})")
    parser.add_argument("--list-only", action="store_true",
                        help="Only list the jobs (title, company, location, age); read no descriptions")
    parser.add_argument("--ai-prerank", action="store_true",
                        help="Rate the listed titles with ONE AI call instead of the keyword match")
    parser.add_argument("--read-listed", type=int, metavar="N",
                        help="Read the descriptions of the next N best listed jobs that are still unread")
    parser.add_argument("--add-open-pages", action="store_true",
                        help="AI-read the open tabs named by --tab-url (never all tabs)")
    parser.add_argument("--tab-url", action="append", default=[], metavar="URL",
                        help="URL of an open tab to read with --add-open-pages (repeat, at most 5)")
    parser.add_argument("--add-url", metavar="URL", help="Open URL in the browser and AI-read the job on it")
    parser.add_argument("--lang", help="CV language code for the jobs added by --add-open-pages / --add-url")
    args = parser.parse_args()

    init_db()

    if args.open:
        open_browser()
        return

    if args.diagnose:
        diagnose()
        return

    if not stopflag.acquire_lock():
        print(f"Another scrape is already running (process {stopflag.lock_holder()}). "
              "Wait for it to finish, or press Stop on the Scrape page.")
        sys.exit(1)
    try:
        if args.add_open_pages or args.add_url:
            counts = add_url_page(args.add_url, args.lang) if args.add_url else add_selected_tabs(args.tab_url, args.lang)
            _print_add_result(counts)
            return
        if args.read_listed is not None:
            read_listed_jobs(args.read_listed)
            list_only = False
        else:
            opts = ScrapeOptions(top_n=0 if args.list_only else max(0, args.top), ai_prerank=args.ai_prerank)
            _, skipped = scrape_open_tabs(opts)
            list_only = opts.top_n == 0
            print(f"\nDone — {STATS['read']} new jobs added, {skipped} duplicates skipped.")
        # One line the Scrape page reads: how many jobs were listed and read in this run.
        print(f"Result: listed={STATS['listed']} read={STATS['read']} unread={len(db.get_unread_listed())}"
              f"{' list_only=1' if list_only else ''}")
    except own_browser.BrowserError as exc:
        print(exc)
        sys.exit(1)
    finally:
        stopflag.clear_stop()
        stopflag.release_lock()


if __name__ == "__main__":
    main()
