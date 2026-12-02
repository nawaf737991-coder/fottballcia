"""Additive policy for the NEW important-match pre-match feature only.

This module does not change legacy major/report/CAF coverage or article quotas.
Only this feature's selected fixtures are capped at three per Riyadh kickoff date.
Timing, publication state, schedule freezing and the twelve-hour due window belong
in the caller. All functions here are deterministic, read-only and offline.
"""
from collections.abc import Mapping
from datetime import date, datetime
import re
import unicodedata
from zoneinfo import ZoneInfo

from match_policy import is_senior_fixture

RUH = ZoneInfo("Asia/Riyadh")
MAX_FIXTURES_PER_DAY = 3


def _key(value):
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKD", value)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


SAUDI_CLUBS = frozenset({
    "Al-Hilal Saudi FC", "Al-Nassr", "Al-Ittihad FC", "Al-Ahli Jeddah",
    "Al-Qadisiyah FC",
})
LISTED_CLUBS = SAUDI_CLUBS | frozenset({
    "Real Madrid", "Barcelona", "Atletico Madrid",
    "Manchester City", "Liverpool", "Arsenal", "Manchester United", "Chelsea",
    "Tottenham", "Newcastle", "Inter", "AC Milan", "Juventus", "Napoli", "AS Roma",
    "Bayern München", "Borussia Dortmund", "Paris Saint Germain",
})
# The explicitly supplied list has 22 canonical nations (UAE is an alias), not
# an inferred extra twenty-third team. Never use substring-based team identity.
ARAB_NATIONS = frozenset({
    "Algeria", "Morocco", "Egypt", "Tunisia", "Qatar", "Jordan", "Iraq",
    "United Arab Emirates", "Saudi Arabia", "Oman", "Bahrain", "Kuwait",
    "Palestine", "Syria", "Lebanon", "Yemen", "Sudan", "Libya", "Mauritania",
    "Comoros", "Djibouti", "Somalia",
})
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
        "Manchester City": ("Man City",),
        "Manchester United": ("Man Utd", "Man United"),
        "Tottenham": ("Tottenham Hotspur",),
        "Newcastle": ("Newcastle United",),
        "Inter": ("Inter Milan", "Internazionale"),
        "AC Milan": ("Milan",),
        "AS Roma": ("Roma",),
        "Bayern München": ("Bayern Munich", "FC Bayern München"),
        "Paris Saint Germain": ("Paris Saint-Germain", "PSG"),
        "United Arab Emirates": ("UAE",),
        "South Korea": ("Korea Republic",),
        "North Korea": ("Korea DPR",),
        "United States": ("USA", "United States of America"),
        "Ivory Coast": ("Cote d'Ivoire", "Côte d’Ivoire"),
        "DR Congo": ("Congo DR", "Democratic Republic of the Congo", "Congo Democratic Republic"),
        "Congo": ("Republic of the Congo",),
        "Cape Verde": ("Cabo Verde",),
        "Eswatini": ("Swaziland",),
        "Gambia": ("The Gambia",),
        "Sao Tome and Principe": ("São Tomé e Príncipe",),
        "China": ("China PR",),
        "Iran": ("Iran National Team",),
        "Kyrgyzstan": ("Kyrgyz Republic",),
        "East Timor": ("Timor-Leste",),
        "Czech Republic": ("Czechia",),
        "Bosnia and Herzegovina": ("Bosnia", "Bosnia & Herzegovina"),
    }.items()
    for alias in aliases
}


def _team(value):
    key = _key(value)
    return _ALIASES.get(key, key)


