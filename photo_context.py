"""Conservative article-person kit guard; no network, transfers or identity guesses.

Only factual fixture teams / teams_en establish the requested context. Commons
file titles and ImageDescription establish photographic context, never a player's
Wikipedia biography, nationality, fame, or an archival disclaimer. Unknown or
mixed club/national evidence is a miss. Non-person topic photos are unaffected.
"""
import re
import unicodedata


def _norm(value):
    text = unicodedata.normalize("NFKD", str(value or "").replace("_", " ")).casefold()
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c))))


# Closed exact entity aliases. Bare United, City, Real, Saudi or nationality
# adjectives are deliberately not identities. Countries do not stand for clubs.
_GROUPS = {
    "barcelona": ("Barcelona", "FC Barcelona", "F.C. Barcelona", "FCBarcelona", "Barca", "Barça"),
    "real-madrid": ("Real Madrid", "Real Madrid CF", "Real Madrid C.F."),
    "man-united": ("Manchester United", "Manchester United FC", "Manchester United F.C.", "Man United", "Man Utd", "ManU"),
    "man-city": ("Manchester City", "Manchester City FC", "Manchester City F.C.", "Man City"),
    "newcastle": ("Newcastle", "Newcastle United", "Newcastle United FC", "Newcastle United F.C."),
    "liverpool": ("Liverpool", "Liverpool FC", "Liverpool F.C."),
    "arsenal": ("Arsenal", "Arsenal FC", "Arsenal F.C."),
    "chelsea": ("Chelsea", "Chelsea FC", "Chelsea F.C."),
    "west-ham": ("West Ham", "West Ham United", "West Ham United FC", "West Ham United F.C."),
    "leeds": ("Leeds", "Leeds United", "Leeds United FC", "Leeds United F.C."),
    "brighton": ("Brighton", "Brighton and Hove Albion", "Brighton & Hove Albion"),
    "tottenham": ("Tottenham", "Tottenham Hotspur", "Tottenham Hotspur FC", "Spurs"),
    "aston-villa": ("Aston Villa", "Aston Villa FC"),
    "everton": ("Everton", "Everton FC", "Everton F.C."),
    "bayern": ("Bayern Munich", "Bayern München", "FC Bayern Munich", "FC Bayern München"),
    "dortmund": ("Borussia Dortmund", "BVB"),
    "psg": ("Paris Saint-Germain", "Paris Saint Germain", "PSG"),
    "atletico": ("Atletico Madrid", "Atlético de Madrid", "Atletico de Madrid"),
    "inter": ("Inter", "Inter Milan", "Internazionale", "FC Internazionale Milano"),
    "milan": ("AC Milan", "A.C. Milan"),
    "juventus": ("Juventus", "Juventus FC"),
    "napoli": ("Napoli", "SSC Napoli"),
    "roma": ("AS Roma", "A.S. Roma", "Roma"),
    "sevilla": ("Sevilla", "Sevilla FC"),
    "hilal": ("Al Hilal", "Al-Hilal", "Al Hilal SFC", "Al Hilal Saudi Club", "Al-Hilal Saudi FC", "الهلال"),
    "nassr": ("Al Nassr", "Al-Nassr", "Al Nassr FC", "Al-Nassr FC", "النصر"),
    "ittihad": ("Al Ittihad", "Al-Ittihad", "Al Ittihad FC", "Al-Ittihad FC", "الاتحاد"),
    "ahli": ("Al Ahli", "Al-Ahli", "Al Ahli Saudi", "Al-Ahli Jeddah", "الأهلي السعودي"),
    "qadisiyah": ("Al Qadisiyah", "Al-Qadisiyah", "Al-Qadisiyah FC", "القادسية"),
    "brazil": ("Brazil", "Brazil national football team", "Brasil"),
    "argentina": ("Argentina", "Argentina national football team"),
    "morocco": ("Morocco", "Morocco national football team", "Maroc"),
    "saudi-arabia": ("Saudi Arabia", "Saudi Arabia national football team"),
    "egypt": ("Egypt", "Egypt national football team"),
    "france": ("France", "France national football team"),
    "england": ("England", "England national football team"),
    "portugal": ("Portugal", "Portugal national football team"),
    "spain": ("Spain", "Spain national football team"),
    "germany": ("Germany", "Germany national football team"),
    "netherlands": ("Netherlands", "Netherlands national football team"),
    "italy": ("Italy", "Italy national football team"),
    "senegal": ("Senegal", "Senegal national football team"),
    "algeria": ("Algeria", "Algeria national football team"),
    "tunisia": ("Tunisia", "Tunisia national football team"),
    "croatia": ("Croatia", "Croatia national football team"),
    "belgium": ("Belgium", "Belgium national football team"),
}
_ALIASES = {_norm(alias): key for key, aliases in _GROUPS.items() for alias in aliases}


