#!/usr/bin/env python3
"""Source-verified article photos: exact Wikipedia identity + free Commons file.

No RSS images, arbitrary URLs, first search hits, or extra football API calls.
Unknown identity/licence/gender is a miss, not permission to reuse a picture.
"""
import html
import json
import re
import unicodedata
import urllib.parse
import urllib.request
from photo_context import photo_matches_context

UA = {"User-Agent": "fottballcia-bot/2.0 (https://www.fottballcia.com; bot@users.noreply.github.com)"}
API_BASES = frozenset({
    "https://en.wikipedia.org/w/api.php", "https://ar.wikipedia.org/w/api.php",
    "https://commons.wikimedia.org/w/api.php", "https://www.wikidata.org/w/api.php",
})
MAX_BYTES = 16 * 1024 * 1024


def _url(url):
    try:
        p = urllib.parse.urlsplit(url)
        if p.scheme != "https" or p.username or p.password or p.port not in (None, 443) or p.fragment:
            return None
        return p
    except (TypeError, ValueError):
        return None


def image_url_allowed(url, logos=False):
    p = _url(url)
    if not p:
        return False
    if logos:
        return not p.query and p.hostname == "media.api-sports.io" and bool(re.fullmatch(
            r"/football/teams/[1-9][0-9]*\.(?:png|webp|jpg)", p.path, re.I))
    if p.query:
        pairs = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
        allowed = {"utm_source": {"commons.wikimedia.org"},
                   "utm_campaign": {"imageinfo", "index"},
                   "utm_content": {"original", "thumbnail"}}
        if (not pairs or len(dict(pairs)) != len(pairs)
                or any(key not in allowed or value not in allowed[key] for key, value in pairs)):
            return False
    if p.hostname == "thumb.wikimedia.org" and not p.path.startswith("/wikipedia/commons/thumb/"):
        return False
    return p.hostname in {"upload.wikimedia.org", "thumb.wikimedia.org"} and bool(re.match(
        r"^/wikipedia/commons/(?:thumb/)?[a-f0-9]/[a-f0-9]{2}/[^/]+", p.path))


def source_url_allowed(url):
    p = _url(url)
    return bool(p and p.hostname == "commons.wikimedia.org" and not p.query
                and p.path.startswith("/wiki/File:") and len(p.path) > len("/wiki/File:"))


def _fetch_allowed(url):
    p = _url(url)
    return bool(p and (urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, "", "")) in API_BASES
                       or image_url_allowed(url) or image_url_allowed(url, logos=True)))


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _fetch_allowed(newurl):
            raise ValueError("Untrusted image/API redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url, timeout=20):
    if not _fetch_allowed(url):
        raise ValueError("Untrusted image/API URL")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.build_opener(_SafeRedirect()).open(req, timeout=timeout) as response:
        if not _fetch_allowed(response.geturl()):
            raise ValueError("Untrusted final URL")
        data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("Image/API response too large")
        return data


def _api(base, **params):
    if base not in API_BASES:
        raise ValueError("Untrusted API")
    params.update(format="json", formatversion="2")
    return json.loads(_get(base + "?" + urllib.parse.urlencode(params)))


def _strip(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", str(s or "")))).strip()


def _norm(n):
    n = unicodedata.normalize("NFKD", str(n or "").replace("_", " ")).casefold()
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in n if not unicodedata.combining(c))))


def _title(title):
    if not isinstance(title, str):
        return ""
    title = re.sub(r"\s+", " ", title.replace("_", " ")).strip()
    if not 2 <= len(title) <= 160 or re.search(r"[:/#<>\[\]{}|\n\r]", title):
        return ""
    return title


def _same_page(requested, page, query):
    """A single exact page or an API-proven redirect, never the first search hit."""
    if page.get("missing") is not None or page.get("invalid") is not None:
        return False
    if page.get("ns", 0) != 0 or "disambiguation" in (page.get("pageprops") or {}):
        return False
    resolved = _norm(requested)
    for link in (query.get("normalized") or []) + (query.get("redirects") or []):
        if _norm(link.get("from")) == resolved:
            resolved = _norm(link.get("to"))
    return bool(resolved and resolved == _norm(page.get("title")))


