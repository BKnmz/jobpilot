"""Stats page: counts per status, and Manage data (delete jobs, start over)."""
import streamlit as st

from ... import db
from ..common import flash, heading, intro, show_flash

_ICONS = {"listed": "📋", "new": "🔵", "scored": "🟡", "approved": "🟢", "rejected": "🔴", "applied": "⭐"}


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


def _manage_data() -> None:
    st.markdown("#### Manage data")
    st.caption("Each action asks once more before anything is deleted.")
    _confirmed_action(
        "rejected", "🗑 Delete rejected jobs",
        "Delete every job you rejected? This cannot be undone.", "Yes, delete rejected jobs",
        lambda: f"Deleted {db.delete_rejected_jobs()} rejected job(s).")
    _confirmed_action(
        "all", "🗑 Delete all jobs",
        "Delete ALL jobs, including approved and applied ones? This cannot be undone.",
        "Yes, delete all jobs", lambda: f"Deleted {db.delete_all_jobs()} job(s).")

    def start_over() -> str:
        db.start_over()
        return "Started over. Your CV, API key, contact details and role profiles were kept."

    _confirmed_action(
        "start_over", "⟲ Start over",
        "Delete all jobs, all searches and all base CV records? Your master CV, API key, "
        "contact details and role profiles are kept. This cannot be undone.",
        "Yes, start over", start_over)


def render() -> None:
    heading("Stats")
    intro("See how many jobs are at each stage, and delete jobs or start over.")
    show_flash("stats")
    data = db.count_by_status()
    with db._connect() as conn:
        cert_total = conn.execute("SELECT COUNT(*) FROM certificates WHERE is_active=1").fetchone()[0]

    if not data:
        st.info("No jobs in the database yet. Use 3 Scrape to fetch some.")
    else:
        col_jobs, col_certs = st.columns(2)
        col_jobs.metric("Total jobs in DB", sum(data.values()))
        col_certs.metric("Active certificates", cert_total)
        st.bar_chart(data)
        for col, (status, count) in zip(st.columns(len(data)), data.items()):
            col.metric(f"{_ICONS.get(status, '⚪')} {status.capitalize()}", count)

    st.divider()
    _manage_data()
