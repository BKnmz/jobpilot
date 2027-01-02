"""
linkedin.py - selectors, JS snippets and pure helpers for the LinkedIn scraper.

LinkedIn now serves its AI search layout (/jobs/search-results/) for every job search,
and /jobs/search/ redirects there. The new layout has no data-occludable-job-id and no
readable class names, so we use stable attributes (componentkey, data-testid,
data-sdui-screen, element ids). The old selectors stay as fallbacks.

Everything here is pure (strings in, strings out) except read_detail_pane / read_view_page
and BlockGuard, which only call page.evaluate / page.on on a Playwright page.
"""
import random
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# ---------------------------------------------------------------------------
# Limits and pacing (the account is a real one, so stay slow and small)
# ---------------------------------------------------------------------------

MAX_NEW_JOBS = 40            # new jobs per run
MAX_RESULT_PAGES = 3         # result pages per tab
PAGE_SIZE = 25               # LinkedIn shows 25 results per page (start=25, 50, ...)
MAX_SAVED_PAGES = 20         # pages of the saved jobs (10 jobs each)
MAX_FAILURES_IN_ROW = 3
PAUSE_RANGE = (2.0, 5.0)     # seconds between cards and pages

BLOCK_MESSAGE = ("LinkedIn is asking for a login or security check. "
                 "Open the tab, solve it yourself, then scrape again later.")


class LinkedInBlocked(Exception):
    """LinkedIn showed a login, security check or rate limit. Stop scraping LinkedIn."""


def pause() -> float:
    """Random pause length in seconds."""
    return random.uniform(*PAUSE_RANGE)


# ---------------------------------------------------------------------------
# Selectors: new layout first, old ones as fallbacks
# ---------------------------------------------------------------------------

CARD_ID_PREFIX = "job-card-component-ref-"
# The card is the div[role=button]; a nested div carries the same componentkey,
# so without role=button every card is counted twice.
NEW_CARD_SELECTOR = f'div[role="button"][componentkey^="{CARD_ID_PREFIX}"]'
LIST_SELECTOR = 'div[data-testid="lazy-column"][componentkey="SearchResultsMainContent"]'
PANE_ROOT_SELECTOR = 'div[data-sdui-screen$="SemanticJobDetails"]'
# The job description is the first expandable text box of the pane that is not inside the "About
# the company" block (2026-12: the old AboutTheJob id is gone). The id stays as a fallback.
DESCRIPTION_BOX_SELECTOR = 'span[data-testid="expandable-text-box"]'
COMPANY_SECTION_SELECTOR = '[id^="JobDetails_AboutTheCompany_"]'
DESCRIPTION_SELECTOR = 'div[id^="JobDetails_AboutTheJob_"]'

LEGACY_CARD_SELECTORS = [
    "li[data-occludable-job-id]",
    "li.jobs-search-results__list-item",
    "li[class*='jobs-search-results__list-item']",
    "div[data-view-name='job-card']",
    "div.job-card-container",
    "[data-job-id]",
]

# The user's saved jobs, /jobs-tracker/?stage=saved (checked 2027-01-02): 10 jobs per page, paged with
# buttons, the address stays the same. The id of the menu button is the only mark all rows share.
SAVED_ROW_SELECTOR = '[componentkey^="opportunityTrackerOverflowMenuButton_card_"]'
SAVED_NEXT_SELECTOR = 'button[data-testid="pagination-controls-next-button-visible"]'

CARD_SELECTORS = [NEW_CARD_SELECTOR] + LEGACY_CARD_SELECTORS + [SAVED_ROW_SELECTOR]

