"""Offline blocks shared by the existing page writers; never fetch or publish.

Channel registry (content/gulf_channels.json), fixture IDs only::
    {"fixtures": {"123": {"channels": ["اسم القناة"],
      "source": "https://thmanyah.com/fixture-announcement",
      "verified_at": "2026-12-01T12:00:00+03:00"}}}

Only explicit fixture entries with an allowlisted HTTPS source and a timezone-
aware verification timestamp in the preceding seven days are usable. Generic
competition rights, future verification times and naive timestamps are ignored.
The caller owns editorial verification; validating a URL does not fetch or prove
its contents. A page build should load the registry once and pass it throughout.

Optional guide publication registry (data/gulf_content_state.json)::
    {"entries": {"thmanyah-guide": {"status": "published", "kind": "page",
      "url": "https://www.fottballcia.com/p/the-existing-guide.html"}}}

The same exact key is accepted under pages/items for explicit publication-state
exports. No plan entry or URL by itself proves publication. Competition records
are used only in a separate rights-reference block, never channels_for_fixture.
They require an actual league ID/season, all_matches=true, season_from/season_to,
an official source, nonfuture verified_at and an unexpired valid_until ISO date.
The seven-day fixture-channel TTL does not apply to these long-term rights.

No guide URL is guessed, and missing/draft state renders no link. These helpers
never mutate either registry or send native Blogger metadata fields.
"""
import html
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent
CHANNELS_PATH = ROOT / "content" / "gulf_channels.json"
GUIDE_STATE_PATH = ROOT / "data" / "gulf_content_state.json"
GUIDE_KEY = "thmanyah-guide"
OFFICIAL_DOMAINS = ("thmanyah.com", "spl.sa", "spl.com.sa")
INTERNAL_DOMAINS = ("www.fottballcia.com", "fottballcia.com")
MAX_VERIFICATION_AGE = timedelta(days=7)
NO_CHANNEL = "لم تُعلن القناة لهذه المباراة"


def _load_object(path):
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def load_channels():
    return _load_object(CHANNELS_PATH)


def _safe_url(value):
    if not isinstance(value, str) or not value or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.username is not None or parsed.password is not None or parsed.port not in (None, 443):
            return None
        return parsed
    except ValueError:
        return None


def _official_source(value):
    parsed = _safe_url(value)
    return bool(parsed and parsed.scheme == "https" and parsed.hostname and any(
        parsed.hostname == domain or parsed.hostname.endswith("." + domain)
        for domain in OFFICIAL_DOMAINS
    ))


def _fixture_key(fixture_id):
    if isinstance(fixture_id, bool) or not isinstance(fixture_id, (str, int)):
        return None
    key = str(fixture_id)
    return key if re.fullmatch(r"[1-9][0-9]*", key) else None


def _verified_fixture(fixture_id, registry=None, now=None):
    key = _fixture_key(fixture_id)
    registry = load_channels() if registry is None else registry
    fixtures = registry.get("fixtures") if isinstance(registry, dict) else None
    record = fixtures.get(key) if key and isinstance(fixtures, dict) else None
    if not isinstance(record, dict) or not _official_source(record.get("source")):
        return None
    stamp = record.get("verified_at")
    if not isinstance(stamp, str):
        return None
    try:
        verified = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        current = now if now is not None else datetime.now(timezone.utc)
        if verified.tzinfo is None or verified.utcoffset() is None or current.tzinfo is None:
            return None
        if not timedelta(0) <= current - verified <= MAX_VERIFICATION_AGE:
            return None
    except (ValueError, TypeError, OverflowError):
        return None
    raw = record.get("channels")
    if not isinstance(raw, list) or not raw:
        return None
    if any(not isinstance(name, str) or not name.strip() or len(name.strip()) > 120
           or re.search(r"[\x00-\x1f\x7f]", name) for name in raw):
        return None
    channels = list(dict.fromkeys(name.strip() for name in raw))
    return {"channels": channels, "source": record["source"], "verified_at": stamp}


def channels_for_fixture(fixture_id, *, registry=None, now=None):
    """Return channel names for this fixture only, or [] (never league fallback)."""
    record = _verified_fixture(fixture_id, registry, now)
    return list(record["channels"]) if record else []


