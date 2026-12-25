"""My applications: follow-ups due, jobs ready to send, the table of jobs applied for, and the export."""
import streamlit as st

from ... import applications, db, export_xlsx, paths, plugins
from ...i18n import later, t, tn
from .. import cv_queue
from ..common import can_open_folders, link, md_escape, open_folder
from . import home_jobs
from .home_jobs import CHECK_NOTE

FIRST = 5
_ANSWER_HELP = {"interview": later("They invited you: sets the status to Interview."),
                "declined": later("They said no: sets the status to Declined.")}
_FOLDER_HELP = later("Opens the folder with this CV.")


def _follow_ups(rows: list[dict]) -> None:
    """One-click answers for the reminders that are due."""
    due = [r for r in rows if r["due"]]
    if not due:
        return
    days = db.get_follow_up_days()
    st.markdown("**" + t("Follow-ups due ({n})", n=len(due)) + "**")
    limit = home_jobs.shown("due", FIRST)
    for row in due[:limit]:
        with st.container(border=True):
            st.markdown(f"**{md_escape(row['title'])}** — {md_escape(row['company'])} "
                        + t("(since {date})", date=row["follow_up_on"].isoformat()))
            with st.container(horizontal=True):
                jid = row["id"]
                st.button(t("Followed up (+{days} days)", days=days), key=f"fu_done_{jid}", on_click=db.postpone_follow_up,
                          args=(jid,), help=t("You asked the company. JobPilot reminds you again in {days} days.",
                                                days=days))
                for status in ("interview", "declined"):
                    st.button(applications.status_label(status), key=f"fu_{status}_{jid}", on_click=db.set_status,
                              args=(jid, status), help=t(_ANSWER_HELP[status]))
                st.button(t("Clear reminder"), key=f"fu_clr_{jid}", on_click=db.clear_follow_up, args=(jid,),
                          help=t("No more reminders for this job. It stays in the table."))
    home_jobs.show_more_button("due", len(due) - limit, FIRST)


def _ready_card(job: dict) -> None:
    jid = job["id"]
    state = cv_queue.STATES.get(jid, {})
    with st.container(border=True):
        st.markdown(f"**{md_escape(job['title'])}** — {md_escape(job['company'])}")
        home_jobs.failure(state)
        with st.container(horizontal=True, vertical_alignment="center"):
            home_jobs.cv_controls(job, state, "app_")
            if job["cv_path"] and can_open_folders():
                if st.button(t("Open folder"), key=f"app_open_{jid}", help=t(_FOLDER_HELP)):
                    if not open_folder(paths.resolve(job["cv_path"])):
                        st.warning(t("That folder does not exist."))
            if not home_jobs.busy(state):
                home_jobs.applied_button(job, "ready", f"app_applied_{jid}")
                home_jobs.reject_button(job, "ready", f"app_no_{jid}")
            link(job["source_url"], t("View the ad"))
        for action in plugins.job_actions:
            action(job)


def _ready(jobs: list[dict], gone: list[dict]) -> None:
    if not jobs and not gone:
        return
    st.markdown(t("**Ready to send**"))
    order = [j["id"] for j in st.session_state.get("ready_seen", [])]
    st.session_state["ready_seen"] = jobs + gone
    # an Undo line stays where its card was
    rows = sorted(jobs, key=lambda j: j["id"] not in order)
    for job in gone:
        rows.insert(order.index(job["id"]) if job["id"] in order else 0, job)
    limit, drawn = home_jobs.shown("ready", FIRST), 0
    for job in rows:
        if drawn >= limit:
            break
        if "removed" in job:
            home_jobs.removed_line(job, "ready")
        else:
            _ready_card(job)
            drawn += 1
    home_jobs.show_more_button("ready", len(jobs) - drawn, FIRST)


