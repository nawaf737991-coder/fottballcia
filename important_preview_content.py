"""Factual Footballcia previews; no publication or media.

collect returns JSON-compatible facts: fixture, injuries, recent/lineups/standings/
scorers keyed by canonical team ID strings, h2h, channel_registry and unavailable.
The parent owns eligibility, image/schema, persistence and replacement of markers.
Only render_preview's real preparation path may call the production text provider;
collect/build_analysis and the parent's dry plan remain deterministic.
"""
import copy
import html
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import sports_bot as sb
import previews as pv
import seo_poster as seo
import quality as Q
import gulf_page_blocks as gulf
from matches_page import NAMES
from match_policy import is_senior_fixture
from content_seo import prepare_content

RUH = ZoneInfo("Asia/Riyadh")
SITE = "https://www.fottballcia.com"
DONE = {"FT", "AET", "PEN"}
LIVE = {"1H", "2H", "HT", "ET", "BT", "P", "LIVE", "INT"}
# Shared with the preview worker: one held-candidate retry per generator version,
# never a timestamp/poll counter. Bump only when the generation contract changes.
ANALYSIS_GENERATOR_VERSION = "api-evidence-conditional-v1"


def _copy(template, **values):
    """Proofread prose BEFORE interpolation: never touch HTML, names or facts."""
    return Q.fix_ar(template).format(**values)


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _esc(value):
    return html.escape(str(value) if value is not None else "", quote=True)


def _id(value):
    return str(value) if type(value) in (int, str) and re.fullmatch(r"[1-9][0-9]*", str(value)) else None


def _number(value):
    return type(value) is int and value >= 0


def _when(f):
    raw = (f.get("fixture") or {}).get("date")
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return stamp if stamp.tzinfo is not None else None
    except (AttributeError, ValueError, TypeError):
        return None


def _now():
    return datetime.now(RUH)


def _teams(f):
    return [((f.get("teams") or {}).get(side) or {}) for side in ("home", "away")]


def _score(f):
    goals = f.get("goals") or {}
    return (goals.get("home"), goals.get("away")) if all(_number(goals.get(s)) for s in ("home", "away")) else None


def _history(rows, cutoff, ids, fid, *, official=False, require_score=True):
    out, seen = [], set()
    for row in rows:
        stamp, key = _when(row), _id((row.get("fixture") or {}).get("id"))
        pair = {_id(t.get("id")) for t in _teams(row)}
        league = row.get("league") or {}
        if (not key or key == fid or key in seen or not stamp or stamp >= cutoff
                or (row.get("fixture", {}).get("status") or {}).get("short") not in DONE
                or None in pair or len(pair) != 2 or not ids.issubset(pair)
                or not is_senior_fixture(row) or (require_score and not _score(row))
                or (official and (league.get("id") in (10, 667)
                    or re.search(r"friendly|friendlies|ودي", _text(league.get("name")), re.I)))):
            continue
        seen.add(key)
        out.append(row)
    return sorted(out, key=_when, reverse=True)[:5]


def _players(rows):
    result = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        player = row.get("player") or {}
        if _id(player.get("id")) and _text(player.get("name")):
            result.append({"id": _id(player["id"]), "name": _text(player["name"])})
    return result


def _xi(row):
    raw = row.get("startXI")
    players = _players(raw)
    return players if (isinstance(raw, list) and len(raw) == len(players) == 11
                       and len({p["id"] for p in players}) == 11
                       and len({p["name"].casefold() for p in players}) == 11) else []


