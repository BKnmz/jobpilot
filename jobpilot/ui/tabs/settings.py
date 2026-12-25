"""Setup tab (step 1): AI key and models, contact details, master CV, languages, role profiles."""
import os
from urllib.parse import urlparse

import streamlit as st

from ... import cv_import, db, home_logic, languages, launcher, llm, paths
from .. import common
from ..common import cv_is_unchanged_sample, flash, forget, heading, intro, kept, show_flash

_CONTACT_LABELS = {
    "full_name": ("Full name", "First and last name"),
    "email": ("Email", "Your email address"),
    "phone": ("Phone", "With country code"),
    "location": ("Location", "City, country"),
    "linkedin_url": ("LinkedIn", "Your profile link"),
    "website": ("Website (optional)", "Your website"),
}


def _files_section() -> None:
    """Where everything JobPilot saves lives, and where to delete it again."""
    col_path, col_open = st.columns([5, 1], vertical_alignment="center")
    col_path.markdown(f"Your files are in `{paths.HOME}`")
    if common.can_open_folders() and col_open.button("📂 Open", key="open_home", width="stretch"):
        common.open_folder(paths.HOME)
    if launcher.is_onedrive(paths.HOME):
        st.caption("Your data folder is synced by OneDrive; that is fine, but close JobPilot before "
                   "syncing on another PC.")
    if "stats" in common.PAGES:
        st.page_link(common.PAGES["stats"], label="Delete jobs or start over: Stats → Manage data")


_PICKER_LABELS = {"gemini": "Google Gemini (recommended, free key)"}
_COMPAT_KEYS = ("OPENAI_COMPAT_BASE_URL", "OPENAI_COMPAT_API_KEY", "OPENAI_COMPAT_PRESET")


def _key_form(provider: llm.Provider) -> None:
    """Key field for a provider that only needs an API key (Gemini and most add-ons)."""
    current = provider.api_key()
    with st.container(border=True):
        st.caption(f"{provider.label} — get a key at {provider.key_url}. {provider.key_hint}")
        key_field = f"api_key_{provider.name}"
        new_key = kept(st.text_input, "AI key", key_field, value=current, type="password")
        if st.button(f"💾 Save {provider.label} key", key=f"save_key_{provider.name}", width="stretch"):
            paths.save_env_value(provider.env_key, new_key.strip())
            forget(key_field)
            st.session_state.pop("model_list", None)
            flash("Key saved to the .env file in your data folder.", "settings")
            st.rerun()


def _compat_form(provider: llm.OpenAICompatibleProvider) -> None:
    """Service, address and key for any OpenAI-compatible server. Each service keeps its own
    fields, so typing in one and switching to another does not mix them up."""
    presets = llm.PRESETS
    names = list(presets)
    saved_url = provider.base_url()
    saved_preset = os.environ.get(provider.preset_env, "")
    saved_preset = saved_preset if saved_preset in presets else ("custom" if saved_url else "openai")
    with st.container(border=True):
        choice = kept(st.selectbox, "Service", "oc_preset", options=names, index=names.index(saved_preset),
                      format_func=lambda k: presets[k]["label"], valid=names)
        preset = presets[choice]
        same = choice == saved_preset
        url = kept(st.text_input, "Server address (base URL)", f"oc_url_{choice}",
                   value=(saved_url if same and saved_url else preset["base_url"]), placeholder="The address from your AI service, ending in /v1")
        key = ""
        if preset["needs_key"] or choice == "custom":
            key = kept(st.text_input, "AI key" + ("" if preset["needs_key"] else " (optional)"),
                       f"oc_key_{choice}", value=provider.api_key() if same else "", type="password")
            if preset["key_url"]:
                st.link_button("Get a key", preset["key_url"])
        if not preset["needs_key"] and choice != "custom":
            st.caption(f"Runs on your PC, no key needed. Start it first ({preset['key_url']}), then save.")
            st.info("Local models need at least 7B parameters and a context of 8k tokens or more; "
                    "in Ollama set num_ctx (e.g. OLLAMA_CONTEXT_LENGTH=8192).")
        if key.strip() and url.strip().lower().startswith("http://") and not llm.is_local_url(url.strip()):
            st.warning("This address uses http://, so your key would travel unencrypted. Use https:// "
                       "unless the server is on your own network.")
        if st.button("💾 Save AI settings", key="save_compat", width="stretch"):
            url = url.strip().rstrip("/")
            problem = llm.check_base_url(url)
            if problem:
                st.error(problem)
                return
            old_key = provider.api_key()
            if saved_url and urlparse(url).hostname != urlparse(saved_url).hostname and key.strip() == old_key:
                key = ""                                            # never send the old key to a new host
                flash("The saved key was removed because the server address changed. "
                      "Paste the key for the new server and save again.", "settings")
            if (choice, url) != (saved_preset, saved_url):          # other service: old model names no longer apply
                for task in llm.TASKS:
                    db.set_setting(f"model_{task}_{provider.name}", "")
            for name, value in zip(_COMPAT_KEYS, (url, key.strip(), choice)):
                paths.save_env_value(name, value)
            forget(f"oc_url_{choice}", f"oc_key_{choice}")
            st.session_state.pop("model_list", None)
            flash("AI settings saved to the .env file in your data folder.", "settings")
            st.rerun()


