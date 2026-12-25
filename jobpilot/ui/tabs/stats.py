"""Statistics (counts, funnel, follow-up days) and Your data (folder, delete jobs, start over),
both shown under Settings."""
import streamlit as st

from ... import applications, db, home_logic, launcher, paths
from ...i18n import later, t, tn
from .. import common
from ..common import flash, show_flash


def _confirmed_action(key: str, label: str, explain: str, warning: str, confirm_label: str, action) -> None:
    """A button that only runs `action` after a second click on a confirm button.

    `action()` returns the success message shown afterwards."""
    asking = f"manage_ask_{key}"
    if not st.session_state.get(asking):
        if st.button(label, key=f"manage_{key}", width="stretch", icon=":material/delete:", help=explain):
            st.session_state[asking] = True
            st.rerun()
        return
    st.warning(warning)
    with st.container(horizontal=True):
        if st.button(confirm_label, key=f"manage_yes_{key}", type="primary", help=t("Deletes now.")):
            st.session_state.pop(asking, None)
            flash(action(), "stats")
            st.rerun()
        if st.button(t("Cancel"), key=f"manage_no_{key}", help=t("Deletes nothing.")):
            st.session_state.pop(asking, None)
            st.rerun()


_STAGES = {"scraped": later("Found"), "approved": later("Ready to send"), "applied": later("Applied"),
           "interview": later("Interview"), "offer": later("Offer")}


def _funnel() -> None:
    """Counts and conversion from found jobs to ready to send, applied, interview and offer."""
    counts = db.funnel_counts()
    if not counts["scraped"]:
        return
    st.markdown(t("**From found job to offer**"))
    stages = ("scraped", "approved", "applied", "interview", "offer")
    with st.container(horizontal=True):
        for stage in stages:
            st.metric(t(_STAGES[stage]), counts[stage], width="content")
    rows, previous = [], None
    for stage in stages:
        rows.append({
            t("Stage"): t(_STAGES[stage]), t("Jobs"): counts[stage],
            t("Of found"): f"{counts[stage] / counts['scraped']:.0%}",
            t("Of previous stage"): "" if not previous else f"{counts[stage] / previous:.0%}",
        })
        previous = counts[stage]
    st.dataframe(rows, hide_index=True, width="stretch")


def _save_follow_up_days() -> None:
    days = int(st.session_state["follow_up_days_input"])
    db.set_setting("follow_up_days", str(days))
    st.toast(tn(days, "Follow-up reminder: 1 day", "Follow-up reminder: {n} days"))


def _follow_up_setting() -> None:
    st.number_input(t("Follow up after (days)"), min_value=1, max_value=365,
                    value=db.get_follow_up_days(), step=1, key="follow_up_days_input",
                    on_change=_save_follow_up_days,
                    help=t("When you mark a job as applied, JobPilot reminds you after this many days."))


def render() -> None:
    data = db.count_by_status()
    with db._connect() as conn:
        cert_total = conn.execute("SELECT COUNT(*) FROM certificates WHERE is_active=1").fetchone()[0]

    if not data:
        st.info(t("No jobs yet. Use Find jobs on the main page."))
    else:
        with st.container(horizontal=True):
            st.metric(t("All jobs"), sum(data.values()), width="content")
            if cert_total:
                st.metric(t("Active certificates"), cert_total, width="content")
            for status, count in data.items():
                st.metric(applications.status_label(status), count, width="content")
        st.bar_chart({applications.status_label(s): n for s, n in data.items()})

    _funnel()
    _follow_up_setting()


def render_data() -> None:
    """Where everything JobPilot saves lives, and how to delete it again."""
    show_flash("stats")
    st.markdown(t("Your files are in `{path}`", path=paths.HOME))
    if common.can_open_folders() and st.button(t("Open folder"), key="open_home", icon=":material/folder_open:",
                                               help=t("Shows your data folder.")):
        common.open_folder(paths.HOME)
    if launcher.is_onedrive(paths.HOME):
        st.caption(t("Your data folder is synced by OneDrive; that is fine, but close JobPilot before "
                     "syncing on another PC."))
    st.caption(t("Deleting cannot be undone. JobPilot asks you once more first."))
    _confirmed_action(
        "rejected", t("Delete the Not for me jobs"), t("Removes the jobs you marked Not for me."),
        t("Delete every job you marked Not for me? This cannot be undone."), t("Yes, delete them"),
        lambda: tn(db.delete_rejected_jobs(), "Deleted 1 job.", "Deleted {n} jobs."))
    _confirmed_action(
        "all", t("Delete all jobs"), t("Removes every job from your lists."),
        t("Delete ALL jobs, including those you applied for? This cannot be undone."),
        t("Yes, delete all jobs"), lambda: tn(db.delete_all_jobs(), "Deleted 1 job.", "Deleted {n} jobs."))

    def start_over() -> str:
        db.start_over()
        home_logic.sync_searches()       # job titles and place are kept, so their searches come back
        return t("Started over. Your CV, AI key, contact details and job titles were kept.")

    _confirmed_action(
        "start_over", t("Start over"), t("Removes jobs and searches, keeps your CV and settings."),
        t("Delete all jobs, all searches and the list of base CVs? Your CV, AI key, contact details and "
          "job titles are kept. This cannot be undone."),
        t("Yes, start over"), start_over)
