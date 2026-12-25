"""
search_builder.py - creates job site searches from a role and a place, so nobody has to build one
on the site and paste its link. Pure functions: no network, no database.

Link formats were checked live on 2026-12-24:
- LinkedIn drops a `location` parameter; it does read the place from the typed keywords.
- StepStone takes /jobs/<role>/in-<city> (or in-deutschland); `ag=age_7` is the past week.
- InfoJobs ignores a city in the path; it needs its numeric province id.
- Kariyer.net takes /is-ilanlari/<city>?kw=<role>; `date=7g` is the past week.
- Indeed is NOT generated: it answered with a bot check, so its format could not be verified.
"""
import re
import unicodedata
from dataclasses import dataclass
from typing import TypedDict
from urllib.parse import quote, urlencode


class GeneratedSearch(TypedDict):
    """The arguments of db.insert_search for one generated search."""
    platform: str
    role_profile: int
    search_url: str
    label: str
    language: str


@dataclass(frozen=True)
class Place:
    country: str     # ISO code such as "DE", "" when unknown
    city: str        # local name of a known city, else what was typed, "" for a whole country
    text: str        # what the user typed, without the word "remote"
    remote: bool


def _fold(text: str) -> str:
    """Lower case without accents, for comparing: 'İzmir' -> 'izmir', 'München' -> 'munchen'."""
    text = (text or "").replace("İ", "i").replace("ı", "i").casefold()
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", text))


_REMOTE_RE = re.compile(r"\b(remote|remoto|uzaktan|teletrabajo|home[ -]?office)\b", re.IGNORECASE)

# code -> names in English and the local language (plus German/Turkish/Spanish for the big three)
_COUNTRIES = {
    "DE": ("Germany", "Deutschland", "Almanya", "Alemania"),
    "TR": ("Turkey", "Türkiye", "Turkei", "Turquía"),
    "ES": ("Spain", "España", "Spanien", "İspanya"),
    "AT": ("Austria", "Österreich"),
    "CH": ("Switzerland", "Schweiz", "Suisse", "Svizzera"),
    "NL": ("Netherlands", "Nederland"),
    "BE": ("Belgium", "België", "Belgique"),
    "FR": ("France",),
    "IT": ("Italy", "Italia"),
    "PT": ("Portugal",),
    "PL": ("Poland", "Polska"),
    "GB": ("United Kingdom", "UK", "England", "Scotland"),
    "IE": ("Ireland",),
    "SE": ("Sweden", "Sverige"),
    "DK": ("Denmark", "Danmark"),
    "NO": ("Norway", "Norge"),
    "US": ("United States", "USA"),
    "CA": ("Canada",),
}

