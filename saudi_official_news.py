"""Read-only SPL supplement. Empty results never establish absence of news.

No RSS list changes, model calls, publication, scheduling, or implicit retries.
fetch_article(url, timeout) is an optional public-HTML transport for tests.
"""
import gzip
import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

SOURCE = "https://www.spl.com.sa/en/news"
HOST = "www.spl.com.sa"
MAX_BYTES = 2_000_000
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


def article_url(value):
    """Exact official host and a single /news/ detail segment, never fixtures."""
    p = urlsplit(value)
    return (p.scheme == "https" and p.netloc == HOST and not p.query and not p.fragment
            and bool(re.fullmatch(r"/(?:en/|ar/)?news/[^/]+", p.path))
            and p.path.rsplit("/", 1)[-1] not in {"index", "latest", "search"})


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never follow a redirect to another host or fixture.


def fetch_html(url, timeout):
    if url != SOURCE and not article_url(url):
        raise ValueError("unapproved_url")
    deadline = time.monotonic() + timeout
    req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html", "Accept-Encoding": "gzip"})
    with build_opener(_NoRedirect()).open(req, timeout=min(timeout, 6)) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("unexpected_response")
        parts, size = [], 0
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("source_budget_exhausted")
            chunk = response.read(65536)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("source_too_large")
            parts.append(chunk)
        raw = b"".join(parts)
        if response.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        if len(raw) > MAX_BYTES:
            raise ValueError("source_too_large")
        return raw.decode("utf-8", "replace")


