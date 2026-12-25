"""Add a job yourself: from an open browser tab, a link or pasted text (part of the main page)."""
import streamlit as st

from ... import browser, db, languages, llm
from ...i18n import t, tn
from .. import common
from ..common import flash, forget, kept, md_escape


def _add_messages(added: dict) -> None:
    """Message for a finished 'add the job from my open tab(s)' / 'add by link' run."""
    if added["added"]:
        st.success(tn(added["added"], "1 job added. It is scored the next time you click Find jobs.",
                      "{n} jobs added. They are scored the next time you click Find jobs."))
    elif added["known"]:
        st.info(t("That job is already in your list."))
    elif added["not_a_job"]:
        st.warning(t("The AI found no single job posting on that page (a list of jobs or another kind of page). "
                   "Open the page of one job and try again."))
    elif not added["tabs"]:
        st.warning(t("No open tab with a job page was found. Open the job page in the browser first. "
                   "Pages of LinkedIn, Indeed, StepStone, Kariyer.net and InfoJobs are read by "
                   "**Find jobs**, not by this button."))
    else:
        st.warning(t("The page could not be read. Look for a security check in the tab and check your AI under "
                     "Settings, or paste the text of the job instead."))


def _paste_job(running: bool, lang: str) -> None:
    """Form: a link and/or the text of one job. With text, the AI reads it here; with only a link, the
    browser opens the page (needs the JobPilot browser)."""
    n = st.session_state.get("paste_job_n", 0)
    st.markdown(t("**Paste a job**"))
    url_in = kept(st.text_input, t("Link of the job (optional)"), f"paste_url_{n}", placeholder="https://...",
                  help=t("With only a link, JobPilot opens the page in the browser and reads it."))
    text_in = kept(st.text_area, t("Text of the job posting"), f"paste_text_{n}", height=160,
                   placeholder=t("Paste the whole posting here. Needed when the site cannot be opened by JobPilot."),
                   help=t("The AI finds the title, the company and the description in it."))
    if not st.button(t("Add this job"), key=f"paste_btn_{n}", disabled=running, width="stretch",
                     help=t("Adds the job to your list. It gets its score the next time you click Find jobs.")):
        return
    url, text = url_in.strip(), text_in.strip()
    if not url and not text:
        st.error(t("Paste the link of the job, or its text."))
    elif url and not url.lower().startswith(("http://", "https://")):
        st.error(t("The link must start with http:// or https://"))
    elif text:
        from ...portals import generic
        try:
            with st.spinner(t("Reading the job with the AI ...")):
                status, job = generic.add_from_text(url, text, language=lang)
        except llm.LLMError as exc:
            st.error(t("The AI could not read the job: {error}", error=exc))
            return
        except Exception as exc:                      # a provider or network problem: say it, do not crash the page
            st.error(t("The AI could not read the job: {error}", error=str(exc).splitlines()[0][:200]))
            return
        if status == "added":
            name = " — ".join(md_escape(x) for x in (job["title"], job["company"]) if x)
            flash(t("Added: {job}. It is scored the next time you click Find jobs.", job=name), "scrape")
            forget(f"paste_url_{n}", f"paste_text_{n}")
            st.session_state["paste_job_n"] = n + 1
            st.rerun()
        elif status == "known":
            st.info(t("That job is already in your list."))
        elif status == "not_a_job":
            st.warning(t("The AI found no single job posting in that text. Paste the text of one job."))
        else:
            st.error(t("The text is too short to be a job posting."))
    elif not common.browser_running():
        st.error(t("JobPilot cannot reach your browser. Open it, or paste the text of the job as well.")
                 if browser.own_window() else
                 t("No browser is open. Click **Open the browser** so JobPilot can open the link, "
                   "or paste the text of the job as well."))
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
        st.info(t("No open tab to offer. Open the job page in the browser first. Pages of "
                "LinkedIn, Indeed, StepStone, Kariyer.net and InfoJobs are read by **Find jobs**; "
                "mail, bank and account pages are never offered."))
        return
    st.caption(t("Tick the tabs that show ONE job (at most {n}). Only the ticked tabs are read and their text "
                 "is sent to your AI.", n=MAX_TABS))
    picked = []
    for i, tab in enumerate(offer):
        if st.checkbox(f"{md_escape(tab['title'] or t('(no title)'))}  ·  {md_escape(tab['host'])}", value=False,
                       key=f"tab_pick_{i}_{abs(hash(tab['url'])) % 10**8}",
                       help=t("Tick it when this tab shows one job.")):
            picked.append(tab["url"])
    col_read, col_cancel = st.columns([3, 1])
    if col_read.button(t("Read the selected tabs"), key="read_tabs", width="stretch", disabled=running,
                       help=t("Reads only the ticked tabs and adds their jobs to your list.")):
        if not picked:
            st.warning(t("Tick at least one tab first."))
        elif len(picked) > MAX_TABS:
            st.error(t("Tick at most {n} tabs at a time.", n=MAX_TABS))
        else:
            st.session_state.pop("tab_offer", None)
            args = ["--add-open-pages", "--lang", lang]
            for url in picked:
                args += ["--tab-url", url]
            common.start_scrape(args)
            st.rerun()
    if col_cancel.button(t("Cancel"), key="cancel_tabs", width="stretch", help=t("Closes this list. Nothing is read.")):
        st.session_state.pop("tab_offer", None)
        st.rerun()


def add_job_controls(running: bool) -> None:
    """The open-tab picker and the paste form (also shown on the main page)."""
    langs = db.get_enabled_languages()
    lang = kept(st.selectbox, t("CV language for these jobs"), "addjob_lang", options=langs,
                format_func=lambda code: languages.get(code).native, valid=langs,
                help=t("The language JobPilot writes your CV in for these jobs."))
    if st.button(t("➕ Add the job from my open tab(s)"), width="stretch", disabled=running, key="add_open_tabs",
                 help=t("Shows the open tabs that are not LinkedIn, Indeed, StepStone, Kariyer.net or InfoJobs pages "
                      "(and not mail, bank or account pages). You pick the tabs; only those are read.")):
        st.session_state.pop("scrape_log", None)
        with st.spinner(t("Looking at the open tabs ...")):
            try:
                st.session_state["tab_offer"] = common.list_candidate_tabs()
            except browser.BrowserError:
                st.session_state.pop("tab_offer", None)
                st.warning(t("Your browser did not let JobPilot connect. Start again and click **Allow** when it asks."))
    _tab_offer(running, lang)
    _paste_job(running, lang)
