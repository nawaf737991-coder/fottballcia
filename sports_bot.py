#!/usr/bin/env python3
"""
بوت موقع رياضي على بلوقر (بدون مكتبات خارجية - بايثون فقط)

الأوضاع:
  python sports_bot.py results   -> مقال نتائج مباريات اليوم (يتحدث نفس المقال كل مرة)
  python sports_bot.py live      -> مقال "النتائج المباشرة" يتحدث لحظيًا
  python sports_bot.py news      -> متوقف: الخبر المختصر لا يستوفي سياسة المقال الأصلي

المتغيرات المطلوبة (Environment Variables):
  API_FOOTBALL_KEY      مفتاح API-Football (api-sports.io)
  ANTHROPIC_API_KEY     مفتاح Claude API
  BLOGGER_BLOG_ID       رقم مدونتك
  GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / GOOGLE_REFRESH_TOKEN   لصلاحية النشر على بلوقر
اختياري:
  جميع المقالات الجديدة مسودات دائمًا؛ متغيرات النشر القديمة لا تتجاوز السياسة.
  الحد المشترك 10 مسودات عادية في يوم الرياض؛ المقالات المهمة مستثناة من العدد فقط.
  جميع الأنواع تحتاج إلى 600 كلمة نثرية أصلية على الأقل وبقية فحوص الجودة.
"""
import hashlib
import html
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
import urllib.parse
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import editorial_policy as editorial

TZ = timezone(timedelta(hours=3))  # توقيت الرياض
STATE_FILE = "state.json"
CLAUDE_MODEL = "claude-sonnet-5-5"

# مصادر الأخبار (RSS) - عدّلها كما تحب
NEWS_FEEDS = [
    "https://feeds.bbci.co.uk/sport/football/rss.xml",
    "https://www.skysports.com/rss/12040",
    "https://www.theguardian.com/football/championsleague/rss",
    "https://www.skysports.com/rss/11095",
    "https://www.theguardian.com/football/rss",
    "https://feeds.bbci.co.uk/sport/football/european/rss.xml",
    "https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml",
]
MAX_NEWS_PER_RUN = 3

FINISHED = {"FT", "AET", "PEN"}
LIVE = {"1H", "HT", "2H", "ET", "BT", "P", "LIVE"}


# ---------- أدوات عامة ----------
def env(name, required=True):
    v = os.environ.get(name, "")
    if required and not v:
        sys.exit(f"المتغير {name} غير موجود")
    return v


class HTTPRequestError(RuntimeError):
    def __init__(self, status_code, host):
        self.status_code = status_code
        # Remote response bodies can include credentials; never include them.
        super().__init__(f"HTTP {status_code} من {host}")


def http(url, method="GET", headers=None, data=None, *, timeout=None):
    """Public HTTP helper: Blogger writes cannot bypass the shared boundary."""
    parsed = urllib.parse.urlsplit(url)
    match = re.fullmatch(r"/blogger/v3/blogs/([^/]+)(/.*)", parsed.path)
    if parsed.hostname in {"www.googleapis.com", "blogger.googleapis.com"} and match:
        params = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
        if method.upper() not in {"GET", "HEAD"}:
            # Guard before credentials, token refresh or any HTTP operation.
            editorial.guard_operation(match[2], method, data, params)
            if match[1] != env("BLOGGER_BLOG_ID"):
                raise editorial.PolicyError("Blogger write targets a different blog")
            return blogger(match[2], method, data, **params)
    if timeout is not None:
        return _http(url, method=method, headers=headers, data=data, timeout=timeout)
    return _http(url, method=method, headers=headers, data=data)


def _http(url, method="GET", headers=None, data=None, *, timeout=30):
    body = None
    headers = dict(headers or {})
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise HTTPRequestError(e.code, urllib.parse.urlparse(url).netloc) from None
    return json.loads(raw) if raw else {}


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------- API-Football ----------
def football(path, **params):
    q = urllib.parse.urlencode(params)
    data = http(
        f"https://v3.football.api-sports.io/{path}?{q}",
        headers={"x-apisports-key": env("API_FOOTBALL_KEY")},
    )
    return data.get("response", [])


