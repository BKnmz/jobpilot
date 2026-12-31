"""The Streamlit app: a slim top line, one main page, Settings, add-on pages and the footer."""
import re

import streamlit as st

from .. import db, i18n, languages, launcher, links, paths, plugins
from ..i18n import t
from . import common, cv_queue
from .common import CSS, esc, logo_data_uri
from .tabs import approved, home, searches, settings, stats

QUIT_MESSAGE = i18n.later("JobPilot has stopped. You can close this tab.")


def _top_line(pages: dict) -> None:
    """Logo and name; on the right add-on pages, the tip link (not with an add-on), Settings and Quit."""
    logo = logo_data_uri()
    logo_html = f'<img src="{logo}" alt="JobPilot logo">' if logo else ""
    edition = "<small>Pro</small>" if plugins.loaded else ""
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        st.markdown(f'<div class="jp-brand">{logo_html}JobPilot {edition}</div>', unsafe_allow_html=True,
                    width="content")
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="right",
                          width="content"):
            _language_choice()
            for key, page in pages.items():
                if key.startswith("addon-"):
                    st.page_link(page, width="content")
            if links.SUPPORT_URL and not plugins.loaded:
                st.link_button(t("Buy me a coffee"), links.SUPPORT_URL, type="tertiary", icon=":material/coffee:",
                               help=t("JobPilot is free. A coffee helps keep it that way."))
            st.link_button(t("How to"), links.how_to_url(i18n.language()), type="tertiary", icon=":material/help:",
                           help=t("Opens a short guide on the JobPilot website."))
            st.page_link(pages["settings"], label=t("Settings"), icon=":material/settings:", width="content",
                         help=t("Change the AI, contact details, CV languages and search links, or delete data."))
            st.button(t("Quit"), key="quit_jobpilot", type="tertiary", icon=":material/power_settings_new:",
                      on_click=st.session_state.__setitem__, args=("ask_quit", True),
                      help=t("Closes JobPilot. Your jobs and CVs stay on this computer."))
    if st.session_state.get("ask_quit"):
        _confirm_quit()


def _language_choice() -> None:
    codes = languages.codes()
    st.selectbox(t("Language"), codes, index=codes.index(i18n.language()), key="ui_language", width=125,
                 format_func=lambda c: languages.get(c).native, label_visibility="collapsed",
                 help=t("The language of JobPilot. The language of your CVs is set by each job."),
                 on_change=lambda: db.set_setting(i18n.SETTING, st.session_state["ui_language"]))


def _confirm_quit() -> None:
    if common.scrape_running():
        question = t("A search is still running. Stop JobPilot anyway?")
    elif cv_queue.busy():
        question = t("A CV is still being written. Stop JobPilot anyway?")
    else:
        question = t("Stop JobPilot?")
    with st.container(border=True):
        st.markdown(question)
        with st.container(horizontal=True):
            stop = st.button(t("Yes, stop"), key="quit_yes", help=t("Closes JobPilot now. What is saved so far is kept."))
            st.button(t("Cancel"), key="quit_no", on_click=st.session_state.pop, args=("ask_quit",),
                      help=t("Keeps JobPilot open."))
    if stop:
        launcher.stop_app(paths.HOME)
        st.success(t(QUIT_MESSAGE))
        # Streamlit's own "Connection error ... streamlit run" window would cover the message
        st.html('<style>[data-testid="stDialog"] { display:none; }</style>')
        st.stop()


def _footer() -> None:
    parts = []
    if not plugins.loaded and links.SUPPORT_URL:
        link = f'<a href="{esc(links.SUPPORT_URL)}" target="_blank">☕ {esc(t("Buy me a coffee"))}</a>'
        parts.append(t("JobPilot is free and open source. {link} to keep it free.", link=link))
    if not plugins.loaded and links.PRO_URL:
        parts.append(f'<a href="{esc(links.PRO_URL)}" target="_blank">'
                     f'{esc(t("Pro: cover letters in your own voice"))}</a>')
    if parts:
        st.markdown(f'<div class="jp-footer">{" · ".join(parts)}</div>', unsafe_allow_html=True)


def _back() -> None:
    if st.button(t("Back"), key="back_home", icon=":material/arrow_back:", help=t("Back to your jobs.")):
        st.switch_page(common.PAGES["home"])


def _settings_page() -> None:
    _back()
    settings.render()
    st.divider()
    with st.expander(t("Search links")):
        searches.render()
    with st.expander(t("Base CVs")):
        labels = common.profile_labels()
        if labels:
            approved._base_cv_section(labels)
        else:
            st.caption(t("Add a job title on the main page first."))
    with st.expander(t("Statistics")):
        stats.render()
    with st.expander(t("Your data")):
        stats.render_data()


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


def _addon_page(render):
    def run() -> None:
        _back()
        render()
    return run


def _build_pages() -> dict:
    """The main page, Settings and the add-on pages, by key."""
    pages = {"home": st.Page(home.render, title="JobPilot", url_path="home", default=True),
             "settings": st.Page(_settings_page, title=t("Settings"), url_path="settings")}
    url_paths = addon_url_paths([label for label, _ in plugins.tabs], set(pages))
    for (label, render), url_path in zip(plugins.tabs, url_paths):
        pages[url_path] = st.Page(_addon_page(render), title=label, url_path=url_path)
    return pages


def main() -> None:
    st.set_page_config(page_title="JobPilot", page_icon=str(common.LOGO_PATH), layout="centered")
    paths.load_env()
    plugins.load_plugins()
    db.init_db()
    i18n.start(st.context.locale)

    pages = _build_pages()
    common.PAGES.clear()
    common.PAGES.update(pages)
    current = st.navigation(list(pages.values()), position="hidden")

    st.markdown(CSS, unsafe_allow_html=True)
    _top_line(pages)
    for err in plugins.errors:
        st.warning(t("An add-on could not be loaded: {error}", error=err))
    current.run()
    _footer()
