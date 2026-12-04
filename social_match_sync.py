"""Read-only fixture discovery for manual SOCIAL cards, not article eligibility.

The caller supplies fresh API-Football fixture objects from bounded date queries
and, optionally, already fetched published Blogger posts/report receipts. This
module never fetches a feed, reads the disabled match-page ledger, calls Blogger,
posts to X, or writes files. ``sync_social_matches`` only merges in-memory state;
video generation is opt-in through the existing make_tiktok callback.

A complete -48h/+40h window can cross four/five Riyadh calendar dates: callers
must not silently substitute a three-date window for it. Flattened today/results
JSON lacks league/team IDs and is intentionally NOT accepted as API evidence.
"""
from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo

from important_match_policy import LISTED_CLUBS, _team, important_reasons
from important_preview_registry import safe_url
from match_policy import is_senior_fixture, major_reasons

RUH = ZoneInfo("Asia/Riyadh")
SITE = "https://www.fottballcia.com"
FINISHED = frozenset({"FT", "AET", "PEN"})
ACTIVE = frozenset({"NS", "TBD", "1H", "HT", "2H", "ET", "BT", "P", "LIVE", "INT", "SUSP"})
ZONES = (("السعودية", "Asia/Riyadh"), ("الإمارات", "Asia/Dubai"),
         ("مصر", "Africa/Cairo"), ("المغرب", "Africa/Casablanca"))
DAYS = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")
MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس",
          "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")
