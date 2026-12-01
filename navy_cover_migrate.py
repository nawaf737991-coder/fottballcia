"""Pure, deterministic navy-v1 cover migration; no I/O or publishing.

Public API:
    first_cover(content) -> dict (or {} without an article img)
    migrate_cover(content, new_url, title) -> (new_content, audit_metadata)

Only the first article img, its post-cover marker, and a wrapping anchor that
actually links to that image are edited. Embeds, comments, scripts, later images,
and unrelated HTML remain byte-for-byte identical (for the same input encoding).
JSON-LD edits replace individual URL string literals inside matching image fields
of NewsArticle/SportsEvent, never serialize the script or the article. Invalid or
ambiguous JSON-LD is left alone and reported in metadata["warnings"].

An existing navy marker on a post-cover ancestor counts as a marker. Existing
alt text and unrelated inline styles, including display:none, are preserved.
Old small width/height caps on the cover become responsive. A missing alt uses
title; an article without an image gets a new cover prepended. No image
rendering, URL fetching, Blogger operations, environment reads, or clock use.
"""
from __future__ import annotations

from dataclasses import dataclass
from html import escape, unescape
from html.parser import HTMLParser
import json
import re
from typing import Any
from urllib.parse import parse_qsl, urlsplit


VERSION = "navy-v1"
WIDTH, HEIGHT = 1200, 675
TARGET_BASE = (
    "https://nawaf737991-coder.github.io/fottballcia/img/navy-backfill-v1/"
)
_TARGET = re.compile(re.escape(TARGET_BASE) + r"[0-9]+\.jpg(?:\?[^\s#<>\"'\\]*)?", re.ASCII)
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_INERT = frozenset(("iframe", "script", "style", "template", "textarea", "title", "noscript"))
_LAZY_CLASSES = frozenset(("lazy", "lazyload", "lazyloading", "lazyloaded", "lozad", "b-lazy"))
_STALE = frozenset((
    "srcset", "sizes", "data-srcset", "data-sizes", "data-src", "data-original",
    "data-original-src", "data-original-srcset", "data-original-set",
    "data-original-width", "data-original-height", "data-lazy", "data-lazyload",
    "data-lazy-src", "data-lazy-srcset", "data-lazy-sizes", "data-lazysrc",
    "data-echo", "data-ll-status", "data-flickity-lazyload",
    "data-flickity-lazyload-srcset", "lazy-src", "lazysrc",
))
_OLD_SOURCE_ATTRS = ("src", "data-original", "data-src", "data-original-src",
                     "data-lazy-src", "data-lazysrc", "lazy-src", "lazysrc",
                     "data-echo", "data-flickity-lazyload")
_ATTRIBUTE = re.compile(
    r"(?P<space>\s+)(?P<name>[^\s/=>]+)"
    r"(?:\s*=\s*(?:\"(?P<double>[^\"]*)\"|'(?P<single>[^']*)'|(?P<bare>[^\s>]+)))?",
    re.DOTALL,
)


class CoverMigrationError(ValueError):
    """Unsafe target URL or unsupported first-image markup; do not publish."""


@dataclass(frozen=True)
class _Attr:
    name: str
    value: str
    start: int
    end: int
    name_start: int
    value_start: int | None
    value_end: int | None
    quote: str


@dataclass
class _Tag:
    name: str
    start: int
    end: int
    raw: str
    values: dict[str, str]
    protected: bool = False


@dataclass
class _Cover:
    image: _Tag
    wrapper: _Tag | None
    anchor: _Tag | None


def _require_text(content: str) -> None:
    if not isinstance(content, str):
        raise TypeError("content must be a str")


def _validate_url(url: str) -> None:
    # Exact owner/path, numeric post id, no userinfo/ports/fragment/path escaping.
    # Query strings are permitted, but raw control/markup characters are not.
    if (not isinstance(url, str) or not _TARGET.fullmatch(url)
            or any(ord(c) < 33 or ord(c) == 127 or c.isspace() for c in url)
            or re.search(r"%(?![0-9a-fA-F]{2})", url)):
        raise CoverMigrationError("new_url must be " + TARGET_BASE + "<numericid>.jpg (optional query)")


