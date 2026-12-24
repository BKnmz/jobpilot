"""stopflag.py - the Stop button and the run lock of the Scrape page.

Stop: the app cannot talk to the scraper process while it runs, so it drops `scrape.stop` in HOME
and the scraper looks for it between jobs and between pages. The app clears the flag right before
it starts a run, so a stale flag never blocks a new one and the scraper never races with it.

Lock: `scrape.lock` holds the PID of the running scraper, so a second scrape (another browser tab
of the app, the command line) refuses to start while the first one lives."""
import os
import sys

from . import paths

STOP_FILE = paths.HOME / "scrape.stop"
LOCK_FILE = paths.HOME / "scrape.lock"
FIND_FILE = paths.HOME / "find.lock"      # PID of a find run: it scores too, so score.py must not


def request_stop() -> None:
    STOP_FILE.parent.mkdir(parents=True, exist_ok=True)
    STOP_FILE.write_text("stop", encoding="utf-8")


def stop_requested() -> bool:
    return STOP_FILE.exists()


def clear_stop() -> None:
    try:
        STOP_FILE.unlink()
    except FileNotFoundError:
        pass


def pid_alive(pid: int) -> bool:
    """Is a process with this PID running? (os.kill(pid, 0) would terminate it on Windows.)"""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def lock_holder(path=None) -> int | None:
    """PID of the scraper that holds the lock, or None when nothing lives behind it."""
    try:
        pid = int((path or LOCK_FILE).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if pid_alive(pid) else None


def acquire_lock() -> bool:
    """Write our PID to the lock file. False if another live process holds it."""
    holder = lock_holder()
    if holder is not None and holder != os.getpid():
        return False
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    return True


def release_lock() -> None:
    """Remove the lock if it is ours."""
    try:
        if int(LOCK_FILE.read_text(encoding="utf-8").strip()) == os.getpid():
            LOCK_FILE.unlink()
    except (OSError, ValueError):
        pass
