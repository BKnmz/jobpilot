"""Settings page: contact details, CV and CV languages, AI service and job titles."""
import os
from urllib.parse import urlparse

import streamlit as st

from ... import browser, cv_import, db, home_logic, languages, llm, paths
from ...i18n import later, t, tn
from .. import common
from ..common import cv_is_unchanged_sample, flash, forget, kept, md_escape, show_flash

_CONTACT_LABELS = {
    "full_name": (later("Full name"), later("First and last name"), later("The name at the top of your CVs.")),
    "email": (later("Email"), later("Your email address"), later("The email address employers answer to.")),
    "phone": (later("Phone"), later("With country code"), later("The phone number on your CVs.")),
    "location": (later("Location"), later("City, country"), later("Where you live, as your CVs show it.")),
    "linkedin_url": ("LinkedIn", later("Your profile link"), later("The link to your LinkedIn profile.")),
    "website": (later("Website (optional)"), later("Your website"), later("Your own website or portfolio.")),
}

_PICKER_LABELS = {"gemini": later("Google Gemini (recommended, free key)")}
_COMPAT_KEYS = ("OPENAI_COMPAT_BASE_URL", "OPENAI_COMPAT_API_KEY", "OPENAI_COMPAT_PRESET")


def _key_form(provider: llm.Provider) -> None:
    """Key field for a provider that only needs an API key (Gemini and most add-ons)."""
    current = provider.api_key()
    with st.container(border=True):
        st.caption(t("{name}: get a key at {url}.", name=provider.label, url=provider.key_url)
                   + " " + t(provider.key_hint))
        key_field = f"api_key_{provider.name}"
        new_key = kept(st.text_input, t("AI key"), key_field, value=current, type="password",
                       help=t("The key from your AI service. It is saved on this computer."))
        if st.button(t("Save {name} key", name=provider.label), key=f"save_key_{provider.name}", width="stretch",
                     icon=":material/save:", help=t("Saves the key on this computer.")):
            paths.save_env_value(provider.env_key, new_key.strip())
            forget(key_field)
            st.session_state.pop("model_list", None)
            flash(t("The key is saved in your data folder."), "settings")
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
        choice = kept(st.selectbox, t("Service"), "oc_preset", options=names, index=names.index(saved_preset),
                      format_func=lambda k: t(presets[k]["label"]), valid=names,
                      help=t("The AI service you want to use."))
        preset = presets[choice]
        same = choice == saved_preset
        url = kept(st.text_input, t("Server address"), f"oc_url_{choice}",
                   value=(saved_url if same and saved_url else preset["base_url"]),
                   placeholder=t("The address from your AI service, ending in /v1"),
                   help=t("Where JobPilot sends its requests."))
        key = ""
        if preset["needs_key"] or choice == "custom":
            key = kept(st.text_input, t("AI key") if preset["needs_key"] else t("AI key (optional)"),
                       f"oc_key_{choice}", value=provider.api_key() if same else "", type="password",
                       help=t("The key from your AI service. It is saved on this computer."))
            if preset["key_url"]:
                st.link_button(t("Get a key"), preset["key_url"], help=t("Opens the website of the AI service."))
        if not preset["needs_key"] and choice != "custom":
            st.caption(t("Runs on this computer, no key needed. Start it first ({url}), then save.",
                         url=preset["key_url"]))
            if choice == "ollama":
                st.info(t("Use a model with at least 7 billion parameters. JobPilot sets the context size "
                          "for Ollama itself."))
            else:
                st.info(t("Use a model with at least 7 billion parameters and set its context size to "
                          "16,000 tokens or more."))
        if key.strip() and url.strip().lower().startswith("http://") and not llm.is_local_url(url.strip()):
            st.warning(t("This address uses http://, so your key would travel unencrypted. Use https:// "
                         "unless the server is on your own network."))
        if st.button(t("Save AI settings"), key="save_compat", width="stretch", icon=":material/save:",
                     help=t("Saves the service, address and key on this computer.")):
            url = url.strip().rstrip("/")
            problem = llm.check_base_url(url)
            if problem:
                st.error(t(problem))
                return
            old_key = provider.api_key()
            if saved_url and urlparse(url).hostname != urlparse(saved_url).hostname and key.strip() == old_key:
                key = ""                                            # never send the old key to a new host
                flash(t("The saved key was removed because the server address changed. "
                        "Paste the key for the new server and save again."), "settings")
            if (choice, url) != (saved_preset, saved_url):          # other service: old model names no longer apply
                for task in llm.TASKS:
                    db.set_setting(f"model_{task}_{provider.name}", "")
            for name, value in zip(_COMPAT_KEYS, (url, key.strip(), choice)):
                paths.save_env_value(name, value)
            forget(f"oc_url_{choice}", f"oc_key_{choice}")
            st.session_state.pop("model_list", None)
            flash(t("The AI settings are saved in your data folder."), "settings")
            st.rerun()