def _ai_section() -> None:
    st.markdown("#### Choose your AI")
    st.caption("JobPilot uses an AI service to score jobs and write your CVs. A free Gemini key is enough; "
               "OpenAI, Mistral, Groq, DeepSeek, OpenRouter and local servers such as Ollama work too.")
    available = llm.providers()
    active = llm.active_provider()

    names = list(available)
    chosen = st.selectbox("Provider", names, index=names.index(active.name),
                          format_func=lambda n: _PICKER_LABELS.get(n, available[n].label))
    if chosen != active.name:
        db.set_setting("llm_provider", chosen)
        st.session_state.pop("model_list", None)
        st.rerun()

    if isinstance(active, llm.OpenAICompatibleProvider):
        _compat_form(active)
        if active.available():
            st.success(f"✓ {active.preset['label'].split(' (')[0]} at {active.base_url()} is set up")
        else:
            st.error("✗ Choose a service, then fill in the address and key and save. "
                     "Scoring and CV writing will fail until then.")
    else:
        _key_form(active)
        if active.api_key():
            st.success(f"✓ {active.label} key is set")
        else:
            st.error(f"✗ No {active.label} key — scoring and CV writing will fail.")

    if not active.available():
        return

    saved = {task: db.get_setting(f"model_{task}_{active.name}", "") for task in llm.TASKS}
    shown = {task: saved[task] or "chosen automatically on first use" for task in llm.TASKS}
    st.markdown(f"**Models in use** — Writing: `{shown['write']}`  |  Scoring: `{shown['score']}`")

    if st.button("🧪 Test my AI key"):
        with st.spinner("Asking each model for one word..."):
            for task, model, error in llm.check_models(active):
                label = "Writing" if task == "write" else "Scoring"
                if error:
                    st.error(f"✗ {label} model `{model}`: {error}")
                else:
                    st.success(f"✓ {label} model `{model}` works")

    with st.expander("Advanced: choose models"):
        st.caption("Providers retire models and change free limits. JobPilot picks a recommended "
                   "model per task; change it here if calls start failing.")
        typeable = isinstance(active, llm.OpenAICompatibleProvider)     # servers differ: allow typing a name
        cache = st.session_state.get("model_list")
        if st.button("🔄 Load the models my key can use"):
            try:
                st.session_state["model_list"] = (active.name, active.list_models())
            except Exception as exc:
                st.error(f"Could not list models: {llm.redact(str(exc), active)}")
            cache = st.session_state.get("model_list")
        if cache and cache[0] == active.name and cache[1] or typeable:
            models = cache[1] if cache and cache[0] == active.name else []
            with st.form("model_form"):
                picks = {}
                for task, label in (("write", "Model for writing CVs"), ("score", "Model for scoring jobs")):
                    options = models if saved[task] in models or not saved[task] else [saved[task]] + models
                    index = (options.index(saved[task]) if saved[task] in options else 0) if options else None
                    picks[task] = st.selectbox(label, options, index=index, accept_new_options=typeable)
                if st.form_submit_button("💾 Save models", width="stretch"):
                    for task, model in picks.items():
                        if model:
                            db.set_setting(f"model_{task}_{active.name}", model)
                    flash("Models saved.", "settings")
                    st.rerun()


