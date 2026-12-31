"""links.py — outward links shown in the app. Leave a value empty to hide that link."""

REPO_URL = "https://github.com/BKnmz/jobpilot"
SITE_URL = "https://bknmz.github.io/jobpilot/"
# Tip jar for everyone (card, PayPal, Apple Pay, Google Pay); no GitHub account needed.
SUPPORT_URL = "https://ko-fi.com/consultbknmz"
# Set this once the Pro page is live; while empty the app shows no Pro link.
PRO_URL = ""


def how_to_url(language: str) -> str:
    """The guide on the website, in the language of the app."""
    return SITE_URL + ("" if language == "en" else f"{language}/") + "#how-it-works"