class _Document(HTMLParser):
    def __init__(self, content: str):
        super().__init__(convert_charrefs=False)
        self.content = content
        self.lines = [0] + [m.end() for m in re.finditer("\n", content)]
        self.stack: list[_Tag] = []
        self.cover: _Cover | None = None
        self.scripts: list[tuple[int, int]] = []
        self.feed(content)
        self.close()

    def source_offset(self) -> int:
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, True)

    def _start(self, tag, attrs, closed):
        start = self.source_offset()
        raw = self.get_starttag_text()
        # Match browser/HTMLParser first-attribute semantics, including duplicates.
        values: dict[str, str] = {}
        for name, value in attrs:
            values.setdefault(name, value or "")
        classes = values.get("class", "").lower().split()
        protected = (any(parent.protected for parent in self.stack)
                     or tag in _INERT
                     or any(c.startswith("twitter-") for c in classes))
        current = _Tag(tag, start, start + len(raw), raw, values, protected)
        if tag == "img" and not protected and self.cover is None:
            wrapper = next((p for p in reversed(self.stack)
                            if "post-cover" in p.values.get("class", "").split()), None)
            anchor = next((p for p in reversed(self.stack) if p.name == "a"), None)
            self.cover = _Cover(current, wrapper, anchor)
        if not closed and tag not in _VOID:
            self.stack.append(current)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            parent = self.stack[i]
            if parent.name != tag:
                continue
            if tag == "script":
                mime = parent.values.get("type", "").split(";", 1)[0].strip().lower()
                # A script itself is inert; its ancestors must not be an embed.
                if (mime == "application/ld+json" and "src" not in parent.values
                        and not any(p.protected for p in self.stack[:i])):
                    self.scripts.append((parent.end, self.source_offset()))
            del self.stack[i:]
            break


def _cover_info(cover: _Cover | None) -> dict[str, Any]:
    if cover is None:
        return {}
    image, wrapper, anchor = cover.image, cover.wrapper, cover.anchor
    marker = image.values.get("data-cover", "") or (
        wrapper.values.get("data-cover", "") if wrapper else "")
    return {
        "src": image.values.get("src", ""), "marker": marker, "version": marker,
        "width": image.values.get("width", ""), "height": image.values.get("height", ""),
        "alt": image.values.get("alt", ""), "start": image.start, "end": image.end,
        "anchor_href": anchor.values.get("href", "") if anchor else "",
        "attributes": dict(image.values),
    }


def first_cover(content: str) -> dict[str, Any]:
    """Describe the first article img; return {} if absent.

    src/marker/version/width/height are decoded strings. start/end are character
    offsets into the original HTML, not UTF-8 byte offsets. marker also recognizes
    data-cover on the nearest post-cover ancestor. Embedded Twitter/iframe/inert
    content is excluded, as it is not an article cover.
    """
    _require_text(content)
    return _cover_info(_Document(content).cover)


def _apply(content: str, edits: list[tuple[int, int, str]]) -> str:
    cursor = 0
    parts = []
    for start, end, value in sorted(edits, key=lambda e: (e[0], e[1])):
        if start < cursor or end < start:
            raise CoverMigrationError("overlapping source edits")
        parts.extend((content[cursor:start], value))
        cursor = end
    parts.append(content[cursor:])
    return "".join(parts)


def _attributes(raw: str) -> tuple[list[_Attr], int]:
    opening = re.match(r"<[A-Za-z][^\s/>]*", raw)
    if opening is None:
        raise CoverMigrationError("unsupported cover tag")
    pos = opening.end()
    result = []
    while pos < len(raw):
        match = _ATTRIBUTE.match(raw, pos)
        if match is None:
            if re.fullmatch(r"\s*/?>", raw[pos:]):
                break
            raise CoverMigrationError("unsupported cover attribute syntax")
        field = next((n for n in ("double", "single", "bare")
                      if match.group(n) is not None), None)
        quote = '"' if field == "double" else "'" if field == "single" else ""
        result.append(_Attr(
            match.group("name").lower(), unescape(match.group(field)) if field else "",
            match.start(), match.end(), match.start("name"),
            match.start(field) if field else None, match.end(field) if field else None,
            quote,
        ))
        pos = match.end()
    # Do not mistake a trailing slash inside an unquoted value for '/>'.
    insert = len(raw) - 1
    if raw.endswith("/>") and (not result or result[-1].end <= len(raw) - 2):
        insert -= 1
    return result, insert


