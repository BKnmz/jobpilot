"""JobPilot launcher: start the app in the background and open the browser.

Used by the Windows installer (packaging/launcher.pyw, run by pythonw.exe, so there is no console)
and for development (`python -m jobpilot`).

If JobPilot is already running (its lock file names a live process whose Streamlit answers on the
health URL) only the browser opens. Data lives in the user's Documents\\JobPilot unless
JOBPILOT_HOME says otherwise.

This module uses the standard library only and does not import jobpilot.paths: paths reads
JOBPILOT_HOME once at import time, so the variable has to be set first.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
SAMPLE_CV = PKG_DIR / "sample_cv.md"
LOCK_NAME = ".launcher.json"
START_TIMEOUT = 90          # seconds to wait for Streamlit to answer
WAIT_FOR_OTHER = 60         # seconds a second launch waits for the first one's server

# Pipeline subprocesses started by the app (see ui/common.py); Quit stops them.
CHILDREN: list[subprocess.Popen] = []


# ---------------------------------------------------------------------------
# Pure helpers (no side effects beyond what their arguments say)
# ---------------------------------------------------------------------------

def known_documents_folder() -> Path | None:
    """The user's Documents folder as Windows knows it (follows OneDrive redirection), else None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

        # FOLDERID_Documents = FDD39AD0-238F-46AF-ADB4-6C85480369C7
        folder_id = GUID(0xFDD39AD0, 0x238F, 0x46AF,
                         (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
        fn = ctypes.windll.shell32.SHGetKnownFolderPath
        fn.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                       ctypes.POINTER(ctypes.c_wchar_p)]
        fn.restype = ctypes.c_long
        out = ctypes.c_wchar_p()
        try:
            if fn(ctypes.byref(folder_id), 0, None, ctypes.byref(out)) == 0 and out.value:
                return Path(out.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except Exception:
        pass
    return None


def resolve_home(environ=None) -> Path:
    """Where JobPilot keeps its data.

    JOBPILOT_HOME_OVERRIDE (tests) wins, then JOBPILOT_HOME, then Documents\\JobPilot. Documents is
    asked from Windows (so a OneDrive-redirected folder matches the installer's {userdocs});
    %USERPROFILE%\\Documents is the fallback, and is used as is when `environ` is given."""
    env = os.environ if environ is None else environ
    chosen = env.get("JOBPILOT_HOME_OVERRIDE") or env.get("JOBPILOT_HOME")
    if chosen:
        return Path(chosen).expanduser()
    documents = known_documents_folder() if environ is None else None
    return (documents or Path(env.get("USERPROFILE") or Path.home()) / "Documents") / "JobPilot"


def is_onedrive(path) -> bool:
    """True if the path lies inside a OneDrive folder."""
    return any(part.lower().startswith("onedrive") for part in Path(path).parts)


def lock_path(home: Path) -> Path:
    return Path(home) / LOCK_NAME


def log_path(home: Path) -> Path:
    return Path(home) / "logs" / "launcher.log"


def free_port() -> int:
    """A TCP port nobody is listening on right now."""
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def health_url(port: int) -> str:
    return f"http://127.0.0.1:{port}/_stcore/health"


def health_ok(port: int, timeout: float = 1.0) -> bool:
    """True if Streamlit answers 200 on its health URL (a bare TCP connect proves too little)."""
    try:
        with urllib.request.urlopen(health_url(port), timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def pid_alive(pid: int) -> bool:
    if not pid or pid < 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x1000, False, int(pid))     # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))) \
                and code.value == 259                                # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_lock(path: Path) -> dict | None:
    """The {'port': int, 'pid': int} stored in the lock file, or None if missing or unreadable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {"port": int(data["port"]), "pid": int(data.get("pid", 0))}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def create_lock(path: Path, port: int, pid: int) -> bool:
    """Create the lock file atomically. False if it already exists (somebody else is starting)."""
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps({"port": port, "pid": pid}))
    return True


def write_lock(path: Path, port: int, pid: int) -> None:
    """Replace the lock file's content (used once the server is up and its pid is known)."""
    Path(path).write_text(json.dumps({"port": port, "pid": pid}), encoding="utf-8")


def remove_lock(path: Path) -> None:
    try:
        Path(path).unlink()
    except OSError:
        pass


def running_port(path: Path, answers=health_ok, alive=pid_alive) -> int | None:
    """The port of an already running JobPilot, or None.

    A lock counts only if its process is alive AND Streamlit answers its health URL."""
    lock = read_lock(path)
    return lock["port"] if lock and alive(lock["pid"]) and answers(lock["port"]) else None


def streamlit_command(python: str | os.PathLike, app_py: str | os.PathLike, port: int) -> list[str]:
    return [str(python), "-m", "streamlit", "run", str(app_py),
            "--server.headless", "true", "--server.port", str(port),
            "--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false",
            "--client.toolbarMode", "minimal"]


def pick_python(app_dir: Path) -> str:
    """The interpreter that runs Streamlit: the installer's embedded Python, else this one."""
    embedded = Path(app_dir) / "python" / "python.exe"
    if embedded.exists():
        return str(embedded)
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.with_name("python.exe")).exists():
        return str(exe.with_name("python.exe"))
    return str(exe)


def default_app_dir() -> Path:
    """The folder holding app.py: the source checkout (parent of the package)."""
    return PKG_DIR.parent


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def log(home: Path, msg: str) -> None:
    path = log_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def error_box(text: str) -> None:
    """A message box on Windows (the launcher has no console); other systems print to stderr."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, "JobPilot", 0x10)  # MB_ICONERROR
    else:
        print(text, file=sys.stderr)


def first_run_setup(home: Path, app_dir: Path) -> None:
    """Create the data folder, a sample master CV on the first run, and the .env example."""
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    cv = home / "master_cv.md"
    if not cv.exists():
        shutil.copyfile(SAMPLE_CV, cv)
        log(home, "first run: copied sample CV")
    example = Path(app_dir) / ".env.example"
    if example.exists() and not (home / ".env.example").exists():
        shutil.copyfile(example, home / ".env.example")


def start_server(home: Path, app_dir: Path, python: str | None = None, port: int | None = None,
                 timeout: float = START_TIMEOUT) -> int:
    """Start Streamlit in the background and wait until its health URL answers. Returns its port.

    The caller holds the lock file (created with `port`); on success its pid is updated to the
    server's, on failure the lock is removed."""
    home, app_dir = Path(home), Path(app_dir)
    port = port or free_port()
    cmd = streamlit_command(python or pick_python(app_dir), app_dir / "app.py", port)
    log(home, f"starting: {' '.join(cmd)}")
    env = os.environ.copy()
    env["JOBPILOT_HOME"] = str(home)
    (home / "logs").mkdir(parents=True, exist_ok=True)
    out = (home / "logs" / "streamlit.log").open("ab")
    proc = subprocess.Popen(cmd, cwd=str(app_dir), env=env, stdin=subprocess.DEVNULL,
                            stdout=out, stderr=out,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            remove_lock(lock_path(home))
            raise RuntimeError(f"Streamlit exited with code {proc.returncode}")
        if health_ok(port):
            write_lock(lock_path(home), port, proc.pid)
            log(home, f"up on port {port}, pid {proc.pid}")
            return port
        time.sleep(0.5)
    proc.terminate()
    remove_lock(lock_path(home))
    raise RuntimeError(f"Streamlit did not answer within {timeout:g} seconds")


def register_child(proc: subprocess.Popen) -> None:
    """Remember a pipeline subprocess so Quit can stop it (finished ones are dropped)."""
    CHILDREN[:] = [p for p in CHILDREN if p.poll() is None]
    CHILDREN.append(proc)


def unregister_child(proc: subprocess.Popen) -> None:
    if proc in CHILDREN:
        CHILDREN.remove(proc)


def stop_children() -> int:
    """Terminate the registered subprocesses that still run. Returns how many were stopped."""
    stopped = 0
    for proc in list(CHILDREN):
        if proc.poll() is None:
            try:
                proc.terminate()
                stopped += 1
            except OSError:
                pass
    return stopped


def stop_app(home: Path, delay: float = 1.0, exit_fn=os._exit) -> threading.Timer:
    """Quit JobPilot: stop running pipeline steps, delete the lock file, end this process after `delay` s.

    The delay lets the page show its "stopped" message first. `exit_fn` is replaceable for tests."""
    stop_children()
    remove_lock(lock_path(home))
    timer = threading.Timer(delay, exit_fn, args=(0,))
    timer.daemon = True
    timer.start()
    return timer


def _existing_app(home: Path) -> int | None:
    """Port of a JobPilot that runs or is just starting (waits for it); None if the lock is stale.

    A stale lock (dead process, or an unresponsive one) is removed."""
    lock_file = lock_path(home)
    for _ in range(10):                       # a lock being written right now may be empty for a moment
        if not lock_file.exists() or read_lock(lock_file):
            break
        time.sleep(0.2)
    lock = read_lock(lock_file)
    if lock and pid_alive(lock["pid"]):
        deadline = time.time() + WAIT_FOR_OTHER
        while time.time() < deadline:
            if health_ok(lock["port"]):
                return lock["port"]
            if not pid_alive(lock["pid"]):
                break
            time.sleep(0.5)
    if lock_file.exists():
        log(home, f"replacing stale lock file {lock}")
        remove_lock(lock_file)
    return None


def main(home: Path | None = None, app_dir: Path | None = None, python: str | None = None,
         open_browser: bool = True) -> None:
    """Start JobPilot (or reuse the running one) and open it in the browser.

    home: data folder; default per resolve_home(). app_dir: folder with app.py, default the
    source checkout. Errors go to the log and, on Windows, a message box; then exit code 1."""
    home = Path(home) if home is not None else resolve_home()
    app_dir = Path(app_dir) if app_dir is not None else default_app_dir()
    try:
        os.environ["JOBPILOT_HOME"] = str(home)
        first_run_setup(home, app_dir)
        if is_onedrive(home):
            log(home, "data folder is inside OneDrive")
        port = None
        for _ in range(3):
            port = _existing_app(home)
            if port:
                log(home, f"already running on port {port}")
                break
            chosen = free_port()
            if create_lock(lock_path(home), chosen, os.getpid()):      # atomic: only one launch wins
                port = start_server(home, app_dir, python, chosen)
                break
        if not port:
            raise RuntimeError("Could not start or find a running JobPilot")
        if open_browser:
            webbrowser.open(f"http://localhost:{port}")
    except Exception:
        try:
            log(home, traceback.format_exc())
        except Exception:
            pass
        error_box(f"JobPilot could not start.\n\nDetails are in:\n{log_path(home)}")
        sys.exit(1)
