"""browser.py - connect to the browser the user already has open.

Edge and Chrome (version 144 or newer) have a switch on edge://inspect/#remote-debugging: "Allow
remote debugging for this browser instance". While it is on, the browser writes the address of its
debugging port into its data folder, and asks the user to click Allow each time an app connects.
JobPilot can then use the user's own window, where they are already logged in to the job sites.

JobPilot only reads whether the switch is on. It never turns it on itself.

The other mode, "separate", starts a second browser window with a profile of its own (see
scraper._launch_browser). It is for browsers without the switch and for people who prefer it."""
import json
import os
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import db

ALLOW_SECONDS = 60                   # how long the user has to click Allow
SWITCH_PAGE = "inspect/#remote-debugging"
WAITING = "Waiting for permission: "  # the app looks for this line in the log
REFUSED = "Permission was not given"  # and for this one

READY, CLOSED, SWITCH_OFF, MISSING = "ready", "closed", "switch_off", "missing"


class BrowserError(RuntimeError):
    """The user's browser cannot be used; the text says why."""


@dataclass(frozen=True)
class Installed:
    label: str
    scheme: str                      # edge://, chrome://
    exe: Path
    data_dir: Path

    @property
    def switch_address(self) -> str:
        return f"{self.scheme}://{SWITCH_PAGE}"

    def endpoint(self) -> str | None:
        """Address of the debugging port, or None when nothing answers there."""
        try:
            port, path = (self.data_dir / "DevToolsActivePort").read_text(encoding="utf-8").split()
            with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
                return f"ws://127.0.0.1:{port}{path}"
        except (OSError, ValueError):    # no file, a file left over from an earlier start, or half written
            return None

    def switch_on(self) -> bool:
        try:
            state = json.loads((self.data_dir / "Local State").read_text(encoding="utf-8"))
            return state["devtools"]["remote_debugging"]["user-enabled"] is True
        except (OSError, ValueError, KeyError, TypeError):
            return False


def _known() -> list[Installed]:
    home = Path.home()
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        roots = [Path(os.environ.get(v) or d) for v, d in (("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                                                           ("ProgramFiles", r"C:\Program Files"))] + [local]
        return [Installed(label, scheme, root / folder / "Application" / exe, local / folder / "User Data")
                for label, scheme, folder, exe in (("Edge", "edge", Path("Microsoft/Edge"), "msedge.exe"),
                                                   ("Chrome", "chrome", Path("Google/Chrome"), "chrome.exe"))
                for root in roots]
    if sys.platform == "darwin":
        apps, support = Path("/Applications"), home / "Library" / "Application Support"
        return [Installed("Edge", "edge", apps / "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                          support / "Microsoft Edge"),
                Installed("Chrome", "chrome", apps / "Google Chrome.app/Contents/MacOS/Google Chrome",
                          support / "Google/Chrome")]
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return [Installed("Edge", "edge", Path("/usr/bin/microsoft-edge"), config / "microsoft-edge"),
            Installed("Chrome", "chrome", Path("/usr/bin/google-chrome"), config / "google-chrome")]


def installed() -> list[Installed]:
    return [b for b in _known() if b.exe.is_file()]


def own_window() -> bool:
    """True: use the browser the user has open. False: JobPilot's separate window."""
    mode = os.environ.get("JOBPILOT_BROWSER_MODE") or db.get_setting("browser_mode")
    return mode != "separate"


def find() -> tuple[str, Installed | None]:
    """(state, browser): the first browser that is ready, else one that only has to be started, else
    the first installed one, whose switch is off."""
    browsers = installed()
    for b in browsers:
        if b.endpoint():
            return READY, b
    for b in browsers:
        if b.switch_on():
            return CLOSED, b
    return (SWITCH_OFF, browsers[0]) if browsers else (MISSING, None)


def start(b: Installed) -> None:
    """Start the user's browser the normal way: their profile, no special options."""
    subprocess.Popen([str(b.exe)])


def connect(pw):
    """Connect to the user's open browser. The browser asks them to click Allow first."""
    state, b = find()
    endpoint = b.endpoint() if b else None
    if state != READY or not endpoint:
        raise BrowserError("Your browser is not open, or its switch for JobPilot is off.")
    print(f"{WAITING}click Allow in {b.label}.", flush=True)
    try:
        # no_defaults: leave the user's own tabs exactly as they are
        connection = pw.chromium.connect_over_cdp(endpoint, no_defaults=True, timeout=ALLOW_SECONDS * 1000)
    except Exception as exc:
        raise BrowserError(f"{REFUSED} in {b.label}: {str(exc).splitlines()[0][:150]}") from exc
    print(f"Connected to {b.label}.", flush=True)
    return connection


def new_tab(connection):
    """A new tab in the user's window that stays in the background."""
    ctx = connection.contexts[0]
    session = connection.new_browser_cdp_session()
    mark = f"about:blank#jobpilot-{os.urandom(6).hex()}"     # so a tab the user opens now is never taken
    try:
        with ctx.expect_page(lambda p: p.url == mark, timeout=15_000) as opened:
            session.send("Target.createTarget", {"url": mark, "background": True})
        page = opened.value
    finally:
        session.detach()
    # Sites draw their job list only in a visible tab: tell this tab that it is one.
    ctx.new_cdp_session(page).send("Emulation.setFocusEmulationEnabled", {"enabled": True})
    return page


@dataclass(frozen=True)
class TabInfo:
    """Address and title of an open tab, read without touching the page."""
    url: str
    name: str

    def title(self) -> str:
        return self.name

    def is_closed(self) -> bool:
        return False


def tab_infos(connection) -> list[TabInfo]:
    session = connection.new_browser_cdp_session()
    try:
        targets = session.send("Target.getTargets")["targetInfos"]
    finally:
        session.detach()
    return [TabInfo(x["url"], x["title"]) for x in targets if x["type"] == "page"]
