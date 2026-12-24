"""Shared UI helpers: styles, safe HTML, and running pipeline steps as subprocesses."""
import base64
import html
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import streamlit as st

from .. import db, launcher, llm, paths, stopflag

LOGO_PATH = paths.PKG_DIR / "assets" / "logo.png"

# The pages of the current run, by key ("setup", "stats", ...). app.py refills it on every run;
# tabs use it to link to another page.
PAGES: dict = {}


def flash(message: str, scope: str) -> None:
    """Remember a success message so it survives the st.rerun() that follows a save.

    `scope` names the tab: all tabs render in one run, so each tab shows only its own messages."""
    st.session_state.setdefault(f"_flash_{scope}", []).append(message)


def show_flash(scope: str) -> None:
    """Show (once) the messages stored by flash() for this scope. Call near the top of a tab.

    Always one container, even when empty: if the messages vanished from the layout on the next run,
    the widgets below would shift and Streamlit would remount them, losing text typed but not committed."""
    box = st.container()
    for message in st.session_state.pop(f"_flash_{scope}", []):
        box.success(message)


_KEEP = "_keep_"


def kept(widget, label: str, key: str, *, valid=None, **kwargs):
    """Create a keyed widget whose value survives a visit to another page.

    Streamlit drops a widget's state when its page is not shown, so the value is copied to a plain
    session key on every run and put back on the next visit. `widget` is st.text_input,
    st.selectbox, etc.; kwargs are its arguments. When a saved value exists the `value=`/`index=`
    defaults are left out (Streamlit rejects both). `valid`: options the saved value must be in.
    Call forget(key) after a successful save."""
    mem = _KEEP + key
    if key not in st.session_state and mem in st.session_state             and (valid is None or st.session_state[mem] in valid):
        st.session_state[key] = st.session_state[mem]
        kwargs.pop("value", None)
        kwargs.pop("index", None)
    value = widget(label, key=key, **kwargs)
    st.session_state[mem] = value
    return value


def forget(*keys: str) -> None:
    """Drop the widget values (and their saved copies) so the widgets start fresh next run."""
    for key in keys:
        st.session_state.pop(key, None)
        st.session_state.pop(_KEEP + key, None)


def intro(text: str) -> None:
    """The one plain sentence at the top of a step page: what to do here."""
    st.markdown(f'<p class="page-intro">{esc(text)}</p>', unsafe_allow_html=True)


@lru_cache(maxsize=1)
def logo_data_uri() -> str:
    """The logo as a data: URI for the HTML header ('' if the file is missing)."""
    try:
        return "data:image/png;base64," + base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
    except OSError:
        return ""


def can_open_folders() -> bool:
    """True where a folder can be opened from the app (Windows)."""
    return hasattr(os, "startfile")


def open_folder(path) -> bool:
    """Open a folder (or the folder of a file) in the file manager. False if that is not possible."""
    target = Path(path)
    folder = target if target.is_dir() else target.parent
    if not can_open_folders() or not folder.is_dir():
        return False
    try:
        os.startfile(str(folder))                    # Windows only
    except OSError:
        return False
    return True


def show_path(path, key: str) -> None:
    """Show a full path with a button that opens its folder (the path alone where that cannot work)."""
    st.caption(f"`{path}`")
    if can_open_folders() and st.button("📂 Open folder", key=key):
        if not open_folder(path):
            st.warning("That folder does not exist yet.")


# What each step needs before it counts as done, in order.
STEPS = [("setup", "Setup"), ("searches", "Searches"), ("scrape", "Scrape"),
         ("review", "Review & Score"), ("approved", "Approved & Applied")]


