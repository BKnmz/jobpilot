"""
generator.py — Converts a CV markdown file into an ATS-friendly .docx

Usage:
    python -m jobpilot.generator cv_outputs/company_title_tailored.md

Output:
    cv_outputs/company_title_tailored.docx
    Prints the output path on success.

Look (matches the reference template): Calibri on A4 with 0.5" margins. Name 18 pt bold centred,
contact line 9 pt centred, headline 10 pt centred with a rule below, section headings 10 pt
UPPERCASE with a rule below, body 9 to 10 pt (see _body_size), real Word bullets.

Requires: pip install python-docx
"""

import math
import sys
import os
import re
from docx import Document
from docx.shared import Pt, Cm, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.opc.constants import RELATIONSHIP_TYPE as RT

from . import languages

FONT = "Calibri"
NAME_PT, HEADLINE_PT, HEADING_PT, BODY_PT, CONTACT_PT = 18, 10, 10, 9, 9
HEADING_COLOR = RGBColor(0x11, 0x11, 0x11)
RULE_COLOR = "111111"
PAGE_W_CM, PAGE_H_CM = 21.0, 29.7
MARGIN_IN = 0.5


# ---------------------------------------------------------------------------
# Document style setup
# ---------------------------------------------------------------------------

def _style_font(style, size: float, bold: bool | None = None, color: RGBColor | None = None) -> None:
    """Set a style's font to Calibri and drop the theme font override that would beat it in Word."""
    style.font.name = FONT
    style.font.size = Pt(size)
    if bold is not None:
        style.font.bold = bold
    style.font.underline = None          # not False: WordPad underlines everything when "none" is written
    style.font.color.rgb = color or RGBColor(0, 0, 0)
    rfonts = style.element.rPr.find(qn("w:rFonts"))
    if rfonts is not None:
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            rfonts.attrib.pop(qn(attr), None)
        rfonts.set(qn("w:eastAsia"), FONT)
        rfonts.set(qn("w:cs"), FONT)


def text_width_cm(doc) -> float:
    """Width between the margins of the first section, in cm."""
    section = doc.sections[0]
    return (section.page_width - section.left_margin - section.right_margin) / 360000


def _setup_document(margins_cm: tuple | None = None, body_pt: float = BODY_PT) -> Document:
    """New A4 document with JobPilot's styles.

    margins_cm = (top, bottom, left, right); the default is the CV's 0.5 inch on every side."""
    doc = Document()

    for section in doc.sections:
        section.page_width  = Cm(PAGE_W_CM)
        section.page_height = Cm(PAGE_H_CM)
        if margins_cm is None:
            section.top_margin = section.bottom_margin = Inches(MARGIN_IN)
            section.left_margin = section.right_margin = Inches(MARGIN_IN)
        else:
            top, bottom, left, right = margins_cm
            section.top_margin    = Cm(top)
            section.bottom_margin = Cm(bottom)
            section.left_margin   = Cm(left)
            section.right_margin  = Cm(right)

    normal = doc.styles["Normal"]
    _style_font(normal, body_pt)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after  = Pt(2)

    # Heading 2: section titles
    h2 = doc.styles["Heading 2"]
    _style_font(h2, HEADING_PT, bold=True, color=HEADING_COLOR)
    h2.paragraph_format.space_before = Pt(8)
    h2.paragraph_format.space_after  = Pt(3)
    h2.paragraph_format.keep_with_next = True

    # Heading 3: candidate name
    h3 = doc.styles["Heading 3"]
    _style_font(h3, NAME_PT, bold=True)
    h3.paragraph_format.space_before = Pt(0)
    h3.paragraph_format.space_after  = Pt(2)
    h3.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # List Bullet: real Word bullets (the style carries the numbering)
    bullet = doc.styles["List Bullet"]
    _style_font(bullet, body_pt)
    bullet.paragraph_format.space_before = Pt(0)
    bullet.paragraph_format.space_after  = Pt(1)

    return doc


def new_document(margins_cm: tuple = (2.0, 2.0, 2.5, 2.0)) -> Document:
    """Public helper for other documents (e.g. letters) that should match the CV's look."""
    return _setup_document(margins_cm)


