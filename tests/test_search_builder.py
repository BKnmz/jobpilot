"""Generated searches (link formats, country from place, sync) and language detection."""
import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest

from jobpilot import db, languages, paths, portals, search_builder as sb

ROLE = {"id": 1, "name": "Supply Chain Planner"}


def _platforms(place, default=""):
    return [s["platform"] for s in sb.build_searches([ROLE], place, default)]


# ----- link builders -----

def test_linkedin_puts_the_place_into_the_keywords():
    url = sb.linkedin_url("supply chain planner", "Frankfurt am Main")
    assert url == ("https://www.linkedin.com/jobs/search/?keywords="
                   "supply%20chain%20planner%20in%20Frankfurt%20am%20Main&f_TPR=r604800")
    query = parse_qs(urlsplit(sb.linkedin_url("planner", "İzmir", remote=True, past_week=False)).query)
    assert query == {"keywords": ["planner remote in İzmir"]}


def test_stepstone_umlauts_spaces_and_special_characters():
    assert sb.stepstone_url("Disponent für Logistik", "Köln") == (
        "https://www.stepstone.de/jobs/disponent-f%C3%BCr-logistik/in-k%C3%B6ln?ag=age_7")
    assert sb.stepstone_url("C++ / C# Planner (m/w/d)", "Frankfurt am Main", past_week=False) == (
        "https://www.stepstone.de/jobs/c++-c%23-planner-m-w-d/in-frankfurt-am-main")
    assert "/in-deutschland" in sb.stepstone_url("planner")


def test_infojobs_and_kariyer_links():
    assert sb.infojobs_url("planificador de producción", 33) == (
        "https://www.infojobs.net/ofertas-trabajo?keyword=planificador%20de%20producci%C3%B3n"
        "&provinceIds=33&searchByType=province&countryIds=17&sinceDate=_7_DAYS")
    assert "provinceIds" not in sb.infojobs_url("analista", past_week=False)
    assert sb.kariyer_url("planlama uzmanı", "İstanbul") == (
        "https://www.kariyer.net/is-ilanlari/istanbul?kw=planlama%20uzman%C4%B1&date=7g")
    assert "/is-ilanlari/eskisehir?" in sb.kariyer_url("analist", "Eskişehir")


def test_every_link_is_a_search_page_of_its_portal():
    for place in ("Köln", "Ankara", "Madrid"):
        for s in sb.build_searches([ROLE], place):
            assert portals.search_portal_for(s["search_url"]).name == s["platform"]


@pytest.mark.parametrize("generated, after_redirect", [
    (sb.linkedin_url("supply chain planner", "Frankfurt am Main"),
     "https://www.linkedin.com/jobs/search-results/?keywords=supply+chain+planner+in+Frankfurt+am+Main&f_TPR=r604800"),
    (sb.kariyer_url("planlama uzmanı", "İstanbul"),
     "https://www.kariyer.net/is-ilanlari/istanbul?ct=34,82&kw=planlama%20uzman%C4%B1&date=7g"),
])
def test_tab_after_redirect_still_matches_the_search(generated, after_redirect):
    portal = portals.for_url(generated)
    assert portal.search_key(generated) == portal.search_key(after_redirect)


def test_kariyer_keeps_city_codes_when_the_path_has_no_city():
    key = portals.kariyer.PORTAL.search_key
    assert key("https://www.kariyer.net/is-ilanlari?kw=a&ct=6") != key("https://www.kariyer.net/is-ilanlari?kw=a&ct=35")


# ----- country from place -----

@pytest.mark.parametrize("place, country", [
    ("München", "DE"), ("munich", "DE"), ("Frankfurt am Main", "DE"), ("Deutschland", "DE"),
    ("İzmir", "TR"), ("izmir", "TR"), ("Istanbul, Türkiye", "TR"), ("Turkey", "TR"),
    ("Málaga", "ES"), ("A Coruña", "ES"), ("España", "ES"), ("Somewhere, Spain", "ES"),
    ("Vienna", "AT"), ("Remote, Germany", "DE"),
])
def test_country_from_place(place, country):
    assert sb.country_of(place, "US") == country


