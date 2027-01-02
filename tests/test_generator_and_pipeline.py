import re
from datetime import date

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml.ns import qn

from jobpilot import db, generator, languages, llm, paths, plugins
from jobpilot.pipeline import base_cvs, health, score, tailor

CV_DE = """# Jane (JJ) Doe

München | jane@example.com | linkedin.com/in/janedoe

## Demand Planner | Supply Chain

## Berufsprofil

Erfahrene Demand Plannerin.

## Berufserfahrung

**Acme GmbH** · München
*Demand Planner* · Jan 2021 – heute
- **Absatzprognose** für drei Märkte verantwortet
- Bestände optimiert

## Sprachen

Deutsch, Englisch, Türkisch

München, November 2026
"""


def test_parse_handles_heading_style_header():
    data = generator._parse(CV_DE)
    assert data["name"] == "Jane Doe"
    assert data["headline"] == "Demand Planner | Supply Chain"
    assert [s["title"] for s in data["sections"]] == ["Berufsprofil", "Berufserfahrung", "Sprachen"]


def test_parse_without_headline_keeps_first_section():
    data = generator._parse("Jane Doe\nBerlin | jane@example.com\n\n## Summary\n\nText\n")
    assert data["headline"] == ""
    assert data["sections"][0]["title"] == "Summary"


def test_render_writes_clean_docx(tmp_path):
    md = tmp_path / "cv.md"
    md.write_text(CV_DE, encoding="utf-8")
    out = generator.render(str(md))
    text = "\n".join(p.text for p in Document(out).paragraphs)
    assert "Jane Doe" in text and "#" not in text and "**" not in text
    assert "Acme GmbH | München" in text
    assert "Absatzprognose für drei Märkte verantwortet" in text and "- Absatz" not in text
    assert "BERUFSERFAHRUNG" in text
    assert text.strip().endswith("München, November 2026")


def _rendered(tmp_path):
    md = tmp_path / "cv.md"
    md.write_text(CV_DE, encoding="utf-8")
    return Document(generator.render(str(md)))


def test_no_style_writes_underline_none(tmp_path):
    """WordPad shows a whole CV underlined when a style says `w:u w:val="none"`."""
    styles = _rendered(tmp_path).styles.element
    assert [u.get(qn("w:val")) for u in styles.iter(qn("w:u")) if u.get(qn("w:val")) == "none"] == []


def _border_below(paragraph) -> bool:
    return paragraph._p.pPr is not None and paragraph._p.pPr.find(qn("w:pBdr")) is not None


def test_cv_page_is_a4_with_half_inch_margins(tmp_path):
    section = _rendered(tmp_path).sections[0]
    assert (round(section.page_width.cm, 1), round(section.page_height.cm, 1)) == (21.0, 29.7)
    for margin in (section.top_margin, section.bottom_margin, section.left_margin, section.right_margin):
        assert margin.inches == 0.5


def test_cv_header_fonts_sizes_alignment_and_rule(tmp_path):
    doc = _rendered(tmp_path)
    name, contact, headline = doc.paragraphs[:3]
    assert name.text == "Jane Doe" and name.alignment == WD_ALIGN_PARAGRAPH.CENTER
    run = name.runs[0]
    assert (run.font.name, run.font.size.pt, run.bold) == ("Calibri", 18, True)
    assert contact.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert {r.font.size.pt for r in contact.runs} == {9}
    assert contact._p.xpath(".//w:hyperlink//w:sz[@w:val='18']")        # links are 9 pt too
    assert headline.text == "Demand Planner | Supply Chain"
    assert headline.alignment == WD_ALIGN_PARAGRAPH.CENTER and _border_below(headline)
    assert headline.runs[0].font.size.pt == 10 and headline.runs[0].font.name == "Calibri"


