"""Fail-closed Asian Cup auto-resume gate; no publishing or scheduler side effects.

Contract: review_manifest(manifest, state, football, now=None, fetcher=None)
returns a deep copy, and mutates only state['asia_watch']. Persist state in the
owning workflow to enforce at most one review per Asia/Riyadh calendar day.
football is the injected API-Football callable. Optional fetcher(url) returns
bytes or FetchResult(body, final_url); an injected fetcher must not follow unsafe
redirects itself. The default transport rejects them BEFORE making a request.
Install pypdf in the workflow: missing/unreadable PDFs never unlock publication.
"""
from __future__ import annotations

import copy
import hashlib
import html
import io
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Riyadh")
HOME = "https://www.the-afc.com/en/national/afc_asian_cup/home.html"
KNOWN_STALE_URL = (
    "https://assets.the-afc.com/2027_AFC_Asian_Cup/"
    "AFC-Asian-Cup-Saudi-Arabia-2027™_Match-Schedule__caa-26-Oct-2026.pdf"
)
API_SOURCE = "https://www.api-football.com/"
SITE = "https://www.fottballcia.com"
KEY = "asian-cup-schedule"
SLUG = "asian-cup-2027-schedule"
START, END = "2027-12-23", "2028-01-21"
WINDOW_STATUS = "afc_announced_fifa_approval_not_confirmed"
MAX_PDF_BYTES = 8 * 1024 * 1024
MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_PDFS = 8


@dataclass(frozen=True)
class FetchResult:
    body: bytes
    url: str


class ReviewBlocked(ValueError):
    def __init__(self, reason, source_url=HOME, status="pending"):
        super().__init__(reason)
        self.reason, self.source_url, self.status = reason, source_url, status


def _url(value):
    """Canonicalize Unicode URL paths for urllib, without broadening hosts."""
    if not isinstance(value, str) or re.search(r"[\x00-\x20\x7f\\]", value):
        raise ValueError("Unsafe URL")
    p = urlsplit(html.unescape(value))
    path = unquote(p.path)
    if re.search(r"[\x00-\x1f\x7f\\]", path) or any(x in {".", ".."} for x in path.split("/")):
        raise ValueError("Unsafe URL path")
    if p.scheme != "https" or p.netloc not in {"www.the-afc.com", "assets.the-afc.com"}:
        raise ValueError("Non-allowlisted official URL")
    return urlunsplit((p.scheme, p.netloc, quote(path, safe="/!$&'()*+,;=:@-._~"), p.query, ""))


def _allowed(value, kind):
    try:
        p = urlsplit(_url(value))
        path = unquote(p.path)
        if kind == "pdf":
            return (p.netloc == "assets.the-afc.com"
                    and path.startswith("/2027_AFC_Asian_Cup/")
                    and path.lower().endswith(".pdf")
                    and "schedule" in path.rsplit("/", 1)[-1].lower()
                    and path != unquote(urlsplit(KNOWN_STALE_URL).path))
        return p.netloc == "www.the-afc.com" and (
            path == urlsplit(HOME).path or (
                path.startswith("/en/national/afc_asian_cup.html/news/")
                and len(path.rsplit("/", 1)[-1]) > 0))
    except (TypeError, ValueError):
        return False


class _OfficialRedirects(HTTPRedirectHandler):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        if not _allowed(target, self.kind):
            raise ReviewBlocked("Blocked non-allowlisted or stale redirect", req.full_url, "source_unavailable")
        return super().redirect_request(req, fp, code, msg, headers, _url(target))


def _fetch(url):
    kind = "pdf" if urlsplit(url).netloc == "assets.the-afc.com" else "html"
    limit = MAX_PDF_BYTES if kind == "pdf" else MAX_HTML_BYTES
    if not _allowed(url, kind):
        raise ReviewBlocked("Source URL is not allowlisted", url)
    request = Request(_url(url), headers={"User-Agent": "Footballcia-Official-Schedule-Watch/1.0"})
    with build_opener(_OfficialRedirects(kind)).open(request, timeout=25) as response:
        final_url = response.geturl()
        if not _allowed(final_url, kind):
            raise ReviewBlocked("Source redirect is not allowlisted", url, "source_unavailable")
        length = response.headers.get("Content-Length", "")
        if length.isdigit() and int(length) > limit:
            raise ReviewBlocked("Official source exceeds size limit", url)
        body = response.read(limit + 1)
    return FetchResult(body, final_url)