def group_by_league(fixtures):
    groups = defaultdict(list)
    for fx in fixtures:
        key = f"{fx['league']['country']} - {fx['league']['name']}"
        groups[key].append(fx)
    return groups


def matches_table(fixtures, show_minute=False):
    out = []
    for league, items in sorted(group_by_league(fixtures).items()):
        out.append(f"<h3>{html.escape(league)}</h3>")
        out.append('<table border="1" cellpadding="6" style="border-collapse:collapse;width:100%;text-align:center">')
        for fx in items:
            h, a = fx["teams"]["home"]["name"], fx["teams"]["away"]["name"]
            gh, ga = fx["goals"]["home"], fx["goals"]["away"]
            score = f"{gh if gh is not None else '-'} : {ga if ga is not None else '-'}"
            status = fx["fixture"]["status"]
            extra = ""
            if show_minute:
                m = status.get("elapsed")
                extra = f"<td>{'استراحة' if status['short'] == 'HT' else (str(m) + chr(39) if m else '')}</td>"
            out.append(
                f"<tr><td>{html.escape(h)}</td><td><b>{score}</b></td>"
                f"<td>{html.escape(a)}</td>{extra}</tr>"
            )
        out.append("</table>")
    return "\n".join(out)


# ---------- Claude ----------
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "") or "gemini-3.5-flash-lite"


GEMINI_FALLBACK = "gemini-3.5-flash"
def _gemini_once(model, prompt, max_tokens, key):
    data = http(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        method="POST",
        headers={"x-goog-api-key": key},
        data={
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max(4096, max_tokens * 2), "temperature": 0.6},
        },
        timeout=120,
    )
    cands = data.get("candidates") or []
    if not cands:
        raise ValueError("Gemini لم يرجع نصًا: " + json.dumps(data, ensure_ascii=False)[:200])
    return "".join(p.get("text", "") for p in (cands[0].get("content") or {}).get("parts", []))
def gemini(prompt, max_tokens, key):
    """يعيد المحاولة عند الضغط المؤقت (503/500) أو حد الدقيقة (429)، ثم يجرب نموذجًا بديلًا"""
    models = [GEMINI_MODEL] + ([GEMINI_FALLBACK] if GEMINI_FALLBACK != GEMINI_MODEL else [])
    last = None
    for model in models:
        for wait in (0, 20, 60):
            if wait:
                time.sleep(wait)
            try:
                return _gemini_once(model, prompt, max_tokens, key)
            except RuntimeError as e:
                last = e
                msg = str(e)
                if "HTTP 503" in msg or "HTTP 500" in msg or "HTTP 429" in msg:
                    continue
                if "HTTP 404" in msg:
                    break
                raise
    raise last