def team_identity(name):
    """Resolve the complete name, not a substring (e.g. Newcastle != Newcastle Jets)."""
    return _ALIASES.get(_norm(name))


def person_context(data, fixture=None, subject=None):
    """Ground a person's kit in supplied source teams, narrowing by explicit roster/event.

    Fixture IDs may only join supplied records; no ID-to-club table or extra API.
    A fixture, when supplied, is authoritative over generated article fields.
    """
    if fixture:
        teams = [((fixture.get("teams") or {}).get(side) or {}) for side in ("home", "away")]
        names = [t.get("name") for t in teams]
        linked = []
        for event in fixture.get("events") or []:
            if _norm((event.get("player") or {}).get("name")) == _norm(subject):
                linked.append(event.get("team") or {})
        for lineup in fixture.get("lineups") or []:
            people = [(p.get("player") or {}).get("name") for p in
                      (lineup.get("startXI") or []) + (lineup.get("substitutes") or [])]
            people.append((lineup.get("coach") or {}).get("name"))
            if subject and any(_norm(p) == _norm(subject) for p in people if p):
                linked.append(lineup.get("team") or {})
        narrowed = [t.get("name") for t in teams for link in linked
                    if (link.get("name") and _norm(link["name"]) == _norm(t.get("name")))
                    or (link.get("id") is not None and link.get("id") == t.get("id"))]
        if narrowed:
            names = narrowed
        elif any(link.get("name") or link.get("id") is not None for link in linked):
            return frozenset()
    else:
        names = data.get("teams_en") or []
        if not isinstance(names, (list, tuple)):
            names = []
    # Any unknown requested team leaves the person context unresolved, not guessed.
    identities = [team_identity(n) for n in names]
    return frozenset(identities) if identities and all(identities) else frozenset()


def photo_matches_context(photo, context):
    """Require positive Commons evidence and reject contradictory kit entities.

    An entity mentioned only in article data is not photographic evidence. A title
    mentioning both Barcelona and Brazil remains ambiguous and is rejected for a
    Barcelona-only story even when a caption labels it archival.
    """
    if not isinstance(photo, dict):
        return False
    if photo.get("kind") != "person":
        return True
    if not context or not isinstance(context, (set, frozenset, list, tuple)):
        return False
    evidence = _norm(str(photo.get("file_title") or "") + " " + str(photo.get("source_description") or ""))
    # These are different entities, not extensions/aliases of the famous club.
    if re.search(r"\b(?:newcastle jets|liverpool (?:montevideo|uruguay)|barcelona (?:sc|sporting|ecuador)|women|female|ladies)\b", evidence):
        return False
    # Longest-first consumes a whole name, avoiding e.g. Saudi Arabia and a
    # shorter overlapping alias being interpreted as distinct entities.
    found = set()
    for alias in sorted(_ALIASES, key=len, reverse=True):
        pattern = r"(?<!\w)" + re.escape(alias) + r"(?!\w)"
        if re.search(pattern, evidence):
            found.add(_ALIASES[alias])
            evidence = re.sub(pattern, " ", evidence)
    return bool(found and found.issubset(set(context)))