def collect(f, *, football=None):
    """Bounded API-Football calls, with dependency injection for offline testing."""
    football = sb.football if football is None else football
    facts = {"fixture": copy.deepcopy(f), "injuries": [], "recent": {}, "lineups": {},
             "h2h": [], "standings": {}, "scorers": {}, "unavailable": [],
             "channel_registry": gulf.load_channels()}

    def ask(path, **params):
        try:
            rows = football(path, **params)
            if not isinstance(rows, list):
                raise ValueError("Expected API response list")
            return [row for row in rows if isinstance(row, dict)]
        except Exception:
            facts["unavailable"].append(path)  # Never retain exception text/secrets.
            return []

    fid = _id((f.get("fixture") or {}).get("id"))
    ids = {_id(t.get("id")) for t in _teams(f)}
    if not fid or None in ids or len(ids) != 2:
        raise ValueError("Fixture and two distinct team IDs are required")
    cutoff = min(_when(f) or _now(), _now())
    for row in ask("injuries", fixture=int(fid)):
        if (_id((row.get("team") or {}).get("id")) in ids
                and _id((row.get("fixture") or {}).get("id")) == fid):
            facts["injuries"].append(row)
    for tid in sorted(ids):
        recent = _history(ask("fixtures", team=int(tid), last=5), cutoff, {tid}, fid, official=True, require_score=False)
        facts["recent"][tid] = [r for r in recent if _score(r)]
        if recent:
            latest = recent[0]
            rows = ask("fixtures/lineups", fixture=latest["fixture"]["id"])
            rows = [r for r in rows if _id((r.get("team") or {}).get("id")) == tid]
            if len(rows) == 1 and _xi(rows[0]):
                facts["lineups"][tid] = {"row": rows[0], "source_fixture": latest}
    home, away = _teams(f)
    facts["h2h"] = _history(ask("fixtures/headtohead", h2h=f'{home["id"]}-{away["id"]}', last=5), cutoff, ids, fid)
    league = f.get("league") or {}
    lid, season = _id(league.get("id")), league.get("season")
    if lid and type(season) is int and season > 0:
        for response in ask("standings", league=int(lid), season=season):
            table = response.get("league") or {}
            if _id(table.get("id")) != lid or table.get("season") != season:
                continue
            for group in table.get("standings") or []:
                for row in group if isinstance(group, list) else []:
                    tid = _id((row.get("team") or {}).get("id"))
                    if tid in ids and _number(row.get("rank")) and row["rank"] > 0 and type(row.get("points")) is int:
                        facts["standings"].setdefault(tid, {"rank": row["rank"], "points": row["points"], "group": _text(row.get("group"))})
        for row in ask("players/topscorers", league=int(lid), season=season):
            player = row.get("player") or {}
            for stat in row.get("statistics") or []:
                tid = _id((stat.get("team") or {}).get("id"))
                competition = stat.get("league") or {}
                goals = (stat.get("goals") or {}).get("total")
                if (tid in ids and _id(competition.get("id")) == lid and competition.get("season") == season
                        and _id(player.get("id")) and _text(player.get("name")) and _number(goals)):
                    target = facts["scorers"].setdefault(tid, [])
                    if len(target) < 3 and not any(p["id"] == _id(player["id"]) for p in target):
                        target.append({"id": _id(player["id"]), "name": _text(player["name"]), "goals": goals})
    return facts


def _ar(name, cache):
    name = _text(name)
    return _text(NAMES.get("teams", {}).get(name) or cache.get(name) or NAMES.get("countries", {}).get(name) or name)


def _section(name, content):
    return f"<!-- important-preview:section={name} -->{content}<!-- important-preview:end={name} -->"