def step_states(status: list[dict], counts: dict) -> list[dict]:
    """The five steps with {key, number, name, done, state}. Pure data.

    status: setup_status(); counts: db.count_by_status(). Step 1 is done once the AI key, the
    master CV and a role profile are set; step 2 once a search exists; steps 3-5 once jobs were
    scraped, scored and approved. `state` is "done", "current" (the first step not done) or "todo"."""
    ok = {item["key"]: item["ok"] for item in status}
    total = sum(counts.values())
    done = {
        "setup": all(ok.get(k, False) for k in ("ai_key", "master_cv", "role_profile")),
        "searches": ok.get("search", False),
        "scrape": total > 0,
        "review": total - counts.get("new", 0) - counts.get("listed", 0) > 0,
        "approved": counts.get("approved", 0) + sum(counts.get(s, 0) for s in db.TRACKED_STATUSES) > 0,
    }
    steps, current_set = [], False
    for number, (key, name) in enumerate(STEPS, start=1):
        if done[key]:
            state = "done"
        elif not current_set:
            state, current_set = "current", True
        else:
            state = "todo"
        steps.append({"key": key, "number": number, "name": name, "done": done[key], "state": state})
    return steps


def cv_is_unchanged_sample(path: str) -> bool:
    sample = paths.SAMPLE_CV
    try:
        with open(path, encoding="utf-8") as f, open(sample, encoding="utf-8") as g:
            return f.read().strip() == g.read().strip()
    except OSError:
        return False


def setup_status() -> list[dict]:
    """The four things JobPilot needs before it is useful, each as {key, ok, text}.

    `text` says what is missing and which step fixes it. Pure data: the UI decides how to show it."""
    cv_path = db.get_cv_path()
    if not os.path.exists(cv_path):
        cv_ok, cv_text = False, "Add your master CV. Go to 1 Setup."
    elif cv_is_unchanged_sample(cv_path):
        cv_ok, cv_text = False, "Your master CV is still the sample. Upload your own in 1 Setup."
    else:
        cv_ok, cv_text = True, ""
    return [
        {"key": "ai_key", "ok": llm.active_provider().available(),
         "text": "Add your AI key. Go to 1 Setup."},
        {"key": "master_cv", "ok": cv_ok, "text": cv_text},
        {"key": "role_profile", "ok": bool(db.get_role_profiles()),
         "text": "Create a role profile. Go to 1 Setup."},
        {"key": "search", "ok": bool(db.get_active_searches()),
         "text": "Add a job search. Go to 2 Searches."},
    ]


CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"] { font-family: 'Inter', sans-serif; }