def claude(prompt, max_tokens=900):
    """كاتب المقالات: يستخدم Gemini إذا وُجد GEMINI_API_KEY وإلا Claude"""
    gkey = os.environ.get("GEMINI_API_KEY", "").strip()
    if gkey:
        return gemini(prompt, max_tokens, gkey)
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip() and os.environ.get("CLAUDE_CLI"):
        # سيرفر فوتبولسيا: Claude المحلي بدل مفتاح API
        import subprocess
        r = subprocess.run([os.environ["CLAUDE_CLI"], "-p", prompt, "--output-format", "text"],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError("claude cli: " + (r.stderr or r.stdout)[-300:])
        return r.stdout.strip()
    data = http(
        "https://api.anthropic.com/v1/messages",
        method="POST",
        headers={"x-api-key": env("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"},
        data={
            "model": CLAUDE_MODEL,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        },
    )
    return "".join(b.get("text", "") for b in data.get("content", []))


# ---------- Blogger ----------
_token = {}


def blogger_token():
    if "t" not in _token:
        body = urllib.parse.urlencode({
            "client_id": env("GOOGLE_CLIENT_ID"),
            "client_secret": env("GOOGLE_CLIENT_SECRET"),
            "refresh_token": env("GOOGLE_REFRESH_TOKEN"),
            "grant_type": "refresh_token",
        }).encode()
        req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body)
        with urllib.request.urlopen(req, timeout=30) as r:
            _token["t"] = json.loads(r.read())["access_token"]
    return _token["t"]


def blogger(path, method="GET", data=None, *, article_kind="standard", **params):
    create = editorial.guard_operation(path, method, data, params)
    editorial.validate_article_kind(article_kind)
    if create:
        # Validate BEFORE even reading credentials or listing posts. Caller flags
        # (SEO_DRAFT=0, draft=False, isDraft=false, status=LIVE) cannot make it live.
        payload, query = editorial.prepare_new_post(data, params)
        return editorial.insert_draft(
            payload, query, blog_id=env("BLOGGER_BLOG_ID"), article_kind=article_kind,
            list_page=lambda **query: _blogger_request("/posts", **query),
            insert=lambda payload, query: _blogger_request("/posts", "POST", payload, **query),
        )
    return _blogger_request(path, method, data, **params)


def _blogger_request(path, method="GET", data=None, **params):
    """Private one-shot transport; only blogger()/editorial callbacks call this."""
    q = urllib.parse.urlencode(params)
    base = f"https://www.googleapis.com/blogger/v3/blogs/{env('BLOGGER_BLOG_ID')}"
    return _http(
        f"{base}{path}?{q}",
        method=method,
        headers={"Authorization": f"Bearer {blogger_token()}"},
        data=data,
    )


def editorial_budget(*, article_kind="standard"):
    """Higher engines: inspect remaining shared slots before expensive work.

    This is advisory; publish()/blogger() rechecks under a durable reservation.
    Standard drafts require proven creation bounds. Important kinds bypass only
    quota and report numeric infinity, not a JSON-safe budget. All kinds require
    complete API pagination. Persist the ledger in every writer workflow.
    """
    editorial.validate_article_kind(article_kind)
    return editorial.remaining_budget(
        lambda **query: _blogger_request("/posts", **query), blog_id=env("BLOGGER_BLOG_ID"),
        article_kind=article_kind)


def publish(title, content, labels, draft=True, *, description=None):
    # ``draft`` remains source-compatible only. It is intentionally ignored.
    editorial.validate_article({"title": title, "content": content, "labels": labels}, description=description)
    return blogger("/posts/", "POST", {"title": title, "content": content, "labels": labels},
                   isDraft="true")


def update(post_id, title, content):
    return blogger(f"/posts/{post_id}", "PATCH", {"title": title, "content": content})


# ---------- الأوضاع ----------
def run_results():
    state = load_state()
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    if today not in state.get("results_posts", {}):
        print("امتناع: مقال النتائج المختصر/الجدول وحده لا يستوفي 600 كلمة أصلية؛ لا مقال جديد.")
        return
    fixtures = [f for f in football("fixtures", date=today, timezone="Asia/Riyadh")
                if f["fixture"]["status"]["short"] in FINISHED]
    if not fixtures:
        print("ما فيه مباريات منتهية بعد")
        return

    summary_data = [
        f"{f['league']['name']}: {f['teams']['home']['name']} {f['goals']['home']}-{f['goals']['away']} {f['teams']['away']['name']}"
        for f in fixtures
    ]
    intro = claude(
        "اكتب مقدمة قصيرة (3 جمل كحد أقصى) بالعربي لمقال نتائج مباريات اليوم، "
        "اعتمد فقط على النتائج التالية ولا تضف أي معلومة أو لاعب أو حدث غير موجود فيها:\n"
        + "\n".join(summary_data),
        max_tokens=300,
    )
    content = f"<p>{html.escape(intro)}</p>\n{matches_table(fixtures)}"
    title = f"نتائج مباريات اليوم {today}"

    update(state["results_posts"][today], title, content)
    print("تم تحديث مقال النتائج الموجود دون تغيير حالة النشر")
    save_state(state)


def fetch_live():
    return [f for f in football("fixtures", live="all") if f["fixture"]["status"]["short"] in LIVE]


def run_live(fixtures=None):
    state = load_state()
    if not state.get("live_post"):
        print("امتناع: النتائج اللحظية ليست مقالًا أصليًا من 600 كلمة؛ لا مقال جديد.")
        return
    if fixtures is None:
        fixtures = fetch_live()
    now = datetime.now(TZ).strftime("%H:%M")
    if fixtures:
        body = matches_table(fixtures, show_minute=True)
    else:
        body = "<p>لا توجد مباريات جارية حاليًا.</p>"
    content = f"<p>آخر تحديث: {now} (بتوقيت الرياض)</p>\n{body}"
    title = "النتائج المباشرة للمباريات الآن"

    update(state["live_post"], title, content)
    save_state(state)
    print(f"تم التحديث ({len(fixtures)} مباراة جارية)")


def run_news():
    # An RSS headline/summary cannot substantiate 600 original words and verified
    # related-article links. Do not inflate it, invent facts, or spend LLM calls.
    print("امتناع: كاتب RSS المختصر متوقف؛ يلزم مقال موثق أصلي من 600 كلمة وروابط مقالات متحققة.")


# ---------- وضع السيرفر المستمر ----------
LIVE_JSON = "live.json"
PORT = int(os.environ.get("PORT", "8080"))


def live_payload(fixtures):
    return {
        "updated": datetime.now(TZ).isoformat(timespec="seconds"),
        "matches": [
            {
                "league": f"{f['league']['country']} - {f['league']['name']}",
                "home": f["teams"]["home"]["name"],
                "away": f["teams"]["away"]["name"],
                "hl": f["teams"]["home"].get("logo"),
                "al": f["teams"]["away"].get("logo"),
                "gh": f["goals"]["home"],
                "ga": f["goals"]["away"],
                "status": f["fixture"]["status"]["short"],
                "minute": f["fixture"]["status"].get("elapsed"),
            }
            for f in fixtures
        ],
    }


class LiveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            with open(LIVE_JSON, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            data = b'{"matches":[]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def run_loop():
    """يشتغل دائمًا: live.json كل LIVE_INTERVAL ثانية، مقال المباشر كل 5 دقايق،
    النتائج كل 15 دقيقة، الأخبار كل 3 ساعات."""
    threading.Thread(
        target=lambda: HTTPServer(("0.0.0.0", PORT), LiveHandler).serve_forever(), daemon=True
    ).start()
    interval = int(os.environ.get("LIVE_INTERVAL", "30"))
    last = {"post": 0, "results": 0, "news": 0}
    print(f"السيرفر يعمل على المنفذ {PORT}، التحديث كل {interval} ثانية")
    while True:
        now = time.time()
        try:
            fixtures = fetch_live()
            with open(LIVE_JSON + ".tmp", "w", encoding="utf-8") as f:
                json.dump(live_payload(fixtures), f, ensure_ascii=False)
            os.replace(LIVE_JSON + ".tmp", LIVE_JSON)
            if now - last["post"] >= 300:
                run_live(fixtures)
                last["post"] = now
        except Exception as e:
            print("خطأ في المباشر:", e)
        for name, every, fn in (("results", 900, run_results), ("news", 10800, run_news)):
            if now - last[name] >= every:
                try:
                    fn()
                except Exception as e:
                    print(f"خطأ في {name}:", e)
                last[name] = now
        time.sleep(interval)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    {"results": run_results, "live": run_live, "news": run_news, "loop": run_loop}.get(
        mode, lambda: sys.exit(__doc__)
    )()
