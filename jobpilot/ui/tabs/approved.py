"""Approved & Applied page: build base CVs, tailor a CV per job, download, mark as applied,
then track the application (status, follow-up reminder, history)."""
import re
from datetime import date

import streamlit as st

from ... import db, languages, llm, paths, plugins
from ..common import esc, heading, intro, link, profile_labels, run_module, show_path


def _base_cv_section(labels: dict[int, str]) -> dict:
    role_cvs = db.get_role_cvs()
    langs = db.get_enabled_languages()
    combos = [(pid, lang) for pid in labels for lang in langs]

    def combo_label(combo: tuple[int, str]) -> str:
        return f"{labels[combo[0]]} {combo[1].upper()}"

    def exists(combo) -> bool:
        rec = role_cvs.get(combo)
        return bool(rec and paths.resolve(rec["cv_path"]).exists())

    st.markdown("#### Base CVs")
    st.caption("One ready-to-send CV per role profile and language. Approved jobs get the matching one.")
    for pid, name in labels.items():
        cols = st.columns([2] + [1] * len(langs))
        cols[0].markdown(f"**{name}**")
        for col, lang in zip(cols[1:], langs):
            if exists((pid, lang)):
                col.success(f"✓ {lang.upper()}")
            else:
                col.error(f"✗ {lang.upper()}")

    with db._connect() as conn:
        needed = {(r[0], r[1]) for r in conn.execute(
            "SELECT DISTINCT role_profile, language FROM searches WHERE active=1 "
            "AND role_profile IS NOT NULL AND language IS NOT NULL").fetchall()}
        needed |= {(r[0], r[1]) for r in conn.execute(
            "SELECT DISTINCT role_profile, language FROM jobs WHERE status='approved' "
            "AND role_profile IS NOT NULL AND language IS NOT NULL").fetchall()}
    default = [c for c in combos if c in needed and not exists(c)]

    selected = st.multiselect(
        "Select CVs to build", options=combos, default=default, format_func=combo_label,
        help="Preselected: CVs your active searches and approved jobs need that are not built yet.",
    )
    provider = llm.active_provider()
    if st.button(f"🔨 Build {len(selected)} base CV(s) with {provider.label}", width="stretch",
                 type="primary", disabled=not selected):
        args = ["--profiles"] + [f"{pid}:{lang}" for pid, lang in selected]
        with st.spinner(f"Writing {len(selected)} base CV(s)..."):
            st.session_state["base_cv_log"] = run_module("jobpilot.pipeline.base_cvs", args, timeout=900)
        st.rerun()

    st.caption("Base CVs are saved in:")
    show_path(paths.BASE_CV_DIR, key="open_base_dir")

    log = st.session_state.get("base_cv_log")
    if log:
        with st.expander("Last base CV build", expanded="ERROR" in log):
            st.code(log)
    return role_cvs


def _cv_cell(job: dict, role_cvs: dict) -> None:
    if job["cv_path"]:
        cv_file = paths.resolve(job["cv_path"])
        kind = "Tailored" if "_tailored" in cv_file.name else "Base CV"
        st.markdown(f"📄 **{kind}** `{cv_file.name}`")
        show_path(cv_file, key=f"open_{job['id']}")
        if cv_file.exists():
            st.download_button(
                "⬇ Download .docx", data=cv_file.read_bytes(), file_name=cv_file.name,
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                key=f"dl_{job['id']}")
        else:
            st.caption("⚠ File is missing — build or tailor it again.")
    elif job.get("role_profile") and job.get("language"):
        if (job["role_profile"], job["language"]) in role_cvs:
            st.caption("Base CV exists but is not attached yet — it is attached when you build or approve.")
        else:
            st.caption("⚠ Base CV for this role and language is not built yet")
    else:
        st.caption("No CV — role or language is not set")


