"""Conservative preparation for NEW posts; never fetch or migrate existing posts.

``prepare_content`` returns (title, HTML, description), using Unicode code-point
limits (60/155), not byte limits. Long factual titles are rejected unless removing
an explicitly recognized promotional wrapper is sufficient: a word-boundary cut
alone cannot guarantee that a player, team, qualifier or negation survives.

Blogger v3's Post resource has no native ``searchDescription`` property.
``customMetaData`` is an opaque string, NOT the native Blogger Search Description.
This module does not send either property, insert body <meta> tags, invent schema,
or promise a search-engine snippet. An identifiable existing Article JSON-LD node
can receive the description. Otherwise the description is returned to the caller
only; the existing intro is not duplicated. Setting Blogger's native Search
Description requires a separately supported editorial/UI workflow.
"""
import html as html_lib
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

TITLE_LIMIT = 60
DESCRIPTION_LIMIT = 155
SITE_ROOT = "https://www.fottballcia.com"
NATIVE_SEARCH_DESCRIPTION_SUPPORTED = False
NATIVE_SEARCH_DESCRIPTION_LIMITATION = (
    "Blogger v3 has no native searchDescription field; customMetaData is not "
    "Blogger Search Description. Only existing Article JSON-LD is updated."
)

# No match-report/preview bans here. The existing legacy quality policy is separate.
_PROMO_PREFIX = re.compile(
    r"^(?:عاجل\s*[:：|]\s*|بالتفاصيل\s*[:：|]\s*|"
    r"(?:شاهد|اقرأ)\s*[:：|]\s*|breaking\s*[:：|]\s*)", re.I
)
_PROMO_SUFFIX = re.compile(
    r"\s+(?:\||[-–—])\s*(?:عالم المستديرة|Footballcia|"
    r"التفاصيل كاملة|كل التفاصيل|اقرأ التفاصيل|تابع التفاصيل|"
    r"full details|read more)\s*[.!!؟?]*$", re.I
)
_URL_ATTRS = frozenset({
    "href", "src", "action", "formaction", "poster", "cite", "background",
    "longdesc", "manifest", "profile", "usemap", "xlink:href", "data", "codebase",
})
_ATTR_RE = re.compile(
    r"(?P<name>[^\s=<>/]+)(?P<eq>\s*=\s*)"
    r"(?P<value>\"[^\"]*\"|'[^']*'|[^\s>]+)", re.S
)
_CSS_URL = re.compile(r"(url\(\s*)(['\"]?)(.*?)(\2\s*\))", re.I | re.S)
_ARTICLE_TYPES = frozenset({"Article", "NewsArticle", "BlogPosting", "Report", "ScholarlyArticle"})
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
_SKIP_TAGS = frozenset({"script", "style", "nav", "footer", "header", "figure", "figcaption", "aside", "small"})
_SKIP_CLASSES = re.compile(r"(?:^|[-_\s])(?:post-cover|credit|caption|byline|author|source|related|share|breadcrumb)(?:$|[-_\s])", re.I)


def _space(value):
    return re.sub(r"\s+", " ", value).strip()


def _title(value):
    if not isinstance(value, str):
        raise ValueError("A factual title must be a string")
    clean = _space(html_lib.unescape(value))
    if not clean:
        raise ValueError("A factual title is required")
    # Only whole, anchored wrappers are removed; no entity extraction guesses,
    # synonyms, competition deletion or first-N-word truncation.
    while True:
        shorter = _PROMO_SUFFIX.sub("", _PROMO_PREFIX.sub("", clean)).strip()
        if shorter == clean:
            break
        clean = shorter
    if not clean or len(clean) > TITLE_LIMIT:
        raise ValueError("Title exceeds 60 Unicode characters; supply a shorter factual title preserving names and qualifiers")
    return clean


def _internal_url(value):
    """Rewrite only exact owned hosts/root-relative URLs, preserving URL suffixes."""
    stripped = value.strip()
    if not stripped:
        return value
    # Attribute entities must survive verbatim (especially query-string &amp;).
    decoded = html_lib.unescape(stripped)
    try:
        parsed = urlsplit(decoded)
    except ValueError:
        return value
    if stripped.startswith("/") and not stripped.startswith("//"):
        replacement = SITE_ROOT + stripped
    elif parsed.scheme.lower() in ("http", "https", "") and parsed.hostname and parsed.hostname.lower() in {"www.fottballcia.com", "fottballcia.com"}:
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("Internal URLs must not contain credentials")
        # Keep the raw path/query/fragment, not the entity-decoded URL.
        match = re.match(r"^(?:https?:)?//[^/?#]+(?P<tail>.*)$", stripped, re.I | re.S)
        if not match:
            return value
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Invalid internal URL port") from exc
        authority = SITE_ROOT + (f":{port}" if port not in (None, 80, 443) else "")
        replacement = authority + match.group("tail")
    else:
        return value
    start = len(value) - len(value.lstrip())
    end = len(value.rstrip())
    return value[:start] + replacement + value[end:]