def _add_bottom_border(paragraph):
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "4")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), RULE_COLOR)
    pBdr.append(bottom)
    pPr.append(pBdr)


# ---------------------------------------------------------------------------
# Hyperlink helper
# ---------------------------------------------------------------------------

def _add_hyperlink_run(paragraph, text, url, font_size=Pt(CONTACT_PT), color=None):
    """Append a hyperlinked run to an existing paragraph."""
    part = paragraph.part
    r_id = part.relate_to(url, RT.HYPERLINK, is_external=True)

    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)

    run_elem = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")

    # Font
    rFonts = OxmlElement("w:rFonts")
    rFonts.set(qn("w:ascii"), FONT)
    rFonts.set(qn("w:hAnsi"), FONT)
    rPr.append(rFonts)

    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), str(int(font_size.pt * 2)))
    rPr.append(sz)

    # Color (default: hyperlink blue)
    col = OxmlElement("w:color")
    col.set(qn("w:val"), color or "0563C1")
    rPr.append(col)

    # Underline
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "single")
    rPr.append(u)

    run_elem.append(rPr)

    t = OxmlElement("w:t")
    t.text = text
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    run_elem.append(t)
    hyperlink.append(run_elem)
    paragraph._p.append(hyperlink)


def _plain_run(paragraph, text, font_size=None, color=None, bold=False, italic=False):
    """Append a plain (non-hyperlinked) Calibri run to a paragraph, in the size of its style by default."""
    run = paragraph.add_run(text)
    run.font.name = FONT
    run.font.size = font_size or paragraph.style.font.size
    run.bold = bold
    run.italic = italic
    if color:
        run.font.color.rgb = color
    return run


def _render_contact_line(doc, contact_str):
    """
    Render the contact line (9 pt, centred) with clickable hyperlinks for email,
    LinkedIn profile, and personal website.
    Format: City | Phone | email@... | linkedin.com/... | website.me
    """
    p = doc.add_paragraph(style="Normal")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(2)

    parts = [s.strip() for s in contact_str.split("|")]
    separator = "  |  "
    gray = RGBColor(60, 60, 60)
    size = Pt(CONTACT_PT)

    for i, part in enumerate(parts):
        prefix = separator if i > 0 else ""

        # Email
        if "@" in part and "." in part:
            if prefix:
                _plain_run(p, prefix, font_size=size, color=gray)
            _add_hyperlink_run(p, part, f"mailto:{part}", font_size=size, color="0563C1")

        # LinkedIn or another address, also as "LinkedIn (https://...)". Shown without https://www.
        elif match := re.search(r"https?://[^\s)]+|[\w.-]+\.(?:com|me|de|io|net|org)\b[^\s)]*", part, re.IGNORECASE):
            address = match.group()
            url = address if address.lower().startswith("http") else f"https://{address}"
            if prefix:
                _plain_run(p, prefix, font_size=size, color=gray)
            _add_hyperlink_run(p, re.sub(r"^https?://(www\.)?", "", address).rstrip("/"), url, font_size=size, color="0563C1")

        # Plain text (city, phone)
        else:
            _plain_run(p, prefix + part, font_size=size, color=gray)


# ---------------------------------------------------------------------------
# Markdown parser
# ---------------------------------------------------------------------------

def _strip_md(text: str) -> str:
    """Remove markdown heading marks and bold/italic markers from a line."""
    text = re.sub(r'^#+\s*', '', text.strip())
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    text = re.sub(r'(?<![*\w])\*(?!\s)([^*]+?)(?<!\s)\*(?![*\w])', r'\1', text)
    return text.strip()


def _clean_name(name: str) -> str:
    """Remove heading marks and parenthetical nicknames: '# Jane (JJ) Doe' -> 'Jane Doe'."""
    return re.sub(r'\s*\([^)]*\)', '', _strip_md(name)).strip()


