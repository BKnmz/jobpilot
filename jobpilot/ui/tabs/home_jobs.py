"""The job cards of the main page: best first, "Weaker matches", and the titles not read yet."""
import streamlit as st

from ... import db, home_logic, languages, paths, prerank
from ...i18n import later, t, tn
from ...pipeline import score
from .. import common, cv_queue
from ..common import esc, link, md_escape
from . import home_setup

FIRST_CARDS = 5
MORE = 10
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CHECK_NOTE = later("Check your CV before sending.")
OLD_SCORE = later("score from your old CV")


def job_language(job: dict) -> str:
    return job["language"] if job.get("language") in languages.codes() else languages.DEFAULT_LANGUAGE


def shown(key: str, first: int) -> int:
    return st.session_state.get(f"shown_{key}", first)


def show_more_button(key: str, hidden: int, first: int, step: int = MORE) -> None:
    if hidden > 0:
        st.button(t("Show more ({n})", n=hidden), key=f"more_{key}", on_click=st.session_state.__setitem__,
                  args=(f"shown_{key}", shown(key, first) + step), help=t("Shows more of this list."))


def _remember_open(key: str) -> None:
    st.session_state[f"open_{key}"] = st.session_state[key]


def expander(label: str, key: str):
    """An expander that stays as the user left it when the count in its label changes (Streamlit
    would otherwise close it)."""
    return st.expander(label, key=key, expanded=st.session_state.get(f"open_{key}", False),
                       on_change=_remember_open, args=(key,))


# --- actions and their Undo ----------------------------------------------------------

def removed(area: str) -> list[dict]:
    """What was taken out of this list last (one job, or all weaker matches at once), as one job row that
    keeps its place. After its Undo comes the one before. A job that changed elsewhere is forgotten."""
    entries = st.session_state.setdefault("removed", {})
    mine = []
    for job_id, entry in list(entries.items()):
        job = db.get_job(job_id)
        if not job or job["status"] != entry["kind"]:
            del entries[job_id]
        elif entry["area"] == area:
            mine.append(entry)
    last = [e for e in mine if e["step"] == mine[-1]["step"]]
    return [{**last[0]["job"], "removed": last[0]["kind"], "count": len(last), "earlier": len(mine) - len(last)}] \
        if last else []


def _take_out(jobs: list[dict], kind: str, area: str) -> None:
    entries = st.session_state.setdefault("removed", {})
    step = 1 + max((e["step"] for e in entries.values()), default=0)
    for job in jobs:
        if db.set_status(job["id"], kind):
            entries.pop(job["id"], None)            # so that it becomes the last one
            entries[job["id"]] = {"job": job, "kind": kind, "area": area, "step": step}


def reject_button(job: dict, area: str, key: str) -> None:
    st.button(t("Not for me"), key=key, type="tertiary", on_click=_take_out, args=([job], "rejected", area),
              help=t("Hides this job. You can undo it."))


def applied_button(job: dict, area: str, key: str) -> None:
    st.button(t("I applied"), key=key, on_click=_take_out, args=([job], "applied", area),
              help=t("Click after you applied. JobPilot reminds you to follow up in {days} days.",
                     days=db.get_follow_up_days()))


def _undo(job_id: int) -> None:
    entries = st.session_state["removed"]
    step = entries[job_id]["step"]
    for jid in [j for j, e in entries.items() if e["step"] == step]:
        entry = entries.pop(jid)
        if entry["kind"] != "applied":
            db.set_status(jid, entry["job"]["status"])
        elif not db.undo_applied(jid):
            st.toast(t("This can no longer be undone."))


def removed_line(job: dict, area: str) -> None:
    """Where the card was: what happened, and Undo."""
    what = t("Moved to applied") if job["removed"] == "applied" else t("Removed")
    which = md_escape(job["title"]) if job["count"] == 1 else t("{n} jobs", n=job["count"])
    if job["earlier"]:
        which += " · " + tn(job["earlier"], "1 more to undo", "{n} more to undo")
    with st.container(horizontal=True, vertical_alignment="center"):
        st.caption(f"{what}: {which}", width="content")
        st.button(t("Undo"), key=f"undo_{area}_{job['id']}", type="tertiary", on_click=_undo, args=(job["id"],),
                  help=t("Puts the job back where it was."))


def _create_cv(job_id: int, lang: str) -> None:
    db.set_status(job_id, "approved")
    cv_queue.add(job_id, lang)


# --- one job -------------------------------------------------------------------------

def _badge(job: dict) -> str:
    score = job["match_score"]
    if job["status"] == "new" or score is None:
        return '<span class="score-badge score-none">…</span>'
    level = "score-hi" if score >= 7 else "score-mid" if score >= 4 else "score-lo"
    return f'<span class="score-badge {level}">{int(score)}</span>'


