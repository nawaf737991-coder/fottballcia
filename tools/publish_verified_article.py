#!/usr/bin/env python3
"""Publish exactly one owner-requested, preverified article; never run news loops."""
import argparse
from datetime import datetime
import hashlib
import html
import json
from pathlib import Path
import re
import sys
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sports_bot as sb
import quality as Q
from content_seo import prepare_content


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def listing(status):
    items, token, seen = [], None, set()
    while True:
        query = dict(status=status, view='ADMIN', fetchBodies='true', maxResults=100)
        if token:
            query['pageToken'] = token
        data = sb.blogger('/posts', **query)
        items.extend(data.get('items', []))
        token = data.get('nextPageToken')
        if not token:
            return items
        if token in seen:
            raise RuntimeError('Repeated pagination token; refusing to publish')
        seen.add(token)


def check_duplicates(posts, article, marker):
    own = []
    source = Q.norm_link(article['source'])
    since = article.get('duplicate_since', '2026-11-28')
    patterns = article.get('duplicate_patterns', [r'سمرفيل|سامرفيل|سومرفيل|summerville', r'العضلة الخلفية|عضلة الفخذ الخلفية|hamstring'])
    if not isinstance(patterns, list) or not patterns or not all(isinstance(p, str) and p for p in patterns):
        raise ValueError('Reviewed duplicate patterns must be a nonempty list')
    patterns = [re.compile(p, re.I) for p in patterns]
    for post in posts:
        body, title = post.get('content', ''), post.get('title', '')
        if marker in body:
            own.append(post)
            continue
        same_source = source in Q.norm_link(body)
        same_title = re.sub(r'\s+', ' ', title).strip() == article['title']
        recent = (post.get('published') or post.get('updated') or '') >= since
        semantic_match = all(pattern.search(title + ' ' + body) for pattern in patterns)
        if same_source or same_title or (recent and semantic_match):
            raise RuntimeError('Related article already exists; no old article will be modified: ' + str(post.get('id')) + ' ' + title)
    if len(own) > 1:
        raise RuntimeError('Multiple source markers already exist')
    return own[0] if own else None


def prepare(article):
    for key in ['title', 'description', 'source', 'image', 'image_sha256', 'body', 'slug', 'labels']:
        if not article.get(key):
            raise ValueError('Missing verified article field: ' + key)
    if Q.is_women(article['title'] + ' ' + article['body']):
        raise ValueError('Article outside the owner-approved content scope')
    if len(article['description']) > 155 or len(article['slug']) > 60:
        raise ValueError('Description or initial permalink title is too long')
    marker = '<!-- verified-manual-news:' + hashlib.md5(Q.norm_link(article['source']).encode()).hexdigest() + ' -->'
    now = datetime.now(sb.TZ).isoformat(timespec='seconds')
    schema = {'@context': 'https://schema.org', '@type': 'NewsArticle',
              'headline': article['title'], 'description': article['description'],
              'datePublished': now, 'dateModified': now, 'inLanguage': 'ar',
              'image': [article['image']], 'author': {'@type': 'Organization', 'name': 'Footballcia'},
              'publisher': {'@type': 'Organization', 'name': 'Footballcia', 'url': 'https://www.fottballcia.com/'}}
    esc = html.escape
    cover = ('<div class="post-cover" data-cover="photo-v1" data-photo-policy="photo-v1" data-image-kind="photo" data-ph="1">'
             '<img src="' + esc(article['image']) + '" alt="' + esc(article.get('image_alt', article['title'])) + '" width="1200" height="675" style="width:100%;height:auto;border-radius:12px"/>'
             '<div style="font-size:12px;color:#64748b;margin-top:6px">' + article.get('credit', '') + '</div></div>')
    source_label = article.get('source_label', 'بيان نادي الهلال الرسمي المؤرخ 30 نوفمبر 2026')
    source = '<p><small>المصدر: <a href="' + esc(article['source']) + '" target="_blank" rel="noopener">' + esc(source_label) + '</a>.</small></p>'
    body = marker + '\n' + cover + '\n' + article['body'] + '\n' + source + '\n<script type="application/ld+json">' + json.dumps(schema, ensure_ascii=False).replace('</', '<\\/') + '</script>'
    title, body, description = prepare_content(article['title'], body, article['description'])
    return title, body, description, marker