# Old-layout detail pane / job page
LEGACY_TITLE_SELECTORS = [
    "h2.job-details-jobs-unified-top-card__job-title",
    "h1.job-details-jobs-unified-top-card__job-title",
    "h1[class*='job-title']", "h2[class*='job-title']",
    ".jobs-details-top-card__job-title",
    "h1", "h2",
]
LEGACY_COMPANY_SELECTORS = [
    ".job-details-jobs-unified-top-card__company-name a",
    ".jobs-unified-top-card__company-name a",
    "a[class*='company-name']",
    ".job-details-jobs-unified-top-card__company-name",
]
LEGACY_LOCATION_SELECTORS = [
    ".job-details-jobs-unified-top-card__bullet",
    ".jobs-unified-top-card__bullet",
    "span[class*='bullet']",
    ".job-details-jobs-unified-top-card__tertiary-description",
]
LEGACY_JD_SELECTORS = (
    "#job-details, "
    ".jobs-description-content__text, "
    ".jobs-box__html-content, "
    ".jobs-description__content, "
    ".job-view-layout, "
    "div[class*='jobs-description']"
)

# ---------------------------------------------------------------------------
# JS snippets (run with page.evaluate(js, arg))
# ---------------------------------------------------------------------------

# JS helper shared by the readers: findDesc(scope, fallbackSelector) -> element or null.
_JS_FIND_DESC = r"""const findDesc = (scope, fallback) => {
        const box = [...scope.querySelectorAll('span[data-testid="expandable-text-box"]')]
            .find(e => !e.closest('[id^="JobDetails_AboutTheCompany_"]'));
        return box || scope.querySelector(fallback);
    };"""

# arg: CARD_ID_PREFIX. Returns the unique job ids of all cards now in the DOM.
JS_CARD_IDS = r"""(prefix) => [...new Set(
    [...document.querySelectorAll('div[role="button"][componentkey^="' + prefix + '"]')]
        .map(e => e.getAttribute('componentkey').slice(prefix.length))
        .filter(s => /^\d+$/.test(s)))]"""

# arg: {root, description}. Reads the right-hand pane of the search page, or null if absent.
# The location sits in the <p> right after the <p> that holds the title link.
JS_DETAIL_PANE = r"""(cfg) => {
    //FIND_DESC
    const root = document.querySelector(cfg.root);
    if (!root) return null;
    const t = root.querySelector('a[href*="/jobs/view/"]');
    const c = root.querySelector('a[href*="/company/"]');
    const ps = [...root.querySelectorAll('p')];
    const tp = t ? t.closest('p') : null;
    const i = tp ? ps.indexOf(tp) : -1;
    const meta = i >= 0 ? ps[i + 1] : null;
    const d = findDesc(root, cfg.description);
    const m = t ? (t.getAttribute('href') || '').match(/\/jobs\/view\/(\d+)/) : null;
    return {
        jobId: m ? m[1] : '',
        title: t ? t.innerText.trim() : '',
        companyLabel: c ? (c.getAttribute('aria-label') || c.innerText || '').trim() : '',
        meta: meta ? meta.innerText.trim() : '',
        description: d ? d.innerText.trim() : '',
    };
}""".replace("//FIND_DESC", _JS_FIND_DESC)

# arg: {description, legacyJd, legacyCompany, legacyLocation}. Reads /jobs/view/<id>/.
# Top card = company <p>, title <p>, meta <p> (location first). The title is a plain <p>
# there (not a link), so the page <title> ("Title | Company | LinkedIn") is the reliable source.
JS_VIEW_PAGE = r"""(cfg) => {
    //FIND_DESC
    const q = (s) => document.querySelector(s);
    const c = q('a[href*="/company/"]');
    let top = c;
    while (top && top.querySelectorAll('p').length < 3) top = top.parentElement;
    const ps = top ? [...top.querySelectorAll('p')].slice(0, 6).map(p => p.innerText.trim()) : [];
    const d = findDesc(document, cfg.description);
    const ld = q(cfg.legacyJd);
    const h1 = q('h1');
    const lc = q(cfg.legacyCompany);
    const ll = q(cfg.legacyLocation);
    return {
        docTitle: document.title || '',
        h1: h1 ? h1.innerText.trim() : '',
        paragraphs: ps,
        companyLabel: c ? (c.getAttribute('aria-label') || c.innerText || '').trim() : '',
        description: d ? d.innerText.trim() : (ld ? ld.innerText.trim() : ''),
        legacyCompany: lc ? lc.innerText.trim() : '',
        legacyLocation: ll ? ll.innerText.trim() : '',
    };
}""".replace("//FIND_DESC", _JS_FIND_DESC)

