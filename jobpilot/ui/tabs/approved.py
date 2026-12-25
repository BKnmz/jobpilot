"""Base CVs: one ready-to-send CV per job title and language (shown under Settings)."""
import streamlit as st

from ... import db, llm, paths
from ..common import run_module, show_path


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
    st.caption("One ready-to-send CV per job title and language. A job that is ready to send gets the matching one.")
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
        help="Preselected: CVs your active searches and jobs ready to send need that are not built yet.",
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