def _probable(facts, names):
    blocks = ["<h2>التشكيل المتوقع</h2><p>" + _esc(_copy("لم يُعلن التشكيل الرسمي هنا بعد. الأسماء التالية محتملة وليست تشكيلة رسمية، ولا تؤكد جاهزية اللاعبين.")) + "</p>"]
    for team, name in zip(_teams(facts["fixture"]), names):
        tid = _id(team.get("id"))
        base = facts["lineups"].get(tid)
        blocks.append(f"<h3>{_esc(name)}</h3>")
        if not base or not _xi(base["row"]):
            blocks.append("<p>لم تتوفر تشكيلة مكتملة من آخر مباراة رسمية منتهية؛ لا يمكن تحديد أحد عشر لاعبًا محتملًا.</p>")
            continue
        missing = [(r.get("player") or {}) for r in facts["injuries"]
                   if _id((r.get("team") or {}).get("id")) == tid and (r.get("player") or {}).get("type") == "Missing Fixture"]
        absent_ids = {_id(p.get("id")) for p in missing if _id(p.get("id"))}
        absent_names = {_text(p.get("name")).casefold() for p in missing if _text(p.get("name"))}
        xi, seen_ids, seen_names, filled = [], set(), set(), False
        for p in _xi(base["row"]) + _players(base["row"].get("substitutes")):
            if p["id"] in absent_ids or p["name"].casefold() in absent_names or p["id"] in seen_ids or p["name"].casefold() in seen_names:
                continue
            filled |= p["id"] not in {x["id"] for x in _xi(base["row"])}
            xi.append(p["name"])
            seen_ids.add(p["id"])
            seen_names.add(p["name"].casefold())
            if len(xi) == 11:
                break
        source = base["source_fixture"]
        blocks.append(f'<p>الأساس: آخر مباراة رسمية منتهية بتاريخ {_when(source).astimezone(RUH).strftime("%Y-%m-%d")}، وليست إعلانًا لهذه المباراة.</p>')
        if len(xi) == 11:
            blocks.append("<p>" + _esc(_copy("أسماء محتملة: {players}.", players='، '.join(xi))) + "</p>")
            if filled:
                blocks.append("<p>أُكملت القائمة احتماليًا من بدلاء المباراة السابقة بعد استبعاد المسجلين «Missing Fixture»؛ الاختيار لا يمثل قرار المدرب.</p>")
        else:
            blocks.append("<p>لا تتوفر أسماء كافية لإكمال تشكيلة محتملة بعد استبعاد الغيابات المسجلة.</p>")
    return "".join(blocks)


def official_lineups_html(f, rows):
    """Content only; official requires BOTH exact team IDs and 11 unique starters."""
    selected = {}
    ids = [_id(t.get("id")) for t in _teams(f)]
    if None in ids or len(set(ids)) != 2:
        return ""
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        tid = _id((row.get("team") or {}).get("id"))
        if tid in ids:
            if tid in selected or not _xi(row):
                return ""
            selected[tid] = row
    if set(selected) != set(ids):
        return ""
    cache = pv.names()
    blocks = ["<h2>التشكيل الرسمي</h2>"]
    for team in _teams(f):
        row = selected[_id(team.get("id"))]
        formation = _text(row.get("formation"))
        blocks.append(f'<h3>{_esc(_ar(team.get("name"), cache))}</h3>' + (f"<p>طريقة اللعب المعلنة: {_esc(formation)}</p>" if formation else ""))
        blocks.append(f"<p>{_esc('، '.join(p['name'] for p in _xi(row)))}</p>")
    return "".join(blocks)