def _contact_section() -> None:
    st.markdown("#### Contact details")
    st.caption("Used in the header of generated CVs. Leave empty to take them from your CV.")
    current = db.get_profile()
    with st.container(border=True):
        cols = st.columns(2)
        values = {}
        for i, (field, (label, placeholder)) in enumerate(_CONTACT_LABELS.items()):
            with cols[i % 2]:
                values[field] = kept(st.text_input, label, f"contact_{field}",
                                     value=current.get(field, ""), placeholder=placeholder)
        if st.button("💾 Save contact details", key="save_contact", width="stretch"):
            db.set_profile_fields(values)
            common.forget_contact()
            flash("Saved.", "settings")
            st.rerun()
        found = cv_import.guess_contact(home_logic.read_cv()) if not cv_is_unchanged_sample(db.get_cv_path()) else {}
        if any(current.get(field) != value for field, value in found.items()):
            if st.button("Take them from my CV", key="contact_from_cv", width="stretch",
                         help="Replaces the fields above with what your CV says: " + ", ".join(found.values())):
                db.set_profile_fields(found)
                common.forget_contact()
                flash("Contact details taken from your CV.", "settings")
                st.rerun()


def _import_cv(uploaded) -> None:
    """Save an uploaded CV as the master CV (keeping a backup of the old one)."""
    try:
        text = cv_import.extract_text(uploaded.name, uploaded.getvalue())
    except cv_import.CVImportError as exc:
        st.error(str(exc))
        return
    cv_import.use_cv(text, uploaded.name)
    common.forget_contact()
    st.session_state["cv_upload_n"] = st.session_state.get("cv_upload_n", 0) + 1
    flash(f"Your CV is saved ({len(text.split())} words read from {uploaded.name}).",
          "settings")
    st.rerun()


def _cv_section() -> None:
    st.markdown("#### Your CV")
    st.caption("Upload your CV once; every tailored version is derived from it. "
               "Word, PDF, Markdown and text files work.")
    n = st.session_state.get("cv_upload_n", 0)
    uploaded = st.file_uploader("Upload your CV", type=list(cv_import.SUPPORTED), key=f"cv_upload_{n}")
    if uploaded is not None and st.button("💾 Use this file as my CV", width="stretch"):
        _import_cv(uploaded)

    current = db.get_cv_path()
    if os.path.exists(current):
        st.success(f"✓ CV found: `{current}`")
    else:
        st.error(f"✗ CV not found: `{current}`")

    with st.expander("Advanced: use a CV file from another folder"):
        with st.container(border=True):
            new_path = kept(st.text_input, "Full path to your CV file", "cv_path_input", value=db.get_setting("master_cv_path", ""),
                                     placeholder=r"e.g. C:\Users\you\Documents\my_cv.md",
                                     help="A markdown file. Leave blank to use the CV in your data folder.")
            if st.button("💾 Save path", key="save_cv_path", width="stretch"):
                try:
                    cv_import.use_cv_file(new_path)
                except cv_import.CVImportError as exc:
                    st.error(str(exc))
                    return
                forget("cv_path_input")
                common.forget_contact()
                flash("Path saved.", "settings")
                st.rerun()

    st.markdown("#### CV languages")
    st.caption("The languages you write applications in. You can switch per job later.")
    enabled = db.get_enabled_languages()
    chosen = st.multiselect("Languages you apply in", languages.codes(), default=enabled,
                            format_func=lambda c: languages.get(c).native)
    if chosen and set(chosen) != set(enabled):
        db.set_setting("cv_languages", ",".join(chosen))
        st.rerun()


