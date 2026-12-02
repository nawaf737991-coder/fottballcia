#!/usr/bin/env python3
"""Manual, SHA-bound, same-post cover correction. Never creates posts."""
from __future__ import annotations
import argparse
from html import escape
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen
from photo_first_restore import (_CoverDocument, _CreditHTML, api, metadata,
                                 assert_metadata, dump, digest, validate_url)
from navy_cover_migrate import _rewrite_tag, _apply, _jsonld_edits, _STALE, first_cover

BASE = 'https://nawaf737991-coder.github.io/fottballcia/img/photo-context-v1/'


def validate(row):
    ident = str(row.get('id', ''))
    if not re.fullmatch(r'[0-9]+', ident) or row.get('image_url') != BASE + ident + '.jpg':
        raise ValueError('Exact same-post own image URL required')
    validate_url(row['image_url'])
    if not re.fullmatch(r'[0-9a-f]{64}', row.get('asset_sha256', '')):
        raise ValueError('Expected SHA256 required')
    if not re.fullmatch(r'https://www\.fottballcia\.com/[0-9]{4}/[0-9]{2}/[^?#\s]+\.html', row.get('url', '')):
        raise ValueError('Exact existing post URL required')
    caption = row.get('caption_ar', '')
    if not caption.strip() or re.search(r'[<>\x00-\x1f\x7f]', caption):
        raise ValueError('Plain photo caption required')
    credit = ''.join(_CreditHTML(row.get('credit_html', '')).parts)
    if not credit.strip():
        raise ValueError('Verified attribution required')
    return dict(row, id=ident, credit_html=credit)


def rewrite(content, row):
    """Source-offset edits: cover image, adjacent credit, photo audit, schema image."""
    row = validate(row)
    doc = _CoverDocument(content)
    cover = doc.cover
    if not cover or not cover.wrapper or cover.wrapper.name != 'div':
        raise ValueError('Expected existing post-cover div')
    wrapper = doc.elements.get(cover.wrapper.start)
    if not wrapper:
        raise ValueError('Unclosed cover wrapper')
    old = cover.image.values.get('src', '')
    if old not in (row['old_image_url'], row['image_url']):
        raise ValueError('Cover changed since review')
    updates = {'src': row['image_url'], 'alt': row['caption_ar'], 'width': '1200', 'height': '675'}
    if 'title' in cover.image.values:
        updates['title'] = row['caption_ar']
    raw, _ = _rewrite_tag(cover.image, updates, set(_STALE))
    edits = [(cover.image.start, cover.image.end, raw)]
    raw, _ = _rewrite_tag(cover.wrapper, {'data-photo-context': 'club-v1'}, {'data-photo-attempts'})
    edits.append((cover.wrapper.start, cover.wrapper.end, raw))
    cursor = cover.image.end
    if cover.anchor:
        if cover.anchor.start not in doc.elements:
            raise ValueError('Unclosed cover anchor')
        cursor = doc.elements[cover.anchor.start][2]
        if cover.anchor.values.get('href') == old:
            anchor, _ = _rewrite_tag(cover.anchor, {'href': row['image_url']})
            edits.append((cover.anchor.start, cover.anchor.end, anchor))
    credit = '<div class="photo-credit" style="font-size:12px;color:#64748b;margin-top:6px">' + escape(row['caption_ar']) + ' ' + row['credit_html'] + '</div>'
    tail = content[cursor:wrapper[1]]
    if tail.strip():
        siblings = [(tag, close, end) for tag, close, end in doc.elements.values()
                    if tag.start >= cursor and end <= wrapper[1]
                    and not content[cursor:tag.start].strip()]
        if len(siblings) != 1:
            raise ValueError('Ambiguous cover credit boundaries')
        tag, close, end = siblings[0]
        text = doc.texts.get(tag.start, '').strip()
        inner = content[tag.end:close]
        marked = 'photo-credit' in tag.values.get('class', '').split()
        if (tag.name != 'div' or content[end:wrapper[1]].strip()
                or re.search(r'<\s*(?:img|iframe|script|p|h[1-6]|blockquote|ul|table)\b', inner, re.I)
                or not (marked or (text.startswith('صورة') and 'commons.wikimedia.org' in inner))):
            raise ValueError('Refuse to replace ordinary article text')
        edits.append((tag.start, end, credit))
    else:
        edits.append((cursor, cursor, credit))
    schema, warnings = _jsonld_edits(content, doc.scripts, (old,), row['image_url'])
    if warnings:
        raise ValueError('Unsupported existing schema: ' + '; '.join(warnings))
    edits.extend(schema)
    return _apply(content, edits)


