"""
portals/base.py - what every job portal reader has in common.

A portal module (indeed, kariyer, infojobs, stepstone, linkedin) exposes one `PORTAL` object, a
subclass of Portal. The scraper only talks to that interface:

    matches(url)            does this URL belong to the portal?
    is_search_page(url)     is it a results page (not a single job)?
    list_cards(page)        the result cards now in the DOM, as dicts (see CARD_KEYS)
    read_detail(page)       title, company, location, description of the job shown on the page
    next_page_url(url, n)   URL of result page n (0 = the page of `url` itself)
    block_signals           what a login / captcha / "access denied" page looks like

Everything except list_cards / read_detail (which call page.evaluate) is pure: strings in, strings out.
"""
import random
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote_plus, unquote_plus, urlencode, urlsplit, urlunsplit

# ---------------------------------------------------------------------------
# Limits and pacing, shared by every portal (the browser is the user's own, so stay slow and small)
# ---------------------------------------------------------------------------

MAX_NEW_JOBS = 40            # detail reads per run, over all tabs
MAX_RESULT_PAGES = 3         # result pages per tab
MAX_FAILURES_IN_ROW = 3
PAUSE_RANGE = (2.0, 5.0)     # seconds between cards and pages

# Keys of a card dict returned by Portal.list_cards. flags: "promoted", "reposted", "viewed" ...
CARD_KEYS = ("job_id", "title", "company", "location", "age_text", "posted_days", "flags", "view_url")

# Short text from the top of the page, for block detection.
JS_TEXT_SNIPPET = "() => (document.body ? document.body.innerText : '').slice(0, 1500)"


def pause() -> float:
    """Random pause length in seconds (tests replace this)."""
    return random.uniform(*PAUSE_RANGE)


class PortalBlocked(Exception):
    """The portal showed a captcha, a login wall or an 'access denied' page, or answered 403/429.
    Stop reading that portal; the user has to solve it in their own browser."""

    def __init__(self, message: str, portal: str = ""):
        super().__init__(message)
        self.portal = portal


# ---------------------------------------------------------------------------
# Block signals
# ---------------------------------------------------------------------------

# Markers that mean "this is a bot check" on any portal. (marker, reason); matched lower-cased.
COMMON_URL_MARKERS = [("captcha", "captcha"), ("/cdn-cgi/", "bot check"), ("/challenge", "security challenge")]
COMMON_TITLE_MARKERS = [
    ("just a moment", "bot check"), ("access denied", "access denied"), ("access to this page has been denied", "access denied"),
    ("captcha", "captcha"), ("security check", "security check"), ("are you a human", "bot check"),
    ("verify you are human", "bot check"), ("attention required", "bot check"),
]
COMMON_TEXT_MARKERS = [
    ("verify you are a human", "bot check"), ("verify you are human", "bot check"),
    ("verifying you are human", "bot check"), ("verify you're a human", "bot check"),
    ("not a robot", "bot check"), ("press and hold", "press-and-hold check"),
    ("unusual traffic", "unusual traffic notice"), ("ray id:", "bot check"),
    ("performing security verification", "bot check"),
]


@dataclass(frozen=True)
class BlockSignals:
    """What a block page looks like. The portal's own markers are checked together with the common
    ones. statuses: HTTP codes of the page itself (not of images or trackers) that mean a block."""
    url: tuple = ()
    title: tuple = ()
    text: tuple = ()
    statuses: tuple = (403, 429)

    def detect(self, url: str, title: str, text_snippet: str = "") -> str | None:
        """Reason string when the page looks like a block page, else None."""
        u, t, s = (url or "").lower(), (title or "").lower(), (text_snippet or "").lower()
        for marker, reason in (*self.url, *COMMON_URL_MARKERS):
            if marker in u:
                return reason
        for marker, reason in (*self.title, *COMMON_TITLE_MARKERS):
            if marker in t:
                return reason
        for marker, reason in (*self.text, *COMMON_TEXT_MARKERS):
            if marker in s:
                return reason
        return None


