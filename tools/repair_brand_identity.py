#!/usr/bin/env python3
"""Manual brand-only Blogger maintenance; default command is read-only plan.

Only content is PATCHed. No Blogger POST/DELETE, lifecycle, settings, profile,
image binary, title, URL, label, publication-date or editorial changes. OAuth
refresh uses the existing four secrets. Writes are never automatically retried.

Workflow outputs: plan.json (schema/run/blog_id/counts/allowlist_sha256/
backup_sha256/entries), backup-receipt.json (artifact_id/run/plan_sha256),
apply-receipt.json (complete/pending/writes/verified/error), result.json
(schema/mode/complete/counts/entries/limitations and, after apply,
backup_artifact_id/applied/idempotent/verified). Backups may contain private
DRAFT/SCHEDULED bodies: keep artifacts private; stdout contains counts/IDs only.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SITE = 'https://www.fottballcia.com'
DEFAULT_OUT = 'artifacts/brand-identity'
OLD = ('عالم المستديرة', 'عالم المستديره')
BRAND = 'Footballcia'
STATUSES = {'posts': ('LIVE', 'DRAFT', 'SCHEDULED'),
            'pages': ('LIVE', 'DRAFT', 'SOFT_TRASHED')}
LIMITATIONS = [
    'Image pixels, historical logos/watermarks and embedded remote content are not inspected or changed.',
    'All hyperlink/media attributes and absolute URL spans are preserved, including any legacy identity there.',
    'Titles, labels, URLs, author/profile metadata and all other non-content fields are audit-only.',
    'Soft-trashed Pages are backed up and counted but never patched; trashed Posts are outside the requested inventory.',
]
# Source-offset protection: never parse and reserialize HTML or JSON.
ATTR_URL = re.compile(r'''(?is)\b(?:[\w:-]*href|[\w:-]*src|srcset|[\w:-]*srcset|poster|action|formaction|cite|background|data|longdesc)\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)''')
ABS_URL = re.compile(r'''(?i)(?:[a-z][a-z0-9+.-]*:(?://|\\/\\/)|//)[^\s<>"'()]+''')
CSS_URL = re.compile(r'''(?is)\burl\(\s*(?:"[^"]*"|'[^']*'|[^)]*)\s*\)''')
JSON_STRING = re.compile(r'"(?:\\.|[^"\\])*"')
URI_START = re.compile(r'^(?:[a-z][a-z0-9+.-]*:|//)', re.I)
ESCAPED = tuple(json.dumps(name, ensure_ascii=True)[1:-1] for name in OLD)
MATCH = re.compile('|'.join(re.escape(name) for name in OLD) + '|' +
                   '|'.join('(?i:' + re.escape(name) + ')' for name in ESCAPED))


def now():
    return datetime.now(timezone.utc).isoformat()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def run_identity():
    return {'run_id': os.environ.get('GITHUB_RUN_ID', ''),
            'run_attempt': os.environ.get('GITHUB_RUN_ATTEMPT', '')}


def atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    with temp.open('w', encoding='utf-8', newline='') as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    temp.replace(path)
    directory = os.open(str(path.parent), os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def dump(path, value):
    atomic(path, json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def rewrite(content):
    """Exact literals (or their all-\\u JSON spelling), outside URL spans only.

    Returns exact source edits as proof: concatenating untouched source slices
    and replacement tokens is the ONLY way output is constructed. No whitespace,
    punctuation, markup, prose or unrelated Footballcia token is normalized.
    """
    if not isinstance(content, str):
        raise ValueError('Full string body required')
    protected = sorted((m.start(), m.end()) for pattern in (ATTR_URL, ABS_URL, CSS_URL)
                       for m in pattern.finditer(content))
    # Also protect complete quoted URI values: data/mailto/blob URLs and JSON
    # URL values whose colon or slashes are Unicode-escaped. Decode for detection
    # ONLY; never serialize the document or write a decoded URL back to Blogger.
    for token in JSON_STRING.finditer(content):
        try:
            value = json.loads(token.group())
        except ValueError:
            continue
        if URI_START.match(value):
            protected.append((token.start(), token.end()))
    edits, skipped = [], 0
    for match in MATCH.finditer(content):
        if any(start < match.end() and end > match.start() for start, end in protected):
            skipped += 1
            continue
        edits.append({'start': match.start(), 'end': match.end(), 'old': match.group(), 'new': BRAND})
    parts, reverse, cursor = [], [], 0
    for edit in edits:
        untouched = content[cursor:edit['start']]
        parts.extend((untouched, BRAND))
        reverse.extend((untouched, edit['old']))
        cursor = edit['end']
    parts.append(content[cursor:])
    reverse.append(content[cursor:])
    if ''.join(reverse) != content:
        raise ValueError('Exact brand-only source proof failed')
    return ''.join(parts), edits, skipped


class BloggerAPI:
    """Only blog GET, full Posts/Pages ADMIN GET and conditional content PATCH."""
    def __init__(self):
        self.secrets = {name: os.environ.get(name, '') for name in
                        ('BLOGGER_BLOG_ID', 'GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'GOOGLE_REFRESH_TOKEN')}
        if not all(self.secrets.values()) or not re.fullmatch(r'[0-9]+', self.secrets['BLOGGER_BLOG_ID']):
            raise ValueError('The four existing Blogger OAuth secrets are required')
        self.blog_id = self.secrets['BLOGGER_BLOG_ID']
        self.token = None

    def access_token(self):
        if not self.token:
            payload = urlencode({'client_id': self.secrets['GOOGLE_CLIENT_ID'],
                                 'client_secret': self.secrets['GOOGLE_CLIENT_SECRET'],
                                 'refresh_token': self.secrets['GOOGLE_REFRESH_TOKEN'],
                                 'grant_type': 'refresh_token'}).encode()
            request = Request('https://oauth2.googleapis.com/token', data=payload,
                              headers={'Content-Type': 'application/x-www-form-urlencoded'}, method='POST')
            with urlopen(request, timeout=45) as response:
                self.token = json.load(response)['access_token']
        return self.token

    def __call__(self, path='', method='GET', data=None, etag='', **params):
        collection = re.fullmatch(r'/(posts|pages)', path)
        individual = re.fullmatch(r'/(posts|pages)/[0-9]+', path)
        if not ((method == 'GET' and (path == '' or collection or individual)) or
                (method == 'PATCH' and individual)):
            raise ValueError('Only blog/Posts/Pages GET and individual content PATCH permitted')
        if method == 'PATCH':
            if (not isinstance(data, dict) or set(data) != {'content'} or
                    not isinstance(data['content'], str) or not data['content'] or not etag or params):
                raise ValueError('Content-only If-Match PATCH required; no lifecycle parameters')
        elif data is not None or etag:
            raise ValueError('GET must be read-only')
        if method == 'GET':
            allowed = {'view'} | ({'status', 'fetchBodies', 'maxResults', 'pageToken'} if collection else set())
            if collection and collection.group(1) == 'posts':
                allowed.add('orderBy')
            if set(params) - allowed:
                raise ValueError('Unexpected read parameter')
        url = 'https://www.googleapis.com/blogger/v3/blogs/' + self.blog_id + path
        if params:
            url += '?' + urlencode(params, doseq=True)
        headers = {'Authorization': 'Bearer ' + self.access_token(), 'Accept': 'application/json',
                   'User-Agent': 'Footballcia-Brand-Identity/1.0'}
        if etag:
            headers['If-Match'] = etag
        if data is not None:
            headers['Content-Type'] = 'application/json; charset=utf-8'
        request = Request(url, data=encoded(data).encode() if data is not None else None,
                          headers=headers, method=method)
        try:
            with urlopen(request, timeout=60) as response:
                result = json.load(response)
                if individual and response.headers.get('ETag') and not result.get('etag'):
                    result['etag'] = response.headers['ETag']
                return result
        except HTTPError as exc:
            raise RuntimeError('Blogger HTTP ' + str(exc.code) + ' for ' + method + ' ' + path +
                               '; no automatic write retries; inspect the durable receipt') from None


def listing(api, collection, status, backup_dir=None):
    if collection not in STATUSES or status not in STATUSES[collection]:
        raise ValueError('Unapproved collection/status')
    rows, ids, tokens, token, index = [], set(), set(), '', 0
    while True:
        params = {'view': 'ADMIN', 'status': status, 'fetchBodies': 'true', 'maxResults': 100}
        if collection == 'posts':
            params['orderBy'] = 'updated'
        if token:
            params['pageToken'] = token
        result = api('/' + collection, **params)
        if backup_dir is not None:
            dump(Path(backup_dir) / (collection + '-' + status + '-' + str(index) + '.json'), result)
        for row in result.get('items', []):
            ident = str(row.get('id', ''))
            if not re.fullmatch(r'[0-9]+', ident) or ident in ids:
                raise ValueError('Invalid/duplicate ID in paginated inventory')
            if not isinstance(row.get('content'), str):
                raise ValueError('Listing omitted a body despite fetchBodies=true')
            if row.get('status') and row['status'].upper() != status:
                raise ValueError('Contradictory ADMIN LIST status')
            ids.add(ident)
            rows.append(row)
        token = result.get('nextPageToken') or ''
        if not token:
            return rows
        if token in tokens:
            raise ValueError('Repeated pagination token; incomplete inventory')
        tokens.add(token)
        index += 1


def metadata(row, status):
    if row.get('status') and row['status'].upper() != status:
        raise ValueError('Resource status changed')
    if not re.fullmatch(r'[0-9]+', str(row.get('id', ''))) or not isinstance(row.get('title'), str):
        raise ValueError('Full resource identity required')
    if not isinstance(row.get('url'), str) or not isinstance(row.get('content'), str):
        raise ValueError('Full resource URL and body required')
    keys = ('id', 'url', 'title', 'labels', 'published', 'author', 'blog', 'customMetaData', 'location', 'trashed')
    return dict({key: row.get(key) for key in keys}, status=status)


def same(expected, actual, status, content_sha):
    if metadata(actual, status) != expected or digest(actual['content']) != content_sha:
        raise ValueError('Concurrent metadata/status/content edit or read-back mismatch')


def prove_status(api, collection, row, status):
    # Do not guess LIVE when GET omits status. A fresh full ADMIN LIST of the
    # exact status must contain the matching ID, metadata AND exact body.
    if row.get('status'):
        metadata(row, status)
        return
    matches = [item for item in listing(api, collection, status) if str(item['id']) == str(row['id'])]
    if len(matches) != 1:
        raise ValueError('Fresh ADMIN LIST does not prove the planned status')
    same(metadata(row, status), matches[0], status, digest(row['content']))


def native_live_count(blog, entries):
    count = blog.get('posts', {}).get('totalItems')
    if isinstance(count, bool) or not str(count).isdigit():
        raise ValueError('Native blog.posts.totalItems required to prove complete LIVE inventory')
    actual = sum(e['collection'] == 'posts' and e['metadata']['status'] == 'LIVE' for e in entries)
    if actual != int(count):
        print('INCOMPLETE LIVE INVENTORY: native=' + str(count) + '; unique ADMIN IDs=' + str(actual),
              file=sys.stderr, flush=True)
        raise ValueError('Incomplete LIVE inventory: ADMIN unique IDs do not match native blog.posts.totalItems')
    return int(count)


def backup_hashes(out):
    return {str(path.relative_to(out)): digest(path.read_bytes())
            for path in sorted((out / 'backup').rglob('*')) if path.is_file()}


def entry_for(collection, row, status):
    after, edits, protected = rewrite(row['content'])
    other = dict(row)
    other.pop('content', None)
    noncontent = len(list(MATCH.finditer(encoded(other))))
    return {'collection': collection, 'id': str(row['id']), 'metadata': metadata(row, status),
            'action': 'patch' if edits and status != 'SOFT_TRASHED' else 'audit-only' if edits else 'noop',
            'before_sha256': digest(row['content']), 'after_sha256': digest(after),
            'replacements': len(edits), 'protected_occurrences': protected,
            'noncontent_occurrences': noncontent}


def plan(out=DEFAULT_OUT, api=None):
    out = Path(out)
    if any((out / name).exists() for name in ('plan.json', 'backup', 'backup-receipt.json', 'apply-receipt.json')):
        raise ValueError('Output already contains a run; use a fresh directory')
    api = api or BloggerAPI()
    blog = api('')
    if blog.get('url', '').rstrip('/') != SITE or not re.fullmatch(r'[0-9]+', str(blog.get('id', ''))):
        raise ValueError('Wrong target blog')
    dump(out / 'backup/blog.json', blog)
    entries = []
    for collection, statuses in STATUSES.items():
        seen = set()
        for status in statuses:
            for listed in listing(api, collection, status, out / 'backup/lists'):
                ident = str(listed['id'])
                if ident in seen:
                    raise ValueError('Resource appeared in multiple statuses; inventory changed')
                seen.add(ident)
                current = api('/' + collection + '/' + ident, view='ADMIN')
                same(metadata(listed, status), current, status, digest(listed['content']))
                # Complete originals, not merely a content subset, for EVERY item.
                dump(out / ('backup/' + collection + '/' + ident + '.json'), current)
                atomic(out / ('backup/' + collection + '/' + ident + '.html'), current['content'])
                entries.append(entry_for(collection, current, status))
        print('INVENTORIED', collection, len(seen), flush=True)
    expected_live = native_live_count(blog, entries)
    counts = {collection: {'scanned': sum(e['collection'] == collection for e in entries),
                           'affected': sum(e['collection'] == collection and e['replacements'] > 0 for e in entries),
                           'planned': sum(e['collection'] == collection and e['action'] == 'patch' for e in entries),
                           'replacements': sum(e['replacements'] for e in entries if e['collection'] == collection),
                           'protected_occurrences': sum(e['protected_occurrences'] for e in entries if e['collection'] == collection),
                           'noncontent_occurrences': sum(e['noncontent_occurrences'] for e in entries if e['collection'] == collection)}
              for collection in STATUSES}
    planned = {'schema': 1, 'created_at': now(), 'run': run_identity(), 'blog_id': str(blog['id']),
               'counts': counts, 'entries': entries, 'allowlist_sha256': digest(encoded(entries)),
               'backup_sha256': backup_hashes(out), 'limitations': LIMITATIONS,
               'inventory': {'native_live_posts': expected_live, 'post_order_by': 'updated', 'complete': True}}
    dump(out / 'plan.json', planned)
    result = {'schema': 1, 'mode': 'plan', 'complete': True, 'counts': counts,
              'entries': entries, 'limitations': LIMITATIONS, 'inventory': planned['inventory']}
    dump(out / 'result.json', result)
    print('READ-ONLY PLAN', encoded(counts), flush=True)
    return planned


def check_backup(out, planned):
    if not planned.get('backup_sha256') or backup_hashes(out) != planned['backup_sha256']:
        raise ValueError('Complete original backup changed or missing')
    if digest(encoded(planned['entries'])) != planned.get('allowlist_sha256'):
        raise ValueError('Plan allowlist changed')
    seen = set()
    for entry in planned['entries']:
        collection, ident = entry['collection'], entry['id']
        if collection not in STATUSES or not re.fullmatch(r'[0-9]+', ident) or (collection, ident) in seen:
            raise ValueError('Invalid plan allowlist identity')
        seen.add((collection, ident))
        status = entry['metadata']['status']
        if status not in STATUSES[collection]:
            raise ValueError('Invalid planned status')
        original = load(out / ('backup/' + collection + '/' + ident + '.json'))
        if entry_for(collection, original, status) != entry:
            raise ValueError('Plan is not the exact brand-only transformation of the original')
        if (out / ('backup/' + collection + '/' + ident + '.html')).read_bytes() != original['content'].encode('utf-8'):
            raise ValueError('Original HTML backup mismatch')


def backup_uploaded(out, artifact_id):
    out = Path(out)
    if not re.fullmatch(r'[0-9]+', str(artifact_id or '')):
        raise ValueError('Successful numeric upload-artifact ID required')
    planned = load(out / 'plan.json')
    if planned.get('run') != run_identity():
        raise ValueError('Backup requires this exact workflow run and attempt')
    check_backup(out, planned)
    receipt = {'artifact_id': str(artifact_id), 'uploaded_at': now(), 'run': run_identity(),
               'plan_sha256': digest((out / 'plan.json').read_bytes())}
    dump(out / 'backup-receipt.json', receipt)
    return receipt


def apply(out=DEFAULT_OUT, api=None):
    out = Path(out)
    planned = load(out / 'plan.json')
    uploaded = load(out / 'backup-receipt.json')  # BEFORE any network operation.
    plan_sha = digest((out / 'plan.json').read_bytes())
    if (not re.fullmatch(r'[0-9]+', str(uploaded.get('artifact_id', ''))) or
            uploaded.get('plan_sha256') != plan_sha or uploaded.get('run') != run_identity() or
            planned.get('run') != run_identity()):
        raise ValueError('Plan-bound uploaded backup required on this exact run/attempt')
    check_backup(out, planned)
    receipt_path = out / 'apply-receipt.json'
    receipt = load(receipt_path) if receipt_path.exists() else {
        'schema': 1, 'started_at': now(), 'plan_sha256': plan_sha, 'run': run_identity(),
        'backup_artifact_id': uploaded['artifact_id'], 'writes': [], 'verified': []}
    if receipt.get('plan_sha256') != plan_sha or receipt.get('run') != run_identity():
        raise ValueError('Apply receipt belongs to another plan/run')
    receipt['complete'] = False
    dump(receipt_path, receipt)
    api = api or BloggerAPI()
    applied, idempotent, verified = [], [], []
    try:
        blog = api('')
        if str(blog.get('id')) != planned['blog_id'] or blog.get('url', '').rstrip('/') != SITE:
            raise ValueError('Target blog identity changed')
        native_live_count(blog, planned['entries'])
        for entry in planned['entries']:
            if entry['action'] != 'patch':
                continue
            collection, ident = entry['collection'], entry['id']
            key = collection + '/' + ident
            path = '/' + key
            status = entry['metadata']['status']
            original = load(out / ('backup/' + key + '.json'))
            after, edits, _ = rewrite(original['content'])
            if not edits or digest(after) != entry['after_sha256']:
                raise ValueError('Exact brand-only proof changed')
            current = api(path, view='ADMIN')
            actual = digest(current.get('content', ''))
            same(entry['metadata'], current, status, actual)
            prove_status(api, collection, current, status)
            pending = receipt.get('pending') if receipt.get('pending', {}).get('key') == key else None
            if actual == entry['after_sha256']:
                idempotent.append(key)
                if pending:
                    receipt.setdefault('reconciled', []).append({'key': key, 'at': now(), 'outcome': 'desired-content-proved'})
                    receipt.pop('pending')
                    dump(receipt_path, receipt)
            elif actual == entry['before_sha256']:
                if pending:
                    raise ValueError('Ambiguous PATCH outcome; never retry automatically; use a reviewed fresh plan')
                if receipt.get('pending'):
                    raise ValueError('Earlier ambiguous PATCH must be reconciled before any new write')
                # Fresh GET supplies the If-Match, not the backed-up ETag. Require
                # it even if the original LIST happened to omit an ETag.
                if not current.get('etag'):
                    raise ValueError('Fresh ETag missing; refusing unguarded PATCH')
                receipt['pending'] = {'key': key, 'at': now(), 'etag': current['etag'],
                                      'before_sha256': actual, 'after_sha256': entry['after_sha256']}
                dump(receipt_path, receipt)
                changed = api(path, 'PATCH', {'content': after}, etag=current['etag'])
                # FIRST action after successful PATCH: persist the complete API
                # response, even if server returned unexpected body/metadata.
                receipt['writes'].append({'key': key, 'at': now(), 'operation': 'PATCH', 'response': changed})
                dump(receipt_path, receipt)
                same(entry['metadata'], changed, status, entry['after_sha256'])
                receipt.pop('pending')
                dump(receipt_path, receipt)
                applied.append(key)
            else:
                raise ValueError('Concurrent content edit; refusing to overwrite')
            final = api(path, view='ADMIN')
            same(entry['metadata'], final, status, entry['after_sha256'])
            prove_status(api, collection, final, status)
            dump(out / ('verified/' + key + '.json'), final)
            proof = {'key': key, 'metadata': metadata(final, status), 'content_sha256': digest(final['content'])}
            receipt['verified'] = [r for r in receipt['verified'] if r['key'] != key] + [proof]
            dump(receipt_path, receipt)
            verified.append(key)
            print('VERIFIED', key, flush=True)
        # Final matching full ADMIN inventory and GET read-back for EVERY affected
        # item, including status omission. Final inventory also reports new legacy
        # occurrences from concurrently created content without silently editing it.
        fresh = {}
        for collection, statuses in STATUSES.items():
            for status in statuses:
                for row in listing(api, collection, status):
                    key = collection + '/' + str(row['id'])
                    if key in fresh:
                        raise ValueError('Resource changed status during final inventory')
                    fresh[key] = (row, status)
        for entry in planned['entries']:
            if entry['action'] != 'patch':
                continue
            key = entry['collection'] + '/' + entry['id']
            if key not in fresh or fresh[key][1] != entry['metadata']['status']:
                raise ValueError('Final status inventory mismatch')
            same(entry['metadata'], fresh[key][0], fresh[key][1], entry['after_sha256'])
            final = api('/' + key, view='ADMIN')
            same(entry['metadata'], final, fresh[key][1], entry['after_sha256'])
        final_blog = api('')
        if str(final_blog.get('id')) != planned['blog_id'] or final_blog.get('url', '').rstrip('/') != SITE:
            raise ValueError('Final blog identity mismatch')
        final_count = native_live_count(final_blog, [
            {'collection': key.split('/')[0], 'metadata': {'status': status}}
            for key, (_, status) in fresh.items()])
        receipt.update(complete=True, finished_at=now())
        receipt.pop('error', None)
        dump(receipt_path, receipt)
        remaining = {'content_occurrences': sum(len(list(MATCH.finditer(row['content']))) for row, _ in fresh.values()),
                     'noncontent_occurrences': sum(entry_for(key.split('/')[0], row, status)['noncontent_occurrences']
                                                  for key, (row, status) in fresh.items())}
        result = {'schema': 1, 'mode': 'apply', 'complete': True, 'counts': planned['counts'],
                  'backup_artifact_id': uploaded['artifact_id'], 'entries': planned['entries'],
                  'applied': applied, 'idempotent': idempotent, 'verified': verified,
                  'remaining': remaining, 'limitations': LIMITATIONS,
                  'inventory': {'native_live_posts': final_count, 'post_order_by': 'updated', 'complete': True}}
        dump(out / 'result.json', result)
        print('COMPLETE', len(applied), 'patched;', len(idempotent), 'unchanged;', len(verified), 'verified', flush=True)
        return result
    except Exception as exc:
        receipt.update(complete=False, error={'at': now(), 'type': type(exc).__name__,
                                             'message': 'Aborted; inspect private receipts and fresh state before any retry.'})
        dump(receipt_path, receipt)
        dump(out / 'result.json', {'schema': 1, 'mode': 'apply', 'complete': False,
                                  'counts': planned['counts'], 'applied': applied, 'idempotent': idempotent,
                                  'verified': verified, 'limitations': LIMITATIONS,
                                  'error_type': type(exc).__name__})
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', nargs='?', default='plan', choices=('plan', 'backup-uploaded', 'apply'))
    parser.add_argument('--out', default=DEFAULT_OUT)
    parser.add_argument('--artifact-id')
    args = parser.parse_args(argv)
    if args.command == 'plan':
        return plan(args.out)
    if args.command == 'backup-uploaded':
        return backup_uploaded(args.out, args.artifact_id)
    return apply(args.out)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as error:
        # Do not log private draft titles, bodies, URLs, API responses or tokens.
        print('BRAND IDENTITY ABORTED:', type(error).__name__, '; inspect private artifacts.', file=sys.stderr, flush=True)
        sys.exit(1)