def _read(url, kind, fetcher):
    if not _allowed(url, kind):
        raise ReviewBlocked("Source URL is not allowlisted or is the known stale PDF", url)
    canonical = _url(url)
    result = fetcher(canonical)
    if isinstance(result, FetchResult):
        body, final_url = result.body, result.url
    else:
        body, final_url = result, canonical
    if not _allowed(final_url, kind):
        raise ReviewBlocked("Blocked non-allowlisted or stale redirect", url, "source_unavailable")
    limit = MAX_PDF_BYTES if kind == "pdf" else MAX_HTML_BYTES
    if not isinstance(body, bytes) or not body or len(body) > limit:
        raise ReviewBlocked("Empty, invalid or oversized official source", url)
    return body, _url(final_url)


class _Anchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.current = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            a = dict(attrs)
            self.current = [a.get("href", ""), a.get("title", "")]

    def handle_data(self, text):
        if self.current is not None:
            self.current[1] += " " + text

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            self.links.append(tuple(self.current))
            self.current = None


def _links(body, base):
    text = body.decode("utf-8", errors="replace")
    # The AFC SSR stores article bodies as JSON-escaped HTML (not visible anchors).
    for _ in range(3):
        text = re.sub(r"\\u(003[cCeE]|0026|002[fF]|0022)",
                      lambda m: chr(int(m.group(1), 16)), text)
        text = text.replace(r"\/", "/").replace(r'\"', '"')
    parser = _Anchors()
    parser.feed(html.unescape(text))
    raw = [(x, "") for x in re.findall(r'https://assets\.the-afc\.com/[^\s<>"\\]+', text)]
    found, seen = [], set()
    for href, label in parser.links + raw:
        try:
            url = _url(urljoin(base, href))
        except ValueError:
            continue
        if url not in seen:
            seen.add(url)
            found.append((url, label))
    return found


def _pdf_text(body):
    if not body.startswith(b"%PDF-"):
        raise ReviewBlocked("Official schedule download is not a PDF")
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ReviewBlocked("PDF validation unavailable: install pypdf in the workflow") from exc
    try:
        reader = PdfReader(io.BytesIO(body), strict=True)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 80:
            raise ValueError("Encrypted or excessive-page PDF")
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        raise ReviewBlocked("Official schedule PDF could not be parsed") from exc


def _current_window(text):
    text = unicodedata.normalize("NFKC", text).lower()
    text = "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)
    raw_text = text
    text = re.sub(r"[\s,،.\-–—/]+", " ", text)
    # Fail closed on an old schedule plus a new-window cover note. Historical
    # January 2027 fixture dates must not silently become the revised schedule.
    old_day = r"(?:0?[1-9]|[12]\d|3[01])"
    old_january = (rf"\b{old_day} (?:jan(?:uary)?|يناير) 2027\b",
                   rf"\b(?:jan(?:uary)?|يناير) {old_day} 2027\b",
                   rf"\b{old_day} 0?1 2027\b",
                   rf"\b0?1 {old_day} 2027\b")
    if (any(re.search(pattern, text) for pattern in old_january)
            or re.search(rf"\b2027[-/.]0?1[-/.]{old_day}\b", raw_text)):
        return False
    first = (r"\b23 (?:dec(?:ember)?|ديسمبر) 2027\b", r"\b(?:dec(?:ember)?|ديسمبر) 23 2027\b",
             r"\b2027 12 23\b", r"\b23 12 2027\b", r"\b12 23 2027\b")
    last = (r"\b21 (?:jan(?:uary)?|يناير) 2028\b", r"\b(?:jan(?:uary)?|يناير) 21 2028\b",
            r"\b2028 0?1 21\b", r"\b21 0?1 2028\b", r"\b0?1 21 2028\b")
    # A rescheduling news notice is not a full match schedule.
    schedule = bool(re.search(r"match\s+schedule|schedule\s+of\s+matches|جدول\s+المباريات", text))
    competition = bool(re.search(r"asian\s+cup|كأس\s+آسيا", text)) and "2027" in text
    return schedule and competition and any(re.search(p, text) for p in first) and any(re.search(p, text) for p in last)


