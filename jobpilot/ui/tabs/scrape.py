"""Scrape tab: open the browser with your searches, then read the open tabs."""

import streamlit as st

from ... import db, languages, linkedin, llm, stopflag
from .. import common
from ..common import flash, forget, heading, intro, kept, md_escape, run_module, show_flash, start_module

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


def _add_messages(added: dict) -> None:
    """Message for a finished 'add the job from my open tab(s)' / 'add by link' run."""
    if added["added"]:
        st.success(f"Added {added['added']} job(s). They are scored the next time you click Find jobs.")
    elif added["known"]:
        st.info("That job is already in your list.")
    elif added["not_a_job"]:
        st.warning("The AI found no single job posting on that page (a list of jobs or another kind of page). "
                   "Open the page of one job and try again.")
    elif not added["tabs"]:
        st.warning("No open tab with a job page was found. Open the job page in the JobPilot browser first. "
                   "Pages of LinkedIn, Indeed, StepStone, Kariyer.net and InfoJobs are read by "
                   "**Find jobs**, not by this button.")
    else:
        st.warning("The page could not be read. Check the log above (your AI key under Settings, or a security "
                   "check in the tab), or paste the text of the job instead.")


def _result_messages(log: str) -> None:
    """One clear message per finished run. Success only when at least one job was read."""
    result = common.scrape_result(log)
    added = common.add_result(log)
    if added is not None:
        _add_messages(added)
    elif "is showing a security check" in log:
        portal = log.split("is showing a security check")[0].strip().splitlines()[-1].strip()
        st.warning(
            f"{portal} showed a captcha or an access-denied page, so the scrape was stopped on purpose. "
            f"Open the {portal} tab in your browser, solve it yourself, then scrape again later."
        )
    elif "LinkedIn is asking for a login or security check" in log:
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
            "- the tab shows a search with results (LinkedIn, Indeed, StepStone, Kariyer.net or InfoJobs)\n"
            "- the tab is not on a login or security page\n"
            "- the jobs are not already in your list (change the search or filters)\n"
            "- click **Diagnose** to see what the scraper finds on each tab"
        )


def _paste_job(running: bool, lang: str) -> None:
    """Form: a link and/or the text of one job. With text, the AI reads it here; with only a link, the
    browser opens the page (needs the JobPilot browser)."""
    n = st.session_state.get("paste_job_n", 0)
    st.markdown("**Paste a job**")
    url_in = kept(st.text_input, "Link of the job (optional)", f"paste_url_{n}", placeholder="https://...",
                  help="With only a link, JobPilot opens the page in its browser and reads it.")
    text_in = kept(st.text_area, "Text of the job posting", f"paste_text_{n}", height=160,
                   placeholder="Paste the whole posting here. Needed when the site cannot be opened by JobPilot.",
                   help="The AI finds the title, the company and the description in it.")
    if not st.button("Add this job", key=f"paste_btn_{n}", disabled=running, width="stretch",
                     help="Adds the job to your list. It gets its score the next time you click Find jobs."):
        return
    url, text = url_in.strip(), text_in.strip()
    if not url and not text:
        st.error("Paste the link of the job, or its text.")
    elif url and not url.lower().startswith(("http://", "https://")):
        st.error("The link must start with http:// or https://")
    elif text:
        from ...portals import generic
        try:
            with st.spinner("Reading the job with the AI ..."):
                status, job = generic.add_from_text(url, text, language=lang)
        except llm.LLMError as exc:
            st.error(f"The AI could not read the job: {exc}")
            return
        except Exception as exc:                      # a provider or network problem: say it, do not crash the page
            st.error(f"The AI could not read the job: {str(exc).splitlines()[0][:200]}")
            return
        if status == "added":
            flash(f"Added: {md_escape(job['title'])}" + (f" at {md_escape(job['company'])}" if job["company"] else "")
                  + ". It is scored the next time you click Find jobs.", "scrape")
            forget(f"paste_url_{n}", f"paste_text_{n}")
            st.session_state["paste_job_n"] = n + 1
            st.rerun()
        elif status == "known":
            st.info("That job is already in your list.")
        elif status == "not_a_job":
            st.warning("The AI found no single job posting in that text. Paste the text of one job.")
        else:
            st.error("The text is too short to be a job posting.")
    elif not common.browser_running():
        st.error("No browser is open. Click **Open the browser** so JobPilot can open the link, "
                 "or paste the text of the job as well.")
    else:
        st.session_state.pop("scrape_log", None)
        common.start_scrape(["--add-url", url, "--lang", lang])
        st.rerun()


