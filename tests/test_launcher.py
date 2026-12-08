"""Launcher logic: home folder choice, free port, lock file, first run, quit. No real server."""
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from jobpilot import launcher


# --- home folder -------------------------------------------------------------------

def test_resolve_home_default_is_documents_jobpilot(tmp_path):
    home = launcher.resolve_home({"USERPROFILE": str(tmp_path)})
    assert home == tmp_path / "Documents" / "JobPilot"


def test_resolve_home_prefers_override_then_jobpilot_home(tmp_path):
    env = {"USERPROFILE": str(tmp_path), "JOBPILOT_HOME": str(tmp_path / "mine")}
    assert launcher.resolve_home(env) == tmp_path / "mine"
    env["JOBPILOT_HOME_OVERRIDE"] = str(tmp_path / "test")
    assert launcher.resolve_home(env) == tmp_path / "test"


def test_resolve_home_asks_windows_for_documents(monkeypatch, tmp_path):
    redirected = tmp_path / "OneDrive" / "Documents"
    monkeypatch.setattr(launcher, "known_documents_folder", lambda: redirected)
    monkeypatch.delenv("JOBPILOT_HOME", raising=False)
    monkeypatch.delenv("JOBPILOT_HOME_OVERRIDE", raising=False)
    assert launcher.resolve_home() == redirected / "JobPilot"
    monkeypatch.setattr(launcher, "known_documents_folder", lambda: None)       # falls back
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert launcher.resolve_home() == tmp_path / "Documents" / "JobPilot"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows known folders")
def test_known_documents_folder_exists_on_windows():
    folder = launcher.known_documents_folder()
    assert folder is not None and folder.is_dir()


def test_is_onedrive():
    assert launcher.is_onedrive(Path("C:/Users/x/OneDrive/Documents/JobPilot"))
    assert launcher.is_onedrive(Path("C:/Users/x/OneDrive - Contoso/Documents/JobPilot"))
    assert not launcher.is_onedrive(Path("C:/Users/x/Documents/JobPilot"))


# --- port, health and lock file (pure functions) -------------------------------------

