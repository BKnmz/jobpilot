"""Scrape tab: open the browser with your searches, then read the open tabs."""

import streamlit as st

from ... import db, linkedin, stopflag
from .. import common
from ..common import heading, intro, kept, run_module, start_module

TOP_N_DEFAULT = 15
TOP_N_RANGE = (5, linkedin.MAX_NEW_JOBS)


@st.fragment(run_every=1.0)
def _live_progress() -> None:
    """Progress of the running scrape, refreshed every second without rerunning the whole page."""
    if not common.scrape_running():
        st.session_state["scrape_log"] = common.read_log()
        common.SCRAPE_RUN["proc"] = None
        st.rerun()
    progress = common.progress_from_log(common.read_log())
    if progress:
        st.progress(progress["done"] / progress["total"], text=progress["line"])
    else:
        st.progress(0.0, text="Connecting to Edge ...")
    if st.button("⏹ Stop", key="scrape_stop", help="Stops after the current job. What was read so far is kept."):
        stopflag.request_stop()
    if stopflag.stop_requested():
        st.caption("Stopping after the current job ...")


def _result_messages(log: str) -> None:
    """One clear message per finished run. Success only when at least one job was read."""
    result = common.scrape_result(log)
    if "LinkedIn is asking for a login or security check" in log:
        st.warning(
            "LinkedIn asked for a login or security check, so the scrape was stopped on purpose. "
            "Open the LinkedIn tab in Edge, solve it yourself, then scrape again later."
        )
    elif "Another scrape is already running" in log:
        st.warning("Another scrape is already running. Wait for it to finish, then try again.")
    elif "you pressed Stop" in log:
        st.info("Stopped. The jobs listed and read so far are kept.")
    elif result is None:
        st.warning("The scrape ended without a result. Check the log above, or click **Diagnose** to see "
                   "what the scraper finds on each tab.")
    elif result["read"] > 0:
        st.success(f"Read {result['read']} job(s). Go to 4 Review & Score to score and approve them.")
    elif result["list_only"] and result["listed"] > 0:
        st.success(f"Listed {result['listed']} job(s). Use 'Read details' below when you want the descriptions.")
    elif result["listed"] > 0:
        st.warning(
            f"Listed {result['listed']} job(s) but could not read any description, so nothing can be scored yet. "
            "LinkedIn may have changed its page, or the tab was not on the results. Click **Diagnose**, then try "
            "**Read details** below."
        )
    else:
        st.warning(
            "No new jobs were found. Check:\n\n"
            "- the LinkedIn/Stepstone tab shows a search with results\n"
            "- the tab is not on a login or security page\n"
            "- the jobs are not already in your list (change the search or filters)\n"
            "- click **Diagnose** to see what the scraper finds on each tab"
        )


def render() -> None:
    heading("3 Scrape")
    intro("Open the browser with your searches, log in if asked, then let JobPilot read the jobs on the open tabs.")

    st.markdown("""
    <div class="step-box">
      <div class="step-num">Part 1</div>
      <div class="step-title">Open the Browser</div>
      <div class="step-desc">Launches Edge with your configured search URLs. Log in if prompted, verify filters, then leave all tabs open.</div>
    </div>
    """, unsafe_allow_html=True)

    if st.button("🌐 Open Browser", width="stretch"):
        start_module("jobpilot.scraper", ["--open"])
        st.success(
            "Edge is opening with your configured search URLs.\n"
            "1. Log in if prompted\n"
            "2. Verify filters are correct on each tab\n"
            "3. Leave all tabs open\n"
            "4. Come back here and click **Ready to Scrape**"
        )

    st.markdown("""
    <div class="step-box" style="margin-top:14px">
      <div class="step-num">Part 2</div>
      <div class="step-title">Scrape Open Tabs</div>
      <div class="step-desc">JobPilot lists the jobs of each LinkedIn search first, ranks them without AI, and reads the full description of the best ones only.</div>
    </div>
    """, unsafe_allow_html=True)

    top_n = kept(st.slider, "Read details for the top N jobs", "scrape_top_n",
                 min_value=TOP_N_RANGE[0], max_value=TOP_N_RANGE[1], value=TOP_N_DEFAULT)
    ai_prerank = kept(st.checkbox, "Use AI to pre-rank", "scrape_ai_prerank", value=False,
                      help="One AI call rates the job titles. Off: a free match on your role profile keywords.")
    st.caption(f"Estimated time: {common.format_eta(common.scrape_eta_seconds(top_n))} "
               f"({common.LIST_SECONDS} s listing + {top_n} × {common.READ_SECONDS} s reading).")
    st.caption("Tip: turn on 'Only jobs posted in the past week' for your LinkedIn searches in 2 Searches "
               "to list fresh jobs only.")

    running = common.scrape_running()
    if common.SCRAPE_RUN["proc"] is not None and not running:       # it finished while you were on another page
        st.session_state["scrape_log"] = common.read_log()
        common.SCRAPE_RUN["proc"] = None
    col_scrape, col_diag = st.columns([3, 1])
    if col_scrape.button("⚡ Ready to Scrape", width="stretch", type="primary", disabled=running):
        st.session_state.pop("scrape_log", None)
        common.start_scrape(["--top", str(top_n)] + (["--ai-prerank"] if ai_prerank else []))
        st.rerun()

    if col_diag.button("🔍 Diagnose", width="stretch", help="Check tabs without scraping", disabled=running):
        with st.spinner("Inspecting open tabs..."):
            st.session_state["scrape_log"] = run_module("jobpilot.scraper", ["--diagnose"], timeout=300)

    if running:
        _live_progress()

    log = st.session_state.get("scrape_log")
    if log and not running:
        st.code(log)
        _result_messages(log)

    if db.get_unread_listed() and not running:
        open_ids = common.open_search_ids()          # only searches that are open in the browser can be read
        unread = db.get_unread_listed(open_ids)
        if unread:
            n_next = min(top_n, len(unread))
            noun = "job" if len(unread) == 1 else "jobs"
            st.markdown(f"**{len(unread)} more {noun} listed but not read yet**")
            st.caption("They are not in Review until their description is read. Best pre-rank first, "
                       "in the open tab of the search that found them.")
            if st.button(f"Read details for next {n_next}", key="read_next",
                         help=f"Estimated time: {common.format_eta(common.READ_SECONDS * n_next)}"):
                st.session_state.pop("scrape_log", None)
                common.start_scrape(["--read-listed", str(n_next)])
                st.rerun()
        else:
            st.caption("Some listed jobs are waiting to be read. Open their searches in the browser "
                       "(Open Browser) to read them.")