def roshn_rights_block(league_id, season, *, registry=None, now=None):
    """Separate app-rights reference, never a fixture/satellite-channel claim."""
    if _fixture_key(league_id) != "307" or type(season) is not int:
        return ""
    registry = load_channels() if registry is None else registry
    competitions = registry.get("competitions") if isinstance(registry, dict) else None
    record = competitions.get("307") if isinstance(competitions, dict) else None
    if not isinstance(record, dict) or record.get("all_matches") is not True:
        return ""
    if (type(record.get("season_from")) is not int or type(record.get("season_to")) is not int
            or not record["season_from"] <= season <= record["season_to"]
            or not _official_source(record.get("source"))):
        return ""
    current = now if now is not None else datetime.now(timezone.utc)
    try:
        stamp = record["verified_at"]
        until = record["valid_until"]
        if not isinstance(stamp, str) or not isinstance(until, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", until):
            return ""
        verified = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if (verified.tzinfo is None or current.tzinfo is None or verified > current
                or current.date() > date.fromisoformat(until)):
            return ""
    except (KeyError, ValueError, TypeError, OverflowError):
        return ""
    platform, territory = record.get("platform"), record.get("territory")
    if any(not isinstance(value, str) or not value.strip() or len(value) > 200
           or re.search(r"[\x00-\x1f\x7f]", value) for value in (platform, territory)):
        return ""
    return ("<p class='fc-roshn-rights' style='font-size:14px'>"
            f"حقوق متابعة دوري روشن {season}-{season + 1}: <strong>{html.escape(platform)} — داخل دول الحقوق</strong> "
            f"({html.escape(territory)}). هذا وصف لحقوق المنصة الرقمية لدوري روشن فقط، وليس تحديدًا لقناة فضائية لأي مباراة، "
            "ولا يشمل مباريات بطولات الاتحاد الآسيوي. "
            f"<a href='{html.escape(record['source'], quote=True)}'>المصدر الرسمي ونطاق الحقوق</a>.</p>")


def fixture_channels_html(fixture_id, *, registry=None, now=None):
    """Escaped inline content suitable for an existing match row or FAQ."""
    record = _verified_fixture(fixture_id, registry, now)
    if not record:
        return f"<span class='fc-fixture-channels'>{NO_CHANNEL}</span>"
    channels = html.escape("، ".join(record["channels"]))
    source = html.escape(record["source"], quote=True)
    return (f"<span class='fc-fixture-channels'>القنوات الناقلة: {channels} "
            f"(<a href='{source}' rel='nofollow noopener'>المصدر الرسمي</a>)</span>")


def internal_https(url):
    """Upgrade only this site's internal HTTP hrefs; leave external URLs alone."""
    parsed = _safe_url(url)
    if parsed and parsed.scheme == "http" and parsed.hostname in INTERNAL_DOMAINS:
        return urlunsplit(parsed._replace(scheme="https"))
    return url


def published_guide_url(registry=None):
    registry = _load_object(GUIDE_STATE_PATH) if registry is None else registry
    record = None
    for collection in ("entries", "pages", "items"):
        pages = registry.get(collection) if isinstance(registry, dict) else None
        if isinstance(pages, dict) and GUIDE_KEY in pages:
            record = pages[GUIDE_KEY]
            break
    if (not isinstance(record, dict) or record.get("status") != "published"
            or record.get("kind", "page") != "page"):
        return ""
    url = internal_https(record.get("url"))
    parsed = _safe_url(url)
    if (not parsed or parsed.scheme != "https" or parsed.hostname not in INTERNAL_DOMAINS
            or not re.fullmatch(r"/p/[a-z0-9-]+\.html", parsed.path)
            or parsed.query or parsed.fragment):
        return ""
    return url


def guide_block(registry=None):
    url = published_guide_url(registry)
    if not url:
        return ""
    return ("<p style='font-size:14px'>للمزيد: "
            f"<a href='{html.escape(url, quote=True)}'>دليل متابعة دوري روشن عبر ثمانية</a>. "
            "تُذكر القناة الخاصة بكل مباراة أعلاه فقط عند توفر إعلان موثّق لها.</p>")


def truncate_words(text, limit=60):
    """Fit a title without cutting through its final word."""
    words = str(text).split()
    result = []
    for word in words:
        candidate = " ".join(result + [word])
        if len(candidate) > limit:
            break
        result.append(word)
    return " ".join(result)
