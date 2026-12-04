"""Deterministic source coverage telemetry; no model, football API or Blogger calls.

A checked feed or zero fresh candidates is NOT evidence that no important news
exists. Club/league labels are curated text context, not verified source facts.
"""
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlsplit

TZ = timezone(timedelta(hours=3))
CLUBS = {
    "Saudi Arabia": {
        "Al-Hilal Saudi FC": ("al-hilal", "al hilal", "الهلال السعودي"),
        "Al-Nassr": ("al-nassr", "al nassr", "النصر السعودي"),
        "Al-Ittihad FC": ("al-ittihad", "al ittihad", "اتحاد جدة", "الاتحاد السعودي"),
        "Al-Ahli Jeddah": ("al-ahli", "al ahli", "أهلي جدة", "اهلي جدة", "الأهلي السعودي", "الاهلي السعودي"),
        "Al-Qadisiyah FC": ("al-qadisiyah", "al qadisiyah", "al-qadsiah", "al qadsiah", "القادسية السعودي"),
    },
    "Spain": {
        "Real Madrid": ("real madrid", "ريال مدريد"),
        "Barcelona": ("barcelona", "برشلونة"),
        "Atletico Madrid": ("atletico", "atlético", "أتلتيكو مدريد", "اتلتيكو مدريد", "أتلتيكو", "أتليتكو مدريد"),
    },
    "England": {
        "Manchester City": ("manchester city", "man city", "مانشستر سيتي"),
        "Liverpool": ("liverpool", "ليفربول"),
        "Arsenal": ("arsenal", "أرسنال", "ارسنال"),
        "Manchester United": ("manchester united", "man utd", "man united", "مانشستر يونايتد"),
        "Chelsea": ("chelsea", "تشيلسي"),
        "Tottenham": ("tottenham", "spurs", "توتنهام", "توتنام"),
        "Newcastle": ("newcastle", "نيوكاسل"),
    },
    "Italy": {
        "Inter": ("inter milan", "internazionale", "inter", "إنتر ميلان", "انتر ميلان", "إنتر", "انتر"),
        "AC Milan": ("ac milan", "إيه سي ميلان", "اي سي ميلان", "ميلان"),
        "Juventus": ("juventus", "يوفنتوس", "يوفينتوس"),
        "Napoli": ("napoli", "نابولي"),
        "AS Roma": ("as roma", "roma", "روما"),
    },
    "Germany": {
        "Bayern München": ("bayern", "بايرن ميونيخ", "بايرن"),
        "Borussia Dortmund": ("dortmund", "borussia dortmund", "بوروسيا دورتموند", "بروسيا دورتموند", "دورتموند"),
        "Bayer Leverkusen": ("leverkusen", "باير ليفركوزن", "ليفركوزن"),
    },
    "France": {"Paris Saint Germain": ("psg", "paris saint-germain", "paris saint germain", "باريس سان جيرمان", "باريس سان جرمان")},
    # Existing approved Egyptian/African clubs remain additive, never replaced.
    "Egypt/Africa": {
        "Al Ahly": ("al ahly", "الأهلي المصري", "الاهلي المصري"),
        "Zamalek": ("zamalek", "الزمالك"),
        "Wydad AC": ("wydad", "الوداد"),
        "Esperance Sportive De Tunis": ("esperance", "espérance", "الترجي", "الترجى"),
    },
}
SAUDI_SHORT = {"Al-Hilal Saudi FC": "الهلال", "Al-Nassr": "النصر", "Al-Ittihad FC": "الاتحاد",
               "Al-Ahli Jeddah": "الأهلي", "Al-Qadisiyah FC": "القادسية"}
SAUDI_CONTEXT = re.compile(r"السعودي|السعودية|روشن|جدة|saudi|roshn", re.I)
EGYPT_CONTEXT = re.compile(r"المصري|مصر|القاهرة|egypt", re.I)
# Only live HTTP/XML-verified football-specific existing feeds; Sky 12040 is
# mixed sport and deliberately NOT authorized for a path exception.
VERIFIED_FOOTBALL_FEEDS = {
    "https://feeds.bbci.co.uk/sport/football/rss.xml": ("www.bbc.co.uk", "www.bbc.com"),
    "https://feeds.bbci.co.uk/sport/football/european/rss.xml": ("www.bbc.co.uk", "www.bbc.com"),
    "https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml": ("www.bbc.co.uk", "www.bbc.com"),
    "https://www.theguardian.com/football/championsleague/rss": ("www.theguardian.com",),
    "https://www.theguardian.com/football/rss": ("www.theguardian.com",),
    "https://www.skysports.com/rss/11095": ("www.skysports.com",),
}
# No Arabic feed was added: official FilGoal category RSS returned HTTP 403 on
# 2026-12-04. Do not register guessed or general-sports Arabic endpoints here.
AR_EVENTS = (
    ("إصابة", "اصابة"), ("إقالة", "اقالة"), ("انتقال",), ("إيقاف", "ايقاف"),
)
YOUTH_RE = re.compile(r"\byouth\b|\bacademy\b|\bu[- ]?(?:1[3-9]|2[013])\b|under[- ]?(?:1[3-9]|2[013])\b|"
                      r"ناشئ|ناشئين|ناشئات|للشباب|منتخب الشباب|فريق الشباب|تحت\s*(?:1[3-9]|2[013]|١[٣-٩]|٢[٠١٣])", re.I)