def _official_revision(fetcher):
    home, final_home = _read(HOME, "html", fetcher)
    links = _links(home, final_home)
    articles = [u for u, label in links if u != _url(HOME) and _allowed(u, "html")
                and re.search(r"schedule|fixture|match|date|reschedul|important.update|جدول|موعد", u + " " + label, re.I)][:3]
    tried, last_error = set(), None

    def candidates(page_links):
        nonlocal last_error
        for url, _ in page_links:
            if not _allowed(url, "pdf") or url in tried or len(tried) >= MAX_PDFS:
                continue
            tried.add(url)
            try:
                body, final_url = _read(url, "pdf", fetcher)
                if not _current_window(_pdf_text(body)):
                    raise ReviewBlocked("PDF does not contain the revised full-schedule window", final_url)
                return final_url, hashlib.sha256(body).hexdigest()
            except ReviewBlocked as exc:
                last_error = ReviewBlocked(exc.reason, url, exc.status)
            except Exception:
                last_error = ReviewBlocked("Official PDF source unavailable", url, "source_unavailable")
        return None

    result = candidates(links)
    if result:
        return result
    for article in articles:
        try:
            body, final_url = _read(article, "html", fetcher)
            result = candidates(_links(body, final_url))
            if result:
                return result
        except ReviewBlocked as exc:
            last_error = exc
        except Exception:
            last_error = ReviewBlocked("Official schedule news source unavailable", article, "source_unavailable")
    raise last_error or ReviewBlocked("No revised official schedule PDF is available; known October PDF remains blocked")


def _fixtures(data):
    if not isinstance(data, list) or len(data) != 51:
        raise ReviewBlocked("API must supply exactly 51 current fixtures")
    rows, ids = [], set()
    try:
        for item in data:
            fixture, league = item["fixture"], item["league"]
            fid = fixture["id"]
            when = datetime.fromisoformat(fixture["date"].replace("Z", "+00:00"))
            if when.tzinfo is None or when.utcoffset() is None:
                raise ValueError("Missing timezone")
            when = when.astimezone(TZ)
            stage = league["round"]
            names = []
            for side in ("home", "away"):
                team = item["teams"][side]
                name = team["name"]
                if type(team["id"]) is not int or team["id"] <= 0 or not isinstance(name, str) or not name.strip():
                    raise ValueError("Missing sourced team")
                if re.search(r"\b(?:TBD|TBA|Unknown)\b", name, re.I):
                    raise ValueError("Unknown team")
                names.append(name.strip())
            if (type(fid) is not int or fid <= 0 or fid in ids
                    or type(league["id"]) is not int or league["id"] != 7
                    or type(league["season"]) is not int or league["season"] != 2027
                    or not START <= when.date().isoformat() <= END
                    or not isinstance(stage, str) or not stage.strip()):
                raise ValueError("Invalid identity, stage or revised kickoff")
            ids.add(fid)
            rows.append(dict(id=fid, date=when.isoformat(), home=names[0], away=names[1], stage=stage.strip()))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise ReviewBlocked("API fixtures are stale, incomplete or fail the revised-window validation") from exc
    return sorted(rows, key=lambda x: (x["date"], x["id"]))


def _entry(rows, source_url, verified_at):
    e = html.escape
    table = []
    for row in rows:
        when = datetime.fromisoformat(row["date"])
        table.append(f'<tr><td>{when:%Y-%m-%d}</td><td>{when:%H:%M}</td>'
                     f'<td>{e(row["home"])} — {e(row["away"])}</td><td>{e(row["stage"])}</td>'
                     f'<td><a href="{SITE}/p/match.html?id={row["id"]}">مركز المباراة</a></td></tr>')
    body = (
        '<h2>جدول كأس آسيا 2027 وفق المواعيد المعدلة</h2>'
        '<p>النافذة المعدلة: من 23 ديسمبر 2027 إلى 21 يناير 2028. '
        'موافقة FIFA على التعديل لم تُؤكد في هذا التحقق؛ وجود جدول محدث لا يثبت الموافقة النهائية.</p>'
        f'<p>المرجع: <a href="{e(source_url, quote=True)}" rel="noopener">جدول الاتحاد الآسيوي المحدث (PDF)</a>. '
        'المواعيد والمنتخبات والأدوار في الصفوف التالية من API-Football، وليست نتيجة مطابقة كل صف مع ملف PDF.</p>'
        '<h2>مواعيد المباريات بتوقيت السعودية</h2><p>جميع الأوقات بتوقيت الرياض (UTC+3). عدد المباريات: 51.</p>'
        '<table><thead><tr><th>التاريخ</th><th>الوقت</th><th>المباراة</th><th>الدور</th><th>المتابعة</th></tr></thead><tbody>'
        + ''.join(table) + '</tbody></table>'
    )
    return dict(key=KEY, slug=SLUG, kind="page", topic_id=1,
                title="جدول كأس آسيا 2027: مواعيد المباريات بتوقيت السعودية",
                description="جدول 51 مباراة في كأس آسيا 2027 بالنافذة المعدلة من ديسمبر 2027 إلى يناير 2028، بتوقيت السعودية، مع مرجع الاتحاد الآسيوي وبيانات API-Football.",
                publication_ready=True, html=body, verified_at=verified_at,
                sources=[dict(url=source_url, title="الاتحاد الآسيوي — ملف جدول المباريات المعدل", verified_at=verified_at),
                         dict(url=API_SOURCE, title="API-Football — مواعيد المباريات والمنتخبات والأدوار", verified_at=verified_at)])


