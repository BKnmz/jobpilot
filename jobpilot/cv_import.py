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


def _with_link(text: str, label: str, url: str) -> str:
    """Write the address of a link after its label: 'LinkedIn' -> 'LinkedIn (https://...)'."""
    label, url = (label or "").strip(), url or ""
    shown = re.sub(r"^https?://(www\.)?", "", url).rstrip("/")
    if not url.lower().startswith(("http://", "https://")) or not label or shown.lower() in label.lower():
        return text
    return text.replace(label, f"{label} ({url})", 1)


def _from_docx(data: bytes) -> str:
    from docx import Document

    lines = []
    for para in Document(io.BytesIO(data)).paragraphs:
        text = para.text.strip()
        for link in para.hyperlinks:
            text = _with_link(text, link.text, link.url)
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
        pages = []
        for page in pdf.pages:
            text = (page.extract_text() or "").strip()
            for link in page.hyperlinks:
                label = "".join(c["text"] for c in page.chars
                                if link["x0"] <= (c["x0"] + c["x1"]) / 2 <= link["x1"]
                                and link["top"] <= (c["top"] + c["bottom"]) / 2 <= link["bottom"])
                text = _with_link(text, label, link.get("uri"))
            pages.append(text)
        return "\n\n".join(pages)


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
_WEBSITE = re.compile(r"https?://(?!(?:[a-z]{2,3}\.)?linkedin\.com)[^\s|,;)\]>]+", re.IGNORECASE)
_PHONE = re.compile(r"(?<![\w.])(?<!\d[-/])(?:\+|00|\(?0)[\d \t()./-]{6,20}\d")
# "612 345 678": without + or 0 a number counts only near the top of the CV
_PLAIN_PHONE = re.compile(r"(?<![\w.])\(?[1-9][\d \t()./-]{7,20}\d")
_MONTH_YEAR = re.compile(r"(?<!\d)\d{1,2}[./-](?:19|20)\d\d(?!\d)")                        # 03/2019
_YEARS = re.compile(r"(?<!\d)(?:19|20)\d\d ?[./-] ?(?:\d{1,2}|(?:19|20)\d\d)(?!\d)")       # 2019-03, 2018 - 2020
_NAME = re.compile(r"^[^\W\d_][\w.'\u2019-]*(?: [^\W\d_][\w.'\u2019-]*){1,3}$")
_PLACE = re.compile(r"^[^\W\d_][^\d@|:/]{1,58}$")
_NOT_A_NAME = {"curriculum", "vitae", "resume", "résumé", "lebenslauf", "özgeçmiş", "profile", "summary",
               "contact", "professional"}


def _guess_phone(lines: list[str]) -> str:
    """The first phone number of a CV, "" if there is none. Dates of jobs are not phone numbers."""
    lines = [_EMAIL.sub(" ", _LINKEDIN.sub(" ", ln)) for ln in lines]
    for pattern, part in ((_PHONE, lines[:10]), (_PLAIN_PHONE, lines[:10]), (_PHONE, lines[10:])):
        for match in pattern.finditer("\n".join(part)):
            number = match.group().strip()
            digits = sum(c.isdigit() for c in number)
            if number[0] != "+" and _MONTH_YEAR.search(number):
                continue
            if pattern is _PLAIN_PHONE and (digits < 9 or _YEARS.search(number)):
                continue
            if 8 <= digits <= 15:
                return number
    return ""


def guess_contact(text: str) -> dict:
    """The contact details a CV states plainly: full_name, location, email, phone, linkedin_url, website
    (found ones only)."""
    lines = [ln.strip().lstrip("#").strip(" *_\t") for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    found = {}
    if match := _EMAIL.search(text or ""):
        found["email"] = match.group().rstrip(".")
    if match := _LINKEDIN.search(text or ""):
        found["linkedin_url"] = match.group().rstrip("./")
    if match := _WEBSITE.search("\n".join(lines[:8])):        # further down it may be any link
        found["website"] = match.group().rstrip("./")
    contact = next((ln for ln in lines[:8] if "|" in ln and _EMAIL.search(ln)), "")
    place = contact.split("|")[0].split("(")[0].strip()        # "Madrid, Spain (EU Work Authorization)"
    if _PLACE.match(place):
        found["location"] = place
    if phone := _guess_phone(lines):
        found["phone"] = phone
    for line in lines[:5]:
        # "Alex Demo<tab>[Photo]" and "Alex Demo | Analyst": the name is the first part
        line = re.split(r"\t|\||\[|\(| {3,}", line)[0].strip(" *_,")
        if _NAME.match(line) and not _NOT_A_NAME & set(line.lower().split()):
            found["full_name"] = line
            break
    return found


def _other_person(current: dict, new: dict) -> bool:
    """The CV belongs to somebody else than the saved details: no word of the name and not the email match."""
    names = [set((d.get("full_name") or "").casefold().split()) for d in (current, new)]
    emails = [(d.get("email") or "").casefold() for d in (current, new)]
    return all(names) and all(emails) and not names[0] & names[1] and emails[0] != emails[1]


def update_contact(text: str, old_text: str = "") -> None:
    """Take the contact details from a new CV.

    Details that came from the old CV are replaced. What the user typed stays, unless the new CV is
    another person's: then nothing old is kept, so that a CV never mixes two people."""
    current, new, old = db.get_profile(), guess_contact(text), guess_contact(old_text)
    if _other_person(current, new):
        db.set_profile_fields({**dict.fromkeys(current, ""), **new})
        return
    db.set_profile_fields({key: value for key, value in new.items()
                           if (current.get(key) or "").casefold() in ("", old.get(key, "").casefold())})


def _current_text() -> str:
    try:
        return Path(db.get_cv_path()).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def use_cv(text: str, file_name: str) -> None:
    """Make an uploaded CV the one in use: file, shown name and contact details."""
    old = _current_text()
    save_master_cv(text)
    db.set_setting("cv_file_name", file_name)
    update_contact(text, old)


def use_cv_file(path: str) -> None:
    """Use a text CV that stays where it is; an empty path goes back to the CV in the data folder.
    Raises CVImportError when the file cannot be used."""
    path = path.strip().strip('"')                     # "Copy as path" in Windows adds the quotes
    old = _current_text()
    if path:
        file = Path(path)
        if not file.is_absolute() or not file.is_file():
            raise CVImportError(t("There is no file at {path}. Give the full path.", path=path))
        if file.suffix.lower() not in (".md", ".txt"):
            raise CVImportError(t("Only .md and .txt files can be used in place. Upload other files instead."))
        extract_text(file.name, file.read_bytes())     # readable and not empty
    db.set_setting("master_cv_path", path)
    db.set_setting("cv_file_name", Path(path).name if path else "")
    update_contact(_current_text(), old)
