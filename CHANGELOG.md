# Changelog

All notable changes to JobPilot. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased] – 0.3.0

### Added
- **Windows installer** (`JobPilot-Setup-<version>.exe`): no Python or GitHub needed, per-user install without admin rights, desktop and Start menu shortcut. Data lives in `Documents\JobPilot` and is kept on uninstall.
- **Steps as pages**: 1 Setup, 2 Searches, 3 Scrape, 4 Review & Score, 5 Approved & Applied, Stats, with a stepper that shows what is done and "Next step" buttons.
- **Top bar** with "Buy me a coffee" and "Quit JobPilot" (also stops running pipeline steps).
- **Choose your AI**: an OpenAI-compatible provider next to Gemini – OpenAI, Mistral, Groq, DeepSeek, OpenRouter, Ollama, LM Studio or any custom server. "Test my AI key" checks the selected models.
- **Faster LinkedIn scraping**: a list pass reads all result cards in seconds, a keyword pre-rank picks the best, and only the top N (default 15) are opened. Time estimate, live progress, Stop button, "read next N", past-week filter.
- **More job sites**: Indeed, InfoJobs and Kariyer.net next to LinkedIn and StepStone, read with the same list pass and pre-rank. Any other job page can be added from an open browser tab (you tick at most 5; mail, bank and account pages are never offered) or by pasting a link or the job text; the AI extracts title, company, location and description. A login, captcha or "access denied" page stops that site for the run.
- **Application tracker**: statuses applied, interview, offer, declined, withdrawn with dates; follow-up reminders (default 7 days); funnel on the Stats page.
- **Manage data**: delete rejected jobs, delete all jobs, start over; deleting a search can delete the jobs it found.
- **CV upload** (.docx, .pdf, .md, .txt), visible delete for role profiles, one sample role profile on a fresh install, Spanish CVs.
- "Open folder" buttons for generated CVs and the data folder.
- `python -m jobpilot` starts the app and opens the browser.
- Privacy scan (`tools/privacy_scan.py`) for the repository and the installer build.

### Changed
- New JobPilot logo and colours.
- CV .docx look: Calibri, centred name, uppercase headings with a rule, right-aligned dates, real bullets, A4 with 0.5" margins.
- Recommended models per task (scoring: a small, cheap model; writing: a larger one), with one automatic fallback when a model is gone or out of quota.

### Fixed
- The command-line form filler (`python -m jobpilot.apply`) no longer clicks Submit. You submit in the browser yourself, and a job is marked as applied only after you confirm it.
- LinkedIn's new job search page (`/jobs/search-results/`) returned 0 jobs; job descriptions were empty after a LinkedIn layout change.
- Scraping stops at the first login, security check, CAPTCHA or rate limit instead of continuing.
- Role profiles are no longer created from leftover settings of old installs.

### Removed
- `run.bat` (use the installer, or `python -m jobpilot` for development).

### Add-on API changes
For authors of add-ons (entry point group `jobpilot.plugins`):
- Add-on tabs registered with `plugins.register_tab` are now pages in the top menu, placed before Stats. Only the open page runs; keep cross-page state in `st.session_state`. Page URLs are `/addon-<slug of label>`.
- Page labels changed: "Settings" is now "1 Setup"; the others are numbered as listed above. Tests that click tabs by label need the new names.
- Per-job actions (`plugins.register_job_action`) still get `render(job)`; `job` is the full `jobs` row including `cv_path` (relative to the data folder – use `paths.resolve()`), `status`, `follow_up_on`, `search_id`.
- Change job status only with `db.set_status(job_id, status)`; it records the event, validates the move and sets the follow-up date. Do not write `jobs.status` with SQL.
- New job status `listed`: scraped from a result list but not read yet (empty `jd_text`). Filter it out of any query that needs a description.
- Section headings in generated .docx files are literal uppercase text.
- `jobpilot.linkedin` moved to `jobpilot.portals.linkedin`; the old name still works (same module object).
- The sample CV moved to `jobpilot/sample_cv.md` (`paths.SAMPLE_CV`).
- The Provider interface for AI providers is unchanged; Setup lists every registered provider and shows the active one's settings.

## [0.2.0] – 2026-11-21
- Restructure into the `jobpilot` package with configurable role profiles, models and languages (en, de, tr); add-on support; browser tests; career-neutral examples.

## [0.1.0]
- First public version: LinkedIn and StepStone scraping, AI scoring, CV tailoring, .docx output.
