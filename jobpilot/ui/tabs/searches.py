"""Search links: the job-board search pages JobPilot reads (shown under Settings)."""
import streamlit as st

from ... import db, languages, portals
from ...i18n import later, t, tn
from ..common import flash, forget, kept, md_escape, profile_labels, show_flash

WEEK_LABEL = later("Only jobs posted in the past week")
# Countries of the example links that are not already among the country names of the app.
_EXAMPLE_COUNTRIES = (later("Any country"), later("USA"), later("UK"), later("Your saved jobs"))


def _site_names() -> str:
    return ", ".join(p.label for p in portals.PORTALS)


def _site_of(search: dict) -> str:
    known = portals.BY_NAME.get(search["platform"])
    return known.label if known else (search["platform"] or "").capitalize()


def _delete_prompt(search: dict, count: int) -> None:
    """Ask whether the jobs this search found should go with it (jobs marked applied always stay)."""
    name = md_escape(search["label"])
    st.warning(tn(count, "Also delete the 1 job this search found that you have not applied to? "
                  "This cannot be undone.",
                  "Also delete the {n} jobs this search found that you have not applied to? "
                  "This cannot be undone."))
    with st.container(horizontal=True):
        if st.button(t("Yes, delete them"), key=f"del_yes_{search['id']}", type="primary",
                     help=t("Deletes the search and these jobs.")):
            removed = db.delete_unapplied_jobs_of_search(search["id"])
            db.delete_search(search["id"])
            st.session_state.pop("del_search_ask", None)
            flash(tn(removed, "Deleted the search {name} and 1 job.", "Deleted the search {name} and {n} jobs.",
                     name=name), "searches")
            st.rerun()
        if st.button(t("No, keep the jobs"), key=f"del_no_{search['id']}",
                     help=t("Deletes only the search.")):
            db.delete_search(search["id"])
            st.session_state.pop("del_search_ask", None)
            flash(t("Deleted the search {name}. Its jobs are kept.", name=name), "searches")
            st.rerun()
        if st.button(t("Cancel"), key=f"del_cancel_{search['id']}", help=t("Deletes nothing.")):
            st.session_state.pop("del_search_ask", None)
            st.rerun()


def _search_block(search: dict, labels: dict[int, str]) -> None:
    """One saved search: what it is, on or off, and what can be done with it."""
    sid, url = search["id"], search["search_url"] or ""
    name = md_escape(search["label"])
    known = portals.BY_NAME.get(search["platform"])
    with st.container(border=True):
        st.markdown(f"**{name}**")
        facts = [_site_of(search), labels.get(search["role_profile"], ""), (search["language"] or "").upper(),
                 t("Last opened {date}", date=search["last_opened_at"][:10]) if search.get("last_opened_at")
                 else t("Not opened yet")]
        st.caption(md_escape(" · ".join(filter(None, facts))))
        if search["auto"] == 1:
            st.caption(t("Made from your job titles and place, and made again when you change them."))
        elif search["auto"]:
            st.caption(t("No longer fits your job titles or place. Kept because jobs came from it."))
        short = url[:60].replace("`", "") + ("..." if len(url) > 60 else "")
        st.caption(f"`{short}`")      # as code: shown as typed, not turned into a link

        on = st.toggle(t("Search this"), value=bool(search["active"]), key=f"toggle_{sid}",
                       help=t("Switch off to skip this search."))
        if on != bool(search["active"]):
            db.toggle_search(sid)
            st.rerun()
        # Not for generated searches: they are rebuilt with "past week", so the choice would be lost.
        if known and not search["auto"] and known.with_past_week(url, True):
            week_key = f"week_{sid}"
            week = st.toggle(t(WEEK_LABEL), value=known.is_past_week(url), key=week_key,
                             help=t("Leaves out older job ads."))
            if week != known.is_past_week(url):
                if db.update_search_url(sid, known.with_past_week(url, week)):
                    message = (t("{name}: only the past week, from the next search on.", name=name) if week
                               else t("{name}: all dates, from the next search on.", name=name))
                    flash(message, "searches")
                else:
                    st.session_state.pop(week_key, None)
                    flash(t("{name}: the same search with that filter already exists.", name=name), "searches")
                st.rerun()

        with st.container(horizontal=True):
            if st.button(t("Open again"), key=f"reset_{sid}", icon=":material/refresh:",
                         help=t("Marks the search as not opened, so it opens again next time.")):
                db.reset_search_opened(sid)
                st.rerun()
            # A generated search would come back with the next change, so it can only be switched off.
            if not search["auto"] and st.button(t("Delete"), key=f"del_{sid}", icon=":material/delete:",
                                                help=t("Removes this search. Asks first about its jobs.")):
                if db.count_unapplied_jobs_of_search(sid):
                    st.session_state["del_search_ask"] = sid
                else:
                    db.delete_search(sid)
                st.rerun()
        if st.session_state.get("del_search_ask") == sid:
            _delete_prompt(search, db.count_unapplied_jobs_of_search(sid))


