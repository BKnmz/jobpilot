"""export_xlsx.py - every application as an Excel file.

Titles, companies and notes are scraped or typed text: they are always written as text, never as a
formula, and only http(s) links become hyperlinks."""
import io
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font

from . import applications, db

COLUMNS = (("Job title", 40), ("Company", 30), ("Place", 20), ("Status", 15), ("Match score", 13),
           ("Date found", 13), ("Date applied", 13), ("Follow-up date", 15), ("Link", 45),
           ("CV file", 40), ("Notes", 60))
_CELL_LIMIT = 32_000        # Excel refuses longer cells


def file_name(today: date | None = None) -> str:
    return f"JobPilot applications {(today or date.today()).isoformat()}.xlsx"


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def _row(job: dict) -> list:
    events = db.get_job_events(job["id"])
    notes = "\n".join(f"{(e['at'] or '')[:10] or 'date unknown'}: {e['note']}" for e in events if e["note"])
    return [job["title"], job["company"], job["location"], applications.status_label(job["status"]),
            job["match_score"], _day(job["date_found"]), applications.applied_on(events),
            _day(job["follow_up_on"]), applications.web_link(job["source_url"]),
            Path(job["cv_path"]).name if job["cv_path"] else None, notes or None]


def build() -> bytes:
    """The .xlsx with the jobs ready to send and the jobs applied for."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Applications"
    sheet.append([name for name, _ in COLUMNS])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for number, (_, width) in enumerate(COLUMNS):
        sheet.column_dimensions[chr(ord("A") + number)].width = width
    sheet.freeze_panes = "A2"

    for r, job in enumerate(applications.ready_jobs() + db.get_tracked_jobs(), start=2):
        for c, value in enumerate(_row(job), start=1):
            cell = sheet.cell(r, c)
            if isinstance(value, str):
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)[:_CELL_LIMIT]
                cell.data_type = "s"            # text, also when it starts with "="
                cell.alignment = Alignment(vertical="top", wrap_text=True)
            else:
                cell.value = value
                cell.alignment = Alignment(vertical="top")
                if isinstance(value, date):
                    cell.number_format = "yyyy-mm-dd"
        link = sheet.cell(r, 9)
        if link.value:
            link.hyperlink = link.value
            link.style = "Hyperlink"

    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
