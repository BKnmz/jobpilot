"""Searches tab: the job-board search URLs to open and scrape."""
import streamlit as st

from ... import db, languages, portals
from ..common import flash, forget, heading, intro, kept, profile_labels, show_flash


WEEK_LABEL = "Only jobs posted in the past week"


def _delete_prompt(search: dict, count: int) -> None:
    """Ask whether the jobs this search found should go with it (jobs marked applied always stay)."""
    noun = "job" if count == 1 else "jobs"
    st.warning(f"Also delete the {count} {noun} this search found that you have not applied to?")
    yes, no, cancel, _ = st.columns([1.4, 1.4, 1, 4])
    if yes.button("Yes, delete them", key=f"del_yes_{search['id']}", type="primary"):
        removed = db.delete_unapplied_jobs_of_search(search["id"])
        db.delete_search(search["id"])
        st.session_state.pop("del_search_ask", None)
        flash(f"Deleted the search {search['label']} and {removed} {noun}.", "searches")
        st.rerun()
    if no.button("No, keep the jobs", key=f"del_no_{search['id']}"):
        db.delete_search(search["id"])
        st.session_state.pop("del_search_ask", None)
        flash(f"Deleted the search {search['label']}. Its jobs are kept.", "searches")
        st.rerun()
    if cancel.button("Cancel", key=f"del_cancel_{search['id']}"):
        st.session_state.pop("del_search_ask", None)
        st.rerun()


def _how_to_copy(portal) -> None:
    """A short hint how to get a search URL, with example URLs of the chosen portal per country."""
    st.caption(f"Open {portal.label}, search for your jobs and set the filters, then copy the whole address "
               "from the address bar of your browser and paste it below.")
    if portal.examples:
        with st.expander(f"Example {portal.label} search URLs"):
            for country, example in portal.examples:
                st.caption(country)
                st.code(example, language=None)
            if portal.name == "kariyer":
                st.caption("Kariyer.net often asks to prove you are human. If it does, JobPilot stops and you solve "
                           "it in your own browser.")


def render() -> None:
    heading("2 Searches")
    intro("Paste the link of a job search you made on LinkedIn, Indeed, StepStone, Kariyer.net or InfoJobs, "
          "and pick the role profile it is for.")
    show_flash("searches")
    labels = profile_labels()

    searches = db.get_all_searches()
    if searches:
        st.markdown("#### Configured searches")
        for s in searches:
            cols = st.columns([2, 1.2, 2, 0.8, 3, 1.5, 1, 1, 0.8])
            cols[0].markdown(f"**{s['label']}**")
            known = portals.BY_NAME.get(s["platform"])
            cols[1].caption(known.label if known else (s["platform"] or "").capitalize())
            cols[2].caption(labels.get(s["role_profile"], "—"))
            cols[3].caption(s["language"].upper() if s["language"] else "—")
            url = s["search_url"] or ""
            cols[4].caption(url[:50] + ("…" if len(url) > 50 else ""))
            if known and known.has_past_week:
                week_key = f"week_{s['id']}"
                week = cols[4].toggle(WEEK_LABEL, value=known.is_past_week(url), key=week_key)
                if week != known.is_past_week(url):
                    if db.update_search_url(s["id"], known.with_past_week(url, week)):
                        flash(f"{s['label']}: past-week filter {'on' if week else 'off'}. "
                              "Click Open Browser to open it with the new filter.", "searches")
                    else:
                        st.session_state.pop(week_key, None)
                        flash(f"{s['label']}: the same search with that filter already exists.", "searches")
                    st.rerun()
            cols[5].caption(f"🟢 {s['last_opened_at'][:10]}" if s.get("last_opened_at") else "🔵 New")
            if cols[6].button("✅ On" if s["active"] else "⏸ Off", key=f"toggle_{s['id']}"):
                db.toggle_search(s["id"])
                st.rerun()
            if cols[7].button("↺", key=f"reset_{s['id']}", help="Mark as new (re-open next time)"):
                db.reset_search_opened(s["id"])
                st.rerun()
            if cols[8].button("🗑", key=f"del_{s['id']}"):
                if db.count_unapplied_jobs_of_search(s["id"]):
                    st.session_state["del_search_ask"] = s["id"]
                else:
                    db.delete_search(s["id"])
                st.rerun()
            if st.session_state.get("del_search_ask") == s["id"]:
                _delete_prompt(s, db.count_unapplied_jobs_of_search(s["id"]))
        st.divider()
    else:
        st.info("No searches configured yet. Add one below.")

    st.markdown("#### Add a new search")
    if not labels:
        st.warning("Create your role profiles first: 1 Setup → Role profiles. JobPilot can suggest them from your CV.")
        return

    # Typed input survives validation errors and visits to other pages (see common.kept). After a
    # successful add the counter is bumped, which gives the fields fresh keys and so empties them.
    n = st.session_state.get("add_search_n", 0)
    field = {name: f"add_search_{name}_{n}" for name in ("label", "platform", "role", "lang", "url", "week")}
    with st.container(border=True):
        col_a, col_b, col_c, col_d = st.columns([2, 2, 1.5, 1])
        label_in = kept(col_a.text_input, "Label", field["label"], placeholder="e.g. LinkedIn Analyst Germany")
        platform_in = kept(col_b.selectbox, "Platform", field["platform"], options=list(portals.BY_NAME),
                           format_func=lambda name: portals.BY_NAME[name].label, valid=list(portals.BY_NAME))
        role_in = kept(col_c.selectbox, "Role profile", field["role"], options=list(labels),
                       format_func=lambda pid: labels[pid], valid=list(labels))
        lang_in = kept(col_d.selectbox, "CV language", field["lang"], options=db.get_enabled_languages(),
                       format_func=lambda c: languages.get(c).native, valid=db.get_enabled_languages())
        url_in = kept(st.text_input, "Search URL", field["url"],
                      placeholder="Paste the full search URL from your browser")
        chosen = portals.BY_NAME[platform_in]
        _how_to_copy(chosen)
        week_in = (kept(st.toggle, WEEK_LABEL, field["week"], value=False) if chosen.has_past_week else False)
        if st.button("Add Search", key=f"add_search_btn_{n}", width="stretch"):
            if not url_in.strip():
                st.error("URL cannot be empty.")
            elif not url_in.strip().lower().startswith(("http://", "https://")):
                st.error("The URL must start with http:// or https://")
            elif not label_in.strip():
                st.error("Label cannot be empty.")
            else:
                url = url_in.strip()
                detected = portals.for_url(url)            # the link says which portal it is
                platform = detected.name if detected else platform_in
                if week_in and detected is chosen and chosen.is_search_page(url):
                    url = chosen.with_past_week(url, True)
                db.insert_search(platform=platform, role_profile=role_in,
                                 search_url=url, label=label_in.strip(), language=lang_in)
                flash(f"Added: {label_in.strip()}"
                      + (f" (platform set to {detected.label} from the link)" if detected and detected.name != platform_in else ""),
                      "searches")
                forget(*field.values())
                st.session_state["add_search_n"] = n + 1
                st.rerun()
