#!/usr/bin/env python3
"""
صفحات المباريات الكبيرة فقط، في يوم المباراة بتوقيت السعودية:
- لا حد أدنى ولا حشو: حتى خمس صفحات يوميًا وفق أسباب الأهلية الصريحة.
- صفحة ما قبل المباراة: مركز المباراة + فقرة واقعية + SportsEvent JSON-LD.
- بعد النهاية الرسمية يُنشر تقرير جديد؛ لا تُعدَّل الصفحات أو المقالات القديمة.
- لا تُحسب من حد الـ10 مقالات يوميًا.
python match_pages.py        (DRY_RUN=1 للمعاينة بلا نشر أو تغيير الحالة)
"""
import html
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

import sports_bot as sb
import schema_ld
import seo_poster as sp
import quality as Q
import previews as pv
import important_preview_registry as ipr
from match_policy import major_reasons, is_today_fixture

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(ROOT, "data", "match_pages_state.json")
DRY = os.environ.get("DRY_RUN", "0") == "1"
SITE = "https://www.fottballcia.com"
esc = html.escape
RUH = ZoneInfo("Asia/Riyadh")

NAT_LEAGUES = {1: "كأس العالم", 4: "كأس أمم أوروبا", 5: "دوري الأمم الأوروبية", 6: "كأس أمم أفريقيا", 7: "كأس آسيا",
               9: "كوبا أمريكا", 32: "تصفيات كأس العالم - أوروبا", 34: "تصفيات كأس العالم - أمريكا الجنوبية",
               29: "تصفيات كأس العالم - أفريقيا", 30: "تصفيات كأس العالم - آسيا",
               36: "تصفيات كأس أمم أفريقيا", 19: "بطولة أمم أفريقيا للمحليين",
               1163: "تصفيات أمم أفريقيا للمحليين"}

# عناوين واقعية قبل المباراة؛ لا توحي بنتيجة أو تغطية حية أو رهانات مختلقة.
TITLES = [
    "{H} و{A} في {L}",
    "{L}: مواجهة {H} و{A}",
    "{H} يواجه {A} ضمن {L}",
    "مباراة {H} و{A} في {L}",
    "{H} أمام {A} في {L}",
    "لقاء {H} و{A} ضمن {L}",
]
BAN = re.compile(r"بث مباشر|مشاهدة|روابط|رابط|مواعيد|موعد|(?<![\u0621-\u064A])بث(?![\u0621-\u064A])")
UNSAFE_TITLE = re.compile(
    r"نتيجة|ملخص|مباشر|لحظة\s+بلحظة|أول[اًا]*\s+بأول|موعد|مشاهدة|بث|رابط|"
    r"لن تصدق|ناري|مصيري|حاسم|تاريخي|حسم|صراع|\d+\s*[-:–]\s*\d+"
)


def clean(s):
    if not isinstance(s, str):
        return s
    for a, b in (("بث مباشر", "مباشر"), ("مشاهدة", "متابعة"), ("روابط", "صفحات"), ("رابط", "صفحة"),
                 ("مواعيد", "أوقات"), ("موعد", "توقيت")):
        s = s.replace(a, b)
    return s