class BlockGuard:
    """Watches one tab of one portal: remembers 403/429 answers of its pages and looks at the page
    for captcha / login / access-denied signs. Mirrors linkedin.BlockGuard."""

    def __init__(self, page, portal: "Portal"):
        self.page = page
        self.portal = portal
        self.hit: str | None = None
        page.on("response", self._on_response)

    def _on_response(self, resp) -> None:
        try:
            req = resp.request
            if (req.is_navigation_request() and self.portal.matches(resp.url)
                    and resp.status in self.portal.block_signals.statuses):
                self.hit = f"HTTP {resp.status} from {urlsplit(resp.url).netloc}"
        except Exception:
            pass

    def close(self) -> None:
        try:
            self.page.remove_listener("response", self._on_response)
        except Exception:
            pass

    def check(self, deep: bool = True) -> None:
        """Raise PortalBlocked on a block signal. deep=False only looks at response codes."""
        if self.hit:
            raise PortalBlocked(self.hit, self.portal.name)
        if not deep:
            return
        try:
            url = self.page.url
            title = self.page.title()
            snippet = self.page.evaluate(JS_TEXT_SNIPPET)
        except Exception:
            return    # mid-navigation: the next check will see it
        reason = self.portal.block_signals.detect(url, title, snippet)
        if reason:
            raise PortalBlocked(f"{reason} ({urlsplit(url).path[:60]})", self.portal.name)


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------

def query_pairs(url: str) -> list[tuple[str, str]]:
    return parse_qsl(urlsplit(url).query, keep_blank_values=True)


def get_int_param(url: str, name: str, default: int = 0) -> int:
    """Integer value of a query parameter (default when absent or not a number)."""
    for k, v in query_pairs(url):
        if k == name:
            try:
                return max(0, int(v))
            except ValueError:
                return default
    return default


def with_params(url: str, put: dict | None = None, drop: tuple = ()) -> str:
    """The same URL with some query parameters set (value None removes it) and others removed.
    Untouched parameters keep their order and their original encoding ('%20' stays '%20')."""
    put = put or {}
    parts = urlsplit(url)
    kept = [pair for pair in parts.query.split("&")
            if pair and unquote_plus(pair.split("=", 1)[0]) not in put and unquote_plus(pair.split("=", 1)[0]) not in drop]
    kept += [f"{quote_plus(k)}={quote_plus(str(v))}" for k, v in put.items() if v is not None]
    return urlunsplit(parts._replace(query="&".join(kept)))


def search_key_of(url: str, volatile: set[str]) -> str:
    """Identity of a search: host + path + the query without page/selection/tracking parameters."""
    parts = urlsplit(url)
    query = sorted((k, v) for k, v in query_pairs(url) if k.lower() not in volatile)
    return f"{parts.netloc.lower()}{parts.path.lower().rstrip('/')}?{urlencode(query)}"


def clean_text(text: str | None) -> str:
    """One line, single spaces."""
    return " ".join((text or "").split())


# ---------------------------------------------------------------------------
# Age of a posting ("Hace 4d", "6 gün", "30 nov")
# ---------------------------------------------------------------------------

_UNIT_DAYS = [
    (("min", "mins", "minute", "minutes", "dk", "dakika", "minuten"), 0.0),
    (("h", "hr", "hrs", "hour", "hours", "std", "stunde", "stunden", "saat", "hora", "horas"), 0.0),
    (("d", "day", "days", "tag", "tage", "tagen", "gün", "gun", "día", "dia", "días", "dias"), 1.0),
    (("w", "wk", "week", "weeks", "woche", "wochen", "hafta", "sem", "semana", "semanas"), 7.0),
    (("m", "mo", "month", "months", "monat", "monate", "ay", "mes", "meses"), 30.0),
]
_AGE_RE = re.compile(r"(\d+)\s*\+?\s*([^\W\d_]+)", re.UNICODE)
_MONTHS = {  # first three letters of EN / DE / TR / ES month names -> month number
    "jan": 1, "ene": 1, "ocak": 1, "oca": 1, "feb": 2, "şub": 2, "sub": 2, "mar": 3, "mär": 3, "abr": 4, "apr": 4,
    "nis": 4, "may": 5, "mai": 5, "jun": 6, "haz": 6, "jul": 7, "tem": 7, "aug": 8, "ago": 8, "ağu": 8, "agu": 8,
    "sep": 9, "sept": 9, "eyl": 9, "oct": 10, "okt": 10, "eki": 10, "nov": 11, "kas": 11, "dec": 12, "dic": 12,
    "dez": 12, "ara": 12,
}
_TODAY_WORDS = ("hoy", "heute", "bugün", "bugun", "today", "just posted", "just now", "gerade eben", "ahora")


