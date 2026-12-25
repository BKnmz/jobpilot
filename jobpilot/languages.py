"""
languages.py — everything that differs per output language.

Adding a language means adding one entry to LANGUAGES. CVs are written
directly in the target language by the model, never translated from English.
"""
import re
from collections import Counter
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Language:
    code: str
    name: str            # English name, used in prompts
    native: str          # shown in the UI
    headings: dict       # CV section headings, in output order
    cv_rules: str        # conventions the CV writer must follow
    present: str         # word for an ongoing job ("Present")
    months: tuple        # month names, for dated letters and footers
    experience_aliases: tuple = field(default_factory=tuple)


LANGUAGES: dict[str, Language] = {
    "en": Language(
        code="en",
        name="English",
        native="English",
        headings={
            "summary": "Professional Summary",
            "experience": "Professional Experience",
            "education": "Education",
            "certifications": "Certifications",
            "skills": "Skills",
            "languages": "Languages",
        },
        cv_rules=(
            "Write entirely in English. No photo, no date of birth, no marital status. "
            "Use strong, plain verbs; no first-person pronouns in bullets."
        ),
        present="Present",
        months=("January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December"),
        experience_aliases=("experience", "work experience", "professional experience"),
    ),
    "de": Language(
        code="de",
        name="German",
        native="Deutsch",
        headings={
            "summary": "Berufsprofil",
            "experience": "Berufserfahrung",
            "education": "Ausbildung",
            "certifications": "Zertifizierungen",
            "skills": "Kernkompetenzen",
            "languages": "Sprachen",
        },
        cv_rules=(
            "Schreibe vollständig auf Deutsch, mit korrekten Umlauten und ß. "
            "Fachbegriffe, die im Deutschen üblicherweise auf Englisch verwendet werden "
            "(z. B. Software, Marketing, Know-how, Team Lead), bleiben auf Englisch. "
            "Alles andere übersetzen, auch bei den Kompetenzen und in Klammern: Risikomanagement, nicht "
            "Risk Management; Prozessverbesserung, nicht Process Improvement; Grundkenntnisse, nicht basic; "
            "Lenkungsausschuss, nicht Steering Committee. "
            "Kein Foto, kein Geburtsdatum, kein Familienstand. "
            "Stichpunkte im Nominalstil oder mit Verb am Anfang, ohne 'ich'."
        ),
        present="heute",
        months=("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
                "August", "September", "Oktober", "November", "Dezember"),
        experience_aliases=("berufserfahrung", "berufliche erfahrung", "berufspraxis"),
    ),
    "tr": Language(
        code="tr",
        name="Turkish",
        native="Türkçe",
        headings={
            "summary": "Profesyonel Özet",
            "experience": "İş Deneyimi",
            "education": "Eğitim",
            "certifications": "Sertifikalar",
            "skills": "Yetkinlikler",
            "languages": "Diller",
        },
        cv_rules=(
            "Tamamen Türkçe yaz; Türkçe karakterleri (ç, ğ, ı, İ, ö, ş, ü) doğru kullan. "
            "Türkçede İngilizce kullanılan teknik terimler (ör. Software, Marketing, "
            "Roadmap) İngilizce kalsın. Geri kalan her şeyi, yetkinliklerde ve parantez içinde de, "
            "Türkçeye çevir (ör. risk yönetimi, özet tablolar, temel düzey, yürütme kurulu, iş akışı, "
            "zaman planı) ve İngilizce karşılığını yanına yazma. Fotoğraf, doğum tarihi, medeni durum, T.C. kimlik "
            "numarası ve askerlik bilgisi ekleme. Maddelerde 'ben' kullanma; kısa, "
            "sonuç odaklı ifadeler yaz."
        ),
        present="Halen",
        months=("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
                "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"),
        experience_aliases=("iş deneyimi", "deneyim", "iş tecrübesi", "profesyonel deneyim"),
    ),
    "es": Language(
        code="es",
        name="Spanish",
        native="Español",
        headings={
            "summary": "Resumen profesional",
            "experience": "Experiencia profesional",
            "education": "Formación",
            "certifications": "Certificaciones",
            "skills": "Competencias",
            "languages": "Idiomas",
        },
        cv_rules=(
            "Escribe todo en español, con tildes y ñ correctas. Los términos técnicos que en "
            "español se usan habitualmente en inglés (p. ej. software, marketing, big data, "
            "Team Lead) se mantienen en inglés. Traduce todo lo demás, también en las competencias y entre "
            "paréntesis: gestión de riesgos, no risk management; tablas dinámicas, no pivot tables; básico, no "
            "basic; comité de dirección, no steering committee; línea de trabajo, no workstream. "
            "Sin foto, sin fecha de nacimiento, sin estado civil y sin número de DNI/NIE. "
            "Viñetas breves, orientadas a resultados, sin 'yo'."
        ),
        present="Actualidad",
        months=("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
                "agosto", "septiembre", "octubre", "noviembre", "diciembre"),
        experience_aliases=("experiencia", "experiencia laboral", "experiencia profesional",
                            "trayectoria profesional"),
    ),
}