NONFOOTBALL_RE = re.compile(r"basketball|volleyball|handball|\btennis\b|\bcricket\b|\brugby\b|\bgolf\b|"
                             r"formula\s*(?:1|one)|/f1/|\besports?\b|كرة السلة|لكرة السلة|كرة اليد|لكرة اليد|"
                             r"الكرة الطائرة|التنس|الكريكيت|الرجبي|الجولف|الفورمولا|رياضات إلكترونية|الرياضات الإلكترونية", re.I)
BETTING_RE = re.compile(r"مراهن|رهان|كازينو|\bbet(?:ting|s)?\b|\bodds\b|\bcasino\b", re.I)


def _text(text):
    return re.sub(r"[\u064b-\u065f\u0670ـ]", "", unquote(text or "")).lower()


def contains(text, alias):
    conjunction = r"(?:و)?" if re.search(r"[\u0621-\u064a]", alias) else ""
    return bool(re.search(r"(?<!\w)" + conjunction + re.escape(_text(alias)) + r"(?!\w)", _text(text)))


def club_matches(text):
    t = _text(text)
    out = {}
    for league, clubs in CLUBS.items():
        for club, aliases in clubs.items():
            if any(contains(t, a) for a in aliases):
                if club == "Inter" and contains(t, "inter miami") and not any(contains(t, a) for a in aliases if a != "inter"):
                    continue
                # 'ميلان' inside 'إنتر ميلان' must not invent a second club.
                if club == "AC Milan" and not any(contains(t, a) for a in aliases[:-1]) and not re.search(r"(?<!إنتر )(?<!انتر )\bميلان\b", t):
                    continue
                out[club] = league
    if SAUDI_CONTEXT.search(t) and not re.search(r"الهلال السوداني|القادسية الكويتي", t):
        for club, alias in SAUDI_SHORT.items():
            if contains(t, alias) or (club == "Al-Ahli Jeddah" and contains(t, "الاهلي")):
                out[club] = "Saudi Arabia"
    if EGYPT_CONTEXT.search(t) and (contains(t, "الأهلي") or contains(t, "الاهلي")):
        out["Al Ahly"] = "Egypt/Africa"
    return out


def additional_score(text, legacy_aliases):
    """One additional point per newly recognized club, not per spelling/repeat."""
    t = _text(text)
    n = 0
    for club, league in club_matches(t).items():
        aliases = CLUBS[league][club]
        if not any(a in legacy_aliases and a in t for a in aliases):
            n += 1
    return n + sum(any(contains(t, a) for a in variants) for variants in AR_EVENTS)


def exclusion_reason(*texts):
    text = _text(" ".join(t or "" for t in texts))
    if YOUTH_RE.search(text):
        return "youth"
    if NONFOOTBALL_RE.search(text):
        return "nonfootball"
    if BETTING_RE.search(text):
        return "betting"
    return ""


def football_url_allowed(feed, link, title, desc=""):
    p = urlsplit(link)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        return False
    if re.search(r"football|soccer", link, re.I):
        return True  # Preserve the original English URL admission rule.
    return (p.scheme == "https" and p.hostname in VERIFIED_FOOTBALL_FEEDS.get(feed, ())
            and bool(club_matches(f"{title} {desc}"))
            and not exclusion_reason(title, desc, link))


