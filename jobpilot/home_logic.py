"""home_logic.py - what the one-page screen needs to decide, kept out of the UI.

What is still missing, which roles are the user's own, the order of the job cards, the sentence
after a run, and saving the user's roles and place as job searches. No Streamlit here."""
import json
import os
import re
from datetime import date

from . import browser, db, llm, paths, search_builder
from .db import cv_hash, read_cv
from .i18n import t, tn

_BLOCKED = re.compile(r"^Blocked: site=(\S+) label=(.+?)\s*$", re.MULTILINE)
_FIND = re.compile(r"^Find: listed=(\d+) read=(\d+) scored=(\d+) errors=(\d+)", re.MULTILINE)
_RESCORED = re.compile(r"^Rescored: done=(\d+) errors=(\d+) left=(\d+)", re.MULTILINE)
_AI_ERROR = re.compile(r"^(?:\s*AI error|Scoring stopped): (.+)$", re.MULTILINE)


# --- setup -------------------------------------------------------------------------

def missing_setup(ai_ok: bool, cv_ok: bool, roles: list, place: str, own_links: bool) -> list[str]:
    """What is needed before jobs can be found, as short phrases. `own_links`: the user pasted search
    links of their own, which work without a job title and a place."""
    missing = []
    if not ai_ok:
        missing.append(t("your AI key"))
    if not cv_ok:
        missing.append(t("your CV"))
    if not own_links:
        if not roles:
            missing.append(t("a job title"))
        if not (place or "").strip():
            missing.append(t("a place"))
    return missing