# Larger cities as "local name|other spellings". Other countries are listed so that, say, Vienna
# does not fall back to the default country.
_CITIES = {
    "DE": ("Berlin", "Hamburg", "München|Munich|Muenchen", "Köln|Cologne|Koeln", "Frankfurt am Main|Frankfurt",
           "Stuttgart", "Düsseldorf|Duesseldorf", "Leipzig", "Dortmund", "Essen", "Bremen", "Dresden",
           "Hannover|Hanover", "Nürnberg|Nuremberg|Nuernberg", "Duisburg", "Bochum", "Wuppertal", "Bielefeld",
           "Bonn", "Münster|Muenster", "Mannheim", "Karlsruhe", "Augsburg", "Wiesbaden", "Aachen", "Freiburg",
           "Kiel", "Mainz", "Darmstadt", "Heidelberg", "Regensburg", "Ulm"),
    "TR": ("İstanbul", "Ankara", "İzmir", "Bursa", "Antalya", "Adana", "Konya", "Gaziantep", "Kocaeli|İzmit",
           "Mersin", "Kayseri", "Eskişehir", "Sakarya", "Samsun", "Denizli", "Manisa", "Tekirdağ", "Trabzon"),
    "ES": ("Madrid", "Barcelona", "Valencia", "Sevilla|Seville", "Zaragoza|Saragossa", "Málaga", "Murcia",
           "Bilbao", "Alicante", "Córdoba|Cordova", "Valladolid", "Vigo", "A Coruña|La Coruña|Coruña",
           "Granada", "Las Palmas", "Palma|Palma de Mallorca"),
    "AT": ("Wien|Vienna", "Graz", "Linz", "Salzburg", "Innsbruck"),
    "CH": ("Zürich|Zurich", "Genève|Geneva|Genf", "Basel", "Bern", "Lausanne"),
    "NL": ("Amsterdam", "Rotterdam", "Utrecht", "Eindhoven", "Den Haag|The Hague"),
    "BE": ("Brussels|Bruxelles|Brussel", "Antwerpen|Antwerp"),
    "FR": ("Paris", "Lyon", "Marseille", "Toulouse"),
    "IT": ("Roma|Rome", "Milano|Milan", "Torino|Turin"),
    "PT": ("Lisboa|Lisbon", "Porto"),
    "PL": ("Warszawa|Warsaw", "Kraków|Krakow", "Wrocław|Wroclaw"),
    "GB": ("London", "Manchester", "Birmingham", "Edinburgh"),
    "IE": ("Dublin",),
    "SE": ("Stockholm",),
    "DK": ("Copenhagen|København",),
    "NO": ("Oslo",),
    "US": ("New York", "San Francisco", "Chicago", "Boston", "Seattle"),
    "CA": ("Toronto", "Vancouver", "Montreal"),
}

_COUNTRY_BY_NAME = {_fold(name): code for code, names in _COUNTRIES.items() for name in (*names, code)
                    if len(name) > 2}
_CITY_BY_NAME = {_fold(alias): (code, spellings.split("|")[0])
                 for code, cities in _CITIES.items() for spellings in cities for alias in spellings.split("|")}

# Province ids as InfoJobs' own location box reports them (checked 2026-12-24). Palma is missing.
_INFOJOBS_PROVINCES = {
    "Madrid": 33, "Barcelona": 9, "Valencia": 49, "Sevilla": 43, "Zaragoza": 53, "Málaga": 34, "Murcia": 36,
    "Bilbao": 51, "Alicante": 4, "Córdoba": 17, "Valladolid": 50, "Vigo": 40, "A Coruña": 28, "Granada": 21,
    "Las Palmas": 20,
}

_LANGUAGE_OF = {"DE": "de", "AT": "de", "TR": "tr", "ES": "es"}


def _find(folded: str, names: dict):
    """The value of the longest name that appears as whole words in the folded text."""
    padded = f" {folded} "
    hits = [n for n in names if f" {n} " in padded]
    return names[max(hits, key=len)] if hits else None


def country_names() -> dict[str, str]:
    """{ISO code: English name} of the countries that can be told apart."""
    return {code: names[0] for code, names in _COUNTRIES.items()}


def parse_place(place: str, default_country: str = "") -> Place:
    """Read 'München', 'Izmir, Türkiye', 'Remote' or 'Spain' into a Place.

    default_country (ISO code or country name) is used when the place does not tell the country."""
    remote = bool(_REMOTE_RE.search(place or ""))
    text = " ".join(_REMOTE_RE.sub(" ", place or "").split()).strip(" ,;/()-")
    folded = _fold(text)
    named = _find(folded, _COUNTRY_BY_NAME)
    known_city = _find(folded, _CITY_BY_NAME)
    default = (default_country or "").strip()
    fallback = _COUNTRY_BY_NAME.get(_fold(default)) or default.upper()
    country = named or (known_city[0] if known_city else fallback)
    if known_city and known_city[0] == country:
        city = known_city[1]
    else:
        first = text.split(",")[0].strip()
        city = "" if _fold(first) in _COUNTRY_BY_NAME else first
    return Place(country=country, city=city, text=text, remote=remote)


def country_of(place: str, default_country: str = "") -> str:
    """ISO code of the country of a place, the default when unknown ("" without one)."""
    return parse_place(place, default_country).country