def ready(row):
    request = Request(row['image_url'], headers={'User-Agent': 'Footballcia-Cover-Verification/1.0'})
    with urlopen(request, timeout=45) as response:
        if response.status != 200 or response.geturl() != row['image_url']:
            raise ValueError('Image is not ready at its final URL')
        payload = response.read(5_000_001)
    if len(payload) > 5_000_000 or digest(payload) != row['asset_sha256']:
        raise ValueError('Published image SHA mismatch')
    return {'url': row['image_url'], 'sha256': row['asset_sha256'], 'bytes': len(payload)}


def plan(manifest, out):
    rows = [validate(row) for row in manifest['replacements']]
    if not rows or len({r['id'] for r in rows}) != len(rows) or len(rows) > 11:
        raise ValueError('Expected 1–11 distinct reviewed posts')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for row in rows:
        image = ready(row)
        post = api('/posts/' + row['id'])
        if post.get('url') != row['url'] or metadata(post)['status'] != 'LIVE':
            raise ValueError('Post URL/status mismatch')
        before = post.get('content', '')
        after = rewrite(before, row)
        dump(out / (row['id'] + '-before.json'), post)
        (out / (row['id'] + '-before.html')).write_text(before, encoding='utf-8')
        (out / (row['id'] + '-after.html')).write_text(after, encoding='utf-8')
        entries.append({'id': row['id'], 'row': row, 'metadata': metadata(post),
                        'before_sha256': digest(before), 'after_sha256': digest(after),
                        'image': image, 'changed': before != after})
        print('PLANNED', row['id'], before != after, flush=True)
    result = {'entries': entries, 'planned': sum(x['changed'] for x in entries)}
    dump(out / 'plan.json', result)
    return result


def apply(out):
    out = Path(out)
    planned = json.loads((out / 'plan.json').read_text())
    receipt = json.loads((out / 'backup-receipt.json').read_text())
    if (not str(receipt.get('artifact_id', '')).isdigit()
            or receipt.get('plan_sha256') != digest((out / 'plan.json').read_bytes())):
        raise ValueError('Successful exact backup upload required')
    result = {'applied': [], 'idempotent': [], 'verified': []}
    for entry in planned['entries']:
        ident = entry['id']
        row = validate(entry['row'])
        ready(row)
        current = api('/posts/' + ident)
        if metadata(current) != entry['metadata']:
            raise ValueError('Concurrent metadata edit')
        actual = digest(current.get('content', ''))
        if actual == entry['after_sha256']:
            result['idempotent'].append(ident)
        else:
            if actual != entry['before_sha256'] or not current.get('etag'):
                raise ValueError('Concurrent content edit/missing ETag')
            after = (out / (ident + '-after.html')).read_text()
            if digest(after) != entry['after_sha256'] or rewrite(current['content'], row) != after:
                raise ValueError('Plan payload mismatch')
            changed = api('/posts/' + ident, 'PATCH', {'content': after}, etag=current['etag'])
            assert_metadata(current, changed)
            if digest(changed.get('content', '')) != entry['after_sha256']:
                raise ValueError('PATCH response mismatch')
            result['applied'].append(ident)
            dump(out / 'apply-summary.json', result)
        final = api('/posts/' + ident)
        if metadata(final) != entry['metadata'] or digest(final.get('content', '')) != entry['after_sha256']:
            raise ValueError('Read-back mismatch')
        if first_cover(final['content'])['src'] != row['image_url']:
            raise ValueError('Cover verification mismatch')
        result['verified'].append(ident)
        dump(out / (ident + '-verified.json'), final)
        dump(out / 'apply-summary.json', result)
        print('VERIFIED', ident, flush=True)
    result['complete'] = len(result['verified']) == len(planned['entries'])
    dump(out / 'apply-summary.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['plan', 'backup-uploaded', 'apply'])
    parser.add_argument('--manifest', default='data/photo-context-repairs-v1.json')
    parser.add_argument('--out', required=True)
    parser.add_argument('--artifact-id')
    args = parser.parse_args()
    if args.command == 'plan':
        plan(json.loads(Path(args.manifest).read_text()), args.out)
    elif args.command == 'apply':
        apply(args.out)
    else:
        if not args.artifact_id or not args.artifact_id.isdigit():
            raise ValueError('Numeric backup artifact receipt required')
        dump(Path(args.out) / 'backup-receipt.json', {'artifact_id': args.artifact_id,
             'plan_sha256': digest((Path(args.out) / 'plan.json').read_bytes())})


if __name__ == '__main__':
    main()