def _activate(plan, watch):
    entry = copy.deepcopy(watch["snapshot"])
    # Replace this identity rather than appending duplicates across workflow runs.
    plan["pages"] = [p for p in plan.get("pages", [])
                     if p.get("key") != KEY and p.get("slug") != SLUG] + [entry]
    plan["settings"].update(asian_cup_enabled=True, asia_schedule_key=KEY,
                            asian_cup_window=dict(start=START, end=END, status=WINDOW_STATUS,
                                                  source_url=watch["source_url"]))
    return plan


def review_manifest(manifest, state, football, now=None, fetcher=None):
    """Review once per Riyadh day. Errors leave Roshn work running and Asia off.

    Only a verified result from *today* may be replayed; every later calendar
    day rechecks official evidence AND API fixtures, never yesterday's snapshot.
    verified_at remains stable while the official PDF bytes and API rows do.
    """
    plan = copy.deepcopy(manifest)
    plan.setdefault("settings", {})["asian_cup_enabled"] = False
    old = state.get("asia_watch") or {}
    if not isinstance(old, dict):
        old = {}
    watch = dict(status="pending", reason="Review not completed", source_url=HOME)
    try:
        clock = now or datetime.now(TZ)
        if clock.tzinfo is None or clock.utcoffset() is None:
            raise ReviewBlocked("Review clock must include a timezone")
        day = clock.astimezone(TZ).date().isoformat()
        if old.get("checked_day") == day:
            if old.get("status") == "verified" and old.get("snapshot", {}).get("publication_ready") is True:
                return _activate(plan, old)
            return plan
        watch["checked_day"] = day
        state["asia_watch"] = watch  # Record the attempt, including failed checks.
        source_url, pdf_hash = _official_revision(fetcher or _fetch)
        watch["source_url"] = source_url
        try:
            data = football("fixtures", league=7, season=2027, timezone="Asia/Riyadh")
        except Exception as exc:
            raise ReviewBlocked("API fixture provider unavailable", source_url, "source_unavailable") from exc
        rows = _fixtures(data)
        fingerprint = hashlib.sha256(json.dumps([source_url, pdf_hash, rows], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        verified_at = old.get("verified_at") if old.get("fingerprint") == fingerprint else None
        verified_at = verified_at or clock.astimezone(TZ).isoformat()
        entry = _entry(rows, source_url, verified_at)
        watch.update(status="verified", reason="Revised official PDF and all 51 current API fixtures validated; FIFA approval not inferred",
                     fingerprint=fingerprint, verified_at=verified_at, snapshot=entry)
        return _activate(plan, watch)
    except ReviewBlocked as exc:
        watch.update(status=exc.status, reason=exc.reason)
        if watch["source_url"] == HOME:
            watch["source_url"] = exc.source_url
    except Exception:
        watch.update(status="source_unavailable", reason="Official schedule review unavailable; Asia remains deferred")
    state["asia_watch"] = watch
    return plan


def review(manifest, football):
    """Compatibility wrapper for an engine that owns its own persistent cache.

    Prefer review_manifest with durable engine state for Riyadh-day semantics.
    This wrapper has no disk writes and delegates repeat suppression to the
    caller's cache. Review metadata deliberately omits the large snapshot.
    """
    local_state = {}
    plan = review_manifest(manifest, local_state, football)
    watch = local_state.get("asia_watch", {})
    plan["settings"]["asian_cup_review"] = {
        k: watch.get(k) for k in ("checked_day", "status", "reason", "source_url")
    }
    return plan
