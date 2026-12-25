"""The first two sections of the main page: "You" (AI and CV) and "Looking for" (job titles and place).

Each is open while something is missing and folds to one line when it is complete."""
import os

import streamlit as st

from ... import cv_import, db, home_logic, llm, paths, portals, search_builder
from ...i18n import later, t
from .. import common
from ..common import cv_is_unchanged_sample, md_escape

OTHER_COUNTRY = "XX"
_CHANGE_HELP = {"edit_you": later("Change your AI key or replace your CV."),
                "edit_looking": later("Change the job titles or the place.")}


def ai_ready() -> bool:
    return llm.active_provider().available()


def cv_ready() -> bool:
    path = db.get_cv_path()
    return os.path.exists(path) and not cv_is_unchanged_sample(path)


def _set(key: str, value) -> None:
    st.session_state[key] = value


def _folded(title: str, summary: str, edit_key: str, note: str = "") -> None:
    """One line with a Change button."""
    with st.container(border=True, horizontal=True, vertical_alignment="center",
                      horizontal_alignment="distribute"):
        note = f"  \n:small[{note}]" if note else ""
        st.markdown(f":green[:material/check:] **{title}** &nbsp; {summary}{note}", width="content")
        st.button(t("Change"), key=f"change_{edit_key}", type="tertiary", on_click=_set, args=(edit_key, True),
                  help=t(_CHANGE_HELP[edit_key]))


def _done(edit_key: str) -> None:
    _set(edit_key, False)
    if edit_key == "edit_looking":
        home_logic.keep_titles()


def _done_button(edit_key: str, always: bool = False) -> None:
    if always or st.session_state.get(edit_key):
        st.button(t("Done"), key=f"done_{edit_key}", on_click=_done, args=(edit_key,),
                  help=t("Folds this section again. Your changes are already saved."))


# --- You ---------------------------------------------------------------------------

def _save_key() -> None:
    provider = llm.providers()["gemini"]
    key = st.session_state["home_key"].strip()
    st.session_state["key_error"] = home_logic.check_key(provider, key)
    if key and not st.session_state["key_error"]:
        db.set_setting("llm_provider", "gemini")
        st.session_state["key_checked"] = True


def _notice_seen() -> bool:
    """Whether the user has seen where the CV goes, for the AI in use now."""
    return db.get_setting("data_notice_seen") == llm.active_provider().name


def _ai_part() -> None:
    provider = llm.active_provider()
    if provider.name != "gemini" and provider.available():
        st.markdown(":green[:material/check:] " + t("AI: {name}", name=md_escape(provider.label)))
    else:
        gemini = llm.providers()["gemini"]
        if "home_key" not in st.session_state:
            st.session_state["home_key"] = gemini.api_key()
        st.caption(t("JobPilot uses Google's AI to rate jobs and write CVs. "
                   "It needs a free key, a kind of password."))
        st.text_input(t("Free Gemini key"), type="password", key="home_key", on_change=_save_key,
                      placeholder=t("Paste your key here and press Enter"), autocomplete="off",
                      help=t("Saved on this computer and only used to call Google's AI."))
        error = st.session_state.get("key_error")
        if error:
            st.error(error)
        elif gemini.api_key():
            works = st.session_state.get("key_checked")
            st.markdown(":green[:material/check:] " + (t("The key works.") if works else t("Your key is saved.")))
    with st.container(horizontal=True, vertical_alignment="center", key="ai_links"):
        if provider.name == "gemini":
            st.markdown(f"[{t('Get a free key')}]({llm.providers()['gemini'].key_url})", width="content")
        st.page_link(common.PAGES["settings"], label=t("Use another AI"), width="content",
                     help=t("Settings: OpenAI, Mistral and others, or an AI on your own computer."))


def _import(uploaded) -> None:
    try:
        text = cv_import.extract_text(uploaded.name, uploaded.getvalue())
    except cv_import.CVImportError as exc:
        st.session_state["cv_error"] = str(exc)
    else:
        if text.strip() == paths.SAMPLE_CV.read_text(encoding="utf-8").strip():
            st.session_state["cv_error"] = t("That is the example CV. Drop in your own.")
        else:
            cv_import.use_cv(text, uploaded.name)
            common.forget_contact()
            st.session_state.pop("cv_error", None)


def _contact_note() -> str:
    """Whose details the CVs will carry, so that a wrong name is noticed here and not by a recruiter."""
    contact = db.get_profile()
    shown = ", ".join(filter(None, (contact.get("full_name"), contact.get("email"))))
    return t("On your CVs: {contact}", contact=md_escape(shown)) if shown else ""


def _cv_part() -> None:
    notice = home_logic.data_notice(llm.active_provider())
    st.caption(md_escape(notice))
    if not _notice_seen():
        db.set_setting("data_notice_seen", llm.active_provider().name)
    if cv_ready():
        st.markdown(f":green[:material/check:] CV: {md_escape(home_logic.cv_display_name(db.get_cv_path()))}")
        if note := _contact_note():
            st.caption(note)
    number = st.session_state.get("home_cv_n", 0)
    label = t("Replace your CV") if cv_ready() else t("Your CV (Word, PDF or text)")
    uploaded = st.file_uploader(label, type=list(cv_import.SUPPORTED), key=f"home_cv_{number}",
                                help=t("Saved as soon as you drop it in. The CVs JobPilot writes are based on it."))
    if uploaded is not None:
        _import(uploaded)
        st.session_state["home_cv_n"] = number + 1
        st.rerun()
    if st.session_state.get("cv_error"):
        st.error(st.session_state["cv_error"])


