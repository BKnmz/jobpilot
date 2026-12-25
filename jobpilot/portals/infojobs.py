"""
infojobs.py - reader for InfoJobs (Spain). Checked live 2026-12-08.

Result list: .ij-OfferCard cards (5 to 6 per page; the first can show up twice as a featured offer),
a.ij-OfferCardContent-description-link (href //www.infojobs.net/<city>/<slug>/of-i<hex id>?...),
h2 title, h3 company, the first li of ul.ij-OfferCardContent-description-list is the location, and
[data-testid="sincedate-tag"] is the age ("Hace 4d"). Pages: &page=2 (the pagination buttons have no href).
Offer page: h1, .ij-OfferDetailHeader-companyLogo-companyName, the first
.ij-OfferDetailHeader-detailsList-item (location) and .ij-OfferDetailPage-mainContent (requirements
and description). There is no side pane, so a job is read by opening its page.
"""
import re
from urllib.parse import urlsplit

from .base import BlockSignals, Portal, clean_text, get_int_param, parse_age_days, with_params

JS_CARDS = r"""() => [...document.querySelectorAll('.ij-OfferCard')].map(c => {
    const a = c.querySelector('a.ij-OfferCardContent-description-link, a[href*="/of-i"]');
    const q = (s) => { const e = c.querySelector(s); return e ? e.innerText : ''; };
    const items = [...c.querySelectorAll('.ij-OfferCardContent-description-list-item')].map(e => e.innerText);
    return {
      href: a ? (a.getAttribute('href') || '') : '',
      title: q('.ij-OfferCardContent-description-title'),
      company: q('.ij-OfferCardContent-description-subtitle'),
      location: items.length ? items[0] : '',
      age: q('[data-testid="sincedate-tag"]'),
      featured: !!c.querySelector('.sui-AtomBadge'),
    };
  })"""

JS_DETAIL = r"""() => {
  const q = (s) => { const e = document.querySelector(s); return e ? e.innerText : ''; };
  const items = [...document.querySelectorAll('.ij-OfferDetailHeader-detailsList-item')].map(e => e.innerText);
  return {
    url: location.href,
    title: q('h1'),
    company: q('.ij-OfferDetailHeader-companyLogo-companyName'),
    location: items.length ? items[0] : '',
    description: q('.ij-OfferDetailPage-mainContent'),
  };
}"""


def job_id_from_href(href: str) -> str:
    """'//www.infojobs.net/madrid/some-job/of-i542f27...?x=1' -> '542f27...' ('' for any other path)."""
    m = re.search(r"/of-i([0-9a-f]{10,})", href or "", re.IGNORECASE)
    return m.group(1).lower() if m else ""


def absolute(href: str) -> str:
    """Protocol-relative and root-relative offer links as https URLs without the tracking query."""
    href = (href or "").split("?")[0]
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("/"):
        return "https://www.infojobs.net" + href
    return href


def parse_card(raw: dict) -> dict:
    href = raw.get("href") or ""
    age = clean_text(raw.get("age"))
    return {
        "job_id": job_id_from_href(href),
        "title": clean_text(raw.get("title")),
        "company": clean_text(raw.get("company")),
        "location": clean_text(raw.get("location")),
        "age_text": age,
        "posted_days": parse_age_days(age),
        "flags": ["promoted"] if raw.get("featured") else [],
        "view_url": absolute(href),
    }


class InfoJobsPortal(Portal):
    name = "infojobs"
    label = "InfoJobs"
    hosts = ("infojobs.net",)
    examples = (("Spain", "https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword=project+manager"),)
    draws_on_scroll = True         # 5 of about 25 cards without scrolling (2026-12-25)
    volatile_params = {"page", "sortby", "applicationorigin", "sincedate"}
    block_signals = BlockSignals(
        text=(("no eres un robot", "bot check"), ("verifica que eres humano", "bot check")),
    )

    def is_search_page(self, url: str) -> bool:
        path = urlsplit(url).path
        return self.matches(url) and ("/jobsearch/search-results" in path or path.startswith("/ofertas-trabajo"))

    def next_page_url(self, url: str, n: int) -> str:
        page = max(1, get_int_param(url, "page", 1)) + n
        return with_params(url, {"page": page if page > 1 else None})

    def view_url(self, job_id: str, base_url: str = "") -> str:
        raise NotImplementedError("InfoJobs job URLs contain city and slug; use the card's view_url")

    def job_id_from_url(self, url: str) -> str:
        return job_id_from_href(url)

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
        if not raw or not (raw["description"] or "").strip():
            return None
        return {"job_id": job_id_from_href(raw["url"]), "title": clean_text(raw["title"]),
                "company": clean_text(raw["company"]), "location": clean_text(raw["location"]),
                "description": raw["description"].strip()}


PORTAL = InfoJobsPortal()
