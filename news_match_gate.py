"""Guard RSS fixture coverage using current, verified fixtures, not keyword scores."""
import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

import sports_bot as sb
import match_policy

RUH = ZoneInfo("Asia/Riyadh")
FIXTURE_CATEGORIES = {"match", "schedule", "lineup", "tv", "preview", "result"}
FIXTURE_TYPES = {"match_preview", "match_report"}
PREMATCH_CATEGORIES = {"schedule", "lineup", "tv", "preview"}
SOURCE_PREVIEW = re.compile(
    r"\bpreview\b|predicted line|kick.?off time|how to watch|where to watch|tv channel|"
    r"موعد مباراة|التشكيلة المتوقعة|القنوات الناقلة", re.I)
SOURCE_RESULT = re.compile(r"\bmatch report\b|\bfull.?time\b|نتيجة مباراة|ملخص مباراة", re.I)


def norm(name):
    name = unicodedata.normalize("NFKD", str(name or "")).casefold()
    name = "".join(c for c in name if not unicodedata.combining(c))
    name = re.sub(r"[^a-z0-9]+", " ", name).strip()
    aliases = {
        "man city": "manchester city", "man utd": "manchester united",
        "man united": "manchester united", "psg": "paris saint germain",
        "atletico": "atletico madrid", "bayern munich": "bayern munchen",
        "inter milan": "inter", "al hilal": "al hilal saudi fc",
        "al ittihad": "al ittihad fc", "al ahli": "al ahli jeddah",
    }
    return aliases.get(name, name)


class FixtureNewsGate:
    """Fetch today's fixtures at most once per run; fail closed for fixture coverage."""

    def __init__(self, now=None, fetch=None):
        self.now = now  # None uses a fresh clock on each check, including before publication.
        self.fetch = fetch or sb.football
        self._fixtures = None
        self._fixture_day = None

    def required(self, data, source_title="", source_description=""):
        cat = str(data.get("category") or "").strip().lower()
        kind = str(data.get("article_type") or "").strip().lower()
        text = f"{source_title} {source_description}"
        return (cat in FIXTURE_CATEGORIES or kind in FIXTURE_TYPES
                or bool(SOURCE_PREVIEW.search(text) or SOURCE_RESULT.search(text)))

    def allow(self, data, source_title="", source_description=""):
        if not self.required(data, source_title, source_description):
            return True
        teams = {norm(x) for x in (data.get("teams_en") or []) if norm(x)}
        if len(teams) != 2:
            return False
        now = self.now or datetime.now(RUH)
        day = now.astimezone(RUH).strftime("%Y-%m-%d")
        if self._fixtures is None or self._fixture_day != day:
            self._fixture_day = day
            try:
                self._fixtures = self.fetch(
                    "fixtures", date=day,
                    timezone="Asia/Riyadh") or []
            except Exception as exc:
                print("تعذر التحقق من مباراة الخبر؛ لن تُنشر التغطية:", str(exc)[:150], flush=True)
                self._fixtures = []
        cat = str(data.get("category") or "").strip().lower()
        kind = str(data.get("article_type") or "").strip().lower()
        text = f"{source_title} {source_description}"
        prematch = (cat in PREMATCH_CATEGORIES or kind == "match_preview"
                    or bool(SOURCE_PREVIEW.search(text)))
        report = cat in ("result", "match") or kind == "match_report" or bool(SOURCE_RESULT.search(text))
        for f in self._fixtures:
            pair = {norm((f.get("teams", {}).get(side) or {}).get("name"))
                    for side in ("home", "away")}
            if pair != teams or not match_policy.is_today_fixture(f, now):
                continue
            if not match_policy.is_major_match(f):
                continue
            status = ((f.get("fixture") or {}).get("status") or {}).get("short")
            if prematch and status != "NS":
                continue
            if report and not prematch:
                goals = f.get("goals") or {}
                if status not in ("FT", "AET", "PEN") or not all(
                        isinstance(goals.get(s), int) and not isinstance(goals[s], bool)
                        and goals[s] >= 0 for s in ("home", "away")):
                    continue
            return True
        return False


def score_in_title(title):
    """Final score belongs in report content, not the new editorial title."""
    return bool(re.search(r"\d+\s*[-–—:：]\s*\d+|نتيجة\s*(?:و|وملخص|مباراة)?", title or ""))