def test_cv_section_headings_are_uppercase_with_rule(tmp_path):
    doc = _rendered(tmp_path)
    headings = [p for p in doc.paragraphs if p.style.name == "Heading 2"]
    assert [h.text for h in headings] == ["BERUFSPROFIL", "BERUFSERFAHRUNG", "SPRACHEN"]
    for h in headings:
        run = h.runs[0]
        assert (run.font.name, run.font.size.pt, run.bold) == ("Calibri", 10, True)
        assert str(run.font.color.rgb) == "111111"
        assert _border_below(h)
        assert (h.paragraph_format.space_before.pt, h.paragraph_format.space_after.pt) == (8, 3)


def test_cv_body_bullets_and_experience_entries(tmp_path):
    doc = _rendered(tmp_path)
    body = next(p for p in doc.paragraphs if p.text.startswith("Erfahrene"))
    assert body.runs[0].font.size.pt == 10 and body.runs[0].font.name == "Calibri"
    bullets = [p for p in doc.paragraphs if p.style.name == "List Bullet"]
    assert [b.text for b in bullets] == ["Absatzprognose für drei Märkte verantwortet", "Bestände optimiert"]
    assert all(b.runs[0].font.size.pt == 10 for b in bullets)
    # the style carries real Word numbering, not a typed "- "
    styles = doc.styles.element
    bullet_style = doc.styles["List Bullet"].element
    assert bullet_style.xpath(".//w:numPr") and styles is not None
    company = next(p for p in doc.paragraphs if p.text.startswith("Acme GmbH"))
    assert company.runs[0].bold and company.runs[0].text == "Acme GmbH"
    role = next(p for p in doc.paragraphs if p.text.startswith("Demand Planner	"))
    assert role.runs[0].italic and role.runs[0].text == "Demand Planner"
    assert role.text.endswith("Jan 2021 – heute")
    assert role.paragraph_format.tab_stops[0].alignment == WD_TAB_ALIGNMENT.RIGHT


def test_body_is_larger_only_when_the_cv_gets_no_longer():
    def data(lines):
        return {"sections": [{"title": "Experience", "lines": ["- " + "word " * 20] * lines}]}
    sizes = [generator._body_size(data(n)) for n in range(5, 130)]
    assert sizes[0] == 10 and 9 in sizes
    page = (generator.PAGE_H_CM / 2.54 - 2 * generator.MARGIN_IN) * 72
    for n, size in zip(range(5, 130), sizes):
        assert generator._height_pt(data(n), size) // page <= generator._height_pt(data(n), 9) // page


def test_other_sections_with_jobs_look_like_the_experience(tmp_path):
    md = tmp_path / "cv.md"
    md.write_text(CV_DE.replace("## Sprachen", "## Weitere Erfahrung\n\nDemo AG | Ulm\nAssistenz | 2014 - 2017\n- Ablage\n\n"
                                "## Ausbildung\n\nB.Sc. | Uni Ulm\nAbitur | Ulm\n\n## Sprachen"), encoding="utf-8")
    paragraphs = Document(generator.render(str(md))).paragraphs
    assert next(p for p in paragraphs if p.text == "Demo AG | Ulm").runs[0].bold
    assert next(p for p in paragraphs if p.text == "Assistenz\t2014 - 2017").runs[0].italic
    assert not next(p for p in paragraphs if p.text == "B.Sc. | Uni Ulm").runs[0].bold


def test_languages_cover_three_locales():
    assert languages.codes() == ["en", "de", "tr", "es"]
    assert {"berufserfahrung", "iş deneyimi", "professional experience"} <= languages.experience_headings()
    assert languages.get("xx").code == "en"
    assert languages.format_date("de", 2026, 11, 15) == "15. November 2026"
    assert languages.format_date("tr", 2026, 11, 15) == "15 Kasım 2026"


CV_ES = """# Lucía Marín

Madrid | lucia@example.com | linkedin.com/in/luciamarin

## Analista de cadena de suministro | Logística

## Resumen profesional

Analista con experiencia en logística.

## Experiencia profesional

**Almacenes Norte S.A.** · Madrid
*Analista* · enero 2021 – Actualidad
- **Previsión de demanda** para tres mercados

## Idiomas

Español, Inglés
"""


