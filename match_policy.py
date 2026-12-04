"""Conservative men's senior match policy, shared by pre-match and report workers.

Eligibility is categorical, never an additive popularity/event score: two curated
major sides, an explicitly named rivalry, a major continental/world knockout tie
with a major side, the final of a curated major cup, or the scoped Egyptian/African
senior competitions below. Dates are a separate rule:
only pre-match pages must be on the current Asia/Riyadh calendar day.

The club/nation names below reuse the repository's explicit curation, rather than
league weights or table position. Saudi membership includes the approved five
clubs, including Al-Qadisiyah FC, not every Saudi fixture or club (e.g. Al Shabab).
Keep this module independent of quality/seo_poster to allow both workers to
import it without a circular import.
"""
from collections.abc import Mapping
from datetime import datetime
import re
import unicodedata
from zoneinfo import ZoneInfo

RUH = ZoneInfo("Asia/Riyadh")


def _key(value):
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


MAJOR_CLUBS = frozenset({
    "Al-Hilal Saudi FC", "Al-Nassr", "Al-Ittihad FC", "Al-Ahli Jeddah",
    "Al-Qadisiyah FC",
    "Real Madrid", "Barcelona", "Atletico Madrid", "Manchester City", "Arsenal",
    "Liverpool", "Chelsea", "Manchester United", "Tottenham", "Bayern München",
    "Borussia Dortmund", "Bayer Leverkusen", "Paris Saint Germain", "Inter",
    "AC Milan", "Juventus", "Napoli", "AS Roma", "Newcastle", "Al Ahly", "Zamalek",
    "Wydad AC", "Esperance Sportive De Tunis",
})
MAJOR_NATIONS = frozenset({
    "Saudi Arabia", "Egypt", "Morocco", "Algeria", "Tunisia", "Brazil", "Argentina",
    "France", "Spain", "England", "Germany", "Portugal", "Italy", "Netherlands",
    "Belgium", "Croatia", "Uruguay", "Japan", "South Korea",
})
# Exact aliases only: substring matching would turn reserve/youth teams into majors.
_ALIASES = {
    _key(alias): _key(canonical)
    for canonical, aliases in {
        "Al-Hilal Saudi FC": ("Al-Hilal", "Al Hilal", "Al Hilal SFC"),
        "Al-Nassr": ("Al Nassr", "Al-Nassr FC"),
        "Al-Ittihad FC": ("Al-Ittihad", "Al Ittihad"),
        "Al-Ahli Jeddah": ("Al-Ahli Saudi FC", "Al Ahli Jeddah", "Al-Ahli Saudi"),
        "Al-Qadisiyah FC": ("Al Qadisiyah FC", "Al-Qadsiah", "Al Qadsiah",
                            "Al-Qadsiah Saudi", "Al Qadsiah Saudi", "Al-Qadisiyah Saudi FC"),
        "Atletico Madrid": ("Atlético Madrid", "Atletico de Madrid"),
        "Bayern München": ("Bayern Munich", "FC Bayern München"),
        "Paris Saint Germain": ("Paris Saint-Germain", "PSG"),
        "Manchester United": ("Man Utd", "Man United"),
        "Manchester City": ("Man City",),
        "Tottenham": ("Tottenham Hotspur",),
        "Newcastle": ("Newcastle United",),
        "Inter": ("Inter Milan", "Internazionale"),
        "AC Milan": ("Milan",),
        "AS Roma": ("Roma",),
        "South Korea": ("Korea Republic",),
        "Wydad AC": ("Wydad Casablanca",),
        "Esperance Sportive De Tunis": ("Esperance Tunis",),
        "Raja Casablanca": ("Raja Club Athletic",),
        "River Plate": ("River Plate Buenos Aires",),
        "Fenerbahce": ("Fenerbahçe",),
    }.items()
    for alias in aliases
}


def _team(value):
    key = _key(value)
    return _ALIASES.get(key, key)


