"""Scrape tab: open the browser with your searches, then read the open tabs."""
import re

import streamlit as st

from ..common import heading, intro, run_module, start_module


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
      <div class="step-desc">Make sure your job search tabs are still open in Edge, then click Scrape.</div>
    </div>
    """, unsafe_allow_html=True)

    col_scrape, col_diag = st.columns([3, 1])
    if col_scrape.button("⚡ Ready to Scrape", width="stretch", type="primary"):
        with st.spinner("Connecting to Edge and scraping open tabs..."):
            output = run_module("jobpilot.scraper", timeout=1800)
        st.session_state["scrape_log"] = output
        st.rerun()

    if col_diag.button("🔍 Diagnose", width="stretch", help="Check tabs without scraping"):
        with st.spinner("Inspecting open tabs..."):
            st.session_state["scrape_log"] = run_module("jobpilot.scraper", ["--diagnose"], timeout=300)

    log = st.session_state.get("scrape_log")
    if log:
        st.code(log)
        if "LinkedIn is asking for a login or security check" in log:
            st.warning(
                "LinkedIn asked for a login or security check, so the scrape was stopped on purpose. "
                "Open the LinkedIn tab in Edge, solve it yourself, then scrape again later."
            )
        elif re.search(r"\b0 new jobs added", log):
            st.warning(
                "No new jobs were added. Check:\n\n"
                "- the LinkedIn/Stepstone tab shows a search with results (scroll the list once by hand)\n"
                "- the tab is not on a login or security page\n"
                "- the jobs are not already in your list (change the search or filters)\n"
                "- click **Diagnose** to see what the scraper finds on each tab"
            )
        elif "new jobs added" in log:
            st.success("Done. Go to 4 Review & Score to score and approve jobs.")