def _save_table(key: str, ids: list[int]) -> None:
    applications.save_edits(ids, st.session_state[key]["edited_rows"])
    st.session_state["table_saves"] = st.session_state.get("table_saves", 0) + 1     # a fresh table
    st.toast(t("Saved"))


def _table(rows: list[dict]) -> None:
    rows = applications.keep_order(st.session_state.get("table_order", []), rows)
    ids = [r["id"] for r in rows]
    st.session_state["table_order"] = ids
    key = f"table_{st.session_state.get('table_saves', 0)}_{hash(tuple(ids))}"
    columns = st.column_config
    st.data_editor(
        rows, key=key, hide_index=True, on_change=_save_table, args=(key, ids), placeholder="-",
        column_order=("title", "company", "status", "applied_on", "follow_up_on", "note", "link"),
        disabled=("title", "company", "applied_on", "link"),
        column_config={                                     # pixel widths: all seven fit the page
            "title": columns.TextColumn(t("Job title"), width=125),
            "company": columns.TextColumn(t("Company"), width=100),
            "status": columns.SelectboxColumn(
                t("Status"), options=[applications.status_label(s) for s in db.TRACKED_STATUSES], required=True,
                width=102, help=t("Where your application stands.")),
            "applied_on": columns.DateColumn(t("Applied"), format=t("D MMM"), width=76),
            "follow_up_on": columns.DateColumn(t("Follow up"), format=t("D MMM"), width=108,
                                               help=t("On this day JobPilot reminds you to ask the company.")),
            "note": columns.TextColumn(t("Latest note"), width=102),
            "link": columns.LinkColumn(t("Ad"), display_text=t("Open"), width=57),
        })
    st.caption(t("Double-click a status, date or note to change it. It is saved at once."))


def _details(rows: list[dict]) -> None:
    """History and CV of one job applied for."""
    with st.expander(t("History and CV of one job"), key="history", on_change="rerun"):
        names = {r["id"]: f"{r['title']} — {r['company']}" for r in rows}
        job_id = st.selectbox(t("Job"), list(names), format_func=names.get, key="history_job",
                              help=t("Shows what happened with this application."))
        job = db.get_job(job_id)
        st.markdown("  \n".join(
            f"{(e['at'] or '')[:10] or t('date unknown')} · {applications.status_label(e['status'])}"
            + (f" — {md_escape(e['note'])}" if e["note"] else "")
            for e in applications.history(job_id)))
        if job["cv_path"]:
            with st.container(horizontal=True):
                home_jobs.download(job, f"hist_dl_{job_id}")
                if can_open_folders() and st.button(t("Open folder"), key=f"hist_open_{job_id}",
                                                      help=t(_FOLDER_HELP)):
                    open_folder(paths.resolve(job["cv_path"]))


def applications_section() -> None:
    ready = applications.ready_jobs()
    rows = applications.applied_rows()
    gone = home_jobs.removed("ready")
    due = sum(r["due"] for r in rows)
    label = t("My applications ({n})", n=len(ready) + len(rows))
    if due:
        label += f" · :orange[{tn(due, '1 follow-up due', '{n} follow-ups due')}]"
    if due and "opened_for_due" not in st.session_state:       # open by itself, once
        st.session_state["opened_for_due"] = True
        st.session_state["open_my_applications"] = True
    with home_jobs.expander(label, "my_applications"):
        if not ready and not rows and not gone:
            st.caption(t("Nothing here yet. Jobs you create a CV for show up here."))
            return
        st.caption(t(CHECK_NOTE))
        _follow_ups(rows)
        _ready(ready, gone)
        if rows:
            st.markdown(t("**Applied**"))
        if ready or rows:
            st.download_button(t("Export to Excel"), data=export_xlsx.build, file_name=export_xlsx.file_name(),
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               key="export", on_click="ignore", icon=":material/table_view:",
                               help=t("Saves all jobs in this section, with status, dates and notes."))
        if rows:
            _table(rows)
            _details(rows)