# Provider IDs are verified, never inferred from adjacent catalog entries. The
# African additions were checked against the locally fetched provider catalog
# footballcia-africa-catalog.json (2026-12-02). Extend only from verified records.
EGYPT_PREMIER_IDS = frozenset({233})
CAF_CLUB_COMPETITION_IDS = frozenset({12, 20, 1043})
AFCON_FINALS_IDS = frozenset({6})
AFRICA_WORLD_CUP_QUALIFIER_IDS = frozenset({29})
AFCON_QUALIFIER_IDS = frozenset({36})
CAF_SUPER_CUP_IDS = frozenset({533})
AFRICAN_NATIONS_CHAMPIONSHIP_IDS = frozenset({19})
AFRICAN_NATIONS_CHAMPIONSHIP_QUALIFIER_IDS = frozenset({1163})

# These are exact names after punctuation/accent normalization, not substrings.
# Generic "Premier League" additionally requires Egypt or the verified ID.
EGYPT_PREMIER_NAMES = frozenset({
    "Premier League", "Egyptian Premier League", "Egypt Premier League",
    "الدوري المصري الممتاز",
})
CAF_CLUB_COMPETITION_NAMES = frozenset({
    "CAF Champions League", "CAF Confederation Cup", "African Football League",
})
AFCON_FINALS_NAMES = frozenset({"Africa Cup of Nations", "African Cup of Nations", "AFCON"})
AFRICA_WORLD_CUP_QUALIFIER_NAMES = frozenset({
    "World Cup - Qualification Africa", "World Cup Qualification Africa",
    "WC Qualification Africa", "FIFA World Cup Qualification - CAF",
})
AFCON_QUALIFIER_NAMES = frozenset({
    "Africa Cup of Nations - Qualification", "Africa Cup of Nations Qualification",
    "Africa Cup of Nations - Qualifiers", "Africa Cup of Nations Qualifiers",
    "African Cup of Nations Qualification", "AFCON Qualification", "AFCON Qualifiers",
})
CAF_SUPER_CUP_NAMES = frozenset({"CAF Super Cup", "CAF Supercup", "African Super Cup"})
AFRICAN_NATIONS_CHAMPIONSHIP_NAMES = frozenset({"African Nations Championship"})
AFRICAN_NATIONS_CHAMPIONSHIP_QUALIFIER_NAMES = frozenset({
    "African Nations Championship - Qualification", "African Nations Championship Qualifiers",
})