def _srcset(value):
    # URL tokens, including root-relative and protocol-relative candidates; do
    # not split data URIs at their embedded commas or alter width descriptors.
    return re.sub(r"(?<!\S)([^\s,]+)", lambda m: _internal_url(m.group(0)), value)


def _rewrite_tag(raw):
    def replace(match):
        name = match.group("name").lower()
        value = match.group("value")
        quote = value[0] if value[:1] in ("'", '\"') else ""
        inner = value[1:-1] if quote else value
        if name in ("srcset", "imagesrcset"):
            new = _srcset(inner)
        elif name in ("ping", "archive"):
            new = re.sub(r"\S+", lambda m: _internal_url(m.group(0)), inner)
        elif name == "style":
            new = _CSS_URL.sub(lambda m: m.group(1) + m.group(2) + _internal_url(m.group(3)) + m.group(4), inner)
        elif name in _URL_ATTRS or name.startswith("data-"):
            new = _internal_url(inner)
        else:
            return match.group(0)
        if new == inner:
            return match.group(0)
        return match.group("name") + match.group("eq") + quote + new + quote
    return _ATTR_RE.sub(replace, raw)


class _Document(HTMLParser):
    """Record edits by source offsets so untouched HTML remains byte-for-byte."""
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.source = source
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.edits = []
        self.scripts = []
        self.stack = []
        self.paragraphs = []
        self.current_p = None
        self.script = None
        self.feed(source)
        self.close()

    def source_offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        raw = self.get_starttag_text()
        start = self.source_offset()
        rewritten = _rewrite_tag(raw)
        if rewritten != raw:
            self.edits.append((start, start + len(raw), rewritten))
        attributes = dict(attrs)
        classes = attributes.get("class") or ""
        skip = (tag in _SKIP_TAGS or bool(_SKIP_CLASSES.search(classes))
                or "hidden" in attributes or attributes.get("aria-hidden") == "true")
        if tag == "script" and (attributes.get("type") or "").lower().strip() == "application/ld+json":
            self.script = start + len(raw)
        if tag == "p":
            self._finish_p()
            self.current_p = {"parts": [], "skip": skip or any(x[1] for x in self.stack),
                              "explicit": bool(re.search(r"(?:^|\s)(?:intro|lead|article-intro|fc-search-summary)(?:\s|$)", classes)),
                              "outside_link": False}
        if tag not in _VOID:
            self.stack.append((tag, skip))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            self.scripts.append((self.script, self.source_offset()))
            self.script = None
        if tag == "p":
            self._finish_p()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.current_p is not None and not any(x[1] for x in self.stack):
            self.current_p["parts"].append(data)
            if data.strip() and not any(x[0] == "a" for x in self.stack):
                self.current_p["outside_link"] = True

    def _finish_p(self):
        if self.current_p is None:
            return
        p = self.current_p
        text = _space("".join(p["parts"]))
        if (text and not p["skip"] and p["outside_link"]
                and not re.match(r"^(?:بقلم\s*[:：]|آخر تحديث\s*[:：]|المصدر\s*[:：]|اقرأ أيضًا\s*[:：]|photo credit\s*[:：]|by\s+)", text, re.I)):
            self.paragraphs.append((p["explicit"], text))
        self.current_p = None

    def intro(self):
        self._finish_p()
        return next((text for explicit, text in self.paragraphs if explicit),
                    self.paragraphs[0][1] if self.paragraphs else "")


def _article_nodes(value):
    """Only document/graph Article nodes, never nested related-article objects."""
    if isinstance(value, list):
        for item in value:
            yield from _article_nodes(item)
    elif isinstance(value, dict):
        types = value.get("@type", [])
        types = [types] if isinstance(types, str) else types
        if isinstance(types, list) and any(isinstance(t, str) and t.rsplit("/", 1)[-1] in _ARTICLE_TYPES for t in types):
            yield value
        if isinstance(value.get("@graph"), list):
            yield from _article_nodes(value["@graph"])