# arg: CARD_ID_PREFIX. Raw structure of every result card, no clicks needed. Per card: its id and
# its <p> elements in DOM order, each with its text and its direct <span> children (text + whether
# aria-hidden). parse_card() makes sense of them: p[0] title, p[1] company, p[2] location, then an
# optional salary/social-proof p, the age p (two spans, the second aria-hidden), and flag p's.
JS_CARD_SUMMARIES = r"""(prefix) => [...document.querySelectorAll(
        'div[role="button"][componentkey^="' + prefix + '"]')].map(c => ({
    id: c.getAttribute('componentkey').slice(prefix.length),
    ps: [...c.querySelectorAll('p')].map(p => ({
        text: (p.innerText || '').trim(),
        spans: [...p.querySelectorAll(':scope > span')].map(s => ({
            text: (s.innerText || s.textContent || '').trim(),
            hidden: s.getAttribute('aria-hidden') === 'true',
        })),
    })),
})).filter(c => /^\d+$/.test(c.id))"""

# The jobs on the open page of the saved list. A row links to its job twice: the card itself, which
# holds <p> lines (title, "company · location", age), and the Apply button, which has none.
JS_SAVED_JOBS = r"""() => {
    const jobs = new Map();
    for (const a of document.querySelectorAll('a[href*="/jobs/view/"]')) {
        const id = (a.getAttribute('href').match(/\/jobs\/view\/(\d+)/) || [])[1];
        const lines = [...a.querySelectorAll('p')].map(p => p.innerText.trim()).filter(Boolean);
        if (!id || jobs.has(id) || lines.length < 2) continue;
        const shown = [...a.querySelectorAll('span[aria-hidden="true"]')].map(s => s.innerText.trim()).find(Boolean);
        jobs.set(id, {id, title: shown || a.innerText.trim().split('\n')[0], lines});
    }
    return [...jobs.values()];
}"""

# Short text from the top of the page, for block detection.
JS_TEXT_SNIPPET = "() => (document.body ? document.body.innerText : '').slice(0, 1500)"


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

_DOT_SPLIT = re.compile(r"\s+[·•]\s+")


def split_location(line: str) -> str:
    """'City, Region, Country . 2 days ago . 15 applicants' -> 'City, Region, Country'."""
    parts = _DOT_SPLIT.split((line or "").strip())
    return parts[0].strip() if parts else ""


def _title_parts(doc_title: str) -> list[str]:
    parts = [p.strip() for p in (doc_title or "").split(" | ")]
    if parts and parts[-1].lower() == "linkedin":
        parts = parts[:-1]
    return parts


def title_from_document_title(doc_title: str) -> str:
    """'Role | Company | LinkedIn' -> 'Role'. A bare 'LinkedIn' title gives ''."""
    parts = _title_parts(doc_title)
    return parts[0] if parts else ""


def company_from_document_title(doc_title: str) -> str:
    """'Role | Company | LinkedIn' -> 'Company' ('' if the title has no company part)."""
    parts = _title_parts(doc_title)
    return parts[1] if len(parts) >= 2 else ""


def job_id_from_componentkey(key: str) -> str:
    """'job-card-component-ref-1234567890' -> '1234567890' ('' if it does not match)."""
    m = re.fullmatch(re.escape(CARD_ID_PREFIX) + r"(\d+)", (key or "").strip())
    return m.group(1) if m else ""


def clean_company(label: str) -> str:
    """aria-label 'Company, Example GmbH.' -> 'Example GmbH'; plain text passes through."""
    s = (label or "").strip().splitlines()[0].strip() if (label or "").strip() else ""
    if s.lower().startswith("company, "):
        s = s[len("company, "):]
        if s.endswith("."):
            s = s[:-1]
    return s.strip()


def card_selector(job_id: str) -> str:
    """Selector for the card of one job id."""
    return f'div[role="button"][componentkey="{CARD_ID_PREFIX}{job_id}"]'


def view_url(job_id: str) -> str:
    return f"https://www.linkedin.com/jobs/view/{job_id}/"