# ---------------------------------------------------------------------------
# One link builder per portal
# ---------------------------------------------------------------------------

def _query(params: dict) -> str:
    return urlencode(params, quote_via=quote)


def linkedin_url(role: str, where: str = "", *, remote: bool = False, past_week: bool = True) -> str:
    """The place goes into the keywords: LinkedIn ignores a `location` parameter. `f_WT=2` (remote)
    is not used, because LinkedIn then adds parameters and the tab no longer matches the search."""
    keywords = " ".join(x for x in (role, "remote" if remote else "", f"in {where}" if where else "") if x)
    params = {"keywords": keywords}
    if past_week:
        params["f_TPR"] = "r604800"
    return f"https://www.linkedin.com/jobs/search/?{_query(params)}"


def _slug(text: str) -> str:
    words = re.sub(r"[^\w+#.]+", "-", text.replace("İ", "i").lower()).strip("-.")
    return quote(words, safe="+")


def stepstone_url(role: str, city: str = "", *, past_week: bool = True) -> str:
    """An empty city searches all of Germany."""
    url = f"https://www.stepstone.de/jobs/{_slug(role)}/in-{_slug(city or 'deutschland')}"
    return url + ("?ag=age_7" if past_week else "")


def infojobs_url(role: str, province_id: int | None = None, *, past_week: bool = True) -> str:
    """Without a province id the search covers all of Spain."""
    params: dict = {"keyword": role}
    if province_id:
        params |= {"provinceIds": province_id, "searchByType": "province"}
    params["countryIds"] = 17
    if past_week:
        params["sinceDate"] = "_7_DAYS"
    return f"https://www.infojobs.net/ofertas-trabajo?{_query(params)}"


def kariyer_url(role: str, city: str, *, past_week: bool = True) -> str:
    params = {"kw": role}
    if past_week:
        params["date"] = "7g"
    return f"https://www.kariyer.net/is-ilanlari/{_fold(city).replace(' ', '-')}?{_query(params)}"


# ---------------------------------------------------------------------------
# All searches for the user's roles and place
# ---------------------------------------------------------------------------

def _portal_urls(role: str, place: Place, past_week: bool) -> list[tuple[str, str, str]]:
    """(platform, label, url) for one role. Only LinkedIn has a verified remote search."""
    where = place.text or (_COUNTRIES[place.country][0] if place.country in _COUNTRIES else "")
    found = [("linkedin", "LinkedIn",
              linkedin_url(role, where, remote=place.remote, past_week=past_week))]
    if place.remote:
        return found
    if place.country == "DE":
        found.append(("stepstone", "StepStone", stepstone_url(role, place.city, past_week=past_week)))
    elif place.country == "TR":
        # Only for listed cities: any other text would give a path that does not exist.
        if _CITY_BY_NAME.get(_fold(place.city), ("",))[0] == "TR":
            found.append(("kariyer", "Kariyer.net", kariyer_url(role, place.city, past_week=past_week)))
    elif place.country == "ES":
        province = _INFOJOBS_PROVINCES.get(place.city)
        if province or not place.city:     # an unknown city would silently search all of Spain
            found.append(("infojobs", "InfoJobs", infojobs_url(role, province, past_week=past_week)))
    return found


def build_searches(roles: list[dict], place: str, default_country: str = "",
                   past_week: bool = True) -> list[GeneratedSearch]:
    """The searches for these role profiles (rows with `id` and `name`) in this place.

    Hand the result to db.sync_auto_searches."""
    where = parse_place(place, default_country)
    shown = " ".join(place.split()) or where.country
    searches: dict[str, GeneratedSearch] = {}
    for profile in roles:
        role = " ".join((profile.get("name") or "").split())
        if not role:
            continue
        for platform, label, url in _portal_urls(role, where, past_week):
            searches.setdefault(url, GeneratedSearch(
                platform=platform, role_profile=profile["id"], search_url=url,
                label=f"{role} - {label}" + (f" ({shown})" if shown else ""),
                language=_LANGUAGE_OF.get(where.country, "en")))
    return list(searches.values())