def _subject_ok(page, kind):
    """Type and male-human checks prevent cities, namesakes and women's photos."""
    description = _strip(page.get("description"))
    categories = " ".join(c.get("title", "") for c in page.get("categories", []) if isinstance(c, dict))
    text = description + " " + categories
    if re.search(r"\b(?:women|woman|female|girls|ladies)\b|نسائ|سيدات|لاعبة", text, re.I):
        return False
    patterns = {
        "person": r"footballer|football (?:player|manager|coach)|association football|soccer (?:player|coach)",
        "club": r"(?:football|soccer) (?:club|team)|(?:association football|national football) team|football clubs",
        "venue": r"stadium|stadia|football ground|sports venue",
        "competition": r"football|soccer",
    }
    if kind not in patterns or not re.search(patterns[kind], text, re.I):
        return False
    if kind == "competition" and not re.search(r"\b(?:league|competition|tournament|cup|championship)\b", text, re.I):
        return False
    if kind != "person":
        return not re.search(r"\b(?:footballer|football player|football manager)\b", description, re.I)
    item = (page.get("pageprops") or {}).get("wikibase_item", "")
    if not re.fullmatch(r"Q[1-9][0-9]*", item):
        return False
    entity = (_api("https://www.wikidata.org/w/api.php", action="wbgetentities", ids=item,
                   props="claims").get("entities") or {}).get(item) or {}
    claims = entity.get("claims") or {}
    def values(prop):
        return {((c.get("mainsnak") or {}).get("datavalue") or {}).get("value", {}).get("id")
                for c in claims.get(prop, []) if c.get("rank") != "deprecated"}
    return "Q5" in values("P31") and values("P21") == {"Q6581097"}


def free_license(meta):
    """Canonical CC/PD only: NC/ND/fair use/GFDL or a missing licence are rejected."""
    val = lambda k: _strip((meta.get(k) or {}).get("value"))
    short, code, url = val("LicenseShortName"), val("License").lower(), val("LicenseUrl")
    combined = " ".join((short, code, val("UsageTerms")))
    if re.search(r"non.?commercial|no.?derivative|fair.?use|all rights|\b(?:nc|nd|gfdl)\b", combined, re.I):
        return None
    if val("Restrictions") or val("NonFree").lower() in ("true", "1", "yes"):
        return None
    m = re.fullmatch(r"CC[ -]BY([ -]SA)?[ -](1\.0|2\.0|2\.5|3\.0|4\.0)", short, re.I)
    if m:
        slug = "by-sa" if m.group(1) else "by"
        version = m.group(2)
        canonical = f"https://creativecommons.org/licenses/{slug}/{version}/"
        if url.replace("http://", "https://").rstrip("/") != canonical.rstrip("/"):
            return None
        return {"name": f"CC BY{'-SA' if m.group(1) else ''} {version}", "url": canonical}
    normalized_url = url.replace("http://", "https://").rstrip("/")
    if short.lower() in ("cc0", "cc0 1.0") and normalized_url == "https://creativecommons.org/publicdomain/zero/1.0":
        return {"name": "CC0 1.0", "url": normalized_url + "/"}
    if short.lower() in ("public domain", "pd") and val("Copyrighted").lower() in ("false", "0", "no"):
        if re.fullmatch(r"pd(?:[- ][a-z0-9-]+)?", code) or normalized_url == "https://creativecommons.org/publicdomain/mark/1.0":
            return {"name": "Public domain", "url": "https://creativecommons.org/publicdomain/mark/1.0/"}
    return None


def _commons_photo(fname, subject, kind, min_w, record):
    def reject(reason):
        record.update(status="miss", reason=reason)
        return None
    commons = _api("https://commons.wikimedia.org/w/api.php", action="query", titles="File:" + fname,
                   prop="imageinfo", iiprop="url|extmetadata|size|mime", iiurlwidth=1280)
    cp = (commons.get("query") or {}).get("pages") or []
    if len(cp) != 1 or cp[0].get("missing") or not cp[0].get("imageinfo"):
        return reject("file-not-on-commons")
    if _norm(cp[0].get("title")) != _norm("File:" + fname):
        return reject("commons-title-mismatch")
    ii = cp[0]["imageinfo"][0]
    meta = ii.get("extmetadata") or {}
    licence = free_license(meta)
    if not licence:
        return reject("unverified-or-nonfree-license")
    if (ii.get("width") or 0) < min_w or (ii.get("height") or 0) < 200:
        return reject("image-too-small")
    if ii.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
        return reject("unsupported-image-type")
    source = ii.get("descriptionurl") or ""
    if not source_url_allowed(source):
        return reject("untrusted-commons-source")
    source_title = urllib.parse.unquote(urllib.parse.urlsplit(source).path.removeprefix("/wiki/"))
    if _norm(source_title) != _norm("File:" + fname):
        return reject("commons-source-file-mismatch")
    artist = _strip((meta.get("Artist") or {}).get("value"))
    if not artist and licence["name"] != "Public domain":
        return reject("missing-author-credit")
    credit = artist or "مؤلف غير محدد في صفحة المصدر (ملكية عامة)"
    urls = list(dict.fromkeys(u for u in (ii.get("thumburl"), ii.get("url")) if u))
    for url in urls:
        if not image_url_allowed(url):
            continue
        try:
            data = _get(url, timeout=25)
        except Exception:
            continue
        record.update(status="selected", source=source, license=licence["name"], image_url=url)
        return {"bytes": data, "credit": credit, "license": licence["name"],
                "license_url": licence["url"], "page": source, "image_url": url,
                "subject": subject, "kind": kind, "file_title": _strip(cp[0]["title"]),
                "source_description": _strip((meta.get("ImageDescription") or {}).get("value")),
                "verified": True}
    return reject("untrusted-or-unavailable-image-url")