class CoverageAudit:
    """Mutable JSON-only day/run data. Requests/candidates are not publication."""
    def __init__(self, state, now=None, mode="scheduled"):
        now = now or datetime.now(TZ)
        date = now.astimezone(TZ).date().isoformat()
        days = state.setdefault("news_coverage", {})
        for old in sorted(days)[:-6]:
            del days[old]
        self.day = days.setdefault(date, {
            "schema_version": 1, "date_riyadh": date,
            "limitation": "Configured RSS and bounded official SPL supplement only; zero fresh candidates does not prove absence of important news.",
            "fresh_definition": "Eligible normalized URLs not consumed by existing state in this scan; pubDate is recorded, not a new admission gate.",
            "feeds": {}, "candidates": {}, "exclusions": {}, "runs": [],
            "approved_clubs": {club: {"league": league} for league, cs in CLUBS.items() for club in cs},
        })
        self.day["limitation"] = "Configured RSS and bounded official SPL supplement only; zero fresh candidates does not prove absence of important news."
        self.run = {"checked_at": now.astimezone(TZ).isoformat(), "mode": mode,
                    "status": "running", "feeds_checked": 0, "feeds_ok": 0,
                    "eligible_candidates": 0, "confirmed_drafts": 0, "exclusions": {}}
        self.day["runs"].append(self.run)
        del self.day["runs"][:-48]

    def feed(self, url, *, status, items=0, http_status=None, error=None):
        previous = self.day["feeds"].get(url, {})
        record = {"checked_at": self.run["checked_at"], "status": status,
                  "items": items, "requests_today": previous.get("requests_today", 0) + 1}
        if http_status is not None:
            record["http_status"] = http_status
        if error:
            record["error"] = error
        self.day["feeds"][url] = record
        self.run["feeds_checked"] += 1
        self.run["feeds_ok"] += status == "ok"

    def item(self, feed, link, key, title, desc, reason, *, score=0, important=False, published_at=""):
        clubs = club_matches(f"{title} {desc}")
        if reason != "eligible":
            for counts in (self.day["exclusions"], self.run["exclusions"]):
                counts[reason] = counts.get(reason, 0) + 1
        else:
            self.run["eligible_candidates"] += 1
        if not clubs:
            return
        previous = self.day["candidates"].get(key, {})
        record = {"url": link, "title": title, "clubs": clubs, "score": score,
                  "important": important, "published_at": published_at,
                  "eligible": reason == "eligible",
                  "last_checked_at": self.run["checked_at"],
                  "feeds": sorted(set(previous.get("feeds", []) + [feed])),
                  "outcome": "pending_existing_gates" if reason == "eligible" else "excluded",
                  "reason": reason}
        record["feed_observations"] = {**previous.get("feed_observations", {}), feed: reason}
        if reason in ("seen_or_duplicate_url", "unverified_football_url", "duplicate_story") and previous.get("eligible"):
            record.update({k: previous[k] for k in ("eligible", "outcome", "reason", "important", "score")})
        # A repeated/consumed RSS item must never erase a confirmed draft outcome.
        if previous.get("outcome") == "confirmed_draft":
            record.update({k: previous[k] for k in ("eligible", "outcome", "reason", "post_id")})
        self.day["candidates"][key] = record

    def outcome(self, key, reason, post=None):
        record = self.day["candidates"].get(key)
        if reason == "confirmed_draft":
            if not isinstance(post, dict) or not post.get("id") or post.get("status") != "DRAFT":
                raise ValueError("Coverage success requires an actual DRAFT response with an id")
            self.run["confirmed_drafts"] += 1
        else:
            self.run["exclusions"][reason] = self.run["exclusions"].get(reason, 0) + 1
            self.day["exclusions"][reason] = self.day["exclusions"].get(reason, 0) + 1
        if record and record.get("outcome") != "confirmed_draft":
            record.update(outcome="confirmed_draft" if post else "held", reason=reason)
            if post:
                record["post_id"] = str(post["id"])

    def finish(self, status="completed"):
        self.run["status"] = status
        self.run["zero_fresh_candidates"] = self.run["eligible_candidates"] == 0
        _summarize(self.day)


def _summarize(day):
    for club, result in day["approved_clubs"].items():
        records = [r for r in day["candidates"].values() if club in r["clubs"]]
        eligible = [r for r in records if r["eligible"]]
        result.update(scanned_feeds=bool(day["feeds"]), observed_items=len(records),
                      observed_candidates=len(eligible),
                      important_candidates=sum(r["important"] for r in eligible),
                      confirmed_drafts=sum(r["outcome"] == "confirmed_draft" for r in records),
                      status="candidates_observed" if eligible else "no_candidates_observed_not_absence")


def persist(state, root):
    """Atomic per-day artifact, also recovered inside existing seo_state.json."""
    for date, day in state.get("news_coverage", {}).items():
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise ValueError("Invalid coverage date")
        if day["runs"] and day["runs"][-1]["status"] == "running":
            day["runs"][-1]["status"] = "interrupted"
            day["runs"][-1]["zero_fresh_candidates"] = day["runs"][-1]["eligible_candidates"] == 0
        _summarize(day)
        directory = os.path.join(root, "data", "news_coverage")
        os.makedirs(directory, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".coverage-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(day, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(temp, os.path.join(directory, date + ".json"))
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
