"""Manual social copy from LIVE public Blogger posts; no publishing/API/LLM calls.

One bounded public-feed GET per render. Offline callers may pass the Blogger JSON
as ``feed``. Wording is deliberately extractive: facts come from the title and
complete editorial sentences, never from covers, schema, widgets or embeddings.
"""
import hashlib
import html
import json
import re
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from quality import is_women

SITE = "https://www.fottballcia.com"
MANUAL_URL = "https://nawaf737991-coder.github.io/fottballcia/tweets.html"
MAX_ARTICLES = 24
MAX_AGE_HOURS = 72
FEED_TIMEOUT = 10
MAX_FEED_BYTES = 10 * 1024 * 1024
# Only the owner's requested clubs. Plain Inter/Milan/Ahli need disambiguation.
CLUBS = (
    ("الهلال", ("الهلال", "al hilal", "al-hilal")),
    ("النصر", ("النصر", "al nassr", "al-nassr")),
    ("الاتحاد", ("الاتحاد", "al ittihad", "al-ittihad")),
    ("الأهلي السعودي", ("الأهلي", "اهلي جدة", "al ahli", "al-ahli")),
    ("القادسية", ("القادسية", "al qadisiyah", "al-qadisiyah")),
    ("ريال مدريد", ("ريال مدريد", "real madrid")),
    ("برشلونة", ("برشلونة", "barcelona", "barca")),
    ("أتلتيكو مدريد", ("أتلتيكو مدريد", "اتليتيكو مدريد", "atletico madrid", "atlético madrid")),
    ("مانشستر سيتي", ("مانشستر سيتي", "مان سيتي", "manchester city", "man city")),
    ("ليفربول", ("ليفربول", "liverpool")),
    ("أرسنال", ("أرسنال", "ارسنال", "آرسنال", "arsenal")),
    ("مانشستر يونايتد", ("مانشستر يونايتد", "manchester united", "man utd", "man united")),
    ("تشيلسي", ("تشيلسي", "chelsea")),
    ("توتنهام", ("توتنهام", "tottenham", "spurs")),
    ("نيوكاسل يونايتد", ("نيوكاسل", "newcastle")),
    ("إنتر", ("إنتر", "انتر", "inter")),
    ("ميلان", ("ميلان", "ac milan")),
    ("يوفنتوس", ("يوفنتوس", "juventus", "juve")),
    ("نابولي", ("نابولي", "napoli")),
    ("روما", ("روما", "as roma", "roma")),
    ("بايرن ميونخ", ("بايرن", "bayern")),
    ("بوروسيا دورتموند", ("دورتموند", "dortmund")),
    ("باريس سان جيرمان", ("باريس سان جيرمان", "باريس سان جرمان", "paris saint germain", "paris saint-germain", "psg")),
)
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
BOILERPLATE = re.compile(
    r"^(?:بقلم|آخر تحديث|اخر تحديث|نشر في|المصدر|المصادر|حقوق الصورة|الصورة\s*[:：]|"
    r"صورة توضيحية|صورة أرشيفية|تابع مستجدات|تابع المزيد|اقرأ أيضا|اقرأ أيضًا|"
    r"مركز المباراة|ترتيب الدوري|مباريات اليوم)", re.I)
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
SKIP_TAGS = {"script", "style", "nav", "header", "footer", "aside", "form", "button", "svg", "iframe", "embed", "object", "video", "audio", "table", "ul", "ol", "figure", "figcaption", "small"}
SKIP_MARKER = re.compile(r"(?:^|[\s_-])(?:cover|credit|caption|widget|related|embed|schema|banner|byline|author|nav|toc|share|source)(?:$|[\s_-])", re.I)


def normalize(text):
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = text.translate(str.maketrans("أإآى", "اااي")).replace("ـ", "")
    text = re.sub(r"[\u064b-\u065f\u0670]", "", text)
    return " ".join(re.findall(r"[^\W_]+", text, re.UNICODE))