def _how_to_copy() -> None:
    """How to get a search link, with an example for every site and country."""
    with st.expander(t("Example search links")):
        for portal in portals.PORTALS:
            for country, example in portal.examples:
                st.caption(f"{portal.label}: {t(country)}")
                st.code(example, language=None, wrap_lines=True)
        st.caption(t("Kariyer.net often asks to prove you are human. If it does, JobPilot stops and you solve "
                     "it in your own browser."))


def _add_form(labels: dict[int, str]) -> None:
    # Typed input survives validation errors and visits to other pages (see common.kept). After a
    # successful add the counter is bumped, which gives the fields fresh keys and so empties them.
    n = st.session_state.get("add_search_n", 0)
    field = {name: f"add_search_{name}_{n}" for name in ("label", "role", "lang", "url", "week")}
    with st.container(border=True):
        url = kept(st.text_input, t("Search link"), field["url"],
                   placeholder=t("Paste the address of your search results"),
                   help=t("The address of a results page on one of the supported sites.")).strip()
        role = kept(st.selectbox, t("Job title"), field["role"], options=list(labels),
                    format_func=lambda pid: labels[pid], valid=list(labels),
                    help=t("Jobs from this search belong to this job title."))
        lang = kept(st.selectbox, t("CV language"), field["lang"], options=db.get_enabled_languages(),
                    format_func=lambda c: languages.get(c).native, valid=db.get_enabled_languages(),
                    help=t("The language of the CVs for these jobs."))
        label = kept(st.text_input, t("Name (optional)"), field["label"],
                     placeholder=t("e.g. LinkedIn Planner"),
                     help=t("A name to recognise this search. Left empty: site and job title."))
        site = portals.for_url(url)
        week = False
        if site is None or site.with_past_week(url, True):
            week = kept(st.toggle, t(WEEK_LABEL), field["week"], value=False, help=t("Leaves out older job ads."))
        if st.button(t("Add search"), key=f"add_search_btn_{n}", width="stretch", icon=":material/add:",
                     help=t("Saves this link. It is used the next time you click Find jobs.")):
            if not url:
                st.error(t("Paste the link of your search first."))
            elif not url.lower().startswith(("http://", "https://")):
                st.error(t("The link must start with http:// or https://"))
            elif site is None or not site.is_search_page(url):
                st.error(t("This is not a search results page JobPilot can read. Search on one of these sites "
                           "and copy the address of the results: {sites}.", sites=_site_names()))
            else:
                if week and site.with_past_week(url, True):
                    url = site.with_past_week(url, True)
                if any(s["search_url"] == url for s in db.get_all_searches()):
                    st.error(t("This link is already in your list."))
                    return
                name = label.strip() or f"{site.label} {labels[role]}"
                db.insert_search(platform=site.name, role_profile=role, search_url=url, label=name, language=lang)
                flash(t("Added: {name}", name=md_escape(name)), "searches")
                forget(*field.values())
                st.session_state["add_search_n"] = n + 1
                st.rerun()


def render() -> None:
    st.caption(t("JobPilot makes search links from your job titles and place. You can add your own: search "
                 "on {sites}, then paste the address of the results here.", sites=_site_names()))
    show_flash("searches")
    titles = {p["id"]: p["name"] for p in db.get_role_profiles(active_only=False)}
    for search in db.get_all_searches():
        _search_block(search, titles)
    if not db.get_all_searches():
        st.info(t("No search links yet."))

    st.markdown(t("**Add your own search link**"))
    labels = profile_labels()
    if not labels:
        st.warning(t("Add a job title on the main page first."))
        return
    _add_form(labels)
    _how_to_copy()