def _card_html(job: dict, running: bool, new_after: str, cv: str) -> str:
    reason = job["notes"] or ""
    if job["status"] == "new" or job["match_score"] is None:
        reason = t("scoring...") if running else t("Not scored yet. Find jobs scores it.")
    old = t(OLD_SCORE) if db.has_old_score(job, cv) else ""
    meta = " · ".join(x for x in (job["company"], job["location"], home_logic.age_text(job), old) if x)
    matched, missing = db.job_keywords(job)
    tags = "".join(f'<span class="kw kw-hit">✓ {esc(k)}</span>' for k in matched)
    tags += "".join(f'<span class="kw kw-miss">✗ {esc(k)}</span>' for k in missing)
    new = ' <span class="jp-new">' + esc(t("New")) + "</span>" if home_logic.is_new(job, new_after) else ""
    return (f'<div class="jp-card">{_badge(job)}<div><div class="jp-title">{esc(job["title"])}{new}</div>'
            f'<div class="jp-meta">{esc(meta)}</div><div class="jp-reason">{esc(reason)}</div>{tags}</div></div>')


def download(job: dict, key: str) -> None:
    cv_file = paths.resolve(job["cv_path"])
    if cv_file.exists():
        st.download_button(t("Download CV"), data=cv_file.read_bytes(), file_name=home_logic.cv_download_name(job), mime=DOCX,
                           key=key, on_click="ignore", icon=":material/download:",
                           help=t("Saves the Word file, ready to check and send."))
    else:
        st.caption(t("The CV file is missing."))


def cv_controls(job: dict, state: dict, prefix: str) -> None:
    """"Create CV", "Writing your CV...", "Download CV" or "Try again"."""
    jid, status = job["id"], state.get("state")
    if status in ("queued", "writing"):
        st.markdown(t(":material/hourglass_top: Writing your CV...") if status == "writing"
                    else t(":material/schedule: Waiting to be written..."), width="content")
    elif job["cv_path"] and status != "failed":
        download(job, f"{prefix}dl_{jid}")
    else:
        st.button(t("Try again") if status == "failed" else t("Create CV"), key=f"{prefix}cv_{jid}",
                  on_click=_create_cv, args=(jid, job_language(job)),
                  help=t("The AI writes a CV for this job, based on your own CV."))


def cv_report(job: dict) -> None:
    """What JobPilot corrected in the CV it wrote, and what the user should look at."""
    if not job["cv_path"]:
        return
    found = {kind: md_escape(", ".join(map(str, items))) for kind, items in db.cv_report_of(job).items()}
    if items := found.get("removed"):
        st.caption(t("Taken out, because your CV does not name it: {items}. If it is true, add it to your CV and create "
                     "this CV again.", items=items))
    if items := found.get("restored"):
        st.caption(t("Put back from your CV, because the ad asks for it: {items}.", items=items))
    if items := found.get("check"):
        st.caption(t("Please check: your own CV does not say this: {items}.", items=items))
    if items := found.get("figures"):
        st.caption(t("Figures from your CV that are missing here: {items}.", items=items))


def failure(state: dict) -> None:
    if state.get("state") == "failed":
        st.error(t("Your CV could not be written.") + " " + md_escape(state.get("reason")))


def busy(state: dict) -> bool:
    return state.get("state") in ("queued", "writing")


def _actions(job: dict, state: dict) -> None:
    """The buttons of a job in the list (card or compact row)."""
    jid = job["id"]
    cv_controls(job, state, "")
    if state.get("state") == "ready":
        applied_button(job, "jobs", f"applied_{jid}")
    elif not busy(state):
        reject_button(job, "jobs", f"no_{jid}")
    link(job["source_url"], t("View the ad"))


def _card(job: dict, running: bool, new_after: str, cv: str) -> None:
    state = cv_queue.STATES.get(job["id"], {})
    with st.container(border=True):
        st.markdown(_card_html(job, running, new_after, cv), unsafe_allow_html=True)
        failure(state)
        with st.container(horizontal=True, vertical_alignment="center"):
            _actions(job, state)
        if state.get("state") == "ready":
            st.caption(t(CHECK_NOTE))
            cv_report(job)


def _row(job: dict, new_after: str, cv: str) -> None:
    """A weaker match on one line, with the same actions."""
    state = cv_queue.STATES.get(job["id"], {})
    new = f" :violet-badge[{t('New')}]" if home_logic.is_new(job, new_after) else ""
    old = f" · {t(OLD_SCORE)}" if db.has_old_score(job, cv) else ""
    failure(state)
    with st.container(horizontal=True, vertical_alignment="center", key=f"row_{job['id']}"):
        st.markdown(f"**{int(job['match_score'])}** &nbsp; {md_escape(job['title'])} — "
                    f"{md_escape(job['company'])}{old}{new}")
        _actions(job, state)
    if state.get("state") == "ready":
        st.caption(t(CHECK_NOTE))
        cv_report(job)