_LISTED = frozenset(_team(n) for n in LISTED_CLUBS)
_SAUDI = frozenset(_team(n) for n in SAUDI_CLUBS)
_ARAB = frozenset(_team(n) for n in ARAB_NATIONS)
# Opponents must ALSO be an exactly recognized senior national team: an official
# competition ID plus a club named "Egypt FC"/"Saudi Arabia Town" is not evidence.
_SENIOR_NATIONS = _ARAB | frozenset(_team(n) for n in (
    "Afghanistan", "Angola", "Albania", "Andorra", "Anguilla", "Antigua and Barbuda",
    "Argentina", "Armenia", "Aruba", "Australia", "Austria", "Azerbaijan", "Bahamas",
    "Bangladesh", "Barbados", "Belarus", "Belgium", "Belize", "Benin", "Bermuda",
    "Bhutan", "Bolivia", "Bosnia and Herzegovina", "Botswana", "Brazil",
    "British Virgin Islands", "Brunei", "Bulgaria", "Burkina Faso", "Burundi",
    "Cambodia", "Cameroon", "Canada", "Cape Verde", "Cayman Islands",
    "Central African Republic", "Chad", "Chile", "China", "Chinese Taipei",
    "Colombia", "Congo", "Cook Islands", "Costa Rica", "Croatia", "Cuba", "Curacao",
    "Cyprus", "Czech Republic", "DR Congo", "Denmark", "Dominica", "Dominican Republic",
    "Ecuador", "El Salvador", "England", "Equatorial Guinea", "Eritrea", "Estonia",
    "Eswatini", "Ethiopia", "Faroe Islands", "Fiji", "Finland", "France", "Gabon",
    "Gambia", "Georgia", "Germany", "Ghana", "Gibraltar", "Greece", "Grenada", "Guam",
    "Guatemala", "Guinea", "Guinea-Bissau", "Guyana", "Haiti", "Honduras", "Hong Kong",
    "Hungary", "Iceland", "India", "Indonesia", "Iran", "Ireland", "Israel", "Italy",
    "Ivory Coast", "Jamaica", "Japan", "Kazakhstan", "Kenya", "Kosovo", "Kyrgyzstan",
    "Laos", "Latvia", "Lesotho", "Liberia", "Liechtenstein", "Lithuania", "Luxembourg",
    "Macao", "Madagascar", "Malawi", "Malaysia", "Maldives", "Mali", "Malta",
    "Mauritius", "Mexico", "Moldova", "Mongolia", "Montenegro", "Montserrat",
    "Mozambique", "Myanmar", "Namibia", "Nepal", "Netherlands", "New Caledonia",
    "New Zealand", "Nicaragua", "Niger", "Nigeria", "North Korea", "North Macedonia",
    "Northern Ireland", "Norway", "Pakistan", "Panama", "Papua New Guinea", "Paraguay",
    "Peru", "Philippines", "Poland", "Portugal", "Puerto Rico", "Romania", "Russia",
    "Rwanda", "Saint Kitts and Nevis", "Saint Lucia", "Saint Vincent and the Grenadines",
    "Samoa", "San Marino", "Sao Tome and Principe", "Scotland", "Senegal", "Serbia",
    "Seychelles", "Sierra Leone", "Singapore", "Slovakia", "Slovenia", "Solomon Islands",
    "South Africa", "South Korea", "South Sudan", "Spain", "Sri Lanka", "Suriname",
    "Sweden", "Switzerland", "Tahiti", "Tajikistan", "Tanzania", "Thailand", "East Timor",
    "Togo", "Tonga", "Trinidad and Tobago", "Turkey", "Turkmenistan",
    "Turks and Caicos Islands", "Uganda", "Ukraine", "United States", "Uruguay",
    "Uzbekistan", "Vanuatu", "Venezuela", "Vietnam", "Wales", "Zambia", "Zimbabwe",
))
_SAUDI_DERBIES = {
    frozenset((_team("Al-Hilal Saudi FC"), _team("Al-Nassr"))): "ديربي الرياض",
    frozenset((_team("Al-Ittihad FC"), _team("Al-Ahli Jeddah"))): "ديربي جدة",
}

