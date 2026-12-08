"""Main Streamlit page: top bar, header, step bar, and the pages (steps and add-on pages)."""
import re

import streamlit as st

from .. import db, launcher, links, paths, plugins
from . import common
from .common import CSS, esc, logo_data_uri, setup_status, step_states
from .tabs import approved, review, scrape, searches, settings, stats

QUIT_MESSAGE = "JobPilot has stopped. You can close this tab."

# (key, page title, render function), in step order; the next step's key follows from the order.
_STEP_PAGES = [
    ("setup", "1 Setup", settings.render),
    ("searches", "2 Searches", searches.render),
    ("scrape", "3 Scrape", scrape.render),
    ("review", "4 Review & Score", review.render),
    ("approved", "5 Approved & Applied", approved.render),
]


def _top_bar() -> None:
    """Right-aligned: tip link (not shown with an add-on) and Quit."""
    with st.container(horizontal=True, horizontal_alignment="right"):
        if links.SUPPORT_URL and not plugins.loaded:
            st.link_button("☕ Buy me a coffee", links.SUPPORT_URL)
        if st.button("⏻ Quit JobPilot", key="quit_jobpilot"):
            launcher.stop_app(paths.HOME)
            st.success(QUIT_MESSAGE)
            st.stop()


def _header() -> None:
    counts = db.count_by_status()
    applied = sum(counts.get(s, 0) for s in db.TRACKED_STATUSES)
    edition = "Pro" if plugins.loaded else "Free"
    pills = "".join(
        f'<div class="stat-pill"><div class="sp-val">{applied if key == "applied" else counts.get(key, 0)}</div>'
        f'<div class="sp-lbl">{label}</div></div>'
        for key, label in (("new", "New"), ("scored", "Scored"),
                           ("approved", "Approved"), ("applied", "Applied"))
    )
    logo = logo_data_uri()
    logo_html = f'<img class="brand-logo" src="{logo}" alt="JobPilot logo">' if logo else ""
    st.markdown(f"""
<div class="brand-header">
  {logo_html}
  <div>
    <p class="brand-title">JobPilot</p>
    <p class="brand-sub">AI-powered job scraping, scoring &amp; CV tailoring</p>
  </div>
  <span class="brand-badge">{esc(edition)}</span>
</div>
<div class="stat-row">{pills}</div>
""", unsafe_allow_html=True)


def _footer() -> None:
    parts = []
    if not plugins.loaded and links.SUPPORT_URL:
        parts.append(f'JobPilot is free and open source · <a href="{esc(links.SUPPORT_URL)}" '
                     f'target="_blank">☕ Buy me a coffee</a>')
    if not plugins.loaded and links.PRO_URL:
        parts.append(f'<a href="{esc(links.PRO_URL)}" target="_blank">'
                     f'Pro: cover letters in your own voice</a>')
    if parts:
        st.markdown(f'<div class="jp-footer">{" · ".join(parts)}</div>', unsafe_allow_html=True)


def _stepper(slot, viewing_key: str | None) -> None:
    """The five steps with ✓ done, ● current (the first one not done) and ○ to do, plus what is missing.

    This is the one place that shows what is missing. It is filled after the page has run, so
    what the page just changed is already counted. `viewing_key` marks the page being shown."""
    status = setup_status()
    cells = []
    for step in step_states(status, db.count_by_status()):
        mark = {"done": "✓", "current": "●", "todo": "○"}[step["state"]]
        view = " st-viewing" if step["key"] == viewing_key else ""
        cells.append(f'<div class="st-step st-{step["state"]}{view}">{mark} {step["number"]} '
                     f'{esc(step["name"])}</div>')
    missing = [item["text"] for item in status if not item["ok"]]
    with slot:
        st.markdown(f'<div class="stepper">{"".join(cells)}</div>', unsafe_allow_html=True)
        if missing:
            st.markdown(f'<div class="stepper-todo"><strong>Still to do:</strong> '
                        f'{esc(" ".join(missing))}</div>', unsafe_allow_html=True)


def _step_runner(render, next_key: str | None, pages: dict, titles: dict):
    """A page function: the step's content, then its 'Next' button (steps 1-4)."""
    def run() -> None:
        render()
        if next_key:
            number, name = titles[next_key].split(" ", 1)
            if st.button(f"Next: Step {number} – {name} →", key=f"next_{next_key}", type="primary"):
                st.switch_page(pages[next_key])
    return run


def addon_url_paths(labels: list[str], taken: set[str]) -> list[str]:
    """One unique url_path per add-on page: `addon-<label>`, then `-2`, `-3` ... for repeats.

    `taken` are the paths already used (the core pages); they are never reused."""
    used, result = set(taken), []
    for label in labels:
        base = "addon-" + (re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "page")
        candidate, n = base, 1
        while candidate in used:
            n += 1
            candidate = f"{base}-{n}"
        used.add(candidate)
        result.append(candidate)
    return result


def _build_pages() -> tuple[dict, dict]:
    """All pages in menu order: the steps, add-on pages, then Stats. Returns (pages, titles) by key."""
    titles = {key: title for key, title, _ in _STEP_PAGES}
    pages: dict = {}
    keys = [key for key, _, _ in _STEP_PAGES]
    for i, (key, title, render) in enumerate(_STEP_PAGES):
        next_key = keys[i + 1] if i < len(keys) - 1 else None
        runner = _step_runner(render, next_key, pages, titles)
        pages[key] = st.Page(runner, title=title, url_path=key, default=(i == 0))
    core = set(keys) | {"stats"}
    for (label, render), url_path in zip(plugins.tabs, addon_url_paths([l for l, _ in plugins.tabs], core)):
        pages[url_path] = st.Page(render, title=label, url_path=url_path)
    pages["stats"] = st.Page(stats.render, title="Stats", url_path="stats")
    return pages, titles


def main() -> None:
    st.set_page_config(page_title="JobPilot", page_icon=str(common.LOGO_PATH), layout="wide")
    paths.load_env()
    plugins.load_plugins()
    db.init_db()

    pages, _ = _build_pages()
    common.PAGES.clear()
    common.PAGES.update(pages)
    current = st.navigation(list(pages.values()), position="top")

    st.markdown(CSS, unsafe_allow_html=True)
    _top_bar()
    _header()
    for err in plugins.errors:
        st.warning(f"An add-on could not be loaded — {err}")

    stepper_slot = st.container()
    current.run()
    viewing = next((key for key, page in pages.items() if page is current or page.url_path == current.url_path),
                   None)
    _stepper(stepper_slot, viewing)
    _footer()