_LISTED = frozenset(_team(name) for name in LISTED_CLUBS)
# Verified provider competition IDs only; exact country/name guards prevent an
# unrelated/youth/friendly competition from granting listed-club eligibility.
_OFFICIAL = {
    307: ({"saudi arabia"}, {"pro league", "saudi pro league"}),
    39: ({"england"}, {"premier league"}),
    140: ({"spain"}, {"la liga"}),
    135: ({"italy"}, {"serie a"}),
    78: ({"germany"}, {"bundesliga"}),
    61: ({"france"}, {"ligue 1"}),
    504: ({"saudi arabia"}, {"king s cup", "kings cup", "king cup"}),
    143: ({"spain"}, {"copa del rey"}),
    45: ({"england"}, {"fa cup"}),
    137: ({"italy"}, {"coppa italia"}),
    81: ({"germany"}, {"dfb pokal", "german cup"}),
    2: ({"world", "europe"}, {"uefa champions league"}),
    3: ({"world", "europe"}, {"uefa europa league"}),
    848: ({"world", "europe"}, {"uefa europa conference league", "uefa conference league"}),
    17: ({"world", "asia"}, {"afc champions league", "afc champions league elite"}),
    18: ({"world", "asia"}, {"afc champions league two", "afc champions league 2"}),
}
_MARKER = re.compile(r"<!--\s*(?:match-report|important-preview|match-page):fixture=(\d+)\s*-->")
_LD = re.compile(r"<script\b[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S)


def _id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    return value if isinstance(value, int) and value > 0 else None


def _aware(value):
    try:
        value = datetime.fromisoformat(value) if isinstance(value, str) else value
        return value.astimezone(RUH) if isinstance(value, datetime) and value.utcoffset() is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _clock(now):
    clock = datetime.now(RUH) if now is None else _aware(now)
    if clock is None:
        raise ValueError("SOCIAL sync requires an aware clock")
    return clock


def fixture_dates(now=None):
    """Bounded date-only API buckets covering the entire rolling window (max 5)."""
    now = _clock(now)
    first, last = (now - timedelta(hours=48)).date(), (now + timedelta(hours=40)).date()
    return [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def validated_fixture(f, now=None):
    """Require real API identity, senior teams, aware kickoff and supported status."""
    now = _clock(now)
    try:
        if not is_senior_fixture(f):
            return False
        fix, teams, league = f["fixture"], f["teams"], f["league"]
        if not isinstance(league, Mapping) or not _id(league.get("id")):
            return False
        if not _id(fix.get("id")) or any(not _id(teams[s].get("id")) for s in ("home", "away")):
            return False
        if _id(teams["home"]["id"]) == _id(teams["away"]["id"]):
            return False
        kickoff = _aware(fix.get("date"))
        status = fix["status"]["short"]
        if kickoff is not None and kickoff > now and status in FINISHED:
            return False
        return (kickoff is not None and -48 <= (kickoff - now).total_seconds() / 3600 <= 40
                and status in ACTIVE | FINISHED)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def confirmed_finished(f, now=None):
    """A minute count/live score is NEVER a final result; null is not zero."""
    now = _clock(now)
    if not validated_fixture(f, now):
        return False
    goals = f.get("goals") or {}
    return (f["fixture"]["status"]["short"] in FINISHED and _aware(f["fixture"]["date"]) <= now
            and isinstance(goals, Mapping)
            and all(isinstance(goals.get(s), int) and not isinstance(goals[s], bool)
                    and goals[s] >= 0 for s in ("home", "away")))


def listed_official_reasons(f):
    """SOCIAL-only expansion: an exact listed senior club in a curated competition."""
    if not is_senior_fixture(f):
        return []
    league = f.get("league") or {}
    rule = _OFFICIAL.get(_id(league.get("id")))
    if not rule or not any(_team(f["teams"][s]["name"]) in _LISTED for s in ("home", "away")):
        return []
    countries, names = rule
    if _team(league.get("country")) not in countries or _team(league.get("name")) not in names:
        return []
    return ["بطاقة اجتماعية لناد من القائمة المعتمدة في دوري أو كأس رسمي معتمد"]


def _events(value):
    if isinstance(value, list):
        for node in value:
            yield from _events(node)
    elif isinstance(value, Mapping):
        kind = value.get("@type")
        if kind == "SportsEvent" or isinstance(kind, list) and "SportsEvent" in kind:
            yield value
        if "@graph" in value:
            yield from _events(value["@graph"])


def published_match(f, posts=(), *, now=None, ar_team=None):
    """Use exact fixture markers OR ordered SportsEvent teams + aware kickoff.

    Supplied posts must be public/LIVE (a missing status is accepted for public
    feed objects with an aware published timestamp). Drafts and guessed title
    matches are never evidence. A conflicting explicit marker fails closed.
    """
    now = _clock(now)
    translate = ar_team or (lambda name: name)
    fid, kickoff = _id(f["fixture"]["id"]), _aware(f["fixture"]["date"])
    for post in posts:
        if (not isinstance(post, Mapping) or not isinstance(post.get("url"), str)
                or not safe_url(post.get("url"))):
            continue
        status = post.get("status")
        published = _aware(post.get("published"))
        if status is not None and str(status).upper() not in {"LIVE", "PUBLISHED"}:
            continue
        if published is None or published > now:
            continue
        body = post.get("content") or ""
        if not isinstance(body, str):
            continue
        markers = {_id(m) for m in _MARKER.findall(body)}
        if markers:
            if markers == {fid}:
                return post
            continue
        for raw in _LD.findall(body):
            try:
                events = list(_events(json.loads(raw)))
            except (TypeError, ValueError):
                continue
            for event in events:
                start = _aware(event.get("startDate"))
                if start is None or kickoff is None or abs((start - kickoff).total_seconds()) > 60:
                    continue
                matched = True
                for side in ("home", "away"):
                    team = event.get(side + "Team") or {}
                    if not isinstance(team, Mapping):
                        matched = False
                        break
                    original = f["teams"][side]["name"]
                    if _team(team.get("name")) not in {_team(original), _team(translate(original))}:
                        matched = False
                        break
                if matched:
                    return post
    return None


def _text(entry, f, final):
    lines = [f'{entry["home_ar"]} × {entry["away_ar"]}', entry["tk"]["league"], entry["tk"]["when"] + " بتوقيت السعودية"]
    if final:
        lines.append(f'النتيجة النهائية: {entry["home_ar"]} {f["goals"]["home"]}-{f["goals"]["away"]} {entry["away_ar"]}')
        if f["fixture"]["status"]["short"] == "AET":
            lines.append("انتهت بعد التمديد")
        elif f["fixture"]["status"]["short"] == "PEN":
            lines.append("انتهت بركلات الترجيح")
    elif f["fixture"]["status"]["short"] in {"NS", "TBD"}:
        lines.append("موعد المباراة ومتابعة النتيجة والأحداث")
        if entry["tk"]["channels"]:
            lines.append("القنوات: " + "، ".join(entry["tk"]["channels"]))
    else:
        lines.append("متابعة المباراة والنتيجة والأحداث؛ لم تُؤكد النتيجة النهائية بعد")
    return "\n".join(lines + [entry["url"]])


def candidates(fixtures, *, now=None, published_posts=(), report_ids=(), ar_team=None,
               leagues=None, tv=None, zones=ZONES):
    """All approved unique fixtures, chronological; no article quota or API calls.

    ``report_ids`` is the existing successful-report ledger, NOT report_posts
    (which may include drafts/previews). APIs may be passed as a response list or
    {"response": [...]}; flattened local match JSON fails validation.
    """
    now = _clock(now)
    if isinstance(fixtures, Mapping):
        fixtures = fixtures.get("response", [])
    translate, leagues, tv = ar_team or (lambda name: name), leagues or {}, tv or {}
    reports = {_id(fid) for fid in report_ids}
    posts, seen, out = list(published_posts), set(), []
    for f in fixtures or ():
        if not validated_fixture(f, now):
            continue
        fid = _id(f["fixture"]["id"])
        if fid in seen:
            continue
        seen.add(fid)
        post = published_match(f, posts, now=now, ar_team=translate)
        reasons = important_reasons(f) or major_reasons(f) or listed_official_reasons(f)
        if not reasons and fid in reports:
            reasons = ["مباراة لها تقرير سابق في سجل التقارير المعتمد"]
        if not reasons and post:
            reasons = ["مباراة مرتبطة بمقال منشور بهوية مباراة موثقة"]
        if not reasons:
            continue
        kickoff, lid = _aware(f["fixture"]["date"]), _id(f["league"]["id"])
        home, away = (f["teams"][s] for s in ("home", "away"))
        H, A = translate(home["name"]) or home["name"], translate(away["name"]) or away["name"]
        tk = {"home": H, "away": A, "league": leagues.get(lid) or f["league"].get("name") or "",
              "when": f"{DAYS[kickoff.weekday()]} {kickoff.day} {MONTHS[kickoff.month - 1]} - {kickoff:%H:%M}",
              "home_logo": home.get("logo"), "away_logo": away.get("logo"),
              "channels": list(tv.get(lid) or []),
              "times": [(name, kickoff.astimezone(ZoneInfo(zone)).strftime("%H:%M")) for name, zone in zones],
              "xi_home": [], "xi_away": [], "form_home": None, "form_away": None, "pred": ""}
        entry = {"fid": fid, "src": "social", "post_id": None, "kickoff": kickoff.isoformat(timespec="seconds"),
                 "home_ar": H, "away_ar": A, "home_id": _id(home["id"]), "away_id": _id(away["id"]),
                 "league_id": lid, "players_ar": {}, "published": now.isoformat(timespec="seconds"),
                 "official": False, "url": post["url"] if post else f"{SITE}/p/match.html?id={fid}",
                 "tweet_id": None, "img": "", "tk": tk, "video": "",
                 "social_status": f["fixture"]["status"]["short"], "social_verified_at": now.isoformat(timespec="seconds"),
                 "fixture_status": f["fixture"]["status"]["short"],
                 "social_reasons": reasons}
        final = confirmed_finished(f, now)
        entry["tweet"] = _text(entry, f, final)
        out.append({"fixture": f, "entry": entry, "finished": final})
    out.sort(key=lambda row: (row["entry"]["kickoff"], row["entry"]["fid"]))
    return out


def sync_social_matches(state, fixtures, *, now=None, make_tiktok=None, slug_words=None,
                        max_new_videos=4, **options):
    """Merge SOCIAL entries, preserve all prior assets, retry only unmade videos.

    ``make_tiktok(tk, slug, fid)`` is previews.make_tiktok; ``slug_words(text, 10)``
    may be previews.sp.slug_words. At most four video attempts per call; ALL
    candidates still become cards. Ended fixtures use the caller's result worker,
    not a newly generated prematch video. Existing completed videos/results are
    never recreated, including legacy entries. A verified final within 48h can
    recover legacy result_done='gaveup', but no other completion receipt is reset.
    """
    if not isinstance(state, dict) or not isinstance(state.get("posts", []), list):
        raise ValueError("Malformed SOCIAL state")
    if not isinstance(max_new_videos, int) or isinstance(max_new_videos, bool) or max_new_videos < 0:
        raise ValueError("max_new_videos must be a nonnegative integer")
    now = _clock(now)
    rows = candidates(fixtures, now=now, **options)
    existing = {_id(e.get("fid")): e for e in state.setdefault("posts", []) if isinstance(e, dict)}
    summary = {"added": [], "refreshed": [], "video_attempts": 0, "warnings": []}
    for row in rows:
        fresh, f = row["entry"], row["fixture"]
        fid = fresh["fid"]
        entry = existing.get(fid)
        image_identity_matches = (entry is None or (
            all(type(entry.get(key)) is int and entry[key] == fresh[key]
                for key in ("fid", "home_id", "away_id"))
            and _aware(entry.get("kickoff")) == _aware(fresh["kickoff"])))
        if entry is None:
            entry = deepcopy(fresh)
            state["posts"].append(entry)
            existing[fid] = entry
            summary["added"].append(fid)
        else:
            summary["refreshed"].append(fid)
            entry["social_status"] = fresh["social_status"]
            entry["fixture_status"] = fresh["fixture_status"]
            entry["social_verified_at"] = fresh["social_verified_at"]
            for key in ("tk", "tweet", "url", "kickoff", "home_ar", "away_ar", "home_id", "away_id", "league_id"):
                if not entry.get(key):
                    entry[key] = deepcopy(fresh[key])
            if entry.get("src") == "social":
                entry["kickoff"] = fresh["kickoff"]
                if row["finished"] and not entry.get("tweet_id"):
                    fresh["url"] = entry["url"]  # Never overwrite a known article URL.
                    entry["tweet"] = _text(fresh, f, True)
        # Image evidence is independent of video/event completeness. Exact ordered
        # team identity is mandatory; a stale result/video is never final proof.
        if entry.get("src") == "social":
            entry.pop("social_final_score", None)
            if (row["finished"] and image_identity_matches and all(entry.get(key) == fresh[key]
                    for key in ("fid", "home_id", "away_id", "kickoff"))):
                proof = {key: fresh[key] for key in ("fid", "home_id", "away_id", "kickoff")}
                proof.update(status=fresh["fixture_status"], verified_at=fresh["social_verified_at"],
                             gh=f["goals"]["home"], ga=f["goals"]["away"])
                penalties = (f.get("score") or {}).get("penalty") or {}
                if proof["status"] != "PEN" or all(type(penalties.get(s)) is int
                        and penalties[s] >= 0 for s in ("home", "away")):
                    if proof["status"] == "PEN":
                        proof.update(pen_home=penalties["home"], pen_away=penalties["away"])
                    entry["social_final_score"] = proof
        if row["finished"]:
            if not entry.get("result"):
                entry["result"] = {"gh": f["goals"]["home"], "ga": f["goals"]["away"]}
            if entry.get("result_done") == "gaveup" and not entry.get("result_video"):
                entry.pop("result_done")
            continue
        # A stale/invalid FT payload must not create a prematch or result video.
        if fresh["social_status"] in FINISHED:
            continue
        if (make_tiktok is None or entry.get("video") or entry.get("result_video") or entry.get("result_done")
                or summary["video_attempts"] >= min(max_new_videos, 4)
                or not entry["tk"].get("home_logo") or not entry["tk"].get("away_logo")):
            continue
        summary["video_attempts"] += 1
        try:
            title = f'{f["teams"]["home"]["name"]} vs {f["teams"]["away"]["name"]}'
            slug = slug_words(title, 10) if slug_words else f"social-match-{fid}"
            video = make_tiktok(deepcopy(entry["tk"]), slug, fid)
            if video:
                entry["video"] = video
        except Exception as exc:
            summary["warnings"].append(f"{fid}: {exc}")
    return summary
