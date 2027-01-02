# Changelog

All notable changes to JobPilot. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased] – 0.3.0

### Added
- **One main page** with four sections: You, Looking for, Jobs, My applications. Finished sections fold to one line. Settings has its own page, and every button and field explains itself when you point at it.
- **Find jobs**: one button opens the job sites, reads the best 15 new jobs and scores them while others are still being read. "Stop" keeps finished work, "Read more" reads the next ones. When a site asks for a login or a security check, the page says so and "Continue" goes on afterwards.
- **Works in the browser you have open** (Edge or Chrome 144 and newer), with the logins you already have. You allow it once on `edge://inspect/#remote-debugging`, and the browser asks for permission at each search. JobPilot opens tabs of its own, closes them at the end and leaves your other tabs alone. A separate window is still possible under Settings.
- **Searches without links**: made from your job titles and the place, for the past week. LinkedIn everywhere, StepStone in Germany, InfoJobs in Spain, Kariyer.net for cities in Turkey. Own search links, Indeed and your saved LinkedIn jobs included, go under Settings.
- **App and website in English, German, Turkish and Spanish.** "How to" opens the guide in the language of the app.
- **CV upload** (.docx, .pdf, .md, .txt). Contact details come from the CV, and the AI suggests job titles from it. A new CV brings its own details and titles; what you typed yourself stays, unless the CV is another person's.
- **Check of every tailored CV**: skills that your own CV does not name are taken out again, and the page says which. It also names claims and figures you should look at.
- **Score again**: after a CV change, JobPilot marks the scores that belong to the old CV and scores these jobs again on request.
- **My applications**: statuses applied, interview, offer, declined and withdrawn with dates and notes, editable in a table; follow-up reminders (7 days by default); Excel export; statistics.
- **Choose your AI**: OpenAI, Mistral, Groq, DeepSeek, OpenRouter, Ollama, LM Studio or any OpenAI-compatible server next to Gemini. "Test my AI key" checks the selected models. The page says where your CV is sent.
- **Local AI with Ollama** through its own API, with enough room for a full CV and job ad.
- **More job sites**: Indeed, InfoJobs and Kariyer.net next to LinkedIn and StepStone. Any other job can be added from an open browser tab (you tick at most 5; mail, bank and account pages are never offered) or by pasting a link or the text.
- **Windows installer** (`JobPilot-Setup-<version>.exe`): no Python or GitHub needed, per-user install without admin rights. Data lives in `Documents\JobPilot` and is kept on uninstall.
- **Your data**: delete the jobs marked "Not for me", delete all jobs, or start over; deleting a search can delete the jobs it found.
- Spanish CVs, "Open folder" buttons, a "How to" guide on the website, and `python -m jobpilot` to start the app.
- `python -m jobpilot.pipeline.find` runs a whole search on the command line.
- Privacy scan (`tools/privacy_scan.py`) for the repository and the installer build.

### Changed
- Streamlit 1.67 and Playwright 1.65.2 or newer are required. After an update from source, run `pip install -r requirements.txt` again.
- New JobPilot logo and colours. The app loads no fonts from Google any more.
- Tailored CVs: long job ads are read up to 14,000 characters (was 8,000), so the requirements at the end count. The text is 10 pt when that needs no extra page. LinkedIn and website links of an uploaded CV are kept.
- CV .docx look: Calibri, centred name, uppercase headings with a rule, right-aligned dates, real bullets, A4 with 0.5" margins.
- The name of a CV file contains the number of the job, so two jobs with the same title at one company keep their own CVs. A downloaded CV is called `Your_Name_CV_Job_Company.docx`.
- "Remove all" clears the weaker matches in one click. Only the last removal shows a line with "Undo"; after it comes the one before.
- Recommended models per task (scoring: a small, cheap model; writing: a larger one), with one automatic fallback when a model is gone or out of quota.

### Fixed
- The separate JobPilot window no longer signs in to the Windows account or starts your browser extensions.
- The command-line form filler (`python -m jobpilot.apply`) no longer clicks Submit. You submit in the browser yourself, and a job is marked as applied only after you confirm it.
- CVs keep every section, grade and credit of the source CV, name no skill that only the job ad asks for, and leave fewer English words in German, Turkish and Spanish.
- CVs no longer show every line underlined in WordPad.
- A site you switched off stays off when you change your job titles.
- "Quit" no longer ends with a technical error window.
- The closing line of a German CV always carries today's date; the AI sometimes wrote another year.
- LinkedIn's new job search page returned 0 jobs; job descriptions were empty after a layout change. Without a login, LinkedIn shows jobs from the wrong country: JobPilot now asks you to log in.
- Reading stops at the first login, security check, CAPTCHA or rate limit instead of continuing.
- Role profiles are no longer created from leftover settings of old installs.

### Removed
- `run.bat` (use the installer, or `python -m jobpilot` for development).
- The numbered pages of earlier versions. Existing databases open unchanged.

### Add-on API changes
For authors of add-ons (entry point group `jobpilot.plugins`):
- Pages registered with `plugins.register_tab` appear as links in the top line, with a "Back" button. Only the open page runs; keep cross-page state in `st.session_state`. Page URLs are `/addon-<slug of label>`.
- Per-job actions (`plugins.register_job_action`) are shown under "Ready to send" in My applications. They still get `render(job)`; `job` is the full `jobs` row including `cv_path` (relative to the data folder: use `paths.resolve()`), `status`, `follow_up_on`, `search_id`.
- Change a job's status only with `db.set_status(job_id, status)`; it records the event, validates the move and sets the follow-up date. Do not write `jobs.status` with SQL.
- New job status `listed`: found in a result list but not read yet (empty `jd_text`). Filter it out of any query that needs a description.
- Read the browser through `scraper.browser_session()` instead of connecting to port 9222: with the user's own browser there is no fixed port, and every new connection asks the user for permission.
- `ui.common` lost `intro`, `STEPS`, `step_states`, `setup_status` and the time estimates. `heading` stays.
- App texts go through `i18n.t()`; a text without a translation is shown in English, so add-ons keep working.
- Section headings in generated .docx files are literal uppercase text.
- `jobpilot.linkedin` moved to `jobpilot.portals.linkedin`; the old name still works (same module object).
- The sample CV moved to `jobpilot/sample_cv.md` (`paths.SAMPLE_CV`).
- The Provider interface for AI providers is unchanged; Settings lists every registered provider.

## [0.2.0] – 2026-11-21
- Restructure into the `jobpilot` package with configurable role profiles, models and languages (en, de, tr); add-on support; browser tests; career-neutral examples.

## [0.1.0]
- First public version: LinkedIn and StepStone scraping, AI scoring, CV tailoring, .docx output.