MAX_TABS = 5


def _tab_offer(running: bool, lang: str) -> None:
    """The tabs found by the button, each with an unticked checkbox. Nothing is sent to the AI until the user
    ticks tabs and clicks 'Read the selected tabs'."""
    offer = st.session_state.get("tab_offer")
    if offer is None:
        return
    if not offer:
        st.info("No open tab to offer. Open the job page in the JobPilot browser first. Pages of "
                "LinkedIn, Indeed, StepStone, Kariyer.net and InfoJobs are read by **Find jobs**; "
                "mail, bank and account pages are never offered.")
        return
    st.caption(f"Tick the tabs that show ONE job (at most {MAX_TABS}). Only the ticked tabs are read and their text "
               "is sent to your AI provider.")
    picked = []
    for i, tab in enumerate(offer):
        if st.checkbox(f"{md_escape(tab['title'] or '(no title)')}  ·  {md_escape(tab['host'])}", value=False,
                       key=f"tab_pick_{i}_{abs(hash(tab['url'])) % 10**8}",
                       help="Tick it when this tab shows one job."):
            picked.append(tab["url"])
    col_read, col_cancel = st.columns([3, 1])
    if col_read.button("Read the selected tabs", key="read_tabs", width="stretch", disabled=running,
                       help="Reads only the ticked tabs and adds their jobs to your list."):
        if not picked:
            st.warning("Tick at least one tab first.")
        elif len(picked) > MAX_TABS:
            st.error(f"Tick at most {MAX_TABS} tabs at a time.")
        else:
            st.session_state.pop("tab_offer", None)
            args = ["--add-open-pages", "--lang", lang]
            for url in picked:
                args += ["--tab-url", url]
            common.start_scrape(args)
            st.rerun()
    if col_cancel.button("Cancel", key="cancel_tabs", width="stretch", help="Closes this list. Nothing is read."):
        st.session_state.pop("tab_offer", None)
        st.rerun()


def _add_any_job(running: bool) -> None:
    """Part 3: jobs from sites JobPilot has no reader for, read by the AI."""
    st.markdown("""
    <div class="step-box" style="margin-top:14px">
      <div class="step-num">Part 3</div>
      <div class="step-title">Add a job from any website</div>
      <div class="step-desc">For a company career page or a small job board: open the job in the JobPilot browser and click the button, or paste the job here. The AI reads the title, company and description.</div>
    </div>
    """, unsafe_allow_html=True)
    add_job_controls(running)


def add_job_controls(running: bool) -> None:
    """The open-tab picker and the paste form (also shown on the main page)."""
    langs = db.get_enabled_languages()
    lang = kept(st.selectbox, "CV language for these jobs", "addjob_lang", options=langs,
                format_func=lambda code: languages.get(code).native, valid=langs,
                help="The language JobPilot writes your CV in for these jobs.")
    if st.button("➕ Add the job from my open tab(s)", width="stretch", disabled=running, key="add_open_tabs",
                 help="Shows the open tabs that are not LinkedIn, Indeed, StepStone, Kariyer.net or InfoJobs pages "
                      "(and not mail, bank or account pages). You pick the tabs; only those are read. "
                      "Needs the JobPilot browser."):
        st.session_state.pop("scrape_log", None)
        with st.spinner("Looking at the open tabs ..."):
            st.session_state["tab_offer"] = common.list_candidate_tabs()
    _tab_offer(running, lang)
    _paste_job(running, lang)


def render() -> None:
    heading("3 Scrape")
    show_flash("scrape")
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
      <div class="step-desc">JobPilot lists the jobs of each LinkedIn, Indeed, Kariyer.net and InfoJobs search first, ranks them without AI, and reads the full description of the best ones only.</div>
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

    _add_any_job(running)
