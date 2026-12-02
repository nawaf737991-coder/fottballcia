import json, os
import sports_bot as sb
IMG = "https://nawaf737991-coder.github.io/fottballcia/img/pages/match-center-footballcia-v1.jpg"
CONTENT = (f'<div class="separator" style="text-align:center;margin:0 0 12px"><img src="{IMG}" alt="مركز المباراة - Footballcia" width="1200" height="630" style="width:100%;max-width:820px;height:auto;border-radius:12px"></div>\n'
           '<div id="mc-root" dir="rtl">جاري تحميل مركز المباراة...</div>\n'
           '<noscript>تابع تفاصيل أي مباراة لحظة بلحظة: التشكيلة، الأهداف، الإحصائيات والنتيجة المباشرة. اختر مباراتك من صفحة '
           '<a href="https://www.fottballcia.com/p/matches-today.html">مباريات اليوم ونتائجها مباشرة</a>.</noscript>\n'
           '<script src="https://nawaf737991-coder.github.io/fottballcia/match.js?v=7"></script>')
pages = sb.blogger("/pages", "GET", None, status="live", maxResults=50).get("items", [])
for p in pages:
    if p.get("url", "").endswith("/p/match.html"):
        sb.blogger(f"/pages/{p['id']}", "PATCH", {"content": CONTENT})
        print("تم تحديث:", p["url"]); break
else:
    p = sb.blogger("/pages", "POST", {"title": "match", "content": CONTENT})
    sb.blogger(f"/pages/{p['id']}", "PATCH", {"title": "مركز المباراة"})
    print("أُنشئت:", p.get("url"))
