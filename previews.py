#!/usr/bin/env python3
"""
مقالات ما قبل المباريات الكبيرة: الموعد + القنوات الناقلة + التشكيلة المتوقعة + الغيابات + التوقع.
python previews.py         -> ينشر مقالات للمباريات الكبيرة القادمة (خلال 6-40 ساعة)
                              ويحدّث المقالات المنشورة بالتشكيلة الرسمية عند إعلانها (قبل المباراة بساعة تقريبًا)
متغيرات: MAX_PREVIEWS (الافتراضي 2 لكل تشغيل)، DAILY_PREVIEWS (الافتراضي 6 في اليوم)، DRY_RUN=1
"""
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import sports_bot as sb
import seo_poster as sp

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(ROOT, "data", "previews_state.json")
DRY = os.environ.get("DRY_RUN", "0") == "1"
esc = html.escape

# وزن البطولة في اختيار "المباراة الكبيرة"
WEIGHT = {307: 60, 2: 55, 39: 45, 140: 42, 17: 40, 135: 35, 78: 33, 61: 30, 3: 25, 848: 15, 1: 50,
          6: 48, 12: 38, 20: 35, 533: 40, 1043: 35, 233: 32, 29: 30, 36: 30, 19: 28, 1163: 24}
LEAGUE_AR = {k: v for k, v in sp.LEAGUES.items()}
TV = {
    307: ["ثمانية"],
    39: ["beIN SPORTS"], 140: ["beIN SPORTS"], 61: ["beIN SPORTS"],
    2: ["beIN SPORTS"], 3: ["beIN SPORTS"], 848: ["beIN SPORTS"],
    135: ["STARZPLAY", "أبوظبي الرياضية", "stc tv (السعودية)"],
    78: ["MBC أكشن", "شاهد"],
    17: ["beIN SPORTS", "الكأس"],
}
BIG = {
    "Al-Hilal Saudi FC", "Al-Nassr", "Al-Ittihad FC", "Al-Ahli Jeddah", "Al-Qadisiyah FC", "Al Shabab",
    "Real Madrid", "Barcelona", "Atletico Madrid", "Manchester City", "Arsenal", "Liverpool", "Chelsea",
    "Manchester United", "Tottenham", "Bayern München", "Borussia Dortmund", "Bayer Leverkusen",
    "Paris Saint Germain", "Marseille", "Inter", "AC Milan", "Juventus", "Napoli", "AS Roma",
}
ZONES = [("السعودية", "Asia/Riyadh"), ("الإمارات", "Asia/Dubai"), ("مصر", "Africa/Cairo"), ("المغرب", "Africa/Casablanca")]
DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
HMONTHS = ["محرم", "صفر", "ربيع الأول", "ربيع الآخر", "جمادى الأولى", "جمادى الآخرة", "رجب", "شعبان",
           "رمضان", "شوال", "ذو القعدة", "ذو الحجة"]


def load():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"posts": []}


