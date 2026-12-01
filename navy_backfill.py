#!/usr/bin/env python3
"""Owner-authorized, manual-only navy cover migration for existing LIVE posts.

Only PATCH content is used. Titles, permalinks, publication timestamps, labels,
post status, theme, static pages, old image files and TikTok are never written.
Backups/plans/journals belong outside Git; image assets must be public first.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
ASSET_DIR = ROOT / 'img' / 'navy-backfill-v1'
ASSET_BASE = 'https://nawaf737991-coder.github.io/fottballcia/img/navy-backfill-v1/'
VERSION = 'navy-v1'
PRESERVED = ('title', 'url', 'published', 'labels')
_LAST_API = 0.0


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def digest(value):
    if isinstance(value, str):
        value = value.encode('utf-8')
    return hashlib.sha256(value).hexdigest()


def api(path, method='GET', data=None, etag='', **params):
    """No secret leaves Actions. Pace Blogger to fewer than 60 requests/minute."""
    import sports_bot as sb
    global _LAST_API
    base = 'https://www.googleapis.com/blogger/v3/blogs/' + sb.env('BLOGGER_BLOG_ID')
    query = urllib.parse.urlencode(params)
    for attempt in range(5):
        delay = 1.1 - (time.monotonic() - _LAST_API)
        if delay > 0:
            time.sleep(delay)
        headers = {'Authorization': 'Bearer ' + sb.blogger_token()}
        if etag:
            headers['If-Match'] = etag
        _LAST_API = time.monotonic()
        try:
            return sb.http(base + path + ('?' + query if query else ''),
                           method=method, headers=headers, data=data)
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and attempt == 0:
                sb._token.clear()
                continue
            message = exc.read().decode('utf-8', 'replace') if exc.code == 403 else ''
            limited = exc.code == 429 or (exc.code == 403 and any(
                reason in message for reason in ('rateLimitExceeded', 'userRateLimitExceeded')))
            if (limited or exc.code in (500, 502, 503, 504)) and attempt < 4:
                wait = min(120, 20 * (2 ** attempt))
                print(f'Blogger retry HTTP {exc.code}: waiting {wait}s', flush=True)
                time.sleep(wait)
                continue
            raise
    raise RuntimeError('Blogger request exhausted retries')


def all_live():
    posts = {}
    page_token = ''
    seen_tokens = set()
    while True:
        params = dict(maxResults=200, status='live', fetchBodies='true', orderBy='published')
        if page_token:
            params['pageToken'] = page_token
        result = api('/posts', **params)
        for post in result.get('items', []):
            posts[str(post['id'])] = post
        page_token = result.get('nextPageToken') or ''
        if not page_token:
            return list(posts.values())
        if page_token in seen_tokens:
            raise RuntimeError('Blogger repeated a pagination token')
        seen_tokens.add(page_token)


def already_navy(content):
    from navy_cover_migrate import first_cover
    image = first_cover(content)
    source = image.get('src', '')
    return ('/navy-backfill-v1/' in source or
            bool(re.search(r'(?:^|[-_.])navy-v1(?:[-_.]|$)', source.rsplit('/', 1)[-1])))


def preserved(post):
    return {key: (post.get(key) or [] if key == 'labels' else post.get(key)) for key in PRESERVED}


def assert_preserved(before, after):
    if preserved(before) != preserved(after):
        changed = [key for key in PRESERVED if preserved(before)[key] != preserved(after)[key]]
        raise RuntimeError('Unexpected metadata changes: ' + ', '.join(changed))
    if after.get('status') and after['status'].upper() != 'LIVE':
        raise RuntimeError('Post is no longer LIVE; never republish it')


def cover_parameters(post):
    import seo_poster as sp
    title = post.get('title') or ''
    labels = post.get('labels') or []
    competition = sp.cover_competition(labels, title)
    # Keep exact, real tournament naming where known; a generic football label is
    # safer than inventing a competition when historical labels lack one.
    if len(competition) > 42:
        competition = sp.cover_competition([], title)
    if 'تقارير المباريات' in labels or title.startswith(('نتيجة وملخص', 'نتيجة وملخّص')):
        category = 'نتيجة مباراة'
    elif 'صفحات المباريات' in labels or 'مباريات الفرق' in labels:
        category = 'متابعة مباراة'
    else:
        category = sp.cover_category(title, labels)
    date = datetime.fromisoformat(post['published'].replace('Z', '+00:00'))
    published_day = date.astimezone(ZoneInfo('Asia/Riyadh')).strftime('%Y-%m-%d')
    return dict(title=title, competition=competition, category=category, date_text=published_day)


def plan_run(out, limit=0, priority=''):
    from navy_cover_migrate import migrate_cover, first_cover
    out = Path(out)
    if (out / 'plan.json').exists():
        raise RuntimeError('Refusing to overwrite an existing backup/plan; use a fresh output directory')
    posts = all_live()
    dump(out / 'before' / 'all-live-posts.json', posts)
    posts.sort(key=lambda p: (str(p['id']) != priority, p.get('published', '')), reverse=False)
    # Put the explicitly reported featured article first, then newest articles.
    posts = sorted(posts, key=lambda p: p.get('published', ''), reverse=True)
    if priority:
        posts.sort(key=lambda p: str(p['id']) != priority)
    items = []
    skipped = []
    for post in posts:
        post_id = str(post['id'])
        if not re.fullmatch(r'\d+', post_id):
            raise RuntimeError('Invalid Blogger post identifier')
        if already_navy(post.get('content') or ''):
            skipped.append(post_id)
            continue
        if limit and len(items) >= limit:
            continue
        new_url = ASSET_BASE + post_id + '.jpg'
        new_content, migration = migrate_cover(post.get('content') or '', new_url, post.get('title') or '')
        if new_content == (post.get('content') or ''):
            raise RuntimeError('Candidate did not change: ' + post_id)
        dump(out / 'before' / (post_id + '.json'), post)
        after_file = out / 'planned-content' / (post_id + '.html')
        after_file.parent.mkdir(parents=True, exist_ok=True)
        after_file.write_text(new_content, encoding='utf-8')
        items.append(dict(id=post_id, url=post.get('url'), new_url=new_url,
                          old_cover=first_cover(post.get('content') or ''),
                          before_sha256=digest(post.get('content') or ''),
                          after_sha256=digest(new_content), etag=post.get('etag') or '',
                          metadata=preserved(post), render=cover_parameters(post), migration=migration))
    result = dict(version=VERSION, created_at=datetime.now(timezone.utc).isoformat(),
                  live_count=len(posts), already_navy=skipped, candidate_count=len(items),
                  limit=limit, items=items)
    dump(out / 'plan.json', result)
    print(json.dumps({key: result[key] for key in ('live_count', 'candidate_count', 'limit')}, ensure_ascii=False), flush=True)
    print('PLAN ONLY: complete post backups saved, no Blogger writes or image rendering.', flush=True)


def render_run(out, workers=3):
    import article_cover
    from PIL import Image
    out = Path(out)
    plan = load(out / 'plan.json')
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    def render_one(item):
        path = ASSET_DIR / (item['id'] + '.jpg')
        article_cover.render_cover(path, **item['render'])
        with Image.open(path) as image:
            info = json.loads(image.info.get('comment', b'{}'))
            if image.size != (1200, 675) or info.get('template') != VERSION:
                raise RuntimeError('Unexpected cover output: ' + item['id'])
        return item['id'], digest(path.read_bytes()), path.stat().st_size
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 4))) as pool:
        futures = {pool.submit(render_one, item): item for item in plan['items']}
        for future in as_completed(futures):
            post_id, sha, size = future.result()
            item = futures[future]
            item['asset_sha256'] = sha
            item['asset_bytes'] = size
            done += 1
            if done % 10 == 0 or done == len(futures):
                print(f'Rendered {done}/{len(futures)} approved navy covers', flush=True)
    dump(out / 'plan.json', plan)
    print('All cover files rendered; Blogger is still unchanged.', flush=True)


def wait_assets(out, timeout=900):
    out = Path(out)
    plan = load(out / 'plan.json')
    pending = {item['id']: item for item in plan['items']}
    deadline = time.monotonic() + timeout
    def check(item):
        if not item.get('asset_sha256'):
            raise RuntimeError('No rendered hash: ' + item['id'])
        url = item['new_url'] + '?verify=' + str(int(time.time()))
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'FootballciaCoverCheck/1.0', 'Cache-Control': 'no-cache'})
            with urllib.request.urlopen(req, timeout=30) as response:
                body = response.read()
                return item['id'], response.status == 200 and digest(body) == item['asset_sha256']
        except (urllib.error.URLError, TimeoutError):
            return item['id'], False
    while pending and time.monotonic() < deadline:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for post_id, ready in pool.map(check, list(pending.values())):
                if ready:
                    pending.pop(post_id, None)
        print(f'Public cover files ready {len(plan["items"])-len(pending)}/{len(plan["items"])}', flush=True)
        if pending:
            time.sleep(15)
    if pending:
        raise RuntimeError(f'{len(pending)} image assets are not publicly ready; NO Blogger writes permitted')
    dump(out / 'assets-ready.json', {'checked_at': datetime.now(timezone.utc).isoformat(),
                                    'count': len(plan['items']), 'all_sha256_match': True,
                                    'plan_sha256': digest((out / 'plan.json').read_bytes())})


def journal_rows(out):
    path = Path(out) / 'journal.jsonl'
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def journal(out, record):
    with (Path(out) / 'journal.jsonl').open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + '\n')
        handle.flush()
        os.fsync(handle.fileno())


def apply_run(out, maximum=0):
    from navy_cover_migrate import first_cover
    out = Path(out)
    plan = load(out / 'plan.json')
    readiness = load(out / 'assets-ready.json')
    if readiness.get('plan_sha256') != digest((out / 'plan.json').read_bytes()):
        raise RuntimeError('The plan changed after asset verification')
    complete = {r['id'] for r in journal_rows(out) if r.get('status') == 'applied'}
    changed = 0
    for item in plan['items']:
        if item['id'] in complete:
            continue
        if maximum and changed >= maximum:
            break
        original = load(out / 'before' / (item['id'] + '.json'))
        content = (out / 'planned-content' / (item['id'] + '.html')).read_text(encoding='utf-8')
        if digest(content) != item['after_sha256']:
            raise RuntimeError('Planned HTML changed after backup')
        etag = item.get('etag') or ''
        current = None
        if not etag:
            current = api('/posts/' + item['id'])
            assert_preserved(original, current)
            if digest(current.get('content') or '') != item['before_sha256']:
                raise RuntimeError('Concurrent content edit; refusing to overwrite ' + item['id'])
            etag = current.get('etag') or ''
        try:
            updated = api('/posts/' + item['id'], 'PATCH', {'content': content}, etag=etag)
        except urllib.error.HTTPError as exc:
            if exc.code != 412:
                journal(out, dict(id=item['id'], status='failed', http_status=exc.code))
                raise
            current = api('/posts/' + item['id'])
            assert_preserved(original, current)
            if digest(current.get('content') or '') != item['before_sha256']:
                raise RuntimeError('Concurrent content edit; refusing to overwrite ' + item['id'])
            updated = api('/posts/' + item['id'], 'PATCH', {'content': content}, etag=current.get('etag') or '')
        # Save returned data even if an unexpected server response needs inspection.
        dump(out / 'after' / (item['id'] + '.json'), updated)
        assert_preserved(original, updated)
        if updated.get('content') != content:
            raise RuntimeError('Blogger returned unexpected article HTML: ' + item['id'])
        image = first_cover(updated.get('content') or '')
        if image.get('src') != item['new_url']:
            raise RuntimeError('Blogger did not retain the new cover: ' + item['id'])
        record = dict(id=item['id'], status='applied', url=item['url'], new_url=item['new_url'],
                      before_sha256=item['before_sha256'], after_sha256=digest(content),
                      published_unchanged=True, metadata_unchanged=True,
                      applied_at=datetime.now(timezone.utc).isoformat())
        journal(out, record)
        complete.add(item['id'])
        changed += 1
        print(f'Cover updated {len(complete)}/{len(plan["items"])}: {item["url"]}', flush=True)
    dump(out / 'apply-summary.json', dict(planned=len(plan['items']), applied=len(complete),
                                        remaining=len(plan['items'])-len(complete),
                                        changed_this_invocation=changed))


def verify_run(out, public=False):
    from navy_cover_migrate import first_cover
    out = Path(out)
    plan = load(out / 'plan.json')
    complete = {row['id'] for row in journal_rows(out) if row.get('status') == 'applied'}
    current = {str(post['id']): post for post in all_live()}
    checked = []
    for item in plan['items']:
        if item['id'] not in complete:
            continue
        original = load(out / 'before' / (item['id'] + '.json'))
        live = current.get(item['id'])
        if not live:
            raise RuntimeError('Updated post is not LIVE: ' + item['id'])
        assert_preserved(original, live)
        if digest(live.get('content') or '') != item['after_sha256']:
            raise RuntimeError('Updated HTML no longer matches the cover-only plan: ' + item['id'])
        if first_cover(live.get('content') or '').get('src') != item['new_url']:
            raise RuntimeError('New cover missing: ' + item['id'])
        checked.append(item)
    public_results = []
    if public and checked:
        from bs4 import BeautifulSoup
        sample = checked[:3]
        if len(checked) > 3:
            sample += checked[-2:]
            sample += [checked[len(checked)//2]]
        seen = set()
        for item in sample:
            if item['id'] in seen:
                continue
            seen.add(item['id'])
            query = ('&' if '?' in item['url'] else '?') + 'navy_check=' + str(int(time.time()))
            for attempt in range(6):
                req = urllib.request.Request(item['url'] + query, headers={'User-Agent':'Mozilla/5.0', 'Cache-Control':'no-cache'})
                with urllib.request.urlopen(req, timeout=40) as response:
                    soup = BeautifulSoup(response.read().decode('utf-8'), 'html.parser')
                body = soup.select_one('.post-body')
                image = first_cover(str(body) if body else '')
                canonical = [link.get('href') for link in soup.select('link[rel="canonical"]')]
                if image.get('src') == item['new_url'] and canonical == [item['url']]:
                    break
                if attempt == 5:
                    raise RuntimeError('Public cover/canonical not yet verified: ' + item['url'])
                time.sleep(10)
            public_results.append(dict(id=item['id'], url=item['url'], cover=image['src'], canonical=canonical, status=200))
    result = dict(checked_at=datetime.now(timezone.utc).isoformat(),
                  live_posts=len(current), planned=len(plan['items']), applied=len(complete),
                  verified=len(checked), remaining=len(plan['items'])-len(complete),
                  metadata_unchanged=True, content_matches_cover_only_plan=True,
                  public_examples=public_results)
    dump(out / 'verification.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('plan', 'render', 'wait-assets', 'apply', 'verify'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--out', type=Path, required=True)
        if name == 'plan':
            cmd.add_argument('--limit', type=int, default=0)
            cmd.add_argument('--priority', default='')
        elif name == 'render':
            cmd.add_argument('--workers', type=int, default=3)
        elif name == 'wait-assets':
            cmd.add_argument('--timeout', type=int, default=900)
        elif name == 'apply':
            cmd.add_argument('--max', type=int, default=0)
        elif name == 'verify':
            cmd.add_argument('--public', action='store_true')
    args = parser.parse_args()
    if args.command == 'plan':
        if args.limit < 0:
            parser.error('limit must be nonnegative')
        plan_run(args.out, args.limit, args.priority)
    elif args.command == 'render':
        render_run(args.out, args.workers)
    elif args.command == 'wait-assets':
        wait_assets(args.out, args.timeout)
    elif args.command == 'apply':
        apply_run(args.out, args.max)
    else:
        verify_run(args.out, args.public)


if __name__ == '__main__':
    main()
