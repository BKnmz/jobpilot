# 🚀 JobPilot — AI-Powered Job Application Pipeline

> Drop in your CV, say which job you want and where, and click **Find jobs**.
> **Free and open source. Your files stay on your computer. The AI you choose gets your CV and the job texts; with a local AI nothing leaves your PC.**

![Python](https://img.shields.io/badge/Python-3.11+-blue) ![Gemini](https://img.shields.io/badge/AI-Google_Gemini-orange) ![Streamlit](https://img.shields.io/badge/UI-Streamlit-red) ![License](https://img.shields.io/badge/License-MIT-green) [![Ko-fi](https://img.shields.io/badge/☕-Buy_me_a_coffee-ff5e5b)](https://ko-fi.com/consultbknmz)

---

## Download for Windows

No Python, no GitHub, no command line needed.

> The first installer is not published yet. Until then, use the [source code](#developers).

1. **Download** `JobPilot-Setup-<version>.exe` from the [latest release](https://github.com/BKnmz/jobpilot/releases/latest).
2. **Run** it and click through the installer. It installs for your user only and needs no admin rights.
3. If Windows shows a blue **SmartScreen** warning ("Windows protected your PC"), click **More info**, then **Run anyway**. The installer is not signed, because a certificate costs money every year and JobPilot is free. Download it only from this repository. If there is no **Run anyway**, Smart App Control blocks unsigned apps on your PC, and JobPilot may not run there.
4. Start **JobPilot** from the Start menu or the desktop shortcut. Your browser opens the app.

Your data (database, CVs, API key) stays on your PC in `Documents\JobPilot`. Uninstalling JobPilot does not delete it.

Developer setup is below.

---

## What It Does

JobPilot takes the repetitive work out of job hunting. Everything is on one page:

| Step | What happens |
|------|-------------|
| 👤 **You** | Drop in your CV (.docx, .pdf, .md or .txt). Your contact details are taken from it. |
| 📍 **Looking for** | The AI suggests job titles from your CV. Change them and add a place. |
| 🔍 **Find jobs** | JobPilot opens the matching job sites in tabs of your open browser, reads the best new jobs and scores each one from 1 to 10 against your CV. |
| 📄 **Create CV** | The AI writes a CV for the job, based on yours, in English, German, Spanish or Turkish. Download it as a Word file. |
| 📤 **My applications** | Send the application yourself and click **I applied**. JobPilot reminds you to follow up. |

**JobPilot never sends an application.** You check every CV and send it yourself.

---

## Features

- **One button**: listing, reading and scoring run together, and the first scores appear while other jobs are still being read
- **No links to paste**: the searches are made from your job titles and the place
- **AI job scoring**: a score, a one-line reason, matched and missing keywords
- **ATS-friendly CVs**: a plain Word document, no tables or graphics, written natively in each language
- **Application tracker**: status, dates, notes, follow-up reminders and an Excel export
- **App in four languages**: English, German, Turkish and Spanish
- **Your choice of AI**: Google Gemini, any OpenAI-compatible service, or a model on your own PC
- **Certificates**: import them from PDFs on the command line; the relevant ones go into each CV
- **Extensible**: add-ons can register pages, per-job actions and AI providers (see `jobpilot/plugins.py`)

---

## Requirements

- Python 3.11+
- Microsoft Edge or Google Chrome (built and tested on Windows)
- An AI key: a Google Gemini key ([free tier available](https://aistudio.google.com/app/apikey), no credit card) a key from an OpenAI-compatible service, or a local AI (see Choose Your AI)

Google's free tier has per-model daily limits that change over time. If scoring stops with a quota
message, pick another model under **Settings → AI → Choose models** or continue the next day.

## Choose Your AI

The first start asks for a free Gemini key. For anything else open **Settings → AI**:

| Service | Key | Notes |
|---|---|---|
| Google Gemini (recommended) | free key | the default |
| OpenAI, Mistral, Groq, DeepSeek, OpenRouter | key from the service | pick it from the **Service** list |
| Ollama, LM Studio | none | run on your own PC; start them first |
| Custom | depends | any server with a `/chat/completions` API |

Then click **Test my AI key**. The settings are stored in the `.env` file in your data folder.

JobPilot asks the service which models it offers and picks a small one for scoring and a larger one for
writing. You can change both under **Choose models**.

**Local AI:** with Ollama or LM Studio on your own PC, your CV and the job texts do not leave it. Tested
with Ollama, Granite 4.2 8B for scoring and Gemma 4 26B for writing. JobPilot sets the context size of
Ollama itself (16k tokens). A large model needs a strong PC and takes minutes per CV; smaller models are
faster and make more mistakes.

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

The first start copies a sample CV, so replace it with your own, enter your AI key, add a job title and a
place, and click **Find jobs**.

---

## My Applications

After you send an application, click **I applied**. JobPilot then keeps track of it:

- **Status:** applied, interview, offer, declined (the company said no) or withdrawn (you pulled out).
  Double-click a status, date or note in the table to change it; it is saved at once.
- **Follow-up reminder:** 7 days after you applied. Change the number of days under
  **Settings → Statistics**, or the date per job. Reminders that are due come first.
- **Export to Excel:** all jobs of this section with status, dates and notes.
- **Statistics:** how many jobs went from found to applied, interview and offer.

Everything stays in the database on your computer.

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
│   ├── search_builder.py      ← searches from job title and place
│   ├── scraper.py             ← reads the job sites in the browser
│   ├── portals/               ← one module per job site
│   ├── i18n.py, locales/      ← the app's texts in German, Turkish and Spanish
│   ├── generator.py           ← markdown → .docx
│   ├── apply.py               ← form filler that stops before Submit
│   ├── cert_reader.py         ← import certificates from PDFs
│   ├── plugins.py             ← add-on hooks
│   ├── pipeline/              ← find.py (one run), score.py, base_cvs.py, tailor.py, health.py
│   └── ui/                    ← the main page and Settings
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
python -m jobpilot.pipeline.find --top 15       # one run: open the searches, read the best 15 jobs, score them
python -m jobpilot.pipeline.score --limit 5     # only score jobs that have no score yet
python -m jobpilot.pipeline.base_cvs --profiles 1:en 2:de
python -m jobpilot.pipeline.tailor --job-id 5 --lang tr
python -m jobpilot.scraper --top 15             # only read: list 3 result pages, read the best 15 jobs
python -m jobpilot.scraper --list-only          # only list jobs (title, company, age), read no descriptions
python -m jobpilot.scraper --diagnose           # inspect open tabs without writing
python -m pytest                                # run the tests
```

---

## Supported Job Sites

| Site | Searched automatically | How it is read |
|------|------------------------|----------------|
| LinkedIn | everywhere | needs your LinkedIn login in the browser |
| StepStone | places in Germany | reads the first result page |
| InfoJobs | places in Spain | up to 3 result pages |
| Kariyer.net | cities in Turkey | often shows a "press and hold" check; JobPilot then stops and asks you to solve it. Reading its job pages is not tested yet |
| Indeed | no, add a link | up to 3 result pages |
| Any other job page | no | **Add a job yourself**: open the job in the browser, or paste its link or text. The AI finds title, company, location and description |

Only jobs from the past week are searched by default. JobPilot ranks the titles it finds by your keywords
and reads the best 15 jobs per run; **Read more** reads the next ones.

To search with your own filters, run the search on the job site, copy the address from the browser and add
it under **Settings → Search links**. A site you do not want can be switched off there.

**Your browser.** JobPilot works in the Edge or Chrome you already have open (version 144 or newer), so your
logins are there. Allow it once: open `edge://inspect/#remote-debugging` (Chrome: `chrome://inspect/#remote-debugging`)
and tick "Allow remote debugging for this browser instance". The browser then asks you at each search; click
**Allow**. While connected, the browser gives JobPilot access to all tabs and logins of that profile. JobPilot uses
only the tabs it opens itself, which it closes at the end, and the ones you pick. If you do not want that, choose
**A separate JobPilot window** under **Settings → Browser** and log in to the job sites there once.

With **Add a job yourself**, only the browser tabs you tick are read. Mail, bank and account pages are never
offered.

Every site is read at a human pace (2 to 5 seconds between steps, at most 40 job reads per run). If a site
asks for a login, shows a captcha or an "access denied" page, JobPilot stops for that site and tells you.
Solve it yourself in the open tab, then click **Continue**. JobPilot never works around it.

Some sites, LinkedIn among them, do not allow automated tools in their terms. You are responsible for how
you use JobPilot there, and the risk is on your own account.

---

## Support

JobPilot is free and maintained in spare time. If it saved you an evening of copy-pasting, you can
[buy me a coffee on Ko-fi](https://ko-fi.com/consultbknmz) (card, PayPal, Apple Pay or Google Pay, no account needed). Bug reports and pull requests help just as much.

A Pro add-on is in the works: cover letters written in your own voice, in English, German and
Turkish, learned from texts you wrote yourself.

---

## License

MIT — free to use, modify, and share.