def job_id_from_url(url: str) -> str:
    """'https://www.linkedin.com/jobs/view/123/' -> '123' ('' for any other URL)."""
    m = re.search(r"/jobs/view/(\d+)", url or "")
    return m.group(1) if m else ""


# ---------------------------------------------------------------------------
# Result cards (list pass)
# ---------------------------------------------------------------------------

# Time units of "2 days ago", "vor 2 Tagen", "2 gün önce", "hace 2 días" (EN/DE/TR/ES) and what
# one of them is worth in days. Whole unit words only.
_AGE_UNITS = [
    (("minute", "minutes", "min", "mins", "minuten", "dakika", "minutos", "minuto"), 0.0007),
    (("hour", "hours", "hr", "stunde", "stunden", "saat", "hora", "horas"), 0.04),
    (("day", "days", "tag", "tagen", "tage", "gün", "gun", "día", "dia", "días", "dias"), 1.0),
    (("week", "weeks", "woche", "wochen", "hafta", "semana", "semanas"), 7.0),
    (("month", "months", "monat", "monaten", "monate", "ay", "mes", "meses"), 30.0),
    (("year", "years", "jahr", "jahren", "jahre", "yıl", "yil", "año", "años", "ano", "anos"), 365.0),
]
_AGE_RE = re.compile(r"(\d+)\s*([^\W\d_]+)", re.UNICODE)
_JUST_NOW = ("just now", "gerade eben", "az önce", "ahora mismo")


def parse_age_days(text: str) -> int | None:
    """'2 weeks ago' / 'vor 3 Tagen' / '5 gün önce' / 'hace 1 mes' -> rough age in days, else None.

    Hours and minutes count as 0 days (the job is from today)."""
    t = (text or "").strip().lower()
    if not t:
        return None
    if any(w in t for w in _JUST_NOW):
        return 0
    for m in _AGE_RE.finditer(t):
        unit = m.group(2)
        for names, days in _AGE_UNITS:
            if unit in names:
                return int(int(m.group(1)) * days)
    return None


# Card flags, matched on the lower-cased text of a flag <p>; the first key that appears wins.
_FLAG_WORDS = [
    ("promoted", "promoted"), ("gesponsert", "promoted"), ("sponsorlu", "promoted"), ("promocionado", "promoted"),
    ("easy apply", "easy_apply"), ("einfach bewerben", "easy_apply"), ("kolay başvuru", "easy_apply"),
    ("solicitud sencilla", "easy_apply"),
    ("reposted", "reposted"), ("erneut veröffentlicht", "reposted"), ("yeniden yayınlandı", "reposted"),
    ("republicado", "reposted"),
    ("saved", "saved"), ("gespeichert", "saved"), ("kaydedildi", "saved"), ("guardado", "saved"),
    ("viewed", "viewed"), ("angesehen", "viewed"), ("görüntülendi", "viewed"), ("visto", "viewed"),
]
_SEPARATOR = re.compile(r"^[\s·•|]*$")


def parse_card(raw: dict) -> dict:
    """Make a card summary (JS_CARD_SUMMARIES) into {job_id, title, company, location, age_text,
    posted_days, flags}. Uses the <p> structure, not line order, because optional lines (salary,
    "N connections work here") and the Viewed/Saved flag (which replaces the age) shift lines."""
    ps = raw.get("ps") or []
    out = {"job_id": raw.get("id", ""), "title": "", "company": "", "location": "",
           "age_text": "", "posted_days": None, "flags": []}
    if len(ps) < 3:
        return out
    title_spans = ps[0].get("spans") or []
    hidden = [s["text"] for s in title_spans if s.get("hidden")]
    out["title"] = (hidden[0] if hidden else ps[0]["text"].splitlines()[0] if ps[0]["text"] else "").strip()
    out["title"] = re.sub(r"\s*\(Verified job\)\s*$", "", out["title"])
    out["company"] = ps[1]["text"].strip()
    out["location"] = ps[2]["text"].strip()
    for p in ps[3:]:
        text, spans = p["text"].strip(), p.get("spans") or []
        if not text or _SEPARATOR.match(text):
            continue
        if not out["age_text"] and len(spans) == 2 and spans[-1].get("hidden"):
            out["age_text"] = spans[-1]["text"]
            out["posted_days"] = parse_age_days(out["age_text"])
            continue
        low = text.lower()
        for word, flag in _FLAG_WORDS:
            if word in low:
                if flag not in out["flags"]:
                    out["flags"].append(flag)
                break
    return out