def save(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    st["posts"] = st["posts"][-600:]
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def ar_date(d):
    s = f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"
    try:
        from hijridate import Gregorian
        h = Gregorian(d.year, d.month, d.day).to_hijri()
        s += f" ({h.day} {HMONTHS[h.month - 1]} {h.year} هـ)"
    except Exception:
        pass
    return s


def round_ar(r):
    if not r:
        return ""
    m = re.search(r"(\d+)\s*$", r)
    n = m.group(1) if m else ""
    for en, ar in (("Regular Season", "الجولة"), ("League Stage", "مرحلة الدوري - الجولة"), ("Group", "دور المجموعات - الجولة"),
                   ("Round of 16", "دور الـ16"), ("Quarter-finals", "ربع النهائي"), ("Semi-finals", "نصف النهائي"), ("Final", "النهائي")):
        if r.startswith(en):
            return (ar + " " + n).strip() if ar.endswith("الجولة") else ar
    return r


def hm(d):
    return d.strftime("%H:%M")


# ---------- البيانات ----------
def tables():
    out = {}
    try:
        with open(os.path.join(ROOT, "data", "tables.json"), encoding="utf-8") as f:
            for lg in json.load(f).get("leagues", []):
                out[lg["id"]] = {r["t"]: r for r in lg.get("table", [])}
    except Exception as e:
        print("تعذر قراءة جدول الترتيب:", e)
    return out


def names():
    try:
        with open(os.path.join(ROOT, "data", "names_cache.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def importance(f, tbl):
    lid = f["league"]["id"]
    s = WEIGHT.get(lid, 0)
    h, a = f["teams"]["home"]["name"], f["teams"]["away"]["name"]
    rows = tbl.get(lid, {})
    rh, ra = (rows.get(h) or {}).get("r"), (rows.get(a) or {}).get("r")
    if rh and ra:
        if rh <= 6 and ra <= 6:
            s += 35
        elif min(rh, ra) <= 3:
            s += 10
    s += 20 * ((h in BIG) + (a in BIG)) + (15 if (h in BIG and a in BIG) else 0)
    return s


def candidates(st):
    now = datetime.now(sb.TZ)
    done = {p["fid"] for p in st["posts"]}
    tbl = tables()
    fx = []
    for d in (now, now + timedelta(days=1), now + timedelta(days=2)):
        try:
            fx += sb.football("fixtures", date=d.strftime("%Y-%m-%d"), timezone="Asia/Riyadh")
        except Exception as e:
            print("تعذر جلب المباريات:", sp.why(e))
    out = []
    for f in fx:
        if f["league"]["id"] not in WEIGHT or f["fixture"]["status"]["short"] not in ("NS", "TBD"):
            continue
        if f["fixture"]["id"] in done:
            continue
        import quality as Q
        if Q.is_women(f["teams"]["home"]["name"], f["teams"]["away"]["name"], f["league"].get("name")):
            continue
        ko = datetime.fromisoformat(f["fixture"]["date"])
        hours = (ko - now).total_seconds() / 3600
        if not (3 <= hours <= 40):
            continue
        sc = importance(f, tbl)
        if sc >= int(os.environ.get("MIN_SCORE", "75")):  # الدوري السعودي كامل + أبطال أوروبا + مباريات الكبار
            out.append((sc, f))
    out.sort(key=lambda x: -x[0])
    print("مباريات كبيرة مرشحة:", [(s, f["teams"]["home"]["name"], f["teams"]["away"]["name"]) for s, f in out][:10])
    return [f for _, f in out], tbl


def last_lineup(team_id):
    """تشكيلة الفريق في آخر مباراة رسمية (أساس التشكيلة المتوقعة)"""
    try:
        last = sb.football("fixtures", team=team_id, last=1)
        if not last:
            return None
        lf = last[0]
        res = sb.football("fixtures/lineups", fixture=lf["fixture"]["id"])
        for t in res:
            if (t.get("team") or {}).get("id") == team_id:
                return {
                    "formation": t.get("formation"),
                    "coach": (t.get("coach") or {}).get("name"),
                    "xi": [(x.get("player") or {}).get("name") for x in t.get("startXI") or []],
                    "subs": [(x.get("player") or {}).get("name") for x in (t.get("substitutes") or [])[:7]],
                    "from": f'{lf["teams"]["home"]["name"]} {lf["goals"]["home"]}-{lf["goals"]["away"]} {lf["teams"]["away"]["name"]}',
                }
    except Exception as e:
        print("تعذر جلب آخر تشكيلة:", sp.why(e))
    return None


def injuries(fid):
    try:
        return [{"team": (i.get("team") or {}).get("name"), "player": (i.get("player") or {}).get("name"),
                 "type": (i.get("player") or {}).get("type"), "reason": (i.get("player") or {}).get("reason")}
                for i in sb.football("injuries", fixture=fid)]
    except Exception as e:
        print("تعذر جلب الغيابات:", sp.why(e))
        return []


def prediction(fid):
    try:
        r = sb.football("predictions", fixture=fid)
        return r[0] if r else {}
    except Exception as e:
        print("تعذر جلب التوقع:", sp.why(e))
        return {}


def expected_xi(lu, out_names):
    """نستبعد المصابين/الموقوفين من آخر تشكيلة ونكمل من البدلاء"""
    if not lu or len([p for p in lu["xi"] if p]) < 11:
        return None
    xi = [p for p in lu["xi"] if p and p not in out_names]
    subs = [p for p in lu["subs"] if p and p not in out_names and p not in xi]
    while len(xi) < 11 and subs:
        xi.append(subs.pop(0))
    return xi


# ---------- المقال ----------
def collect(f, tbl):
    fid = f["fixture"]["id"]
    lid = f["league"]["id"]
    h, a = f["teams"]["home"], f["teams"]["away"]
    pred = prediction(fid)
    inj = injuries(fid)
    out_h = {i["player"] for i in inj if i["team"] == h["name"] and i["type"] == "Missing Fixture"}
    out_a = {i["player"] for i in inj if i["team"] == a["name"] and i["type"] == "Missing Fixture"}
    lh, la = last_lineup(h["id"]), last_lineup(a["id"])
    p = pred.get("predictions") or {}
    tp = pred.get("teams") or {}
    h2h = []
    for x in (pred.get("h2h") or [])[:5]:
        try:
            h2h.append({"date": x["fixture"]["date"][:10], "league": x["league"]["name"],
                        "home": x["teams"]["home"]["name"], "away": x["teams"]["away"]["name"],
                        "score": f'{x["goals"]["home"]}-{x["goals"]["away"]}'})
        except Exception:
            pass
    rows = tbl.get(lid, {})
    return {
        "fid": fid, "league_id": lid, "league": LEAGUE_AR.get(lid, f["league"]["name"]),
        "round": round_ar(f["league"].get("round")), "kickoff": f["fixture"]["date"],
        "venue": (f["fixture"].get("venue") or {}).get("name"), "city": (f["fixture"].get("venue") or {}).get("city"),
        "referee": f["fixture"].get("referee"),
        "home": h["name"], "away": a["name"], "home_logo": h.get("logo"), "away_logo": a.get("logo"),
        "home_table": rows.get(h["name"]), "away_table": rows.get(a["name"]),
        "home_form": ((tp.get("home") or {}).get("league") or {}).get("form", "")[-5:] or (rows.get(h["name"]) or {}).get("f"),
        "away_form": ((tp.get("away") or {}).get("league") or {}).get("form", "")[-5:] or (rows.get(a["name"]) or {}).get("f"),
        "home_last5": (tp.get("home") or {}).get("last_5"), "away_last5": (tp.get("away") or {}).get("last_5"),
        "percent": p.get("percent"),
        "comparison": {k: v for k, v in (pred.get("comparison") or {}).items() if k in ("form", "att", "def", "h2h", "total")},
        "h2h": h2h, "injuries": inj,
        "home_lineup": lh, "away_lineup": la,
        "home_xi": expected_xi(lh, out_h), "away_xi": expected_xi(la, out_a),
    }


def write(facts):
    nm = names()
    hint = {k: nm[k] for k in (facts["home"], facts["away"]) if k in nm}
    players = []
    for k in ("home_xi", "away_xi"):
        players += facts.get(k) or []
    players += [i["player"] for i in facts["injuries"] if i.get("player")]
    for k in ("home_lineup", "away_lineup"):
        if (facts.get(k) or {}).get("coach"):
            players.append(facts[k]["coach"])
    players += [x for x in (facts.get("venue"), facts.get("city"), facts.get("referee")) if x]
    small = {k: v for k, v in facts.items() if k not in ("home_lineup", "away_lineup")}
    raw = sb.claude(
        "أنت محرر رياضي عربي محترف. اكتب مقالًا تمهيديًا قبل مباراة كبيرة بالعربي الفصيح المبسط اعتمادًا فقط على "
        "البيانات التالية. اكتب كل أسماء اللاعبين والمدربين بالعربي داخل الفقرات (لا تكتب أي اسم بحروف إنجليزية)، "
        "وممنوع تمامًا ذكر المراهنات أو الرهان أو الاحتمالات المالية. ممنوع اختراع أي رقم أو نتيجة أو اسم أو خبر غير موجود فيها. التشكيلة المتوقعة مبنية على آخر "
        "مباراة مع استبعاد الغائبين، فاذكر ذلك بصيغة التوقع لا الجزم. التوقع النهائي رأي تحريري مبني على الأرقام.\n"
        f"أسماء عربية معتمدة للفرق: {json.dumps(hint, ensure_ascii=False)}\n"
        "أعد JSON فقط بهذا الشكل:\n"
        '{"home_ar": "اسم المضيف بالعربي", "away_ar": "اسم الضيف بالعربي",'
        ' "description": "وصف للبحث بحدود 150 حرفًا يذكر الموعد والقنوات والتشكيلة",'
        ' "intro": "مقدمة من 3 جمل: الفريقان والبطولة والجولة والملعب وأهمية المباراة",'
        ' "form": ["فقرة من 4 جمل عن حالة المضيف (الترتيب والنقاط وآخر النتائج)", "فقرة مماثلة عن الضيف"],'
        ' "h2h": "فقرة عن تاريخ المواجهات الأخيرة إن وجدت، أو فارغ",'
        ' "absences": "فقرة عن الغيابات وأثرها، أو فارغ إن لم توجد",'
        ' "keys": "فقرة عن مفاتيح المباراة والأسلوب المتوقع لكل مدرب بناءً على الأرقام",'
        ' "prediction": "فقرة من 3 جمل تشرح التوقع مع نسب الفوز إن وجدت",'
        ' "predicted_score": "نتيجة متوقعة مثل 2-1 (المضيف-الضيف)",'
        ' "players_ar": {"الاسم الإنجليزي كما هو": "الاسم العربي المعروف"},'
        ' "star_en": "عنوان صفحة ويكيبيديا الإنجليزية لأشهر لاعب في المباراة من التشكيلات، أو فارغ"}\n'
        "ترجم في players_ar كل هذه الأسماء: " + json.dumps(players, ensure_ascii=False) + "\n"
        "المجموع 380 كلمة على الأقل.\n\nالبيانات: " + json.dumps(small, ensure_ascii=False),
        max_tokens=5000,
    )
    data = sp.parse_json(raw)
    pa = {k: v for k, v in (data.get("players_ar") or {}).items() if isinstance(k, str) and isinstance(v, str) and k and v}
    data["players_ar"] = pa
    keys = sorted(pa, key=len, reverse=True)

    def fix(t):
        if not isinstance(t, str):
            return t
        for k in keys:
            t = t.replace(k, pa[k])
        return re.sub(r"\s*(نصيحة|رهان|المراهنات?)[^.،]*", "", t) if re.search("رهان|مراهن", t) else t
    for k, v in list(data.items()):
        if k == "players_ar":
            continue
        data[k] = [fix(x) for x in v] if isinstance(v, list) else fix(v)
    return data


def lineup_block(facts, data, official=None):
    pa = data.get("players_ar") or {}
    tr = lambda n: pa.get(n) or n
    H, A = data["home_ar"], data["away_ar"]
    parts = ['<div data-lu="1">']
    if official:
        parts.append("<h2>التشكيلة الرسمية</h2>")
        parts.append(f'<p>أعلن الفريقان التشكيلة الأساسية قبل انطلاق المباراة (تحديث {datetime.now(sb.TZ).strftime("%H:%M")} بتوقيت السعودية):</p>')
        teams = official
    else:
        parts.append("<h2>التشكيلة المتوقعة</h2>")
        parts.append("<p>التشكيلة المتوقعة مبنية على آخر مباراة لكل فريق بعد استبعاد الغائبين، "
                     "وسنحدّثها هنا بالتشكيلة الرسمية فور إعلانها قبل المباراة بساعة تقريبًا.</p>")
        teams = []
        for side, name in (("home", H), ("away", A)):
            lu = facts.get(f"{side}_lineup") or {}
            teams.append({"name": name, "formation": lu.get("formation"), "coach": lu.get("coach"),
                          "xi": facts.get(f"{side}_xi")})
    for t in teams:
        if not t.get("xi"):
            parts.append(f"<p><strong>{esc(t['name'])}</strong>: لم تتوفر بيانات كافية بعد.</p>")
            continue
        head = t["name"] + (f" ({t['formation']})" if t.get("formation") else "")
        if t.get("coach"):
            head += f" - المدرب: {tr(t['coach'])}"
        parts.append(f"<p><strong>{esc(head)}</strong>: {esc('، '.join(tr(n) for n in t['xi'] if n))}</p>")
    parts.append('<div data-lu-end="1"></div></div>')
    return "\n".join(parts)


def body_html(facts, data):
    pa = data.get("players_ar") or {}
    tr = lambda n: pa.get(n) or n
    H, A = data["home_ar"], data["away_ar"]
    ko = datetime.fromisoformat(facts["kickoff"])
    ch = TV.get(facts["league_id"])
    p = [f"<p>{esc(data['intro'])}</p>", "<h2>موعد المباراة والقنوات الناقلة</h2>"]
    rows = [("المباراة", f"{H} × {A}"), ("البطولة", facts["league"] + (f" - {facts['round']}" if facts.get("round") else "")),
            ("التاريخ", ar_date(ko.astimezone(ZoneInfo("Asia/Riyadh"))))]
    rows.append(("التوقيت", " | ".join(f"{hm(ko.astimezone(ZoneInfo(z)))} {n}" for n, z in ZONES)))
    if facts.get("venue"):
        rows.append(("الملعب", tr(facts["venue"]) + (f"، {tr(facts['city'])}" if facts.get("city") else "")))
    if facts.get("referee"):
        rows.append(("الحكم", tr(facts["referee"])))
    if ch:
        rows.append(("القنوات الناقلة", "، ".join(ch) + " (حقوق البث في الشرق الأوسط وشمال أفريقيا)"))
    p.append('<table style="width:100%;border-collapse:collapse">' + "".join(
        f'<tr><th style="padding:7px;border-bottom:1px solid #e5e5e5;text-align:right;white-space:nowrap">{esc(k)}</th>'
        f'<td style="padding:7px;border-bottom:1px solid #e5e5e5">{esc(v)}</td></tr>' for k, v in rows) + "</table>")
    p.append("<h2>حالة الفريقين قبل المواجهة</h2>")
    p += [f"<p>{esc(x)}</p>" for x in data.get("form") or []]
    if facts["h2h"] and data.get("h2h"):
        p.append("<h2>تاريخ المواجهات الأخيرة</h2>")
        p.append(f"<p>{esc(data['h2h'])}</p><ul>")
        nm = {facts["home"]: H, facts["away"]: A}
        for x in facts["h2h"]:
            p.append(f"<li>{esc(x['date'])}: {esc(nm.get(x['home'], x['home']))} {esc(x['score'])} {esc(nm.get(x['away'], x['away']))}</li>")
        p.append("</ul>")
    inj = [i for i in facts["injuries"] if i.get("player")]
    if inj:
        p.append("<h2>الغيابات</h2>")
        if data.get("absences"):
            p.append(f"<p>{esc(data['absences'])}</p>")
        nm = {facts["home"]: H, facts["away"]: A}
        p.append("<ul>" + "".join(
            f"<li>{esc(tr(i['player']))} ({esc(nm.get(i['team'], i['team'] or ''))})"
            + (" - مشكوك في مشاركته" if i.get("type") == "Questionable" else "") + "</li>" for i in inj[:14]) + "</ul>")
    p.append(lineup_block(facts, data))
    if data.get("keys"):
        p.append("<h2>مفاتيح المباراة</h2>")
        p.append(f"<p>{esc(data['keys'])}</p>")
    p.append("<h2>توقعنا للمباراة</h2>")
    pc = facts.get("percent") or {}
    if pc.get("home"):
        p.append(f"<p><strong>نسب الفوز حسب الأرقام:</strong> {esc(H)} {esc(pc['home'])} - التعادل {esc(pc.get('draw', ''))} - {esc(A)} {esc(pc.get('away', ''))}</p>")
    if data.get("prediction"):
        p.append(f"<p>{esc(data['prediction'])}</p>")
    if data.get("predicted_score"):
        p.append(f"<p><strong>النتيجة المتوقعة:</strong> {esc(H)} {esc(data['predicted_score'])} {esc(A)}</p>")
    p.append("<p><small>التوقعات رأي تحريري مبني على الأرقام وليست نتيجة مؤكدة. تابع المباراة مباشرة بالأحداث "
             "والنتيجة لحظة بلحظة على الصفحة الرئيسية لFootballcia.</small></p>")
    return "\n".join(p)


def video_data(facts, data, ko):
    pa = data.get("players_ar") or {}
    tr = lambda n: pa.get(n) or n
    kick = datetime.fromisoformat(facts["kickoff"])
    return {
        "home": data["home_ar"], "away": data["away_ar"], "league": facts["league"],
        "when": f"{DAYS[ko.weekday()]} {ko.day} {MONTHS[ko.month - 1]} - {hm(ko)}",
        "home_logo": facts.get("home_logo"), "away_logo": facts.get("away_logo"),
        "channels": TV.get(facts["league_id"]) or [],
        "times": [(n, hm(kick.astimezone(ZoneInfo(z)))) for n, z in ZONES],
        "xi_home": [tr(n) for n in facts.get("home_xi") or []],
        "xi_away": [tr(n) for n in facts.get("away_xi") or []],
        "form_home": (facts.get("home_lineup") or {}).get("formation"),
        "form_away": (facts.get("away_lineup") or {}).get("formation"),
        "pred": data.get("predicted_score") or "",
    }


def make_tiktok(v, slug, fid, suffix=""):
    """يرجع رابط الفيديو على GitHub Pages أو "" عند الفشل"""
    try:
        import tiktok
        name = sp.image_name(slug, f"tk{fid}{suffix}").replace(".jpg", "-tiktok.mp4")
        tiktok.make_video(os.path.join(ROOT, "img", name), v)
        return sp.IMG_BASE + name
    except Exception as e:
        print("::warning::تعذر إنشاء فيديو تيك توك:", e, flush=True)
        return ""


def publish_preview(f, tbl, st):
    facts = collect(f, tbl)
    data = write(facts)
    nm = names()
    data["home_ar"] = (data.get("home_ar") or nm.get(facts["home"]) or facts["home"]).strip()
    data["away_ar"] = (data.get("away_ar") or nm.get(facts["away"]) or facts["away"]).strip()
    fa = str.maketrans({"چ": "تش", "پ": "ب", "گ": "ج", "ژ": "ج", "ی": "ي", "ک": "ك", "ۆ": "و", "ە": "ه"})
    data["home_ar"], data["away_ar"] = data["home_ar"].translate(fa), data["away_ar"].translate(fa)
    if not data.get("intro"):
        raise ValueError("مخرجات ناقصة")
    H, A = data["home_ar"], data["away_ar"]
    title = f"موعد مباراة {H} و{A} والقنوات الناقلة والتشكيلة المتوقعة"
    body = body_html(facts, data)
    words = len(re.sub(r"<[^>]+>", " ", body).split())
    if words < 300:
        raise ValueError(f"المقال قصير ({words} كلمة)")
    ko = datetime.fromisoformat(facts["kickoff"]).astimezone(ZoneInfo("Asia/Riyadh"))
    slug = sp.slug_words(f'{facts["home"]} vs {facts["away"]} preview lineup prediction', 10)
    img, credit = sp.match_image({}, slug, f"pre{facts['fid']}", title, facts["league"], f, H, A,
                                 category="متابعة مباراة")
    desc = data.get("description") or data["intro"]
    full = sp.wrap_article(title, desc, img, body, "ما قبل المباريات", credit)
    if img and 'data-ph="1"' not in full.split("</div>", 1)[0]:
        full = full.replace('<div class="post-cover"', '<div class="post-cover" data-ph="1"', 1)
    labels = ["ما قبل المباريات", facts["league"]] + sp.clean_tags([H, A])
    if DRY:
        print("=== DRY ===", title, slug, labels, f"{words} كلمة")
        with open("/tmp/preview_dry.html", "w", encoding="utf-8") as fh:
            fh.write(full)
        st["posts"].append({"fid": facts["fid"], "post_id": None, "kickoff": facts["kickoff"], "dry": True})
        return
    first = slug if (slug and not sp.DRAFT) else title
    post = sb.publish(first, full, labels, draft=sp.DRAFT)
    if first != title:
        for _ in range(3):
            try:
                sb.blogger(f"/posts/{post['id']}", "PATCH", {"title": title})
                break
            except Exception as e:
                print("تعذر تحديث العنوان:", sp.why(e))
                time.sleep(5)
    print("نُشر:", title, post.get("url", ""), flush=True)
    tk = video_data(facts, data, ko)
    vid = make_tiktok(tk, slug, facts["fid"])
    tw = None
    try:
        import x_post
        text = x_post.preview_text(H, A, facts["league"], hm(ko), TV.get(facts["league_id"]), post.get("url", ""))
        today = datetime.now(sb.TZ).strftime("%Y-%m-%d")
        sent = sum(1 for e in st["posts"] if e.get("tweet_id") and (e.get("published") or "").startswith(today))
        if x_post.enabled() and sent < int(os.environ.get("X_DAILY", "3")):
            tw = x_post.tweet(text)
            print("تغريدة نُشرت:", tw, flush=True)
    except Exception as e:
        text = locals().get("text", "")
        print("::warning::تعذر نشر التغريدة:", e, flush=True)
    st["posts"].append({"fid": facts["fid"], "post_id": post["id"], "kickoff": facts["kickoff"],
                        "home_ar": H, "away_ar": A, "players_ar": data.get("players_ar") or {},
                        "published": datetime.now(sb.TZ).isoformat(timespec="seconds"), "official": False,
                        "url": post.get("url", ""), "tweet": text, "tweet_id": tw, "img": img,
                        "tk": tk, "video": vid})


def update_official(st):
    """قبل المباراة بساعة تقريبًا: نستبدل التشكيلة المتوقعة بالرسمية"""
    now = datetime.now(sb.TZ)
    for e in st["posts"]:
        if e.get("official") or (not e.get("post_id") and e.get("src") != "social"):
            continue
        ko = datetime.fromisoformat(e["kickoff"])
        mins = (ko - now).total_seconds() / 60
        if mins > 75 or mins < -150:
            if mins < -150:
                e["official"] = "missed"
            continue
        try:
            res = sb.football("fixtures/lineups", fixture=e["fid"])
            if len(res) < 2 or not all(t.get("startXI") for t in res[:2]):
                print("التشكيلة الرسمية لم تُعلن بعد:", e["fid"])
                continue
            if e.get("src") == "social":
                sides = {(t.get("team") or {}).get("id"): t for t in res}
                if e.get("home_id") not in sides or e.get("away_id") not in sides:
                    print("هوية فريق التشكيلة غير مطابقة؛ نؤجل الفيديو:", e["fid"])
                    continue
                res = [sides[e["home_id"]], sides[e["away_id"]]]
            pa = e.get("players_ar") or {}
            teams = []
            for t, nm in zip(res[:2], (e["home_ar"], e["away_ar"])):
                teams.append({"name": nm, "formation": t.get("formation"), "coach": (t.get("coach") or {}).get("name"),
                              "xi": [(x.get("player") or {}).get("name") for x in t.get("startXI") or []]})
            if e.get("src") in ("page", "social"):
                e["official"] = True
                if e.get("tk"):
                    miss = [n for t in teams for n in t["xi"] if n and n not in pa]
                    if miss:
                        pa.update(translate_names(miss))
                        e["players_ar"] = pa
                    e["tk"]["xi_title"] = "التشكيلة الرسمية"
                    e["tk"]["xi_home"] = [pa.get(n) or n for n in teams[0]["xi"] if n]
                    e["tk"]["xi_away"] = [pa.get(n) or n for n in teams[1]["xi"] if n]
                    e["tk"]["form_home"], e["tk"]["form_away"] = teams[0]["formation"], teams[1]["formation"]
                    nv = make_tiktok(e["tk"], sp.slug_words(e.get("url", "x y").split("/")[-1].replace("-", " ").replace(".html", ""), 10), e["fid"], "off")
                    if nv:
                        e["video"] = nv
                        e["video_official"] = True
                    elif e.get("src") == "social":
                        e["official"] = False
                        continue
                    print("فيديو التشكيلة الرسمية جاهز:", e["home_ar"], "×", e["away_ar"], flush=True)
                continue
            block = lineup_block({}, {"home_ar": e["home_ar"], "away_ar": e["away_ar"], "players_ar": pa}, official=teams)
            post = sb.blogger(f"/posts/{e['post_id']}")
            content = post.get("content", "")
            new, n = re.subn(r'<div[^>]*data-lu="1"[^>]*>.*?<div[^>]*data-lu-end="1"[^>]*>\s*</div>\s*</div>',
                             lambda m: block, content, count=1, flags=re.S)
            if not n:
                print("لم أجد قسم التشكيلة في المقال", e["post_id"])
                e["official"] = "nomarker"
                continue
            title = post["title"].replace("والتشكيلة المتوقعة", "والتشكيلة الرسمية")
            if DRY:
                print("=== DRY official ===", title)
            else:
                sb.update(e["post_id"], title, new)
                print("تحدّثت التشكيلة الرسمية:", title, flush=True)
            e["official"] = True
            if e.get("tk"):
                e["tk"]["xi_title"] = "التشكيلة الرسمية"
                e["tk"]["xi_home"] = [pa.get(n) or n for n in teams[0]["xi"] if n]
                e["tk"]["xi_away"] = [pa.get(n) or n for n in teams[1]["xi"] if n]
                e["tk"]["form_home"], e["tk"]["form_away"] = teams[0]["formation"], teams[1]["formation"]
                nv = make_tiktok(e["tk"], sp.slug_words(e.get("url", "x y").split("/")[-1].replace("-", " ").replace(".html", ""), 10), e["fid"], "off")
                if nv:
                    e["video"] = nv
                    e["video_official"] = True
        except Exception as ex:
            sp.check_billing(ex)
            print("فشل تحديث التشكيلة", e["fid"], sp.why(ex))


def sync_match_pages(st, *, images_only=False):
    """اكتشاف بطاقات اجتماعية مستقلة عن ناشر صفحات/مقالات المباريات القديم."""
    from social_match_sync import fixture_dates, sync_social_matches
    from matches_page import NAMES, LNAME
    clock = datetime.now(sb.TZ)
    fixtures = []
    for day in fixture_dates(clock):
        try:
            fixtures.extend(sb.football("fixtures", date=day, timezone="Asia/Riyadh"))
        except Exception as ex:
            sp.check_billing(ex)
            print("::warning::SOCIAL fixtures:", day, sp.why(ex), flush=True)
    summary = sync_social_matches(
        st, fixtures, now=clock, ar_team=lambda name: NAMES["teams"].get(name) or sp._ar_name(name),
        leagues={**LEAGUE_AR, **LNAME},
        tv=TV, make_tiktok=None if images_only else make_tiktok, slug_words=sp.slug_words,
        report_ids=sp.load().get("reports", ()))
    print("SOCIAL match sync:", summary, flush=True)
    from social_match_images import sync_social_images
    images = sync_social_images(st, root=ROOT, image_base=sp.IMG_BASE, now=clock)
    print("SOCIAL team images:", images, flush=True)


def _sync_legacy_match_pages(st):
    """سياسة 27-28 نوفمبر أوقفت مقالات ما قبل المباراة، فصارت التغريدات وفيديو تيك توك
    تُبنى من صفحات المباريات الكبيرة (match_pages_state). لا يُعدَّل أي مقال هنا."""
    try:
        pages = (json.load(open(os.path.join(ROOT, "data", "match_pages_state.json"), encoding="utf-8")).get("pages") or {})
    except Exception as e:
        print("تعذر قراءة صفحات المباريات:", e)
        return
    now = datetime.now(sb.TZ)
    have = {str(e.get("fid")) for e in st["posts"]}
    import x_post
    for fid, pg in pages.items():
        if str(fid) in have or not pg.get("post_id") or not pg.get("url") or not pg.get("kickoff"):
            continue
        ko = datetime.fromisoformat(pg["kickoff"]).astimezone(ZoneInfo("Asia/Riyadh"))
        hrs = (ko - now).total_seconds() / 3600
        if not (-1 <= hrs <= 40):
            continue
        try:
            fx = sb.football("fixtures", id=int(fid))
            fx = fx[0] if fx else {}
            H, A = pg["home_ar"], pg["away_ar"]
            lid = pg.get("league_id") or (fx.get("league") or {}).get("id")
            tk = {"home": H, "away": A, "league": pg.get("league_ar") or "",
                  "when": f"{DAYS[ko.weekday()]} {ko.day} {MONTHS[ko.month - 1]} - {hm(ko)}",
                  "home_logo": ((fx.get("teams") or {}).get("home") or {}).get("logo"),
                  "away_logo": ((fx.get("teams") or {}).get("away") or {}).get("logo"),
                  "channels": TV.get(lid) or [],
                  "times": [(n, hm(ko.astimezone(ZoneInfo(z)))) for n, z in ZONES],
                  "xi_home": [], "xi_away": [], "form_home": None, "form_away": None, "pred": ""}
            slug = sp.slug_words(pg["url"].split("/")[-1].replace(".html", "").replace("-", " "), 10)
            vid = make_tiktok(tk, slug, fid) if tk["home_logo"] else ""
            text = x_post.page_text(H, A, tk["league"], hm(ko), TV.get(lid), pg["url"])
            st["posts"].append({"fid": int(fid), "post_id": pg["post_id"], "src": "page", "kickoff": pg["kickoff"],
                                "home_ar": H, "away_ar": A, "players_ar": {},
                                "published": now.isoformat(timespec="seconds"), "official": False,
                                "url": pg["url"], "tweet": text, "tweet_id": None, "img": pg.get("img"),
                                "tk": tk, "video": vid})
            have.add(str(fid))
            print("تغريدة جاهزة لصفحة مباراة:", H, "×", A, "| فيديو:", bool(vid), flush=True)
        except Exception as ex:
            sp.check_billing(ex)
            print("::warning::تعذر تجهيز تغريدة صفحة المباراة", fid, sp.why(ex), flush=True)


def tiktok_caption(e):
    try:
        import tiktok
        return tiktok.caption(e["tk"])
    except Exception:
        return ""


STAT_PICK = ["الاستحواذ", "إجمالي التسديدات", "تسديدات على المرمى", "الركنيات", "الأهداف المتوقعة (xG)", "دقة التمرير"]


def translate_names(names_en):
    """ترجمة أسماء لاعبين ناقصة بطلب صغير لـ Gemini"""
    names_en = [n for n in dict.fromkeys(names_en) if n]
    if not names_en:
        return {}
    try:
        txt = sb.claude("ترجم أسماء لاعبي كرة القدم التالية إلى العربية كما تكتبها المواقع الرياضية العربية. "
                        "أعد JSON فقط بالشكل {\"English\": \"عربي\"}:\n" + json.dumps(names_en, ensure_ascii=False), 600)
        out = sp.parse_json(txt) or {}
        return {k: v for k, v in out.items() if isinstance(v, str) and v.strip()}
    except Exception as e:
        print("تعذر ترجمة الأسماء:", e)
        return {}


def result_data(e, fx):
    hid = fx["teams"]["home"]["id"]
    gh, ga = fx["goals"]["home"] or 0, fx["goals"]["away"] or 0
    raw = []
    for ev in fx.get("events") or []:
        det = ev.get("detail") or ""
        if ev.get("type") != "Goal" or "Missed" in det or "Shootout" in (ev.get("comments") or ""):
            continue
        tm = ev.get("time") or {}
        mn = f"{tm.get('elapsed')}+{tm['extra']}" if tm.get("extra") else str(tm.get("elapsed"))
        raw.append({"min": mn, "en": (ev.get("player") or {}).get("name"), "as_en": (ev.get("assist") or {}).get("name"),
                    "side": "home" if (ev.get("team") or {}).get("id") == hid else "away",
                    "kind": "ركلة جزاء" if det == "Penalty" else ("هدف عكسي" if det == "Own Goal" else "")})
    # الهدف العكسي: لو مجموع الأهداف ما طابق النتيجة نقلب جهته
    cnt = lambda s: sum(1 for g in raw if g["side"] == s)
    if (cnt("home"), cnt("away")) != (gh, ga):
        for g in raw:
            if g["kind"] == "هدف عكسي":
                g["side"] = "away" if g["side"] == "home" else "home"
    pa = dict(e.get("players_ar") or {})
    miss = [n for g in raw for n in (g["en"], g["as_en"]) if n and n not in pa]
    if miss:
        pa.update(translate_names(miss))
        e["players_ar"] = pa
    goals, h, a = [], 0, 0
    for g in raw:
        h, a = (h + 1, a) if g["side"] == "home" else (h, a + 1)
        goals.append({"min": g["min"], "player": pa.get(g["en"]) or g["en"] or "",
                      "assist": (pa.get(g["as_en"]) or g["as_en"]) if g["as_en"] and not g["kind"] else "",
                      "kind": g["kind"], "side": g["side"], "gh": h, "ga": a,
                      "team": e["home_ar"] if g["side"] == "home" else e["away_ar"]})
    stats = sp.match_stats(e["fid"])
    stats = {("التسديدات" if k == "إجمالي التسديدات" else "على المرمى" if k == "تسديدات على المرمى" else k): stats[k]
             for k in STAT_PICK if k in stats}
    v = dict(e["tk"])
    v.update({"gh": gh, "ga": ga, "goals": goals, "stats": stats})
    s = fx["fixture"]["status"]["short"]
    pen = (fx.get("score") or {}).get("penalty") or {}
    if s == "PEN" and pen.get("home") is not None:
        win = e["home_ar"] if pen["home"] > pen["away"] else e["away_ar"]
        v["pens"] = f"ركلات الترجيح {pen['home']}-{pen['away']} لصالح {win}"
    elif s == "AET":
        v["status_text"] = "انتهت بعد التمديد"
    return v


def run_results(st):
    """بعد المباريات الكبيرة: فيديو تيك توك بالنتيجة والأهداف"""
    import tiktok_results as R
    now = datetime.now(sb.TZ)
    social_made = 0
    for e in st["posts"]:
        social = e.get("src") == "social"
        if e.get("result_video") or e.get("result_done") or (not e.get("post_id") and not social) or not e.get("tk"):
            continue
        if social and social_made >= 4:
            continue
        hrs = (now - datetime.fromisoformat(e["kickoff"])).total_seconds() / 3600
        if hrs < 1.8:
            continue
        if hrs > (48 if social else 10):
            e["result_done"] = "gaveup"
            continue
        try:
            fx = sb.football("fixtures", id=e["fid"])
            if not fx:
                continue
            fx = fx[0]
            s = fx["fixture"]["status"]["short"]
            if s in ("PST", "CANC", "ABD", "AWD", "WO"):
                e["result_done"] = s
                continue
            if s not in ("FT", "AET", "PEN"):
                print("المباراة لم تنته بعد:", e["fid"], s)
                continue
            if not sp.confirmed_finished(fx):
                print("النتيجة النهائية غير مكتملة؛ نؤجل فيديو النتيجة:", e["fid"])
                continue
            if social and str((fx.get("fixture") or {}).get("id")) != str(e["fid"]):
                print("رقم المباراة لا يطابق البطاقة؛ نؤجل فيديو النتيجة:", e["fid"])
                continue
            if social and any(e.get(side + "_id") != fx["teams"][side]["id"] for side in ("home", "away")):
                print("هوية المباراة لا تطابق البطاقة؛ نؤجل فيديو النتيجة:", e["fid"])
                continue
            if social:
                social_made += 1
            v = result_data(e, fx)
            if social and (sum(g.get("side") == "home" for g in v.get("goals", [])),
                           sum(g.get("side") == "away" for g in v.get("goals", []))) != (v["gh"], v["ga"]):
                print("أحداث الأهداف غير مكتملة؛ نؤجل فيديو النتيجة:", e["fid"])
                continue
            slug = sp.slug_words((e.get("url") or "x y").split("/")[-1].replace(".html", "").replace("-", " "), 10)
            name = sp.image_name(slug, f"rs{e['fid']}").replace(".jpg", "-result-tiktok.mp4")
            R.make_result_video(os.path.join(ROOT, "img", name), v)
            e["result"] = {k: v[k] for k in ("gh", "ga", "goals", "stats") if k in v}
            e["result"]["pens"] = v.get("pens", "")
            e["result_caption"] = R.caption(v)
            e["result_video"] = sp.IMG_BASE + name
            if social:
                e["fixture_status"] = s
            print("فيديو النتيجة جاهز:", e["home_ar"], v["gh"], "-", v["ga"], e["away_ar"], flush=True)
        except Exception as ex:
            sp.check_billing(ex)
            print("::warning::فشل فيديو النتيجة", e.get("fid"), sp.why(ex), flush=True)


def tweets_page(st, *, social_feed=None):
    """صفحة خاصة (غير مفهرسة) فيها تغريدات جاهزة: ضغطة وحدة وتنشر"""
    import x_post
    now = datetime.now(sb.TZ)
    # Manual news cards are independent of the disabled preview publisher.
    # Offline tests/callers may inject public feed JSON; outages keep old cards.
    try:
        from social_ready import render_section
        social_section = render_section(social_feed, now=now)
    except Exception:
        social_section = ""
    items = [e for e in st["posts"] if e.get("tweet")][-30:][::-1]
    cards = []
    for e in items:
        from social_match_images import verified_final_score
        final_image_score = verified_final_score(e, now)
        tweet_text = e["tweet"]
        if final_image_score:
            tweet_text = (f'النتيجة النهائية: {e["home_ar"]} {final_image_score["gh"]}-{final_image_score["ga"]} {e["away_ar"]}'
                          + '\n' + (e.get("tk") or {}).get("league", ""))
            if final_image_score["status"] == "AET":
                tweet_text += '\nانتهت بعد التمديد'
            elif final_image_score["status"] == "PEN":
                tweet_text += (f'\nركلات الترجيح: {e["home_ar"]} {final_image_score["pen_home"]}'
                               f'، {e["away_ar"]} {final_image_score["pen_away"]}')
            tweet_text += '\n' + (e.get("url") or "")
        ko = datetime.fromisoformat(e["kickoff"]).astimezone(ZoneInfo("Asia/Riyadh"))
        past = ko < now and not e.get("result_video")
        when = f"{DAYS[ko.weekday()]} {ko.day} {MONTHS[ko.month - 1]} - {hm(ko)}"
        badge = ('<span class="new">🎬 فيديو النتيجة جاهز</span>' if e.get("result_video") else
                 '<span class="old">انتهت</span>' if ko < now else '<span class="new">قادمة</span>')
        res = ""
        if e.get("src") == "social" and not e.get("result_video"):
            status = e.get("fixture_status", "")
            label = ("انتهت — فيديو النتيجة قيد التجهيز" if status in ("FT", "AET", "PEN") else
                     "مؤجلة أو ملغاة" if status in ("PST", "CANC", "ABD", "AWD", "WO") else
                     "قادمة" if status in ("NS", "TBD") and ko > now else "لم تُعتمد النهاية بعد")
            badge = '<span class="new">' + esc(label) + '</span>'
            past = status in ("PST", "CANC", "ABD", "AWD", "WO")
        score = ""
        result = e.get("result") or {}
        if e.get("result_video") and all(type(result.get(k)) is int and result[k] >= 0 for k in ("gh", "ga")):
            score = (f'<p class="result-score">النتيجة النهائية: {esc(e.get("home_ar", ""))} '
                     f'<bdi dir="ltr">{result["gh"]}–{result["ga"]}</bdi> {esc(e.get("away_ar", ""))}</p>'
                     + (f'<p class="t">{esc(result["pens"])}</p>' if result.get("pens") else ""))
        if e.get("result_video"):
            cap = (e.get("result_caption") or "").replace("#عالم_المستديرة", "#Footballcia")
            if e.get("src") == "social":
                cap = cap.replace("التقرير الكامل على موقع Footballcia", "تفاصيل المباراة على موقع Footballcia")
            res = ('<div class="tk rs"><div class="tkh">🎬 فيديو النتيجة والأهداف</div>'
                   f'<video src="{esc(e["result_video"])}#t=0.5" controls playsinline muted preload="metadata"></video>'
                   f'<pre>{esc(cap)}</pre>'
                   f'<button class="btn tkb sh" data-img="{esc(e["result_video"])}" data-type="video/mp4" data-name="result.mp4" data-text="{esc(cap)}">🎵 انشر النتيجة في تيك توك</button>'
                   f'<a class="lnk" href="{esc(e["result_video"])}" download>💾 حفظ الفيديو في الجوال</a>'
                   f'<a class="btn alt" href="{esc(x_post.intent(cap.split(chr(10))[0] + chr(10) + (e.get("url") or "")))}" target="_blank" rel="noopener">انشر النتيجة في X (نص)</a></div>')
        card_id = (' id="match-' + str(e.get("fid")) + '"') if str(e.get("fid", "")).isdigit() else ""
        cards.append(
            f'<div class="c{" past" if past else ""}"{card_id}><div class="h"><b>{esc(e.get("home_ar", ""))} × {esc(e.get("away_ar", ""))}</b>{badge}</div>'
            f'<div class="t">{esc(when)}</div>'
            + score + res
            + (f'<img src="{esc(e["img"])}" alt="" loading="lazy">' if e.get("img") else "")
            + f'<pre>{esc(tweet_text)}</pre>'
            + (f'<button class="btn sh" data-img="{esc(e["img"])}" data-text="{esc(tweet_text)}">📷 انشر مع الصورة</button>' if e.get("img") else "")
            + f'<a class="btn alt" href="{esc(x_post.intent(tweet_text))}" target="_blank" rel="noopener">انشر في X (نص فقط)</a>'
            + (('<div class="tk"><div class="tkh">🎵 تيك توك' + (' - بالتشكيلة الرسمية' if e.get("video_official") else '') + '</div>'
                f'<video src="{esc(e["video"])}#t=0.5" controls playsinline muted preload="metadata"></video>'
                f'<pre>{esc(tiktok_caption(e))}</pre>'
                f'<button class="btn tkb sh" data-img="{esc(e["video"])}" data-type="video/mp4" data-name="match.mp4" data-text="{esc(tiktok_caption(e))}">🎵 انشر في تيك توك</button>'
                f'<a class="lnk" href="{esc(e["video"])}" download>💾 حفظ الفيديو في الجوال</a></div>')
               if e.get("video") else "")
            + f'<a class="lnk" href="{esc(e.get("url", ""))}" target="_blank" rel="noopener">'
            + ("فتح مركز المباراة" if e.get("src") == "social" and "/p/match.html?" in e.get("url", "") else "فتح المقال")
            + '</a></div>')
    page = ("<!doctype html><html lang='ar' dir='rtl'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'><meta name='robots' content='noindex,nofollow'>"
            "<title>تغريدات جاهزة - Footballcia</title><style>"
            "body{margin:0;background:#eef2f7;font-family:system-ui,-apple-system,Segoe UI,Tahoma,sans-serif;color:#0f2340}"
            "header{background:#0f2340;color:#fff;padding:18px 16px;font-size:20px;font-weight:800}header small{display:block;font-weight:400;opacity:.8;font-size:13px;margin-top:4px}"
            ".w{max-width:640px;margin:0 auto;padding:12px}.c{background:#fff;border-radius:14px;padding:14px;margin:0 0 12px;box-shadow:0 2px 8px rgba(0,0,0,.06)}"
            ".past{opacity:.55}.h{display:flex;justify-content:space-between;align-items:center;font-size:17px}.t{color:#5b6b80;font-size:13px;margin:4px 0 8px}"
            "pre{white-space:pre-wrap;font-family:inherit;background:#f5f7fa;border-radius:10px;padding:10px;font-size:14px;margin:0 0 10px;direction:rtl}"
            ".btn{display:block;text-align:center;background:#000;color:#fff;text-decoration:none;font-weight:800;padding:12px;border-radius:10px;font-size:16px}"
            ".c img{width:100%;border-radius:10px;margin:0 0 8px;display:block}button.btn{width:100%;border:0;cursor:pointer;margin-bottom:8px;font-family:inherit}"
            ".alt{background:#fff;color:#000;border:2px solid #000}#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#0b6b3a;color:#fff;padding:10px 16px;border-radius:20px;display:none;font-size:14px}"
            ".tk{border-top:1px dashed #d5dbe3;margin-top:12px;padding-top:12px}.tkh{font-weight:800;margin-bottom:8px}"
            ".tk video{width:60%;display:block;margin:0 auto 8px;border-radius:12px;background:#000}.tkb{background:linear-gradient(90deg,#25f4ee,#fe2c55);color:#fff}"
            ".lnk{display:block;text-align:center;color:#1d5fd1;margin-top:8px;font-size:14px;text-decoration:none}"
            ".new,.old{font-size:12px;padding:3px 8px;border-radius:20px}.new{background:#d9f7e6;color:#0b6b3a}.old{background:#eee;color:#777}"
            ".result-score{font-weight:800;line-height:1.8;background:#eef5ff;padding:10px;border-radius:10px}"
            ".ready-nav{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:14px}.ready-nav a{color:#1d5fd1}"
            "</style></head><body><header>تغريدات وفيديوهات جاهزة للمباريات الكبيرة<small>آخر تحديث: "
            + now.strftime("%Y-%m-%d %H:%M") + " بتوقيت السعودية - اضغط «انشر في X» ثم «نشر»</small></header><div class='w'>"
            + '<nav class="ready-nav" aria-label="أقسام النشر"><a href="#match-ready">المباريات والنتائج لتيك توك</a><a href="#social-ready">منشورات الأندية والأخبار</a></nav>'
            + '<section id="match-ready"><h2>المباريات والنتائج الجاهزة لتيك توك</h2><p>داخل بطاقة كل مباراة: فيديو النتيجة النهائية وزر نشره في تيك توك، وفيديو ما قبل المباراة إن توفر.</p>'
            + ("".join(cards) or "<p>لا توجد تغريدات بعد.</p>") + '</section>'
            + social_section
            + "</div><div id='toast'>تم نسخ النص - الصقه في التغريدة إذا ما ظهر</div>"
            "<script>var F={};function get(b){var u=b.dataset.img;if(!F[u])F[u]=fetch(u).then(function(r){return r.blob()}).then(function(bl){"
            "return new File([bl],b.dataset.name||'match.jpg',{type:b.dataset.type||'image/jpeg'})});return F[u]}"
            "document.querySelectorAll('.sh').forEach(function(b){get(b);b.onclick=async function(){var t=b.dataset.text;var vid=(b.dataset.type||'').indexOf('video')==0;"
            "try{await navigator.clipboard.writeText(t);var o=document.getElementById('toast');o.textContent=vid?'تم نسخ الوصف - اختر TikTok ثم الصق الوصف':'تم نسخ النص - الصقه في التغريدة إذا ما ظهر';"
            "o.style.display='block';setTimeout(function(){o.style.display='none'},5000)}catch(e){}"
            "try{var f=await get(b);var d=vid?{files:[f]}:{files:[f],text:t};"
            "if(navigator.canShare&&navigator.canShare(d)){await navigator.share(d);return}}catch(e){if(e.name==='AbortError')return}"
            "window.open(b.dataset.img,'_blank')}})</script></body></html>")
    with open(os.path.join(ROOT, "tweets.html"), "w", encoding="utf-8") as f:
        f.write(page)


def main():
    st = load()
    try:
        if os.environ.get("SOCIAL_IMAGES_ONLY", "0") == "1":
            sync_match_pages(st, images_only=True)
            return  # No Blogger calls, articles, lineups, LLM or video generation.
        sync_match_pages(st)
        update_official(st)
        try:
            run_results(st)
        except Exception as e:
            print("::warning::run_results:", e, flush=True)
        if os.environ.get("PREVIEWS_ON", "0") != "1":
            print("مقالات ما قبل المباريات موقوفة (سياسة 27 نوفمبر: لا مواعيد ولا تشكيلات متوقعة ولا قنوات)")
            return
        today = datetime.now(sb.TZ).strftime("%Y-%m-%d")
        n_today = sum(1 for p in st["posts"] if (p.get("published") or "").startswith(today))
        limit = min(int(os.environ.get("MAX_PREVIEWS", "2")), int(os.environ.get("DAILY_PREVIEWS", "6")) - n_today)
        if limit <= 0:
            print("وصلنا الحد اليومي للمقالات التمهيدية")
            return
        cands, tbl = candidates(st)
        made = fails = 0
        for f in cands:
            if made >= limit or fails >= 2:
                break
            try:
                publish_preview(f, tbl, st)
                made += 1
            except Exception as e:
                sp.check_billing(e)
                fails += 1
                print("فشل مقال تمهيدي", f["fixture"]["id"], sp.why(e), flush=True)
        print("مقالات تمهيدية:", made)
    finally:
        if not DRY:
            save(st)
            try:
                tweets_page(st)
            except Exception as e:
                print("تعذر تحديث صفحة التغريدات:", e)


if __name__ == "__main__":
    try:
        if os.environ.get("SOCIAL_IMAGES_ONLY", "0") != "1":
            sb.blogger_token()
        main()
    except sp.BillingStop as e:
        print("::error::" + str(e), flush=True)
        sys.exit(1)
