#!/usr/bin/env python3
"""صيانة لمرة واحدة:
REVERT_URLS="url1 url2"  -> يرجّع المقالات المخالفة (مثل محتوى السيدات) إلى مسودة (قابل للتراجع، بدون حذف)
FIX_BROKEN=dry|apply     -> يحذف من «اقرأ أيضًا» الروابط الداخلية التي تشير لمقالات غير موجودة (404)
PROBE_LEAGUE=12          -> يطبع حالة الترتيب في API-Football لبطولة معينة
"""
import os
import re
import urllib.parse
import sports_bot as sb

BASE = "https://www.googleapis.com/blogger/v3/blogs/"


def post_by_url(url):
    path = urllib.parse.urlparse(url).path
    q = urllib.parse.urlencode({"path": path})
    return sb.http(f"{BASE}{sb.env('BLOGGER_BLOG_ID')}/posts/bypath?{q}",
                   headers={"Authorization": f"Bearer {sb.blogger_token()}"})


def all_live():
    out, tok = [], None
    while True:
        kw = dict(maxResults=200, status="live", fetchBodies="true")
        if tok:
            kw["pageToken"] = tok
        d = sb.blogger("/posts", **kw)
        out += d.get("items", [])
        tok = d.get("nextPageToken")
        if not tok:
            return out


def norm(u):
    return re.sub(r"^https?://", "", u or "").split("?")[0].split("#")[0]


def fix_broken(apply):
    posts = all_live()
    live = {norm(p.get("url")) for p in posts}
    host = "www.fottballcia.com"
    n_posts = n_links = 0
    for p in posts:
        c = p.get("content") or ""
        removed = []

        def li(m):
            u = norm(m.group(1))
            if u.startswith(host + "/") and re.search(r"/\d{4}/\d{2}/", u) and u not in live:
                removed.append(u)
                return ""
            return m.group(0)
        nc = re.sub(r'<li>\s*<a href="([^"]+)"[^>]*>.*?</a>\s*</li>', li, c, flags=re.S)
        nc = re.sub(r'<h2>اقرأ أيضًا</h2>\s*<ul>\s*</ul>', "", nc)
        if removed:
            n_posts += 1
            n_links += len(removed)
            print("مقال:", p.get("url"), "روابط مكسورة:", len(removed), flush=True)
            if apply:
                try:
                    sb.blogger(f"/posts/{p['id']}", "PATCH", {"content": nc})
                except Exception as e:
                    print("::warning::تعذر التعديل", p.get("url"), str(e)[:200], flush=True)
    print(f"المجموع: {n_links} رابط مكسور في {n_posts} مقال (تطبيق={apply}) من {len(posts)} مقال", flush=True)