# --- the list ------------------------------------------------------------------------

def _listed_rows(jobs: list[dict]) -> None:
    st.markdown("  \n".join(f"{md_escape(j['title'])} — {md_escape(j['company'])}" for j in jobs))


def _limited(jobs: list[dict], limit: int, draw) -> int:
    """Draw up to `limit` jobs, with the Undo lines in their places. Returns how many jobs are left."""
    drawn = 0
    for job in jobs:
        if drawn >= limit:
            break
        if "removed" in job:
            removed_line(job, "jobs")
        else:
            draw(job)
            drawn += 1
    return sum("removed" not in j for j in jobs) - drawn


def _score_again() -> None:
    st.session_state.pop("run_log", None)
    common.start_score_again()


def _old_scores_note(cv: str) -> None:
    """After a CV change: the scores still belong to the old CV."""
    old = db.get_old_scores(cv)
    if not old:
        return
    with st.container(border=True):
        st.markdown(tn(len(old), "You have a new CV. The score of 1 job still belongs to the old one.",
                       "You have a new CV. The scores of {n} jobs still belong to the old one."))
        with st.container(horizontal=True, vertical_alignment="center"):
            st.button(t("Score again"), key="score_again", on_click=_score_again, icon=":material/refresh:",
                      disabled=not home_setup.ai_ready(),
                      help=t("The AI compares these jobs with your new CV, the best {n} first.", n=score.MAX_AGAIN))
            st.button(t("Keep the scores"), key="keep_scores", type="tertiary", on_click=db.keep_old_scores,
                      args=(cv,), help=t("Hides this message, for example after a small correction in your CV."))


def jobs_section(running: bool, read_more) -> None:
    """The cards, best first. `read_more` starts a run that reads the titles not read yet."""
    new_after = db.get_setting("new_after_id")
    cv = db.cv_hash(db.read_cv()) if home_setup.cv_ready() else ""
    if not running:
        _old_scores_note(cv)
    gone = removed("jobs")
    in_writing = [j for j in db.get_jobs_by_status("approved") if j["id"] in cv_queue.STATES]
    scored = db.get_jobs_by_status("scored") + in_writing + [j for j in gone if j["status"] != "new"]
    unscored = db.get_jobs_by_status("new") + [j for j in gone if j["status"] == "new"]
    weak = [j for j in scored if home_logic.is_weak(j)]
    cards = home_logic.order_cards([j for j in scored if not home_logic.is_weak(j)], [], unscored)
    limit = shown("jobs", FIRST_CARDS)
    hidden = _limited(cards, limit, lambda job: _card(job, running, new_after, cv))
    show_more_button("jobs", hidden, FIRST_CARDS)

    if weak:
        count = sum("removed" not in j for j in weak)
        with expander(t("Weaker matches ({n})", n=count), "weaker"):
            rejectable = [j for j in weak if "removed" not in j and j["status"] == "scored"]
            if len(rejectable) > 1:
                st.button(t("Remove all {n}", n=len(rejectable)), key="no_weak", on_click=_take_out,
                          args=(rejectable, "rejected", "jobs"), icon=":material/playlist_remove:",
                          help=t("Hides all weaker matches, also those not shown yet. You can undo it."))
            limit = shown("weak", MORE)
            hidden = _limited(home_logic.order_cards(weak, [], []), limit, lambda job: _row(job, new_after, cv))
            show_more_button("weak", hidden, MORE)

    listed = db.get_unread_listed([s["id"] for s in db.get_active_searches()])      # only these can be read
    if not listed:
        return
    if running:
        st.caption(t("reading... {n} more found", n=len(listed)))
        _listed_rows(listed[:FIRST_CARDS])
    else:
        with st.expander(t("Not read yet"), key="not_read"):
            st.caption(tn(len(listed), "1 job found but not read, so it has no score.",
                          "{n} jobs found but not read, so they have no score."))
            if not prerank.title_matches(listed[0]["prerank"]):
                st.caption(t("Their titles do not contain your job titles, so good matches are less likely."))
            _listed_rows(listed[:30])
            if st.button(t("Read more"), key="read_more", disabled=read_more is None,
                         help=t("Reads the best of these jobs and scores them.")):
                read_more()


def signature() -> tuple:
    """Changes whenever something outside the refreshing part of the page must be redrawn."""
    counts = db.count_by_status()
    return (common.scrape_running(), tuple(sorted((k, v["state"]) for k, v in list(cv_queue.STATES.items()))),
            counts.get("approved", 0), sum(counts.get(s, 0) for s in db.TRACKED_STATUSES))
