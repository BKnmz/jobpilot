"""
kariyer.py - reader for Kariyer.net (Turkey). Checked live 2026-12-08, only partly.

Result list (verified): [data-test="ad-card"] cards, 50 per page, each with a[data-test="ad-card-item"]
(href /is-ilani/<slug>-<numeric id>), [data-test="ad-card-title"], [data-test="subtitle"] (company),
[data-test="location"] and [data-test="ad-date"]. Pages: ?cp=1,2,3 ... Keyword: ?kw=.

Kariyer.net sits behind a "press and hold" captcha (PerimeterX / HUMAN): the second page load of the
live check was answered with HTTP 403 "Access to this page has been denied". That is a block signal:
the scraper stops and the user solves it in their own browser. Because of it the job page was never
loaded, so read_detail is a best-effort reader (h1 and the largest text block) and not verified.
"""
import re
from urllib.parse import urlsplit

from .base import BlockSignals, Portal, clean_text, get_int_param, parse_age_days, search_key_of, with_params

BASE = "https://www.kariyer.net"

JS_CARDS = r"""() => [...document.querySelectorAll('[data-test="ad-card"]')].map(c => {
    const a = c.querySelector('a[data-test="ad-card-item"]') || c.querySelector('a[href*="/is-ilani/"]');
    const q = (s) => { const e = c.querySelector(s); return e ? e.innerText : ''; };
    return {
      href: a ? (a.getAttribute('href') || '') : '',
      title: q('[data-test="ad-card-title"]'),
      company: q('[data-test="subtitle"]'),
      location: q('[data-test="location"]'),
      age: q('[data-test="ad-date"]'),
      sponsored: c.getAttribute('sponsor') === 'true' || c.getAttribute('isrealsponsored') === 'true',
    };
  })"""

# Unverified (the job page was behind the captcha): title from the h1, description from the biggest
# block that looks like the posting, else the biggest text block of main/article.
JS_DETAIL = r"""() => {
  const h1 = document.querySelector('h1');
  const sels = ['[data-test*="job-detail"]', '[data-test*="ad-detail"]', '[class*="job-detail"]',
                '[class*="jobDetail"]', '[class*="ad-detail"]', 'main', 'article'];
  let best = '';
  for (const s of sels) {
    for (const e of document.querySelectorAll(s)) {
      const t = (e.innerText || '').trim();
      if (t.length > best.length) best = t;
    }
    if (best.length > 400) break;
  }
  const co = document.querySelector('[data-test="company-name"], a[href*="/firma-profil/"], a[href*="/firma/"]');
  const lo = document.querySelector('[data-test="location"]');
  return {url: location.href, title: h1 ? h1.innerText : '', company: co ? co.innerText : '',
          location: lo ? lo.innerText : '', description: best};
}"""


def job_id_from_href(href: str) -> str:
    """'/is-ilani/example-firma-proje-yoneticisi-4611110' -> '4611110' ('' for any other path)."""
    m = re.search(r"/is-ilani/[^?#]*?-(\d+)(?:[/?#]|$)", href or "")
    return m.group(1) if m else ""


def parse_age(text: str) -> int | None:
    """'update 1 gün' / '6 gün' / '1 saat' -> days. The material-icon word 'update' is dropped."""
    return parse_age_days(re.sub(r"^\s*update\s*", "", text or "", flags=re.IGNORECASE))


def parse_card(raw: dict) -> dict:
    href = (raw.get("href") or "").split("?")[0]
    job_id = job_id_from_href(href)
    title = clean_text(raw.get("title"))
    age = clean_text(re.sub(r"^\s*update\s*", "", raw.get("age") or "", flags=re.IGNORECASE))
    return {
        "job_id": job_id,
        "title": title,
        "company": clean_text(raw.get("company")),
        "location": clean_text(raw.get("location")),
        "age_text": age,
        "posted_days": parse_age_days(age),
        "flags": ["promoted"] if raw.get("sponsored") else [],
        "view_url": f"{BASE}{href}" if href.startswith("/") else href,
    }


class KariyerPortal(Portal):
    name = "kariyer"
    label = "Kariyer.net"
    hosts = ("kariyer.net",)
    examples = (("Turkey", "https://www.kariyer.net/is-ilanlari?kw=proje%20yoneticisi"),)
    volatile_params = {"cp", "sorgu", "utm_source", "utm_medium", "utm_campaign"}
    block_signals = BlockSignals(
        text=(("güvenlik doğrulaması", "press-and-hold check"), ("butona basılı tutarak", "press-and-hold check"),
              ("px-captcha", "bot check")),
        url=(("/captcha", "captcha"),),
    )

    def is_search_page(self, url: str) -> bool:
        return self.matches(url) and urlsplit(url).path.startswith("/is-ilanlari")

    def search_key(self, url: str) -> str:
        volatile = self.volatile_params | {"date"}                  # past-week filter
        if urlsplit(url).path.rstrip("/") != "/is-ilanlari":
            volatile.add("ct")    # on /is-ilanlari/<city> the site adds that city's codes itself
        return search_key_of(url, volatile)

    def next_page_url(self, url: str, n: int) -> str:
        page = max(1, get_int_param(url, "cp", 1)) + n
        return with_params(url, {"cp": page if page > 1 else None})

    def view_url(self, job_id: str, base_url: str = "") -> str:
        raise NotImplementedError("Kariyer.net job URLs contain a slug; use the card's view_url")

    def job_id_from_url(self, url: str) -> str:
        return job_id_from_href(urlsplit(url or "").path)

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
        return {"job_id": job_id_from_href(urlsplit(raw["url"]).path), "title": clean_text(raw["title"]),
                "company": clean_text(raw["company"]), "location": clean_text(raw["location"]),
                "description": raw["description"].strip()[:20000]}


PORTAL = KariyerPortal()
