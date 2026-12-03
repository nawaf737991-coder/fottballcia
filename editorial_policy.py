"""Draft-only editorial boundary approved 2026-12-03 23:53:38 Asia/Riyadh.

There are deliberately no environment-variable overrides. Higher engines may call
``validate_article`` before generation/upload and ``remaining_budget`` before
expensive work. Only ``insert_draft`` reserves and consumes a slot: preflight is
advisory, never a reservation. Its callbacks must be the authenticated Blogger
transport, not a public feed; list_page(**params) implements posts.list and
insert(payload, params) implements exactly ONE posts.insert, without retries.

Every writer must share the same blog, ledger, and GHA concurrency group
``seo-posts`` (cancel-in-progress: false), refresh main AFTER acquiring that group,
and durably commit the ledger in an always-run step, even after an exception.
The local flock only serializes processes sharing a filesystem, not GHA runners.
A file ledger alone cannot guarantee a distributed limit if these requirements
are ignored; keep creation paused until all writers comply.

Blogger has no reliable public created-at field. ``updated`` is NEVER creation.
An insert carries a non-prose reservation comment so API-only drafts can be
recovered after a crash. Successful inserts use the local immediate response
clock, not Blogger's possibly missing/backdated ``published`` field. Unmarked
posts with a past published timestamp are a conservative historical lower bound;
a today's published timestamp consumes a slot even if actually created earlier.
Missing/future timestamps without ledger/marker evidence block standard creation.
The ten-draft quota and midnight quota window apply only to standard articles;
approved important kinds bypass only quota, not validation, reconciliation, locks
or deduplication. Unknown creation bounds are audited but do not block important
articles solely because their creation day cannot be proved.
No existing post is modified, reverted, deleted or published by this module.
"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import html
import json
import math
import os
import re
import tempfile
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
POLICY_PATH = ROOT / "content" / "editorial_policy.json"
RIYADH = ZoneInfo("Asia/Riyadh")
ARTICLE_KINDS = ("standard", "important_match_preview", "important_match_report", "important_news")
QUOTA_EXEMPT_KINDS = frozenset(ARTICLE_KINDS[1:])
MARKER_RE = re.compile(r"<!--fc-editorial-v1:(\{[^<>]*\})-->")
ARTICLE_PATH = re.compile(r"^/\d{4}/(?:0[1-9]|1[0-2])/[^/]+\.html$")
WOMEN_RE = re.compile(
    r"\bwomen(?:['’]?s)?\b|\bladies\b|\bgirls\b|\b(?:wsl|nwsl)\b|"
    r"\bfemenin\w*\b|\bfeminin\w*\b|\bfrauen\b|\bfemmes\b|\(w\)|"
    r"نساء|سيدات|النسائ|للسيدات|اللاعبات|لاعبات|اللاعبة|المدربة|مدربة", re.I)
VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
SKIP_TAGS = frozenset((
    "script style nav header footer aside figure figcaption table thead tbody tfoot "
    "tr td th iframe object embed video audio svg canvas blockquote q small "
    "ul ol li dl dt dd form button select textarea noscript template h1 h2 h3 h4 h5 h6"
).split())
SKIP_ATTR = re.compile(
    r"(?:^|[-_\s])(?:tweet|twitter|tiktok|instagram|embed|caption|credit|source|"
    r"byline|author|related|recommended|share|breadcrumb|navigation|menu|"
    r"schedule|timetable|fixture|fixtures|schema|sr-only|visually-hidden)(?:$|[-_\s])", re.I)


class PolicyError(ValueError):
    """Refused before creation; message contains no remote response or secrets."""


class QuotaExceeded(PolicyError):
    pass


class ReconciliationError(PolicyError):
    pass


def validate_article_kind(article_kind="standard"):
    """Internal routing metadata, never an extra Blogger Post/query field."""
    if not isinstance(article_kind, str) or article_kind not in ARTICLE_KINDS:
        raise PolicyError("Unknown editorial article_kind")
    return article_kind


def _record_kind(record):
    """Legacy/missing/unrecognized recorded categories consume standard quota."""
    kind = record.get("article_kind", "standard")
    return kind if isinstance(kind, str) and kind in ARTICLE_KINDS else "standard"


def _normalize(text):
    return " ".join("".join(c for c in unicodedata.normalize("NFKC", html.unescape(text))
                            if unicodedata.category(c) not in {"Mn", "Cf"}).split()).casefold()


def load_policy():
    """Read the canonical owner-approved policy; reject an unexpected contract."""
    try:
        policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
        exact = {
            "version": 2, "timezone": "Asia/Riyadh", "new_post_status": "DRAFT",
            "automatic_live_publishing": False,
            "max_new_articles_per_riyadh_day": 10, "min_original_prose_words": 600,
            "article_kinds": list(ARTICLE_KINDS),
            "quota_exempt_article_kinds": list(ARTICLE_KINDS[1:]),
            "title_max_chars": 60, "description_max_chars": 150,
            "labels_min": 3, "labels_max": 5, "min_https_internal_article_links": 2,
            "require_h2_or_h3": True, "exclude_womens_content": True,
            "exclude_timetable_only": True,
            "ledger_path": "data/editorial_draft_ledger.json",
            "unknown_creation_timestamp": "refuse_standard_insert_audit_quota_exempt",
            "ambiguous_insert_failure": "retain_reservation",
            "workflow_concurrency_group": "seo-posts",
        }
        if any(type(policy.get(k)) is not type(v) or policy[k] != v for k, v in exact.items()):
            raise ValueError("invalid policy")
        if set(policy["internal_article_hosts"]) != {"www.fottballcia.com", "fottballcia.com"}:
            raise ValueError("invalid hosts")
        if "عالم المستديرة" not in policy["forbidden_brands"]:
            raise ValueError("missing old-brand exclusion")
        _stamp(policy["approved_at"])
        return policy
    except (OSError, ValueError, KeyError, TypeError):
        raise PolicyError("Canonical editorial policy is missing, invalid or weakened") from None


def _stamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be an explicit RFC3339 instant")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("timestamp requires timezone")
    return result


def _now(value=None):
    result = datetime.now(timezone.utc) if value is None else value
    if not isinstance(result, datetime) or result.tzinfo is None:
        raise PolicyError("Quota clock must be timezone-aware")
    return result


def riyadh_day(value=None):
    return _now(value).astimezone(RIYADH).date().isoformat()


class _Article(HTMLParser):
    def __init__(self, content):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.parts = []
        self.links = []
        self.headings = []
        self.descriptions = []
        self.script_parts = None
        self.feed(content)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        parent_skip = any(item[1] for item in self.stack)
        own_skip = (tag in SKIP_TAGS or "hidden" in a or a.get("aria-hidden", "").lower() == "true"
                    or bool(SKIP_ATTR.search(" ".join((a.get("class", ""), a.get("id", ""))))))
        style = re.sub(r"\s+", "", a.get("style", "").lower())
        own_skip = own_skip or any(x in style for x in ("display:none", "visibility:hidden", "font-size:0", "opacity:0"))
        if not parent_skip and not own_skip and tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag in {"h2", "h3"} and not parent_skip and "hidden" not in a and a.get("aria-hidden", "").lower() != "true" and not any(x in style for x in ("display:none", "visibility:hidden", "font-size:0", "opacity:0")):
            # Heading text is required, but is not counted toward original prose.
            self.headings.append({"parts": [], "depth": len(self.stack)})
        if tag == "meta" and (a.get("name", "").lower() == "description"
                              or a.get("property", "").lower() in {"og:description", "twitter:description"}):
            self.descriptions.append(a.get("content", ""))
        if tag == "script" and a.get("type", "").strip().lower() == "application/ld+json":
            self.script_parts = []
        if tag not in VOID:
            self.stack.append((tag, parent_skip or own_skip))
        if tag in {"p", "div", "section", "article", "br"}:
            self.parts.append(" ")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "script" and self.script_parts is not None:
            try:
                self._schema_descriptions(json.loads("".join(self.script_parts)))
            except (ValueError, TypeError):
                raise PolicyError("Malformed JSON-LD cannot be safely validated") from None
            self.script_parts = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if tag in SKIP_TAGS or tag in {"p", "div", "section", "article"}:
            self.parts.append(" ")

    def _schema_descriptions(self, node):
        if isinstance(node, list):
            for item in node:
                self._schema_descriptions(item)
        elif isinstance(node, dict):
            if "description" in node:
                self.descriptions.append(node["description"])
            for value in node.values():
                if isinstance(value, (dict, list)):
                    self._schema_descriptions(value)

    def handle_data(self, data):
        if self.script_parts is not None:
            self.script_parts.append(data)
        heading = next((tag for tag, _ in reversed(self.stack) if tag in {"h2", "h3"}), None)
        if heading and self.headings and len(self.stack) > self.headings[-1]["depth"]:
            self.headings[-1]["parts"].append(data)
        if not any(item[1] for item in self.stack):
            self.parts.append(data)

    @property
    def tokens(self):
        return re.findall(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", _normalize("".join(self.parts)), re.UNICODE)


def prose_word_count(content):
    """Conservative visible prose count; repeated eight-word runs count once.

    This is not a plagiarism detector or proof of factual/semantic originality.
    Quotations, media text, headings, lists, tables and schema do not count.
    """
    tokens = _Article(content).tokens
    if len(tokens) < 8:
        return len(tokens)
    seen = set()
    count = 7
    for i in range(7, len(tokens)):
        gram = tuple(tokens[i - 7:i + 1])
        if gram not in seen:
            seen.add(gram)
            count += 1
    return count


def validate_article(payload, *, description=None):
    """Validate, never repair/pad. Safe before any HTTP/authentication/upload."""
    policy = load_policy()
    if not isinstance(payload, dict):
        raise PolicyError("New article must be a Post object")
    title, content, labels = (payload.get(k) for k in ("title", "content", "labels"))
    if not isinstance(title, str) or not title.strip() or len(html.unescape(title).strip()) > policy["title_max_chars"]:
        raise PolicyError("New article requires a factual title of at most 60 characters")
    if not isinstance(content, str) or not content.strip():
        raise PolicyError("New article requires substantive HTML prose")
    if not isinstance(labels, list) or not 3 <= len(labels) <= 5 or any(not isinstance(x, str) or not x.strip() for x in labels):
        raise PolicyError("New article requires 3–5 nonempty labels")
    if len({_normalize(x) for x in labels}) != len(labels):
        raise PolicyError("New article labels must be distinct")
    article = _Article(content)
    descriptions = list(article.descriptions)
    for field in ("description", "searchDescription"):
        if field in payload:
            descriptions.append(payload[field])
    if description is not None:
        descriptions.append(description)
    for desc in descriptions:
        if not isinstance(desc, str) or len(html.unescape(desc).strip()) > policy["description_max_chars"]:
            raise PolicyError("Present meta descriptions must be strings of at most 150 characters")
    inspected = _normalize(json.dumps(payload, ensure_ascii=False) + " " + " ".join(descriptions))
    if any(_normalize(brand) in inspected for brand in policy["forbidden_brands"]):
        raise PolicyError("Old branding is forbidden in new articles")
    if WOMEN_RE.search(inspected):
        raise PolicyError("Women's football content is outside this editorial policy")
    count = prose_word_count(content)
    if count < policy["min_original_prose_words"]:
        raise PolicyError(f"New article needs at least 600 original prose words; conservative count is {count}")
    if not any("".join(heading["parts"]).strip() for heading in article.headings):
        raise PolicyError("New article requires a visible, nonempty H2 or H3")
    links = set()
    for link in article.links:
        try:
            parsed = urlsplit(html.unescape(link))
            if (parsed.scheme == "https" and parsed.hostname in policy["internal_article_hosts"]
                    and parsed.username is None and parsed.password is None and parsed.port in (None, 443)
                    and ARTICLE_PATH.fullmatch(unquote(parsed.path))):
                links.add(unquote(parsed.path))
        except ValueError:
            continue
    if len(links) < policy["min_https_internal_article_links"]:
        raise PolicyError("New article requires two distinct HTTPS internal article links, not navigation/pages")
    return {"prose_words": count, "internal_article_links": sorted(links),
            "prose_sha256": hashlib.sha256(" ".join(article.tokens).encode()).hexdigest()}


def prepare_new_post(payload, params=None):
    """Return detached draft-only data/query, regardless of caller draft flags."""
    validate_article(payload)
    if any(field in payload for field in ("id", "published", "updated", "url", "selfLink")):
        raise PolicyError("New articles cannot supply identity, publication or backdated timestamps")
    if MARKER_RE.search(payload["content"]) or "<!--fc-editorial-v1:" in payload["content"]:
        raise PolicyError("New articles cannot supply an editorial reservation marker")
    if "description" in payload or "searchDescription" in payload:
        raise PolicyError("Blogger v3 has no native description field; pass editorial metadata separately")
    result, query = copy.deepcopy(payload), dict(params or {})
    if "article_kind" in result or "article_kind" in query:
        raise PolicyError("article_kind must be an internal keyword, not a Blogger Post/query field")
    result["status"] = "DRAFT"
    query["isDraft"] = "true"
    for key in ("status", "publishDate", "revert", "publish"):
        if key in query:
            raise PolicyError("New articles cannot request publication or scheduling")
    return result, query


def guard_operation(path, method, data=None, params=None):
    """Reject lifecycle mutations; ordinary existing-post maintenance is allowed."""
    if not isinstance(path, str) or not path.startswith("/") or any(c in path for c in "?#"):
        raise PolicyError("Blogger path must be an absolute API path without embedded query/fragment")
    decoded = path
    for _ in range(3):
        decoded = unquote(decoded)
    if ".." in decoded.split("/") or "//" in decoded or any(c in decoded for c in "?#"):
        raise PolicyError("Noncanonical Blogger path refused")
    clean = decoded.rstrip("/")
    method = method.upper()
    if re.fullmatch(r"/posts/[^/]+/(?:publish|revert)", clean, re.I):
        raise PolicyError("Automatic Blogger publish/revert endpoints are disabled")
    if clean.startswith("/posts/") and method == "DELETE":
        raise PolicyError("Existing articles must not be deleted")
    create = clean == "/posts" and method == "POST"
    if not create and method not in {"GET", "HEAD"} and clean.startswith("/posts/"):
        fields = set(data or {}) | set(params or {})
        if fields & {"status", "published", "publishDate", "isDraft", "publish", "revert"}:
            raise PolicyError("Existing-post maintenance cannot change publication status or timestamps")
    return create


@contextmanager
def _locked(ledger_path):
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(ledger_path) + ".lock", "a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _read_ledger(path, blog_id):
    if not path.exists():
        return {"version": 1, "blog_id": str(blog_id), "entries": []}
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
        if ledger["version"] != 1 or ledger["blog_id"] != str(blog_id) or not isinstance(ledger["entries"], list):
            raise ValueError("ledger identity mismatch")
        reservations, post_ids = set(), set()
        for e in ledger["entries"]:
            if e["reservation_id"] in reservations or e["state"] not in {"reserved", "succeeded", "ambiguous", "rejected"}:
                raise ValueError("invalid reservation")
            reservations.add(e["reservation_id"])
            _stamp(e["reserved_at"])
            if e.get("completed_at"):
                _stamp(e["completed_at"])
            if e.get("reconciled_at"):
                _stamp(e["reconciled_at"])
            if e.get("post_id"):
                if e["post_id"] in post_ids:
                    raise ValueError("duplicate post id")
                post_ids.add(e["post_id"])
        return ledger
    except (OSError, ValueError, TypeError, KeyError):
        raise ReconciliationError("Editorial ledger is corrupt or belongs to a different blog") from None


def _write_ledger(path, ledger):
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(ledger, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _all_posts(list_page):
    posts = {}
    for status in ("live", "draft", "scheduled"):
        token, seen = None, set()
        while True:
            # A legacy batch shares one published timestamp; Blogger's default
            # published-order pagination omitted twelve IDs at that boundary.
            # Sorting is not creation evidence: _snapshot still never uses updated.
            params = {"status": status, "view": "ADMIN", "maxResults": 100,
                      "fetchBodies": "true", "orderBy": "updated"}
            if token:
                params["pageToken"] = token
            try:
                page = list_page(**params)
            except Exception:
                raise ReconciliationError("Could not reconcile all Blogger post statuses; no insert allowed") from None
            if not isinstance(page, dict) or "error" in page or not isinstance(page.get("items", []), list):
                raise ReconciliationError("Invalid Blogger posts.list response")
            for item in page.get("items", []):
                if not isinstance(item, dict) or not item.get("id"):
                    raise ReconciliationError("Blogger post lacks an id")
                item = dict(item)
                item.setdefault("status", status.upper())
                posts[str(item["id"])] = item
            token = page.get("nextPageToken")
            if not token:
                break
            if not isinstance(token, str) or token in seen:
                raise ReconciliationError("Invalid/repeated Blogger pagination token")
            seen.add(token)
    return list(posts.values())


def _marker(post):
    matches = MARKER_RE.findall(post.get("content", ""))
    if not matches:
        return None
    if len(matches) != 1:
        raise ReconciliationError("Multiple creation markers require manual reconciliation")
    try:
        marker = json.loads(matches[0])
        uuid.UUID(marker["reservation_id"])
        _stamp(marker["reserved_at"])
        return marker
    except (ValueError, TypeError, KeyError):
        raise ReconciliationError("Invalid editorial creation marker") from None


def _snapshot(ledger, posts, now, *, article_kind="standard"):
    day = riyadh_day(now)
    used, exempt_used = set(), set()
    entries = ledger["entries"]
    by_reservation = {e["reservation_id"]: e for e in entries}
    by_id = {str(e["post_id"]): e for e in entries if e.get("post_id")}
    unknown = 0
    for post in posts:
        post_id = str(post["id"])
        marker = _marker(post)
        entry = by_id.get(post_id)
        if marker:
            marked = by_reservation.get(marker["reservation_id"])
            if entry is not None and marked is not entry:
                raise ReconciliationError("Creation marker disagrees with ledger identity")
            entry = marked
            if entry is None:
                if _stamp(marker["reserved_at"]) > now:
                    raise ReconciliationError("Creation marker has a future timestamp")
                entry = dict(marker, article_kind=_record_kind(marker), state="succeeded",
                             post_id=post_id, recovered_from_api=True)
                entries.append(entry)
                by_reservation[entry["reservation_id"]] = entry
            elif entry.get("post_id") not in (None, post_id):
                raise ReconciliationError("Reservation matches more than one Blogger post")
            else:
                if _stamp(marker["reserved_at"]) != _stamp(entry["reserved_at"]):
                    raise ReconciliationError("Creation marker disagrees with ledger timestamp")
                ledger_kind, marker_kind = _record_kind(entry), _record_kind(marker)
                if ledger_kind != marker_kind:
                    # Unrecognized/legacy evidence never grants an exemption.
                    if (entry.get("article_kind") in ARTICLE_KINDS
                            and marker.get("article_kind") in ARTICLE_KINDS):
                        raise ReconciliationError("Creation marker disagrees with ledger article kind")
                    entry["article_kind"] = "standard"
            # API evidence resolves an ambiguous/reserved request, but never releases
            # its original day. A missing completed_at is intentionally conservative.
            entry.update(post_id=post_id, state="succeeded")
            if not entry.get("completed_at") and not entry.get("reconciled_at"):
                # A crash-recovered draft without published has a creation upper
                # bound of first observation, not an invented published timestamp.
                entry["reconciled_at"] = now.isoformat()
            by_id[post_id] = entry
        if entry is not None:
            continue
        # A post's published field is NOT a general created-at field. In particular
        # scheduled future dates and absent draft dates cannot reset the counter.
        try:
            published = _stamp(post.get("published"))
        except (ValueError, TypeError):
            unknown += 1
            continue
        if published > now:
            unknown += 1
        elif riyadh_day(published) == day:
            used.add("api:" + post_id)
    for entry in entries:
        if entry["state"] == "rejected":
            continue
        if _stamp(entry["reserved_at"]) > now:
            raise ReconciliationError("Ledger reservation has a future timestamp")
        days = {riyadh_day(_stamp(entry["reserved_at"]))}
        if entry.get("completed_at"):
            days.add(riyadh_day(_stamp(entry["completed_at"])))
        if entry.get("reconciled_at"):
            days.add(riyadh_day(_stamp(entry["reconciled_at"])))
        if entry["state"] in {"reserved", "ambiguous"}:
            # Missing API evidence is NOT proof of rejection; carry the slot
            # across rollover until an operator/API evidence resolves it.
            days.add(day)
        if day in days:
            counter = exempt_used if _record_kind(entry) in QUOTA_EXEMPT_KINDS else used
            counter.add("reservation:" + entry["reservation_id"])
    ledger["last_reconciliation"] = {
        "riyadh_day": day, "reconciled_at": now.isoformat(),
        "standard_used": len(used), "quota_exempt_used": len(exempt_used),
        "untracked_unknown_creation_count": unknown,
    }
    quota_exempt = article_kind in QUOTA_EXEMPT_KINDS
    return {"riyadh_day": day, "used": len(used),
            "remaining": math.inf if quota_exempt else max(0, 10 - len(used)),
            "limit": None if quota_exempt else 10, "quota_exempt": quota_exempt,
            "quota_exempt_used": len(exempt_used), "untracked_unknown_creation_count": unknown}


def _require_creation_bounds(budget):
    unknown = budget["untracked_unknown_creation_count"]
    if unknown and not budget["quota_exempt"]:
        raise ReconciliationError(f"{unknown} untracked Blogger post(s) lack a meaningful creation bound; manual reconciliation required")


def _ledger_path(ledger_path=None):
    policy = load_policy()
    return Path(ledger_path) if ledger_path is not None else ROOT / policy["ledger_path"]


def remaining_budget(list_page, *, blog_id, ledger_path=None, now=None, article_kind="standard"):
    """Advisory shared budget; all statuses/pages, never a per-engine counter.

    ``used`` always counts standard reservations/posts only. Standard ``remaining``
    is an integer 0..10. Exempt kinds return Python ``math.inf`` and ``limit=None``;
    callers exporting strict JSON must explicitly serialize that budget contract.
    """
    validate_article_kind(article_kind)
    path, instant = _ledger_path(ledger_path), _now(now)
    with _locked(path):
        ledger = _read_ledger(path, blog_id)
        result = _snapshot(ledger, _all_posts(list_page), instant, article_kind=article_kind)
        _write_ledger(path, ledger)
        _require_creation_bounds(result)
        return result


def _definite_rejection(error):
    code = getattr(error, "status_code", getattr(error, "code", None))
    # Timeouts and server/network failures may follow a successful insert.
    return isinstance(code, int) and 400 <= code < 500 and code not in {408, 425, 499}


def insert_draft(payload, params, *, insert, list_page, blog_id, ledger_path=None, now=None,
                 article_kind="standard"):
    """Validate before HTTP, reserve durably, insert once, record immediate success.

    No retries: on an ambiguous failure the reservation survives (including a crash
    between POST and receipt/persistence). A proved HTTP rejection consumes zero.
    Never infer failure merely because a subsequent API list omits the draft.
    """
    validate_article_kind(article_kind)
    prepared, query = prepare_new_post(payload, params)
    report = validate_article(prepared)
    path = _ledger_path(ledger_path)
    with _locked(path):
        ledger = _read_ledger(path, blog_id)
        posts = _all_posts(list_page)
        instant = _now(now)
        budget = _snapshot(ledger, posts, instant, article_kind=article_kind)
        _write_ledger(path, ledger)
        _require_creation_bounds(budget)
        if budget["remaining"] <= 0:
            raise QuotaExceeded("Daily shared quota exhausted: at most 10 standard drafts per Riyadh day")
        local = instant.astimezone(RIYADH)
        if not budget["quota_exempt"] and local.hour == 23 and local.minute >= 58:
            raise PolicyError("Creation paused in the Riyadh midnight safety window; retry after rollover")
        fingerprint = report["prose_sha256"]
        if any(e.get("prose_sha256") == fingerprint and e["state"] != "rejected" for e in ledger["entries"]):
            raise PolicyError("Duplicate original prose already recorded/reserved; refuse another article")
        for post in posts:
            if isinstance(post.get("content"), str) and post["content"]:
                existing_hash = hashlib.sha256(" ".join(_Article(post["content"]).tokens).encode()).hexdigest()
                if existing_hash == fingerprint:
                    raise PolicyError("New article duplicates existing Blogger prose")
        reservation = {"reservation_id": str(uuid.uuid4()), "reserved_at": instant.isoformat(),
                       "article_kind": article_kind}
        entry = dict(reservation, state="reserved", prose_sha256=fingerprint)
        ledger["entries"].append(entry)
        _write_ledger(path, ledger)  # MUST precede the first insert HTTP request.
        prepared["content"] += "\n<!--fc-editorial-v1:" + json.dumps(reservation, separators=(",", ":")) + "-->"
        try:
            response = insert(prepared, query)
        except Exception as error:
            entry["state"] = "rejected" if _definite_rejection(error) else "ambiguous"
            _write_ledger(path, ledger)
            # Do not propagate remote error bodies/tokens to logs.
            raise PolicyError("Blogger insert rejected; no quota consumed" if entry["state"] == "rejected"
                              else "Blogger insert outcome ambiguous; quota reservation retained; do not retry automatically") from None
        if not isinstance(response, dict) or not response.get("id") or response.get("status") != "DRAFT":
            entry["state"] = "ambiguous"
            if isinstance(response, dict) and response.get("id"):
                entry["post_id"] = str(response["id"])
            _write_ledger(path, ledger)
            raise PolicyError("Insert did not confirm a DRAFT id; reservation retained, manual review required")
        entry.update(state="succeeded", post_id=str(response["id"]), completed_at=_now(now).isoformat())
        _write_ledger(path, ledger)
        return response
