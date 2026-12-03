#!/usr/bin/env python3
"""Manual existing-Posts maintenance. No creation, lifecycle or URL mutations.

plan (default) is read-only. backup-uploaded binds a numeric uploaded artifact
ID to this run/attempt and exact plan. apply never retries writes. All artifacts
contain private bodies; retain privately. description is editorial validation
metadata only (Blogger v3 has no writable search-description field).

Update-only opt-ins: maintenance_kind='correction' validates at least 100 real
prose words; default 'enrichment' still uses the unchanged new-article policy.
metadata_refresh requires metadata_modified_at and validates proposed existing
Article metadata, never synthesizing HTML. media_replacements authorizes one
exact reviewed passive cover and, with refresh, its derived NewsArticle.image
source mapping. These operation fields are never Blogger PATCH fields.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlencode, unquote
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import editorial_policy as policy
from editorial_policy import validate_article
try:
    from tools.repair_brand_identity import (atomic, dump, load, digest, encoded,
                                            now, run_identity, listing, metadata, same,
                                            prove_status, backup_hashes)
except ImportError:
    from repair_brand_identity import (atomic, dump, load, digest, encoded,
                                      now, run_identity, listing, metadata, same,
                                      prove_status, backup_hashes)

BLOG_ID = '2569963419903354616'
SITE = 'https://www.fottballcia.com'
DEFAULT_PLAN = 'content/content_remediation_plan.json'
DEFAULT_OUT = 'artifacts/content-remediation'
BROKEN = (
    SITE + '/2026/11/arsenal-booed-after-another-home-wsl.html',
    SITE + '/2026/08/blog-post_315.html',
    SITE + '/2026/08/ollie-watkins-al-hilals-new-striker.html',
)
STATUSES = ('LIVE', 'DRAFT', 'SCHEDULED')
LIMITATIONS = [
    'Existing Posts only; Pages, theme and external resources are not modified.',
    'description is validation-only; include intended metadata in complete content HTML.',
    'Editorial factual accuracy and evidence require human review; no prose is generated.',
    'Media/scripts remain protected except explicit reviewed covers and exact opted-in Article metadata; SportsEvent/executable scripts stay verbatim.',
    'Ambiguous writes are never retried; inspect private receipts and reconcile fresh state.',
]


class Refused(ValueError):
    """Safe, actionable error code without private response bodies."""


class NotFound(RuntimeError):
    pass


def require(ok, code):
    if not ok:
        raise Refused(code)


def normalize_url(value):
    """Owned absolute HTTP(S), canonical host, exact decoded path; drop query/fragment."""
    try:
        p = urlsplit(value)
        if (p.scheme.lower() not in ('http', 'https') or
                p.hostname not in ('www.fottballcia.com', 'fottballcia.com') or
                p.username is not None or p.password is not None or
                p.port not in (None, 80 if p.scheme.lower() == 'http' else 443)):
            return None
        return unquote(p.path)
    except (ValueError, TypeError):
        return None


class SourceHTML(HTMLParser):
    """Offsets into ORIGINAL source; never serialize HTML."""
    def __init__(self, text, targets=()):
        super().__init__(convert_charrefs=True)
        self.text = text
        self.lines = [0]
        self.lines.extend(m.end() for m in re.finditer('\n', text))
        self.targets = set(targets)
        self.anchors = []
        self.edits = []
        self.protected = Counter()
        self.active = Counter()
        self.blocks = []
        self.scripts = []
        self.images = []
        self.hrefs = []
        self.unsafe = False
        self.feed(text)
        self.close()
        require(not any(hit for _, hit in self.anchors), 'UNBALANCED_TARGET_ANCHOR')
        require(not self.blocks, 'UNBALANCED_PROTECTED_MEDIA')

    def source_offset(self):
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self.source_offset()
        raw = self.get_starttag_text()
        a = dict(attrs)
        # Browsers can use the FIRST duplicate attribute; dict(attrs) uses the
        # last. Never allow a disguised executable script through JSON-LD checks.
        if tag == 'script' and len(a) != len(attrs):
            self.unsafe = True
        for key, value in attrs:
            if value is not None and key in ('href', 'src', 'action', 'formaction', 'data', 'xlink:href'):
                clean = re.sub(r'[\x00-\x20]+', '', value).lower()
                if clean.startswith(('javascript:', 'vbscript:')):
                    self.unsafe = True
        if any(key.startswith('on') for key, _ in attrs) or tag in ('object', 'embed', 'base', 'form') or (tag == 'meta' and 'http-equiv' in a):
            self.active[raw] += 1
        if tag == 'a':
            self.hrefs.extend(value for key, value in attrs if key == 'href' and value)
            hit = any(normalize_url(value) in self.targets for key, value in attrs if key == 'href' and value)
            self.anchors.append((a.get('href'), hit))
            if hit:
                self.edits.append((start, start + len(raw)))
        if tag in ('img', 'source', 'embed', 'track'):
            self.protected[raw] += 1
            # Preserve linked-image destinations, except explicitly removed links.
            if tag == 'img':
                self.images.append(raw)
                for href, hit in self.anchors:
                    if href and not hit:
                        self.protected['MEDIA-HREF:' + href] += 1
        if tag in ('iframe', 'blockquote', 'script', 'video', 'audio', 'object'):
            self.blocks.append((tag, start, a))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in ('a', 'iframe', 'blockquote', 'script', 'video', 'audio', 'object'):
            # Self-closing active/protected blocks are ambiguous HTML; fail closed.
            require(False, 'SELF_CLOSING_PROTECTED_TAG')

    def handle_endtag(self, tag):
        start = self.source_offset()
        end = self.text.find('>', start) + 1
        require(end > start, 'INVALID_END_TAG')
        if tag == 'a' and self.anchors:
            _, hit = self.anchors.pop()
            if hit:
                self.edits.append((start, end))
        if tag in ('iframe', 'blockquote', 'script', 'video', 'audio', 'object'):
            require(bool(self.blocks) and self.blocks[-1][0] == tag, 'MISNESTED_PROTECTED_MEDIA')
            _, begin, attrs = self.blocks.pop()
            raw = self.text[begin:end]
            if tag == 'script':
                self.scripts.append((raw, attrs))
            else:
                self.protected[raw] += 1


def unwrap(content, targets):
    parsed = SourceHTML(content, targets)
    cursor, parts = 0, []
    for start, end in sorted(parsed.edits):
        require(start >= cursor, 'OVERLAPPING_SOURCE_EDIT')
        parts.append(content[cursor:start])
        cursor = end
    parts.append(content[cursor:])
    return ''.join(parts), len(parsed.edits) // 2


def https_url(value):
    """An ordinary absolute HTTPS URL, never credentials or browser fixups."""
    if not isinstance(value, str) or re.search(r'[\s\x00-\x20\x7f\\]', value):
        return False
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == 'https' and bool(parsed.hostname) and
                parsed.username is None and parsed.password is None and parsed.port in (None, 443))
    except ValueError:
        return False


def evidence(value):
    return isinstance(value, list) and bool(value) and all(https_url(url) for url in value)


def metadata_context_valid(context):
    require(isinstance(context, dict) and {'title', 'metadata_modified_at'} <= set(context) and
            set(context) <= {'title', 'description', 'metadata_modified_at'} and
            isinstance(context['title'], str) and bool(context['title'].strip()), 'METADATA_CONTEXT_INVALID')
    stamp = context['metadata_modified_at']
    require(isinstance(stamp, str) and bool(re.fullmatch(
        r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})', stamp)),
        'EXPLICIT_ISO_METADATA_MODIFIED_AT_REQUIRED')
    try:
        require(datetime.fromisoformat(stamp.replace('Z', '+00:00')).tzinfo is not None,
                'EXPLICIT_ISO_METADATA_MODIFIED_AT_REQUIRED')
    except ValueError:
        raise Refused('EXPLICIT_ISO_METADATA_MODIFIED_AT_REQUIRED') from None
    require('description' not in context or isinstance(context['description'], str), 'METADATA_DESCRIPTION_INVALID')


class SafeCover(HTMLParser):
    """Small passive HTML allowlist for an explicitly reviewed cover fragment."""
    TAGS = {'div', 'p', 'a', 'img', 'figure', 'figcaption', 'span', 'br', 'small', 'em', 'strong', 'b', 'i'}
    COMMON = {'class', 'id', 'style', 'title', 'dir', 'lang', 'align', 'data-ph', 'data-cover'}
    ATTRS = {'img': {'src', 'alt', 'width', 'height', 'border', 'loading', 'decoding',
                     'data-original-height', 'data-original-width', 'fetchpriority', 'referrerpolicy'},
             'a': {'href', 'target', 'rel', 'imageanchor'}}
    CSS = {'text-align', 'margin', 'margin-left', 'margin-right', 'margin-top', 'margin-bottom',
           'padding', 'border', 'border-width', 'border-style', 'border-color', 'display',
           'float', 'clear', 'width', 'height', 'max-width', 'max-height', 'vertical-align',
           'font-size', 'font-weight', 'line-height', 'color', 'background-color',
           'border-radius', 'object-fit'}

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        # HTMLParser can silently discard an unfinished '<script' on close().
        # Remove only complete lexical tags, respecting quoted attribute values.
        residue = re.sub(r'''<(?:[^<>"']|"[^"]*"|'[^']*')*>''', '', text)
        require('<' not in residue, 'INCOMPLETE_REVIEWED_COVER_MARKUP')
        self.stack, self.images, self.sources = [], 0, []
        self.feed(text)
        self.close()
        require(not self.stack and self.images > 0, 'COMPLETE_REVIEWED_COVER_WITH_IMAGE_REQUIRED')

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        require(tag in self.TAGS and len(a) == len(attrs) and
                set(a) <= self.COMMON | self.ATTRS.get(tag, set()) and
                all(isinstance(value, str) for value in a.values()), 'UNSAFE_REVIEWED_COVER_HTML')
        for key in ('src', 'href'):
            require(key not in a or https_url(a[key]), 'UNSAFE_REVIEWED_COVER_URL')
        if 'style' in a:
            for declaration in a['style'].split(';'):
                if not declaration.strip():
                    continue
                key, sep, value = declaration.partition(':')
                require(sep and key.strip().lower() in self.CSS and
                        bool(re.fullmatch(r'[-#a-zA-Z0-9\s.,%!()]+', value)) and
                        all(fn.lower() in {'min', 'max', 'calc', 'clamp'}
                            for fn in re.findall(r'([a-zA-Z-]+)\s*\(', value)) and
                        not re.search(r'expression|javascript|vbscript|behavior|binding', value, re.I),
                        'UNSAFE_REVIEWED_COVER_STYLE')
        if tag == 'img':
            require(https_url(a.get('src')), 'HTTPS_REVIEWED_IMAGE_REQUIRED')
            self.images += 1
            self.sources.append(a['src'])
        if tag not in policy.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        require(tag in policy.VOID, 'AMBIGUOUS_REVIEWED_COVER_HTML')
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        require(bool(self.stack) and self.stack[-1] == tag, 'UNBALANCED_REVIEWED_COVER_HTML')
        self.stack.pop()

    def handle_comment(self, data):
        require(False, 'REVIEWED_COVER_COMMENTS_FORBIDDEN')

    def handle_decl(self, decl):
        require(False, 'REVIEWED_COVER_DECLARATIONS_FORBIDDEN')

    def handle_pi(self, data):
        require(False, 'REVIEWED_COVER_DECLARATIONS_FORBIDDEN')

    def unknown_decl(self, data):
        require(False, 'REVIEWED_COVER_DECLARATIONS_FORBIDDEN')

    def handle_data(self, data):
        # An incomplete trailing '<script' must not be completed by surrounding
        # proposed HTML after this fragment is independently validated.
        require('<' not in data, 'INCOMPLETE_REVIEWED_COVER_MARKUP')


def validate_replacements(replacements):
    # This authorization repairs one reviewed cover, not an arbitrary media feed.
    require(isinstance(replacements, list) and len(replacements) <= 1, 'ONE_REVIEWED_COVER_ONLY')
    for item in replacements:
        require(isinstance(item, dict) and set(item) == {'before', 'after', 'reason', 'evidence_urls'},
                'MEDIA_REPLACEMENT_KEYS')
        require(all(isinstance(item[key], str) and bool(item[key].strip()) for key in ('before', 'after', 'reason')) and
                item['before'] != item['after'] and evidence(item['evidence_urls']), 'REVIEWED_MEDIA_EVIDENCE_REQUIRED')
        SafeCover(item['before'])
        SafeCover(item['after'])


# Retain the entire source spelling except the values of existing alt/title.
IMAGE_ATTR = re.compile(r'''([^\s=/>]+)(\s*=\s*)(?:"([^"]*)"|'([^']*)'|([^\s>]+))''')


def image_metadata_match(original, proposed, title):
    def values(raw):
        parsed = SourceHTML(raw)
        require(len(parsed.images) == 1, 'INVALID_METADATA_IMAGE')
        # HTMLParser exposes decoded values and detects duplicate names here.
        class Attributes(HTMLParser):
            def handle_starttag(self, tag, attrs):
                self.attrs = attrs
        parser = Attributes(convert_charrefs=True)
        parser.feed(raw)
        attrs = parser.attrs
        require(len(dict(attrs)) == len(attrs), 'DUPLICATE_METADATA_IMAGE_ATTRIBUTE')
        spans, found = [], {}
        for match in IMAGE_ATTR.finditer(raw):
            key = match.group(1).lower()
            if key in ('alt', 'title'):
                group = next(i for i in (3, 4, 5) if match.group(i) is not None)
                spans.append((match.start(group), match.end(group)))
                found[key] = html.unescape(match.group(group))
        require(set(found) == (set(dict(attrs)) & {'alt', 'title'}), 'INVALID_METADATA_IMAGE_ATTRIBUTE')
        skeleton, cursor = [], 0
        for start, end in spans:
            skeleton.extend((raw[cursor:start], '\x00'))
            cursor = end
        skeleton.append(raw[cursor:])
        return ''.join(skeleton), found
    old_raw, old = values(original)
    new_raw, new = values(proposed)
    return old_raw == new_raw and set(old) == set(new) and all(
        new[key] == old[key] or new[key] == title for key in old)


def strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, 'DUPLICATE_JSON_LD_KEY')
            result[key] = value
        return result
    def invalid(value):
        raise Refused('INVALID_JSON_LD_CONSTANT')
    return json.loads(text, object_pairs_hook=pairs, parse_constant=invalid)


def script_json(raw):
    start, end = raw.find('>') + 1, raw.lower().rfind('</script')
    return raw[:start], strict_json(raw[start:end]), raw[end:]


def refreshed_schema(node, context, image_urls=None):
    """Existing Article metadata only; URI exception is a derived NewsArticle image mapping."""
    result = deepcopy(node)
    changed, sports = False, False
    def image(value):
        if isinstance(value, str):
            return (image_urls or {}).get(value, value)
        if isinstance(value, list):
            return [image(item) for item in value]
        if isinstance(value, dict):
            return {key: image(item) if key in ('url', 'contentUrl') else deepcopy(item)
                    for key, item in value.items()}
        return value
    def visit(value):
        nonlocal changed, sports
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            types = value.get('@type', [])
            types = types if isinstance(types, list) else [types]
            if any(kind in ('SportsEvent', 'https://schema.org/SportsEvent', 'http://schema.org/SportsEvent') for kind in types):
                sports = True
            if any(kind in ('Article', 'NewsArticle') for kind in types):
                value['headline'] = context['title']
                if 'description' in context:
                    value['description'] = context['description']
                value['dateModified'] = context['metadata_modified_at']
                if 'NewsArticle' in types and 'image' in value:
                    value['image'] = image(value['image'])
                changed = True
            for item in value.values():
                if isinstance(item, (dict, list)):
                    visit(item)
    visit(result)
    return result, changed, sports


def metadata_scripts_safe(before, after, context, image_urls):
    remaining = list(after.scripts)
    for original, attrs in before.scripts:
        expected, wrapper = None, None
        if attrs.get('type', '').strip().lower() == 'application/ld+json':
            try:
                opening, node, closing = script_json(original)
                node, relevant, sports = refreshed_schema(node, context, image_urls)
                if relevant and not sports:
                    expected = encoded(node)
                    wrapper = (opening, closing)
            except (ValueError, TypeError):
                # Unparseable original blocks have no authorized transformation.
                pass
        found = None
        for index, (proposed, _) in enumerate(remaining):
            if expected is None:
                match = proposed == original
            else:
                try:
                    opening, node, closing = script_json(proposed)
                    match = (opening, closing) == wrapper and encoded(node) == expected
                except (ValueError, TypeError):
                    match = False
            if match:
                found = index
                break
        require(found is not None, 'UNAUTHORIZED_METADATA_SCRIPT_CHANGE')
        remaining.pop(found)
    require(not remaining, 'NEW_SCRIPT_DURING_METADATA_REFRESH')


def media_safe(original, desired, targets, *, metadata_context=None, media_replacements=None):
    """Strict three-argument API; narrowly scoped, explicit update opt-ins only."""
    replacements = [] if media_replacements is None else media_replacements
    validate_replacements(replacements)
    baseline, image_urls = original, {}
    for item in replacements:
        require(original.count(item['before']) == 1, 'REVIEWED_COVER_BEFORE_MUST_OCCUR_ONCE')
        require(desired.count(item['after']) == 1, 'EXACT_REVIEWED_COVER_AFTER_REQUIRED')
        baseline = baseline.replace(item['before'], item['after'], 1)
        if metadata_context is not None:
            old_sources = set(SafeCover(item['before']).sources)
            new_sources = set(SafeCover(item['after']).sources)
            require(len(old_sources) == len(new_sources) == 1, 'UNAMBIGUOUS_REVIEWED_IMAGE_MAPPING_REQUIRED')
            image_urls[next(iter(old_sources))] = next(iter(new_sources))
    # Compare against the reviewed baseline AFTER permitted anchor removals.
    before = SourceHTML(unwrap(baseline, targets)[0], targets)
    after = SourceHTML(desired, targets)
    require(not after.unsafe, 'UNSAFE_URL')
    if metadata_context is not None:
        metadata_context_valid(metadata_context)
        remaining = list(after.images)
        for image in before.images:
            found = next((i for i, candidate in enumerate(remaining) if candidate == image), None)
            if found is None:
                found = next((i for i, candidate in enumerate(remaining) if image_metadata_match(
                    image, candidate, metadata_context['title'])), None)
            require(found is not None, 'UNAUTHORIZED_IMAGE_METADATA_CHANGE')
            before.protected[image] -= 1
            after.protected[remaining.pop(found)] -= 1
        require(not remaining, 'MEDIA_CHANGED_OR_ADDED')
    require(before.protected == after.protected, 'MEDIA_CHANGED_OR_ADDED')
    require(not (after.active - before.active), 'NEW_ACTIVE_HTML')
    if metadata_context is not None:
        metadata_scripts_safe(before, after, metadata_context, image_urls)
        return
    old_scripts = Counter(raw for raw, _ in before.scripts)
    new_scripts = Counter(raw for raw, _ in after.scripts)
    require(not (old_scripts - new_scripts), 'ORIGINAL_SCRIPT_LOST_OR_ALTERED')
    for raw, attrs in after.scripts:
        if old_scripts[raw]:
            old_scripts[raw] -= 1
            continue
        require(attrs.get('type', '').lower() == 'application/ld+json' and
                set(attrs) <= {'type', 'id'}, 'NEW_EXECUTABLE_SCRIPT')
        try:
            node = json.loads(raw[raw.find('>') + 1:raw.lower().rfind('</script')])
        except (ValueError, TypeError):
            raise Refused('INVALID_NEW_JSON_LD') from None
        require(isinstance(node, (dict, list)), 'INVALID_NEW_JSON_LD')


class CorrectionLinks(HTMLParser):
    """Visible article links may live in lists; media/credits never qualify."""
    SKIP = {'script', 'style', 'iframe', 'object', 'embed', 'video', 'audio', 'svg', 'canvas',
            'blockquote', 'figure', 'figcaption', 'noscript', 'template'}

    def __init__(self, content):
        super().__init__(convert_charrefs=True)
        self.stack, self.anchors, self.links, self.headings = [], [], [], []
        self.feed(content)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        style = re.sub(r'\s+', '', (a.get('style') or '').lower())
        skip = (any(item[1] for item in self.stack) or tag in self.SKIP or 'hidden' in a or
                (a.get('aria-hidden') or '').lower() == 'true' or
                bool(policy.SKIP_ATTR.search(' '.join((a.get('class') or '', a.get('id') or '')))) or
                any(value in style for value in ('display:none', 'visibility:hidden', 'font-size:0', 'opacity:0')))
        if tag == 'a':
            self.anchors.append({'href': a.get('href'), 'visible': not skip, 'text': []})
        if tag in ('h2', 'h3') and not skip:
            self.headings.append([])
        if tag not in policy.VOID:
            self.stack.append((tag, skip))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in policy.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == 'a' and self.anchors:
            anchor = self.anchors.pop()
            if anchor['visible'] and ''.join(anchor['text']).strip():
                self.links.append(anchor['href'])
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not any(item[1] for item in self.stack):
            if self.anchors:
                self.anchors[-1]['text'].append(data)
            if self.headings and any(tag in ('h2', 'h3') for tag, _ in self.stack):
                self.headings[-1].append(data)


class CorrectionSafety(HTMLParser):
    """Reject active markup outside the separately protected original scripts."""
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        require(len(a) == len(attrs) and tag not in {'style', 'base', 'form', 'input', 'button',
                'select', 'textarea', 'object', 'embed', 'link', 'svg', 'math'} and
                not any(key.startswith('on') or key == 'srcdoc' for key in a) and
                not (tag == 'meta' and 'http-equiv' in a), 'CORRECTION_UNSAFE_HTML')
        for key, value in attrs:
            if key in {'href', 'src', 'action', 'formaction', 'data', 'xlink:href', 'poster', 'background'}:
                clean = re.sub(r'[\x00-\x20]+', '', value or '')
                try:
                    require(urlsplit(clean).scheme.lower() in ('', 'http', 'https'), 'CORRECTION_UNSAFE_URL')
                except ValueError:
                    raise Refused('CORRECTION_UNSAFE_URL') from None
            if key == 'style':
                require(not re.search(r'\\|/\*|url\s*\(|expression\s*\(|@import|behavior|binding', value or '', re.I),
                        'CORRECTION_UNSAFE_STYLE')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def validate_correction(payload, *, description=None, original_content=None):
    """Existing corrections only: real 100-word prose, never fake 600 padding."""
    rules = policy.load_policy()
    title, content, labels = (payload.get(key) for key in ('title', 'content', 'labels'))
    require(isinstance(title, str) and bool(html.unescape(title).strip()) and
            len(html.unescape(title).strip()) <= rules['title_max_chars'] and
            not re.search(r'[<>\x00-\x1f]', html.unescape(title)), 'CORRECTION_TITLE')
    require(isinstance(content, str) and bool(content.strip()), 'CORRECTION_CONTENT')
    require(isinstance(labels, list) and 3 <= len(labels) <= 5 and
            all(isinstance(label, str) and bool(policy._normalize(label)) for label in labels) and
            len({policy._normalize(label) for label in labels}) == len(labels), 'CORRECTION_LABELS')
    source = SourceHTML(content)
    safety_content = content
    if original_content is not None:
        # media_safe already proves preservation against the exact original. A
        # legacy Blogger video object may survive, but is never added or changed.
        for raw, count in SourceHTML(original_content).protected.items():
            if re.match(r'<(?:object|embed)\b', raw, re.I):
                require(safety_content.count(raw) == count, 'ORIGINAL_VIDEO_OBJECT_CHANGED')
                safety_content = safety_content.replace(raw, '')
    safe_source = SourceHTML(safety_content)
    require(not source.unsafe and not safe_source.active, 'CORRECTION_UNSAFE_HTML')
    safety = CorrectionSafety(convert_charrefs=True)
    safety.feed(safety_content)
    safety.close()
    article = policy._Article(content)
    descriptions = article.descriptions + ([description] if description is not None else [])
    require(all(isinstance(value, str) and len(html.unescape(value).strip()) <= rules['description_max_chars']
                for value in descriptions), 'CORRECTION_DESCRIPTION')
    inspected = policy._normalize(json.dumps(payload, ensure_ascii=False) + ' ' + ' '.join(descriptions))
    require(not any(policy._normalize(brand) in inspected for brand in rules['forbidden_brands']), 'CORRECTION_OLD_BRAND')
    require(not policy.WOMEN_RE.search(inspected), 'CORRECTION_WOMENS_CONTENT')
    require(policy.prose_word_count(content) >= 100, 'CORRECTION_SUBSTANTIVE_PROSE_100_REQUIRED')
    visible = CorrectionLinks(content)
    require(any(''.join(parts).strip() for parts in visible.headings), 'CORRECTION_VISIBLE_H2_H3_REQUIRED')
    links = set()
    for link in visible.links:
        if not https_url(link):
            continue
        parsed = urlsplit(link)
        if parsed.hostname in rules['internal_article_hosts'] and policy.ARTICLE_PATH.fullmatch(unquote(parsed.path)):
            links.add(unquote(parsed.path))
    require(len(links) >= 2, 'CORRECTION_TWO_HTTPS_ARTICLE_LINKS_REQUIRED')


class BloggerAPI:
    """Allowlisted GET/PATCH/DELETE transport, never retries; DELETE 204 supported."""
    def __init__(self):
        from tools.repair_brand_identity import BloggerAPI as OAuth
        self.oauth = OAuth()
        self.blog_id = self.oauth.blog_id
        require(self.blog_id == BLOG_ID, 'WRONG_SECRET_BLOG_ID')

    def __call__(self, path='', method='GET', data=None, etag='', **params):
        individual = bool(re.fullmatch(r'/posts/[0-9]+', path))
        collection = path == '/posts'
        require((method == 'GET' and (path == '' or individual or collection)) or
                (method in ('PATCH', 'DELETE') and individual), 'API_OPERATION_NOT_ALLOWED')
        if method != 'GET':
            require(bool(etag) and not params, 'FRESH_IF_MATCH_REQUIRED')
            if method == 'PATCH':
                require(isinstance(data, dict) and bool(data) and set(data) <= {'content', 'title', 'labels'},
                        'PATCH_FIELDS_NOT_ALLOWED')
                require(('content' not in data or isinstance(data['content'], str)) and
                        ('title' not in data or isinstance(data['title'], str)) and
                        ('labels' not in data or isinstance(data['labels'], list)), 'PATCH_TYPES_INVALID')
            else:
                require(data is None, 'DELETE_BODY_NOT_ALLOWED')
        else:
            require(data is None and not etag, 'GET_NOT_READ_ONLY')
            allowed = {'view'} | ({'status', 'fetchBodies', 'maxResults', 'pageToken', 'orderBy'} if collection else set())
            require(set(params) <= allowed, 'GET_PARAMETERS_NOT_ALLOWED')
        url = 'https://www.googleapis.com/blogger/v3/blogs/' + BLOG_ID + path
        if params:
            url += '?' + urlencode(params, doseq=True)
        headers = {'Authorization': 'Bearer ' + self.oauth.access_token(), 'Accept': 'application/json'}
        if etag:
            headers['If-Match'] = etag
        if data is not None:
            headers['Content-Type'] = 'application/json; charset=utf-8'
        req = Request(url, data=encoded(data).encode() if data is not None else None, headers=headers, method=method)
        try:
            with urlopen(req, timeout=60) as response:
                raw = response.read()
                if method == 'DELETE':
                    return {'http_status': response.status, 'body': raw.decode('utf-8')}
                result = json.loads(raw)
                if individual and response.headers.get('ETag'):
                    result.setdefault('etag', response.headers['ETag'])
                return result
        except HTTPError as exc:
            if exc.code == 404 and method == 'GET' and individual:
                raise NotFound(path) from None
            raise Refused('HTTP_' + str(exc.code) + '_' + method + '_' + path + '_NO_RETRY') from None
        except (OSError, ValueError):
            raise Refused('TRANSPORT_OR_JSON_' + method + '_' + path + '_NO_RETRY') from None


def validate_payload(payload):
    require(isinstance(payload, dict) and set(payload) == {'schema', 'blog_id', 'broken_internal_urls', 'operations'}, 'PAYLOAD_KEYS')
    require(type(payload['schema']) is int and payload['schema'] == 1 and payload['blog_id'] == BLOG_ID, 'PAYLOAD_SCHEMA_OR_BLOG')
    require(isinstance(payload['broken_internal_urls'], list) and sorted(payload['broken_internal_urls']) == sorted(BROKEN), 'EXACT_THREE_BROKEN_URLS_REQUIRED')
    require(isinstance(payload['operations'], list), 'OPERATIONS_LIST_REQUIRED')
    seen = set()
    required = {'id', 'url', 'action', 'before_content_sha256', 'original_title', 'reason', 'evidence_urls'}
    for op in payload['operations']:
        require(isinstance(op, dict) and required <= set(op) and
                set(op) <= required | {'title', 'labels', 'description', 'content', 'maintenance_kind',
                                       'metadata_refresh', 'metadata_modified_at', 'media_replacements'}, 'OPERATION_KEYS')
        ident = op['id']
        require(isinstance(ident, str) and re.fullmatch(r'[0-9]+', ident) and ident not in seen, 'OPERATION_ID')
        seen.add(ident)
        require(op['action'] in ('update', 'delete'), 'OPERATION_ACTION')
        require(isinstance(op['before_content_sha256'], str) and re.fullmatch(r'[a-f0-9]{64}', op['before_content_sha256']), 'BEFORE_SHA256_REQUIRED')
        require(isinstance(op['original_title'], str) and isinstance(op['url'], str) and normalize_url(op['url']), 'ORIGINAL_IDENTITY_REQUIRED')
        require(isinstance(op['reason'], str) and bool(op['reason'].strip()) and
                isinstance(op['evidence_urls'], list) and bool(op['evidence_urls']) and
                all(isinstance(u, str) and urlsplit(u).scheme == 'https' and urlsplit(u).hostname and
                    urlsplit(u).username is None and urlsplit(u).password is None for u in op['evidence_urls']), 'EXPLICIT_REASON_AND_HTTPS_EVIDENCE_REQUIRED')
        if op['action'] == 'delete':
            require(set(op) == required, 'DELETE_MUST_BE_EXACT_ALLOWLIST_ONLY')
        else:
            for key in ('title', 'description', 'content'):
                require(key not in op or isinstance(op[key], str), 'UPDATE_STRING_REQUIRED')
            require('labels' not in op or isinstance(op['labels'], list), 'UPDATE_LABELS_REQUIRED')
            require(op.get('maintenance_kind', 'enrichment') in ('enrichment', 'correction'), 'MAINTENANCE_KIND_INVALID')
            require(type(op.get('metadata_refresh', False)) is bool, 'METADATA_REFRESH_BOOLEAN_REQUIRED')
            if op.get('metadata_refresh', False):
                context = {'title': op.get('title', op['original_title']),
                           'metadata_modified_at': op.get('metadata_modified_at')}
                if 'description' in op:
                    context['description'] = op['description']
                metadata_context_valid(context)
            else:
                require('metadata_modified_at' not in op, 'METADATA_TIMESTAMP_REQUIRES_REFRESH')
            validate_replacements(op.get('media_replacements', []))
    return payload


def inventory(api, backup=None):
    blog = api('')
    require(str(blog.get('id')) == BLOG_ID and blog.get('url', '').rstrip('/') == SITE, 'BLOG_IDENTITY_MISMATCH')
    if backup:
        dump(Path(backup) / 'blog.json', blog)
    rows = {}
    for status in STATUSES:
        for row in listing(api, 'posts', status, Path(backup) / 'lists' if backup else None):
            ident = str(row['id'])
            require(ident not in rows, 'DUPLICATE_CROSS_STATUS_ID')
            metadata(row, status)
            rows[ident] = (row, status)
    count = blog.get('posts', {}).get('totalItems')
    require(not isinstance(count, bool) and str(count).isdigit() and
            int(count) == sum(s == 'LIVE' for _, s in rows.values()), 'NATIVE_LIVE_COUNT_MISMATCH')
    return rows


def make_entries(payload, originals):
    ops = {op['id']: op for op in payload['operations']}
    require(set(ops) <= set(originals), 'ALLOWLIST_ID_NOT_IN_INVENTORY')
    targets = {normalize_url(url) for url in BROKEN}
    targets.update(normalize_url(op['url']) for op in ops.values() if op['action'] == 'delete')
    entries = []
    for ident, (row, status) in sorted(originals.items()):
        op = ops.get(ident)
        if op:
            require(row['url'] == op['url'] and row['title'] == op['original_title'] and
                    digest(row['content']) == op['before_content_sha256'], 'ALLOWLIST_ORIGINAL_MISMATCH_' + ident)
        patch = {}
        if not op or op['action'] != 'delete':
            desired, removed = unwrap(op.get('content', row['content']) if op else row['content'], targets)
            if op:
                title = op.get('title', row['title'])
                labels = op.get('labels', row.get('labels', []))
                context = None
                if op.get('metadata_refresh', False):
                    context = {'title': title, 'metadata_modified_at': op['metadata_modified_at']}
                    if 'description' in op:
                        context['description'] = op['description']
                media_safe(row['content'], desired, targets, metadata_context=context,
                           media_replacements=op.get('media_replacements', []))
                try:
                    article = {'title': title, 'content': desired, 'labels': labels}
                    if op.get('maintenance_kind', 'enrichment') == 'correction':
                        validate_correction(article, description=op.get('description'), original_content=row['content'])
                    else:
                        validate_article(article, description=op.get('description'))
                except ValueError:
                    raise Refused('EDITORIAL_POLICY_FAILED_' + ident) from None
                for key in ('title', 'labels'):
                    if key in op and op[key] != row.get(key):
                        patch[key] = op[key]
            if desired != row['content']:
                patch['content'] = desired
        else:
            removed = 0
        entries.append({'id': ident, 'status': status, 'metadata': metadata(row, status),
                        'before_sha256': digest(row['content']), 'patch': patch,
                        'action': 'delete' if op and op['action'] == 'delete' else 'patch' if patch else 'noop',
                        'removed_anchors': removed, 'reason': op['reason'] if op else 'Remove exact known broken hyperlink only'})
    return entries


def summary(entries):
    return {'scanned': len(entries), 'patch': sum(e['action'] == 'patch' for e in entries),
            'delete': sum(e['action'] == 'delete' for e in entries),
            'removed_anchors': sum(e['removed_anchors'] for e in entries)}


def plan(payload_path=DEFAULT_PLAN, out=DEFAULT_OUT, api=None):
    out = Path(out)
    require(not out.exists() or not any(out.iterdir()), 'USE_FRESH_OUTPUT_DIRECTORY')
    raw = Path(payload_path).read_bytes()
    payload = validate_payload(json.loads(raw))
    api = api or BloggerAPI()
    rows = inventory(api, out / 'backup')
    originals = {}
    for ident, (listed, status) in rows.items():
        row = api('/posts/' + ident, view='ADMIN')
        same(metadata(listed, status), row, status, digest(listed['content']))
        dump(out / ('backup/posts/' + ident + '.json'), row)
        atomic(out / ('backup/posts/' + ident + '.html'), row['content'])
        originals[ident] = (row, status)
    atomic(out / 'backup/payload.json', raw.decode('utf-8'))
    entries = make_entries(payload, originals)
    planned = {'schema': 1, 'blog_id': BLOG_ID, 'run': run_identity(), 'created_at': now(),
               'payload_sha256': digest(raw), 'entries': entries,
               'allowed_operations_sha256': digest(encoded(entries)), 'counts': summary(entries),
               'backup_sha256': backup_hashes(out), 'limitations': LIMITATIONS}
    dump(out / 'plan.json', planned)
    dump(out / 'result.json', public_result(planned, 'plan', True))
    print('READ_ONLY_PLAN', encoded(planned['counts']), flush=True)
    return planned


def public_result(planned, mode, complete):
    return {'schema': 1, 'mode': mode, 'complete': complete, 'counts': planned['counts'],
            'entries': [{'id': e['id'], 'url': e['metadata']['url'], 'action': e['action'], 'reason': e['reason']}
                        for e in planned['entries'] if e['action'] != 'noop'], 'limitations': LIMITATIONS}


def check_plan(out, planned):
    require(all(re.fullmatch(r'[0-9]+', value or '') for value in run_identity().values()),
            'NUMERIC_WORKFLOW_RUN_AND_ATTEMPT_REQUIRED')
    require(planned['schema'] == 1 and planned['blog_id'] == BLOG_ID and
            planned['run'] == run_identity(), 'PLAN_RUN_MISMATCH')
    require(planned['backup_sha256'] and backup_hashes(out) == planned['backup_sha256'], 'BACKUP_MISSING_OR_CHANGED')
    raw = (out / 'backup/payload.json').read_bytes()
    require(digest(raw) == planned['payload_sha256'], 'PAYLOAD_HASH_CHANGED')
    payload = validate_payload(json.loads(raw))
    originals = {}
    for entry in planned['entries']:
        ident = entry['id']
        require(isinstance(ident, str) and re.fullmatch(r'[0-9]+', ident) and ident not in originals, 'PLAN_ID_INVALID')
        row = load(out / ('backup/posts/' + ident + '.json'))
        require((out / ('backup/posts/' + ident + '.html')).read_bytes() == row['content'].encode(), 'EXACT_HTML_BACKUP_MISMATCH')
        originals[ident] = (row, entry['status'])
    require(make_entries(payload, originals) == planned['entries'] and
            digest(encoded(planned['entries'])) == planned['allowed_operations_sha256'], 'ALLOWED_OPERATIONS_CHANGED')
    return payload


def backup_uploaded(out=DEFAULT_OUT, artifact_id=None):
    out = Path(out)
    require(bool(re.fullmatch(r'[0-9]+', str(artifact_id or ''))), 'NUMERIC_UPLOADED_ARTIFACT_REQUIRED')
    planned = load(out / 'plan.json')
    check_plan(out, planned)
    receipt = {'artifact_id': str(artifact_id), 'run': run_identity(),
               'plan_sha256': digest((out / 'plan.json').read_bytes()), 'at': now()}
    dump(out / 'backup-receipt.json', receipt)
    return receipt


def expected(entry, original):
    row = deepcopy(original)
    row.update(entry['patch'])
    return row


def labels_for_comparison(value):
    """Ignore only list order; preserve exact strings, multiplicity and non-lists."""
    return sorted(value) if isinstance(value, list) else value


def check_row(entry, actual, original, desired=False):
    row = expected(entry, original) if desired else original
    try:
        expected_metadata = metadata(row, entry['status'])
        expected_metadata['labels'] = labels_for_comparison(expected_metadata['labels'])
        comparable_actual = dict(actual)
        if 'labels' in comparable_actual:
            comparable_actual['labels'] = labels_for_comparison(comparable_actual['labels'])
        same(expected_metadata, comparable_actual, entry['status'], digest(row['content']))
    except ValueError:
        raise Refused('METADATA_STATUS_OR_CONTENT_MISMATCH_/posts/' + entry['id']) from None
    # Preserve all unrelated returned fields except server-managed read metadata.
    ignored = {'content', 'title', 'labels', 'etag', 'updated', 'status'}
    require({k: v for k, v in actual.items() if k not in ignored} ==
            {k: v for k, v in original.items() if k not in ignored}, 'UNRELATED_FIELDS_CHANGED_' + entry['id'])


def assert_missing(api, ident):
    try:
        api('/posts/' + ident, view='ADMIN')
    except NotFound:
        return
    raise Refused('DELETE_NOT_PROVED_404_' + ident)


def apply(out=DEFAULT_OUT, api=None):
    out = Path(out)
    planned = load(out / 'plan.json')
    uploaded = load(out / 'backup-receipt.json')
    sha = digest((out / 'plan.json').read_bytes())
    require(uploaded.get('run') == run_identity() and uploaded.get('plan_sha256') == sha and
            re.fullmatch(r'[0-9]+', str(uploaded.get('artifact_id', ''))), 'EXACT_RUN_UPLOADED_BACKUP_REQUIRED')
    payload = check_plan(out, planned)
    rp = out / 'apply-receipt.json'
    receipt = load(rp) if rp.exists() else {'schema': 1, 'run': run_identity(), 'plan_sha256': sha,
                                           'writes': [], 'verified': [], 'backup_artifact_id': uploaded['artifact_id']}
    require(receipt['run'] == run_identity() and receipt['plan_sha256'] == sha, 'APPLY_RECEIPT_MISMATCH')
    receipt['complete'] = False
    dump(rp, receipt)
    api = api or BloggerAPI()
    targets = {normalize_url(u) for u in BROKEN}
    targets.update(normalize_url(op['url']) for op in payload['operations'] if op['action'] == 'delete')
    originals = {e['id']: load(out / ('backup/posts/' + e['id'] + '.json')) for e in planned['entries']}
    try:
        # Full fresh inventory catches new Posts or concurrent edits BEFORE any write.
        fresh = inventory(api)
        deleted = {e['id'] for e in planned['entries'] if e['action'] == 'delete'}
        require(set(fresh) | deleted == set(originals) and set(fresh) <= set(originals), 'INVENTORY_CHANGED')
        for entry in planned['entries']:
            ident = entry['id']
            if ident not in fresh:
                require(entry['action'] == 'delete' and
                        (any(w['id'] == ident and w['method'] == 'DELETE' for w in receipt['writes']) or
                         receipt.get('pending', {}).get('id') == ident), 'UNEXPECTED_MISSING_POST_' + ident)
                assert_missing(api, ident)
                continue
            row, status = fresh[ident]
            require(status == entry['status'], 'STATUS_CHANGED_' + ident)
            try:
                check_row(entry, row, originals[ident])
            except ValueError:
                require(entry['action'] == 'patch', 'CONCURRENT_EDIT_' + ident)
                check_row(entry, row, originals[ident], True)
        # All kept-Post PATCHes, then a complete link/read-back barrier, THEN DELETEs.
        for entry in planned['entries']:
            if entry['action'] != 'patch':
                continue
            ident = entry['id']
            current = api('/posts/' + ident, view='ADMIN')
            prove_status(api, 'posts', current, entry['status'])
            desired = expected(entry, originals[ident])
            if digest(current['content']) == digest(desired['content']) and all(
                    labels_for_comparison(current.get(k)) == labels_for_comparison(v)
                    if k == 'labels' else current.get(k) == v for k, v in entry['patch'].items()):
                check_row(entry, current, originals[ident], True)
                if receipt.get('pending', {}).get('id') == ident:
                    receipt.setdefault('reconciled', []).append({'id': ident, 'outcome': 'desired-proved', 'at': now()})
                    receipt.pop('pending')
                    dump(rp, receipt)
                continue
            check_row(entry, current, originals[ident])
            require(not receipt.get('pending'), 'AMBIGUOUS_WRITE_NO_AUTOMATIC_RETRY')
            require(current.get('etag'), 'FRESH_ETAG_REQUIRED_' + ident)
            receipt['pending'] = {'id': ident, 'method': 'PATCH', 'etag': current['etag'], 'at': now()}
            dump(rp, receipt)
            response = api('/posts/' + ident, 'PATCH', entry['patch'], etag=current['etag'])
            receipt['writes'].append({'id': ident, 'method': 'PATCH', 'response': response, 'at': now()})
            dump(rp, receipt)  # Complete response fsynced BEFORE validation/GET.
            check_row(entry, response, originals[ident], True)
            final = api('/posts/' + ident, view='ADMIN')
            check_row(entry, final, originals[ident], True)
            prove_status(api, 'posts', final, entry['status'])
            receipt.pop('pending')
            dump(rp, receipt)
            print('VERIFIED_PATCH', ident, flush=True)
        barrier = inventory(api)
        require(set(barrier) | deleted == set(originals) and set(barrier) <= set(originals), 'PRE_DELETE_INVENTORY_CHANGED')
        for entry in planned['entries']:
            if entry['action'] == 'delete':
                continue
            require(entry['id'] in barrier, 'KEPT_POST_MISSING')
            row, status = barrier[entry['id']]
            require(status == entry['status'], 'PRE_DELETE_STATUS_CHANGED')
            check_row(entry, row, originals[entry['id']], True)
            require(not any(normalize_url(href) in targets for href in SourceHTML(row['content']).hrefs), 'BROKEN_HREF_REMAINS')
        for entry in planned['entries']:
            if entry['action'] != 'delete':
                continue
            ident = entry['id']
            try:
                current = api('/posts/' + ident, view='ADMIN')
            except NotFound:
                require(any(w['id'] == ident and w['method'] == 'DELETE' for w in receipt['writes']) or
                        receipt.get('pending', {}).get('id') == ident, 'UNEXPECTED_MISSING_DELETE_' + ident)
                if receipt.get('pending', {}).get('id') == ident:
                    receipt.setdefault('reconciled', []).append({'id': ident, 'outcome': '404-proved', 'at': now()})
                    receipt.pop('pending')
                    dump(rp, receipt)
                continue
            check_row(entry, current, originals[ident])
            prove_status(api, 'posts', current, entry['status'])
            require(not receipt.get('pending'), 'AMBIGUOUS_DELETE_NO_AUTOMATIC_RETRY')
            require(current.get('etag'), 'FRESH_ETAG_REQUIRED_' + ident)
            receipt['pending'] = {'id': ident, 'method': 'DELETE', 'etag': current['etag'], 'at': now()}
            dump(rp, receipt)
            response = api('/posts/' + ident, 'DELETE', etag=current['etag'])
            receipt['writes'].append({'id': ident, 'method': 'DELETE', 'response': response, 'at': now()})
            dump(rp, receipt)
            require(response.get('http_status') == 204, 'DELETE_204_REQUIRED_' + ident)
            assert_missing(api, ident)
            receipt.pop('pending')
            dump(rp, receipt)
            print('VERIFIED_DELETE', ident, flush=True)
        final_rows = inventory(api)
        require(set(final_rows) == set(originals) - deleted, 'FINAL_INVENTORY_CHANGED')
        for entry in planned['entries']:
            ident = entry['id']
            if entry['action'] == 'delete':
                assert_missing(api, ident)
                continue
            row, status = final_rows[ident]
            require(status == entry['status'], 'FINAL_STATUS_CHANGED')
            check_row(entry, row, originals[ident], True)
            final = api('/posts/' + ident, view='ADMIN')
            check_row(entry, final, originals[ident], True)
            require(not any(normalize_url(h) in targets for h in SourceHTML(final['content']).hrefs), 'FINAL_BROKEN_HREF')
            dump(out / ('verified/posts/' + ident + '.json'), final)
        receipt.update(complete=True, finished_at=now(), verified=[e['id'] for e in planned['entries']])
        receipt.pop('error', None)
        dump(rp, receipt)
        result = public_result(planned, 'apply', True)
        dump(out / 'result.json', result)
        print('COMPLETE', encoded(planned['counts']), flush=True)
        return result
    except Exception as exc:
        receipt['error'] = {'code': str(exc) if isinstance(exc, Refused) else type(exc).__name__, 'at': now()}
        dump(rp, receipt)
        dump(out / 'result.json', public_result(planned, 'apply', False))
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', nargs='?', default='plan', choices=('plan', 'backup-uploaded', 'apply'))
    parser.add_argument('--payload', default=DEFAULT_PLAN)
    parser.add_argument('--out', default=DEFAULT_OUT)
    parser.add_argument('--artifact-id')
    args = parser.parse_args(argv)
    if args.command == 'plan':
        return plan(args.payload, args.out)
    if args.command == 'backup-uploaded':
        return backup_uploaded(args.out, args.artifact_id)
    return apply(args.out)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        code = str(exc) if isinstance(exc, Refused) else type(exc).__name__
        print('CONTENT_REMEDIATION_ABORTED', code, '; inspect private artifacts and fresh state.', file=sys.stderr)
        sys.exit(1)