def _rewrite_tag(tag: _Tag, updates: dict[str, str], remove: set[str] | None = None
                 ) -> tuple[str, list[str]]:
    attrs, insert = _attributes(tag.raw)
    remove = remove or set()
    found = set()
    removed = []
    edits = []
    for attr in attrs:
        if attr.name in remove or (attr.name in updates and attr.name in found):
            edits.append((attr.start, attr.end, ""))
            removed.append(attr.name)
            continue
        if attr.name not in updates:
            continue
        found.add(attr.name)
        value = updates[attr.name]
        if attr.value == value and attr.value_start is not None:
            continue
        encoded = escape(value, quote=True)
        if attr.value_start is None:
            edits.append((attr.name_start, attr.end,
                          tag.raw[attr.name_start:attr.end] + '="' + encoded + '"'))
        elif attr.quote:
            edits.append((attr.value_start, attr.value_end, encoded))
        else:
            edits.append((attr.value_start, attr.value_end, '"' + encoded + '"'))
    extra = "".join(' ' + k + '="' + escape(v, quote=True) + '"'
                    for k, v in updates.items() if k not in found)
    if extra:
        edits.append((insert, insert, extra))
    return _apply(tag.raw, edits), removed


def _cover_style(style: str) -> str:
    """Lift old logo/thumbnail size caps, preserving unrelated CSS literally."""
    boundaries = []
    start = 0
    quote = ""
    depth = 0
    comment = False
    escaped = False
    for i, char in enumerate(style):
        if comment:
            if char == "/" and i and style[i - 1] == "*":
                comment = False
            continue
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
        elif char == "/" and i + 1 < len(style) and style[i + 1] == "*":
            comment = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == ";" and depth == 0:
            boundaries.append((start, i))
            start = i + 1
    boundaries.append((start, len(style)))
    edits = []
    for start, end in boundaries:
        match = re.fullmatch(
            r"\s*(?P<name>(?:max-|min-)?(?:width|height))\s*:\s*"
            r"(?P<value>[0-9]+(?:\.[0-9]+)?(?:px|pt|em|rem|cm|mm|in|ex|ch|%)?)"
            r"\s*(?:!\s*important)?\s*", style[start:end], re.I,
        )
        if not match:
            continue
        name, value = match.group("name").lower(), match.group("value").lower()
        if name.startswith("min-"):
            continue
        number = float(re.match(r"[0-9]+(?:\.[0-9]+)?", value).group())
        limit = 1200 if name.endswith("width") else 675
        unit = re.sub(r"^[0-9]+(?:\.[0-9]+)?", "", value)
        small = (0 < number < (100 if unit == "%" else limit)
                 if unit in ("", "px", "%") else number > 0)
        if not small:
            continue
        replacement = "100%" if name.endswith("width") else "none" if name.startswith("max-") else "auto"
        edits.append((start + match.start("value"), start + match.end("value"), replacement))
    if not edits:
        return style
    result = _apply(style, edits)
    # Add responsive dimensions only when a real old size constraint was lifted.
    # Existing auto/100% declarations need not be rewritten.
    names = set(re.findall(r"(?:^|;)\s*(width|height)\s*:", style, re.I))
    extra = [name + ":" + value for name, value in (("width", "100%"), ("height", "auto"))
             if name not in {n.lower() for n in names}]
    if extra:
        result += ("" if result.rstrip().endswith(";") else ";") + ";".join(extra)
    return result


def _blogger_identity(url: str) -> tuple | None:
    try:
        parsed = urlsplit("https:" + url if url.startswith("//") else url)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme not in ("http", "https") or parsed.username or parsed.password
                or parsed.port is not None):
            return None
        if re.fullmatch(r"(?:[1-4]\.)?bp\.blogspot\.com", host):
            host = "bp.blogspot.com"
        elif host != "blogger.googleusercontent.com" and not re.fullmatch(r"lh[3-6]\.googleusercontent\.com", host):
            return None
        path = parsed.path
        # Blogger legacy and current filename-based resize segments.
        path = re.sub(r"/(?:s[0-9]+|w[0-9]+(?:-h[0-9]+)?|h[0-9]+)"
                      r"(?:-[A-Za-z0-9]+)*/(?=[^/]+$)", "/", path)
        # Modern googleusercontent image-id URLs may carry '=w640-h360' suffixes.
        path = re.sub(r"=(?:s|w|h)[0-9]+(?:-[A-Za-z0-9]+)*$", "", path)
        query = tuple(sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                             if k.lower() not in {"imgmax", "w", "h", "width", "height", "sz", "s"}))
        return host, path, query
    except ValueError:
        return None


