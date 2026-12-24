# 🚀 JobPilot — AI-Powered Job Application Pipeline

> Scrape jobs → Score with AI → Tailor your CV → Apply smarter.
> **Free and open source. Runs locally. Your data is never stored on third-party servers; AI features send text only to the AI provider you choose.**

![Python](https://img.shields.io/badge/Python-3.11+-blue) ![Gemini](https://img.shields.io/badge/AI-Google_Gemini-orange) ![Streamlit](https://img.shields.io/badge/UI-Streamlit-red) ![License](https://img.shields.io/badge/License-MIT-green) [![Ko-fi](https://img.shields.io/badge/☕-Buy_me_a_coffee-ff5e5b)](https://ko-fi.com/consultbknmz)

---

## Download for Windows

No Python, no GitHub, no command line needed.

1. **Download** `JobPilot-Setup-<version>.exe` from the [latest release](https://github.com/BKnmz/jobpilot/releases/latest).
2. **Run** it and click through the installer. It installs for your user only and needs no admin rights.
3. If Windows shows a blue **SmartScreen** warning ("Windows protected your PC"), click **More info**, then **Run anyway**. The installer is not code-signed yet.
4. Start **JobPilot** from the Start menu or the desktop shortcut. Your browser opens the app.

Your data (database, CVs, API key) stays on your PC in `Documents\JobPilot`. Uninstalling JobPilot does not delete it.

Developer setup is below.

---

## What It Does

JobPilot is a local desktop tool that takes the repetitive work out of job hunting:

| Step | What happens |
|------|-------------|
| 🔍 **Scrape** | Opens your LinkedIn, Indeed, StepStone, Kariyer.net and InfoJobs searches in your own browser and reads the listings (any other job page: let the AI read it) |
| 🤖 **Score** | AI rates each job 1–10 against your CV and shows which requirements you cover and miss |
| ✅ **Review** | You approve or reject in a dashboard — nothing is sent automatically |
| 📄 **Tailor** | AI rewrites your summary and reorders your bullets for the job, in English, German, Spanish or Turkish |
| 📤 **Apply** | Optional form filler that stops before Submit |

**A human approves every step.**

---

## Features

- **AI job scoring** — score 1–10, a one-line reason, matched and missing keywords
- **Your own role profiles** — define the kinds of job you apply for; each posting is sorted into one
- **Base CVs per role and language** — English, German, Spanish and Turkish, written natively, not translated
- **Application tracker** — mark jobs applied, follow-up reminders, status history (see Tracker below)
- **Per-job CV tailoring** — one click on an approved job, download the .docx
- **ATS-friendly .docx output** — plain Word document, no tables or graphics
- **Pick your model** — choose from the models your API key offers; nothing is hardcoded
- **Certificate database** — import certificates from PDFs, the relevant ones go into each CV
- **Extensible** — add-ons can register extra tabs and AI providers (see `jobpilot/plugins.py`)

---

## Requirements

- Python 3.11+
- Microsoft Edge or Google Chrome (built and tested on Windows)
- An AI key: a Google Gemini key ([free tier available](https://aistudio.google.com/app/apikey), no credit card) or one from an OpenAI-compatible service (see Providers)

Google's free tier has per-model daily limits that change over time. If scoring stops with a quota
message, pick another model in Settings or continue the next day.

## Providers

Choose your AI in **1 Setup → Choose your AI**:

| Provider | Key | Notes |
|---|---|---|
| Google Gemini (recommended) | free key | the default |
| OpenAI-compatible | depends | OpenAI, Mistral, Groq, DeepSeek, OpenRouter, Ollama, LM Studio, or any server with a `/chat/completions` API |

For an OpenAI-compatible service, pick it from the **Service** list. The address is filled in for you
and you can edit it; paste your key (the **Get a key** button opens the right page) and click Save.
Ollama and LM Studio run on your PC and need no key: start them, pick the service, save.
Choose **Custom** for any other server.
Local models need at least 7B parameters and a context of 8k tokens or more; in Ollama set num_ctx (e.g. OLLAMA_CONTEXT_LENGTH=8192).
Then click **Test my AI key**. The settings are stored in the `.env` file in your data folder
(`OPENAI_COMPAT_BASE_URL`, `OPENAI_COMPAT_API_KEY`, `OPENAI_COMPAT_PRESET`).

JobPilot asks the service which models it offers and picks a small, cheap one for scoring and a larger
one for writing. You can change both under **Advanced: choose models** (you can also type a model name).
Scoring and CV writing send your CV and job text only to the service you chose; with Ollama or
LM Studio nothing leaves your PC.

---

## Quick Start

### Windows, installer

Download the installer from the [latest release](https://github.com/BKnmz/jobpilot/releases/latest),
run it and open **JobPilot** from the Start menu. No Python needed. Your data lives in
`Documents\JobPilot`.

### Developers

```bash
git clone https://github.com/BKnmz/jobpilot.git
cd jobpilot
pip install -e .
python -m jobpilot            # starts the app in the background and opens your browser
```

`python -m jobpilot` keeps your data in `Documents\JobPilot` (set `JOBPILOT_HOME` to use another
folder) and copies the sample CV there on the first run. `streamlit run app.py` also works; it uses
the repository folder, or `JOBPILOT_HOME`, for its data.

Then, in the app:

1. **1 Setup** → choose your AI and paste its key, upload your CV, check or replace the sample role profile
2. **2 Searches** → pick the job site and paste your search URLs
3. **3 Scrape** → open browser, log in, scrape
4. **4 Review & Score** → score, then approve or reject
5. **5 Approved & Applied** → build base CVs, tailor per job, download

---

## Tracker

After you send an application, mark the job as applied on **5 Approved & Applied**. JobPilot then
keeps track of it:

- **Statuses after approved:** applied, interview, offer, declined (the company said no), withdrawn
  (you pulled out). Change them in the Applied list; every change is saved at once and kept in the
  job's history with its date. Add a short note per job if you like.
- **Follow-up reminder:** a job marked applied gets a follow-up date, 7 days later by default.
  Change the number of days on the **Stats** page ("Follow up after (days)"), or set the date per job.
- **Follow-ups due:** jobs whose date is today or earlier are listed at the top of the page, with
  one-click buttons: *Followed up (+7 days)*, *Interview*, *Declined*, *Clear reminder*.
- **Funnel:** the Stats page shows how many jobs went from scraped to approved, applied, interview and offer.

Everything stays in your local database; nothing is sent anywhere.

---

## Project Structure

```
jobpilot/
├── app.py                     ← Streamlit entry point (python -m jobpilot starts it for you)
├── jobpilot/
│   ├── launcher.py            ← python -m jobpilot: start the app, open the browser
│   ├── paths.py               ← where your data lives (JOBPILOT_HOME)
│   ├── db.py                  ← SQLite storage and helpers
│   ├── llm.py                 ← all AI calls, pluggable providers
│   ├── languages.py           ← English / German / Turkish / Spanish conventions
│   ├── scraper.py             ← browser scraper (no AI calls unless you tick AI pre-rank)
│   ├── generator.py           ← markdown → .docx
│   ├── apply.py               ← form filler that stops before Submit
│   ├── cert_reader.py         ← import certificates from PDFs
│   ├── plugins.py             ← add-on hooks
│   ├── pipeline/              ← score.py, base_cvs.py, tailor.py, health.py
│   └── ui/                    ← Streamlit pages
├── agents/                    ← small command-line wrappers
├── tests/
└── jobpilot/sample_cv.md      ← sample CV (copied to your data folder on the first run)
```

`master_cv.md`, `jobs.db`, `.env` and `cv_outputs/` are gitignored. Set `JOBPILOT_HOME` to keep
them in a different folder.

---

## Command Line

```bash
python -m jobpilot.pipeline.health --models     # health check, list usable models
python -m jobpilot.pipeline.score --limit 5     # score new jobs
python -m jobpilot.pipeline.base_cvs --profiles 1:en 2:de
python -m jobpilot.pipeline.tailor --job-id 5 --lang tr
python -m jobpilot.scraper --top 15             # list 3 result pages, read the best 15 jobs
python -m jobpilot.scraper --list-only          # only list jobs (title, company, age), read no descriptions
python -m jobpilot.scraper --diagnose           # inspect open tabs without writing
python -m pytest                                # run the tests
```

---

## Supported Job Platforms

| Platform | Status | How it is read |
|----------|--------|----------------|
| LinkedIn (`/jobs/search/`) | ✅ Supported | List pass over up to 3 pages, free pre-rank, then the description of the best N jobs. "Past week" filter. |
| Indeed (`de.indeed.com`, `www.indeed.com`, other country sites) | ✅ Supported | Same two passes; the job opens in Indeed's side pane. "Past week" filter. |
| InfoJobs (Spain) | ✅ Supported | Same two passes; each offer page is opened. |
| Kariyer.net (Turkey) | ⚠️ Supported, often blocked | Same two passes. Kariyer.net shows a "press and hold" check to many automated visits; JobPilot then stops and asks you to solve it in your own browser. The job page reader is untested. |
| StepStone (DE) | ✅ Supported | One pass: reads the open results page, then opens each new job. |
| Any other job page | ✅ With AI | Open the job in the JobPilot browser and click "Add the job from my open tab(s)" on the Scrape page: it lists the open tabs (title and site only), you tick the ones to read (at most 5), and only those are sent to your AI provider. Mail, bank, account and intranet-style pages are never offered. Or paste the link and/or text under "Paste a job". The AI extracts title, company, location and description. |

How to add a search: on 2 Searches pick the job site, run your search there with the filters you want, copy
the whole address from the browser and paste it. Example addresses per site and country are on that page.

Every site is read at a human pace (2 to 5 seconds between steps, at most 40 job reads per run). If a site
shows a login, a captcha or an "access denied" page, JobPilot stops for that site and tells you to solve it
yourself in your browser. It never works around it.

JobPilot reads pages in your own logged-in browser at your pace. You are responsible for using it
within each platform's terms of service.

---

## Support

JobPilot is free and maintained in spare time. If it saved you an evening of copy-pasting, you can
[buy me a coffee on Ko-fi](https://ko-fi.com/consultbknmz) (card, PayPal, Apple Pay or Google Pay, no account needed). Bug reports and pull requests help just as much.

A Pro add-on is in the works: cover letters written in your own voice, in English, German and
Turkish, learned from texts you wrote yourself.

---

## License

MIT — free to use, modify, and share.