def load():
    try:
        with open(STATE, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    d.setdefault("pages", {})
    d.setdefault("styles", {})
    return d


def save(d):
    if DRY:
        return
    d["styles"] = dict(sorted(d["styles"].items())[-6:])
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def widget_html(fid):
    return (f'<div id="mc-root" data-id="{fid}"></div>'
            '<script src="https://nawaf737991-coder.github.io/fottballcia/match.js?v=8"></script>')


def hide_cover(body):
    """الودجت يعرض الفريقين أصلًا؛ نُبقي صورة الصفحة الجديدة للمشاركة والمصغّرات فقط"""
    def hide(match):
        tag = match.group(0)
        if not re.search(r"\bdata-ph\s*=", tag):
            tag = tag[:-1] + ' data-ph="1">'
        style = re.search(r"\bstyle\s*=\s*([\"'])(.*?)\1", tag, re.S)
        if style:
            value = style.group(2).rstrip("; ")
            value = re.sub(r"(?:^|;)\s*display\s*:[^;]*", "", value, flags=re.I).strip("; ")
            value = (value + ";" if value else "") + "display:none"
            tag = tag[:style.start(2)] + value + tag[style.end(2):]
        else:
            tag = tag[:-1] + ' style="display:none">'
        return tag

    return re.sub(r'<div class="post-cover"[^>]*>', hide, body, count=1)


def links_html(pg):
    out = [f'<a href="{SITE}/p/match.html?id={pg["fid"]}">مركز المباراة</a>']
    slug = sp.TABLE_SLUG.get(pg["league_id"])
    if slug:
        out.append(f'<a href="{SITE}/p/{slug}.html">ترتيب {esc(pg["league_ar"])}</a>')
    out.append(f'<a href="{SITE}/p/matches-today.html">مباريات اليوم ونتائجها</a>')
    return "<p>" + " · ".join(out) + "</p>"


# ---------- اختيار المباريات الكبيرة ----------
def page_reasons(f, now=None):
    """Only genuine major fixtures still ahead on today's Saudi calendar."""
    now = datetime.now(RUH) if now is None else now
    if not is_today_fixture(f, now=now):
        return []
    fixture = f.get("fixture") or {}
    if (fixture.get("status") or {}).get("short") not in ("NS", "TBD"):
        return []
    if datetime.fromisoformat(fixture["date"]).astimezone(RUH) <= now.astimezone(RUH):
        return []
    return major_reasons(f)


def fixture_signature(f):
    """Fail closed if fresh source data invalidates the already rendered page."""
    return (datetime.fromisoformat(f["fixture"]["date"]), f["teams"], f["league"],
            f["fixture"].get("venue"))


def daily_slots(ps, now):
    cap = max(0, min(5, int(os.environ.get("PAGES_MAX_DAY", "5"))))
    have = sum(1 for p in ps["pages"].values()
               if is_today_fixture({"fixture": {"date": p.get("kickoff")}}, now=now))
    return max(0, cap - have)


def eng(n):
    n = unicodedata.normalize("NFKD", n or "").encode("ascii", "ignore").decode().lower()
    n = re.sub(r"\b(fc|cf|sc|ac|as|fk|sk|club|saudi|de|football)\b", " ", n)
    n = re.sub(r"\bal[- ]", "al", n)
    n = re.sub(r"[^a-z0-9 ]", " ", n)
    return "-".join(n.split()[:2]) or "team"


def pick_style(ps, today, n_used_today):
    # Commit style history only after successful publication, never in DRY.
    used_today = ps["styles"].get(today, [])
    prev = [k for k in sorted(ps["styles"]) if k < today]
    yest = set(ps["styles"][prev[-1]]) if prev else set()
    pool = [i for i in range(len(TITLES)) if i not in yest and i not in used_today] \
        or [i for i in range(len(TITLES)) if i not in used_today] or list(range(len(TITLES)))
    return pool[n_used_today % len(pool)]


def facts_for(f, tbl):
    lid = f["league"]["id"]
    h, a = f["teams"]["home"], f["teams"]["away"]
    rows = tbl.get(lid, {})
    sc = []
    try:
        with open(os.path.join(ROOT, "data", "tables.json"), encoding="utf-8") as src:
            for l in json.load(src)["leagues"]:
                if l["id"] == lid:
                    sc = l.get("scorers") or []
    except Exception:
        pass
    star = lambda t: next(({"name": x["n"], "goals": x["g"], "assists": x["a"]} for x in sc if x["t"] == t), None)
    last = None
    try:
        r = sb.football("fixtures/headtohead", h2h=f'{h["id"]}-{a["id"]}', last=1)
        if r:
            x = r[0]
            last = {"date": x["fixture"]["date"][:10], "league": x["league"]["name"], "home": x["teams"]["home"]["name"],
                    "away": x["teams"]["away"]["name"], "score": f'{x["goals"]["home"]}-{x["goals"]["away"]}'}
    except Exception as e:
        print("تعذر جلب آخر مواجهة:", sp.why(e), flush=True)
    return {"league": pv.LEAGUE_AR.get(lid) or NAT_LEAGUES.get(lid) or f["league"]["name"],
            "round": pv.round_ar(f["league"].get("round")), "venue": (f["fixture"].get("venue") or {}).get("name"),
            "city": (f["fixture"].get("venue") or {}).get("city"),
            "home": h["name"], "away": a["name"],
            "home_standing": rows.get(h["name"]), "away_standing": rows.get(a["name"]),
            "last_meeting": last, "home_top_scorer": star(h["name"]), "away_top_scorer": star(a["name"])}


def write_paragraph(facts):
    nm = pv.names()
    hint = {k: nm[k] for k in (facts["home"], facts["away"]) if k in nm}
    feedback = ""
    for attempt in range(3):
        raw = sb.claude(
            "أنت محرر رياضي عربي في موقع عالم المستديرة. اكتب فقرة واحدة فريدة بالعربي الفصيح المبسط عن مباراة كبيرة، "
            "طولها من 170 إلى 230 كلمة بالضبط تقريبًا، تتناول: سياق المباراة في البطولة، وترتيب الفريقين في الجدول (إن وُجد في البيانات)، "
            "وآخر مواجهة بينهما (إن وُجدت)، وهداف الفريق (من البيانات فقط). "
            "اعتمد فقط على البيانات أدناه، وممنوع اختراع أهمية أو رهانات أو معلومة أو رقم أو تاريخ أو تشكيلة أو توقع للنتيجة. "
            "المباراة لم تنتهِ: لا توحِ بنتيجة نهائية أو ملخص أو تغطية حية. "
            "ممنوع منعًا باتًا استخدام الكلمات: موعد، مواعيد، بث، مشاهدة، رابط، قناة. لا تذكر القنوات الناقلة.\n"
            "أعد JSON فقط: {\"home_ar\": \"اسم المضيف بالعربي\", \"away_ar\": \"اسم الضيف بالعربي\", "
            "\"description\": \"وصف للبحث بحدود 150 حرفًا\", \"paragraph\": \"الفقرة\"}\n"
            f"أسماء عربية معروفة: {json.dumps(hint, ensure_ascii=False)}\n{feedback}\n"
            f"البيانات: {json.dumps(facts, ensure_ascii=False)}", max_tokens=2500)
        try:
            d = sp.parse_json(raw)
            d = Q.proofread({k: d[k] for k in ("home_ar", "away_ar", "description", "paragraph")})
        except Exception as e:
            print("مخرجات غير صالحة:", str(e)[:100], flush=True)
            continue
        n = len(d["paragraph"].split())
        if BAN.search(d["paragraph"]) or BAN.search(d["description"]):
            d["paragraph"], d["description"] = clean(d["paragraph"]), clean(d["description"])
        if 150 <= n <= 250:
            return d
        feedback = f"المحاولة السابقة كانت {n} كلمة؛ المطلوب بين 170 و230 كلمة."
    raise ValueError("تعذر كتابة فقرة بطول 150-250 كلمة")


def create_page(f, tbl, ps, st, n_today):
    if not page_reasons(f) or not daily_slots(ps, datetime.now(RUH)):
        return False
    fid = f["fixture"]["id"]
    if ipr.preview_for_fixture(f):
        return False  # The additive preview already owns this fixture's prematch URL.
    if str(fid) in ps["pages"]:
        return False
    if DRY:
        print("=== DRY ===", f["teams"]["home"]["name"], f["teams"]["away"]["name"],
              major_reasons(f), flush=True)
        return False
    facts = facts_for(f, tbl)
    d = write_paragraph(facts)
    nm = pv.names()
    fa = str.maketrans({"چ": "تش", "پ": "ب", "گ": "ج", "ژ": "ج", "ی": "ي", "ک": "ك"})
    H = (nm.get(facts["home"]) or d.get("home_ar") or facts["home"]).translate(fa).strip()
    A = (nm.get(facts["away"]) or d.get("away_ar") or facts["away"]).translate(fa).strip()
    today = datetime.now(RUH).strftime("%Y-%m-%d")
    si = pick_style(ps, today, n_today)
    title = clean(TITLES[si].format(H=H, A=A, L=facts["league"]))
    if UNSAFE_TITLE.search(title):
        raise ValueError("عنوان غير مناسب لصفحة ما قبل المباراة")
    slug = f'{eng(facts["home"])} vs {eng(facts["away"])} match'
    used = {p.get("slug") for p in ps["pages"].values()}
    if slug in used:
        slug += " " + datetime.fromisoformat(f["fixture"]["date"]).astimezone(RUH).strftime("%m%d")
    ko = datetime.fromisoformat(f["fixture"]["date"]).astimezone(RUH)
    pg = {"fid": fid, "home_ar": H, "away_ar": A, "league_id": f["league"]["id"], "league_ar": facts["league"],
          "kickoff": ko.isoformat(timespec="minutes"), "venue": facts["venue"], "city": facts["city"],
          "description": d["description"], "slug": slug, "style": si, "title": title, "final": False,
          "created": datetime.now(RUH).isoformat(timespec="minutes")}
    img, credit = sp.match_image({}, slug, f"pg{fid}", title, facts["league"], f, H, A,
                                 category="متابعة مباراة")
    if not img:
        raise RuntimeError("تعذر إنشاء غلاف صفحة المباراة؛ أُلغي النشر")
    pg["img"] = img
    body = (widget_html(fid)
            + f"<h2>أهمية المباراة</h2><p>{esc(d['paragraph'])}</p>"
            + links_html(pg) + schema_ld.event_ld(f, H, A, facts["league"], img, pg["kickoff"]))
    full = sp.wrap_article(title, d["description"], img, body, "صفحات المباريات", credit)
    full = hide_cover(full)
    pg["hc2"] = True
    labels = ["صفحات المباريات", facts["league"]] + sp.clean_tags([H, A])
    # Rendering can cross midnight; schedules can change. Refresh only after
    # rendering and fail closed immediately before the publishing boundary.
    latest = sb.football("fixtures", id=fid)
    if len(latest) != 1 or latest[0].get("fixture", {}).get("id") != fid:
        return False
    latest = latest[0]
    if not page_reasons(latest) or fixture_signature(latest) != fixture_signature(f):
        print("تخطي صفحة تغيّرت أهليتها أو بياناتها:", fid, flush=True)
        return False
    if not page_reasons(latest, now=datetime.now(RUH)) or not daily_slots(ps, datetime.now(RUH)):
        return False
    sp.publish(title, full, labels, slug=slug, draft=False)
    post = sp._last["post"]
    pg["post_id"], pg["url"] = post["id"], post.get("url", "")
    ps["pages"][str(fid)] = pg
    ps["styles"].setdefault(today, []).append(si)
    st.setdefault("report_posts", {})[str(fid)] = post["id"]  # لإضافة التغريدات والفيديو لاحقًا
    print("صفحة مباراة:", title, pg["url"], flush=True)
    return True


def create_pages(ps, st):
    now = datetime.now(RUH)
    tbl = pv.tables()
    today = now.strftime("%Y-%m-%d")
    try:
        fx = sb.football("fixtures", date=today, timezone="Asia/Riyadh")
    except Exception as e:
        print("تعذر جلب المباريات:", sp.why(e), flush=True)
        return
    eligible = []
    seen = set(ps["pages"])
    for f in fx:
        reasons = page_reasons(f, now=now)
        if not reasons or str(f["fixture"]["id"]) in seen:
            continue
        seen.add(str(f["fixture"]["id"]))
        eligible.append((reasons, f))
    # Reasons establish eligibility; neither standings nor a numeric score can
    # admit filler. Multiple reasons only order already-eligible fixtures.
    eligible.sort(key=lambda x: (-len(x[0]), datetime.fromisoformat(x[1]["fixture"]["date"]),
                                 x[1]["fixture"]["id"]))
    todo = eligible[:daily_slots(ps, now)]
    print("صفحات مرشحة:", [(why, f["teams"]["home"]["name"], f["teams"]["away"]["name"]) for why, f in todo], flush=True)
    made = 0
    for reasons, f in todo:
        if made >= int(os.environ.get("PAGES_PER_RUN", "2")):
            break
        try:
            if create_page(f, tbl, ps, st, len(ps["styles"].get(today, []))):
                made += 1
        except Exception as e:
            sp.check_billing(e)
            print("فشل إنشاء صفحة", f["fixture"]["id"], sp.why(e), flush=True)
    print("صفحات جديدة:", made)


def finish_pages(ps, st):
    """تقرير جديد عند النهاية الرسمية، بلا انتظار زمني أو تعديل مقال قديم."""
    if DRY:
        print("=== DRY === لا نشر تقارير ولا تغيير حالة الصفحات", flush=True)
        return
    cands = []
    for fid, pg in ps["pages"].items():
        if pg.get("final") or pg.get("dead"):
            continue
        try:
            full = sb.football("fixtures", id=int(fid))[0]
        except Exception as e:
            print("تعذر جلب المباراة", fid, sp.why(e), flush=True)
            continue
        s = full["fixture"]["status"]["short"]
        if sp.confirmed_finished(full):
            cands.append(full)
        elif s in ("PST", "CANC", "ABD", "AWD", "WO"):
            pg["dead"] = True
            print("مباراة مؤجلة/ملغاة:", fid, s, flush=True)
    print("مباريات جاهزة لتقرير جديد:", len(cands), flush=True)
    if cands:
        # التقارير مقالات جديدة، والصفحات الأصلية تبقى كما هي بلا تعديل.
        # The report worker independently rechecks its own major-match policy.
        dc = sp.Q.day_counts(st)
        lim = min(3, int(os.environ.get("DAILY_REPORTS", "4")) - dc["rep"],
                  int(os.environ.get("DAILY_LIVE_TOTAL", "7")) - dc["rep"] - dc["pub"])
        if lim > 0:
            sp._reports_loop(st, cands, lim, pages=ps["pages"])
        for full in cands:
            if full["fixture"]["id"] in st.get("reports", []):
                ps["pages"][str(full["fixture"]["id"])]["final"] = True


def main():
    ps, st = load(), sp.load()
    try:
        if not DRY:
            sb.blogger_token()
        create_pages(ps, st)
        finish_pages(ps, st)
    except sp.BillingStop as e:
        print("::error::" + str(e), flush=True)
        sys.exit(1)
    finally:
        if not DRY:
            save(ps)
            sp.save(st)


if __name__ == "__main__":
    main()