def live_html(f, events, now):
    """Content only; never zip event teams, invent player names or pre-start score."""
    status = (f.get("fixture", {}).get("status") or {}).get("short")
    if status not in LIVE | DONE:
        state = {"PST": "المباراة مؤجلة.", "CANC": "المباراة ملغاة.", "ABD": "المباراة متوقفة.", "SUSP": "المباراة معلقة."}.get(status, "لم تبدأ المباراة بعد؛ تظهر الأحداث بعد انطلاقها وتوفر بياناتها.")
        return f"<h2>أحداث المباراة</h2><p>{state}</p>"
    cache = pv.names()
    teams = {_id(t.get("id")): _ar(t.get("name"), cache) for t in _teams(f)}
    home, away = [_ar(t.get("name"), cache) for t in _teams(f)]
    score = _score(f)
    blocks = ["<h2>أحداث المباراة</h2>", f'<p>{"انتهت المباراة" if status in DONE else "المباراة جارية"}.</p>']
    if score:
        blocks.append(f"<p>النتيجة المسجلة: {_esc(home)} {score[0]} - {score[1]} {_esc(away)}.</p>")
    items = []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        tid = _id((event.get("team") or {}).get("id"))
        minute, extra = (event.get("time") or {}).get("elapsed"), (event.get("time") or {}).get("extra")
        if tid is None or tid not in teams or not _number(minute) or (extra is not None and not _number(extra)):
            continue
        kind, detail = _text(event.get("type")).casefold(), _text(event.get("detail")).casefold()
        player = _text((event.get("player") or {}).get("name"))
        if kind == "goal":
            label = "ركلة جزاء مهدرة" if "missed" in detail else "هدف عكسي" if "own goal" in detail else "هدف من ركلة جزاء" if detail == "penalty" else "هدف" if detail in ("normal goal", "") else ""
        elif kind == "card":
            label = {"yellow card": "بطاقة صفراء", "red card": "بطاقة حمراء", "second yellow card": "بطاقة حمراء بالإنذار الثاني"}.get(detail, "")
        elif kind in ("subst", "substitution"):
            incoming = _text((event.get("assist") or {}).get("name"))
            label = _copy("تبديل") + (_copy(": خروج {name}", name=player) if player else "") + (_copy("، دخول {name}", name=incoming) if incoming else "")
            player = ""
        else:
            label = ""
        if label:
            clock = str(minute) + (f"+{extra}" if extra else "")
            items.append(((minute, extra or 0), f"<li>{clock}′ — {_esc(teams[tid])}: {_esc(label)}" + (f" — {_esc(player)}" if player else "") + "</li>"))
    blocks.append("<ul>" + "".join(item for _, item in sorted(items, key=lambda x: x[0])) + "</ul>" if items else "<p>لم تتوفر أحداث تفصيلية موثقة في البيانات حتى الآن.</p>")
    blocks.append(f'<p>تحديث البيانات: {_esc(now.astimezone(RUH).strftime("%Y-%m-%d %H:%M"))} بتوقيت السعودية.</p>')
    return "".join(blocks)


class PreviewPolicyBlocked(ValueError):
    """A held local candidate, never authority to insert it or generate media."""

    def __init__(self, candidate):
        self.candidate = candidate
        self.reasons = candidate["blocked_reasons"]
        super().__init__("Important preview held: " + "; ".join(self.reasons))


def build_analysis(facts):
    """Derive only what actual completed results prove, not a tactical narrative.

    Results/lineups alone cannot establish pressing, chance quality, strengths,
    weaknesses or a reasoned forecast. This deliberately short context is not a
    substitute for 600 original editorial words; no provider is called here.
    """
    f = facts["fixture"]
    cache = pv.names()
    paragraphs, basis, sample_sizes = [], [], []
    cutoff = min(_when(f) or _now(), _now())
    fid = _id((f.get("fixture") or {}).get("id"))
    for team in _teams(f):
        tid = _id(team.get("id"))
        if tid is None:
            continue
        rows = _history(facts.get("recent", {}).get(tid, []), cutoff, {tid}, fid, official=True)
        sample_sizes.append(len(rows))
        if not rows:
            continue
        scores = [(_score(row) if _id(_teams(row)[0].get("id")) == tid else _score(row)[::-1]) for row in rows]
        scored, conceded = sum(a for a, _ in scores), sum(b for _, b in scores)
        name = _ar(team.get("name"), cache)
        paragraphs.append(_copy(
            "تثبت العينة المتاحة أن {name} سجل {scored} هدفًا واستقبل {conceded} في {n} مباريات رسمية منتهية. "
            "هذه حصيلة نتائج محدودة؛ لا تثبت وحدها جودة الفرص أو طريقة الضغط ولا تكفي لتوقع نتيجة المواجهة المقبلة.",
            name=name, scored=scored, conceded=conceded, n=len(scores)))
        basis.extend({"team_id": tid, "fixture_id": _id(row["fixture"]["id"]),
                      "url": "https://v3.football.api-sports.io/fixtures?id=" + _id(row["fixture"]["id"])}
                     for row in rows)
    count = len(" ".join(paragraphs).split())
    reasons = ["insufficient-original-analysis: fewer than 600 original Arabic prose words"]
    if not basis:
        reasons.append("missing-verified-analysis-basis")
    if len(sample_sizes) != 2 or any(size < 3 for size in sample_sizes):
        reasons.append("missing-analysis-evidence: need three completed official results per team")
    return {"paragraphs": paragraphs, "basis": basis, "original_prose_words": count,
            "blocked": True, "blocked_reasons": reasons}