def read_cards(page) -> list[dict]:
    """The parsed result cards now in the DOM of a new-layout search page (about 25 per page)."""
    return [parse_card(raw) for raw in page.evaluate(JS_CARD_SUMMARIES, CARD_ID_PREFIX)]


def parse_saved_job(raw: dict) -> dict:
    """Make a row of the saved list (JS_SAVED_JOBS) into the same dict as parse_card."""
    title = re.sub(r"\s*\(Verified job\)\s*$", "", raw["title"]).strip()
    lines = [" ".join(line.split()) for line in raw["lines"]]
    place = next((line for line in lines if " · " in line and not line.startswith(title)), "")
    company, _, location = place.rpartition(" · ")
    # "3d ago", "2w ago", "1mo ago"; here "m" means minutes
    age_text = lines[-1] if re.search(r"\d", lines[-1]) and lines[-1] not in (place, title) else ""
    return {"job_id": raw["id"], "title": title, "company": company, "location": location, "age_text": age_text,
            "posted_days": base.parse_age_days(re.sub(r"(\d+)\s*m\b", r"\1 min", age_text)), "flags": []}


def read_saved_jobs(page) -> list[dict]:
    """The jobs on the open page of the saved list."""
    return [parse_saved_job(raw) for raw in page.evaluate(JS_SAVED_JOBS)]


PAST_WEEK_PARAM = ("f_TPR", "r604800")


def is_past_week(url: str) -> bool:
    return PAST_WEEK_PARAM in parse_qsl(urlsplit(url).query)


def with_past_week(url: str, on: bool) -> str:
    """The same LinkedIn search URL with the 'past week' filter set (on) or removed (off)."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != PAST_WEEK_PARAM[0]]
    if on:
        query.append(PAST_WEEK_PARAM)
    return urlunsplit(parts._replace(query=urlencode(query)))


def is_saved_list_url(url: str) -> bool:
    """The user's saved jobs. The other tabs of the job tracker (applied, archived ...) are not read."""
    parts = urlsplit(url)
    return (("." + (parts.hostname or "")).endswith(".linkedin.com") and parts.path.rstrip("/") == "/jobs-tracker"
            and ("stage", "saved") in parse_qsl(parts.query))


def is_search_tab_url(url: str) -> bool:
    """A LinkedIn job search page or the saved jobs (not a single job or a collection)."""
    return is_saved_list_url(url) or ("linkedin.com/jobs/" in url
                                      and "/view/" not in url
                                      and "/collections/" not in url)


def is_new_layout_url(url: str) -> bool:
    return "/jobs/search-results" in urlsplit(url).path


def get_start(url: str) -> int:
    """The `start` offset of a result page URL (0 when absent or invalid)."""
    for k, v in parse_qsl(urlsplit(url).query):
        if k == "start":
            try:
                return max(0, int(v))
            except ValueError:
                return 0
    return 0