def _ai_section() -> None:
    st.subheader(t("AI"))
    st.caption(t("JobPilot uses an AI service to score jobs and write your CVs. A free Gemini key is enough; "
                 "OpenAI, Mistral, Groq, DeepSeek, OpenRouter and local servers such as Ollama work too."))
    available = llm.providers()
    active = llm.active_provider()
    st.caption(md_escape(home_logic.data_notice(active)))

    names = list(available)
    chosen = st.selectbox(t("AI service"), names, index=names.index(active.name),
                          format_func=lambda n: t(_PICKER_LABELS[n]) if n in _PICKER_LABELS else available[n].label,
                          help=t("Which AI scores jobs and writes your CVs."))
    if chosen != active.name:
        db.set_setting("llm_provider", chosen)
        st.session_state.pop("model_list", None)
        st.rerun()

    if isinstance(active, llm.OpenAICompatibleProvider):
        _compat_form(active)
        if active.available():
            st.success(t("{name} at {url} is set up.", name=t(active.preset["label"]).split(" (")[0],
                         url=active.base_url()), icon=":material/check_circle:")
        else:
            st.error(t("Choose a service, then fill in the address and key and save. "
                       "Scoring and CV writing fail until then."), icon=":material/error:")
    else:
        _key_form(active)
        if active.api_key():
            st.success(t("Your {name} key is saved.", name=active.label), icon=":material/check_circle:")
        else:
            st.error(t("There is no {name} key yet. Scoring and CV writing fail until you save one.",
                       name=active.label), icon=":material/error:")

    if not active.available():
        return

    if st.button(t("Test my AI key"), icon=":material/science:",
                 help=t("Asks the AI for one word to see that the key works.")):
        with st.spinner(t("Asking each model for one word...")):
            for task, model, error in llm.check_models(active):
                label = t("Writing model") if task == "write" else t("Scoring model")
                if error:
                    st.error(f"{label} `{model}`: {error}", icon=":material/error:")
                else:
                    st.success(t("{label} `{model}` works.", label=label, model=model),
                               icon=":material/check_circle:")

    saved = {task: db.get_setting(f"model_{task}_{active.name}", "") for task in llm.TASKS}
    with st.expander(t("Choose models")):
        shown = {task: f"`{saved[task]}`" if saved[task] else t("chosen automatically on first use")
                 for task in llm.TASKS}
        st.markdown(t("Writing: {write}. Scoring: {score}.", **shown))
        st.caption(t("AI services retire models and change free limits. JobPilot picks a recommended "
                     "model for each task; change it here if calls start failing."))
        typeable = isinstance(active, llm.OpenAICompatibleProvider)     # servers differ: allow typing a name
        cache = st.session_state.get("model_list")
        if st.button(t("Load the models my key can use"), icon=":material/refresh:",
                     help=t("Gets the list of models from your AI service.")):
            try:
                st.session_state["model_list"] = (active.name, active.list_models())
            except Exception as exc:
                st.error(t("Could not list the models: {error}", error=llm.redact(str(exc), active)))
            cache = st.session_state.get("model_list")
        if cache and cache[0] == active.name and cache[1] or typeable:
            models = cache[1] if cache and cache[0] == active.name else []
            with st.form("model_form"):
                picks = {}
                for task, label, explain in (
                        ("write", t("Model for writing CVs"), t("The model that writes your CVs.")),
                        ("score", t("Model for scoring jobs"), t("The model that rates the jobs."))):
                    options = models if saved[task] in models or not saved[task] else [saved[task]] + models
                    index = (options.index(saved[task]) if saved[task] in options else 0) if options else None
                    picks[task] = st.selectbox(label, options, index=index, accept_new_options=typeable,
                                               help=explain)
                if st.form_submit_button(t("Save models"), width="stretch", icon=":material/save:",
                                         help=t("Uses these models from now on.")):
                    for task, model in picks.items():
                        if model:
                            db.set_setting(f"model_{task}_{active.name}", model)
                    flash(t("The models are saved."), "settings")
                    st.rerun()