def you_section() -> None:
    complete = ai_ready() and cv_ready() and not st.session_state.get("key_error")
    if home_logic.needs_suggestion() and not _notice_seen():
        complete = False              # job titles are only suggested once the user saw where the CV goes
    if complete and not st.session_state.get("edit_you"):
        name = md_escape(home_logic.cv_display_name(db.get_cv_path()))
        _folded(t("You"), f"CV: {name}", "edit_you", _contact_note())
        return
    with st.container(border=True):
        st.markdown(t("**You**"))
        _ai_part()
        _cv_part()
        _done_button("edit_you")


# --- Looking for -------------------------------------------------------------------

def _save_roles() -> None:
    home_logic.set_roles(st.session_state["home_roles"])
    home_logic.keep_titles()


def _save_place() -> None:
    place = " ".join(st.session_state["home_place"].split())
    if place != db.get_setting("search_place"):
        db.set_setting("search_place", place)
        db.set_setting("search_country", "")
        home_logic.sync_searches()


def _save_country() -> None:
    db.set_setting("search_country", st.session_state["home_country"] or "")
    home_logic.sync_searches()


def _needs_country(place: str) -> bool:
    if not place:
        return False
    parsed = search_builder.parse_place(place)
    return not parsed.country and not parsed.remote


def _ask_suggestion() -> None:
    st.session_state.pop("suggest_failed", None)
    st.session_state["suggest_now"] = True


def _suggest() -> None:
    """Job titles from the CV: once per CV on its own, so the user does not start with an empty box, and
    whenever the user asks for it."""
    asked = st.session_state.pop("suggest_now", False)
    if not (ai_ready() and cv_ready() and _notice_seen()) or not (asked or home_logic.needs_suggestion()):
        return
    digest = home_logic.cv_hash(home_logic.read_cv())
    if st.session_state.get("suggest_failed", ("",))[0] == digest:
        return
    try:
        with st.spinner(t("Reading your CV to suggest job titles...")):
            home_logic.suggest_roles()
        st.session_state["edit_looking"] = True       # stays open, so that the user checks them
    except Exception as exc:
        st.session_state["suggest_failed"] = (digest, llm.redact(str(exc), llm.active_provider())[:200])


def _sites_line() -> str:
    """"Searches: LinkedIn, StepStone", or "" without a search."""
    sites = set()
    for search in db.get_active_searches():
        portal = portals.BY_NAME.get(search["platform"])
        sites.add(portal.label if portal else (search["platform"] or "").capitalize())
    return t("Searches: {sites}", sites=md_escape(", ".join(sorted(sites)))) if sites else ""


def looking_section() -> None:
    _suggest()
    roles = [p["name"] for p in home_logic.real_roles()]
    place = db.get_setting("search_place")
    asks_country = _needs_country(place) and not db.get_setting("search_country")
    new_cv = home_logic.titles_from_other_cv()
    failed = st.session_state.get("suggest_failed")
    if roles and place and not (asks_country or new_cv or failed or st.session_state.get("edit_looking")):
        _folded(t("Looking for"), md_escape(t("{jobs} in {place}", jobs=", ".join(roles), place=place)), "edit_looking", _sites_line())
        return
    with st.container(border=True):
        st.markdown(t("**Looking for**"))
        if failed:
            st.warning(t("Job titles could not be suggested: {error} Type them yourself, or try again.",
                         error=failed[1]))
            st.button(t("Try again"), key="suggest_again", on_click=_ask_suggestion,
                      help=t("Asks the AI again for job titles that fit your CV."))
        known = [p["name"] for p in db.get_role_profiles(active_only=False)
                 if p["name"] != paths.SAMPLE_PROFILE_NAME]
        st.session_state["home_roles"] = roles
        if new_cv:
            st.info(t("You have a new CV. Do these job titles still fit?"))
        elif home_logic.shows_suggestions(roles):
            st.caption(t("Suggested from your CV. Remove what does not fit, or add your own."))
        st.multiselect(t("Job titles"), known, key="home_roles", accept_new_options=True, on_change=_save_roles,
                       placeholder=t("Type a job title and press Enter"),
                       help=t("JobPilot searches for each of these titles. Fewer titles are faster."))
        if roles and not failed and ai_ready() and cv_ready():
            st.button(t("Suggest from my CV"), key="suggest_titles", icon=":material/auto_awesome:",
                      on_click=_ask_suggestion,
                      help=t("The AI reads your CV and suggests up to 3 job titles. Titles you typed stay."))
        if "home_place" not in st.session_state:
            st.session_state["home_place"] = place
        st.text_input(t("City or country"), key="home_place", on_change=_save_place,
                      placeholder=t("e.g. Berlin, Spain or Remote"),
                      help=t("Where the job should be. It also decides which job sites are searched."))
        if _needs_country(place):
            names = {**{code: t(name) for code, name in search_builder.country_names().items()}, OTHER_COUNTRY: t("Another country")}
            saved = db.get_setting("search_country")
            st.selectbox(t("Which country is that?"), list(names), format_func=names.get, key="home_country",
                         index=list(names).index(saved) if saved in names else None, on_change=_save_country,
                         placeholder=t("Choose a country"), help=t("Decides which job sites are searched."))
        if line := _sites_line():
            st.caption(line)
        _done_button("edit_looking", always=new_cv)