class _Health(BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.path == "/_stcore/health"
        self.send_response(200 if ok else 404)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


@pytest.fixture
def health_server():
    server = HTTPServer(("127.0.0.1", 0), _Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_free_port_can_be_bound():
    port = launcher.free_port()
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


def test_health_ok_needs_an_http_200_not_just_a_listener(health_server):
    assert launcher.health_ok(health_server)
    with socket.socket() as plain:                       # listens but is not Streamlit
        plain.bind(("127.0.0.1", 0))
        plain.listen()
        assert not launcher.health_ok(plain.getsockname()[1], timeout=0.3)
    assert not launcher.health_ok(launcher.free_port(), timeout=0.3)


def test_pid_alive():
    assert launcher.pid_alive(os.getpid())
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    assert not launcher.pid_alive(proc.pid)
    assert not launcher.pid_alive(0)


def test_create_lock_is_exclusive(tmp_path):
    lock = launcher.lock_path(tmp_path)
    assert lock.name == ".launcher.json"
    assert launcher.create_lock(lock, 8501, 11) is True
    assert launcher.create_lock(lock, 9999, 22) is False         # the second launch loses
    assert launcher.read_lock(lock) == {"port": 8501, "pid": 11}


def test_lock_roundtrip_and_unreadable_lock(tmp_path):
    lock = launcher.lock_path(tmp_path)
    assert launcher.read_lock(lock) is None
    launcher.write_lock(lock, 8501, 4242)
    assert launcher.read_lock(lock) == {"port": 8501, "pid": 4242}
    lock.write_text("not json", encoding="utf-8")
    assert launcher.read_lock(lock) is None
    lock.write_text('{"nope": 1}', encoding="utf-8")
    assert launcher.read_lock(lock) is None


def test_running_port_needs_live_pid_and_healthy_server(tmp_path):
    lock = launcher.lock_path(tmp_path)
    launcher.write_lock(lock, 8501, 7)
    yes, no = (lambda port: True), (lambda port: False)
    assert launcher.running_port(lock, answers=yes, alive=yes) == 8501
    assert launcher.running_port(lock, answers=no, alive=yes) is None      # not answering
    assert launcher.running_port(lock, answers=yes, alive=no) is None      # process gone: stale
    assert launcher.running_port(tmp_path / "missing.json", answers=yes, alive=yes) is None


def test_streamlit_command_binds_localhost_headless_without_toolbar():
    cmd = launcher.streamlit_command("py.exe", "app.py", 9000)
    assert cmd[:5] == ["py.exe", "-m", "streamlit", "run", "app.py"]
    assert cmd[cmd.index("--server.port") + 1] == "9000"
    assert cmd[cmd.index("--server.address") + 1] == "127.0.0.1"
    assert cmd[cmd.index("--server.headless") + 1] == "true"
    assert cmd[cmd.index("--client.toolbarMode") + 1] == "minimal"


def test_pick_python_uses_embedded_python_when_present(tmp_path):
    assert launcher.pick_python(tmp_path) == sys.executable
    (tmp_path / "python").mkdir()
    (tmp_path / "python" / "python.exe").write_bytes(b"")
    assert launcher.pick_python(tmp_path) == str(tmp_path / "python" / "python.exe")


# --- first run, start, quit ----------------------------------------------------------

def test_first_run_copies_sample_cv_once(tmp_path):
    home, app = tmp_path / "home", tmp_path / "app"
    app.mkdir()
    (app / ".env.example").write_text("GEMINI_API_KEY=\n", encoding="utf-8")
    launcher.first_run_setup(home, app)
    cv = home / "master_cv.md"
    assert cv.read_text(encoding="utf-8") == launcher.SAMPLE_CV.read_text(encoding="utf-8")
    assert (home / ".env.example").exists()
    cv.write_text("my own cv", encoding="utf-8")
    launcher.first_run_setup(home, app)
    assert cv.read_text(encoding="utf-8") == "my own cv"          # never overwritten


def _started_by(monkeypatch, started):
    """Replace start_server by a fake that records the call and rewrites the lock like the real one."""
    def fake(home, app, python=None, port=None, timeout=0):
        started.append(port)
        launcher.write_lock(launcher.lock_path(home), port, os.getpid())
        return port

    monkeypatch.setattr(launcher, "start_server", fake)


def test_main_starts_once_then_reuses_the_running_app(tmp_path, monkeypatch, health_server):
    monkeypatch.setenv("JOBPILOT_HOME", "unchanged")
    opened, started = [], []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    _started_by(monkeypatch, started)
    home = tmp_path / "home"
    launcher.main(home=home, app_dir=tmp_path)
    assert len(started) == 1 and opened == [f"http://localhost:{started[0]}"]
    assert (home / "master_cv.md").exists()

    # a live app: the lock names this process and a port whose health URL answers
    launcher.write_lock(launcher.lock_path(home), health_server, os.getpid())
    launcher.main(home=home, app_dir=tmp_path)
    assert len(started) == 1 and opened[-1] == f"http://localhost:{health_server}"


def test_main_replaces_a_stale_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOME", "unchanged")
    opened, started = [], []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    _started_by(monkeypatch, started)
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    home = tmp_path / "home"
    home.mkdir()
    launcher.write_lock(launcher.lock_path(home), 5, dead.pid)
    launcher.main(home=home, app_dir=tmp_path)
    assert len(started) == 1 and started[0] != 5 and len(opened) == 1


def test_second_launch_waits_for_the_first_servers_port(tmp_path, monkeypatch):
    """Double click: the lock is held by a live launcher whose server is not up yet."""
    monkeypatch.setenv("JOBPILOT_HOME", "unchanged")
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    monkeypatch.setattr(launcher, "start_server", lambda *a, **k: pytest.fail("must not start a second server"))
    home = tmp_path / "home"
    home.mkdir()
    port = launcher.free_port()
    launcher.write_lock(launcher.lock_path(home), port, os.getpid())       # first launch holds the lock
    up_at = time.time() + 0.7                                              # its server answers a bit later
    monkeypatch.setattr(launcher, "health_ok", lambda p, timeout=1.0: time.time() >= up_at)
    launcher.main(home=home, app_dir=tmp_path)
    assert opened == [f"http://localhost:{port}"]


def test_only_one_of_two_simultaneous_launches_creates_the_lock(tmp_path):
    lock = launcher.lock_path(tmp_path)
    wins = []

    def attempt(port):
        if launcher.create_lock(lock, port, port):
            wins.append(port)

    threads = [threading.Thread(target=attempt, args=(p,)) for p in range(8000, 8010)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(wins) == 1 and launcher.read_lock(lock)["port"] == wins[0]


def test_main_logs_and_exits_when_the_server_cannot_start(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOME", "unchanged")
    boxes = []
    monkeypatch.setattr(launcher, "error_box", boxes.append)
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: pytest.fail("browser must not open"))

    def boom(home, app, python=None, port=None, timeout=0):
        raise RuntimeError("no streamlit")

    monkeypatch.setattr(launcher, "start_server", boom)
    with pytest.raises(SystemExit) as exc:
        launcher.main(home=tmp_path / "home", app_dir=tmp_path)
    assert exc.value.code == 1
    assert "no streamlit" in launcher.log_path(tmp_path / "home").read_text(encoding="utf-8")
    assert "could not start" in boxes[0]


def test_stop_app_deletes_lock_then_exits_after_the_delay(tmp_path):
    launcher.write_lock(launcher.lock_path(tmp_path), 8501, 1)
    exits = []
    timer = launcher.stop_app(tmp_path, delay=0.05, exit_fn=exits.append)
    assert not launcher.lock_path(tmp_path).exists()      # gone at once
    assert exits == []                                    # the process is still up for a moment
    timer.join(2)
    assert exits == [0]


def test_stop_app_terminates_running_pipeline_subprocesses(tmp_path):
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    finished = subprocess.Popen([sys.executable, "-c", "pass"])
    finished.wait()
    launcher.register_child(sleeper)
    launcher.register_child(finished)
    exits = []
    launcher.stop_app(tmp_path, delay=0, exit_fn=exits.append).join(2)
    assert sleeper.wait(timeout=10) is not None            # stopped
    launcher.unregister_child(sleeper)
    launcher.unregister_child(finished)
    assert exits == [0]


def test_register_child_drops_finished_processes():
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    launcher.register_child(done)
    other = subprocess.Popen([sys.executable, "-c", "pass"])
    other.wait()
    launcher.register_child(other)
    assert done not in launcher.CHILDREN
    launcher.CHILDREN.clear()


def test_stop_app_without_lock_file_still_exits(tmp_path):
    exits = []
    launcher.stop_app(tmp_path, delay=0, exit_fn=exits.append).join(2)
    assert exits == [0]