def with_start(url: str, start: int) -> str:
    """Same search URL with start=<start>; all other params are kept.
    currentJobId is dropped (it points at a job of another page). start=0 removes the param."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k not in ("start", "currentJobId")]
    if start > 0:
        query.append(("start", str(start)))
    return urlunsplit(parts._replace(query=urlencode(query)))


# Parameters that change between visits or filters without changing which search it is.
_VOLATILE_PARAMS = {"currentjobid", "start", "lipi", "skipredirect", "infonotice", "origin", "refresh",
                    "f_tpr", "ebp", "trk", "trackingid", "refid", "eid", "sessionid",
                    "position", "pagenum", "original_referer"}      # added to the public page


def search_key(url: str) -> str:
    """Identity of a search: same key = same search (two tabs on it are duplicates).
    /jobs/search/ and /jobs/search-results/ count as the same, page and selection are ignored."""
    parts = urlsplit(url)
    path = re.sub(r"/jobs/search-results/?", "/jobs/search", parts.path).rstrip("/")
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                   if k.lower() not in _VOLATILE_PARAMS)
    return f"{parts.netloc.lower()}{path.lower()}?{urlencode(query)}"


# ---------------------------------------------------------------------------
# Block detection
# ---------------------------------------------------------------------------

_BLOCK_URL_MARKERS = [
    ("/authwall", "authwall"),
    ("/uas/login", "login page"),
    ("/login", "login page"),
    ("/checkpoint/", "security checkpoint"),
    ("/challenge", "security challenge"),
    ("captcha", "captcha"),
]
_BLOCK_TITLE_MARKERS = [
    ("sign in", "sign in page"),
    ("log in", "login page"),
    ("security verification", "security verification"),
    ("security check", "security check"),
    ("captcha", "captcha"),
    ("authwall", "authwall"),
    ("are you a human", "bot check"),
]
_BLOCK_TEXT_MARKERS = [
    ("unusual activity", "unusual activity notice"),
    ("security verification", "security verification"),
    ("quick security check", "security check"),
    ("not a robot", "bot check"),
    ("solve this puzzle", "puzzle challenge"),
    ("verify you are a human", "bot check"),
    ("verify you're a human", "bot check"),
    ("restricted your account", "account restriction"),
]


def detect_linkedin_block(url: str, title: str, text_snippet: str = "") -> str | None:
    """Reason string when the page is a login, authwall, checkpoint, captcha or similar, else None.
    text_snippet should be the first ~1500 characters of the page text."""
    u = (url or "").lower()
    for marker, reason in _BLOCK_URL_MARKERS:
        if marker in u:
            return reason
    t = (title or "").lower()
    for marker, reason in _BLOCK_TITLE_MARKERS:
        if marker in t:
            return reason
    s = (text_snippet or "").lower()
    for marker, reason in _BLOCK_TEXT_MARKERS:
        if marker in s:
            return reason
    return None


JS_SIGNED_OUT = """() => !!document.querySelector('[data-tracking-control-name="public_jobs_nav-header-signin"]')"""


def is_signed_out(page) -> bool:
    """The public search page LinkedIn shows without a login: another layout, which ignores the place in
    the keywords and lists jobs of the visitor's default country (checked 2026-12-25)."""
    try:
        return is_search_tab_url(page.url) and page.evaluate(JS_SIGNED_OUT) is True
    except Exception:
        return False


def is_blocking_status(status: int | None) -> bool:
    """429 (rate limit) and 999 (LinkedIn's bot block)."""
    return status in (429, 999)


class BlockGuard:
    """Watches one tab: remembers 429/999 responses and checks the page for login/checkpoint."""

    def __init__(self, page):
        self.page = page
        self.hit: str | None = None
        page.on("response", self._on_response)

    def _on_response(self, resp) -> None:
        try:
            if "linkedin.com" in resp.url and is_blocking_status(resp.status):
                self.hit = f"HTTP {resp.status} from {resp.url.split('?')[0][:80]}"
        except Exception:
            pass

    def close(self) -> None:
        try:
            self.page.remove_listener("response", self._on_response)
        except Exception:
            pass

    def check(self, deep: bool = True) -> None:
        """Raise LinkedInBlocked on a block signal. deep=False only looks at response codes."""
        if self.hit:
            raise LinkedInBlocked(self.hit)
        if not deep:
            return
        try:
            url = self.page.url
            title = self.page.title()
            snippet = self.page.evaluate(JS_TEXT_SNIPPET)
        except Exception:
            return    # mid-navigation: the next check will see it
        reason = detect_linkedin_block(url, title, snippet) or ("not logged in" if is_signed_out(self.page) else None)
        if reason:
            raise LinkedInBlocked(f"{reason} ({urlsplit(url).path[:60]})")


# ---------------------------------------------------------------------------
# Page readers
# ---------------------------------------------------------------------------