# Regional curation MUST NOT enlarge MAJOR_CLUBS/MAJOR_NATIONS: it must not make
# Pyramids/Raja/Senegal friendlies or unrelated leagues eligible by popularity.
EGYPT_IMPORTANT_CLUBS = frozenset({"Al Ahly", "Zamalek", "Pyramids FC"})
AFRICA_IMPORTANT_CLUBS = EGYPT_IMPORTANT_CLUBS | frozenset({
    "Wydad AC", "Esperance Sportive De Tunis", "Raja Casablanca", "RS Berkane",
    "Mamelodi Sundowns", "Orlando Pirates", "TP Mazembe", "Etoile du Sahel", "USM Alger",
})
AFRICA_IMPORTANT_NATIONS = frozenset({
    "Egypt", "Morocco", "Algeria", "Tunisia", "Senegal", "Nigeria", "Cameroon",
    "Ghana", "Ivory Coast", "South Africa", "DR Congo", "Mali", "Burkina Faso",
})
# Finals-tournament coverage is not restricted to the popular nations, but both
# sides must be recognized senior African national teams, not similarly named clubs.
AFRICA_SENIOR_NATIONS = AFRICA_IMPORTANT_NATIONS | frozenset({
    "Angola", "Benin", "Botswana", "Burundi", "Cape Verde", "Central African Republic",
    "Chad", "Comoros", "Congo", "Djibouti", "Equatorial Guinea", "Eritrea", "Eswatini",
    "Ethiopia", "Gabon", "Gambia", "Guinea", "Guinea-Bissau", "Kenya", "Lesotho",
    "Liberia", "Libya", "Madagascar", "Malawi", "Mauritania", "Mauritius", "Mozambique",
    "Namibia", "Niger", "Rwanda", "Sao Tome and Principe", "Seychelles", "Sierra Leone",
    "Somalia", "South Sudan", "Sudan", "Tanzania", "Togo", "Uganda", "Zambia", "Zimbabwe",
})
_REGIONAL_ALIASES = {
    _key(alias): _team(canonical)
    for canonical, aliases in {
        "Al Ahly": ("Al Ahly SC", "Al Ahly Cairo", "Al Ahly (Egypt)"),
        "Zamalek": ("Zamalek SC",),
        "Pyramids FC": ("Pyramids",),
        "Raja Casablanca": ("Raja CA",),
        "RS Berkane": ("Renaissance Berkane", "Renaissance de Berkane", "RSB Berkane"),
        "Mamelodi Sundowns": ("Mamelodi Sundowns FC",),
        "Etoile du Sahel": ("Etoile Sportive du Sahel",),
        "Ivory Coast": ("Cote d'Ivoire", "Côte d’Ivoire"),
        "DR Congo": ("Congo DR", "Congo Democratic Republic", "Democratic Republic of the Congo"),
        "Congo": ("Republic of the Congo",),
        "Cape Verde": ("Cabo Verde",),
        "Eswatini": ("Swaziland",),
        "Gambia": ("The Gambia",),
        "Sao Tome and Principe": ("São Tomé e Príncipe",),
    }.items()
    for alias in aliases
}
_EGYPT_CLUBS = frozenset(_team(n) for n in EGYPT_IMPORTANT_CLUBS)
_AFRICA_CLUBS = frozenset(_team(n) for n in AFRICA_IMPORTANT_CLUBS)
_AFRICA_MAJORS = frozenset(_team(n) for n in AFRICA_IMPORTANT_NATIONS)
_AFRICA_NATIONS = frozenset(_team(n) for n in AFRICA_SENIOR_NATIONS)
_REGIONAL_COMPETITIONS = (
    (EGYPT_PREMIER_IDS, EGYPT_PREMIER_NAMES),
    (CAF_CLUB_COMPETITION_IDS, CAF_CLUB_COMPETITION_NAMES),
    (AFCON_FINALS_IDS, AFCON_FINALS_NAMES),
    (AFRICA_WORLD_CUP_QUALIFIER_IDS, AFRICA_WORLD_CUP_QUALIFIER_NAMES),
    (AFCON_QUALIFIER_IDS, AFCON_QUALIFIER_NAMES),
    (CAF_SUPER_CUP_IDS, CAF_SUPER_CUP_NAMES),
    (AFRICAN_NATIONS_CHAMPIONSHIP_IDS, AFRICAN_NATIONS_CHAMPIONSHIP_NAMES),
    (AFRICAN_NATIONS_CHAMPIONSHIP_QUALIFIER_IDS, AFRICAN_NATIONS_CHAMPIONSHIP_QUALIFIER_NAMES),
)
_REGIONAL_IDS = frozenset(i for ids, _ in _REGIONAL_COMPETITIONS for i in ids)
_REGIONAL_NAMES = frozenset(_key(n) for _, names in _REGIONAL_COMPETITIONS for n in names)


def _regional_competition(league, ids, names, *, egypt=False):
    """Accept verified IDs/exact names, never contradictory competition countries."""
    lid, name, country = league.get("id"), _key(league.get("name")), _key(league.get("country"))
    names = frozenset(_key(n) for n in names)
    if country and country not in ({"egypt"} if egypt else {"world", "africa"}):
        return False
    if lid in _REGIONAL_IDS and lid not in ids:
        return False
    if name in _REGIONAL_NAMES and name not in names:
        return False
    if egypt and not country and name == "premier league" and lid not in ids:
        return False
    return lid in ids or name in names