# Only supplied/verified competition IDs are used; names are exact allowlists.
# Domestic cups require their ID because names like King's Cup are ambiguous.
_DOMESTIC_CUPS = {
    504: ("saudi arabia", "كأس خادم الحرمين الشريفين", ("King's Cup", "Kings Cup", "King Cup")),
    143: ("spain", "كأس ملك إسبانيا", ("Copa del Rey",)),
    45: ("england", "كأس الاتحاد الإنجليزي", ("FA Cup",)),
    137: ("italy", "كأس إيطاليا", ("Coppa Italia",)),
    81: ("germany", "كأس ألمانيا", ("DFB Pokal", "DFB-Pokal", "German Cup")),
}
_COMPETITIONS = {
    "afc": ({17, 18}, {"AFC Champions League", "AFC Champions League Elite",
                       "AFC Champions League Two", "AFC Champions League 2"}, {"world", "asia"}),
    "ucl": ({2}, {"UEFA Champions League"}, {"world", "europe"}),
    "caf": ({12}, {"CAF Champions League"}, {"world", "africa"}),
    "world_cup": ({1}, {"World Cup", "FIFA World Cup"}, {"world"}),
    "afcon": ({6}, {"Africa Cup of Nations", "African Cup of Nations", "AFCON"}, {"world", "africa"}),
    "asian_cup": ({7}, {"Asian Cup", "AFC Asian Cup"}, {"world", "asia"}),
    "africa_wcq": ({29}, {"World Cup - Qualification Africa", "World Cup Qualification Africa",
                         "WC Qualification Africa", "FIFA World Cup Qualification - CAF"}, {"world", "africa"}),
    "asia_wcq": ({30}, {"World Cup - Qualification Asia", "World Cup Qualification Asia",
                       "WC Qualification Asia", "FIFA World Cup Qualification - AFC"}, {"world", "asia"}),
    "europe_wcq": ({32}, {"World Cup - Qualification Europe", "World Cup Qualification Europe",
                         "WC Qualification Europe", "FIFA World Cup Qualification - UEFA"}, {"world", "europe"}),
    "afcon_q": ({36}, {"Africa Cup of Nations - Qualification", "Africa Cup of Nations Qualification",
                      "Africa Cup of Nations - Qualifiers", "Africa Cup of Nations Qualifiers",
                      "African Cup of Nations Qualification", "AFCON Qualification", "AFCON Qualifiers"},
                {"world", "africa"}),
    "arab_cup": ({860}, {"Arab Cup", "FIFA Arab Cup", "Arab Cup - Qualification",
                        "Arab Cup Qualification", "FIFA Arab Cup Qualification"}, {"world", "asia", "africa"}),
    # Exact qualifying names are sufficient; do not guess an Asian/Gulf Cup ID.
    "asian_cup_q": (set(), {"Asian Cup - Qualification", "Asian Cup Qualification",
                          "AFC Asian Cup Qualification", "Asian Cup - Qualifiers",
                          "AFC Asian Cup Qualifiers"}, {"world", "asia"}),
    "gulf_cup": (set(), {"Gulf Cup", "Gulf Cup of Nations", "Arabian Gulf Cup"}, {"world", "asia"}),
}
_COMPETITIONS = {
    kind: (frozenset(ids), frozenset(_key(n) for n in names), frozenset(countries))
    for kind, (ids, names, countries) in _COMPETITIONS.items()
}
_KNOWN_IDS = frozenset(i for ids, _, _ in _COMPETITIONS.values() for i in ids) | frozenset(_DOMESTIC_CUPS)
_KNOWN_NAMES = frozenset(n for _, names, _ in _COMPETITIONS.values() for n in names) | frozenset(
    _key(n) for _, _, names in _DOMESTIC_CUPS.values() for n in names)