def _contact_section() -> None:
    st.subheader(t("Contact details"))
    st.caption(t("Used at the top of your CVs. Empty fields are filled from your CV."))
    current = db.get_profile()
    with st.container(border=True):
        values = {}
        for i, (field, (label, placeholder, explain)) in enumerate(_CONTACT_LABELS.items()):
            if i % 2 == 0:
                cols = st.columns(2)      # one row per pair, so the order stays when they stack
            with cols[i % 2]:
                values[field] = kept(st.text_input, t(label), f"contact_{field}", value=current.get(field, ""),
                                     placeholder=t(placeholder), help=t(explain))
        if st.button(t("Save contact details"), key="save_contact", width="stretch", icon=":material/save:",
                     help=t("Keeps these details for your CVs.")):
            db.set_profile_fields(values)
            common.forget_contact()
            flash(t("Your contact details are saved."), "settings")
            st.rerun()
        found = cv_import.guess_contact(home_logic.read_cv()) if not cv_is_unchanged_sample(db.get_cv_path()) else {}
        if any(current.get(field) != value for field, value in found.items()):
            if st.button(t("Take them from my CV"), key="contact_from_cv", width="stretch",
                         help=t("Replaces the fields above with what your CV says: {values}",
                                values=md_escape(", ".join(found.values())))):
                db.set_profile_fields(found)
                common.forget_contact()
                flash(t("Contact details taken from your CV."), "settings")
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
    flash(t("Your CV is saved ({n} words read from {file}).", n=len(text.split()), file=md_escape(uploaded.name)),
          "settings")
    st.rerun()


def _cv_section() -> None:
    st.subheader(t("Your CV and CV languages"))
    st.caption(t("Add your CV once; every CV that JobPilot writes is based on it. "
                 "Word, PDF, Markdown and text files work."))
    current = db.get_cv_path()
    if not os.path.exists(current):
        st.error(t("CV not found: `{path}`", path=current), icon=":material/error:")
    elif cv_is_unchanged_sample(current):
        st.warning(t("This is still the example CV. Add your own."), icon=":material/warning:")
    else:
        st.success(t("CV in use: {name}", name=md_escape(home_logic.cv_display_name(current))),
                   icon=":material/check_circle:")
        st.caption(f"`{current}`")

    n = st.session_state.get("cv_upload_n", 0)
    uploaded = st.file_uploader(t("Upload your CV"), type=list(cv_import.SUPPORTED), key=f"cv_upload_{n}",
                                help=t("Choose a file, then confirm with the button below it."))
    if uploaded is not None and st.button(t("Use this file as my CV"), width="stretch", icon=":material/save:",
                                          help=t("Replaces your CV with this file. The old one is kept as a backup.")):
        _import_cv(uploaded)

    with st.expander(t("Use a CV file from another folder")):
        new_path = kept(st.text_input, t("Full path to your CV file"), "cv_path_input",
                        value=db.get_setting("master_cv_path", ""),
                        placeholder=r"C:\Users\you\Documents\my_cv.md",
                        help=t("A .md or .txt file. Leave empty to use the CV in your data folder."))
        if st.button(t("Save path"), key="save_cv_path", width="stretch", icon=":material/save:",
                     help=t("Uses the CV file at this path.")):
            try:
                cv_import.use_cv_file(new_path)
            except cv_import.CVImportError as exc:
                st.error(str(exc))
                return
            forget("cv_path_input")
            common.forget_contact()
            flash(t("The path is saved."), "settings")
            st.rerun()

    enabled = db.get_enabled_languages()
    chosen = st.multiselect(t("CV languages"), languages.codes(), default=enabled,
                            format_func=lambda c: languages.get(c).native,
                            help=t("The languages you write applications in. You can switch per job later."))
    if chosen and set(chosen) != set(enabled):
        db.set_setting("cv_languages", ",".join(chosen))
        st.rerun()


_PROFILE_FIELDS = ("name", "keywords", "headline", "focus", "cert_tags", "cv_path")