def _regional_reasons(home, away, league):
    h, a = (_REGIONAL_ALIASES.get(_key(n), _team(n)) for n in (home, away))
    if h == a:
        return []
    reasons = []
    if (h in _EGYPT_CLUBS or a in _EGYPT_CLUBS) and _regional_competition(
        league, EGYPT_PREMIER_IDS, EGYPT_PREMIER_NAMES, egypt=True
    ):
        reasons.append("مباراة ناد مصري كبير في الدوري المصري الممتاز")
    if h in _AFRICA_CLUBS or a in _AFRICA_CLUBS:
        if _regional_competition(league, CAF_CLUB_COMPETITION_IDS, CAF_CLUB_COMPETITION_NAMES):
            reasons.append("مشاركة ناد أفريقي كبير في بطولة أندية أفريقية معتمدة")
        if _regional_competition(league, CAF_SUPER_CUP_IDS, CAF_SUPER_CUP_NAMES):
            reasons.append("كأس السوبر الأفريقي بمشاركة ناد كبير")
    if h in _AFRICA_NATIONS and a in _AFRICA_NATIONS:
        if _regional_competition(league, AFCON_FINALS_IDS, AFCON_FINALS_NAMES):
            reasons.append("مباراة في نهائيات كأس أمم أفريقيا للمنتخبات الأولى")
        if _regional_competition(league, AFRICAN_NATIONS_CHAMPIONSHIP_IDS,
                                 AFRICAN_NATIONS_CHAMPIONSHIP_NAMES):
            reasons.append("مباراة في بطولة أمم أفريقيا للمحليين للمنتخبات الأولى")
        if (h in _AFRICA_MAJORS or a in _AFRICA_MAJORS) and (
            _regional_competition(league, AFRICA_WORLD_CUP_QUALIFIER_IDS,
                                  AFRICA_WORLD_CUP_QUALIFIER_NAMES)
            or _regional_competition(league, AFCON_QUALIFIER_IDS, AFCON_QUALIFIER_NAMES)
            or _regional_competition(league, AFRICAN_NATIONS_CHAMPIONSHIP_QUALIFIER_IDS,
                                     AFRICAN_NATIONS_CHAMPIONSHIP_QUALIFIER_NAMES)
        ):
            reasons.append("منتخب أفريقي كبير في تصفيات كأس العالم أو بطولات أمم أفريقيا")
    return reasons


_MAJOR = frozenset(_team(n) for n in MAJOR_CLUBS | MAJOR_NATIONS)
_DERBIES = {
    frozenset(_team(n) for n in pair): label
    for pair, label in [
        (("Real Madrid", "Barcelona"), "الكلاسيكو الإسباني"),
        (("Real Madrid", "Atletico Madrid"), "ديربي مدريد"),
        (("Manchester United", "Manchester City"), "ديربي مانشستر"),
        (("Liverpool", "Everton"), "ديربي ميرسيسايد"),
        (("Arsenal", "Tottenham"), "ديربي شمال لندن"),
        (("Inter", "AC Milan"), "ديربي ميلانو"),
        (("AS Roma", "Lazio"), "ديربي روما"),
        (("Al-Hilal Saudi FC", "Al-Nassr"), "ديربي الرياض"),
        (("Al-Ittihad FC", "Al-Ahli Jeddah"), "ديربي جدة"),
        (("Al Ahly", "Zamalek"), "ديربي القاهرة"),
        (("Wydad AC", "Raja Casablanca"), "ديربي الدار البيضاء"),
        (("Boca Juniors", "River Plate"), "سوبر كلاسيكو الأرجنتين"),
        (("Celtic", "Rangers"), "ديربي أولد فيرم"),
        (("Fenerbahce", "Galatasaray"), "ديربي إسطنبول"),
    ]
}

# Known senior competitions already used by the workers, plus explicit names for
# other major cups. Unknown competition/round names fail closed, not "not group".
_CONTINENTAL_IDS = frozenset({1, 2, 3, 4, 5, 6, 7, 9, 12, 17, 848})
_CONTINENTAL_NAMES = frozenset(_key(n) for n in (
    "World Cup", "FIFA World Cup", "FIFA Club World Cup", "Club World Cup",
    "UEFA Champions League", "UEFA Europa League", "UEFA Europa Conference League",
    "UEFA Conference League", "Euro Championship", "UEFA European Championship",
    "UEFA Nations League", "Africa Cup of Nations", "Asian Cup", "AFC Asian Cup",
    "Copa America", "CAF Champions League", "CAF Confederation Cup",
    "AFC Champions League", "AFC Champions League Elite", "AFC Champions League Two",
    "CONMEBOL Libertadores", "Copa Libertadores", "CONMEBOL Sudamericana",
    "CONCACAF Champions Cup", "CONCACAF Champions League",
))
_DOMESTIC_CUP_IDS = frozenset({45, 48, 66, 81, 137, 143, 504})
_DOMESTIC_CUP_COUNTRIES = {
    45: "england", 48: "england", 66: "france", 81: "germany",
    137: "italy", 143: "spain", 504: "saudi arabia",
}
# Names such as "Kings Cup" are shared by unrelated competitions. A domestic
# final needs its curated provider ID; a conflicting country rejects that ID.
_EXCLUDED = re.compile(
    r"\b(?:women(?:s|'s)?|ladies|female|girls|feminin\w*|femenin\w*|frauen|femmes|"
    r"wsl|nwsl|youth|juniors?|academy|reserves?|olympic|u[\s-]?\d{1,2}|"
    r"under[\s-]?\d{1,2})\b|\([wW]\)|"
    r"نساء|سيدات|النسائ|ناشئ|للشباب|دوري الشباب|منتخب الشباب|تحت\s*\d+|أولمبي|اولمبي|رديف",
    re.IGNORECASE,
)
_KNOCKOUT_ROUND = re.compile(
    r"^(?P<stage>final|semi[\s-]*finals?|quarter[\s-]*finals?|round of 16|last 16|1/8[\s-]*finals?)"
    r"(?:\s*-\s*(?:(?:1st|2nd|first|second)\s+leg|[12]))?$",
    re.IGNORECASE,
)


