"""إصلاح Schema في مقالات المباريات المنشورة: SportsEvent واحدة فقط للمباراة (29 نوفمبر 2026).
يعدّل المحتوى فقط (العنوان والرابط كما هما). DRY=1 للتجربة بلا تعديل."""
import json, os, re, sys
from datetime import datetime
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import sports_bot as sb
import schema_ld as S
import seo_poster as sp

DRY = os.environ.get("DRY", "1") == "1"
SINCE = os.environ.get("SINCE", "2026-11-01T00:00:00+03:00")
pages = json.load(open(os.path.join(ROOT, "data", "match_pages_state.json"), encoding="utf-8"))["pages"]
by_post = {pg["post_id"]: (fid, pg) for fid, pg in pages.items() if pg.get("post_id")}

posts, tok = [], None
while True:
    kw = dict(maxResults=50, fetchBodies="true", status="live", startDate=SINCE)
    if tok:
        kw["pageToken"] = tok
    r = sb.blogger("/posts/", **kw)
    posts += r.get("items") or []
    tok = r.get("nextPageToken")
    if not tok:
        break
print("مقالات منذ", SINCE, ":", len(posts), flush=True)
fixed, removed, report = 0, 0, []
for p in posts:
    body = p.get("content") or ""
    if "SportsEvent" not in body:
        continue
    old_blocks = [b for b in S.LD_RE.findall(body) if "SportsEvent" in b]
    fid, pg = by_post.get(p["id"], (None, None))
    if not fid:
        m = re.search(r'data-id=["\']?(\d{5,})', body) or re.search(r'match\.html\?id=(\d{5,})', body)
        fid = m.group(1) if m else None
    old = {}
    try:
        old = json.loads(old_blocks[0])
    except Exception:
        pass
    home = (pg or {}).get("home_ar") or (old.get("homeTeam") or {}).get("name")
    away = (pg or {}).get("away_ar") or (old.get("awayTeam") or {}).get("name")
    oi = old.get("image") or ""
    img = (pg or {}).get("img") or (oi[0] if isinstance(oi, list) and oi else oi if isinstance(oi, str) else "")
    new = ""
    if fid and home and away:
        try:
            fx = sb.football("fixtures", id=int(fid))[0]
            league = (pg or {}).get("league_ar") or sp.LEAGUES.get(fx["league"]["id"]) or fx["league"]["name"]
            new = S.event_ld(fx, home, away, league, img, (pg or {}).get("kickoff"))
        except Exception as e:
            print("تعذر جلب المباراة", fid, sp.why(e), flush=True)
            continue
    # نضع الكتلة الجديدة مكان أول كتلة SportsEvent قديمة
    pos = next(m.start() for m in S.LD_RE.finditer(body) if "SportsEvent" in m.group(1))
    nb = S.strip_events(body[:pos]) + new + S.strip_events(body[pos:])
    cnt = len([b for b in S.LD_RE.findall(nb) if "SportsEvent" in b])
    print(("DRY " if DRY else "") + "إصلاح:", p["url"], "| قديم", len(old_blocks), "كتلة، superEvent:",
          any("superEvent" in b for b in old_blocks), "| جديد", cnt, flush=True)
    if new:
        print("  ", new[35:-9][:700], flush=True)
    else:
        print("   لا تتوفر بيانات الملعب/الموعد: حُذفت الكتلة بلا بديل", flush=True)
        removed += 1
    if not DRY and nb != body:
        sb.blogger(f"/posts/{p['id']}", "PATCH", {"content": nb})
    fixed += 1
    report.append(p["url"])
print(f"المجموع: {fixed} مقال عُدّل ({removed} بلا بديل)")