def _same_cover(url: str, old_urls: tuple[str, ...]) -> bool:
    for old in old_urls:
        if url == old:
            return True
        identity = _blogger_identity(old)
        if identity is not None and identity == _blogger_identity(url):
            return True
    return False


@dataclass
class _JSONNode:
    value: Any
    start: int
    end: int
    members: dict[str, "_JSONNode"] | None = None
    items: list["_JSONNode"] | None = None


class _JSONSpans:
    """Locate literals after json.loads validation, without reserializing JSON."""
    def __init__(self, text: str):
        self.text = text
        self.decoder = json.JSONDecoder()
        self.pos = 0

    def whitespace(self):
        while self.pos < len(self.text) and self.text[self.pos] in " \t\r\n":
            self.pos += 1

    def node(self) -> _JSONNode:
        self.whitespace()
        start = self.pos
        char = self.text[start]
        if char == "{":
            self.pos += 1
            members = {}
            self.whitespace()
            while self.text[self.pos] != "}":
                key, self.pos = self.decoder.raw_decode(self.text, self.pos)
                self.whitespace()
                self.pos += 1  # colon; syntax already validated by json.loads
                if key in members:
                    raise ValueError("duplicate JSON object key")
                members[key] = self.node()
                self.whitespace()
                if self.text[self.pos] != ",":
                    break
                self.pos += 1
                self.whitespace()
            self.pos += 1
            return _JSONNode({k: v.value for k, v in members.items()}, start, self.pos,
                             members=members)
        if char == "[":
            self.pos += 1
            items = []
            self.whitespace()
            while self.text[self.pos] != "]":
                items.append(self.node())
                self.whitespace()
                if self.text[self.pos] != ",":
                    break
                self.pos += 1
            self.pos += 1
            return _JSONNode([v.value for v in items], start, self.pos, items=items)
        value, self.pos = self.decoder.raw_decode(self.text, self.pos)
        return _JSONNode(value, start, self.pos)


def _schema_type(value: Any) -> bool:
    types = value if isinstance(value, list) else [value]
    return any(isinstance(t, str) and t in {
        "NewsArticle", "SportsEvent", "https://schema.org/NewsArticle",
        "http://schema.org/NewsArticle", "https://schema.org/SportsEvent",
        "http://schema.org/SportsEvent",
    } for t in types)


def _jsonld_edits(content: str, scripts: list[tuple[int, int]], old_urls: tuple[str, ...],
                  new_url: str) -> tuple[list[tuple[int, int, str]], list[str]]:
    result = []
    warnings = []
    if not old_urls:
        return result, warnings
    blocked = {"logo", "headline", "description", "datePublished", "dateModified",
               "startDate", "endDate", "uploadDate"}
    url_keys = {"url", "contentUrl", "@id", "thumbnailUrl", "image"}
    for start, end in scripts:
        text = content[start:end]
        try:
            # Validate the whole document, including trailing tokens and syntax.
            json.loads(text, parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))
            root = _JSONSpans(text).node()
            replacements: dict[tuple[int, int], str] = {}

            def image_literals(node: _JSONNode):
                if isinstance(node.value, str):
                    if node.value != new_url and _same_cover(node.value, old_urls):
                        replacements[(start + node.start, start + node.end)] = json.dumps(new_url)
                elif node.items is not None:
                    for child in node.items:
                        image_literals(child)
                elif node.members is not None:
                    for key, child in node.members.items():
                        if key in url_keys:
                            image_literals(child)

            def walk(node: _JSONNode):
                if node.members is not None:
                    if _schema_type(node.value.get("@type")) and "image" in node.members:
                        image_literals(node.members["image"])
                    for key, child in node.members.items():
                        if key not in blocked and key != "image":
                            walk(child)
                elif node.items is not None:
                    for child in node.items:
                        walk(child)

            walk(root)
            result.extend((a, b, value) for (a, b), value in replacements.items())
        except (ValueError, TypeError, RecursionError, IndexError):
            warnings.append(f"jsonld_skipped_at_{start}: invalid, duplicate-key or unsupported JSON")
    return result, warnings


