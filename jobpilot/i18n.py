"""i18n.py - the language of the app's own texts (not of the CVs, see languages.py).

The English text is the key: t("Find jobs"). locales/<code>.json maps it to the translation; a text
without one is shown in English. Adding a language: one entry in languages.LANGUAGES and one file."""
import json
from functools import lru_cache

from . import db, languages, paths

SETTING = "ui_language"


def language() -> str:
    code = db.get_setting(SETTING)
    return code if code in languages.codes() else languages.DEFAULT_LANGUAGE


def start(browser_locale: str | None) -> None:
    """On the first start, take the language of the user's browser when JobPilot speaks it."""
    if not db.get_setting(SETTING):
        code = (browser_locale or "")[:2].lower()
        db.set_setting(SETTING, code if code in languages.codes() else languages.DEFAULT_LANGUAGE)


@lru_cache(maxsize=None)
def catalog(code: str) -> dict[str, str]:
    path = paths.PKG_DIR / "locales" / f"{code}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def t(text: str, **values) -> str:
    """`text` in the user's language, with {names} filled in."""
    text = catalog(language()).get(text, text)
    return text.format(**values) if values else text


def later(text: str) -> str:
    """Marks a text that is translated where it is shown: t(NAME)."""
    return text


def tn(n: int, one: str, many: str, **values) -> str:
    """The text for one or for several; {n} is the number."""
    return t(one if n == 1 else many, n=n, **values)
