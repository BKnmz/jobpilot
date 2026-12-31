"""The website in the languages of the app: complete, up to date, with the button names of the app."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

from jobpilot import i18n, languages, links

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_site", ROOT / "tools" / "build_site.py")
build_site = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_site)

FOREIGN = [code for code in languages.codes() if code != "en"]
BUTTONS = ["Buy me a coffee", "How to", "Looking for", "Find jobs", "Change", "Continue", "Create CV", "Not for me",
           "Add a job yourself", "I applied"]


@pytest.mark.parametrize("code", FOREIGN)
def test_pages_are_up_to_date(code):
    page = (ROOT / "docs" / code / "index.html").read_text(encoding="utf-8")
    assert page == build_site.build(code), "run: python tools/build_site.py"


@pytest.mark.parametrize("code", FOREIGN)
def test_the_website_uses_the_words_of_the_app(code):
    page = (ROOT / "docs" / code / "index.html").read_text(encoding="utf-8")
    for text in BUTTONS:
        assert i18n.catalog(code)[text] in page, text
    assert i18n.catalog(code)["My applications ({n})"].removesuffix(" ({n})") in page


@pytest.mark.parametrize("code", FOREIGN)
def test_translations_keep_the_markup(code):
    for text, translated in json.loads((build_site.TEXTS / f"{code}.json").read_text(encoding="utf-8")).items():
        assert sorted(re.findall(r"<[^>]+>", translated)) == sorted(re.findall(r"<[^>]+>", text)), text


def test_a_new_text_without_translation_is_reported(tmp_path, monkeypatch):
    english = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    (tmp_path / "index.html").write_text(english.replace("<footer>", "<footer><p>A new line</p>"), encoding="utf-8")
    monkeypatch.setattr(build_site, "DOCS", tmp_path)
    with pytest.raises(SystemExit, match="A new line"):
        build_site.build("de")


@pytest.mark.parametrize("code", languages.codes())
def test_links_and_pictures_exist(code):
    folder = ROOT / "docs" / ("" if code == "en" else code)
    page = (folder / "index.html").read_text(encoding="utf-8")
    page = re.sub(r"<!--.*?-->", "", page, flags=re.S)
    assert f'<html lang="{code}">' in page and page.count('aria-current="page"') == 1
    for target in re.findall(r'(?:href|src)="((?!https?:)[^"]*)"', page):
        if target.startswith("#"):
            assert f'id="{target[1:]}"' in page, target
        else:
            path = folder / target
            assert (path / "index.html" if target.endswith("/") else path).exists(), target
    assert links.how_to_url(code) == links.SITE_URL + ("" if code == "en" else code + "/") + "#how-it-works"