def migrate_cover(content: str, new_url: str, title: str) -> tuple[str, dict[str, Any]]:
    """Return edited HTML and JSON-serializable audit metadata; never perform I/O.

    Raises CoverMigrationError (a ValueError) for an unapproved destination or
    unsupported first-cover attribute syntax. An already-correct target and
    marker are unchanged; repeated calls are deterministic and idempotent.
    Other JSON-LD images are not guessed/replaced if they do not match the cover.
    """
    _require_text(content)
    _validate_url(new_url)
    if not isinstance(title, str):
        raise TypeError("title must be a str")
    document = _Document(content)
    cover = document.cover
    before = _cover_info(cover)
    metadata: dict[str, Any] = {
        "changed": False, "action": "unchanged", "old_src": before.get("src", ""),
        "new_src": new_url, "old_marker": before.get("marker", ""), "marker": VERSION,
        "version": VERSION, "width": WIDTH, "height": HEIGHT,
        "anchor_updated": False, "wrapper_updated": False, "style_updated": False, "jsonld_updates": 0,
        "removed_attributes": [], "warnings": [], "before": before,
    }
    edits: list[tuple[int, int, str]] = []
    if cover is None:
        image = ('<div class="post-cover" data-cover="' + VERSION + '">'
                 '<img src="' + escape(new_url, quote=True) + '" alt="' + escape(title, quote=True)
                 + '" width="1200" height="675" data-cover="' + VERSION + '" /></div>\n')
        edits.append((0, 0, image))
    else:
        image = cover.image
        updates = {"src": new_url, "width": str(WIDTH), "height": str(HEIGHT)}
        # Existing valid wrapper-only markers are already approved; do not churn.
        if ("data-cover" in image.values or not cover.wrapper
                or cover.wrapper.values.get("data-cover") != VERSION):
            updates["data-cover"] = VERSION
        if "alt" not in image.values:
            updates["alt"] = title
        remove = set(_STALE.intersection(image.values))
        if "style" in image.values:
            responsive = _cover_style(image.values["style"])
            if responsive != image.values["style"]:
                updates["style"] = responsive
                metadata["style_updated"] = True
        if image.values.get("loading", "").lower() == "lazy":
            remove.add("loading")
        classes = image.values.get("class", "").split()
        if any(c.lower() in _LAZY_CLASSES for c in classes):
            kept = [c for c in classes if c.lower() not in _LAZY_CLASSES]
            if kept:
                updates["class"] = " ".join(kept)
            else:
                remove.add("class")
        raw, removed = _rewrite_tag(image, updates, remove)
        metadata["removed_attributes"] = sorted(set(removed))
        if raw != image.raw:
            edits.append((image.start, image.end, raw))
        old_urls = tuple(dict.fromkeys(image.values[k] for k in _OLD_SOURCE_ATTRS
                                       if image.values.get(k)))
        anchor_matches = bool(cover.anchor and cover.anchor.values.get("href")
                              and _same_cover(cover.anchor.values["href"], old_urls))
        if cover.wrapper:
            wrapper_updates = {"data-cover": VERSION}
            if anchor_matches and cover.wrapper is cover.anchor:
                wrapper_updates["href"] = new_url
                metadata["anchor_updated"] = cover.anchor.values.get("href") != new_url
            raw, _ = _rewrite_tag(cover.wrapper, wrapper_updates)
            if raw != cover.wrapper.raw:
                edits.append((cover.wrapper.start, cover.wrapper.end, raw))
                metadata["wrapper_updated"] = True
        if anchor_matches and cover.anchor is not cover.wrapper:
            raw, _ = _rewrite_tag(cover.anchor, {"href": new_url})
            if raw != cover.anchor.raw:
                edits.append((cover.anchor.start, cover.anchor.end, raw))
                metadata["anchor_updated"] = True
        schema_edits, warnings = _jsonld_edits(content, document.scripts, old_urls, new_url)
        edits.extend(schema_edits)
        metadata["jsonld_updates"] = len(schema_edits)
        metadata["warnings"] = warnings
    result = _apply(content, edits)
    metadata["changed"] = result != content
    metadata["action"] = ("inserted" if cover is None else "updated") if result != content else "unchanged"
    metadata["after"] = first_cover(result)
    return result, metadata
