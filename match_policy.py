"""Conservative men's senior match policy, shared by pre-match and report workers.

Eligibility is categorical, never an additive popularity/event score: two curated
major sides, an explicitly named rivalry, a major continental/world knockout tie
with a major side, or the final of a curated major cup. Dates are a separate rule:
only pre-match pages must be on the current Asia/Riyadh calendar day.

The club/nation names below reuse the repository's explicit curation, rather than
league weights or table position. Saudi membership is deliberately the big four,
not Al-Qadisiyah/Al Shabab. Keep this module independent of quality/seo_poster to
allow both workers to import it without a circular import.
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


def major_reasons(f) -> list[str]:
    """Explain genuine major-match eligibility; goals/cards never grant it."""
    if not isinstance(f, Mapping):
        return []
    teams, league = f.get("teams") or {}, f.get("league") or {}
    try:
        home, away = teams["home"]["name"], teams["away"]["name"]
        if not isinstance(home, str) or not isinstance(away, str) or not home.strip() or not away.strip():
            return []
        texts = (home, away, league.get("name") or "", league.get("round") or "")
        if any(_EXCLUDED.search(t) for t in texts):
            return []
        if any(re.search(r"(?:\s|\()(?:II|III|B|W)(?:\))?$", n) for n in (home, away)):
            return []
        h, a = _team(home), _team(away)
        if h == a:
            return []
        reasons = []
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
