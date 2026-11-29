#!/usr/bin/env python3
"""صيانة لمرة واحدة:
REVERT_URLS="url1 url2"  -> يرجّع المقالات المخالفة (مثل محتوى السيدات) إلى مسودة (قابل للتراجع، بدون حذف)
PROBE_LEAGUE=12          -> يطبع حالة الترتيب في API-Football لبطولة معينة
"""
import os
import urllib.parse
import sports_bot as sb


def post_by_url(url):
    path = urllib.parse.urlparse(url).path
    return sb.blogger("/posts/bypath", path=path)


def main():
    for url in (os.environ.get("REVERT_URLS") or "").split():
        try:
            p = post_by_url(url)
            sb.blogger(f"/posts/{p['id']}/revert", "POST")
            print("أُرجع إلى مسودة:", p.get("title"), url, flush=True)
        except Exception as e:
            print("::warning::تعذر إرجاع", url, str(e)[:300], flush=True)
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
