# Code signing policy

Windows releases of JobPilot (`JobPilot-Setup-<version>.exe`) are signed so that Windows can show who published them.

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

## What gets signed

Only the Windows installer built by the release workflow (`.github/workflows/release.yml`) from a version tag (`v*`) in this repository. Nothing built on a personal computer is signed, and no third-party program is signed as if it were ours.

The installer bundles the official Python embeddable distribution and open-source Python packages from PyPI (Streamlit, Playwright, python-docx, pdfplumber, requests, google-genai and their dependencies). These keep their own licences and, where their authors sign them, their own signatures.

## How a release is signed

1. A maintainer pushes a version tag.
2. GitHub Actions, on GitHub-hosted runners, runs the tests and the privacy scan (`tools/privacy_scan.py`), builds the installer from the tagged source, and scans the build again.
3. The unsigned installer is sent to SignPath.
4. A maintainer with the approver role checks the request (tag, commit, workflow run) and approves it in SignPath.
5. The signed installer is attached to the GitHub release.

## Roles

| Role | Who |
|---|---|
| Author (commits) | [BKnmz](https://github.com/BKnmz) |
| Reviewer (reviews changes before a release) | [BKnmz](https://github.com/BKnmz) |
| Approver (approves each signing request) | [BKnmz](https://github.com/BKnmz) |

All maintainers use multi-factor authentication for GitHub and SignPath.

## Privacy

JobPilot runs on your own computer. It does not send data to the JobPilot authors. It sends your CV and job ads only to the AI service you choose in Setup (for example Google Gemini, or a model running on your own PC), and it reads job sites only in your own browser. Your data stays in `Documents\JobPilot`; uninstalling keeps it.

## Reporting a problem

Open an issue at https://github.com/BKnmz/jobpilot/issues. Signing problems or suspected misuse of the certificate can also be reported to SignPath Foundation.