def _analysis_evidence(facts, names, league_ar, now):
    """Only verified completed official matches can open the paid writer gate.

    The model never receives unverified lineup/tactical observations. These exact
    statements, not a bag of permitted digits, are the numeric claim authority.
    """
    f = facts["fixture"]
    fid, stamp = _id((f.get("fixture") or {}).get("id")), _when(f)
    if (not fid or not stamp or stamp <= now or not is_senior_fixture(f)
            or (f.get("fixture", {}).get("status") or {}).get("short") not in {"NS", "TBD"}):
        return []
    ids = [_id(team.get("id")) for team in _teams(f)]
    if None in ids or len(set(ids)) != 2 or any(not name for name in names):
        return []
    cutoff = min(stamp, now)
    samples = [_history(facts.get("recent", {}).get(tid, []), cutoff, {tid}, fid, official=True)
               for tid in ids]
    if any(len(rows) < 3 for rows in samples):
        return []
    basis = []

    def add(statement, url):
        basis.append({"id": "F" + str(len(basis) + 1), "statement": statement, "url": url})

    add(f"المواجهة المقررة بين {names[0]} و{names[1]} في {league_ar} بتاريخ "
        + stamp.astimezone(RUH).strftime("%Y-%m-%d الساعة %H:%M") + " بتوقيت السعودية؛ لم تبدأ بعد.",
        "https://v3.football.api-sports.io/fixtures?id=" + fid)
    for tid, name, rows in zip(ids, names, samples):
        scores = [(_score(row) if _id(_teams(row)[0].get("id")) == tid else _score(row)[::-1]) for row in rows]
        add(f"عينة {name}: {len(rows)} مباريات رسمية منتهية؛ الانتصارات: {sum(a > b for a, b in scores)}؛ "
            f"التعادلات: {sum(a == b for a, b in scores)}؛ الخسائر: {sum(a < b for a, b in scores)}؛ "
            f"الأهداف المسجلة: {sum(a for a, _ in scores)}؛ الأهداف المستقبلة: {sum(b for _, b in scores)}. "
            "العينة المحدودة لا تثبت مستوى الفرص أو التحركات أو الضغط.",
            "https://v3.football.api-sports.io/fixtures?team=" + tid + "&last=5")
        for row, (scored, conceded) in zip(rows, scores):
            row_id = _id(row["fixture"]["id"])
            add(f"{name}: سجل {scored} هدفًا واستقبل {conceded} في المباراة الرسمية المنتهية بتاريخ "
                + _when(row).astimezone(RUH).strftime("%Y-%m-%d") + ".",
                "https://v3.football.api-sports.io/fixtures?id=" + row_id)
    return basis