def _parse(text: str) -> dict:
    lines = text.splitlines()
    result = {
        "name":     "",
        "contact":  "",
        "headline": "",
        "sections": [],
    }

    header_done  = False
    header_count = 0
    section_lines = []
    current_section = None
    i = 0

    while i < len(lines):
        line = lines[i]

        if not header_done:
            stripped = line.strip()
            if stripped:
                if header_count == 0:
                    result["name"] = _clean_name(stripped)
                    header_count += 1
                elif header_count == 1:
                    result["contact"] = stripped
                    header_count += 1
                elif header_count == 2:
                    header_done = True
                    if stripped.startswith("## "):
                        # Some CVs write the headline as a heading. It is a headline
                        # only if another heading follows before any body text.
                        following = next((l.strip() for l in lines[i + 1:] if l.strip()), "")
                        if not following.startswith("## "):
                            continue  # a real section: parse it below, no headline
                    result["headline"] = _strip_md(stripped)
                    header_count += 1
            i += 1
            continue

        if line.startswith("## "):
            if current_section is not None:
                result["sections"].append({
                    "title": current_section,
                    "lines": section_lines,
                })
            current_section = line[3:].strip()
            section_lines = []
        else:
            if current_section is not None:
                section_lines.append(line)

        i += 1

    if current_section is not None:
        result["sections"].append({
            "title": current_section,
            "lines": section_lines,
        })

    return result


# ---------------------------------------------------------------------------
# Document builder
# ---------------------------------------------------------------------------

def _add_section_heading(doc, title):
    p = doc.add_paragraph(style="Heading 2")
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(3)
    _plain_run(p, title.upper(), font_size=Pt(HEADING_PT), color=HEADING_COLOR, bold=True)
    _add_bottom_border(p)
    return p


def _add_bullet(doc, text):
    """A real Word bullet (List Bullet style)."""
    p = doc.add_paragraph(style="List Bullet")
    _plain_run(p, text)
    return p


def _add_experience_section(doc, lines):
    date_pattern = re.compile(
        r'\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|'
        r'Dez|Okt|Mai|Mrz|Mär|'
        r'Oca|Şub|Nis|Haz|Tem|Ağu|Eyl|Eki|Kas|Ara|'
        r'\d{4}|Heute|Present|Halen|Günümüz)\b', re.IGNORECASE
    )
    right_edge = Cm(text_width_cm(doc))

    i = 0
    while i < len(lines):
        line = lines[i].rstrip()

        if not line.strip():
            i += 1
            continue

        if line.startswith("- "):
            _add_bullet(doc, _strip_md(line[2:]))
            i += 1
            continue

        # Accept '**Company** · City' as well as 'Company | City'
        line = _strip_md(line).replace(" · ", " | ")
        next_line = lines[i + 1].rstrip() if i + 1 < len(lines) else ""
        if not next_line.startswith("- "):
            next_line = _strip_md(next_line).replace(" · ", " | ")

        if "|" in line and not line.startswith("- ") and (date_pattern.search(next_line) or "|" in next_line):
            # Company | Location line: company in bold, location plain
            p = doc.add_paragraph(style="Normal")
            p.paragraph_format.space_before = Pt(5)
            p.paragraph_format.space_after  = Pt(1)
            company, location = (part.strip() for part in line.split("|", 1))
            _plain_run(p, company, bold=True)
            if location:
                _plain_run(p, " | " + location)
            i += 1
        elif date_pattern.search(line) and "|" in line and i > 0:
            # Role | Dates line: role in italic, dates right-aligned on the same line
            p = doc.add_paragraph(style="Normal")
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after  = Pt(1)
            role, dates = (part.strip() for part in line.rsplit("|", 1))
            _plain_run(p, role, italic=True)
            if dates:
                p.paragraph_format.tab_stops.add_tab_stop(right_edge, WD_TAB_ALIGNMENT.RIGHT)
                _plain_run(p, "\t" + dates, color=RGBColor(80, 80, 80))
            i += 1
        else:
            p = doc.add_paragraph(style="Normal")
            _plain_run(p, line)
            i += 1


def _add_simple_section(doc, lines):
    for line in lines:
        line = line.rstrip()
        if not line.strip():
            continue
        if line.startswith("- "):
            _add_bullet(doc, line[2:])
        else:
            bold_match = re.match(r'^\*\*(.+?)\*\*:?\s*(.*)', line)
            if bold_match:
                p = doc.add_paragraph(style="Normal")
                # Avoid double colons if the bold text ends with :
                bold_text = bold_match.group(1).rstrip(':')
                _plain_run(p, bold_text + ": ", bold=True)
                if bold_match.group(2):
                    _plain_run(p, bold_match.group(2))
            else:
                colon_match = re.match(r'^([^:\n]{3,40}):\s+(.+)', line)
                p = doc.add_paragraph(style="Normal")
                if colon_match and len(colon_match.group(1).split()) <= 5:
                    _plain_run(p, colon_match.group(1) + ": ", bold=True)
                    _plain_run(p, colon_match.group(2))
                else:
                    _plain_run(p, line)


