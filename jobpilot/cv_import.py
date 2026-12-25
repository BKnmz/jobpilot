"""cv_import.py — turn an uploaded CV (.docx, .pdf, .md, .txt) into master CV text."""
import io
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import db, paths
from .i18n import t

SUPPORTED = ("docx", "pdf", "md", "txt")


class CVImportError(ValueError):
    """The uploaded file could not be turned into CV text."""


def _from_docx(data: bytes) -> str:
    from docx import Document

    lines = []
    for para in Document(io.BytesIO(data)).paragraphs:
        text = para.text.strip()
        if not text:
            lines.append("")
        elif (para.style.name or "").lower().startswith("heading"):
            lines.append(f"## {text}")
        else:
            lines.append(text)
    return "\n".join(lines)


def _from_pdf(data: bytes) -> str:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n\n".join((page.extract_text() or "").strip() for page in pdf.pages)


def extract_text(filename: str, data: bytes) -> str:
    """Return the text of an uploaded CV. Raises CVImportError for empty or unreadable files."""
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in SUPPORTED:
        raise CVImportError(t("Unsupported file type '.{ext}'. Use .docx, .pdf, .md or .txt.", ext=ext))
    try:
        if ext == "docx":
            text = _from_docx(data)
        elif ext == "pdf":
            text = _from_pdf(data)
        else:
            text = data.decode("utf-8-sig")
    except CVImportError:
        raise
    except UnicodeDecodeError as exc:
        raise CVImportError(t("The file is not UTF-8 text. Save it as UTF-8 and try again.")) from exc
    except Exception as exc:
        raise CVImportError(t("Could not read {file}: {error}", file=filename, error=exc)) from exc
    text = text.strip()
    if not text:
        hint = t("It may be a scanned image; export a text-based PDF or paste the text into a .txt file.") \
            if ext == "pdf" else ""
        raise CVImportError(f"{t('No text found in {file}.', file=filename)} {hint}".strip())
    return text


def _backup(source: Path, stamp: str) -> None:
    """Copy a CV into cv_outputs/backups (git-ignored) under a name that is never reused."""
    folder = paths.CV_OUT_DIR / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target, n = folder / f"master_cv-{stamp}.md", 1
    while target.exists():
        target = folder / f"master_cv-{stamp}-{n}.md"
        n += 1
    shutil.copyfile(source, target)


def save_master_cv(text: str) -> None:
    """Make `text` the master CV (HOME/master_cv.md). Whatever CV was in use before is backed up first."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    current, default = Path(db.get_cv_path()), paths.DEFAULT_MASTER_CV
    if current.exists():
        _backup(current, stamp)
    if default.exists() and not (current.exists() and os.path.samefile(current, default)):
        _backup(default, stamp)
    default.parent.mkdir(parents=True, exist_ok=True)
    default.write_text(text + "\n", encoding="utf-8")
    db.set_setting("master_cv_path", str(default))


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_LINKEDIN = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[^\s|,;)\]>]+", re.IGNORECASE)
# A phone number starts with + or 0, so that year ranges ("2018 - 2020") are not taken for one.
_PHONE = re.compile(r"(?<![\w.])(?:\+|00|\(?0)[\d \t()./-]{6,20}\d")
_NAME = re.compile(r"^[^\W\d_][\w.'\u2019-]*(?: [^\W\d_][\w.'\u2019-]*){1,3}$")
_PLACE = re.compile(r"^[^\W\d_][^\d@|:/]{1,58}$")
_NOT_A_NAME = {"curriculum", "vitae", "resume", "résumé", "lebenslauf", "özgeçmiş", "profile", "summary",
               "contact", "professional"}


def guess_contact(text: str) -> dict:
    """The contact details a CV states plainly: full_name, location, email, phone, linkedin_url (found
    ones only)."""
    lines = [ln.strip().lstrip("#").strip(" *_\t") for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    found = {}
    if match := _EMAIL.search(text or ""):
        found["email"] = match.group().rstrip(".")
    if match := _LINKEDIN.search(text or ""):
        found["linkedin_url"] = match.group().rstrip("./")
    contact = next((ln for ln in lines[:8] if "|" in ln and _EMAIL.search(ln)), "")
    place = contact.split("|")[0].split("(")[0].strip()        # "Madrid, Spain (EU Work Authorization)"
    if _PLACE.match(place):
        found["location"] = place
    for match in _PHONE.finditer(text or ""):
        if 8 <= sum(c.isdigit() for c in match.group()) <= 15:
            found["phone"] = match.group().strip()
            break
    for line in lines[:5]:
        # "Alex Demo<tab>[Photo]" and "Alex Demo | Analyst": the name is the first part
        line = re.split(r"\t|\||\[|\(| {3,}", line)[0].strip(" *_,")
        if _NAME.match(line) and not _NOT_A_NAME & set(line.lower().split()):
            found["full_name"] = line
            break
    return found


def fill_empty_contact(text: str) -> None:
    """Take contact details from the CV for the fields that are still empty. Never overwrites."""
    current = db.get_profile()
    new = {key: value for key, value in guess_contact(text).items() if not current.get(key)}
    if new:
        db.set_profile_fields(new)
