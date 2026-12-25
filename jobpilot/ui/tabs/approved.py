"""Base CVs: one ready-to-send CV per job title and language (shown under Settings)."""
import streamlit as st

from ... import db, llm, paths
from ...i18n import t, tn
from ..common import md_escape, run_module, show_path


def _base_cv_section(labels: dict[int, str]) -> dict:
    role_cvs = db.get_role_cvs()
    langs = db.get_enabled_languages()
    combos = [(pid, lang) for pid in labels for lang in langs]

    def combo_label(combo: tuple[int, str]) -> str:
        return f"{labels[combo[0]]} {combo[1].upper()}"

    def exists(combo) -> bool:
        rec = role_cvs.get(combo)
        return bool(rec and paths.resolve(rec["cv_path"]).exists())

    st.caption(t("One ready-to-send CV per job title and language. A job that is ready to send gets the "
                 "matching one. A green tick means the CV is written."))
    for pid, name in labels.items():
        marks = " ".join(f":green[:material/check:] {lang.upper()}" if exists((pid, lang))
                         else f":red[:material/close:] {lang.upper()}" for lang in langs)
        st.markdown(f"**{md_escape(name)}** &nbsp; {marks}")

    with db._connect() as conn:
        needed = {(r[0], r[1]) for r in conn.execute(
            "SELECT DISTINCT role_profile, language FROM searches WHERE active=1 "
            "AND role_profile IS NOT NULL AND language IS NOT NULL").fetchall()}
        needed |= {(r[0], r[1]) for r in conn.execute(
            "SELECT DISTINCT role_profile, language FROM jobs WHERE status='approved' "
            "AND role_profile IS NOT NULL AND language IS NOT NULL").fetchall()}
    default = [c for c in combos if c in needed and not exists(c)]

    selected = st.multiselect(
        t("CVs to write"), options=combos, default=default, format_func=combo_label,
        placeholder=t("Choose CVs"),
        help=t("Already chosen: CVs your searches and jobs ready to send need and do not have yet."))
    provider = llm.active_provider()
    if st.button(tn(len(selected), "Write 1 base CV with {name}", "Write {n} base CVs with {name}",
                    name=provider.label),
                 width="stretch", disabled=not selected, icon=":material/edit_document:",
                 help=t("The AI writes the chosen CVs from your CV.")):
        args = ["--profiles"] + [f"{pid}:{lang}" for pid, lang in selected]
        with st.spinner(t("Writing your CVs...")):
            st.session_state["base_cv_log"] = run_module("jobpilot.pipeline.base_cvs", args, timeout=900)
        st.rerun()

    st.caption(t("Base CVs are saved in:"))
    show_path(paths.BASE_CV_DIR, key="open_base_dir")

    log = st.session_state.get("base_cv_log")
    if log:
        with st.expander(t("Report of the last run"), expanded="ERROR" in log):
            st.code(log, wrap_lines=True)
    return role_cvs