def test_unknown_and_remote_use_the_default_country():
    assert sb.country_of("Smalltown", "DE") == "DE"
    assert sb.country_of("Remote", "Türkiye") == "TR"
    assert sb.country_of("Smalltown") == ""
    assert sb.parse_place("Remote").remote


# ----- portals per country -----

def test_portals_by_country():
    assert _platforms("Berlin") == ["linkedin", "stepstone"]
    assert _platforms("Ankara") == ["linkedin", "kariyer"]
    assert _platforms("Madrid") == ["linkedin", "infojobs"]
    assert _platforms("Spain") == ["linkedin", "infojobs"]
    assert _platforms("Paris") == ["linkedin"]
    assert _platforms("Smalltown") == ["linkedin"]
    assert _platforms("Smalltown", "DE") == ["linkedin", "stepstone"]


def test_no_guessed_links():
    assert _platforms("Remote", "DE") == ["linkedin"]
    assert _platforms("Smalltown", "ES") == ["linkedin"]        # no province id
    assert _platforms("Türkiye") == ["linkedin"]                # Kariyer.net without a city is unverified


def test_search_fields_and_duplicate_roles():
    found = sb.build_searches([ROLE, {"id": 2, "name": "supply chain planner"}, ROLE], "Muenchen")
    stepstone = [s for s in found if s["platform"] == "stepstone"]
    assert len(stepstone) == 1 and stepstone[0]["role_profile"] == 1
    assert stepstone[0]["language"] == "de"
    assert "in-m%C3%BCnchen" in stepstone[0]["search_url"]
    remote = sb.build_searches([ROLE], "Remote", "DE")[0]["search_url"]
    assert parse_qs(urlsplit(remote).query)["keywords"] == ["Supply Chain Planner remote in Germany"]


# ----- sync -----

def _by_url():
    return {s["search_url"]: s for s in db.get_all_searches()}


def test_sync_adds_removes_and_never_touches_pasted_searches():
    berlin = sb.build_searches([ROLE], "Berlin")
    pasted_url = berlin[0]["search_url"]                       # same link as a generated one
    db.insert_search("linkedin", 7, pasted_url, "My own", "en")
    db.insert_search("stepstone", 7, "https://www.stepstone.de/jobs/analyst/in-bonn", "Also mine", "de")
    mine = [s for s in db.get_all_searches()]

    db.sync_auto_searches(berlin)
    db.sync_auto_searches(berlin)                              # twice: nothing doubles
    rows = _by_url()
    assert len(rows) == 3
    assert rows[berlin[1]["search_url"]]["auto"] == 1

    madrid = sb.build_searches([ROLE], "Madrid")
    db.sync_auto_searches(madrid)
    rows = _by_url()
    assert berlin[1]["search_url"] not in rows                 # no jobs: deleted
    assert {s["search_url"] for s in madrid} <= set(rows)
    db.sync_auto_searches([])
    assert sorted(db.get_all_searches(), key=lambda s: s["id"]) == sorted(mine, key=lambda s: s["id"])


def test_sync_keeps_searches_with_jobs_and_brings_them_back():
    berlin = sb.build_searches([ROLE], "Berlin")
    db.sync_auto_searches(berlin)
    sid = _by_url()[berlin[0]["search_url"]]["id"]
    db.mark_searches_opened([sid])
    db.insert_job("Planner", "Example", "Berlin", "", "https://example.org/1", 1, "de", search_id=sid)

    db.sync_auto_searches([])
    assert [s["id"] for s in db.get_all_searches()] == [sid]
    assert db.get_active_searches() == []

    db.sync_auto_searches(berlin)
    row = _by_url()[berlin[0]["search_url"]]
    assert (row["id"], row["active"], row["auto"], row["last_opened_at"]) == (sid, 1, 1, None)


def test_sync_leaves_a_switched_off_search_off():
    berlin = sb.build_searches([ROLE], "Berlin")
    db.sync_auto_searches(berlin)
    db.toggle_search(db.get_all_searches()[0]["id"])
    db.sync_auto_searches(berlin)
    assert len(db.get_active_searches()) == len(berlin) - 1


