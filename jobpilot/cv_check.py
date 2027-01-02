"""cv_check.py - compare a tailored CV with the CV it was written from. Plain rules, no AI call.

The prompt forbids skills the source CV does not name, but models copy them from the job ad anyway.
check() takes such skills out again, puts back skills of the source CV that the ad names, and reports
what is left for the user to look at."""
import difflib
import re

from . import languages

# Words that decide nothing: small words, norm bodies ("ISO/IEC 17025" is "ISO 17025"), makers, fillers.
_IGNORED = {"and", "or", "of", "the", "for", "with", "in", "to", "on", "und", "oder", "für", "mit", "von", "ve", "ile",
            "için", "y", "o", "de", "con", "en", "para", "iec", "din", "sae", "microsoft", "ms", "google", "atlassian",
            "skills", "tools", "knowledge", "experience"}
_WORD = re.compile(r"[^\W_]+(?:[+#]+|(?<=\d)[.,]\d+)?")
# Short forms that differ between the languages, so a translated CV may have them without the source.
_TRANSLATED_CODES = {"AI", "KI", "YZ", "IA", "EU", "AB", "UE", "IT", "BT", "TI", "HR", "IK"}
_CODE = re.compile(r"\b(?:[A-Z]{2,}[A-Z0-9]*|[A-Z]*\d{4,})\b")
# Words for a level. A CV that does not use them should not get them from the AI.
_LEVELS = {"expert", "specialist", "senior", "lead", "leader", "experte", "expertin", "spezialist", "spezialistin",
           "leiter", "leiterin", "uzman", "uzmanı", "kıdemli", "experto", "experta", "especialista", "líder"}
_FIGURE = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)(?: ?%|\+ (?:years?|jahren?|jahre|yıl|años?)\b)", re.IGNORECASE)


def _words(text: str) -> list[str]:
    return [w for w in (m.group().casefold() for m in _WORD.finditer(text)) if w not in _IGNORED]


def _same(a: str, b: str) -> bool:
    """Equal, or the same word in another form (testing / tests, R12 / 12)."""
    if a == b:
        return True
    if any(c.isdigit() for c in a + b):
        return (a.isdigit() or b.isdigit()) and a.lstrip("r") == b.lstrip("r")
    short, long = sorted((len(a), len(b)))
    start = max(4, short - 3)
    return short >= 4 and long - short <= 4 and a[:start] == b[:start]


def _passages(text: str) -> list[list[str]]:
    """The words of every line, and of every line with the next one: a PDF breaks sentences anywhere."""
    lines = [_words(line) for line in text.splitlines() if line.strip()]
    return lines + [a + b for a, b in zip(lines, lines[1:])]


def _named(skill: str, passages: list[list[str]]) -> bool:
    """One passage has all words of the skill. Words from all over a text do not make a skill."""
    words = _words(skill)
    return not words or any(all(any(_same(w, x) for x in p) for w in words) for p in passages)


def _split(line: str) -> tuple[str, list[str]]:
    """'Tools: SAP, Excel (Pivot, VBA)' -> ('Tools: ', ['SAP', 'Excel (Pivot, VBA)'])."""
    label = re.match(r"\s*(?:[-*•]\s+)?(?:\*\*[^*]+\*\*\s*:?|[^:,]{2,60}:)\s*", line)
    start = label.end() if label else 0
    return line[:start], [x.strip() for x in re.split(r"[,;](?![^(]*\))", line[start:]) if x.strip()]


def _respell(text: str, known: list[str]) -> str:
    """`text` the way the source CV writes it when only a few letters differ ('Heidelburg'). Never numbers."""
    if len(text) < 6 or any(c.isdigit() for c in text) or text in known:
        return text
    close = difflib.get_close_matches(text, [k for k in known if abs(len(k) - len(text)) <= 1], n=1, cutoff=0.85)
    return close[0] if close and close[0].casefold() != text.casefold() else text


def _fix_entry_lines(lines: list[str], source: str) -> None:
    """Small models misspell names. Lines such as 'Company | Place' only repeat the source CV."""
    known = list(dict.fromkeys(re.findall(r"[^\W\d_]+", source)))
    for i, line in enumerate(lines):
        if "|" in line and not line.startswith(("- ", "#")) and "@" not in line:
            lines[i] = re.sub(r"[^\W\d_]+", lambda m: _respell(m.group(), known), line)