def _md(text) -> str:
    """Escape scraped text for a markdown line, so `*`, `[]()` or `!` show literally."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~$&])", r"\\\1", str(text or ""))


def _parse_date(value) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _toast(message: str) -> None:
    st.toast(message, icon="✅")


def _on_status(job_id: int, key: str) -> None:
    status = st.session_state[key]
    db.set_status(job_id, status)
    _toast(f"Status: {status}")


def _on_follow_up(job_id: int, key: str) -> None:
    value = st.session_state[key]
    try:
        db.set_follow_up(job_id, value)
    except ValueError:
        _toast("That date was not understood")
        return
    _toast(f"Follow-up on {value.isoformat()}" if value else "Reminder cleared")


def _on_note(job_id: int, key: str) -> None:
    if db.add_job_note(job_id, st.session_state[key]):
        _toast("Note saved")


def _history_html(job_id: int) -> str:
    rows = []
    for ev in db.get_job_events(job_id):
        when = (ev["at"] or "")[:10] or "date unknown"
        note = f" — {esc(ev['note'])}" if ev["note"] else ""
        rows.append(f"<div>{esc(when)} · <b>{esc(ev['status'])}</b>{note}</div>")
    return f'<div style="font-size:0.85rem;opacity:0.8">{"".join(rows)}</div>' if rows else ""


def _follow_ups_due() -> None:
    """Applied jobs whose reminder date is today or earlier, with one-click answers."""
    due = db.get_follow_ups_due()
    if not due:
        return
    days = db.get_follow_up_days()
    st.markdown(f"#### Follow-ups due ({len(due)})")
    for job in due:
        info, *buttons = st.columns([4, 2, 1.4, 1.4, 1.6])
        with info:
            st.markdown(f"**{_md(job['title'])}** — {_md(job['company'])}")
            st.caption(f"Follow up since {_md(job['follow_up_on'])}")
        if buttons[0].button(f"Followed up (+{days} days)", key=f"fu_done_{job['id']}", width="stretch"):
            db.postpone_follow_up(job["id"])
            _toast("Next reminder set")
            st.rerun()
        if buttons[1].button("Interview", key=f"fu_int_{job['id']}", width="stretch"):
            db.set_status(job["id"], "interview")
            _toast("Status: interview")
            st.rerun()
        if buttons[2].button("Declined", key=f"fu_dec_{job['id']}", width="stretch"):
            db.set_status(job["id"], "declined")
            _toast("Status: declined")
            st.rerun()
        if buttons[3].button("Clear reminder", key=f"fu_clr_{job['id']}", width="stretch"):
            db.clear_follow_up(job["id"])
            _toast("Reminder cleared")
            st.rerun()
    st.divider()


def _applied_section() -> None:
    """The jobs you applied to: status, follow-up date, note and history, saved as you change them."""
    tracked = db.get_tracked_jobs()
    if not tracked:
        return
    with st.expander(f"Applied ({len(tracked)})", expanded=True):
        for job in tracked:
            jid = job["id"]
            info, track = st.columns([4, 5])
            with info:
                st.markdown(f"**{_md(job['title'])}** — {_md(job['company'])}")
                link(job["source_url"], "View posting")
                if job["cv_path"]:
                    show_path(paths.resolve(job["cv_path"]), key=f"open_applied_{jid}")
            with track:
                sel, when = st.columns(2)
                skey = f"status_{jid}_{job['status']}"
                sel.selectbox("Status", db.TRACKED_STATUSES, index=db.TRACKED_STATUSES.index(job["status"]),
                              key=skey, on_change=_on_status, args=(jid, skey))
                current = _parse_date(job.get("follow_up_on"))
                dkey = f"followup_{jid}_{current}"
                when.date_input("Follow up on", value=current, key=dkey, format="YYYY-MM-DD",
                                on_change=_on_follow_up, args=(jid, dkey))
                events = db.get_job_events(jid)
                nkey = f"note_{jid}_{len(events)}"
                st.text_input("Note", key=nkey, placeholder="Add a short note, press Enter",
                              on_change=_on_note, args=(jid, nkey))
                history = _history_html(jid)
                if history:
                    st.markdown(history, unsafe_allow_html=True)
            st.divider()


def render() -> None:
    heading("5 Approved & Applied")
    intro("Build a CV for each approved job, download it, and mark the job as applied once you have sent it. "
          "Then track the answer here.")
    _follow_ups_due()
    labels = profile_labels()
    if not labels:
        st.warning("Create your role profiles first: 1 Setup → Role profiles. JobPilot can suggest them from your CV.")
        return

    role_cvs = _base_cv_section(labels)
    st.divider()

    jobs = db.get_jobs_by_status("approved")
    st.info(f"**{len(jobs)} approved job(s)**")
    if not jobs:
        st.caption("Approve some jobs in 4 Review & Score.")
        _applied_section()
        return

    log = st.session_state.get("tailor_log")
    if log:
        with st.expander("Last tailoring run", expanded="ERROR" in log):
            st.code(log)

    lang_codes = languages.codes()
    for job in jobs:
        col_info, col_cv, col_action = st.columns([5, 3.5, 2.5])

        with col_info:
            st.markdown(f"**{_md(job['title'])}** — {_md(job['company'])}")
            lang = (job.get("language") or "").upper()
            st.caption(f"{_md(job['location'])}  ·  {_md(labels.get(job.get('role_profile'), '—'))}  ·  {lang or '—'}")
            link(job["source_url"], "View posting")

        with col_cv:
            _cv_cell(job, role_cvs)

        with col_action:
            job_lang = job.get("language") if job.get("language") in lang_codes else languages.DEFAULT_LANGUAGE
            target = st.selectbox("Language", lang_codes, index=lang_codes.index(job_lang),
                                  format_func=lambda c: languages.get(c).native,
                                  key=f"tl_{job['id']}", label_visibility="collapsed")
            if st.button("✨ Tailor CV for this job", key=f"tailor_{job['id']}", width="stretch"):
                with st.spinner("Tailoring CV..."):
                    st.session_state["tailor_log"] = run_module(
                        "jobpilot.pipeline.tailor", ["--job-id", str(job["id"]), "--lang", target],
                        timeout=300)
                st.rerun()
            if st.button("📤 Mark as applied", key=f"applied_{job['id']}", width="stretch"):
                db.set_status(job["id"], "applied")
                st.rerun()

        for action in plugins.job_actions:
            action(job)

        st.divider()
    _applied_section()