def wiki_photo(title, lang="en", min_w=300, expected_kind="person", audit=None, context=None):
    """Exact subject and a free Commons file, never an arbitrary first search hit.

    Try the primary image, then up to three raster files actually linked from the
    verified page whose filename contains its complete canonical subject name.
    Every file must independently pass Commons, licence and download checks.
    """
    record = {"provider": "wikipedia-commons", "subject": str(title or ""), "kind": expected_kind}
    if audit is not None:
        audit.append(record)
    def reject(reason):
        record.update(status="miss", reason=reason)
        return None
    title = _title(title)
    if not title or lang not in ("en", "ar"):
        return reject("invalid-or-empty-subject")
    try:
        query = _api(f"https://{lang}.wikipedia.org/w/api.php", action="query", titles=title,
                     prop="pageimages|pageprops|description|categories|images", piprop="name", redirects=1,
                     cllimit=100, imlimit=50).get("query") or {}
        pages = query.get("pages") or []
        if len(pages) != 1 or not _same_page(title, pages[0], query):
            return reject("missing-disambiguation-or-title-mismatch")
        page = pages[0]
        if not _subject_ok(page, expected_kind):
            return reject("unverified-subject-type-or-gender")
        names = []
        primary = page.get("pageimage") or ""
        if (re.search(r"\.(?:jpe?g|png|webp)$", primary, re.I)
                and not re.search(r"\b(?:women|woman|female|girls|ladies)\b", _norm(primary), re.I)):
            names.append(primary)
        subject_key = _norm(re.sub(r"\s*\([^)]*\)\s*$", "", page["title"]))
        for image in page.get("images") or []:
            fname = re.sub(r"^File:", "", image.get("title", ""))
            stem = _norm(re.sub(r"\.[^.]+$", "", fname))
            if (re.search(r"\.(?:jpe?g|png|webp)$", fname, re.I) and subject_key
                    and f" {subject_key} " in f" {stem} "
                    and not re.search(r"\b(?:women|female|girls|ladies)\b", stem, re.I)
                    and fname not in names):
                names.append(fname)
        if not names:
            return reject("no-relevant-raster-on-verified-page")
        record["files"] = []
        for fname in names[:4]:
            file_record = {"file": fname}
            record["files"].append(file_record)
            try:
                photo = _commons_photo(fname, page["title"], expected_kind, min_w, file_record)
            except Exception as error:
                file_record.update(status="miss", reason="file-lookup-failed:" + type(error).__name__)
                continue
            if photo:
                if context is not None and not photo_matches_context(photo, context):
                    file_record.update(status="miss", reason="unverified-or-conflicting-kit-context")
                    continue
                record.update(status="selected", resolved_subject=page["title"], source=photo["page"], license=photo["license"])
                return photo
        return reject(record["files"][-1].get("reason", "no-verified-free-file"))
    except Exception as error:
        print("تعذر جلب صورة ويكيميديا:", title, type(error).__name__, flush=True)
        return reject("lookup-failed:" + type(error).__name__)


_LOGOS = None


def _local_logos():
    """Exact name -> known API-Football logo; no substrings or arbitrary first hit."""
    global _LOGOS
    if _LOGOS is not None:
        return _LOGOS
    import glob
    import os
    root = os.path.dirname(os.path.abspath(__file__))
    candidates = {}
    def add(name, logo):
        if isinstance(name, str) and image_url_allowed(logo, logos=True):
            candidates.setdefault(_norm(name), set()).add(logo)
    def walk(obj):
        if isinstance(obj, dict):
            for nk, lk in (("home", "hl"), ("away", "al")):
                add(obj.get(nk), obj.get(lk))
            if isinstance(obj.get("name"), str):
                add(obj["name"], obj.get("logo"))
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    for path in sorted(glob.glob(os.path.join(root, "data", "*.json")) +
                       glob.glob(os.path.join(root, "data", "days", "*.json"))):
        try:
            with open(path, encoding="utf-8") as src:
                walk(json.load(src))
        except (OSError, ValueError):
            pass
    _LOGOS = {k: next(iter(v)) for k, v in candidates.items() if len(v) == 1}
    return _LOGOS


def team_logo(name, football=None, allow_api=False):
    """Local exact identity by default; optional legacy API search is exact-only."""
    if not _title(name):
        return None
    local = _local_logos().get(_norm(name))
    if local:
        return local
    if not allow_api or football is None:
        return None
    try:
        results = football("teams", search=name[:40])
        matches = {t["logo"] for r in results for t in [r.get("team") or {}]
                   if _norm(t.get("name")) == _norm(name) and image_url_allowed(t.get("logo"), logos=True)}
        return next(iter(matches)) if len(matches) == 1 else None
    except Exception:
        return None


def logo_bytes(url):
    if not image_url_allowed(url, logos=True):
        return None
    try:
        return _get(url, timeout=15)
    except Exception:
        return None