def parse_age_days(text: str, today=None) -> int | None:
    """'Hace 4d' / 'Hace 11h' / '6 gün' / 'vor 3 Tagen' / '30 nov' -> rough age in days, else None.

    Hours and minutes count as 0 days (from today). A bare date ('30 nov') is the days since that
    day in the current or, when it would lie in the future, the previous year."""
    from datetime import date
    t = clean_text(text).lower()
    if not t:
        return None
    if any(w in t for w in _TODAY_WORDS):
        return 0
    m = _AGE_RE.search(t)
    if m:
        unit = m.group(2)
        for names, days in _UNIT_DAYS:
            if unit in names:
                return int(int(m.group(1)) * days)
        month = _MONTHS.get(unit[:3]) or _MONTHS.get(unit)
        if month and 1 <= int(m.group(1)) <= 31:
            today = today or date.today()
            try:
                posted = date(today.year, month, int(m.group(1)))
                if posted > today:
                    posted = date(today.year - 1, month, int(m.group(1)))
            except ValueError:
                return None
            return (today - posted).days
    return None


# ---------------------------------------------------------------------------
# The portal interface
# ---------------------------------------------------------------------------

class Portal:
    """Base of every portal reader. Subclasses fill in the class attributes and the methods."""

    name = ""                 # short id, also the `platform` of a search ("indeed")
    label = ""                # shown to the user ("Indeed")
    hosts: tuple = ()         # host suffixes ("indeed.com", "indeed.de")
    side_pane = False         # True: clicking a card shows the job beside the list, no navigation
    flow = "two_pass"         # "two_pass" (list pass, pre-rank, details); LinkedIn has its own code
    result_pages = MAX_RESULT_PAGES   # result pages the list pass reads
    lazy_list = False         # True: scroll the results page first so that all cards render
    draws_on_scroll = False   # True: a result page draws a card only when it is scrolled into view
    volatile_params: set = set()   # query parameters that do not change which search it is
    examples: tuple = ()      # (country, example search URL) pairs shown on the Searches page
    has_past_week = False     # True when the portal has a "posted in the past week" URL parameter
    sign_in_wall = ()         # query values that mark "sign in to see more result pages" (a soft wall, not a bot check)
    sign_in_wall_path = ""    # path prefix of that sign-in page
    block_signals = BlockSignals()

    # ----- URLs -----
    def matches(self, url: str) -> bool:
        host = (urlsplit(url or "").hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in self.hosts)

    def is_search_page(self, url: str) -> bool:
        raise NotImplementedError

    def search_key(self, url: str) -> str:
        return search_key_of(url, self.volatile_params)

    def next_page_url(self, url: str, n: int) -> str:
        """URL of result page n (0 = the page `url` is on, 1 = the next one, ...)."""
        raise NotImplementedError

    def view_url(self, job_id: str, base_url: str = "") -> str:
        """Canonical URL of one job (base_url: any URL of the portal, for its country host)."""
        raise NotImplementedError

    def job_id_from_url(self, url: str) -> str:
        raise NotImplementedError

    def card_selector(self, job_id: str) -> str:
        """CSS selector of the clickable card of one job (side_pane portals)."""
        raise NotImplementedError

    def with_past_week(self, url: str, on: bool) -> str | None:
        """The search URL with a 'posted in the past week' filter, or None if the portal has none."""
        return None

    def is_past_week(self, url: str) -> bool:
        return False

    # ----- page readers -----
    def list_cards(self, page) -> list[dict]:
        raise NotImplementedError

    def read_detail(self, page) -> dict | None:
        """{job_id, title, company, location, description} of the job the page shows, or None."""
        raise NotImplementedError

    # ----- shared -----
    @property
    def block_message(self) -> str:
        return (f"{self.label} is showing a security check (a captcha, a login or an access-denied page). "
                "Open the tab in your browser, solve it yourself, then scrape again later.")

    def is_sign_in_wall(self, url: str) -> bool:
        """The URL is the portal's "sign in to see more pages of results" page."""
        parts = urlsplit(url or "")
        if not self.sign_in_wall or not parts.path.startswith(self.sign_in_wall_path or "/"):
            return False
        return any(v in self.sign_in_wall for _, v in parse_qsl(parts.query))    # a value, not any text of the URL

    def new_guard(self, page) -> BlockGuard:
        return BlockGuard(page, self)

    def pause(self) -> float:
        return pause()

    def wait_for_cards(self, page, get_cards, sleep, rounds: int = 20) -> list[dict]:
        """Cards of the loaded page: wait (up to about rounds * 0.5 s) until some show up and their
        number stops growing."""
        cards: list[dict] = []
        stable = 0
        for _ in range(rounds):
            current = get_cards(page)
            filled = bool(current) and all(c["title"] for c in current)
            stable = stable + 1 if filled and len(current) == len(cards) else 0
            cards = current
            if filled and stable >= 2:
                break
            sleep(0.5)
        return cards

    def __repr__(self) -> str:
        return f"<Portal {self.name}>"
