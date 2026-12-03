#!/usr/bin/env python3
"""Manually maintain exactly five Blogger Pages, never articles or blog settings.

Manifest: {"target_blog": {"name": "...", "description": "..."}, "pages": [
  {"key": "about|contact|privacy|terms|disclaimer", "title": "Arabic title",
   "existing_id": "... or null", "existing_url": "... or null",
   "slug": "terms-of-use", "html": "<article>...</article>"}, ...]}.
The three established IDs/URLs are pinned below. New-page slugs are pinned too.

Default command is read-only plan. Workflow dry=1 is the default; dry=0 runs
plan -> upload backup -> backup-uploaded -> apply. All output defaults to
artifacts/core-pages. No account login, third-party packages, LLM or sports API.

Contract references (the generated client is newer than reference prose):
https://developers.google.com/blogger/docs/3.0/reference/pages
https://developers.google.com/blogger/docs/3.0/reference/pages/list
https://googleapis.github.io/google-api-python-client/docs/dyn/blogger_v3.pages.html
The current client documents pagination, LIVE/DRAFT/SOFT_TRASHED, isDraft, ETags.
Native Blogger header name/description require UI; this program NEVER edits them.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SITE = 'https://www.fottballcia.com'
KNOWN = {
    'about': ('4969225187928068660', SITE + '/p/blog-page_29.html'),
    'contact': ('1072865707821936452', SITE + '/p/blog-page_74.html'),
    'privacy': ('908910237413740646', SITE + '/p/blog-page.html'),
}
NEW = {'terms': 'terms-of-use', 'disclaimer': 'disclaimer'}
KEYS = tuple(KNOWN) + tuple(NEW)
ALIASES = {'terms-of-use': 'terms', 'terms_of_use': 'terms', 'privacy-policy': 'privacy'}
DEFAULT_OUT = 'artifacts/core-pages'


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    if not isinstance(value, bytes):
        value = value.encode('utf-8')
    return hashlib.sha256(value).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def dump(path, value):
    """Atomically persist receipts, including each successful individual write."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    with temp.open('w', encoding='utf-8') as handle:
        handle.write(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
        handle.flush()
        os.fsync(handle.fileno())
    temp.replace(path)


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def run_identity():
    return {'run_id': os.environ.get('GITHUB_RUN_ID', ''),
            'run_attempt': os.environ.get('GITHUB_RUN_ATTEMPT', '')}


class TextBody(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.text = []
        self.skip = 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)


def require_text(value, field):
    if not isinstance(value, str) or not value.strip() or '\x00' in value:
        raise ValueError('Nonempty ' + field + ' required')
    return value


def page_url(slug):
    return SITE + '/p/' + slug + '.html'


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or not isinstance(manifest.get('pages'), list):
        raise ValueError('Manifest requires a pages array')
    target = manifest.get('target_blog') or manifest.get('blog') or {
        'name': manifest.get('target_blog_name'),
        'description': manifest.get('target_blog_description'),
    }
    target = {k: require_text(target.get(k), 'target_blog.' + k) for k in ('name', 'description')}
    rows = []
    for raw in manifest['pages']:
        row = dict(raw)
        row['key'] = ALIASES.get(row.get('key'), row.get('key'))
        key = row['key']
        if key not in KEYS:
            raise ValueError('Unapproved core page key')
        for field in ('title', 'slug', 'html'):
            require_text(row.get(field), key + '.' + field)
        if not ''.join(TextBody(row['html']).text).strip():
            raise ValueError('Page body must contain visible text: ' + key)
        # Established Blogger URLs legitimately contain blog-page_29/blog-page_74.
        if not re.fullmatch(r'[a-z0-9]+(?:[-_][a-z0-9]+)*', row['slug']):
            raise ValueError('Safe English permalink slug required')
        if not re.search(r'[\u0600-\u06ff]', row['title']):
            raise ValueError('Final Arabic page title required')
        ident = str(row.get('existing_id') or '')
        url = row.get('existing_url') or ''
        if url.startswith('/'):
            url = SITE + url
        if key in KNOWN:
            if (ident, url) != KNOWN[key]:
                raise ValueError('Established page ID and URL must be preserved: ' + key)
        else:
            if ident or url or row['slug'] != NEW[key]:
                raise ValueError('New page must use its approved slug without an invented ID/URL')
        row.update(existing_id=ident, existing_url=url)
        rows.append({k: row[k] for k in ('key', 'title', 'existing_id', 'existing_url', 'slug', 'html')})
    if len(rows) != 5 or {r['key'] for r in rows} != set(KEYS):
        raise ValueError('Exactly five distinct approved core pages required')
    if len({r['title'] for r in rows}) != 5 or len({r['slug'] for r in rows}) != 5:
        raise ValueError('Distinct page titles and slugs required')
    return {'target_blog': target, 'pages': sorted(rows, key=lambda row: KEYS.index(row['key']))}


class BloggerAPI:
    """Minimal existing-refresh-token OAuth; allowlisted Pages and blog GET only.

    No write is ever automatically retried, even after an HTTP/network error.
    Every PATCH needs a fresh resource ETag (If-Match); a 412 is a hard failure.
    """
    def __init__(self):
        names = ('BLOGGER_BLOG_ID', 'GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'GOOGLE_REFRESH_TOKEN')
        self.secrets = {name: os.environ.get(name, '') for name in names}
        if not all(self.secrets.values()) or not re.fullmatch(r'[0-9]+', self.secrets['BLOGGER_BLOG_ID']):
            raise ValueError('The four existing Blogger OAuth GitHub secrets are required')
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
        collection = path == '/pages'
        individual = bool(re.fullmatch(r'/pages/[0-9]+', path))
        allowed = ((path == '' and method == 'GET') or
                   (collection and method in ('GET', 'POST')) or
                   (individual and method in ('GET', 'PATCH')))
        if not allowed:
            raise ValueError('Only Pages endpoints and blog GET are permitted')
        if method in ('POST', 'PATCH'):
            if not isinstance(data, dict) or set(data) != {'title', 'content'}:
                raise ValueError('Only title and content may be written')
            for field in ('title', 'content'):
                require_text(data[field], field)
            if method == 'PATCH' and (not etag or params):
                raise ValueError('Conditional PATCH required; no publish/revert/metadata parameters')
            if method == 'POST' and params != {'isDraft': 'false'}:
                raise ValueError('Only explicitly live new Pages may be created')
        elif data is not None:
            raise ValueError('GET may not have a body')
        if method == 'GET':
            allowed_params = {'view'} | ({'status', 'fetchBodies', 'maxResults', 'pageToken'} if collection else set())
            if set(params) - allowed_params:
                raise ValueError('Unexpected read parameter')
        url = 'https://www.googleapis.com/blogger/v3/blogs/' + self.blog_id + path
        if params:
            url += '?' + urlencode(params, doseq=True)
        headers = {'Authorization': 'Bearer ' + self.access_token(),
                   'Accept': 'application/json', 'User-Agent': 'Footballcia-Core-Pages/1.0'}
        if etag:
            headers['If-Match'] = etag
        if data is not None:
            headers['Content-Type'] = 'application/json; charset=utf-8'
        request = Request(url, data=encoded(data).encode() if data is not None else None,
                          method=method, headers=headers)
        try:
            with urlopen(request, timeout=60) as response:
                result = json.load(response)
                header_etag = response.headers.get('ETag')
                if header_etag and individual and 'etag' not in result:
                    result['etag'] = header_etag
                return result
        except HTTPError as exc:
            # Do not expose authentication headers or refresh-token responses.
            raise RuntimeError('Blogger HTTP ' + str(exc.code) + ' for ' + method + ' ' + (path or 'blog GET') +
                               '; writes are never retried; inspect receipts and re-list on a new run') from None


def listing(api, status, backup_dir=None):
    pages, seen_ids, seen_tokens, token, index = [], set(), set(), '', 0
    while True:
        params = {'view': 'ADMIN', 'fetchBodies': 'true', 'maxResults': 100, 'status': status}
        if token:
            params['pageToken'] = token
        result = api('/pages', **params)
        if backup_dir is not None:
            dump(Path(backup_dir) / ('list-' + status.lower() + '-' + str(index) + '.json'), result)
        for page in result.get('items', []):
            ident = str(page.get('id', ''))
            if not re.fullmatch(r'[0-9]+', ident) or ident in seen_ids:
                raise ValueError('Invalid/duplicate page ID in paginated listing')
            if not isinstance(page.get('content'), str):
                raise ValueError('Page listing omitted a body despite fetchBodies=true')
            seen_ids.add(ident)
            pages.append(page)
        token = result.get('nextPageToken') or ''
        if not token:
            return pages
        if token in seen_tokens:
            raise ValueError('Repeated pagination token; refusing an incomplete inventory')
        seen_tokens.add(token)
        index += 1


def fingerprint(page):
    """Title + exact body + URL, not just a content-only checksum."""
    return digest(encoded({key: page.get(key) for key in ('title', 'content', 'url')}))


def preserved(page):
    # updated legitimately changes after an edit; published/date and status may not.
    # Missing status is not a draft flag; live status is proved via an explicit LIST.
    return {key: page.get(key) for key in ('id', 'url', 'published', 'author', 'blog', 'trashed')}


def same_preserved(before, after):
    status_changed = (before.get('status') and after.get('status')
                      and before['status'].upper() != after['status'].upper())
    if preserved(before) != preserved(after) or status_changed:
        raise ValueError('Page URL/publication date/status/identity changed')


def assert_page(page, ident, url):
    if (not re.fullmatch(r'[0-9]+', str(ident or ''))
            or str(page.get('id')) != str(ident) or page.get('url') != url):
        raise ValueError('Page ID/URL mismatch; never reuse an ID at a different URL')
    if page.get('status') and page['status'].upper() != 'LIVE':
        raise ValueError('Target page is not live')
    if not isinstance(page.get('title'), str) or not isinstance(page.get('content'), str):
        raise ValueError('Full page title and body required')


def prove_live(page, live):
    match = [other for other in live if str(other.get('id')) == str(page.get('id'))]
    if len(match) != 1 or fingerprint(match[0]) != fingerprint(page):
        raise ValueError('Live LIST must prove matching page ID, title, URL and body')
    if page.get('status') and page['status'].upper() != 'LIVE':
        raise ValueError('Contradictory page status')


def choose(row, pages):
    key = row['key']
    expected_url = row['existing_url'] or page_url(row['slug'])
    names = {row['title'].strip().casefold(), row['slug'].casefold(), row['slug'].replace('-', ' ').casefold()}
    candidates = []
    for page in pages:
        by_id = bool(row['existing_id']) and str(page['id']) == row['existing_id']
        by_url = page.get('url') == expected_url
        by_name = page.get('title', '').strip().casefold() in names
        if by_name and not by_url:
            raise ValueError('Foreign same-name page at unexpected URL: ' + key)
        if by_id or by_url or by_name:
            candidates.append(page)
    if len(candidates) > 1:
        raise ValueError('Ambiguous duplicate core page: ' + key)
    if not candidates:
        if key in KNOWN:
            raise ValueError('Established page is missing; do not create a replacement: ' + key)
        return None
    page = candidates[0]
    assert_page(page, row['existing_id'] or page['id'], expected_url)
    return page


def backup_hashes(out):
    return {str(path.relative_to(out)): digest(path.read_bytes())
            for path in sorted((out / 'backup').rglob('*')) if path.is_file()}


def plan(manifest, out=DEFAULT_OUT, api=None):
    manifest = validate_manifest(manifest)  # Reject empty payloads BEFORE any OAuth or HTTP.
    out = Path(out)
    if any((out / name).exists() for name in ('plan.json', 'backup', 'backup-receipt.json', 'apply-receipt.json')):
        raise ValueError('Output already contains a run; use apply to resume or a fresh --out directory')
    out.mkdir(parents=True, exist_ok=True)
    api = api or BloggerAPI()
    blog = api('')
    if blog.get('url', '').rstrip('/') != SITE:
        raise ValueError('OAuth blog does not match the approved public site')
    dump(out / 'backup/blog.json', blog)  # Preserve all native values, not a settings subset.
    dump(out / 'manifest-input.json', manifest)
    pages, seen, live = [], set(), []
    for status in ('LIVE', 'DRAFT', 'SOFT_TRASHED'):
        values = listing(api, status, out / 'backup')
        if status == 'LIVE':
            live = values
        for value in values:
            ident = str(value['id'])
            if ident in seen:
                raise ValueError('A page appeared in multiple statuses; inventory changed')
            seen.add(ident)
            current = api('/pages/' + ident, view='ADMIN')
            if fingerprint(current) != fingerprint(value) or preserved(current) != preserved(value):
                raise ValueError('Page changed during inventory; take a fresh backup')
            dump(out / ('backup/pages/' + ident + '.json'), current)
            (out / ('backup/pages/' + ident + '.html')).write_text(current['content'], encoding='utf-8')
            pages.append(current)
    dump(out / 'backup/all-pages.json', pages)
    entries = []
    for row in manifest['pages']:
        page = choose(row, pages)
        if page:
            prove_live(page, live)
        expected_url = row['existing_url'] or page_url(row['slug'])
        desired = {'title': row['title'], 'content': row['html'], 'url': expected_url}
        entries.append({'key': row['key'], 'row': row, 'id': str(page['id']) if page else None,
                        'url': expected_url, 'action': 'noop' if page and fingerprint(page) == fingerprint(desired)
                        else 'update' if page else 'create',
                        'before': page, 'prehash': fingerprint(page) if page else None,
                        'posthash': fingerprint(desired), 'before_content_sha256': digest(page['content']) if page else None,
                        'after_content_sha256': digest(row['html'])})
        (out / (row['key'] + '-desired.html')).write_text(row['html'], encoding='utf-8')
    result = {'schema': 1, 'created_at': now(), 'run': run_identity(), 'blog_id': str(blog['id']),
              'native_blog_before': {'name': blog.get('name'), 'description': blog.get('description')},
              'target_blog': manifest['target_blog'], 'native_header_changed': False,
              'native_header_requires_ui': True, 'page_count_backed_up': len(pages),
              'backup_sha256': backup_hashes(out), 'entries': entries}
    dump(out / 'plan.json', result)
    print('READ-ONLY PLAN:', len(pages), 'pages backed up;',
          ', '.join(entry['key'] + '=' + entry['action'] for entry in entries), flush=True)
    print('Native Blogger header/description unchanged; apply those separately in Blogger UI.', flush=True)
    return result


def check_backup(out, planned):
    if not planned.get('backup_sha256') or backup_hashes(out) != planned['backup_sha256']:
        raise ValueError('Complete original blog and all-pages backup required; backup changed or missing')


def backup_uploaded(out, artifact_id):
    out = Path(out)
    if not re.fullmatch(r'[0-9]+', str(artifact_id or '')):
        raise ValueError('Successful numeric upload-artifact ID required')
    planned = load(out / 'plan.json')
    if planned['run'] != run_identity():
        raise ValueError('Backup must belong to this exact workflow run and attempt')
    check_backup(out, planned)
    receipt = {'artifact_id': str(artifact_id), 'uploaded_at': now(), 'run': run_identity(),
               'plan_sha256': digest((out / 'plan.json').read_bytes())}
    dump(out / 'backup-receipt.json', receipt)
    return receipt


def apply(out=DEFAULT_OUT, api=None):
    out = Path(out)
    planned = load(out / 'plan.json')
    uploaded = load(out / 'backup-receipt.json')  # No network before complete uploaded-backup proof.
    if (not re.fullmatch(r'[0-9]+', str(uploaded.get('artifact_id', '')))
            or uploaded.get('plan_sha256') != digest((out / 'plan.json').read_bytes())
            or uploaded.get('run') != run_identity() or planned.get('run') != run_identity()):
        raise ValueError('Apply requires a plan-bound backup uploaded on this exact run/attempt')
    check_backup(out, planned)
    manifest = validate_manifest({'pages': [entry['row'] for entry in planned['entries']],
                                  'target_blog': planned['target_blog']})
    if len(planned['entries']) != 5 or [r['key'] for r in manifest['pages']] != [e['key'] for e in planned['entries']]:
        raise ValueError('Plan entries do not match the five-page allowlist')
    receipt_path = out / 'apply-receipt.json'
    if receipt_path.exists():
        receipt = load(receipt_path)
        if receipt.get('plan_sha256') != uploaded['plan_sha256']:
            raise ValueError('Apply receipt belongs to a different plan')
    else:
        receipt = {'started_at': now(), 'complete': False, 'plan_sha256': uploaded['plan_sha256'],
                   'run': run_identity(), 'backup_artifact_id': uploaded['artifact_id'], 'writes': [], 'pages': []}
    receipt['complete'] = False
    dump(receipt_path, receipt)
    api = api or BloggerAPI()
    blog = api('')
    if str(blog.get('id')) != planned['blog_id'] or blog.get('url', '').rstrip('/') != SITE:
        raise ValueError('Target blog identity changed')

    def save_write(entry, operation, response):
        receipt['writes'].append({'at': now(), 'key': entry['key'], 'operation': operation,
                                  'id': str(response.get('id', '')), 'url': response.get('url'),
                                  'hash': fingerprint(response), 'response': response})
        dump(receipt_path, receipt)  # FIRST action after every successful write.

    try:
        for entry in planned['entries']:
            row = entry['row']
            expected = {'title': row['title'], 'content': row['html'], 'url': entry['url']}
            if fingerprint(expected) != entry['posthash']:
                raise ValueError('Desired title/body/URL changed after the backed-up plan')
            # Full fresh inventory prevents duplicates after an uncertain POST or interrupted title edit.
            inventory = []
            for status in ('LIVE', 'DRAFT', 'SOFT_TRASHED'):
                inventory.extend(listing(api, status))
            page = choose(row, inventory)
            if entry['id'] and (not page or str(page['id']) != entry['id']):
                raise ValueError('Planned existing page disappeared or was replaced')
            pending = receipt.get('pending_create', {})
            if pending.get('key') == row['key']:
                if page is None:
                    raise ValueError('Previous insert has an uncertain outcome; no second POST is safe')
                receipt.setdefault('recovered_creates', []).append(
                    {'key': row['key'], 'id': str(page['id']), 'url': page['url'], 'at': now()})
                receipt.pop('pending_create', None)
                dump(receipt_path, receipt)
            if page is None:
                if row['key'] not in NEW or entry['action'] != 'create':
                    raise ValueError('Creation not authorized for this page')
                # Record intent before ONE insert. No retry handler around this call.
                receipt['pending_create'] = {'key': row['key'], 'url': entry['url'], 'at': now()}
                dump(receipt_path, receipt)
                page = api('/pages', 'POST', {'title': row['slug'], 'content': row['html']}, isDraft='false')
                save_write(entry, 'create', page)
                receipt.pop('pending_create', None)
                dump(receipt_path, receipt)
                assert_page(page, page.get('id'), entry['url'])
                if page.get('content') != row['html']:
                    raise ValueError('Created page body differs; inspect created ID, do not create another')
            ident = str(page['id'])
            current = api('/pages/' + ident, view='ADMIN')  # Fresh before EVERY PATCH.
            assert_page(current, ident, entry['url'])
            prove_live(current, listing(api, 'LIVE'))  # Missing status is never guessed.
            actual = fingerprint(current)
            if actual != entry['posthash']:
                if entry['id']:
                    allowed = {entry['prehash']}
                else:
                    # Resumes a POST success/PATCH interruption, but never overwrites foreign text.
                    allowed = {fingerprint({'title': row['slug'], 'content': row['html'], 'url': entry['url']}),
                               entry['prehash']}
                if actual not in allowed:
                    raise ValueError('Concurrent/manual title, body or URL edit: ' + row['key'])
                if entry['before']:
                    same_preserved(entry['before'], current)
                etag = current.get('etag')
                if not etag:
                    raise ValueError('Fresh ETag missing; refusing an unguarded PATCH')
                changed = api('/pages/' + ident, 'PATCH', {'title': row['title'], 'content': row['html']}, etag=etag)
                save_write(entry, 'patch', changed)
                same_preserved(current, changed)
                if fingerprint(changed) != entry['posthash']:
                    raise ValueError('PATCH returned unexpected title/body/URL')
            elif entry['before']:
                same_preserved(entry['before'], current)
            verified = api('/pages/' + ident, view='ADMIN')
            assert_page(verified, ident, entry['url'])
            if fingerprint(verified) != entry['posthash']:
                raise ValueError('Immediate page read-back mismatch')
            same_preserved(current, verified)
            dump(out / ('verified/' + row['key'] + '.json'), verified)
            result = {'key': row['key'], 'id': ident, 'url': verified['url'], 'title': verified['title'],
                      'prehash': entry['prehash'], 'posthash': fingerprint(verified),
                      'content_sha256': digest(verified['content']), 'verified_live': True}
            receipt['pages'] = [p for p in receipt['pages'] if p['key'] != row['key']] + [result]
            dump(receipt_path, receipt)
            print('VERIFIED', row['key'], ident, verified['url'], flush=True)
        # Final fresh API read of ALL FIVE plus a complete matching live listing.
        final_live = listing(api, 'LIVE')
        for result in receipt['pages']:
            page = api('/pages/' + result['id'], view='ADMIN')
            assert_page(page, result['id'], result['url'])
            if fingerprint(page) != result['posthash']:
                raise ValueError('Final all-five read-back mismatch')
            prove_live(page, final_live)
        if len(receipt['pages']) != 5:
            raise ValueError('All five pages must be read back')
        final_blog = api('')
        if str(final_blog.get('id')) != planned['blog_id']:
            raise ValueError('Final blog identity mismatch')
        receipt.update(complete=True, finished_at=now())
        receipt.pop('error', None)
        dump(receipt_path, receipt)
        result = {'blog_id': planned['blog_id'], 'target_blog': planned['target_blog'],
                  'native_blog_before': planned['native_blog_before'], 'native_blog_after':
                  {'name': final_blog.get('name'), 'description': final_blog.get('description')},
                  'native_header_changed': False, 'native_header_requires_ui': True,
                  'backup_artifact_id': uploaded['artifact_id'], 'pages': receipt['pages']}
        dump(out / 'manifest-actual.json', result)
        print('COMPLETE: all five live Pages verified; native header remains a separate UI step.', flush=True)
        return result
    except Exception as exc:
        receipt.update(complete=False, error={'at': now(), 'type': type(exc).__name__, 'message': str(exc)})
        dump(receipt_path, receipt)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', nargs='?', default='plan', choices=('plan', 'backup-uploaded', 'apply'))
    parser.add_argument('--manifest', default='content/core_pages.json')
    parser.add_argument('--out', default=DEFAULT_OUT)
    parser.add_argument('--artifact-id')
    args = parser.parse_args(argv)
    if args.command == 'plan':
        plan(load(args.manifest), args.out)
    elif args.command == 'backup-uploaded':
        backup_uploaded(args.out, args.artifact_id)
    else:
        apply(args.out)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as error:
        print('CORE PAGES ABORTED:', str(error), file=sys.stderr, flush=True)
        sys.exit(1)