def _selected_article(document, title, clean_title):
    candidates = []
    for start, end in document.scripts:
        try:
            root = json.loads(document.source[start:end])
        except (ValueError, TypeError):
            continue  # Malformed or non-JSON scripts are preserved, never "repaired".
        for node in _article_nodes(root):
            headline = node.get("headline")
            # A clearly different article is not the current post.
            matches = isinstance(headline, str) and _space(html_lib.unescape(headline)) in {title, clean_title}
            candidates.append((matches, start, end, root, node))
    matching = [candidate for candidate in candidates if candidate[0]]
    if len(matching) == 1:
        return matching[0]
    if len(candidates) == 1 and not candidates[0][4].get("headline"):
        return candidates[0]
    return None  # Ambiguous: do not change another article's metadata.


def _description(value):
    if not isinstance(value, str):
        raise ValueError("A provided description must be a string")
    value = _space(html_lib.unescape(value))
    if not value:
        return ""
    if len(value) <= DESCRIPTION_LIMIT:
        return value
    # No ellipsis or invented ending; keep a verbatim whole-word prefix. Do not
    # publish a partial word when a single token itself exceeds the limit.
    words = []
    for word in value.split():
        if len(" ".join(words + [word])) > DESCRIPTION_LIMIT:
            break
        words.append(word)
    if not words:
        raise ValueError("Description has no whole word within 155 characters")
    return " ".join(words)


def prepare_content(title, html, description=None):
    """Prepare a NEW post, or raise before publication if a safe title is impossible.

    Description precedence: explicit nonblank argument, identifiable Article
    JSON-LD description, then the real opening paragraph (not a cover/byline).
    No intro or metadata is invented if all three are absent; return an empty
    description. Absence does not authorize copying the title as a description.
    """
    clean_title = _title(title)
    if not isinstance(html, str):
        raise ValueError("Article HTML must be a string")
    document = _Document(html)
    selected = _selected_article(document, _space(html_lib.unescape(title)), clean_title)
    if description is not None and not isinstance(description, str):
        raise ValueError("A provided description must be a string")
    explicit = _description(description) if description is not None else ""
    existing = selected[4].get("description") if selected else None
    desc = explicit or (_description(existing) if isinstance(existing, str) else "") or _description(document.intro())
    if selected and desc:
        _, start, end, root, node = selected
        changed = node.get("description") != desc
        node["description"] = desc
        if changed:
            safe_json = json.dumps(root, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            document.edits.append((start, end, safe_json))
    content = html
    for start, end, replacement in sorted(document.edits, reverse=True):
        content = content[:start] + replacement + content[end:]
    return clean_title, content, desc


def gulf_priority(item):
    """Stable ascending sort key: Saudi (0), AFC/Asian Cup (1), Ronaldo (2),
    transfers (3), other (4). Equal keys preserve caller input order with sorted().
    This is a lexical topic hint, NOT a factual/importance/eligibility validator;
    it does not modify the legacy news collector or quality bans.

    Accept a string, a candidate mapping, or the legacy five-field RSS tuple.
    """
    def text(value):
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            return " ".join(text(value.get(key)) for key in (
                "title", "summary", "description", "category", "competition", "league", "tags", "name"))
        if isinstance(value, (list, tuple)):
            return " ".join(text(part) for part in value)
        return ""
    if isinstance(item, tuple) and len(item) == 5 and isinstance(item[0], (int, float)):
        item = item[3:]
    value = re.sub(r"[\u064b-\u065f\u0670\u0640]", "", text(item)).casefold()
    patterns = (
        r"(?<!\w)(?:saudi(?: arabia)?|saudi pro league|roshn|السعودي(?:ة)?|الدوري السعودي|دوري روشن|المنتخب السعودي)(?!\w)",
        r"(?<!\w)(?:afc|asian cup|كأس آسيا|كاس اسيا|كأس أمم آسيا|كاس امم اسيا|دوري أبطال آسيا|دوري ابطال اسيا)(?!\w)",
        r"(?<!\w)(?:cristiano ronaldo|ronaldo|رونالدو|كريستيانو)(?!\w)",
        r"(?<!\w)(?:transfers?|signings?|loan|انتقالات|انتقال|صفقة|صفقات|تعاقد|إعارة|اعارة|تجديد عقد)(?!\w)",
    )
    return next((rank for rank, pattern in enumerate(patterns) if re.search(pattern, value)), 4)