def and_list(items: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    return f" {t('and')} ".join(filter(None, [", ".join(items[:-1]), items[-1]])) if items else ""


def real_roles() -> list[dict]:
    """The active role profiles that are the user's own: the shipped sample is never one of them."""
    return [p for p in db.get_role_profiles() if p["name"] != paths.SAMPLE_PROFILE_NAME]


def has_own_links() -> bool:
    return any(not s["auto"] for s in db.get_active_searches())


# --- job titles and place ----------------------------------------------------------

def sync_searches() -> None:
    """Make the generated searches match the job titles and the place."""
    place = db.get_setting("search_place")
    wanted = search_builder.build_searches(real_roles(), place, db.get_setting("search_country")) if place else []
    db.sync_auto_searches(wanted)


def _retire_sample() -> None:
    if not real_roles():
        return
    for profile in db.get_role_profiles(active_only=False):
        if profile["name"] == paths.SAMPLE_PROFILE_NAME:
            db.retire_role_profile(profile["id"])


def set_roles(names: list[str]) -> None:
    """Make these the job titles searched for. Removed ones are only switched off, so their details
    and the jobs that point to them stay."""
    wanted = {" ".join(n.split()).casefold(): " ".join(n.split()) for n in names if n.strip()}
    for profile in db.get_role_profiles(active_only=False):
        if profile["name"] == paths.SAMPLE_PROFILE_NAME:
            continue
        keep = wanted.pop(profile["name"].casefold(), None) is not None
        db.set_role_profile_active(profile["id"], keep)
    for name in wanted.values():
        db.save_role_profile(name=name, keywords=name)
    _retire_sample()
    sync_searches()


def needs_suggestion() -> bool:
    """True when this CV was not used for suggestions yet and there is nothing of the user's to lose:
    no job title, or exactly the ones suggested from the CV before."""
    if db.get_setting("roles_suggested_for") == cv_hash(read_cv()):
        return False
    return {r["name"].casefold() for r in real_roles()} in (set(), _suggested())


def titles_from_other_cv() -> bool:
    """True when the CV was replaced and the user has not looked at their own job titles since."""
    before = db.get_setting("roles_suggested_for")
    return bool(before and real_roles()) and before != cv_hash(read_cv())


def keep_titles() -> None:
    """The user has checked the job titles for the CV in use."""
    db.set_setting("roles_suggested_for", cv_hash(read_cv()))


def suggest_roles() -> None:
    """Let the AI propose job titles from the CV and save them. They replace earlier suggestions; titles
    the user typed stay. Raises when the AI call fails, and then changes nothing."""
    text = read_cv()
    suggestions = llm.suggest_role_profiles(text)
    for role in real_roles():
        if role["name"].casefold() in _suggested():
            db.set_role_profile_active(role["id"], False)
    existing = {p["name"].casefold(): p for p in db.get_role_profiles(active_only=False)}
    for item in suggestions:
        old = existing.get(item["name"].casefold())
        if old:
            db.set_role_profile_active(old["id"], True)
        else:
            db.save_role_profile(**item)
    db.set_setting("roles_suggested_for", cv_hash(text))
    db.set_setting("suggested_titles", json.dumps([item["name"] for item in suggestions]))
    _retire_sample()
    sync_searches()


def _suggested() -> set[str]:
    """The job titles the AI suggested last, in lower case."""
    try:
        return {str(s).casefold() for s in json.loads(db.get_setting("suggested_titles") or "[]")}
    except ValueError:
        return set()


def shows_suggestions(roles: list[str]) -> bool:
    """True while one of the job titles is one the AI suggested."""
    return bool({r.casefold() for r in roles} & _suggested())


def data_notice(provider: llm.Provider) -> str:
    """Where the CV goes, in one or two sentences, for the AI in use."""
    local = getattr(provider, "is_local", False) is True and llm.is_local_url(provider.base_url())
    if provider.name == "demo" or local:                # Ollama can also run on another computer
        return t("The AI runs on this computer: your CV and your files do not leave it.")
    preset = getattr(provider, "preset", None)
    name = preset["label"].split(" (")[0] if preset else provider.label
    return t("Your CV is sent to {name} to score jobs and write CVs. Your files stay on this computer.", name=name)


# --- AI key ------------------------------------------------------------------------

_REJECTED = ("api_key_invalid", "api key not valid", "permission_denied", "unauthenticated", "401", "403")


def check_key(provider: llm.Provider, key: str) -> str:
    """Save the key and try it at once. Returns "" when it works, else a message for the user.
    A key the service rejects is not kept."""
    old = provider.api_key()
    paths.save_env_value(provider.env_key, key)
    if not key:
        return ""
    try:
        provider.list_models()
    except Exception as exc:
        if any(marker in str(exc).lower() for marker in _REJECTED):
            paths.save_env_value(provider.env_key, old)
            return t("Google did not accept this key. Copy the whole key again and paste it here.")
        return t("The key is saved, but it could not be checked. Is your internet connection working?")
    return ""


# --- jobs --------------------------------------------------------------------------

_GENDER_ENDING = re.compile(r"/(in|innen|r|e|a|o|as|os)\b")


def cv_download_name(job: dict) -> str:
    """The file name an employer sees: your name, "CV", the job and the company."""
    title = _GENDER_ENDING.sub("", re.sub(r"\([^)]*\)", " ", job["title"] or ""))
    parts = [db.cut_words("_".join(re.findall(r"\w+", (text or "").replace(".", ""))), 40)
             for text in (db.get_profile().get("full_name"), "CV", title, job["company"])]
    return "_".join(p for p in parts if p) + ".docx"


def order_cards(scored: list[dict], in_writing: list[dict], unscored: list[dict]) -> list[dict]:
    """Scored jobs (and those whose CV is being written) best first, then the ones waiting for a score."""
    ranked = sorted(scored + in_writing, key=lambda j: (-(j.get("match_score") or 0), j["id"]))
    return ranked + sorted(unscored, key=lambda j: j["id"])


def age_text(job: dict, today: date | None = None) -> str:
    """"today", "2 days" ... from the age on the result card plus the days since it was found."""
    days = job.get("posted_days")
    if days is None:
        return ""
    try:
        days += max(0, ((today or date.today()) - date.fromisoformat(job["date_found"])).days)
    except (KeyError, TypeError, ValueError):
        pass
    return t("today") if days == 0 else tn(days, "1 day", "{n} days")


WEAK_BELOW = 5


def is_weak(job: dict) -> bool:
    """A scored job below 5. A job without a score is never "weak"."""
    return job["status"] != "new" and job.get("match_score") is not None and job["match_score"] < WEAK_BELOW


def mark_run_start() -> None:
    """Jobs found from now on are "New", until the next search is started."""
    db.set_setting("new_after_id", str(db.max_job_id()))


def is_new(job: dict, new_after: str) -> bool:
    return bool(new_after) and job["id"] > int(new_after)


# --- runs --------------------------------------------------------------------------

def blocked_sites(log: str) -> list[str]:
    """Names of the sites that showed a login or security check in this run."""
    return [label for _, label in _BLOCKED.findall(log or "")]


def run_summary(log: str) -> tuple[str, str]:
    """(kind, sentence) for a finished find run. kind: "success", "info" or "warning"."""
    log = log or ""
    if "run is already active" in log:
        return "warning", t("A search is already running. Wait for it to finish, then try again.")
    if browser.REFUSED in log:
        return "warning", t("Your browser did not let JobPilot connect. Start again and click **Allow** when it asks.")
    if again := _RESCORED.search(log):
        return _rescore_summary(log, *(int(x) for x in again.groups()))
    found = _FIND.findall(log)
    if not found:
        return "warning", t("The search did not finish. Please try again.")
    listed, read, scored, errors = (int(x) for x in found[-1])
    if not any((listed, read, scored)):
        if "Could not find Edge or Chrome" in log or "browser did not start" in log:
            return "warning", t("JobPilot could not open a browser. Install Microsoft Edge or Chrome, then try again.")
        if not errors and not blocked_sites(log):
            return "info", t("Stopped.") if "you pressed Stop" in log else t("No new jobs this time.")
    if listed or not read:
        text = tn(listed, "1 new job found, {read} read, {scored} scored.",
                  "{n} new jobs found, {read} read, {scored} scored.", read=read, scored=scored)
    else:                                   # only jobs that an earlier search had found
        text = tn(read, "1 more job read, {scored} scored.", "{n} more jobs read, {scored} scored.", scored=scored)
    if "you pressed Stop" in log:
        text = t("Stopped.") + " " + text
    if errors:
        return "warning", text + " " + _scoring_problems(log, errors)
    return "success", text


def _scoring_problems(log: str, errors: int) -> str:
    reason = _AI_ERROR.search(log)
    why = reason.group(1).rstrip(".") if reason else t("the AI did not answer")
    return tn(errors, "1 problem while scoring: {why}.", "{n} problems while scoring: {why}.", why=why)


def _rescore_summary(log: str, done: int, errors: int, left: int) -> tuple[str, str]:
    text = tn(done, "1 job scored again for your new CV.", "{n} jobs scored again for your new CV.")
    if "you pressed Stop" in log:
        text = t("Stopped.") + " " + text
    if errors:
        return "warning", text + " " + _scoring_problems(log, errors)
    return ("info" if left else "success"), text


def cv_failure(output: str) -> str:
    """A plain reason from the output of a failed CV run."""
    found = re.search(r"^ERROR: (.+)$", output or "", re.MULTILINE)
    text = found.group(1) if found else ""
    low = text.lower()
    if "quota" in low or "429" in low or "rate limit" in low:
        return t("The AI limit is reached. Try again later.")
    if "key" in low:
        return t("The AI key was not accepted. Check it under Settings.")
    return text[:200] or t("The AI did not return a CV.")


def cv_display_name(path: str) -> str:
    """The name of the file the user dropped in, else the name of the CV file."""
    return db.get_setting("cv_file_name") or os.path.basename(path)