class _Page(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.links, self.structured, self.body, self.headline = [], [], [], []
        self.depth = 0
        self.body_at = self.h1_at = None
        self.ld = None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag not in VOID:
            self.depth += 1
        if tag == "a" and "aria-label" in attrs:
            url = urljoin(SOURCE, attrs.get("href", ""))
            if article_url(url):
                self.links.append((url, attrs["aria-label"]))
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self.ld = []
        if tag == "h1":
            self.h1_at = self.depth
        if tag == "div" and "html-content" in attrs.get("class", "").split():
            self.body_at = self.depth
        if self.body_at is not None and tag in {"p", "br", "h2", "h3", "li"}:
            self.body.append("\n")

    def handle_endtag(self, tag):
        if tag == "script" and self.ld is not None:
            try:
                self.structured.append(json.loads("".join(self.ld)))
            except (ValueError, TypeError):
                pass
            self.ld = None
        if self.body_at == self.depth:
            self.body_at = None
            self.body.append("\n")
        if self.h1_at == self.depth:
            self.h1_at = None
        if tag not in VOID:
            self.depth -= 1

    def handle_data(self, data):
        if self.ld is not None:
            self.ld.append(data)
        if self.body_at is not None:
            self.body.append(data)
        if self.h1_at is not None:
            self.headline.append(data)


def _nodes(value):
    if isinstance(value, list):
        for item in value:
            yield from _nodes(item)
    elif isinstance(value, dict):
        yield value
        yield from _nodes(value.get("@graph", []))


def parse_article(url, text, now):
    if not article_url(url):
        raise ValueError("unapproved_article_url")
    page = _Page(text)
    articles = [n for n in _nodes(page.structured)
                if "NewsArticle" in ([n.get("@type")] if isinstance(n.get("@type"), str) else n.get("@type", []))]
    if len(articles) != 1:
        raise ValueError("missing_or_ambiguous_newsarticle")
    data = articles[0]
    raw_date = data.get("datePublished", "")
    if not isinstance(raw_date, str) or "T" not in raw_date:
        raise ValueError("unverified_publication_date")
    try:
        published = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("unverified_publication_date") from None
    if published.utcoffset() is None:
        raise ValueError("unverified_publication_timezone")
    age = now - published
    if age < timedelta(0):
        raise ValueError("future_publication")
    if age > timedelta(hours=48):
        raise ValueError("stale_publication")
    title = " ".join(str(data.get("headline", "")).split())
    visible_title = " ".join("".join(page.headline).split())
    body = "\n".join(" ".join(line.split()) for line in "".join(page.body).splitlines() if line.strip())
    if not title or title != visible_title or len(body) < 200:
        raise ValueError("unvalidated_article_detail")
    # Only official Saudi club context; never change European club definitions.
    from editorial_news_coverage import club_matches
    clubs = {club: league for club, league in club_matches(title + " " + body).items() if league == "Saudi Arabia"}
    if not clubs:
        raise ValueError("no_curated_saudi_club")
    return {"url": url, "title": title, "body": body, "published_at": raw_date,
            "clubs": clubs, "source": SOURCE}


def supplement_feeds(coverage=None, fetch_article=None, *, now=None, score=None,
                     important=None, budget_seconds=20, max_articles=8):
    """Return {candidates: [(score,url,key,title,body)], source_text, articles, health}.

    Call ONCE per news run, merge candidates with existing RSS candidates, and
    reuse source_text[url] instead of downloading an admitted article again.
    Existing women's, duplicate, quality, importance and publication gates remain.
    score(title, body) defaults to the existing quality.news_score function.
    """
    now = now or datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    deadline = time.monotonic() + min(20, max(0, budget_seconds))
    fetch = fetch_article or fetch_html
    if score is None:
        from quality import news_score
        score = news_score
    important = important or (lambda title, body: False)
    result = {"candidates": [], "source_text": {}, "articles": [], "health": {
        "source": SOURCE, "status": "failed", "listing_requests": 0,
        "article_requests": 0, "errors": [], "limitation":
        "Official SPL English listing only; zero candidates is not absence of important Saudi news."}}
    health = result["health"]

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("source_budget_exhausted")
        return seconds

    def detail(url):
        return parse_article(url, fetch(url, remaining()), now)

    pool = ThreadPoolExecutor(max_workers=4)
    try:
        health["listing_requests"] = 1
        listing = pool.submit(fetch, SOURCE, min(10, remaining()))
        done, _ = wait([listing], timeout=remaining())
        if not done:
            raise TimeoutError("listing_timeout")
        page = _Page(listing.result())
        if not page.links:
            raise ValueError("no_valid_article_links")
        urls = []
        for url, label in page.links:
            # Date-only card metadata is ONLY a conservative stale prefilter.
            # Admission still requires the detail's timezone-aware datePublished.
            match = re.search(r"(\d{2}/\d{2}/\d{4})$", label)
            try:
                card_date = datetime.strptime(match[1], "%d/%m/%Y").date() if match else None
            except ValueError:
                card_date = None
            if card_date and card_date < (now - timedelta(hours=48)).date():
                continue
            if url not in urls:
                urls.append(url)
        health["stale_cards_skipped"] = len(page.links) - len(urls)
        selected = urls[:max(0, min(8, max_articles))]
        if len(urls) > len(selected):
            health["scan_capped"] = True
        futures = []
        for url in selected:
            remaining()
            futures.append((url, pool.submit(detail, url)))
        health["article_requests"] = len(futures)
        done, pending = wait([f for _, f in futures], timeout=remaining())
        for url, future in futures:
            try:
                if future not in done:
                    raise TimeoutError("article_timeout")
                article = future.result()
                title, body = article["title"], article["body"]
                key = hashlib.md5(url.encode()).hexdigest()
                value = score(title, body)
                reason = "eligible" if value >= 1 else "low_importance"
                if coverage:
                    coverage.item(SOURCE, url, key, title, body, reason, score=value,
                                  important=important(title, body), published_at=article["published_at"])
                result["articles"].append(article)
                if value >= 1:
                    result["candidates"].append((value, url, key, title, body))
                    result["source_text"][url] = body
            except Exception as error:
                health["errors"].append({"url": url, "error": str(error)[:160],
                                         "http_status": getattr(error, "code", None)})
        failures = [e for e in health["errors"] if e["error"] not in {"stale_publication", "no_curated_saudi_club"}]
        health["status"] = "partial" if failures else "ok"
    except Exception as error:
        health["errors"].append({"url": SOURCE, "error": str(error)[:160],
                                 "http_status": getattr(error, "code", None)})
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        if coverage:
            coverage.feed(SOURCE, status=health["status"], items=len(result["articles"]),
                          error=json.dumps(health["errors"], ensure_ascii=False) if health["errors"] else None)
    return result