_PROFILE_FIELDS = ("name", "keywords", "headline", "focus", "cert_tags", "cv_path")


def _profile_form(profile: dict | None) -> None:
    pid = profile["id"] if profile else None
    p = profile or {}
    k = {f: f"rp_{pid or 'new'}_{f}" for f in _PROFILE_FIELDS}       # widget keys, one set per profile
    with st.container(border=True):
        name = kept(st.text_input, "Name", k["name"], value=p.get("name", ""), placeholder="e.g. Data Analyst")
        keywords = kept(
            st.text_input, "Keywords that identify this kind of job", k["keywords"],
            value=p.get("keywords", ""),
            placeholder="e.g. SQL, Power BI, reporting, analytics, dashboards",
            help="The scorer uses these to decide which role profile a job belongs to.")
        headline = kept(st.text_input, "CV headline", k["headline"], value=p.get("headline", ""),
                        placeholder="e.g. Data Analyst | Business Intelligence")
        focus = kept(
            st.text_area, "What the CV should emphasise for this role", k["focus"],
            value=p.get("focus", ""), height=110,
            placeholder="e.g. Lead with analytics projects. Put data skills first. "
                        "Front-load bullets with measurable results.")
        cert_tags = kept(st.text_input, "Certificate tags", k["cert_tags"], value=p.get("cert_tags", ""),
                         placeholder="e.g. data, analytics",
                         help="Certificates with one of these tags are listed in the CV.")
        with st.expander("Advanced"):
            cv_path = kept(st.text_input, "Own source CV (optional)", k["cv_path"],
                           value=p.get("cv_path", ""), placeholder="full path; blank = your CV")
        if st.button("💾 Save job title" if profile else "➕ Add job title",
                     key=f"save_rp_{pid or 'new'}", width="stretch"):
            if not name.strip():
                st.error("Give the job title a name.")
            else:
                db.save_role_profile(pid, name=name, keywords=keywords, headline=headline,
                                     focus=focus, cert_tags=cert_tags, cv_path=cv_path,
                                     slug=p.get("slug", ""))
                forget(*k.values())
                flash("Saved.", "settings")
                st.rerun()


def _run_suggestion() -> bool:
    """Ask the AI for role profiles based on the master CV; the result waits for review.

    Returns True when suggestions came back."""
    try:
        with open(db.get_cv_path(), encoding="utf-8") as f:
            cv_text = f.read()
        with st.spinner("Reading your CV..."):
            st.session_state["profile_suggestions"] = llm.suggest_role_profiles(cv_text)
        _forget_suggestions(3)
        st.session_state.pop("suggest_error", None)
        return True
    except Exception as exc:
        st.session_state["suggest_error"] = llm.redact(str(exc), llm.active_provider())
        return False


def _suggest_section() -> None:
    with st.container(border=True):
        st.caption("JobPilot reads your CV and proposes up to 3 kinds of job you can apply "
                   "for. You review and edit them; nothing is saved until you click Save.")
        cv_path = db.get_cv_path()
        if not os.path.exists(cv_path):
            st.warning("Add your CV first (see Your CV above).")
            return
        if st.button("✨ Suggest job titles from my CV", key="suggest_profiles", width="stretch"):
            _run_suggestion()
        if st.session_state.get("suggest_error"):
            st.error(st.session_state["suggest_error"])

        suggestions = st.session_state.get("profile_suggestions") or []
        if not suggestions:
            return
        with st.container(border=True):
            picks = []
            for i, s in enumerate(suggestions):
                st.markdown(f"**Suggestion {i + 1}**")
                keep = kept(st.checkbox, "Use this job title", f"sug_keep_{i}", value=True)
                values = {
                    "name": kept(st.text_input, "Name", f"sug_name_{i}", value=s["name"]),
                    "keywords": kept(st.text_input, "Keywords", f"sug_kw_{i}", value=s["keywords"]),
                    "headline": kept(st.text_input, "CV headline", f"sug_head_{i}", value=s["headline"]),
                    "focus": kept(st.text_area, "What the CV should emphasise", f"sug_focus_{i}",
                                  value=s["focus"], height=90),
                    "cert_tags": kept(st.text_input, "Certificate tags", f"sug_tags_{i}",
                                      value=s["cert_tags"]),
                }
                picks.append((keep, values))
            if st.button("💾 Save selected job titles", key="save_suggestions", width="stretch"):
                existing = {p["name"].strip().lower() for p in db.get_role_profiles(active_only=False)}
                saved = 0
                for keep, values in picks:
                    name = values["name"].strip()
                    if keep and name and name.lower() not in existing:
                        db.save_role_profile(None, **values)
                        existing.add(name.lower())
                        saved += 1
                _forget_suggestions(len(suggestions))
                st.session_state.pop("profile_suggestions", None)
                st.session_state["suggest_saved"] = saved
                st.rerun()


