"""JobPilot launcher for the Windows installer. Run by pythonw.exe, so it has no console.

Starts the Streamlit app in the background and opens the browser. If JobPilot is already
running it only opens the browser. Data lives in Documents\JobPilot.
"""
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
# JOBPILOT_HOME_OVERRIDE exists for testing the unpacked build without touching Documents.
HOME = Path(os.environ.get("JOBPILOT_HOME_OVERRIDE")
            or Path(os.environ.get("USERPROFILE") or Path.home()) / "Documents" / "JobPilot")
LOG_DIR = HOME / "logs"
LOG = LOG_DIR / "launcher.log"
LOCK = HOME / ".launcher.json"
START_TIMEOUT = 90  # seconds to wait for Streamlit to answer


def log(msg: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def error_box(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, text, "JobPilot", 0x10)  # MB_ICONERROR


def port_answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def first_run_setup() -> None:
    from jobpilot import paths  # imported after JOBPILOT_HOME is set

    HOME.mkdir(parents=True, exist_ok=True)
    cv = HOME / "master_cv.md"
    if not cv.exists():
        shutil.copyfile(paths.SAMPLE_CV, cv)
        log("first run: copied sample CV")
    example = APP_DIR / ".env.example"
    if example.exists() and not (HOME / ".env.example").exists():
        shutil.copyfile(example, HOME / ".env.example")


def running_port() -> int | None:
    try:
        port = int(json.loads(LOCK.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return port if port_answers(port) else None


def start_server() -> int:
    port = free_port()
    cmd = [str(APP_DIR / "python" / "python.exe"), "-m", "streamlit", "run", str(APP_DIR / "app.py"),
           "--server.headless", "true", "--server.port", str(port),
           "--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false"]
    log(f"starting: {' '.join(cmd)}")
    out = (LOG_DIR / "streamlit.log").open("ab")
    proc = subprocess.Popen(cmd, cwd=str(APP_DIR), env=os.environ.copy(), stdin=subprocess.DEVNULL,
                            stdout=out, stderr=out, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.time() + START_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Streamlit exited with code {proc.returncode}")
        if port_answers(port):
            LOCK.write_text(json.dumps({"port": port, "pid": proc.pid}), encoding="utf-8")
            log(f"up on port {port}, pid {proc.pid}")
            return port
        time.sleep(0.5)
    proc.terminate()
    raise RuntimeError(f"Streamlit did not answer within {START_TIMEOUT} seconds")


def main() -> None:
    os.environ["JOBPILOT_HOME"] = str(HOME)
    HOME.mkdir(parents=True, exist_ok=True)
    first_run_setup()
    port = running_port()
    if port:
        log(f"already running on port {port}")
    else:
        port = start_server()
    webbrowser.open(f"http://localhost:{port}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        try:
            log(traceback.format_exc())
        except Exception:
            pass
        error_box(f"JobPilot could not start.\n\nDetails are in:\n{LOG}")
        sys.exit(1)
