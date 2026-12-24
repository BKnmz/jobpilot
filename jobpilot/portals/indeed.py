"""
indeed.py - reader for Indeed (de.indeed.com, www.indeed.com, ...). Checked live 2026-12-08.

Cards: div.job_seen_beacon with a.jcs-JobTitle[data-jk] (the job key), company and location in
data-testid attributes. Clicking a card shows the job in a side pane (react-native-web, hashed classes,
but stable data-testid values) and puts &vjk=<key> in the URL. /viewjob?jk=<key> has the same testids.
Pages: &start=0,10,20 ... "Past week": &fromage=7.

One card per page is a decoy: aria-hidden, a made-up key, a copy of a real card. Cards inside an
aria-hidden element are skipped, and never clicked.
"""
import re
from urllib.parse import urlsplit

from . import base
from .base import BlockSignals, Portal, clean_text, get_int_param, with_params

PAGE_SIZE = 10               # &start steps by 10

CARD_SELECTOR = "div.job_seen_beacon"
TITLE_TESTID = "vj-job-title"
META_TESTID = "company-info-metadata"
DESCRIPTION_TESTID = "viewjob-job-content"

# One raw dict per visible card. Sponsored cards link to /pagead/clk, organic ones to /rc/clk; neither
# link is ever opened, the job is opened by its key.
JS_CARDS = r"""() => [...document.querySelectorAll('div.job_seen_beacon')]
  .filter(c => !c.closest('[aria-hidden="true"]'))
  .map(c => {
    const a = c.querySelector('a[data-jk]');
    if (!a) return null;
    const t = c.querySelector('.jobTitle span[title], .jobTitle [id^="jobTitle-"], .jobTitle');
    const co = c.querySelector('[data-testid="company-name"]');
    const lo = c.querySelector('[data-testid="text-location"]');
    return {
      jk: a.getAttribute('data-jk') || '',
      title: t ? (t.getAttribute('title') || t.innerText || '') : '',
      company: co ? co.innerText : '',
      location: lo ? lo.innerText : '',
      href: a.getAttribute('href') || '',
      origin: location.origin,
    };
  }).filter(Boolean)"""

JS_DETAIL = r"""() => {
  const q = (s) => document.querySelector(s);
  const t = q('[data-testid="vj-job-title"]');
  const m = q('[data-testid="company-info-metadata"]');
  const d = q('[data-testid="viewjob-job-content"]') || q('#jobDescriptionText');
  return {
    url: location.href,
    title: t ? t.innerText : '',
    meta: m ? m.innerText : '',
    description: d ? d.innerText : '',
  };
}"""


def parse_card(raw: dict) -> dict:
    """A raw card (JS_CARDS) as a card dict. Sponsored cards get the 'promoted' flag."""
    jk = (raw.get("jk") or "").strip()
    flags = ["promoted"] if (raw.get("href") or "").startswith("/pagead/") else []
    return {
        "job_id": jk,
        "title": clean_text(raw.get("title")),
        "company": clean_text(raw.get("company")),
        "location": clean_text(raw.get("location")),
        "age_text": "",
        "posted_days": None,        # the age is not in the card (only in the page's embedded JSON)
        "flags": flags,
        "view_url": f"{(raw.get('origin') or 'https://www.indeed.com').rstrip('/')}/viewjob?jk={jk}",
    }


def parse_meta(meta: str) -> tuple[str, str]:
    """'Company / · / 3.9 / Berlin' (one item per line) -> (company, location). The rating and the
    dot are dropped; with only one line left there is no location."""
    lines = [clean_text(x) for x in (meta or "").splitlines()]
    lines = [x for x in lines if x and x != "·" and not re.fullmatch(r"\d([.,]\d)?", x)]
    company = lines[0] if lines else ""
    location = lines[-1] if len(lines) > 1 else ""
    return company, location


def job_key_of(url: str) -> str:
    """The job key of a search URL (&vjk=) or a /viewjob?jk= URL ('' if there is none)."""
    from urllib.parse import parse_qsl
    for k, v in parse_qsl(urlsplit(url or "").query):
        if k in ("vjk", "jk"):
            return v
    return ""


class IndeedPortal(Portal):
    name = "indeed"
    label = "Indeed"
    hosts = ("indeed.com", "indeed.de", "indeed.co.uk", "indeed.fr", "indeed.es", "indeed.nl", "indeed.ch",
             "indeed.at", "indeed.it", "indeed.ca", "indeed.com.tr", "indeed.com.au", "indeed.pl", "indeed.ie")
    side_pane = True
    has_past_week = True
    sign_in_wall = ("page-two-signin",)       # without an account Indeed shows one page of results only
    sign_in_wall_path = "/auth"
    examples = (("Germany", "https://de.indeed.com/jobs?q=project+manager&l=Berlin"),
                ("USA", "https://www.indeed.com/jobs?q=project+manager&l=Chicago"),
                ("UK", "https://uk.indeed.com/jobs?q=project+manager&l=London"),
                ("Spain", "https://es.indeed.com/jobs?q=project+manager&l=Madrid"),
                ("Turkey", "https://tr.indeed.com/jobs?q=project+manager&l=Istanbul"))
    volatile_params = {"start", "vjk", "advn", "fromage", "from", "vjs", "pp", "ts", "sc", "cf-turnstile-response"}
    block_signals = BlockSignals(
        url=(("secure.indeed.com/auth", "login page"), ("/account/login", "login page")),
        title=(("additional verification", "bot check"),),
        text=(("additional verification required", "bot check"), ("confirm you are not a robot", "bot check"),
              ("zusätzliche überprüfung", "bot check"), ("sind sie ein mensch", "bot check")),
    )

    def matches(self, url: str) -> bool:
        host = (urlsplit(url or "").hostname or "").lower()
        return bool(re.search(r"(^|\.)indeed\.[a-z]{2,3}(\.[a-z]{2})?$", host))

    def is_search_page(self, url: str) -> bool:
        return self.matches(url) and urlsplit(url).path.rstrip("/") == "/jobs"

    def next_page_url(self, url: str, n: int) -> str:
        start = get_int_param(url, "start") + n * PAGE_SIZE
        return with_params(url, {"start": start if start > 0 else None}, drop=("vjk",))

    def view_url(self, job_id: str, base_url: str = "") -> str:
        parts = urlsplit(base_url or "")
        origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else "https://www.indeed.com"
        return f"{origin}/viewjob?jk={job_id}"

    def job_id_from_url(self, url: str) -> str:
        return job_key_of(url) if urlsplit(url or "").path.rstrip("/") == "/viewjob" else ""

    def card_selector(self, job_id: str) -> str:
        return f'a[data-jk="{job_id}"]'

    def is_past_week(self, url: str) -> bool:
        return get_int_param(url, "fromage") == 7

    def with_past_week(self, url: str, on: bool) -> str:
        return with_params(url, {"fromage": 7 if on else None})

    def list_cards(self, page) -> list[dict]:
        cards, seen = [], set()
        for raw in page.evaluate(JS_CARDS):
            card = parse_card(raw)
            if card["job_id"] and card["job_id"] not in seen:
                seen.add(card["job_id"])
                cards.append(card)
        return cards

    def read_detail(self, page) -> dict | None:
        raw = page.evaluate(JS_DETAIL)
        if not raw or not (raw["title"] or raw["description"]):
            return None
        company, location = parse_meta(raw["meta"])
        return {"job_id": job_key_of(raw["url"]), "title": clean_text(raw["title"]), "company": company,
                "location": location, "description": (raw["description"] or "").strip()}


PORTAL = IndeedPortal()
