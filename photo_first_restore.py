#!/usr/bin/env python3
"""One-off photo-first restoration. Plan is read-only; apply requires uploaded backup.

Exact same-post archived first images or explicit SHA-bound photo overrides are
eligible. Uncertain/missing assets keep navy. Never run old navy apply/render.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import escape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import navy_backfill as nb
from navy_cover_migrate import (_Document, _rewrite_tag, _apply, _jsonld_edits,
                                _same_cover, _STALE, _LAZY_CLASSES, first_cover, migrate_cover)

VERSION = 'photo-v1'
FIELDS = ('id', 'title', 'url', 'published', 'labels', 'status')
OWN = 'nawaf737991-coder.github.io'
OVERRIDE_BASE = 'https://' + OWN + '/fottballcia/img/photo-first-v1/'
_LAST = 0.0
load, dump, digest = nb.load, nb.dump, nb.digest


def policy_reason(post):
    from quality import is_women
    texts = [post.get('title') or '', post.get('content') or '', post.get('url') or '',
             ' '.join(post.get('labels') or [])]
    # Explicitly flagged ambiguous WSL source slug is held, not guessed men's.
    if (str(post.get('id')) == '6008205182739872597' or is_women(*texts) or
            any('spurs-match-anyone-win-man-city-boosts' in t.lower() for t in texts)):
        return 'policy-no-women: title/body/image/source indicates women or flagged WSL ambiguity'
    return ''


def metadata(post):
    # Missing status is normal in Blogger GET responses for LIVE posts.
    return {k: (str(post.get(k, '')) if k == 'id' else
                (post.get(k) or []) if k == 'labels' else
                (post.get(k) or 'LIVE').upper() if k == 'status' else post.get(k)) for k in FIELDS}


def assert_metadata(expected, current):
    if metadata(expected) != metadata(current) or metadata(current)['status'] != 'LIVE':
        raise ValueError('metadata/status changed')


def api(path, method='GET', data=None, etag='', **params):
    """Reuse navy API auth, ETag and retry; handle its HTTP-to-RuntimeError adapter."""
    global _LAST
    if not re.fullmatch(r'/posts(?:/[0-9]+)?', path):
        raise ValueError('Unsupported API path')
    if method == 'PATCH' and (not etag or set(data or {}) != {'content'}):
        raise ValueError('PATCH requires ETag and content only')
    for attempt in range(5):
        time.sleep(max(0, 1.3 - (time.monotonic() - _LAST)))
        _LAST = time.monotonic()
        try:
            return nb.api(path, method, data, etag=etag, **params)
        except RuntimeError as exc:
            if attempt == 0 and re.search(r'HTTP 401\b', str(exc)):
                import sports_bot
                sports_bot._token.clear()
                continue
            if attempt == 4 or not (re.search(r'HTTP (429|500|502|503|504)\b', str(exc)) or
                                   any(s in str(exc) for s in ('rateLimitExceeded', 'userRateLimitExceeded'))):
                raise
            time.sleep(min(120, 10 * 2 ** attempt))


def all_live():
    posts, seen, token = {}, set(), ''
    while True:
        args = dict(status='live', fetchBodies='true', maxResults=200)
        if token:
            args['pageToken'] = token
        result = api('/posts', **args)
        for post in result.get('items', []):
            posts[str(post['id'])] = post
        token = result.get('nextPageToken') or ''
        if not token:
            return list(posts.values())
        if token in seen:
            raise ValueError('Repeated pagination token')
        seen.add(token)


def validate_url(url):
    if not isinstance(url, str) or re.search(r'[\s<>"\'\\\x00-\x20\x7f]', url):
        raise ValueError('unsafe image URL')
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port is not None
            or parsed.fragment or not parsed.path or re.search(r'%(?![0-9a-fA-F]{2})', url)):
        raise ValueError('image URL must be strict HTTPS')
    host = parsed.hostname or ''
    allowed = (host == 'blogger.googleusercontent.com' or
               bool(re.fullmatch(r'lh[3-6]\.googleusercontent\.com', host)) or
               bool(re.fullmatch(r'(?:[1-4]\.)?bp\.blogspot\.com', host)) or
               (host == OWN and parsed.path.startswith('/fottballcia/') and
                not any(p in ('.', '..') for p in urllib.parse.unquote(parsed.path).split('/'))) or
               (host == 'media.api-sports.io' and bool(re.fullmatch(r'/football/(?:teams|leagues)/[0-9]+\.png', parsed.path))))
    if not allowed:
        raise ValueError('unsupported image host/path')
    return url


class _CreditHTML(HTMLParser):
    """Canonicalize attribution to text and non-nested safe HTTPS anchors only."""
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.parts, self.open_anchor = [], False
        self.feed(text)
        self.close()
        if self.open_anchor:
            raise ValueError('unclosed credit anchor')

    def handle_starttag(self, tag, attrs):
        if tag != 'a' or self.open_anchor:
            raise ValueError('credit_html permits text and a tags only')
        values = dict(attrs)
        if (len(values) != len(attrs) or set(values) - {'href', 'rel', 'target'} or
                not isinstance(values.get('href'), str)):
            raise ValueError('unsafe credit attributes')
        href = values['href']
        if re.search(r'[\s<>"\'\\\x00-\x20\x7f]', href) or re.search(r'%(?![0-9a-fA-F]{2})', href):
            raise ValueError('unsafe credit href')
        url = urllib.parse.urlsplit(href)
        if (url.scheme != 'https' or not url.hostname or url.username or url.password or
                url.port is not None or re.search(r'[\x00-\x20\x7f\\]', urllib.parse.unquote(href))):
            raise ValueError('credit href must be strict HTTPS')
        rel = (values.get('rel') or '').split()
        target = values.get('target')
        if (set(rel) - {'nofollow', 'noopener', 'noreferrer', 'license'} or
                ('target' in values and target not in ('_blank', '_self')) or
                (target == '_blank' and 'noopener' not in rel)):
            raise ValueError('unsafe credit rel/target')
        self.parts.append('<a' + ''.join(' ' + key + '="' + escape(value, quote=True) + '"'
                          for key, value in values.items() if value is not None) + '>')
        self.open_anchor = True

    def handle_endtag(self, tag):
        if tag != 'a' or not self.open_anchor:
            raise ValueError('invalid credit closing tag')
        self.parts.append('</a>')
        self.open_anchor = False

    def handle_startendtag(self, tag, attrs):
        raise ValueError('credit_html permits text and a tags only')

    def handle_data(self, data):
        self.parts.append(escape(data, quote=False))

    def handle_comment(self, data):
        raise ValueError('credit comments are not allowed')

    def handle_decl(self, decl):
        raise ValueError('credit declarations are not allowed')

    def unknown_decl(self, data):
        raise ValueError('credit declarations are not allowed')

    def handle_pi(self, data):
        raise ValueError('credit processing instructions are not allowed')


def validate_override(ident, row):
    ident = str(ident)
    if (not re.fullmatch(r'[0-9]+', ident) or not isinstance(row, dict) or
            ('id' in row and str(row['id']) != ident)):
        raise ValueError('override must match numeric post ID')
    if row.get('kind') != VERSION or row.get('url') != OVERRIDE_BASE + ident + '.jpg':
        raise ValueError('override requires photo-v1 exact same-ID own URL')
    sha = row.get('asset_sha256')
    if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', sha):
        raise ValueError('override asset_sha256 must be 64 hex digits')
    caption, credit = row.get('caption'), row.get('credit_html')
    if (not isinstance(caption, str) or not caption.strip() or re.search(r'[<>\x00-\x1f\x7f]', caption)
            or not isinstance(credit, str) or not credit.strip()):
        raise ValueError('override requires plain caption and credit_html')
    clean_credit = ''.join(_CreditHTML(credit).parts)
    return dict(row, asset_sha256=sha.lower(), credit_html=clean_credit)


class _CoverDocument(_Document):
    """Add closing offsets/text without ever serializing the original article."""
    def __init__(self, content):
        self.elements, self.texts = {}, {}
        super().__init__(content)

    def handle_data(self, data):
        for tag in self.stack:
            self.texts[tag.start] = self.texts.get(tag.start, '') + data

    def handle_endtag(self, tag):
        for parent in reversed(self.stack):
            if parent.name == tag:
                start = self.source_offset()
                match = re.match(r'</[^>]+>', self.content[start:])
                if match:
                    self.elements[parent.start] = (parent, start, start + match.end())
                break
        super().handle_endtag(tag)


def _override_credit_edits(doc, credit):
    cover, original = doc.cover, doc.content
    cursor = cover.image.end
    if cover.anchor:
        if cover.anchor.start not in doc.elements:
            raise ValueError('unclosed first-cover anchor')
        cursor = doc.elements[cover.anchor.start][2]
    insert = cursor
    wrapper = doc.elements.get(cover.wrapper.start) if cover.wrapper else None
    if cover.wrapper and not wrapper:
        raise ValueError('unclosed first-cover wrapper')
    # Recognize only adjacent, explicitly identified cover credit/caption blocks.
    # An ordinary following paragraph (even inside post-cover) is never consumed.
    credits = []
    for tag, closing, end in sorted(doc.elements.values(), key=lambda row: row[0].start):
        if tag.start < cursor:
            continue
        if wrapper and cursor <= wrapper[1] and not original[cursor:wrapper[1]].strip():
            cursor = wrapper[2]
        if original[cursor:tag.start].strip():
            break
        classes = set(tag.values.get('class', '').lower().split())
        text = doc.texts.get(tag.start, '').strip()
        marked = bool(classes & {'credit', 'photo-credit', 'image-credit', 'cover-credit',
                                 'post-cover-credit', 'attribution', 'caption', 'image-caption', 'photo-caption'})
        labelled = bool(re.match(r'(?:credit|photo(?: credit)?|image(?: credit)?|الصورة|مصدر الصورة|حقوق الصورة|تصميم)\s*[:：]', text, re.I))
        if (tag.name not in ('div', 'p', 'span', 'small', 'figcaption') or
                not (marked or labelled or tag.name == 'figcaption') or
                re.search(r'<\s*(?:img|iframe|script|p|h[1-6])\b', original[tag.end:closing], re.I)):
            break
        credits.append((tag.start, end, ''))
        cursor = end
    markup = '<div class="photo-credit" data-cover="' + VERSION + '">' + credit + '</div>'
    if credits:
        start, end, _ = credits[0]
        credits[0] = (start, end, markup)
        return credits
    return [(insert, insert, markup)]


def restore_content(before, archived_after, manifest=None, override=None):
    """Proof: exact deterministic navy replay, then surgical edits to original HTML."""
    blocked = policy_reason(before)
    if blocked:
        raise ValueError(blocked)
    assert_metadata(before, archived_after)
    original = before.get('content') or ''
    navy = archived_after.get('content') or ''
    old = first_cover(original)
    target = first_cover(navy).get('src', '')
    if target != nb.ASSET_BASE + str(before['id']) + '.jpg':
        raise ValueError('navy cover does not belong to this post ID')
    replay, _ = migrate_cover(original, target, before.get('title') or '')
    if replay != navy:
        raise ValueError('navy migration was not an exact image-only replay')
    if not old.get('src'):
        raise ValueError('no original first image')
    url = validate_url(old['src'])
    if override is not None:
        override = validate_override(before['id'], override)
        url = override['url']
        doc = _CoverDocument(original)
        cover, edits = doc.cover, []
        updates = {'src': url, 'alt': override['caption'], 'data-cover': VERSION}
        classes = cover.image.values.get('class', '').split()
        remove = set(_STALE)
        if any(c.lower() in _LAZY_CLASSES for c in classes):
            kept = [c for c in classes if c.lower() not in _LAZY_CLASSES]
            if kept:
                updates['class'] = ' '.join(kept)
            else:
                remove.add('class')
        raw, _ = _rewrite_tag(cover.image, updates, remove)
        edits.append((cover.image.start, cover.image.end, raw))
        anchor_matches = bool(cover.anchor and _same_cover(cover.anchor.values.get('href', ''), (old['src'],)))
        if cover.wrapper:
            updates = {'data-cover': VERSION}
            if anchor_matches and cover.anchor is cover.wrapper:
                updates['href'] = url
            raw, _ = _rewrite_tag(cover.wrapper, updates)
            edits.append((cover.wrapper.start, cover.wrapper.end, raw))
        if anchor_matches and cover.anchor is not cover.wrapper:
            raw, _ = _rewrite_tag(cover.anchor, {'href': url})
            edits.append((cover.anchor.start, cover.anchor.end, raw))
        edits.extend(_override_credit_edits(doc, override['credit_html']))
        schema_edits, _ = _jsonld_edits(original, doc.scripts, (old['src'],), url)
        edits.extend(schema_edits)
        return _apply(original, edits), url, 'validated-photo-v1-override'
    doc = _Document(original)
    cover = doc.cover
    if manifest is not None:
        if (manifest.get('approved') is not True or str(manifest.get('id')) != str(before['id'])
                or manifest.get('url') != url):
            raise ValueError('manifest must approve exact same-post before IMG')
        if manifest.get('kind') == 'generated_green_generic_text_fallback':
            raise ValueError('generic green fallback must not be restored')
        reason = ('preserved-original' if manifest.get('kind') == 'manual_blogger_original_unverified'
                  else 'manifest-exact-original')
    elif (cover.wrapper and 'commons.wikimedia.org/wiki/' in original[cover.image.end:]
          and urllib.parse.urlsplit(url).hostname == OWN
          and re.match(r'/fottballcia/img/[0-9]{4}/[0-9]{2}/', urllib.parse.urlsplit(url).path)):
        # Attribution must be inside this first post-cover, not elsewhere in body.
        tail = original[cover.image.end:]
        closing = tail.find('</' + cover.wrapper.name + '>')
        if closing < 0 or 'commons.wikimedia.org/wiki/' not in tail[:closing]:
            raise ValueError('no first-cover Commons credit')
        reason = 'first-post-cover-commons-credit'
    elif urllib.parse.urlsplit(url).hostname != OWN and (
            'googleusercontent.com' in urllib.parse.urlsplit(url).hostname or
            'bp.blogspot.com' in urllib.parse.urlsplit(url).hostname):
        reason = 'preserved-original'
    else:
        raise ValueError('uncertain original: retain navy fallback pending documented manifest')
    image = cover.image
    # No upscaling: retain intrinsic width/height; CSS caps small logos to their
    # original width and makes height auto, without imposing a landscape ratio.
    style = image.values.get('style', '')
    style += ('' if not style or style.rstrip().endswith(';') else ';')
    cap = image.values.get('width', '')
    if re.fullmatch(r'[1-9][0-9]*', cap):
        style += 'width:auto!important;max-width:min(100%,' + cap + 'px)!important;'
    else:
        style += 'width:auto!important;max-width:100%!important;'
    style += 'height:auto!important;object-fit:contain!important'
    raw, _ = _rewrite_tag(image, {'data-cover': VERSION, 'style': style})
    edits = [(image.start, image.end, raw)]
    if cover.wrapper:
        raw, _ = _rewrite_tag(cover.wrapper, {'data-cover': VERSION})
        edits.append((cover.wrapper.start, cover.wrapper.end, raw))
    # This source-offset approach preserves all prose, embeds, credits, later
    # images and JSON-LD (including all timestamps) literally from before HTML.
    return _apply(original, edits), url, reason


def manifest_row(row):
    """Accept explicit candidate manifest or read-only audit format; never new URLs.

    kind/source/credit are audit metadata only: no credit/source HTML is injected.
    Manual originals are preserved originals, not independently verified photos.
    """
    category = row.get('kind', row.get('category', ''))
    approved = row.get('approved', row.get('restore_bool') is True or
                       category == 'manual_blogger_original_unverified')
    return dict(id=str(row.get('id')), url=row.get('url', row.get('original_url', row.get('original_src'))),
                approved=approved, kind=category, source=row.get('source'), credit=row.get('credit'))


def plan_run(source, out, candidate_manifest=None, overrides=None):
    source, out = Path(source), Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError('Use a fresh output directory; backups are immutable')
    archived = load(source / 'plan.json')
    manifests = {}
    if candidate_manifest:
        document = load(candidate_manifest)
        for row in document.get('items', []):
            ident = str(row.get('id'))
            if ident in manifests:
                raise ValueError('Duplicate manifest ID')
            manifests[ident] = manifest_row(row)
    override_rows = {}
    if overrides:
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('Duplicate override key: ' + key)
                result[key] = value
            return result
        document = json.loads(Path(overrides).read_text(encoding='utf-8'), object_pairs_hook=unique_object)
        if not isinstance(document, dict):
            raise ValueError('overrides must be a numeric ID mapping')
        override_rows = {ident: validate_override(ident, row) for ident, row in document.items()}
    live = all_live()
    dump(out / 'before' / 'all-live-posts.json', live)
    current = {str(p['id']): p for p in live}
    items, skipped = [], []
    for entry in archived['items']:
        ident = str(entry['id'])
        if not re.fullmatch(r'[0-9]+', ident):
            raise ValueError('Invalid archived ID')
        try:
            before = load(source / 'before' / (ident + '.json'))
            after = load(source / 'after' / (ident + '.json'))
            if str(before.get('id')) != ident or str(after.get('id')) != ident:
                raise ValueError('Cross-post backup mismatch')
            if (digest(before.get('content') or '') != entry['before_sha256'] or
                    digest(after.get('content') or '') != entry['after_sha256']):
                raise ValueError('Archived plan digest mismatch')
            override = override_rows.get(ident)
            content, url, reason = restore_content(before, after, manifests.get(ident), override)
            post = current.get(ident)
            if post is None:
                raise ValueError('post is no longer LIVE')
            assert_metadata(after, post)
            navy_sha, desired_sha = digest(after['content']), digest(content)
            if digest(post.get('content') or '') not in (navy_sha, desired_sha):
                raise ValueError('concurrent content edit; not exact navy-after or expected photo')
            dump(out / 'before' / (ident + '.json'), post)
            path = out / 'planned-content' / (ident + '.html')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode('utf-8'))
            items.append(dict(id=ident, url=post.get('url'), image_url=url, reason=reason,
                              navy_sha256=navy_sha, desired_sha256=desired_sha,
                              metadata=metadata(after), candidate_metadata={key: manifests[ident].get(key)
                                  for key in ('kind', 'source', 'credit')} if ident in manifests else {},
                              already_restored=digest(post.get('content') or '') == desired_sha))
            if override is not None:
                items[-1].update(override=override, asset_sha256=override['asset_sha256'])
        except (ValueError, KeyError, OSError) as exc:
            skipped.append(dict(id=ident, reason=str(exc), fallback='keep-current-no-PATCH'))
    dump(out / 'plan.json', dict(version=VERSION, items=items, skipped=skipped, live_count=len(live),
                                source_plan_sha256=digest((source / 'plan.json').read_bytes())))
    print(f'READ ONLY: {len(live)} LIVE backed up, {len(items)} candidates, {len(skipped)} skipped', flush=True)


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check_asset_once(url):
    validate_url(url)
    opener = urllib.request.build_opener(SafeRedirect())
    request = urllib.request.Request(url, headers={'User-Agent': 'FootballciaPhotoRestore/1.0'})
    with opener.open(request, timeout=25) as response:
        validate_url(response.geturl())
        mime = response.headers.get_content_type()
        body = response.read(8 * 1024 * 1024 + 1)
        signature = (body.startswith(b'\xff\xd8\xff') or body.startswith(b'\x89PNG\r\n\x1a\n') or
                     body.startswith((b'GIF87a', b'GIF89a')) or
                     (body.startswith(b'RIFF') and body[8:12] == b'WEBP'))
        if response.status != 200 or mime not in ('image/jpeg', 'image/png', 'image/gif', 'image/webp') or not signature or len(body) > 8 * 1024 * 1024:
            raise ValueError('asset must be HTTP200 bounded genuine image with image MIME')
        return dict(status=200, mime=mime, bytes=len(body), sha256=digest(body))


def check_asset(url):
    for attempt in range(3):
        try:
            return _check_asset_once(url)
        except OSError as exc:
            transient = ((isinstance(exc, urllib.error.HTTPError) and
                          (exc.code == 429 or 500 <= exc.code <= 599)) or
                         isinstance(exc, TimeoutError) or
                         (isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)))
            if not transient or attempt == 2:
                raise
            time.sleep(2 ** attempt)


def expected_asset_sha(item):
    if (item.get('override') is not None or item.get('reason') == 'validated-photo-v1-override' or
            item.get('image_url', '').startswith(OVERRIDE_BASE)):
        override = validate_override(item['id'], item.get('override'))
        if (item.get('image_url') != override['url'] or
                item.get('asset_sha256') != override['asset_sha256']):
            raise ValueError('override asset binding mismatch')
        return override['asset_sha256']
    return None


def assets_run(out):
    out = Path(out)
    results = {}
    items = sorted(load(out / 'plan.json')['items'], key=lambda item: str(item['id']))
    def inspect(item):
        try:
            expected = expected_asset_sha(item)
            checked = check_asset(item['image_url'])
            if expected is not None and checked.get('sha256') != expected:
                raise ValueError('override asset SHA256 mismatch')
            return dict(ready=True, **checked)
        except (OSError, ValueError) as exc:
            return dict(ready=False, reason=str(exc), fallback='keep navy; no PATCH')
    with ThreadPoolExecutor(max_workers=4) as pool:
        for count, (item, result) in enumerate(zip(items, pool.map(inspect, items)), 1):
            results[item['id']] = result
            if count % 25 == 0 or count == len(items):
                print(f'Assets checked: {count}/{len(items)}', flush=True)
    dump(out / 'assets-ready.json', dict(plan_sha256=digest((out / 'plan.json').read_bytes()), items=results))


def backup_receipt(out, artifact_id):
    if not re.fullmatch(r'[0-9]+', str(artifact_id)):
        raise ValueError('Successful backup upload artifact ID required')
    out = Path(out)
    dump(out / 'backup-uploaded.json', dict(artifact_id=str(artifact_id),
         plan_sha256=digest((out / 'plan.json').read_bytes()),
         full_backup_sha256=digest((out / 'before' / 'all-live-posts.json').read_bytes())))


def journal(out, **row):
    nb.journal(out, dict(at=datetime.now(timezone.utc).isoformat(), **row))


def apply_run(out, maximum=0):
    out = Path(out)
    plan = load(out / 'plan.json')
    sha = digest((out / 'plan.json').read_bytes())
    receipt, readiness = load(out / 'backup-uploaded.json'), load(out / 'assets-ready.json')
    if (receipt.get('plan_sha256') != sha or readiness.get('plan_sha256') != sha or
            receipt.get('full_backup_sha256') != digest((out / 'before' / 'all-live-posts.json').read_bytes()) or
            not re.fullmatch(r'[0-9]+', receipt.get('artifact_id', ''))):
        raise ValueError('Backup upload/readiness not bound to this exact plan')
    changed = 0
    for item in plan['items']:
        ident = item['id']
        if maximum and changed >= maximum:
            break
        content = (out / 'planned-content' / (ident + '.html')).read_bytes().decode('utf-8')
        if digest(content) != item['desired_sha256']:
            raise ValueError('Planned HTML tampered')
        current = api('/posts/' + ident)
        blocked = policy_reason(current) or policy_reason(dict(current, content=content))
        if blocked:
            journal(out, id=ident, status='skipped-policy', reason=blocked)
            continue
        if metadata(current) != item['metadata']:
            journal(out, id=ident, status='skipped-concurrent', reason='metadata/status')
            continue
        current_sha = digest(current.get('content') or '')
        if current_sha == item['desired_sha256']:
            dump(out / 'after' / (ident + '.json'), current)
            journal(out, id=ident, status='idempotent')
            continue
        if current_sha != item['navy_sha256']:
            journal(out, id=ident, status='skipped-concurrent', reason='exact-content-guard')
            continue
        asset = readiness['items'].get(ident, {})
        try:
            expected = expected_asset_sha(item)
            if expected is not None and asset.get('sha256') != expected:
                raise ValueError('override asset SHA256 mismatch')
        except ValueError as exc:
            journal(out, id=ident, status='skipped-asset', reason=str(exc))
            continue
        if not asset.get('ready'):
            journal(out, id=ident, status='skipped-asset', reason=asset.get('reason'))
            continue
        if not current.get('etag'):
            journal(out, id=ident, status='skipped-concurrent', reason='missing ETag')
            continue
        try:
            updated = api('/posts/' + ident, 'PATCH', {'content': content}, etag=current['etag'])
        except (RuntimeError, urllib.error.HTTPError) as exc:
            if getattr(exc, 'code', None) == 412 or re.search(r'HTTP 412\b', str(exc)):
                journal(out, id=ident, status='skipped-concurrent', reason='ETag precondition')
                continue
            journal(out, id=ident, status='failed', reason=str(exc))
            raise
        dump(out / 'after' / (ident + '.json'), updated)
        assert_metadata(current, updated)
        if updated.get('content') != content:
            raise ValueError('Unexpected PATCH content response')
        journal(out, id=ident, status='applied', desired_sha256=item['desired_sha256'])
        changed += 1
        print(f'Applied {changed}: {ident}', flush=True)
    records = nb.journal_rows(out)
    complete = {r['id'] for r in records if r.get('status') in ('applied', 'idempotent')}
    dump(out / 'apply-summary.json', dict(planned=len(plan['items']), applied=len(complete),
         remaining=len(plan['items']) - len(complete), changed_this_invocation=changed,
         maximum=maximum, skipped_asset_ids=sorted({r['id'] for r in records if r.get('status') == 'skipped-asset'}),
         skipped_concurrent_ids=sorted({r['id'] for r in records if r.get('status') == 'skipped-concurrent'})))


def public_check(item):
    for attempt in range(4):
        try:
            request = urllib.request.Request(item['url'], headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(request, timeout=25) as response:
                text = response.read(2 * 1024 * 1024).decode('utf-8', 'replace')
                return dict(id=item['id'], status=response.status, image_present=item['image_url'] in text)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < 3:
                time.sleep(10 * 2 ** attempt)
                continue
            return dict(id=item['id'], status=exc.code, deferred=True)
        except OSError as exc:
            return dict(id=item['id'], deferred=True, reason=str(exc))


def verify_run(out, public=False):
    out = Path(out)
    plan = load(out / 'plan.json')
    current = {str(p['id']): p for p in all_live()}
    baseline = {str(p['id']): p for p in load(out / 'before' / 'all-live-posts.json')}
    complete = {r['id'] for r in nb.journal_rows(out) if r.get('status') in ('applied', 'idempotent')}
    rows, verified_items = [], []
    direct_rechecks = []
    for item in plan['items']:
        post = current.get(item['id'])
        expected = item['desired_sha256'] if item['id'] in complete or item['already_restored'] else item['navy_sha256']
        # A new concurrent LIVE post can shift collection pagination. Confirm an
        # absent/mismatched record by its exact ID; this is GET only, never repair.
        if not post or metadata(post) != item['metadata'] or digest(post.get('content') or '') != expected:
            post = api('/posts/' + item['id'])
            current[item['id']] = post
            direct_rechecks.append(item['id'])
        ok = bool(post and metadata(post) == item['metadata'] and digest(post.get('content') or '') == expected)
        rows.append(dict(id=item['id'], ok=ok, restored=expected == item['desired_sha256']))
        if ok and expected == item['desired_sha256']:
            verified_items.append(item)
    candidate_ids = {item['id'] for item in plan['items']}
    for ident, before in baseline.items():
        if ident in candidate_ids:
            continue
        post = current.get(ident)
        if not post or metadata(post) != metadata(before) or digest(post.get('content') or '') != digest(before.get('content') or ''):
            post = api('/posts/' + ident)
            current[ident] = post
            direct_rechecks.append(ident)
        ok = bool(post and metadata(post) == metadata(before) and
                  digest(post.get('content') or '') == digest(before.get('content') or ''))
        rows.append(dict(id=ident, ok=ok, restored=False, untouched_fallback=True))
    result = dict(api_verified=all(r['ok'] for r in rows), checked=len(rows), live_count=len(current),
                  restored=len(verified_items), records=rows, public_examples=[], direct_rechecks=direct_rechecks)
    # Persist authoritative API verification BEFORE optional public HTTP requests.
    dump(out / 'verification.json', result)
    if not result['api_verified']:
        raise ValueError('API verification differs; records retained in verification.json')
    if public:
        for item in verified_items[:3]:
            try:
                result['public_examples'].append(public_check(item))
            except Exception as exc:
                result['public_examples'].append(dict(id=item['id'], deferred=True, reason=str(exc)))
        dump(out / 'verification.json', result)
    print(json.dumps({k: v for k, v in result.items() if k != 'records'}), flush=True)
    return result


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('plan', 'assets', 'backup-uploaded', 'apply', 'verify'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--out', type=Path, required=True)
        if name == 'plan':
            cmd.add_argument('--source', type=Path, required=True)
            cmd.add_argument('--candidate-manifest', type=Path)
            cmd.add_argument('--overrides', type=Path, help='numeric ID mapping to SHA-bound photo-v1 overrides')
        elif name == 'backup-uploaded':
            cmd.add_argument('--artifact-id', required=True)
        elif name == 'apply':
            cmd.add_argument('--max', type=int, default=0)
        elif name == 'verify':
            cmd.add_argument('--public', action='store_true')
    args = parser.parse_args()
    if args.command == 'plan':
        plan_run(args.source, args.out, args.candidate_manifest, args.overrides)
    elif args.command == 'assets':
        assets_run(args.out)
    elif args.command == 'backup-uploaded':
        backup_receipt(args.out, args.artifact_id)
    elif args.command == 'apply':
        if args.max < 0:
            parser.error('max must be nonnegative')
        apply_run(args.out, args.max)
    else:
        verify_run(args.out, args.public)


if __name__ == '__main__':
    main()