def clean_text(text):
    # Strip URLs/bidi controls; one canonical article link is appended separately.
    text = URL_RE.sub("", html.unescape(text or ""))
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def https_url(value, *, article=False):
    """No executable schemes, credentials, alternate hosts or URL variants."""
    try:
        value = (value or "").strip()
        if value.startswith("/") and not value.startswith("//"):
            value = SITE + value
        if value.startswith("//"):
            value = "https:" + value
        p = urllib.parse.urlsplit(value)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            return ""
        if p.port not in (None, 80, 443) or re.search(r"[\s<>\"'\\]", value):
            return ""
        host = p.hostname.lower()
        if article:
            if host not in ("www.fottballcia.com", "fottballcia.com"):
                return ""
            path = urllib.parse.unquote(p.path)
            if not re.fullmatch(r"/\d{4}/\d{2}/[^/]+\.html", path):
                return ""
            return SITE + urllib.parse.quote(path, safe="/-._~")
        return urllib.parse.urlunsplit(("https", p.netloc, p.path, p.query, ""))
    except (ValueError, TypeError):
        return ""


class ArticleParser(HTMLParser):
    """Keep real paragraph text and only an image inside the current cover."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.paragraphs = []
        self.text = []
        self.current = None
        self.links = 0
        self.cover = ""
        self.cover_alt = ""

    def finish_paragraph(self):
        if self.current is not None:
            text = clean_text("".join(self.current))
            if text and not BOILERPLATE.search(text) and self.links < len(text) * .6:
                self.paragraphs.append(text)
        self.current = None
        self.links = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        marker = " ".join((a.get("class") or "", a.get("id") or ""))
        cover = bool(a.get("data-cover")) or "post-cover" in marker.split()
        in_cover = cover or bool(self.stack and self.stack[-1][2])
        if tag == "img" and in_cover and not self.cover:
            self.cover = https_url(a.get("src"))
            self.cover_alt = clean_text(a.get("alt") or "غلاف المقال")
        skip = bool(self.stack and self.stack[-1][1]) or in_cover or tag in SKIP_TAGS or bool(SKIP_MARKER.search(marker))
        skip = skip or "hidden" in a or a.get("aria-hidden") == "true"
        skip = skip or bool(re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", a.get("style") or "", re.I))
        if tag == "p":
            self.finish_paragraph()
            if not skip:
                self.current = []
        if tag == "br" and self.current is not None and not skip:
            self.current.append(" ")
        if tag not in VOID:
            self.stack.append((tag, skip, in_cover))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "p":
            self.finish_paragraph()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if not (self.stack and self.stack[-1][1]):
            self.text.append(data)
            if self.current is not None:
                self.current.append(data)
                if any(x[0] == "a" for x in self.stack):
                    self.links += len(data)


def parse_article(content):
    parser = ArticleParser()
    parser.feed(content or "")
    parser.finish_paragraph()
    # Blogger may expose a plain-text summary instead of HTML.
    if not parser.paragraphs and not re.search(r"<\w", content or ""):
        text = clean_text(content)
        if text and not BOILERPLATE.search(text):
            parser.paragraphs = [text]
    return parser


def clubs_in(text):
    t = normalize(text)
    found = []
    for club, aliases in CLUBS:
        scan = t
        if club == "الاتحاد":
            scan = re.sub(r"الاتحاد (?:الاسباني|الانجليزي|الاوروبي|الافريقي|الدولي|السعودي لكرة القدم)", "", scan)
        elif club == "الأهلي السعودي" and re.search(r"الاهلي (?:المصري|القاهري)|شباب الاهلي", scan):
            scan = re.sub(r"شباب الاهلي|الاهلي (?:المصري|القاهري)", "", scan)
        elif club == "نيوكاسل يونايتد":
            scan = re.sub(r"نيوكاسل (?:جتس|جيتس)|newcastle jets", "", scan)
        elif club == "إنتر":
            scan = re.sub(r"انتر ميامي|inter miami", "", scan)
        elif club == "ميلان":
            scan = re.sub(r"انتر ميلان|inter milan", "", scan)
        if any(re.search(r"(?<!\w)" + re.escape(normalize(alias)) + r"(?!\w)", scan) for alias in aliases):
            found.append(club)
    return found


def fetch_feed(now=None):
    """Public read only, one request, no retries/per-card requests or credentials."""
    now = now or datetime.now(timezone.utc)
    query = urllib.parse.urlencode({"alt": "json", "max-results": 150, "orderby": "published",
                                    "published-min": (now - timedelta(hours=MAX_AGE_HOURS)).isoformat()})
    req = urllib.request.Request(SITE + "/feeds/posts/default?" + query,
                                 headers={"User-Agent": "Footballcia-manual-ready/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=FEED_TIMEOUT) as response:
            raw = response.read(MAX_FEED_BYTES + 1)
        if len(raw) > MAX_FEED_BYTES:
            return {}
        return json.loads(raw)
    except Exception:
        # The established match cards must remain available during feed outages.
        return {}


def weighted_length(text):
    """X weights: each URL=23; non-Latin wide characters conservatively count 2.

    ZWJ emoji are deliberately overcounted, never undercounted. Generated copy has
    no decorative emoji. NFC follows X's normalization for combining characters.
    """
    text = unicodedata.normalize("NFC", text)
    total = 0
    end = 0
    for match in URL_RE.finditer(text):
        total += _text_weight(text[end:match.start()]) + 23
        end = match.end()
    return total + _text_weight(text[end:])


def _text_weight(text):
    return sum(1 if ord(c) <= 0x10FF or 0x2000 <= ord(c) <= 0x200D or 0x2010 <= ord(c) <= 0x201F or 0x2032 <= ord(c) <= 0x2037 else 2 for c in text)


def shorten(text, budget):
    if weighted_length(text) <= budget:
        return text
    kept = []
    for word in text.split():
        candidate = " ".join(kept + [word])
        if weighted_length(candidate + "…") > budget:
            break
        kept.append(word)
    return " ".join(kept).rstrip("،؛:.- ") + "…" if kept else ""


def engagement_question(title, clubs, paragraphs):
    """Questions are opinions about the source, not predictions or new claims."""
    t = normalize(title)
    subject = clubs[0] if clubs else "الفريق"
    if re.search(r"اصاب|تاهيل|غياب", t):
        choices = (f"كيف ترى تعامل {subject} مع الغياب المذكور؟", "ما أبرز نقطة لفتتك في تفاصيل الإصابة الواردة بالمقال؟")
    elif re.search(r"جائزة|افضل حارس|تتويج|يتوج", t):
        choices = ("ما أبرز ما لفتك في هذا التتويج؟", "أي تفصيل في هذا الإنجاز يستحق تسليط الضوء عليه؟")
    elif re.search(r"طرد|استئناف|الحكام|تحكيم|عقوب", t):
        choices = ("كيف تقيّم القرار المذكور في الخبر؟", "ما رأيك في التفاصيل التحكيمية الواردة بالمقال؟")
    elif re.search(r"يفوز|فوز|تعادل|يخسر|نتيجة وملخص|خسارة", t):
        choices = ("ما أبرز نقطة في النتيجة وتفاصيلها بالنسبة لك؟", f"كيف تقيّم أداء {subject} في هذه المباراة؟" if clubs else "ما أكثر تفصيل لفتك في تقرير المباراة؟")
    elif re.search(r"عقد|انتقال|ميزانية|تعاقد|تقارير", t):
        choices = ("كيف تقرأ ما ورد في هذه التقارير؟", "أي تفصيل في الخبر يستحق المتابعة برأيك؟")
    elif re.search(r"يكشف|تصريح|يطالب|قال|كواليس", t):
        choices = ("ما رأيك في التصريحات الواردة بالمقال؟", "أي نقطة في هذه التصريحات تستحق النقاش؟")
    else:
        choices = ("أي تفصيل في هذا الخبر لفت انتباهك؟", "ما النقطة الأهم في المقال من وجهة نظرك؟", "ما قراءتك لما ورد في هذا الخبر؟")
    index = int(hashlib.sha256(title.encode()).hexdigest()[:8], 16) % len(choices)
    return choices[index]


def make_copy(title, paragraphs, url, clubs):
    question = engagement_question(title, clubs, paragraphs)
    # Never remove attribution from the headline (e.g. "تقارير:"). Add only
    # complete source sentences that fit; don't turn speculation into certainty.
    headline = shorten(title, 255)
    summary = headline
    sentences = []
    for paragraph_index, paragraph in enumerate(paragraphs[:4]):
        for sentence in re.split(r"(?<=[.!؟!?])\s+", paragraph):
            if normalize(sentence) == normalize(title) or len(sentence) < 30:
                continue
            if re.search(r"القائمة المعتمدة|تتجه أنظار|تتجه الانظار|مرتقبة|القادمة|قادمة|Regular Season", sentence):
                continue
            candidate = headline + "\n" + sentence
            if weighted_length(candidate + "\n" + url) <= 280:
                # Prefer actual outcomes, concrete detail and attribution over
                # generic venue/setup prose, while retaining source wording.
                detail = 5 * bool(re.search(r"بنتيجة|انتهت|ثلاث مرات|ثلاثة|هدفين|أسبوعين|اسبوعين|برنامج|وفق|بحسب", sentence))
                detail += 2 * bool(re.search(r"أعلن|أكد|ذكرت|كشفت|رفض", sentence))
                sentences.append((detail + 4 - paragraph_index, -len(sentences), candidate))
    if sentences:
        summary = max(sentences)[2]
    discussion = shorten(title, 280 - 23 - 3 - weighted_length(question)) + "\n\n" + question
    variants = list(dict.fromkeys((summary + "\n" + url, discussion + "\n" + url)))
    # TikTok is copy only. No generated-video, highlights or footage claims.
    caption = summary + "\n\n" + question + "\nالتفاصيل في المقال:\n" + url
    return variants[:2], question, caption


def build_cards(feed=None, *, now=None, limit=MAX_ARTICLES):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    data = fetch_feed(now) if feed is None else feed
    entries = data.get("feed", {}).get("entry", []) if isinstance(data, dict) else []
    candidates = []
    for e in entries if isinstance(entries, list) else []:
        try:
            status = str(e.get("status", "LIVE")).upper()
            if status not in ("LIVE", "PUBLISHED") or e.get("draft") or e.get("app$control", {}).get("app$draft", {}).get("$t", "no").lower() == "yes":
                continue
            published = datetime.fromisoformat(e["published"]["$t"].replace("Z", "+00:00"))
            if published.tzinfo is None or not timedelta(0) <= now - published <= timedelta(hours=MAX_AGE_HOURS):
                continue
            url = next((https_url(x.get("href"), article=True) for x in e.get("link", []) if x.get("rel") == "alternate"), "")
            title = clean_text(" ".join(parse_article(e.get("title", {}).get("$t", "")).text))
            labels = [x.get("term", "") for x in e.get("category", [])]
            if not url or not normalize(title):
                continue
            if any(x in labels for x in ("صفحات المباريات", "ما قبل المباريات", "مباريات الفرق")) or re.search(r"لحظة بلحظة|الأحداث مباشرة|مباشر|موعد مباراة|القنوات الناقلة|التشكيلة المتوقعة", title):
                continue
            parsed = parse_article(e.get("content", e.get("summary", {})).get("$t", ""))
            paragraphs = list(dict.fromkeys(parsed.paragraphs))
            if is_women(title, " ".join(labels), " ".join(parsed.text)):
                continue
            # Labels may refer to other clubs; editorial title/intro take precedence.
            clubs = clubs_in(title)
            clubs += [c for c in clubs_in(" ".join(paragraphs[:2]) + " " + " ".join(labels)) if c not in clubs]
            variants, question, caption = make_copy(title, paragraphs, url, clubs)
            candidates.append({"url": url, "title": title, "published": published.isoformat(),
                               "clubs": clubs, "image": parsed.cover, "image_alt": parsed.cover_alt,
                               "variants": variants, "question": question, "tiktok_caption": caption})
        except (KeyError, TypeError, ValueError, AttributeError):
            continue  # One malformed entry must not hide the remaining live posts.
    candidates.sort(key=lambda c: (bool(c["clubs"]), datetime.fromisoformat(c["published"])), reverse=True)
    seen_urls, seen_titles, selected = set(), set(), []
    for card in candidates:
        key = normalize(card["title"])
        if card["url"] in seen_urls or key in seen_titles:
            continue
        seen_urls.add(card["url"])
        seen_titles.add(key)
        selected.append(card)
        if len(selected) >= max(0, min(int(limit), MAX_ARTICLES)):
            break
    return selected if limit > 0 else []


def render_section(feed=None, *, now=None):
    """An isolated additive section; empty string restores the exact old page."""
    try:
        cards = build_cards(feed, now=now)
        if not cards:
            return ""
        esc = html.escape
        rendered = []
        for card in cards:
            date = datetime.fromisoformat(card["published"]).astimezone(ZoneInfo("Asia/Riyadh")).strftime("%Y-%m-%d %H:%M")
            parts = ['<article class="c social-news" data-social-article="' + esc(card["url"]) + '">',
                     '<h3>' + esc(card["title"]) + '</h3>',
                     '<div class="t">خبر منشور · <time datetime="' + esc(card["published"]) + '">' + date + '</time> بتوقيت السعودية</div>']
            if card["image"]:
                parts.append('<img src="' + esc(card["image"]) + '" alt="' + esc(card["image_alt"]) + '" loading="lazy">')
            if card["clubs"]:
                parts.append('<p class="t">' + esc(" · ".join(card["clubs"])) + '</p>')
            for i, text in enumerate(card["variants"]):
                intent = "https://x.com/intent/tweet?" + urllib.parse.urlencode({"text": text})
                parts.append('<h4>' + ("نص خبري جاهز" if i == 0 else "بديل للنقاش — اختر صيغة واحدة") + '</h4><pre>' + esc(text) + '</pre>'
                             '<button type="button" class="btn social-copy" data-copy="' + esc(text) + '">نسخ نص X</button>'
                             '<a class="btn alt" href="' + esc(intent) + '" target="_blank" rel="noopener noreferrer">فتح محرر X — نشر يدوي</a>')
            parts.append('<details><summary>وصف TikTok جاهز للنسخ (نص فقط)</summary><pre>' + esc(card["tiktok_caption"]) + '</pre>'
                         '<button type="button" class="btn social-copy" data-copy="' + esc(card["tiktok_caption"]) + '">نسخ وصف TikTok</button></details>'
                         '<a class="lnk" href="' + esc(card["url"]) + '" target="_blank" rel="noopener noreferrer">المصدر: مقال Footballcia</a></article>')
            rendered.append("".join(parts))
        return ('<section id="social-ready" aria-labelledby="social-ready-title">'
                '<style>#social-ready h2{font-size:21px;margin:12px 0 6px}#social-ready h3{font-size:18px;margin:0 0 6px}'
                '#social-ready h4{font-size:14px;margin:12px 0 6px}#social-ready>p{font-size:13px;line-height:1.8;color:#5b6b80}'
                '#social-ready .alt{margin-bottom:8px}#social-ready details{border-top:1px dashed #d5dbe3;margin-top:12px;padding-top:10px}'
                '#social-ready summary{cursor:pointer;font-weight:700;margin-bottom:10px}</style>'
                '<h2 id="social-ready-title">منشورات الأندية والأخبار</h2>'
                '<p>أخبار منشورة خلال آخر 72 ساعة، مع أولوية للأندية التي تتابعها. اختر صيغة واحدة لكل مقال؛ البدائل ليست دعوة لتكرار النشر. '
                'النسخ وفتح المحرر يدويان؛ لا نشر تلقائي، ولا فيديو مولّد. صورة كل بطاقة هي غلاف مقالها الحالي.</p>'
                + "".join(rendered) +
                '<script>(function(){document.querySelectorAll("#social-ready .social-copy").forEach(function(b){'
                'b.addEventListener("click",async function(){try{await navigator.clipboard.writeText(b.dataset.copy);'
                'var old=b.textContent;b.textContent="تم النسخ";setTimeout(function(){b.textContent=old},1800)}'
                'catch(e){window.prompt("انسخ النص",b.dataset.copy)}})})})();</script></section>')
    except Exception:
        return ""