def _profile_form(profile: dict | None) -> None:
    pid = profile["id"] if profile else None
    p = profile or {}
    k = {f: f"rp_{pid or 'new'}_{f}" for f in _PROFILE_FIELDS}       # widget keys, one set per profile
    with st.container(border=True):
        name = kept(st.text_input, t("Name"), k["name"], value=p.get("name", ""), placeholder=t("e.g. Planner"),
                    help=t("The job title as you would search for it."))
        keywords = kept(
            st.text_input, t("Words that identify this kind of job"), k["keywords"],
            value=p.get("keywords", ""), placeholder=t("e.g. planning, forecasting, reporting"),
            help=t("JobPilot uses these words to sort each job under a job title."))
        headline = kept(st.text_input, t("CV headline"), k["headline"], value=p.get("headline", ""),
                        placeholder=t("e.g. Planner"), help=t("The line under your name on the CV."))
        focus = kept(
            st.text_area, t("What the CV should emphasise"), k["focus"],
            value=p.get("focus", ""), height=110,
            placeholder=t("e.g. Put planning experience first and show measurable results."),
            help=t("What the AI puts first when it writes this CV."))
        cert_tags = kept(st.text_input, t("Certificate tags"), k["cert_tags"], value=p.get("cert_tags", ""),
                         placeholder=t("e.g. planning, reporting"),
                         help=t("Certificates with one of these tags are listed in the CV."))
        with st.expander(t("More options")):
            cv_path = kept(st.text_input, t("Own source CV (optional)"), k["cv_path"],
                           value=p.get("cv_path", ""), placeholder=t("Full path; empty means your CV"),
                           help=t("Another CV file to start from for this job title only."))
        if st.button(t("Save job title") if profile else t("Add job title"),
                     key=f"save_rp_{pid or 'new'}", width="stretch",
                     icon=":material/save:" if profile else ":material/add:",
                     help=t("Keeps what you entered for this job title.")):
            if not name.strip():
                st.error(t("Give the job title a name."))
            else:
                db.save_role_profile(pid, name=name, keywords=keywords, headline=headline,
                                     focus=focus, cert_tags=cert_tags, cv_path=cv_path,
                                     slug=p.get("slug", ""))
                home_logic.sync_searches()
                forget(*k.values())
                flash(t("The job title is saved."), "settings")
                st.rerun()


def _run_suggestion() -> bool:
    """Ask the AI for role profiles based on the master CV; the result waits for review.

    Returns True when suggestions came back."""
    try:
        with open(db.get_cv_path(), encoding="utf-8") as f:
            cv_text = f.read()
        with st.spinner(t("Reading your CV to suggest job titles...")):
            st.session_state["profile_suggestions"] = llm.suggest_role_profiles(cv_text)
        _forget_suggestions(3)
        st.session_state.pop("suggest_error", None)
        return True
    except Exception as exc:
        st.session_state["suggest_error"] = llm.redact(str(exc), llm.active_provider())
        return False


def _suggest_section() -> None:
    cv_path = db.get_cv_path()
    if not os.path.exists(cv_path):
        st.warning(t("Add your CV first, under Your CV above."))
        return
    if st.button(t("Suggest job titles from my CV"), key="suggest_profiles", width="stretch",
                 icon=":material/auto_awesome:",
                 help=t("The AI proposes up to 3 job titles. Nothing is saved until you save them.")):
        _run_suggestion()
    if st.session_state.get("suggest_error"):
        st.error(st.session_state["suggest_error"])

    suggestions = st.session_state.get("profile_suggestions") or []
    if not suggestions:
        return
    with st.container(border=True):
        picks = []
        for i, s in enumerate(suggestions):
            st.markdown(t("**Suggestion {n}**", n=i + 1))
            keep = kept(st.checkbox, t("Use this job title"), f"sug_keep_{i}", value=True,
                        help=t("Untick to leave this suggestion out."))
            values = {
                "name": kept(st.text_input, t("Name"), f"sug_name_{i}", value=s["name"],
                             help=t("The job title as you would search for it.")),
                "keywords": kept(st.text_input, t("Words that identify this kind of job"), f"sug_kw_{i}",
                                 value=s["keywords"],
                                 help=t("JobPilot uses these words to sort each job under a job title.")),
                "headline": kept(st.text_input, t("CV headline"), f"sug_head_{i}", value=s["headline"],
                                 help=t("The line under your name on the CV.")),
                "focus": kept(st.text_area, t("What the CV should emphasise"), f"sug_focus_{i}",
                              value=s["focus"], height=90,
                              help=t("What the AI puts first when it writes this CV.")),
                "cert_tags": kept(st.text_input, t("Certificate tags"), f"sug_tags_{i}", value=s["cert_tags"],
                                  help=t("Certificates with one of these tags are listed in the CV.")),
            }
            picks.append((keep, values))
        if st.button(t("Save selected job titles"), key="save_suggestions", width="stretch",
                     icon=":material/save:", help=t("Saves the ticked suggestions.")):
            existing = {p["name"].strip().lower() for p in db.get_role_profiles(active_only=False)}
            saved = 0
            for keep, values in picks:
                name = values["name"].strip()
                if keep and name and name.lower() not in existing:
                    db.save_role_profile(None, **values)
                    existing.add(name.lower())
                    saved += 1
            home_logic.sync_searches()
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
    if st.button(t("Replace the sample job title with titles suggested from my CV"), key="replace_sample",
                 width="stretch", help=t("Removes the sample once the AI has suggested real titles.")):
        if _run_suggestion():          # the sample goes only once real suggestions are in hand
            db.delete_role_profile(sample["id"])
        st.rerun()