def test_spanish_cv_parses_and_renders(tmp_path):
    es = languages.get("es")
    assert es.native == "Español" and es.headings["education"] == "Formación"
    assert languages.format_date("es", 2026, 11, 15) == "15 de noviembre de 2026"
    assert "experiencia profesional" in languages.experience_headings()
    for banned in ("foto", "fecha de nacimiento", "DNI"):
        assert banned in es.cv_rules
    data = generator._parse(CV_ES)
    assert data["headline"] == "Analista de cadena de suministro | Logística"
    assert [s["title"] for s in data["sections"]] == ["Resumen profesional", "Experiencia profesional", "Idiomas"]
    md = tmp_path / "cv.md"
    md.write_text(CV_ES, encoding="utf-8")
    text = "\n".join(p.text for p in Document(generator.render(str(md))).paragraphs)
    assert "Lucía Marín" in text and "EXPERIENCIA PROFESIONAL" in text and "Almacenes Norte S.A. | Madrid" in text


def test_scoring_run_end_to_end(fake_llm, master_cv, capsys):
    db.insert_job("Demand Planner", "Müller's AG", "Köln", "Forecasting, SAP", "https://example.com/a")
    db.insert_job("Analyst", "Beta", "Leipzig", "SQL", "https://example.com/b")
    fake_llm.answers += [
        '{"score": 9, "reason": "It\'s a fit", "role_profile": 2, "matched": ["Forecasting"], "missing": []}',
        "this is not json",
    ]
    scored, errors = score.score_new_jobs(limit=10)
    assert (scored, errors) == (1, 1)
    good = db.get_jobs_by_status("scored")[0]
    assert good["notes"] == "It's a fit" and good["match_score"] == 9
    assert len(db.get_jobs_by_status("new")) == 1          # the failed one stays 'new'
    assert "Top match: Demand Planner at Müller's AG" in capsys.readouterr().out


def test_base_cv_build_and_tailor(fake_llm, master_cv, profiles):
    fake_llm.answers.append("Alex Demo\nMunich | alex@example.com\nDemand Planner\n\n## Profesyonel Özet\n\nÖzet.\n")
    pid = profiles[0]["id"]
    built, requested = base_cvs.build([(pid, "tr")])
    assert (built, requested) == (1, 1)
    rec = db.get_role_cvs()[(pid, "tr")]
    assert rec["cv_path"] == f"cv_outputs/base/profile_{pid}_supply_chain_analyst_tr.docx"
    assert paths.resolve(rec["cv_path"]).exists()

    db.insert_job("Planlamacı / Şef", "Örnek A.Ş.", "İstanbul", "JD", "https://example.com/c",
                  role_profile=pid, language="tr")
    job = db.get_jobs_by_status("new")[0]
    fake_llm.answers.append("Alex Demo\nMunich | alex@example.com\nDemand Planner\n\n## Profesyonel Özet\n\nUyarlanmış.\n")
    rel = tailor.tailor_job(job["id"])
    assert rel.endswith(f"_tr_{job['id']}_tailored.docx") and paths.resolve(rel).exists()
    assert db.get_job(job["id"])["cv_path"] == rel
    assert "Turkish" in fake_llm.prompts[-1] and "Örnek A.Ş." in fake_llm.prompts[-1]


def test_health_check_runs_without_ai_calls(fake_llm, master_cv, capsys):
    passed, total = health.run()
    out = capsys.readouterr().out
    assert "Role profiles" in out and total >= 6 and passed >= 4
    assert fake_llm.prompts == []


def test_plugin_registry_is_idempotent():
    before = len(plugins.tabs)
    plugins.register_tab("Demo", lambda: None)
    plugins.register_tab("Demo", lambda: None)
    assert len(plugins.tabs) == before + 1
    plugins.tabs.pop()
    assert plugins.load_plugins() == []        # disabled in tests via JOBPILOT_DISABLE_PLUGINS


# --- wording and closing line of a written CV ----------------------------------------

PLAIN_CV = "Alex Demo\nBerlin, Germany | alex@example.com\nPlaner\n\n## Sprachen\n\nDeutsch (C1)"


