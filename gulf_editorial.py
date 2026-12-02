"""Regional ordering for already-eligible news; never bypass editorial gates."""
import re

_SAUDI = re.compile(
    r"saudi|roshn|al[- ]?hilal|al[- ]?nassr|al[- ]?ittihad|al[- ]?ahli|"
    r"السعودي|السعودية|روشن|الهلال|النصر|الاتحاد|الأهلي|الاهلي", re.I)
_ASIA = re.compile(r"(?:afc\s+)?asian\s+cup|كأس آسيا|كاس اسيا|كأس اسيا", re.I)
_ELITE = re.compile(r"champions\s+league\s+elite|أبطال آسيا|ابطال اسيا", re.I)
_TRANSFERS = re.compile(r"transfer|signs?|contract|january|انتقال|صفقة|تعاقد|يناير", re.I)
_RONALDO = re.compile(r"ronaldo|رونالدو", re.I)
_NASSR = re.compile(r"al[- ]?nassr|النصر", re.I)


def gulf_priority(title, description=""):
    """Rank existing candidates, without granting eligibility or extra quota."""
    text = f"{title or ''} {description or ''}"
    if _ASIA.search(text):
        return 2  # Owner deferred the Asian Cup while the revised schedule is pending.
    if _ELITE.search(text) and _SAUDI.search(text):
        return 5
    if _RONALDO.search(text) and _NASSR.search(text):
        return 5
    if _SAUDI.search(text):
        return 6 if _TRANSFERS.search(text) else 5
    return 0