DEFAULT_LANGUAGE = "en"


def get(code: str | None) -> Language:
    """Return the language for a code, falling back to English for unknown codes."""
    return LANGUAGES.get((code or "").lower(), LANGUAGES[DEFAULT_LANGUAGE])


def codes() -> list[str]:
    return list(LANGUAGES)


# Frequent function words that tell the four languages apart. Words common to two of them ("in",
# "die", "de" in Turkish) are left out or listed once; technical terms never count.
_COMMON_WORDS = {
    "en": frozenset("the and of to with for you your our we are is will be as or this that from have who".split()),
    "de": frozenset("der die das und mit für wir sie du dein deine ihr ist sind ein eine einen einer zu im den "
                    "dem des von auf bei oder auch als nicht werden unser unsere sowie dich dir bieten zur zum".split()),
    "tr": frozenset("ve bir bu için ile olarak olan veya gibi daha en çok her deneyim tercihen konusunda "
                    "sahip yıl gerekli aranan".split()),
    "es": frozenset("de la el los las y en con para que por un una su del se nuestro nuestra experiencia "
                    "como más".split()),
}
_MIN_HITS = 5
_SHARED = frozenset("de la en que un se".split())    # French uses these too: no proof of Spanish


def detect(text: str | None) -> str | None:
    """'en', 'de', 'tr' or 'es' from the common words of a text, None when unsure."""
    words = Counter(re.findall(r"[^\W\d_]+", (text or "").replace("İ", "i").lower()))
    scores = {code: sum(words[w] for w in common) for code, common in _COMMON_WORDS.items()}
    (best, hits), (_, second) = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:2]
    distinct = sum(1 for w in _COMMON_WORDS[best] if words[w] and w not in _SHARED)
    return best if hits >= _MIN_HITS and distinct >= 4 and hits >= 1.5 * second else None


def experience_headings() -> set[str]:
    """Lower-cased headings that mark the work-experience section in any language."""
    out: set[str] = set()
    for lang in LANGUAGES.values():
        out.add(lang.headings["experience"].lower())
        out.update(a.lower() for a in lang.experience_aliases)
    return out


def format_date(lang_code: str, year: int, month: int, day: int | None = None) -> str:
    """'15 November 2026' / '15. November 2026' / '15 Kasım 2026' / '15 de noviembre de 2026' (day optional)."""
    lang = get(lang_code)
    m = lang.months[month - 1]
    if day is None:
        return f"{m} de {year}" if lang.code == "es" else f"{m} {year}"
    if lang.code == "de":
        return f"{day}. {m} {year}"
    if lang.code == "es":
        return f"{day} de {m} de {year}"
    return f"{day} {m} {year}"