def render_preview(facts, reasons, now, *, dry=False):
    """Prepare original analysis when evidence suffices; otherwise hold safely.

    Writer/review failures never cause deterministic padding, media generation or
    insertion. The parent must still enforce licensing, draft-only and policy.
    """
    import important_preview_analysis as writer
    import editorial_policy as editorial

    f, cache = facts["fixture"], pv.names()
    names = [_ar(t.get("name"), cache) for t in _teams(f)]
    home, away = names
    candidates = [_copy(template, home=home, away=away) for template in ("{home} و{away}: قراءة قبل المواجهة", "{home} ضد {away}: قبل المواجهة", "{home} ضد {away}")]
    title = next((t for t in candidates if len(t) <= 60), None)
    if not title:
        raise ValueError("Both complete team names cannot fit a factual 60-character title")
    league = f.get("league") or {}
    league_ar = seo.LEAGUES.get(league.get("id")) or _text(league.get("name"))
    analysis = build_analysis(facts)
    basis = _analysis_evidence(facts, names, league_ar, now)
    if basis:
        if dry or writer.dry_mode():
            analysis["blocked_reasons"] = ["dry-run-analysis-generation-disabled"]
        else:
            try:
                analysis = writer.generate_analysis(basis, names=names, league_ar=league_ar)
            except writer.AnalysisBlocked as blocked:
                analysis["blocked_reasons"] = [str(blocked)]
    kickoff = _when(f)
    timing = kickoff.astimezone(RUH).strftime("%Y-%m-%d الساعة %H:%M") + " بتوقيت السعودية (التاريخ الميلادي)" if kickoff else "لم يتوفر موعد مؤكد في البيانات"
    description = _copy("سياق موثق قبل مباراة {home} ضد {away} في {league} عبر Footballcia: النتائج والغيابات والتشكيل المحتمل وحدود البيانات المتاحة للتحليل.", home=home, away=away, league=league_ar)
    while len(description) > 150:
        description = description.rsplit(" ", 1)[0]
    intro = _copy("يجمع Footballcia الوقائع المتاحة قبل مواجهة {home} ضد {away} في {league}. "
                  + ("نفصل الوقائع الموثقة عن القراءة التحليلية المشروطة، دون ادعاء مشاهدة تفاصيل تكتيكية أو ضمان نتيجة." if not analysis["blocked"] else "هذا سياق تحضيري، لا تحليل مكتمل ولا توقع نتيجة."),
                  home=home, away=away, league=league_ar)
    blocks = [f'<div dir="rtl" class="important-preview"><p>{_esc(intro)}</p>', f"<h2>موعد المباراة والملعب</h2><p>{_esc(timing)}.</p>"]
    venue = f.get("fixture", {}).get("venue") or {}
    blocks.append(f"<p>الملعب: {_esc(venue['name'])}" + (f" — {_esc(venue['city'])}" if _text(venue.get("city")) else "") + ".</p>" if _text(venue.get("name")) else "<p>لم يتوفر اسم الملعب في البيانات المتاحة.</p>")
    reasons = [reasons] if isinstance(reasons, str) else reasons or []
    if reasons:
        blocks.append("<h2>أهمية المباراة</h2><ul>" + "".join(f"<li>{_esc(r)}</li>" for r in reasons if _text(r)) + "</ul>")
    if analysis.get("html"):
        blocks.append(analysis["html"])
    elif analysis["paragraphs"]:
        blocks.append("<h2>ما الذي تثبته النتائج وما الذي لا تثبته؟</h2>")
        blocks.extend(f"<p>{_esc(paragraph)}</p>" for paragraph in analysis["paragraphs"])
        blocks.append('<aside class="article-sources"><h3>مصادر عينة النتائج</h3><p>'
                      + seo.source_links([{**row, "name": "API-Football: " + row["fixture_id"]}
                                          for row in analysis["basis"]]) + '</p></aside>')
    channels = gulf.channels_for_fixture(f["fixture"]["id"], registry=facts.get("channel_registry", {}), now=now)
    blocks.append("<h2>القنوات الناقلة</h2><p>" + (_esc("، ".join(channels)) if channels else gulf.NO_CHANNEL) + ". لا تُعد حقوق البطولة العامة تأكيدًا لقناة هذه المباراة.</p>")
    blocks.append("<h2>الغيابات المسجلة</h2>")
    for team, name in zip(_teams(f), names):
        rows = [r for r in facts["injuries"] if _id((r.get("team") or {}).get("id")) == _id(team.get("id")) and _text((r.get("player") or {}).get("name"))]
        blocks.append(f"<h3>{_esc(name)}</h3>")
        blocks.append("<ul>" + "".join(f"<li>{_esc(r['player']['name'])}: {_esc({'Missing Fixture': 'مسجل كغائب عن المباراة', 'Questionable': 'المشاركة غير مؤكدة'}.get(r['player'].get('type'), 'حالة مسجلة'))}" + (f" — {_esc(r['player']['reason'])}" if _text(r['player'].get("reason")) else "") + "</li>" for r in rows) + "</ul>" if rows else "<p>لم تتوفر بيانات غيابات مؤكدة؛ هذا لا يعني عدم وجود إصابات أو إيقافات.</p>")
    blocks.append(_section("lineups", _probable(facts, names)))
    blocks.append("<h2>آخر المواجهات المباشرة المنتهية</h2>")
    if facts["h2h"]:
        blocks.append("<ul>" + "".join(f'<li>{_when(r).astimezone(RUH).strftime("%Y-%m-%d")}: {_esc(_ar(_teams(r)[0].get("name"), cache))} {_score(r)[0]} - {_score(r)[1]} {_esc(_ar(_teams(r)[1].get("name"), cache))}</li>' for r in facts["h2h"]) + "</ul>")
    else:
        blocks.append("<p>لم تتوفر نتائج مواجهات مباشرة منتهية موثقة.</p>")
    blocks.append("<h2>الترتيب الحالي</h2>")
    for team, name in zip(_teams(f), names):
        row = facts["standings"].get(_id(team.get("id")))
        blocks.append(f"<p>{_esc(name)} — المركز: {row['rank']}؛ النقاط: {row['points']}" + (f" ({_esc(row['group'])})" if row.get("group") else "") + ".</p>" if row else f"<p>{_esc(name)}: لم يتوفر ترتيب موثق لهذه البطولة والموسم.</p>")
    blocks.append("<h2>لاعبون بارزون وفق سجل التهديف</h2>")
    for team, name in zip(_teams(f), names):
        players = facts["scorers"].get(_id(team.get("id")), [])
        blocks.append(f"<p>{_esc(name)}: " + _esc("، ".join(f"{p['name']} (الأهداف: {p['goals']})" for p in players)) + " في البطولة والموسم الحاليين.</p>" if players else f"<p>{_esc(name)}: لم تتوفر بيانات هدافين مطابقة للبطولة والموسم؛ أسماء آخر تشكيلة مكتملة مذكورة أعلاه عند توفرها.</p>")
    blocks.append("<h2>مؤشرات النتائج الأخيرة</h2>")
    for team, name in zip(_teams(f), names):
        tid, recent = _id(team.get("id")), facts["recent"].get(_id(team.get("id")), [])
        if not recent:
            blocks.append(f"<p>{_esc(name)}: لا تتوفر نتائج حديثة مكتملة تكفي لتقييم الأداء.</p>")
            continue
        scores = [(_score(r) if _id(_teams(r)[0].get("id")) == tid else _score(r)[::-1]) for r in recent]
        wins, draws, losses = (sum(a > b for a, b in scores), sum(a == b for a, b in scores), sum(a < b for a, b in scores))
        summary = _copy("{name} — حصيلة آخر المباريات الرسمية المنتهية المتاحة (عددها: {n}): انتصارات: {wins}؛ تعادلات: {draws}؛ خسائر: {losses}؛ الأهداف المسجلة: {scored}؛ الأهداف المستقبلة: {conceded}. هذه حصيلة فعلية وليست توقعًا لنتيجة اللقاء.", name=name, n=len(scores), wins=wins, draws=draws, losses=losses, scored=sum(a for a, _ in scores), conceded=sum(b for _, b in scores))
        blocks.append(f"<p>{_esc(summary)}</p>")
    blocks.append(_section("events", live_html(f, [], now)))
    blocks.append(_section("reportlink", "<p>سيُضاف رابط تقرير المباراة هنا بعد نشره.</p>"))
    blocks.append(f'<p><a href="{SITE}/p/matches-today.html">جدول المباريات</a></p></div>')
    title, body, description = prepare_content(title, "".join(blocks), description=description)
    candidate = {"title": title, "description": description, "body": body, "home_ar": home,
                 "away_ar": away, "league_ar": league_ar, "blocked": analysis["blocked"],
                 "blocked_reasons": analysis["blocked_reasons"],
                 "original_prose_words": analysis["original_prose_words"], "analysis_basis": analysis["basis"]}
    if not candidate["blocked"]:
        try:
            labels = list(dict.fromkeys(["ما قبل المباريات", league_ar, home, away]))
            editorial.validate_article({"title": title, "content": body, "labels": labels}, description=description)
        except editorial.PolicyError:
            candidate.update(blocked=True, blocked_reasons=["generated-preview-final-editorial-policy-rejected"])
    if candidate["blocked"]:
        raise PreviewPolicyBlocked(candidate)
    return candidate