_EXCLUDED_IDS = frozenset({10, 19, 1163, 20, 48, 66})
_OUTSIDE_NAMES = frozenset(_key(n) for n in (
    "UEFA Europa League", "UEFA Europa Conference League", "UEFA Conference League",
    "CAF Confederation Cup", "African Football League", "CAF Super Cup", "AFC Cup",
    "League Cup", "Carabao Cup", "Coupe de France", "French Cup", "Club World Cup",
    "FIFA Club World Cup", "Arab Club Champions Cup",
))
_UNOFFICIAL = re.compile(
    r"\b(?:friendl(?:y|ies)|exhibition|testimonial|chan)\b|"
    r"\bafrican nations championship\b|ودي|ودية|للمحليين", re.IGNORECASE)
_STAGE = re.compile(
    r"^(?P<stage>finals?|semi[\s-]*finals?|quarter[\s-]*finals?|round of 16|last 16|1/8[\s-]*finals?)"
    r"(?:\s*-\s*(?:(?:1st|2nd|first|second)\s+leg|[12]))?$", re.IGNORECASE)
_STAGE_NAMES = {1: "ثمن النهائي", 2: "ربع النهائي", 3: "نصف النهائي", 4: "النهائي"}


def _league_id(league):
    value = league.get("id")
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _competition(league, kind):
    ids, names, countries = _COMPETITIONS[kind]
    lid, name, country = _league_id(league), _key(league.get("name")), _key(league.get("country"))
    if league.get("country") is not None and not isinstance(league.get("country"), str):
        return False
    if country and country not in countries:
        return False
    if lid in _EXCLUDED_IDS or (lid in _KNOWN_IDS and lid not in ids):
        return False
    if name in _OUTSIDE_NAMES or (name in _KNOWN_NAMES and name not in names):
        return False
    return lid in ids or name in names


def _stage(league):
    value = league.get("round")
    match = _STAGE.fullmatch(value.strip()) if isinstance(value, str) else None
    if not match:
        return 0
    name = match.group("stage").casefold()
    if name.startswith("semi"):
        return 3
    if name.startswith("quarter"):
        return 2
    if name.startswith("final"):
        return 4
    return 1


def _criteria(f):
    """Return (explanation, category rank) pairs plus explicit knockout stage."""
    if not is_senior_fixture(f):
        return [], 0
    teams, league = f["teams"], f.get("league") or {}
    # The shared senior guard validates team strings, not all league field types.
    if not isinstance(league, Mapping):
        return [], 0
    h, a = (_team(teams[side]["name"]) for side in ("home", "away"))
    if h == a:
        return [], 0
    # Friendlies and locally selected CHAN squads never qualify, even two majors.
    if _league_id(league) in {10, 19, 1163} or any(
        _UNOFFICIAL.search(league.get(field) or "")
        for field in ("name", "round") if isinstance(league.get(field), str)
    ):
        return [], 0
    stage, reasons = _stage(league), []
    if h in _LISTED and a in _LISTED:
        rank = 950 if h in _SAUDI and a in _SAUDI else 400
        reasons.append(("قمة بين ناديين من قائمة الأندية المعتمدة للمعاينات المهمة", rank))
        derby = _SAUDI_DERBIES.get(frozenset((h, a)))
        if derby:
            reasons.append((derby + " بين ناديين سعوديين من القائمة المعتمدة", 1000))
    if (h in _SAUDI or a in _SAUDI) and _competition(league, "afc"):
        reasons.append(("مشاركة ناد سعودي من القائمة المعتمدة في دوري أبطال آسيا", 900))
    if stage and _competition(league, "ucl"):
        reasons.append(("مباراة في " + _STAGE_NAMES[stage] + " من دوري أبطال أوروبا", 600))
    if stage >= 3 and _competition(league, "caf"):
        reasons.append(("مباراة في " + _STAGE_NAMES[stage] + " من دوري أبطال أفريقيا", 700))
    cup = _DOMESTIC_CUPS.get(_league_id(league))
    if stage >= 3 and cup:
        country, label, names = cup
        actual_country, name = _key(league.get("country")), _key(league.get("name"))
        valid_country = league.get("country") is None or isinstance(league.get("country"), str)
        if valid_country and (not actual_country or actual_country == country) and name not in _OUTSIDE_NAMES and (
            name not in _KNOWN_NAMES or name in {_key(n) for n in names}
        ):
            reasons.append(("مباراة في " + _STAGE_NAMES[stage] + " من " + label,
                            550 if country == "saudi arabia" else 500))
    if h in _SENIOR_NATIONS and a in _SENIOR_NATIONS and (h in _ARAB or a in _ARAB):
        saudi = _team("Saudi Arabia") in (h, a)
        official = any(_competition(league, kind) for kind in (
            "world_cup", "afcon", "asian_cup", "africa_wcq", "asia_wcq", "europe_wcq",
            "afcon_q", "arab_cup", "asian_cup_q",
        ))
        # Gulf Cup is explicitly included for Saudi national-team coverage.
        official = official or (saudi and _competition(league, "gulf_cup"))
        if official:
            reasons.append((
                "مباراة رسمية للمنتخب السعودي الأول في تصفيات أو بطولة منتخبات معتمدة" if saudi
                else "مباراة رسمية لمنتخب عربي أول في تصفيات أو بطولة كبرى معتمدة",
                850 if saudi else 800,
            ))
    return reasons, stage