@pytest.mark.parametrize("answer, contact, end", [
    (PLAIN_CV + "\n\nBerlin, Dezember 2024", {"location": "Berlin, Germany"}, "Deutsch (C1)\n\nBerlin, "),   # wrong year
    (PLAIN_CV, {"location": "Köln (remote)"}, "Deutsch (C1)\n\nKöln, "),
    (PLAIN_CV, {}, "Deutsch (C1)\n\nBerlin, "),                                    # from the contact line of the CV
])
def test_a_german_cv_closes_with_todays_date(fake_llm, answer, contact, end):
    fake_llm.answers.append(answer)
    cv = llm.tailor_cv({"title": "Planer"}, "Alex Demo", [], contact, None, "de")
    today = date.today()
    assert cv.endswith(end + languages.format_date("de", today.year, today.month))
    assert len(re.findall(r"^\S+, \w+ \d{4}$", cv, re.MULTILINE)) == 1


@pytest.mark.parametrize("answer, lang", [
    ("Alex Demo\nalex@example.com | +49 30 1234567\n\n## Sprachen\n\nDeutsch", "de"),    # no place known: no line
    (PLAIN_CV, "en"),
])
def test_no_closing_line_without_a_place_or_in_other_languages(fake_llm, answer, lang):
    fake_llm.answers.append(answer)
    assert llm.tailor_cv({"title": "Planer"}, "Alex Demo", [], {}, None, lang) == answer


@pytest.mark.parametrize("written", [
    "Berlin, Deutschland | +49 30 1234567 | alex@alexdemo.com | LinkedIn | Website",                 # bare words
    "Berlin, Deutschland | +49 30 1234567 | alex@alexdemo.com",                                      # left out
    "Berlin, Deutschland | +49 30 1234567 | alex@alexdemo.com | LinkedIn (https://www.linkedin.com/in/alexdemo/) | "
    "Webseite (https://alexdemo.com/)",
    "Berlin, Deutschland | +49 30 1234567 | alex@alexdemo.com | https://www.linkedin.com/in/alexdemo | https://alexdemo.com",
])
def test_linkedin_and_website_are_links_whatever_the_ai_writes(fake_llm, tmp_path, written):
    contact = {"location": "Berlin, Germany", "email": "alex@alexdemo.com", "phone": "+49 30 1234567",
               "linkedin_url": "https://www.linkedin.com/in/alexdemo", "website": "https://alexdemo.com"}
    fake_llm.answers.append(f"Alex Demo\n{written}\nPlaner\n\n## Sprachen\n\nDeutsch")
    md = tmp_path / "cv.md"
    md.write_text(llm.tailor_cv({"title": "Planer"}, "Alex Demo", [], contact, None, "de"), encoding="utf-8")
    line = Document(generator.render(str(md))).paragraphs[1]
    assert line.text == "Berlin, Deutschland  |  +49 30 1234567  |  alex@alexdemo.com  |  linkedin.com/in/alexdemo  |  alexdemo.com"
    assert [link.url for link in line.hyperlinks] == ["mailto:alex@alexdemo.com", "https://www.linkedin.com/in/alexdemo",
                                                      "https://alexdemo.com"]


def test_link_words_without_an_address_are_left_out(fake_llm):
    fake_llm.answers.append("Alex Demo\nBerlin | alex@example.com | LinkedIn | Webseite\nPlanner")
    assert "\nBerlin | alex@example.com\nPlanner" in llm.tailor_cv({"title": "Planner"}, "Alex Demo", [], {}, None, "en")


def test_cv_prompts_forbid_added_skills_and_left_over_english(fake_llm):
    fake_llm.answers += ["x"] * 3
    llm.tailor_cv({"title": "Planner"}, "Alex Demo", [], {}, None, "es")
    llm.build_base_cv("Alex Demo", [], {}, {"name": "Planner"}, "tr")
    llm.build_base_cv("Alex Demo", [], {}, {"name": "Planner"}, "en")
    spanish, turkish, english = fake_llm.prompts
    assert all("Never add a skill" in p for p in fake_llm.prompts)
    assert "every ordinary word into Spanish" in spanish and "every ordinary word into Turkish" in turkish
    assert "every ordinary word" not in english
