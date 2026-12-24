"""
stepstone.py - reader for StepStone (stepstone.de). Ported from the old scraper code unchanged.

StepStone uses the common two passes: list the cards of the open results page (no further pages),
pre-rank them, then open the job pages of the best ones. The
selectors below are the ones the scraper always used (not re-checked live, StepStone is behind a bot wall).
"""
from urllib.parse import urlsplit

from .base import Portal, clean_text

BASE = "https://www.stepstone.de"

CARD_SELECTORS = ["article[data-at='job-item']", "article.res-1vkl8ot"]
CARD_LINK_SELECTORS = ["a[href*='/stellenangebote--']", "a"]
TITLE_SELECTOR = "[data-at='job-item-title'], h2.res-nehv70"
COMPANY_SELECTOR = "[data-at='job-item-company-name'], span.res-1foufh"
LOCATION_SELECTOR = "[data-at='job-item-location'], span.res-1btlclk"
DESCRIPTION_SELECTOR = (
    "[data-at='job-ad-content'], .at-section-text-description, "
    ".jobdescription, [class*='jobDescription']"
)


def absolute_job_url(href: str) -> str:
    """Link of a card as a full URL without the query string."""
    href = href or ""
    return (href if href.startswith("http") else f"{BASE}{href}").split("?")[0]


JS_CARDS = r"""(cfg) => {
  let cards = [];
  for (const s of cfg.cards) { cards = [...document.querySelectorAll(s)]; if (cards.length) break; }
  return cards.map(c => {
    let a = null;
    for (const s of cfg.links) { a = c.querySelector(s); if (a) break; }
    const q = (s) => { const e = c.querySelector(s); return e ? e.innerText : ''; };
    return {href: a ? (a.getAttribute('href') || '') : '', title: q(cfg.title), company: q(cfg.company),
            location: q(cfg.location)};
  });
}"""


class StepStonePortal(Portal):
    name = "stepstone"
    label = "StepStone"
    hosts = ("stepstone.de",)
    result_pages = 1
    lazy_list = True
    examples = (("Germany", "https://www.stepstone.de/jobs/project-manager/in-berlin"),)

    def is_search_page(self, url: str) -> bool:
        # Same test the scraper always used (a single /stellenangebote-- page counts too).
        return "stepstone.de/jobs" in url or "stepstone.de/stellenangebote" in url

    def next_page_url(self, url: str, n: int) -> str:
        raise NotImplementedError("StepStone is read from the open results page only")   # result_pages = 1

    def job_id_from_url(self, url: str) -> str:
        return urlsplit(absolute_job_url(url)).path.rsplit("/", 1)[-1]

    def list_cards(self, page) -> list[dict]:
        raw = page.evaluate(JS_CARDS, {"cards": CARD_SELECTORS, "links": CARD_LINK_SELECTORS,
                                       "title": TITLE_SELECTOR, "company": COMPANY_SELECTOR,
                                       "location": LOCATION_SELECTOR})
        cards = []
        for r in raw:
            if not r["href"]:
                continue
            url = absolute_job_url(r["href"])
            cards.append({"job_id": self.job_id_from_url(url), "title": clean_text(r["title"]) or "Unknown",
                          "company": clean_text(r["company"]), "location": clean_text(r["location"]),
                          "age_text": "", "posted_days": None, "flags": [], "view_url": url})
        return cards

    def read_detail(self, page) -> dict | None:
        el = page.query_selector(DESCRIPTION_SELECTOR)
        text = el.inner_text().strip() if el else ""
        return {"job_id": "", "title": "", "company": "", "location": "", "description": text}


PORTAL = StepStonePortal()