def read_detail_pane(page) -> dict | None:
    """Fields of the job selected on a new-layout search page, or None if there is no pane.
    Keys: job_id, title, company, location, description."""
    raw = page.evaluate(JS_DETAIL_PANE, {"root": PANE_ROOT_SELECTOR, "description": DESCRIPTION_SELECTOR})
    if not raw:
        return None
    return {
        "job_id": raw["jobId"],
        "title": raw["title"],
        "company": clean_company(raw["companyLabel"]),
        "location": split_location(raw["meta"]),
        "description": raw["description"],
    }


def read_view_page(page) -> dict:
    """Fields of a /jobs/view/<id>/ page (new layout first, old selectors as fallback).
    Keys: title, company, location, description."""
    raw = page.evaluate(JS_VIEW_PAGE, {
        "description": DESCRIPTION_SELECTOR,
        "legacyJd": LEGACY_JD_SELECTORS,
        "legacyCompany": ", ".join(LEGACY_COMPANY_SELECTORS),
        "legacyLocation": ", ".join(LEGACY_LOCATION_SELECTORS),
    })
    h1 = raw["h1"].splitlines()[0] if raw["h1"] else ""
    title = title_from_document_title(raw["docTitle"]) or h1
    paragraphs = raw["paragraphs"]
    meta = ""
    if title in paragraphs:
        i = paragraphs.index(title)
        meta = paragraphs[i + 1] if i + 1 < len(paragraphs) else ""
    elif len(paragraphs) >= 3:
        meta = paragraphs[2]
    company = (clean_company(raw["companyLabel"]) or clean_company(raw["legacyCompany"])
               or company_from_document_title(raw["docTitle"]))
    location = split_location(meta) or split_location(raw["legacyLocation"].splitlines()[0]
                                                      if raw["legacyLocation"] else "")
    return {"title": title, "company": company, "location": location, "description": raw["description"]}


# ---------------------------------------------------------------------------
# The common portal interface (see portals/base.py)
# ---------------------------------------------------------------------------
# LinkedIn keeps its own run flow in scraper.py (new layout, old layouts, 429/999 handling); this object
# gives the same questions the same answers as the other portals: matching, search keys, page URLs, cards.

from . import base  # noqa: E402  (after the module-level code above on purpose: nothing here needs it)


class LinkedInPortal(base.Portal):
    name = "linkedin"
    label = "LinkedIn"
    hosts = ("linkedin.com",)
    side_pane = True
    flow = "linkedin"
    has_past_week = True
    examples = (("Any country", "https://www.linkedin.com/jobs/search-results/?keywords=project%20manager&location=Berlin"),
                ("Your saved jobs", "https://www.linkedin.com/jobs-tracker/?stage=saved"))
    block_signals = base.BlockSignals(
        url=tuple(_BLOCK_URL_MARKERS), title=tuple(_BLOCK_TITLE_MARKERS), text=tuple(_BLOCK_TEXT_MARKERS),
        statuses=(429, 999))

    @property
    def block_message(self) -> str:
        return BLOCK_MESSAGE

    def is_search_page(self, url: str) -> bool:
        return is_search_tab_url(url)

    def search_key(self, url: str) -> str:
        return search_key(url)

    def next_page_url(self, url: str, n: int) -> str:
        return with_start(url, get_start(url) + n * PAGE_SIZE)

    def view_url(self, job_id: str, base_url: str = "") -> str:
        return view_url(job_id)

    def job_id_from_url(self, url: str) -> str:
        return job_id_from_url(url)

    def card_selector(self, job_id: str) -> str:
        return card_selector(job_id)

    def is_past_week(self, url: str) -> bool:
        return is_past_week(url)

    def with_past_week(self, url: str, on: bool) -> str | None:
        return None if is_saved_list_url(url) else with_past_week(url, on)

    def list_cards(self, page) -> list[dict]:
        cards = []
        for c in read_cards(page):
            c = dict(c, view_url=view_url(c["job_id"]))
            cards.append(c)
        return cards

    def read_detail(self, page) -> dict | None:
        return read_detail_pane(page)


PORTAL = LinkedInPortal()
