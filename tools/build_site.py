"""build_site.py - the website in every language of the app.

docs/index.html is the English page and the source. tools/site/<code>.json maps its texts (the HTML
inside an element, or an alt/title/content attribute) to the translation. This writes docs/<code>/index.html:

    python tools/build_site.py

It stops when a text has no translation or a translation is not used any more."""
import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS, TEXTS = ROOT / "docs", ROOT / "tools" / "site"
SITE = "https://bknmz.github.io/jobpilot/"
# The same in every language
KEEP = {"JobPilot", "Demo", "⭐ GitHub", "GitHub", "Documents\\JobPilot", "aistudio.google.com", "🚀 JobPilot",
        "English", "Deutsch", "Türkçe", "Español", "🌐 EN"}


class _Texts(HTMLParser):
    """The texts a visitor can read, without code, styles and drawings."""

    def __init__(self):
        super().__init__()
        self.found, self.skip = set(), 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("style", "script", "svg", "pre")
        attrs = dict(attrs)
        names = ("alt", "title") + (("content",) if attrs.get("name") == "description" else ())
        for name in names:
            self.handle_data(attrs.get(name) or "", attribute=True)

    def handle_endtag(self, tag):
        self.skip -= tag in ("style", "script", "svg", "pre")

    def handle_data(self, data, attribute=False):
        text = " ".join(data.split())
        if (attribute or not self.skip) and re.search(r"[A-Za-z]{2}", text):
            self.found.add(text)


def texts(html: str) -> set[str]:
    parser = _Texts()
    parser.feed(html)
    return parser.found - KEEP


def build(code: str) -> str:
    english = (DOCS / "index.html").read_text(encoding="utf-8")
    catalog = json.loads((TEXTS / f"{code}.json").read_text(encoding="utf-8"))
    html, unused = english, []
    for text in sorted(catalog, key=len, reverse=True):
        pattern = r'([>"]\s*)' + r"\s+".join(map(re.escape, text.split())) + r'(?=\s*[<"])'
        html, n = re.subn(pattern, lambda m: m[1] + catalog[text], html)
        if not n:
            unused.append(text)
    missing = sorted(texts(html) & texts(english) - set(catalog.values()))
    if unused or missing:
        raise SystemExit(f"{code}: not translated: {missing}\n{code}: not on the English page: {unused}")

    for old, new in (
        ('<html lang="en">', f'<html lang="{code}">'),
        (f'rel="canonical" href="{SITE}"', f'rel="canonical" href="{SITE}{code}/"'),
        ("🌐 EN<", f"🌐 {code.upper()}<"),
        (' aria-current="page"', ""),
        (f'lang="{code}">', f'lang="{code}" aria-current="page">'),
    ):
        head, found, rest = html.rpartition(old)            # the last one: <html lang> comes before the menu
        assert found, old
        html = head + new + rest
    html = html.replace('"logo.png"', '"../logo.png"').replace('href="./"', 'href="../"')
    html = re.sub(r'href="([a-z]{2}/)"', r'href="../\1"', html)
    html = re.sub(r" *<!--.*?-->\n?", "", html, flags=re.S)
    return html.replace("<html ", "<!-- Written by tools/build_site.py from docs/index.html. Do not edit. -->\n<html ", 1)


def codes() -> list[str]:
    return sorted(p.stem for p in TEXTS.glob("*.json"))


if __name__ == "__main__":
    for language in codes():
        page = DOCS / language / "index.html"
        page.parent.mkdir(exist_ok=True)
        page.write_text(build(language), encoding="utf-8", newline="\n")
        print("written:", page.relative_to(ROOT))