def _delete_button(profile: dict) -> None:
    """A visible Delete button; it asks 'are you sure' before anything is removed."""
    key = f"del_ask_{profile['id']}"
    if not st.session_state.get(key):
        if st.button(t("Delete"), key=f"del_profile_{profile['id']}", icon=":material/delete:",
                     help=t("Removes this job title. JobPilot asks you first.")):
            st.session_state[key] = True
            st.rerun()
        return
    st.warning(t("Delete the job title {name}? Its base CVs are unlinked too. This cannot be undone.",
                 name=md_escape(profile["name"])))
    with st.container(horizontal=True):
        if st.button(t("Yes, delete it"), key=f"del_yes_{profile['id']}", type="primary",
                     help=t("Deletes the job title now.")):
            st.session_state.pop(key, None)
            db.delete_role_profile(profile["id"])
            home_logic.sync_searches()
            st.rerun()
        if st.button(t("Cancel"), key=f"del_no_{profile['id']}", help=t("Keeps the job title.")):
            st.session_state.pop(key, None)
            st.rerun()


def _profiles_section() -> None:
    st.subheader(t("Job titles"))
    st.caption(t("The kinds of job you apply for. Each one gets its own base CV per language. "
                 "Open one to change its details."))
    saved = st.session_state.pop("suggest_saved", None)
    if saved is not None:
        st.success(tn(saved, "Saved 1 job title.", "Saved {n} job titles."))
    profiles = db.get_role_profiles(active_only=False)
    if not profiles:
        st.info(t("No job titles yet. Let JobPilot suggest them from your CV, or add one yourself."))
    if any(p["name"] == paths.SAMPLE_PROFILE_NAME for p in profiles):
        st.info(t("The job title below is only a sample. Upload your CV, then replace it with "
                  "titles suggested from your CV, or edit it."))
    _sample_offer(profiles)
    _suggest_section()
    for profile in profiles:
        label = md_escape(profile["name"])
        if not profile["active"]:
            label = t("{name} (not searched)", name=label)
        with st.expander(label):
            _profile_form(profile)
            source = db.get_profile_cv_path(profile["id"])
            if not os.path.exists(source):
                st.error(t("CV not found: `{path}`", path=source), icon=":material/error:")
            _delete_button(profile)
    with st.expander(t("Add a job title"), icon=":material/add:"):
        _profile_form(None)


def _browser_section() -> None:
    st.subheader(t("Browser"))
    names = {"own": t("The browser I have open, with my logins"), "separate": t("A separate JobPilot window")}
    mode = st.radio(t("Where JobPilot reads the job sites"), list(names), format_func=names.get, key="browser_mode",
                    index=0 if browser.own_window() else 1,
                    help=t("In your own browser, JobPilot opens tabs of its own and closes them at the end. In a "
                           "separate window you log in to the job sites once more."))
    if mode != ("own" if browser.own_window() else "separate"):
        db.set_setting("browser_mode", mode)
        st.rerun()


def render() -> None:
    st.header(t("Settings"))
    show_flash("settings")
    _contact_section()
    st.divider()
    _cv_section()
    st.divider()
    _ai_section()
    st.divider()
    _browser_section()
    st.divider()
    _profiles_section()
