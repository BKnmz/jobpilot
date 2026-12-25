"""Stats page: counts per status, the application funnel, and Manage data (delete jobs, start over)."""
import streamlit as st

from ... import applications, db
from ..common import flash, heading, intro, show_flash

_ICONS = {"listed": "📋", "new": "🔵", "scored": "🟡", "approved": "🟢", "rejected": "🔴", "applied": "⭐",
          "interview": "💬", "offer": "🎉", "declined": "❌", "withdrawn": "↩️"}


def _confirmed_action(key: str, label: str, warning: str, confirm_label: str, action) -> None:
    """A button that only runs `action` after a second click on a confirm button.

    `action()` returns the success message shown afterwards."""
    asking = f"manage_ask_{key}"
    if not st.session_state.get(asking):
        if st.button(label, key=f"manage_{key}", width="stretch"):
            st.session_state[asking] = True
            st.rerun()
        return
    st.warning(warning)
    yes, no, _ = st.columns([1.4, 1, 4])
    if yes.button(confirm_label, key=f"manage_yes_{key}", type="primary"):
        st.session_state.pop(asking, None)
        flash(action(), "stats")
        st.rerun()
    if no.button("Cancel", key=f"manage_no_{key}"):
        st.session_state.pop(asking, None)
        st.rerun()


_STAGES = {"scraped": "Found", "approved": "Ready to send", "applied": "Applied", "interview": "Interview",
           "offer": "Offer"}


def _funnel() -> None:
    """Counts and conversion from scraped jobs to approved, applied, interview and offer."""
    counts = db.funnel_counts()
    if not counts["scraped"]:
        return
    st.markdown("#### Application funnel")
    stages = ("scraped", "approved", "applied", "interview", "offer")
    for col, stage in zip(st.columns(len(stages)), stages):
        col.metric(_STAGES[stage], counts[stage])
    rows, previous = [], None
    for stage in stages:
        rows.append({
            "Stage": _STAGES[stage], "Jobs": counts[stage],
            "Of found": f"{counts[stage] / counts['scraped']:.0%}",
            "Of previous stage": "" if previous is None or not previous else f"{counts[stage] / previous:.0%}",
        })
        previous = counts[stage]
    st.dataframe(rows, hide_index=True, width="stretch")


def _save_follow_up_days() -> None:
    days = int(st.session_state["follow_up_days_input"])
    db.set_setting("follow_up_days", str(days))
    st.toast(f"Follow-up reminder: {days} days")


def _follow_up_setting() -> None:
    st.number_input("Follow up after (days)", min_value=1, max_value=365,
                    value=db.get_follow_up_days(), step=1, key="follow_up_days_input",
                    on_change=_save_follow_up_days,
                    help="When you mark a job as applied, JobPilot reminds you after this many days.")


def _manage_data() -> None:
    st.markdown("#### Manage data")
    st.caption("Each action asks once more before anything is deleted.")
    _confirmed_action(
        "rejected", "🗑 Delete the Not for me jobs",
        "Delete every job you marked Not for me? This cannot be undone.", "Yes, delete them",
        lambda: f"Deleted {db.delete_rejected_jobs()} job(s).")
    _confirmed_action(
        "all", "🗑 Delete all jobs",
        "Delete ALL jobs, including those you applied for? This cannot be undone.",
        "Yes, delete all jobs", lambda: f"Deleted {db.delete_all_jobs()} job(s).")

    def start_over() -> str:
        db.start_over()
        return "Started over. Your CV, AI key, contact details and job titles were kept."

    _confirmed_action(
        "start_over", "⟲ Start over",
        "Delete all jobs, all searches and all base CV records? Your CV, AI key, "
        "contact details and job titles are kept. This cannot be undone.",
        "Yes, start over", start_over)


def render() -> None:
    heading("Stats")
    intro("See how many jobs are at each stage and how far they got, and delete jobs or start over.")
    show_flash("stats")
    data = db.count_by_status()
    with db._connect() as conn:
        cert_total = conn.execute("SELECT COUNT(*) FROM certificates WHERE is_active=1").fetchone()[0]

    if not data:
        st.info("No jobs in the database yet. Use Find jobs on the main page to fetch some.")
    else:
        col_jobs, col_certs = st.columns(2)
        col_jobs.metric("Total jobs in DB", sum(data.values()))
        col_certs.metric("Active certificates", cert_total)
        st.bar_chart({applications.status_label(s): n for s, n in data.items()})
        for col, (status, count) in zip(st.columns(len(data)), data.items()):
            col.metric(f"{_ICONS.get(status, '⚪')} {applications.status_label(status)}", count)

    st.divider()
    _funnel()
    _follow_up_setting()
    st.divider()
    _manage_data()