# ---------------------------------------------------------------------------
# Main render function
# ---------------------------------------------------------------------------

def _height_pt(data: dict, body_pt: float) -> float:
    """Roughly how high the CV gets with this body size."""
    width = (PAGE_W_CM / 2.54 - 2 * MARGIN_IN) * 72
    height = 65.0                                                   # name, contact line, headline
    for section in data["sections"]:
        height += 25                                                # heading
        for line in filter(str.strip, section["lines"]):
            room = width - (18 if line.startswith("- ") else 0)
            height += math.ceil(len(line) * body_pt * 0.45 / room) * body_pt * 1.22 + 2
    return height


def _body_size(data: dict) -> float:
    """The largest body size that needs no more pages than the smallest one."""
    page = (PAGE_H_CM / 2.54 - 2 * MARGIN_IN) * 72
    pages = math.ceil(_height_pt(data, BODY_PT) / page)
    return next((size for size in (10, 9.5) if _height_pt(data, size) <= pages * page * 0.95), BODY_PT)


def _lists_jobs(lines: list[str]) -> bool:
    """The section has entries written like jobs: 'Company | Place', then 'Position | 2014 - 2017'."""
    filled = [line for line in lines if line.strip()]
    return any("|" in a and not a.startswith("- ") and re.search(r"\|[^|]*\b(?:19|20)\d\d\b", b) and not b.startswith("- ")
               for a, b in zip(filled, filled[1:]))


def render(md_path: str) -> str:
    md_path = os.path.abspath(md_path)
    if not os.path.isfile(md_path):
        raise FileNotFoundError(f"Markdown file not found: {md_path}")

    with open(md_path, encoding="utf-8") as f:
        text = f.read()

    data = _parse(text)
    doc  = _setup_document(body_pt=_body_size(data))

    # --- Header ---
    if data["name"]:
        p = doc.add_paragraph(style="Heading 3")
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(2)
        _plain_run(p, data["name"], font_size=Pt(NAME_PT), bold=True)

    if data["contact"]:
        _render_contact_line(doc, data["contact"])

    if data["headline"]:
        p = doc.add_paragraph(style="Normal")
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(4)
        _plain_run(p, data["headline"], font_size=Pt(HEADLINE_PT), bold=True)
        _add_bottom_border(p)

    # --- Sections ---
    experience_keys = languages.experience_headings()

    # Detect and extract footer (last line of last section matching "City, Month Year")
    footer_text = ""
    if data["sections"]:
        last_sec = data["sections"][-1]
        non_empty = [l for l in last_sec["lines"] if l.strip()]
        if non_empty:
            candidate = non_empty[-1].strip()
            if re.match(r'^[A-Za-zÄÖÜäöüßÇĞİŞçğış\s]+,\s+\w+\s+\d{4}$', candidate):
                footer_text = candidate
                last_sec["lines"] = [l for l in last_sec["lines"]
                                     if l.strip() != candidate]

    for sec in data["sections"]:
        title = sec["title"]
        lines = sec["lines"]

        _add_section_heading(doc, title)

        if title.lower() in experience_keys or _lists_jobs(lines):
            _add_experience_section(doc, lines)
        else:
            _add_simple_section(doc, lines)

    # --- Footer ---
    if footer_text:
        p = doc.add_paragraph(style="Normal")
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        p.paragraph_format.space_before = Pt(8)
        _plain_run(p, footer_text, color=RGBColor(100, 100, 100))

    # --- Save ---
    out_path = os.path.splitext(md_path)[0] + ".docx"
    doc.save(out_path)
    return out_path


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python -m jobpilot.generator <path/to/cv.md>")
        sys.exit(1)

    try:
        out = render(sys.argv[1])
        print(f"Output: {out}")
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