def run(article_path, apply=False, output=Path('artifacts/manual-news')):
    output.mkdir(parents=True, exist_ok=True)
    article = json.loads(Path(article_path).read_text())
    title, body, description, marker = prepare(article)
    state_path = ROOT / 'data/seo_state.json'
    state = json.loads(state_path.read_text())  # Fail closed, never replace malformed state.
    key = hashlib.md5(Q.norm_link(article['source']).encode()).hexdigest()
    receipt_path = output / 'receipt.json'
    receipt = {'mode': 'apply' if apply else 'dry', 'title': title, 'description': description,
               'native_search_description_updated': False, 'source': article['source'], 'inserted': False}
    def save():
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    save()
    (output / 'prepared-article.html').write_text(body)
    with urlopen(Request(article['image'], headers={'User-Agent': 'FootballciaEditorial/1.0'}), timeout=30) as response:
        image = response.read()
    if hashlib.sha256(image).hexdigest() != article['image_sha256']:
        raise RuntimeError('Public image does not match the verified local asset')
    receipt['image_verified'] = True
    all_posts, statuses = [], {}
    for status in ['live', 'draft', 'scheduled']:
        values = listing(status)
        all_posts.extend(values)
        for post in values:
            statuses[str(post['id'])] = status
    receipt['checked_posts'] = len({str(p['id']) for p in all_posts})
    existing = check_duplicates(all_posts, article, marker)
    receipt['existing_id'] = str(existing['id']) if existing else None
    if existing and statuses[str(existing['id'])] != 'live':
        raise RuntimeError('Existing marked article is not live; no draft will be changed')
    if not existing and key in state.get('news', []):
        raise RuntimeError('Source already consumed in news state; refusing duplicate insertion')
    save()
    if not apply:
        print(json.dumps(receipt, ensure_ascii=False))
        return receipt
    if existing:
        created = existing
    else:
        # One POST only. On ambiguous network failure, never blindly retry.
        created = sb.publish(article['slug'], body, article['labels'], draft=False)
        receipt.update(inserted=True, post_id=str(created['id']), url=created.get('url'))
        save()  # Persist ID before the only permitted title edit (this NEW post).
        sb.blogger('/posts/' + str(created['id']), 'PATCH', {'title': title})
    post_id = str(created['id'])
    current = sb.blogger('/posts/' + post_id, view='ADMIN')
    if current.get('title') != title or marker not in current.get('content', ''):
        raise RuntimeError('Post verification mismatch; no second article will be created')
    if current.get('content') != body and not existing:
        raise RuntimeError('Blogger changed the prepared body; inspect the existing created ID')
    if set(current.get('labels', [])) != set(article['labels']):
        raise RuntimeError('Label verification mismatch')
    live = {str(p['id']) for p in listing('live')}
    if post_id not in live or current.get('status', 'LIVE').upper() != 'LIVE':
        raise RuntimeError('Live publication not proved')
    receipt.update(post_id=post_id, url=current['url'], verified_live=True)
    save()
    registry = state.setdefault('manual_news_posts', {})
    if key not in registry:
        state.setdefault('news', []).append(key)
        state['news'] = list(dict.fromkeys(state['news']))[-1500:]
        state.setdefault('titles', []).append(title)
        state['titles'] = state['titles'][-300:]
        state.setdefault('ar_titles', []).append([title, time.time()])
        Q.day_counts(state)['pub'] += 1
        registry[key] = {'id': post_id, 'url': current['url'], 'title': title}
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1) + '\n')
    print(json.dumps(receipt, ensure_ascii=False))
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('article')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    run(args.article, apply=args.apply)