def _forget_suggestions(count: int) -> None:
    """Clear the edit fields of the suggestion list (new suggestions start from their own text)."""
    for i in range(max(count, 3)):
        forget(*(f"{prefix}_{i}" for prefix in ("sug_keep", "sug_name", "sug_kw", "sug_head",
                                                 "sug_focus", "sug_tags")))


def _sample_offer(profiles: list[dict]) -> None:
    """Once the user has their own CV, offer to swap the shipped sample profile for real ones."""
    sample = next((p for p in profiles if p["name"] == paths.SAMPLE_PROFILE_NAME), None)
    if not sample or not os.path.exists(db.get_cv_path()) or cv_is_unchanged_sample(db.get_cv_path()):
        return
    if st.button("Replace the sample job title with titles suggested from my CV", key="replace_sample",
                 width="stretch"):
        if _run_suggestion():          # the sample goes only once real suggestions are in hand
            db.delete_role_profile(sample["id"])
        st.rerun()


def _delete_button(profile: dict) -> None:
    """A visible Delete button; it asks 'are you sure' before anything is removed."""
    key = f"del_ask_{profile['id']}"
    if not st.session_state.get(key):
        if st.button("🗑 Delete", key=f"del_profile_{profile['id']}"):
            st.session_state[key] = True
            st.rerun()
        return
    st.warning(f"Delete the job title `{profile['name']}`? Its base CVs are unlinked too.")
    yes, no, _ = st.columns([1, 1, 4])
    if yes.button("Yes, delete it", key=f"del_yes_{profile['id']}", type="primary"):
        st.session_state.pop(key, None)
        db.delete_role_profile(profile["id"])
        st.rerun()
    if no.button("Cancel", key=f"del_no_{profile['id']}"):
        st.session_state.pop(key, None)
        st.rerun()


def _profiles_section() -> None:
    st.markdown("#### Job titles")
    st.caption("The kinds of job you apply for. Each one gets its own base CV per language, "
               "and the scorer sorts every job into one of them.")
    saved = st.session_state.pop("suggest_saved", None)
    if saved is not None:
        st.success(f"Saved {saved} job title(s). Edit them below at any time.")
    profiles = db.get_role_profiles(active_only=False)
    if not profiles:
        st.info("No job titles yet. Let JobPilot suggest them from your CV, "
                "or add one by hand.")
    if any(p["name"] == paths.SAMPLE_PROFILE_NAME for p in profiles):
        st.info("The job title below is only a sample. Upload your CV, then replace it with "
                "titles suggested from your CV, or edit it.")
    _sample_offer(profiles)
    _suggest_section()
    for profile in profiles:
        with st.expander(profile["name"]):
            _profile_form(profile)
            source = db.get_profile_cv_path(profile["id"])
            if not os.path.exists(source):
                st.error(f"✗ CV file not found: `{source}`")
            _delete_button(profile)
    with st.expander("➕ Add a job title"):
        _profile_form(None)


def render() -> None:
    heading("Settings")
    intro("Everything here is optional: AI service, contact details, CV, languages and job titles.")
    show_flash("settings")
    _files_section()
    _ai_section()
    st.divider()
    _contact_section()
    st.divider()
    _cv_section()
    st.divider()
    _profiles_section()