def main():
    if os.environ.get("LEAGUE_CATALOG", "").strip() == "1":
        # Read-only metadata lookup: no Blogger calls, standings probes, or edits.
        import json
        from pathlib import Path
        catalog = {}
        for search in ("CAF", "Africa"):
            for item in sb.football("leagues", search=search):
                league = item.get("league") or {}
                catalog[league["id"]] = {
                    "id": league["id"], "name": league.get("name"),
                    "country": (item.get("country") or {}).get("name"),
                    "type": league.get("type"),
                    "current_seasons": [s.get("year") for s in item.get("seasons", []) if s.get("current")],
                }
        result = sorted(catalog.values(), key=lambda row: row["id"])
        Path("/tmp/footballcia-africa-catalog.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("AFRICA_CATALOG_JSON=" + json.dumps(result, ensure_ascii=False), flush=True)
        return
    if os.environ.get("FIX_DRAFT_SLUGS") == "1":
        fix_draft_slugs()
    n = os.environ.get("SEED_IMPORTANT", "").strip()
    if n:
        seed_important(int(n))
    for url in (os.environ.get("REVERT_URLS") or "").split():
        try:
            p = post_by_url(url)
            sb.blogger(f"/posts/{p['id']}/revert", "POST")
            print("أُرجع إلى مسودة:", p.get("title"), url, flush=True)
        except Exception as e:
            print("::warning::تعذر إرجاع", url, str(e)[:300], flush=True)
    fb = os.environ.get("FIX_BROKEN", "").strip()
    if fb in ("dry", "apply"):
        fix_broken(fb == "apply")
    lid = os.environ.get("PROBE_LEAGUE", "").strip()
    if lid:
        res = sb.football("leagues", id=int(lid), current="true")
        seasons = [s for s in (res[0].get("seasons") if res else []) or [] if s.get("current")]
        print("الموسم الحالي:", [(s.get("year"), (s.get("coverage") or {}).get("standings")) for s in seasons])
        for s in seasons:
            st = sb.football("standings", league=int(lid), season=s["year"])
            groups = ((st[0].get("league") or {}).get("standings") if st else None) or []
            print("مجموعات:", len(groups), "فرق:", sum(len(g) for g in groups))



def en_slug(title):
    import seo_poster as sp
    raw = sb.claude("اكتب رابطًا إنجليزيًا قصيرًا (4 إلى 7 كلمات إنجليزية، أحرف صغيرة، بدون رموز) يعبر عن هذا العنوان الرياضي "
                    "لاستخدامه في رابط المقال. أعد الكلمات فقط مفصولة بمسافات:\n" + title, 100)
    return sp.slug_words(raw, 8)


def fix_draft_slugs():
    """المسودات الحالية: ننشرها لحظيًا بعنوان إنجليزي ليُحجز رابط إنجليزي، ثم نرجع العنوان العربي ونعيدها مسودة"""
    import time
    d = sb.blogger("/posts", status="draft", maxResults=50, fetchBodies="false")
    for p in d.get("items", []):
        title = p.get("title") or ""
        if p.get("url") and "blog-post" not in p["url"]:
            print("لها رابط إنجليزي مسبقًا:", title, p["url"], flush=True)
            continue
        slug = en_slug(title)
        if not slug:
            print("::warning::تعذر توليد رابط:", title, flush=True)
            continue
        try:
            sb.blogger(f"/posts/{p['id']}", "PATCH", {"title": slug})
            pub = sb.blogger(f"/posts/{p['id']}/publish", "POST")
            sb.blogger(f"/posts/{p['id']}", "PATCH", {"title": title})
            sb.blogger(f"/posts/{p['id']}/revert", "POST")
            print("مسودة برابط إنجليزي:", title, pub.get("url"), flush=True)
        except Exception as e:
            print("::warning::تعذر:", title, str(e)[:200], flush=True)
            try:
                sb.blogger(f"/posts/{p['id']}", "PATCH", {"title": title})
            except Exception:
                pass
        time.sleep(2)


def seed_important(n):
    """يضيف تصنيف «أخبار مهمة» لأهم n مقالات من آخر يومين (اختيار Gemini)"""
    import json
    import seo_poster as sp
    d = sb.blogger("/posts", status="live", maxResults=60, fetchBodies="false")
    items = d.get("items", [])[:60]
    lst = "\n".join(f"{i}: {p['title']}" for i, p in enumerate(items))
    raw = sb.claude(f"من قائمة عناوين أخبار كرة القدم التالية، اختر أهم {n} أخبار كبيرة يتكلم عنها الجمهور العربي "
                    "(انتقالات كبيرة، إقالات، نتائج قمم، أرقام قياسية، إصابات نجوم، أخبار منتخبات مهمة). "
                    'أعد JSON فقط بالشكل {"ids": [أرقام]}:\n' + lst, 300)
    ids = (sp.parse_json(raw) or {}).get("ids") or []
    for i in ids[:n]:
        try:
            p = items[int(i)]
        except Exception:
            continue
        labels = p.get("labels") or []
        if "أخبار مهمة" in labels:
            continue
        sb.blogger(f"/posts/{p['id']}", "PATCH", {"labels": labels + ["أخبار مهمة"]})
        print("أُضيف لأهم الأخبار:", p["title"], flush=True)


if __name__ == "__main__":
    main()
