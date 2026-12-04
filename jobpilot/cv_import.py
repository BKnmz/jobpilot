"""cv_import.py — turn an uploaded CV (.docx, .pdf, .md, .txt) into master CV text."""
import io
import os
import shutil
from datetime import datetime
from pathlib import Path

from . import db, paths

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
        raise CVImportError(f"Unsupported file type '.{ext}'. Use .docx, .pdf, .md or .txt.")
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
        raise CVImportError("The file is not UTF-8 text. Save it as UTF-8 and try again.") from exc
    except Exception as exc:
        raise CVImportError(f"Could not read {filename}: {exc}") from exc
    text = text.strip()
    if not text:
        hint = " It may be a scanned image; export a text-based PDF or paste the text into a .txt file." \
            if ext == "pdf" else ""
        raise CVImportError(f"No text found in {filename}.{hint}")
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