def _claims(lines: list[str]) -> tuple[list[str], str]:
    """The parts of the headline, and headline plus summary as one text."""
    filled = [line.strip() for line in lines if line.strip()]
    headline = filled[2].strip("# *") if len(filled) > 2 and not filled[2].startswith("## ") else ""
    first = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
    summary = []
    for line in lines[first + 1:]:
        if line.startswith("## "):
            break
        summary.append(line)
    return [x.strip() for x in re.split(r"[|&,](?![^(]*\))", headline) if x.strip()], " ".join([headline, *summary])


def _skill_lines(lines: list[str]) -> list[int]:
    """Indexes of the filled lines under the skills heading."""
    headings = {lang.headings["skills"].casefold() for lang in languages.LANGUAGES.values()}
    found, inside = [], False
    for i, line in enumerate(lines):
        if line.startswith("## "):
            inside = line[3:].strip().casefold() in headings
        elif inside and line.strip():
            found.append(i)
    return found


def _source_skills(source: str) -> list[str]:
    """Skills the source CV lists as 'Label: a, b, c' or under a skills heading."""
    lines = source.splitlines()
    under_heading = set(_skill_lines(lines))
    out = []
    for i, line in enumerate(lines):
        label, items = _split(line)
        if (i in under_heading or label) and len(items) >= 3 and all(len(x) <= 40 for x in items):
            out += [x.rstrip(".") for x in items]
    return list(dict.fromkeys(out))


def check(cv: str, source: str, ad: str, certs: list[str], lang: str) -> tuple[str, dict]:
    """(corrected CV, report). report: removed / restored = skills, check = claims the source CV does not
    make (headline, level, short forms from the ad), figures = numbers of the source CV that are gone.

    In a CV written in another language than its source the skills are translated. There only skills
    with a number or a short form can be compared (ISO 17025, SQL)."""
    ad_lines = [set(_words(line)) for line in ad.splitlines()]
    known = source + "\n" + "\n".join(certs)
    passages, in_ad = _passages(known), _passages(ad)
    translated = (languages.detect(source) or lang) != lang
    lines = cv.splitlines()
    if not translated:
        _fix_entry_lines(lines, known)
    skill_lines = _skill_lines(lines)
    source_skills = _source_skills(source)
    report: dict = {"removed": [], "restored": [], "check": [], "figures": []}

    def unsupported(skill: str) -> bool:
        if translated:
            codes = " ".join(c for c in _CODE.findall(skill) if c not in _TRANSLATED_CODES)
            return bool(codes) and not _named(codes, passages)
        return not _named(skill, passages)

    for i in skill_lines:
        label, items = _split(lines[i])
        spelled = [_respell(x, source_skills) if unsupported(x) else x for x in items]
        kept = [x for x in spelled if not unsupported(x)]
        if kept != items:
            report["removed"] += [x for x in spelled if x not in kept]
            lines[i] = label + ", ".join(kept) if kept else ""

    written = _passages("\n".join(lines))
    filled = [i for i in skill_lines if lines[i]]
    if filled and not translated:
        present = [set(_words(x)) for i in filled for x in _split(lines[i])[1]]
        report["restored"] = [s for s in source_skills if not _named(s, written)
                              and any(words >= set(_words(s)) for words in ad_lines)
                              and not any(p and p <= set(_words(s)) for p in present)]    # "Python" is enough
        if report["restored"]:
            lines[filled[-1]] = ", ".join([lines[filled[-1]].rstrip(" ,."), *report["restored"]])

    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    codes = dict.fromkeys(c for c in _CODE.findall(text) if c not in _TRANSLATED_CODES and not re.fullmatch(r"(19|20)\d\d", c))
    headings = {w for line in lines if line.startswith("## ") for w in _words(line)}
    report["check"] = [c for c in codes if c.casefold() not in headings and _named(c, in_ad) and not _named(c, passages)]
    if not translated:
        headline, claims = _claims(lines)
        known_words = {w for p in passages for w in p}
        report["check"] += [x for x in headline if not _named(x, passages)]
        report["check"] += [w for w in dict.fromkeys(_words(claims)) if w in _LEVELS and w not in known_words
                            and not any(w in _words(x) for x in report["check"])]
    numbers = set(re.findall(r"\d+(?:[.,]\d+)?", text))
    report["figures"] = list(dict.fromkeys(m.group().strip() for m in _FIGURE.finditer(source) if m.group(1) not in numbers))
    return text, {key: value for key, value in report.items() if value}
