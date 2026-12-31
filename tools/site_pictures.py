"""site_pictures.py - the picture of the app on the website (docs/demo.png), one per language.

Starts the app with made-up sample data in a temporary folder and takes the picture in a headless Edge:

    python tools/site_pictures.py [language ...]"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PORT = 8597

# place, job titles, then per job: title, company, days since posted, score, reason, matching words
SAMPLES = {
    "en": ("Berlin", ["Supply Chain Planner", "Logistics Analyst"], [
        ("Supply Chain Planner", "Acme Logistics GmbH", 1, 8, "Strong planning overlap", ["SAP", "planning"]),
        ("Demand Planner", "Example Foods AG", 2, 7, "Good fit for forecasting", ["forecasting"])]),
    "de": ("Berlin", ["Supply Chain Planner", "Logistikanalyst"], [
        ("Supply Chain Planner (m/w/d)", "Acme Logistik GmbH", 1, 8, "Viel Erfahrung in der Planung", ["SAP", "Planung"]),
        ("Bedarfsplaner (m/w/d)", "Beispiel Foods AG", 2, 7, "Passt gut zur Bedarfsplanung", ["Prognosen"])]),
    "tr": ("İstanbul", ["Tedarik Zinciri Uzmanı", "Lojistik Analisti"], [
        ("Tedarik Zinciri Uzmanı", "Acme Lojistik A.Ş.", 1, 8, "Planlama deneyimi çok uygun", ["SAP", "planlama"]),
        ("Talep Planlama Uzmanı", "Örnek Gıda A.Ş.", 2, 7, "Tahmin deneyimi uygun", ["tahminleme"])]),
    "es": ("Madrid", ["Planificador logístico", "Analista de logística"], [
        ("Planificador logístico", "Acme Logística S.L.", 1, 8, "Mucha experiencia en planificación", ["SAP", "planificación"]),
        ("Planificador de demanda", "Alimentos Ejemplo S.A.", 2, 7, "Buen encaje en previsión", ["previsión"])]),
}


def seed(code: str) -> None:
    from jobpilot import db, home_logic, i18n, paths
    place, roles, jobs = SAMPLES[code]
    db.init_db()
    paths.DEFAULT_MASTER_CV.write_text("# Alex Demo\n\nalex.demo@example.com\n\n## Experience\n\nPlanner, Acme, 2021 - 2025\n",
                                       encoding="utf-8")
    db.set_profile_fields({"full_name": "Alex Demo", "email": ""})
    for key, value in {i18n.SETTING: code, "cv_file_name": "my_cv.docx", "data_notice_seen": "gemini",
                       "search_place": place}.items():
        db.set_setting(key, value)
    home_logic.set_roles(roles)
    home_logic.keep_titles()
    home_logic.sync_searches()
    role = home_logic.real_roles()[0]["id"]
    for n, (title, company, days, score, reason, words) in enumerate(jobs):
        url = f"https://example.com/jobs/{n}"
        db.insert_job(title, company, place, "Sample", url, role_profile=role, language=code)
        with db._connect() as conn:
            conn.execute("UPDATE jobs SET posted_days=? WHERE source_url=?", (days, url))
            job_id = conn.execute("SELECT id FROM jobs WHERE source_url=?", (url,)).fetchone()[0]
        db.save_score(job_id, score, reason, role, words, [], db.cv_hash(home_logic.read_cv()))


def app() -> None:
    """The app as it looks when it can work in the open browser."""
    import runpy

    from jobpilot import browser
    edge = next(b for b in browser.installed() if "Edge" in b.label)
    browser.find = lambda *a, **k: (browser.READY, edge)
    runpy.run_path(str(ROOT / "app.py"), run_name="__main__")


def picture(code: str) -> None:
    from playwright.sync_api import sync_playwright
    target = ROOT / "docs" / ("" if code == "en" else code) / "demo.png"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        env = {**os.environ, "JOBPILOT_HOME": home, "JOBPILOT_DISABLE_PLUGINS": "1", "GEMINI_API_KEY": "sample",
               "PYTHONUTF8": "1"}
        subprocess.run([sys.executable, __file__, "--seed", code], env=env, check=True)
        server = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", __file__, "--server.headless", "true", "--server.port", str(PORT),
             "--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false", "--", "--app"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(60):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{PORT}/_stcore/health", timeout=2)
                    break
                except OSError:
                    time.sleep(1)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="msedge", headless=True)
                page = browser.new_page(viewport={"width": 1000, "height": 620}, device_scale_factor=1.6)
                page.goto(f"http://127.0.0.1:{PORT}")
                page.get_by_text(SAMPLES[code][2][0][1]).first.wait_for(timeout=60000)
                page.wait_for_timeout(4000)
                page.screenshot(path=target, clip={"x": 100, "y": 36, "width": 800, "height": 584})
                browser.close()
        finally:
            server.terminate()
            server.wait()
    print("written:", target.relative_to(ROOT))


if __name__ == "__main__":
    if "--seed" in sys.argv:
        seed(sys.argv[-1])
    elif "--app" in sys.argv:
        app()
    else:
        for language in sys.argv[1:] or SAMPLES:
            picture(language)
