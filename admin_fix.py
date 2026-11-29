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


if __name__ == "__main__":
    main()