def is_senior_fixture(f) -> bool:
    """Reject malformed, women's, youth and reserve fixtures, without ranking them.

    Display workers may use this for all tracked senior matches. It deliberately
    imposes neither importance, a competition allowlist, nor a calendar-day gate.
    """
    if not isinstance(f, Mapping):
        return False
    teams, league = f.get("teams") or {}, f.get("league") or {}
    try:
        home, away = teams["home"]["name"], teams["away"]["name"]
        if not isinstance(home, str) or not isinstance(away, str) or not home.strip() or not away.strip():
            return False
        texts = (home, away, league.get("name") or "", league.get("round") or "")
        if any(_EXCLUDED.search(t) for t in texts):
            return False
        if any(re.search(r"(?:\s|\()(?:II|III|B|W)(?:\))?$", n.strip(), re.IGNORECASE)
               for n in (home, away)):
            return False
        return _team(home) != _team(away)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def major_reasons(f) -> list[str]:
    """Explain genuine major-match eligibility; goals/cards never grant it."""
    if not is_senior_fixture(f):
        return []
    teams, league = f.get("teams") or {}, f.get("league") or {}
    try:
        home, away = teams["home"]["name"], teams["away"]["name"]
        h, a = _team(home), _team(away)
        reasons = _regional_reasons(home, away, league)
        if h in _MAJOR and a in _MAJOR:
            reasons.append("قمة بين فريقين كبيرين من القائمة المعتمدة")
        derby = _DERBIES.get(frozenset((h, a)))
        if derby:
            reasons.append(derby)
        rnd = _KNOCKOUT_ROUND.fullmatch((league.get("round") or "").strip())
        lid, name = league.get("id"), _key(league.get("name"))
        continental = lid in _CONTINENTAL_IDS or name in _CONTINENTAL_NAMES
        if rnd and continental and (h in _MAJOR or a in _MAJOR):
            reasons.append("دور إقصائي صريح في بطولة قارية أو عالمية بمشاركة فريق كبير")
        country = _key(league.get("country"))
        domestic = lid in _DOMESTIC_CUP_IDS and (
            not country or country == _DOMESTIC_CUP_COUNTRIES[lid])
        if rnd and rnd.group("stage").casefold() == "final" and (
            continental or domestic
        ):
            reasons.append("نهائي كأس كبرى معتمدة")
        return reasons
    except (AttributeError, KeyError, TypeError, ValueError):
        return []


def is_major_match(f) -> bool:
    """Whether the fixture meets at least one conservative, explainable rule."""
    return bool(major_reasons(f))


def is_today_fixture(f, now=None) -> bool:
    """Compare aware kickoff/clock dates in Riyadh; reject missing/naive dates."""
    try:
        value = f["fixture"]["date"]
        if not isinstance(value, str):
            return False
        kickoff = datetime.fromisoformat(value)
        now = datetime.now(RUH) if now is None else now
        if not isinstance(now, datetime) or kickoff.utcoffset() is None or now.utcoffset() is None:
            return False
        return kickoff.astimezone(RUH).date() == now.astimezone(RUH).date()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False