def test_a_site_switched_off_stays_off_for_new_job_titles():
    berlin = sb.build_searches([ROLE], "Berlin")
    db.sync_auto_searches(berlin)
    other = sb.build_searches([{"id": 2, "name": "Data Analyst"}], "Berlin")
    db.toggle_search(_by_url()[berlin[0]["search_url"]]["id"])           # LinkedIn off
    db.sync_auto_searches(other)
    assert {s["platform"]: s["active"] for s in db.get_all_searches()} == {"linkedin": 0, "stepstone": 1}

    db.sync_auto_searches(sb.build_searches([ROLE], "Remote"))           # LinkedIn is the only site here
    assert [(s["platform"], s["active"]) for s in db.get_all_searches()] == [("linkedin", 1)]


def test_old_database_gets_the_auto_column():
    paths.DB_PATH.unlink()
    conn = sqlite3.connect(paths.DB_PATH)
    conn.execute("CREATE TABLE searches (id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, "
                 "role_profile INTEGER, search_url TEXT UNIQUE, label TEXT, language TEXT, active INTEGER DEFAULT 1)")
    conn.execute("INSERT INTO searches (platform, search_url, label) VALUES ('linkedin', 'https://x', 'old')")
    conn.commit()
    conn.close()
    db.init_db()
    db.init_db()
    [row] = db.get_all_searches()
    assert (row["label"], row["auto"], row["active"]) == ("old", 0, 1)


# ----- language detection -----

SAMPLES = {
    "en": "We are looking for a planner to join our team. You will work with the sales team and report to "
          "the head of logistics.",
    "de": "Wir suchen eine Person für die Planung. Du arbeitest mit dem Vertrieb und bist für die "
          "Termine der Lieferungen zuständig.",
    "tr": "Ekibimiz için bir planlama uzmanı arıyoruz. Satış ve lojistik ekipleri ile çalışacak, en az üç "
          "yıl deneyim sahibi olan adaylar tercihen değerlendirilecektir. Bu pozisyon için SAP gerekli.",
    "es": "Buscamos una persona para el equipo de planificación. Trabajarás con los proveedores y la "
          "dirección de logística en un entorno internacional.",
}


@pytest.mark.parametrize("code", SAMPLES)
def test_detects_each_language(code):
    assert languages.detect(SAMPLES[code]) == code


def test_german_ad_with_many_english_terms_is_german():
    text = ("Senior Supply Chain Planner (m/w/d). Du bist im Team Demand Planning für das Forecasting und "
            "Reporting zuständig. Skills: Stakeholder Management, Supply Chain Analytics, SAP APO, Power BI, "
            "Lean Management, Mindset und Ownership. Wir bieten dir Remote Work und ein Onboarding mit Buddy.")
    assert languages.detect(text) == "de"


@pytest.mark.parametrize("text", [None, "", "Planner", "Wir suchen dich und dein Team",
                                  "SAP APO, Power BI, Lean, Forecasting, Reporting, Onboarding",
                                  "Nous cherchons un profil de la logistique en CDI, un poste que se partage "
                                  "entre le site de Lyon et de Paris, en équipe."])
def test_detect_is_unsure(text):
    assert languages.detect(text) is None


def test_language_is_set_when_the_description_is_stored():
    db.insert_job("A", "B", "C", SAMPLES["de"], "https://example.org/a", language="en")
    db.insert_job("A", "B", "C", "Planner", "https://example.org/b", language="es")
    db.insert_listed_job("A", "B", "C", "https://example.org/c", language="en")
    db.insert_listed_job("A", "B", "C", "https://example.org/d", language="en")
    db.complete_listed_job("https://example.org/c", SAMPLES["tr"])
    db.complete_listed_job("https://example.org/d", "SAP, Power BI")
    with db._connect() as conn:
        found = dict(conn.execute("SELECT source_url, language FROM jobs").fetchall())
    assert [found[f"https://example.org/{x}"] for x in "abcd"] == ["de", "es", "tr", "en"]