def important_reasons(f) -> list[str]:
    """Arabic explanations for this feature's OR-based eligibility; [] if minor."""
    reasons, _ = _criteria(f)
    return [reason for reason, _ in reasons]


def priority(f) -> int:
    """Higher is more important; zero means ineligible (not a fallback quota).

    Saudi derby > Saudi listed-club clash > Saudi AFC > Saudi official > Arab
    official > CAF semifinal/final > UCL last-16 onward > Saudi domestic cup >
    other scoped domestic cups > two listed clubs. Explicit stages add 10/20/30/40
    without allowing an ineligible match to gain importance through a score.
    Kickoff and fixture ID are deterministic tie-breakers in select_day().
    """
    reasons, stage = _criteria(f)
    return max((rank for _, rank in reasons), default=0) + (stage * 10 if reasons else 0)


def kickoff(f) -> datetime | None:
    """Return an aware Asia/Riyadh kickoff, rejecting missing/invalid/naive dates."""
    try:
        value = f["fixture"]["date"]
        result = datetime.fromisoformat(value) if isinstance(value, str) else value
        if not isinstance(result, datetime) or result.utcoffset() is None:
            return None
        return result.astimezone(RUH)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def _fixture_id(f):
    try:
        value = f["fixture"]["id"]
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value if value > 0 else None
        if isinstance(value, str) and value.isascii() and value.isdecimal():
            value = int(value)
            return value if value > 0 else None
    except (KeyError, TypeError, ValueError):
        pass
    return None


def select_day(fixtures, day: date | str) -> list:
    """Select <=3 eligible unique fixtures on one Riyadh kickoff calendar date.

    Accept a date or YYYY-MM-DD string, returning [] for an invalid day. The
    output contains original fixture objects, ranked descending, then kickoff
    ascending, then numeric fixture ID ascending. Numeric/string IDs deduplicate
    together. Missing IDs are excluded; no input objects or state are modified.
    There is no total-article cap, minimum quota, rolling-24h gate or clock here.
    """
    if isinstance(day, str):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            return []
        try:
            day = date.fromisoformat(day)
        except ValueError:
            return []
    if not isinstance(day, date) or isinstance(day, datetime) or fixtures is None:
        return []
    candidates = []
    for f in fixtures:
        when, fid = kickoff(f), _fixture_id(f)
        if when is None or when.date() != day or fid is None:
            continue
        score = priority(f)
        if score:
            candidates.append((-score, when, fid, f))
    candidates.sort(key=lambda row: row[:3])
    seen, selected = set(), []
    for _, _, fid, f in candidates:
        if fid not in seen:
            seen.add(fid)
            selected.append(f)
            if len(selected) == MAX_FIXTURES_PER_DAY:
                break
    return selected