.brand-header {
    background: linear-gradient(135deg, #534DBB 0%, #341F6E 55%, #743095 100%);
    border-radius: 14px; padding: 22px 32px; margin-bottom: 1.4rem;
    display: flex; align-items: center; gap: 18px;
}
.brand-logo  { width: 56px; height: 56px; border-radius: 13px; flex: none; box-shadow: 0 2px 8px rgba(0,0,0,.18); }
.brand-header .brand-title { color: #ffffff; font-size: 2rem; font-weight: 700; margin: 0; letter-spacing: -0.5px; }
.brand-header .brand-sub   { color: #f3edff; font-size: 0.95rem; margin: 4px 0 0; }
.brand-badge {
    background: rgba(255,255,255,0.22); color: white; border-radius: 20px; padding: 3px 12px;
    font-size: 0.78rem; font-weight: 600; letter-spacing: 0.4px; margin-left: auto; white-space: nowrap;
}

.stepper { display:flex; gap:8px; margin:0 0 .6rem; flex-wrap:wrap; }
.stepper .st-step {
    flex:1; min-width:120px; text-align:center; padding:8px 10px; border-radius:8px; font-size:.88rem;
    background:#f8fafc; border:1px solid #e2e8f0; color:#64748b;
}
.stepper .st-done    { background:#f0fdf4; border-color:#bbf7d0; color:#166534; }
.stepper .st-current { background:#f5f0ff; border-color:#7E5BBE; color:#4c2e8f; font-weight:600; }
.stepper .st-viewing { box-shadow: inset 0 -3px 0 #523296; }
.stepper-todo { color:#64748b; font-size:.85rem; margin:0 0 1.1rem; }
.page-intro { color:#475569; font-size:1rem; margin:0 0 1rem; }

.stat-row { display:flex; gap:12px; margin-bottom:1.2rem; flex-wrap:wrap; }
.stat-pill {
    background:#f1f5f9; border:1px solid #e2e8f0; border-radius:8px;
    padding:10px 18px; flex:1; min-width:110px; text-align:center;
}
.stat-pill .sp-val { font-size:1.6rem; font-weight:700; color:#523296; line-height:1; }
.stat-pill .sp-lbl { font-size:0.72rem; color:#64748b; margin-top:2px; text-transform:uppercase; letter-spacing:.5px; }

.score-badge {
    display:inline-block; width:44px; height:44px; border-radius:50%;
    font-size:1.25rem; font-weight:700; line-height:44px; text-align:center; color:white;
}
.score-hi  { background:#16a34a; }
.score-mid { background:#d97706; }
.score-lo  { background:#dc2626; }

.section-heading {
    font-size:1.05rem; font-weight:600; color:#1e293b;
    border-left:4px solid #7E5BBE; padding-left:10px; margin:1.2rem 0 0.6rem;
}

.step-box { background:#f5f0ff; border:1px solid #ddd0f5; border-radius:8px; padding:14px 18px; margin-bottom:12px; }
.step-num { font-size:0.75rem; font-weight:700; color:#523296; text-transform:uppercase; letter-spacing:.6px; }
.step-title { font-size:1rem; font-weight:600; color:#3b2670; margin:2px 0 4px; }
.step-desc  { font-size:0.85rem; color:#475569; }

.tag { border-radius:4px; padding:2px 8px; font-size:0.78rem; font-weight:600; margin-right:4px; display:inline-block; }
.tag-role { background:#dbeafe; color:#1e40af; }
.tag-lang { background:#f0fdf4; color:#166534; }
.kw { border-radius:10px; padding:1px 8px; font-size:0.74rem; margin:0 4px 4px 0; display:inline-block; }
.kw-hit  { background:#dcfce7; color:#166534; }
.kw-miss { background:#fee2e2; color:#991b1b; }
.jp-footer { color:#64748b; font-size:0.82rem; text-align:center; margin-top:2.5rem; }
.jp-footer a { color:#523296; text-decoration:none; }
</style>
"""


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~$&])")


def md_escape(text) -> str:
    """Escape scraped or AI-extracted text for a markdown line (st.markdown, st.success, st.caption,
    flash), so `*`, `[]()`, `!` or a link show literally. Use esc() for unsafe_allow_html markup."""
    return _MD_SPECIAL.sub(lambda m: "\\" + m.group(1), " ".join(str(text or "").split()))


def esc(value) -> str:
    """Escape text that came from outside (job boards, AI answers) before putting it in HTML."""
    return html.escape(str(value or ""), quote=True)


def heading(text: str) -> None:
    st.markdown(f'<p class="section-heading">{esc(text)}</p>', unsafe_allow_html=True)


def link(url: str, label: str) -> None:
    """Show a link only for http(s) addresses."""
    if url and url.lower().startswith(("http://", "https://")):
        st.markdown(f"[{label}]({url})")


def profile_labels() -> dict[int, str]:
    return {p["id"]: p["name"] for p in db.get_role_profiles()}


def _env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(paths.REPO_ROOT)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env["PYTHONUTF8"] = "1"          # job titles contain ü, ş, ğ ...; cp1252 pipes would crash
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"    # progress lines must reach the log while the step runs
    env["JOBPILOT_HOME"] = str(paths.HOME)
    return env


def run_module(module: str, args: list[str] | None = None, timeout: int = 300) -> str:
    """Run `python -m <module>` and return its combined output.

    The process is registered with the launcher so that Quit can stop it."""
    cmd = [sys.executable, "-m", module] + list(args or [])
    proc = subprocess.Popen(cmd, cwd=str(paths.REPO_ROOT), env=_env(), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    launcher.register_child(proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return f"ERROR: timed out after {timeout // 60} minute(s)."
    finally:
        launcher.unregister_child(proc)
    return (stdout or "") + (stderr or "")


def start_module(module: str, args: list[str] | None = None) -> None:
    """Start `python -m <module>` without waiting for it (Quit stops it if it still runs)."""
    proc = subprocess.Popen([sys.executable, "-m", module] + list(args or []),
                            cwd=str(paths.REPO_ROOT), env=_env())
    launcher.register_child(proc)


# ---------------------------------------------------------------------------
# Scraping with live progress
# ---------------------------------------------------------------------------

SCRAPE_LOG = paths.HOME / "scrape.log"
LIST_SECONDS = 20          # list pass over 3 result pages (measured: about 4.5 s a page plus pauses)
READ_SECONDS = 7           # one job read: about 3.7 s click and read + 2-5 s pause


def scrape_eta_seconds(top_n: int) -> int:
    """Rough run time: the list pass plus top_n job reads."""
    return LIST_SECONDS + READ_SECONDS * max(0, int(top_n))


def format_eta(seconds: int) -> str:
    return f"about {seconds} s" if seconds < 90 else f"about {round(seconds / 60)} min"


_PROGRESS = re.compile(r"^(Listing page|Reading) (\d+)/(\d+)", re.MULTILINE)


def progress_from_log(text: str) -> dict | None:
    """The latest progress line of a scrape log: {"phase": "list"|"read", "done", "total", "line"},
    or None before the first one. "Listing page 2/3" has done=1 (page 2 is still running);
    "Reading 7/15" has done=7."""
    found = _PROGRESS.findall(text or "")
    if not found:
        return None
    kind, cur, total = found[-1]
    cur, total = int(cur), max(1, int(total))
    if kind == "Reading":
        return {"phase": "read", "done": cur, "total": total, "line": f"Reading {cur}/{total}"}
    return {"phase": "list", "done": cur - 1, "total": total, "line": f"Listing page {cur}/{total}"}


def start_module_logged(module: str, args: list[str] | None = None, log_path=SCRAPE_LOG) -> subprocess.Popen:
    """Start `python -m <module>` in the background with its output going to a log file, so the page
    can show progress (and a Stop button) while it runs. Quit stops it if it still runs."""
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen([sys.executable, "-m", module] + list(args or []), cwd=str(paths.REPO_ROOT),
                                env=_env(), stdout=log, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    launcher.register_child(proc)
    return proc


def read_log(log_path=SCRAPE_LOG) -> str:
    try:
        return Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


SCRAPE_RUN: dict = {"proc": None}      # the scrape started from this app (one at a time)


def scrape_running() -> bool:
    """A scrape started here is running, or another process holds the run lock (scrape.lock)."""
    proc = SCRAPE_RUN["proc"]
    if proc is not None and proc.poll() is None:
        return True
    return stopflag.lock_holder() is not None


def start_scrape(args: list[str]) -> None:
    """Start the scraper in the background; progress goes to SCRAPE_LOG.

    The stop flag is cleared here, before the process exists, so a flag from an earlier run can
    never stop this one and the scraper never has to race with it."""
    stopflag.clear_stop()
    SCRAPE_RUN["proc"] = start_module_logged("jobpilot.scraper", args)


def open_search_ids() -> set[int]:
    """Active searches that are open in the browser right now (empty when it is not running)."""
    from .. import scraper          # late: pulls in Playwright
    return scraper.open_search_ids()


def list_candidate_tabs() -> list[dict]:
    """Open tabs that may be offered for AI reading: [{url, title, host}] (titles and URLs only)."""
    from .. import scraper          # late: pulls in Playwright
    return scraper.list_candidate_tabs()


def browser_running() -> bool:
    """The JobPilot browser (Edge/Chrome with remote debugging) is running."""
    from .. import scraper          # late: pulls in Playwright
    return scraper._is_edge_running()


_RESULT = re.compile(r"^Result: listed=(\d+) read=(\d+) unread=(\d+)( list_only=1)?", re.MULTILINE)


_ADD_RESULT = re.compile(r"^AddResult: added=(\d+) known=(\d+) not_a_job=(\d+) failed=(\d+) tabs=(\d+)", re.MULTILINE)


def add_result(log: str) -> dict | None:
    """The AddResult line of a finished 'add the job from my open tab(s)' run, or None."""
    found = _ADD_RESULT.findall(log or "")
    if not found:
        return None
    return dict(zip(("added", "known", "not_a_job", "failed", "tabs"), (int(x) for x in found[-1])))


def scrape_result(log: str) -> dict | None:
    """The Result line of a finished scrape: {listed, read, unread, list_only}, or None."""
    found = _RESULT.findall(log or "")
    if not found:
        return None
    listed, read, unread, list_only = found[-1]
    return {"listed": int(listed), "read": int(read), "unread": int(unread), "list_only": bool(list_only)}
