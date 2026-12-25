"""The one page: You, Looking for, Find jobs, the jobs, My applications."""
import streamlit as st

from ... import db, home_logic, stopflag
from ...i18n import t
from .. import common, cv_queue
from ..common import md_escape, show_flash
from . import home_applications, home_jobs, home_setup, scrape


def _start_find(fresh: bool = False) -> None:
    """`fresh`: a new search by the user. "Continue" and "Read more" carry on with the last one."""
    st.session_state.pop("run_log", None)
    home_logic.sync_searches()           # each job title has its searches, wherever it was changed
    if fresh:
        home_logic.mark_run_start()
        st.session_state.pop("removed", None)
        st.session_state.pop("shown_jobs", None)
    common.start_find()


def _progress() -> None:
    log = common.read_log()
    progress = common.progress_from_log(log)
    parts = []
    if progress is None:
        parts.append(t("Opening the job sites..."))
    elif progress["phase"] == "list":
        parts.append(t("Looking at result pages {n}/{total}", n=progress["done"] + 1, total=progress["total"]))
    elif progress["phase"] == "read":
        parts.append(t("Reading {n}/{total}", n=progress["done"], total=progress["total"]))
    if progress and "scored" in progress:
        parts.append(t("Scored {n}/{total}", n=progress["scored"], total=progress["score_total"]))
    if stopflag.stop_requested():
        parts = [t("Stopping after the current job...")]
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        st.markdown("&emsp;".join(parts), width="content")
        st.button(t("Stop"), key="stop_run", on_click=stopflag.request_stop, icon=":material/stop:",
                  help=t("Stops after the current job. What was found so far is kept."))


def _live(before: tuple, ready: bool) -> None:
    """Progress and job cards. As a fragment it refreshes on its own while something runs."""
    common.take_finished_run()
    if home_jobs.signature() != before:        # a run or a CV finished: redraw the whole page
        st.rerun()
    running = common.scrape_running()
    if running:
        _progress()
    home_jobs.jobs_section(running, _start_and_redraw if ready else None)


def _start_and_redraw() -> None:
    _start_find()
    st.rerun()


def _run_result() -> list[str]:
    """What the last run did. Returns the sites that wait for the user."""
    log = st.session_state.get("run_log")
    if not log:
        return []
    added = common.add_result(log)
    if added is not None:
        scrape._add_messages(added)
        return []
    kind, sentence = home_logic.run_summary(log)
    getattr(st, kind)(md_escape(sentence))
    blocked = home_logic.blocked_sites(log)
    for site in blocked:
        st.warning(t("{site} wants you to log in or confirm you are human. "
                     "Do that in the browser window, then click Continue.", site=md_escape(site)))
    return blocked


def _find_section() -> bool:
    """The big button and the result of the last run. Returns True when everything is set up."""
    missing = home_logic.missing_setup(home_setup.ai_ready(), home_setup.cv_ready(), home_logic.real_roles(),
                                       db.get_setting("search_place"), home_logic.has_own_links())
    running = common.scrape_running()
    blocked = [] if running else home_logic.blocked_sites(st.session_state.get("run_log", ""))
    with st.container(horizontal_alignment="center"):
        st.button(t("Find jobs"), key="find_jobs", type="secondary" if blocked else "primary", width=280,
                  disabled=bool(missing) or running, on_click=_start_find, args=(True,), icon=":material/search:",
                  help=t("Searches the job sites, reads the best matches and scores them against your CV."))
        if missing:
            st.caption(t("First add {what}.", what=md_escape(home_logic.and_list(missing))), width="content")
        else:
            st.caption(t("Opens a browser window. Job sites may ask you to log in."), width="content")
    if not running and _run_result():
        with st.container(horizontal_alignment="center"):
            st.button(t("Continue"), key="continue_run", type="primary", width=280, disabled=bool(missing),
                      on_click=_start_find, help=t("Carries on with the search once you have logged in."))
    return not missing


def _add_yourself() -> None:
    with st.expander(t("Add a job yourself"), key="add_job"):
        if st.button(t("Open the browser"), key="open_browser",
                     help=t("Opens the browser window that JobPilot can read. Open the job page there.")):
            common.start_module("jobpilot.scraper", ["--open"])
        scrape.add_job_controls(common.scrape_running())


def render() -> None:
    common.take_finished_run()
    show_flash("scrape")
    home_setup.you_section()
    home_setup.looking_section()
    ready = _find_section()
    active = common.scrape_running() or cv_queue.busy()
    st.fragment(_live, run_every=1.0 if active else None)(home_jobs.signature(), ready)
    _add_yourself()
    home_applications.applications_section()
