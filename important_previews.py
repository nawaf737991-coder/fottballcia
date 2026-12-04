#!/usr/bin/env python3
"""Draft-only important-match candidates; existing articles remain untouched.

prepare targets T-12h, with bounded catch-up strictly before actual kickoff.
apply inserts new DRAFTs only, retaining authenticated verification receipts.
Legacy published previews retain their separately owned match-tracking updates.
"""
import argparse
from datetime import datetime, timedelta
import hashlib
import html
import json
from pathlib import Path
import re
import time
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import important_match_policy as policy
import important_preview_content as content
import important_preview_registry as registry
import seo_poster as sp
import sports_bot as sb
import editorial_policy as editorial
from content_seo import prepare_content

ROOT = Path(__file__).resolve().parent
RUH = ZoneInfo('Asia/Riyadh')
ARTIFACTS = ROOT / 'artifacts/important-previews'
SITE = 'https://www.fottballcia.com'
TARGET_LEAD = timedelta(hours=12)
LIVE = {'1H', '2H', 'HT', 'ET', 'BT', 'P', 'LIVE', 'INT'}
ARTICLE_KIND = 'important_match_preview'


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def save(state):
    write_json(registry.STATE, state)


def _new_draft_budget():
    """Advisory only; the shared insert boundary owns the exemption and guard."""
    budget = sb.editorial_budget(article_kind=ARTICLE_KIND)
    remaining = budget['remaining']
    if budget.get('quota_exempt') is True:
        if type(remaining) is not float or remaining != float('inf') or budget.get('limit', False) is not None:
            raise editorial.PolicyError('Invalid exempt editorial budget; no expensive work allowed')
        return remaining
    # Finite reports remain fail-closed, without encoding an obsolete limit of 3.
    limit = budget.get('limit', remaining)
    if type(remaining) is not int or type(limit) is not int or not 0 <= remaining <= limit:
        raise editorial.PolicyError('Invalid editorial budget; no expensive work allowed')
    return remaining


def _generator_version():
    """Content-owner source fingerprint; no imports, model or provider work."""
    root = Path(content.__file__).resolve().parent
    digest = hashlib.sha256()
    for name in ('important_preview_content.py', 'important_preview_analysis.py'):
        path = root / name
        digest.update(name.encode('utf-8'))
        digest.update(path.read_bytes() if path.is_file() else b'<absent>')
    return 'sha256:' + digest.hexdigest()


def _retry_content_hold(state, f, version):
    """Only a changed generator may retry a content hold with matching identity.

    Receipt/pending dedup and all fresh timing, evidence, review and image gates
    remain in prepare(). A saved attempt also prevents crash-loop regeneration.
    """
    fid = str(f['fixture']['id'])
    held = state.get('held', {}).get(fid)
    if not isinstance(held, dict) or held.get('status') not in {'held', 'held_content_review'}:
        return False
    if any(held.get(key) != value for key, value in registry.identity(f).items()):
        return False
    reasons = held.get('reasons', [])
    if not isinstance(reasons, list) or any(not isinstance(reason, str) for reason in reasons):
        return False
    content_hold = held.get('status') == 'held_content_review' or any(
        token in reason.lower() for reason in reasons for token in (
            'held_content_review', 'insufficient-original-analysis', 'insufficient-content',
            'insufficient_content', 'short-original-analysis',
            'fewer than 600', 'at least 600 original prose words'))
    attempt = state.get('generation_attempts', {}).get(fid, {})
    return bool(content_hold and held.get('generator_version') != version
                and attempt.get('generator_version') != version)


def _record_generation_attempt(state, f, facts, version, now):
    """Persist the attempt BEFORE generation; store only a hash of its facts."""
    attempt = {**registry.identity(f), 'generator_version': version,
               'facts_sha256': hashlib.sha256(json.dumps(
                   facts, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest(),
               'attempted_at': now.isoformat()}
    state.setdefault('generation_attempts', {})[str(f['fixture']['id'])] = attempt
    save(state)
    return attempt


def hold_candidate(state, f, candidate, reasons, now, *, source):
    """Keep inspectable editorial work locally, never a pending insert or live URL."""
    fid = str(f['fixture']['id'])
    attempt = state.get('generation_attempts', {}).get(fid)
    held = {**registry.identity(f), 'fixture': fixture_copy(f), 'status': 'held',
            'candidate': fixture_copy(candidate), 'reasons': list(reasons),
            'held_at': now.isoformat(), 'source': source,
            'generator_version': attempt['generator_version'] if attempt else _generator_version()}
    if attempt:
        held['generation_attempt'] = fixture_copy(attempt)
    state.setdefault('held', {})[fid] = held
    state['pending'].pop(fid, None)
    write_json(ARTIFACTS / ('held-' + fid + '.json'), held)
    body = candidate.get('body', '')
    if isinstance(body, str):
        (ARTIFACTS / ('held-' + fid + '.html')).write_text(body, encoding='utf-8')
    save(state)
    return {'fid': fid, 'action': 'held', 'reasons': held['reasons']}


def validate_candidate(item):
    return editorial.validate_article(
        {'title': item['title'], 'content': item['body'], 'labels': item['labels']},
        description=item.get('description'))


def due(f, now):
    """T-12 is the target, not a 45-minute expiry; never start after kickoff."""
    return _timing_reason(f, now) == 'due'


def _timing_reason(f, now):
    start = policy.kickoff(f)
    if not start or getattr(now, 'utcoffset', lambda: None)() is None:
        return 'invalid-aware-time'
    if now >= start:
        return 'deadline-passed'
    if (f.get('fixture', {}).get('status') or {}).get('short') not in {'NS', 'TBD'}:
        return 'status-not-prematch'
    return 'not-yet-due' if now < start - TARGET_LEAD else 'due'


def _elapsed_now(now, started):
    """Advance the supplied aware clock during slow API/generation/image work.

    Monotonic elapsed time also keeps explicit historical/offline clocks usable;
    a run-start timestamp must not authorize an insert after actual kickoff.
    """
    return now + timedelta(seconds=max(0, time.monotonic() - started))


def _fresh_candidate(f, now, started):
    values = sb.football('fixtures', id=int(f['fixture']['id']))
    if (len(values) != 1 or registry.identity(values[0]) != registry.identity(f)
            or not policy.important_reasons(values[0])
            or not due(values[0], _elapsed_now(now, started))):
        return None
    return values[0]


def section(body, name, value):
    pattern = (r'<!--\s*important-preview:section=' + re.escape(name) + r'\s*-->.*?'
               r'<!--\s*important-preview:end=' + re.escape(name) + r'\s*-->')
    replacement = '<!-- important-preview:section=' + name + ' -->\n' + value + '\n<!-- important-preview:end=' + name + ' -->'
    if len(re.findall(pattern, body, flags=re.S)) != 1:
        raise ValueError('Owned preview section missing or duplicated: ' + name)
    result, count = re.subn(pattern, lambda _: replacement, body, count=1, flags=re.S)
    if count != 1:
        raise ValueError('Owned preview section missing or duplicated: ' + name)
    return result


def fixture_copy(f):
    return json.loads(json.dumps(f))


def _slug(f):
    def team(name):
        words = re.findall(r'[a-z]+', name.lower())
        return ' '.join(words[:2]) or 'team'
    return team(f['teams']['home']['name']) + ' vs ' + team(f['teams']['away']['name']) + ' preview ' + str(f['fixture']['id'])


def sports_event(f, prepared, image):
    venue = f['fixture'].get('venue') or {}
    start = policy.kickoff(f)
    if not start or not venue.get('name'):
        return ''
    value = {'@context': 'https://schema.org', '@type': 'SportsEvent',
             'name': prepared['home_ar'] + ' ضد ' + prepared['away_ar'] + ' - ' + prepared['league_ar'],
             'description': 'تفاصيل المباراة والأهداف والأحداث عند انطلاقها',
             'image': image, 'sport': 'Soccer',
             'startDate': start.isoformat(timespec='seconds'),
             'endDate': (start + timedelta(hours=2)).isoformat(timespec='seconds'),
             'eventStatus': 'https://schema.org/EventScheduled',
             'eventAttendanceMode': 'https://schema.org/OfflineEventAttendanceMode',
             'location': {'@type': 'Place', 'name': venue['name']},
             'homeTeam': {'@type': 'SportsTeam', 'name': prepared['home_ar']},
             'awayTeam': {'@type': 'SportsTeam', 'name': prepared['away_ar']},
             'performer': [{'@type': 'SportsTeam', 'name': prepared['home_ar']},
                           {'@type': 'SportsTeam', 'name': prepared['away_ar']}],
             'organizer': {'@type': 'SportsOrganization', 'name': prepared['league_ar']}}
    if venue.get('city'):
        value['location']['address'] = {'@type': 'PostalAddress', 'addressLocality': venue['city']}
    return '<script type="application/ld+json">' + json.dumps(value, ensure_ascii=False).replace('</', '<\\/') + '</script>'


def image_evidence(url):
    from urllib.parse import urlsplit, unquote
    parsed = urlsplit(url)
    prefix = '/fottballcia/'
    if parsed.hostname == 'nawaf737991-coder.github.io' and parsed.path.startswith(prefix):
        local = (ROOT / unquote(parsed.path[len(prefix):])).resolve()
        if ROOT in local.parents and local.is_file():
            return hashlib.sha256(local.read_bytes()).hexdigest()
    with urlopen(Request(url, headers={'User-Agent': 'FootballciaEditorial/1.0'}), timeout=25) as response:
        if response.status != 200 or not response.headers.get('Content-Type', '').startswith('image/'):
            raise RuntimeError('Preview image unavailable')
        return hashlib.sha256(response.read()).hexdigest()


def verify_public_image(item):
    for attempt in range(24):
        try:
            with urlopen(Request(item['image'], headers={'Cache-Control': 'no-cache', 'User-Agent': 'FootballciaEditorial/1.0'}), timeout=20) as response:
                if response.status == 200 and hashlib.sha256(response.read()).hexdigest() == item['image_sha256']:
                    return
        except Exception:
            pass
        if attempt % 4 == 0:
            print('Waiting for prepared preview image:', item['fid'], flush=True)
        time.sleep(5)
    raise RuntimeError('Public image not yet synchronized; no post inserted')


def legacy_preview(f):
    fid = str(f['fixture']['id'])
    for filename, collection in [('match_pages_state.json', 'pages'), ('previews_state.json', 'posts')]:
        path = ROOT / 'data' / filename
        if not path.exists():
            continue
        state = json.loads(path.read_text())
        rows = state.get(collection, {})
        if isinstance(rows, dict):
            row = rows.get(fid)
            rows = [row] if row else []
        for row in rows:
            if row and str(row.get('fid', fid)) == fid and row.get('post_id'):
                return row
    return None


def find_existing(f):
    """Live, draft and scheduled duplicate check; unavailable lookup fails closed."""
    fid, start = str(f['fixture']['id']), policy.kickoff(f)
    found = []
    for status in ('live', 'draft', 'scheduled'):
        params = {'status': status, 'view': 'ADMIN', 'fetchBodies': 'true', 'maxResults': 100}
        if status == 'live':
            params.update(startDate=(start - timedelta(days=2)).isoformat(), endDate=(start + timedelta(days=2)).isoformat())
        tokens = set()
        while True:
            result = sb.blogger('/posts', **params)
            for post in result.get('items', []):
                body = post.get('content') or ''
                own = registry.marker(fid) in body
                widget = bool(re.search(r'<div\b[^>]*\bdata-id=[\"\']' + re.escape(fid) + r'[\"\']', body))
                if own or widget:
                    found.append({'post': post, 'status': status, 'own': own})
            token = result.get('nextPageToken')
            if not token:
                break
            if token in tokens:
                raise RuntimeError('Repeated Blogger pagination token')
            tokens.add(token)
            params['pageToken'] = token
    unique = {str(row['post']['id']): row for row in found}
    if len(unique) > 1:
        raise RuntimeError('Multiple preview identities exist; no publication or old edit')
    return next(iter(unique.values()), None)


def prepare(state, now, *, dry=False):
    started = time.monotonic()
    if now.utcoffset() is None:
        raise ValueError('Naive preview clock')
    now = now.astimezone(RUH)
    summary = {'mode': 'dry' if dry else 'prepare', 'plans': {}, 'prepared': [], 'held': [], 'skipped': [],
               'audit': [], 'target_lead_hours': 12, 'catchup_deadline': 'strictly-before-kickoff',
               'total_article_limit': None, 'limit': None, 'article_kind': ARTICLE_KIND, 'quota_exempt': True}
    if dry:
        state = fixture_copy(state)
    generator_version = _generator_version()
    for day in (now.date(), (now + timedelta(days=1)).date()):
        key = day.isoformat()
        fixtures = sb.football('fixtures', date=key, timezone='Asia/Riyadh')
        selected = policy.select_day(fixtures, day)
        # A previous top-3 plan cannot freeze out newly eligible fixtures. The
        # per-fixture posts/pending/held receipts below still enforce once-only.
        state['plans'][key] = {'fixtures': selected, 'selected_at': now.isoformat()}
        summary['plans'][key] = [{'fid': f['fixture']['id'], 'home': f['teams']['home']['name'], 'away': f['teams']['away']['name'],
                                'kickoff': policy.kickoff(f).isoformat(), 'reasons': policy.important_reasons(f),
                                'publish_at': (policy.kickoff(f) - TARGET_LEAD).isoformat()} for f in selected]
        for f in selected:
            fid = str(f['fixture']['id'])
            timing = _timing_reason(f, _elapsed_now(now, started))
            audit = {'fid': fid, 'reason': timing, 'kickoff': policy.kickoff(f).isoformat(),
                     'target_at': (policy.kickoff(f) - TARGET_LEAD).isoformat(),
                     'status': (f['fixture'].get('status') or {}).get('short')}
            summary['audit'].append(audit)
            if fid in state['posts'] or fid in state['pending']:
                audit.update(reason='covered', coverage='receipt' if fid in state['posts'] else 'pending',
                             timing_reason=timing)
                continue
            if timing != 'due':
                continue
            if fid in state.get('held', {}) and not _retry_content_hold(state, f, generator_version):
                audit.update(reason='held', hold_reasons=state['held'][fid].get('reasons', []),
                             retry='only-after-generator-change-and-matching-identity')
                continue
            if legacy_preview(f):
                audit.update(reason='covered', coverage='existing-preview-preserved')
                summary['skipped'].append({'fid': fid, 'reason': 'existing-preview-preserved'})
                continue
            if dry:
                summary['prepared'].append({'fid': fid, 'action': 'would-prepare'})
                continue
            if _new_draft_budget() <= len(state['pending']):
                summary['skipped'].append({'fid': fid, 'reason': 'shared-daily-budget-unavailable-or-pending'})
                continue
            fresh = _fresh_candidate(f, now, started)
            if fresh is None:
                audit.update(reason='fresh-check-rejected')
                summary['skipped'].append({'fid': fid, 'reason': 'fixture-changed-or-window-closed'})
                continue
            f = fresh
            if find_existing(f):
                audit.update(reason='covered', coverage='existing-Blogger-preview-preserved')
                summary['skipped'].append({'fid': fid, 'reason': 'existing-Blogger-preview-preserved'})
                continue
            facts = content.collect(f)
            attempt = _record_generation_attempt(state, f, facts, generator_version, now)
            try:
                prepared = content.render_preview(facts, policy.important_reasons(f), now)
            except content.PreviewPolicyBlocked as blocked:
                audit.update(reason='held', hold_reasons=list(blocked.reasons))
                summary['held'].append(hold_candidate(state, f, blocked.candidate, blocked.reasons, now, source='render'))
                continue
            labels = ['ما قبل المباريات', prepared['league_ar'], prepared['home_ar'], prepared['away_ar']]
            try:
                validate_candidate({**prepared, 'labels': labels})
            except editorial.PolicyError as blocked:
                audit.update(reason='held', hold_reasons=[str(blocked)])
                summary['held'].append(hold_candidate(state, f, prepared, [str(blocked)], now, source='prepare-validation'))
                continue
            if _new_draft_budget() <= len(state['pending']):
                summary['skipped'].append({'fid': fid, 'reason': 'shared-daily-budget-unavailable-or-pending'})
                continue
            slug = _slug(f)
            image, credit = sp.match_image({}, slug, 'important' + fid, prepared['title'], prepared['league_ar'], f,
                                            prepared['home_ar'], prepared['away_ar'], category='متابعة مباراة')
            if not image:
                raise RuntimeError('No suitable preview image')
            body = prepared['body']
            # Only this new post is owned by this worker; markers bound future updates.
            if '<!-- important-preview:section=reportlink -->' not in body:
                body += '\n<!-- important-preview:section=reportlink --><p>سيُضاف رابط التقرير بعد النهاية الرسمية.</p><!-- important-preview:end=reportlink -->'
            body += (f'\n<div id="mc-root" data-id="{fid}"></div>'
                     '<script src="https://nawaf737991-coder.github.io/fottballcia/match.js?v=8"></script>'
                     + sports_event(f, prepared, image))
            full = registry.marker(fid) + '\n' + sp.wrap_article(prepared['title'], prepared['description'], image, body, 'ما قبل المباريات', credit)
            title, full, description = prepare_content(prepared['title'], full, prepared['description'])
            item = {**registry.identity(f), 'fixture': fixture_copy(f), 'title': title, 'body': full,
                    'description': description, 'slug': slug, 'image': image, 'image_sha256': image_evidence(image),
                    'home_ar': prepared['home_ar'], 'away_ar': prepared['away_ar'], 'league_ar': prepared['league_ar'],
                    'labels': labels,
                    'prepared_at': now.isoformat(), 'match_day': key, 'generation_attempt': fixture_copy(attempt)}
            try:
                validate_candidate(item)
            except editorial.PolicyError as blocked:
                audit.update(reason='held', hold_reasons=[str(blocked)])
                summary['held'].append(hold_candidate(state, f, item, [str(blocked)], now, source='wrapped-validation'))
                continue
            if _fresh_candidate(f, now, started) is None:
                audit.update(reason='fresh-check-rejected')
                summary['skipped'].append({'fid': fid, 'reason': 'fixture-changed-or-window-closed'})
                continue
            state['pending'][fid] = item
            state.get('held', {}).pop(fid, None)
            save(state)  # Prepared image and article are retained before any Blogger insert.
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            (ARTIFACTS / ('preview-' + fid + '.html')).write_text(full, encoding='utf-8')
            summary['prepared'].append({'fid': fid, 'title': title, 'image': image})
    if not dry:
        save(state)
    return summary


def verify_insert(item, created):
    pid = str(created['id'])
    current = sb.blogger('/posts/' + pid, view='ADMIN')
    if (str(current.get('id')) != pid or registry.marker(item['fid']) not in current.get('content', '')
            or current.get('title') != item['title']):
        raise RuntimeError('Inserted preview verification mismatch; never insert again')
    if current.get('status') != 'DRAFT':
        raise RuntimeError('Inserted preview not proved DRAFT; preserve receipt, never publish or revert')
    params = {'status': 'draft', 'view': 'ADMIN', 'fetchBodies': 'false', 'maxResults': 100}
    tokens, listed = set(), False
    while True:
        drafts = sb.blogger('/posts', **params)
        matches = [p for p in drafts.get('items', []) if str(p.get('id')) == pid]
        if matches and all(p.get('status') == 'DRAFT' for p in matches):
            listed = True
            break
        token = drafts.get('nextPageToken')
        if not token:
            break
        if token in tokens:
            raise RuntimeError('Repeated draft-list pagination token')
        tokens.add(token)
        params['pageToken'] = token
    if not listed:
        raise RuntimeError('Inserted preview not proved DRAFT in ADMIN list; do not duplicate')
    # Blogger drafts need not expose a public URL. If present it must be ours.
    if current.get('url') and not registry.safe_url(current['url']):
        raise RuntimeError('Unexpected new-preview URL')
    return current


def publish_pending(state, now):
    """Historical name; new articles are inserted as DRAFT, never made LIVE."""
    started = time.monotonic()
    if now.utcoffset() is None:
        raise ValueError('Naive preview clock')
    now = now.astimezone(RUH)
    results = []
    for fid, item in list(state['pending'].items()):
        record = state['posts'].get(fid)
        if record and record.get('status') == 'published':
            if not registry.preview_for_fixture(item['fixture'], state=state, published_only=True):
                raise RuntimeError('Pending published identity does not match its ledger')
            del state['pending'][fid]
            save(state)
            continue
        if record:
            # Resume only an authenticated receipt, even after its due window.
            if (record.get('owner') != registry.OWNER or record.get('status') not in {'inserted', 'draft'}
                    or not record.get('post_id')
                    or any(record.get(k) != v for k, v in registry.identity(item['fixture']).items())):
                raise RuntimeError('Untrusted insertion receipt; never insert again')
            created = sb.blogger('/posts/' + record['post_id'], view='ADMIN')
            if (record.get('status') == 'inserted' and not record.get('creation_status')
                    and created.get('status') == 'LIVE'):
                # Pre-policy insertion receipts may already point to LIVE posts.
                # Preserve them in place; never PATCH/title-fix/revert/reinsert.
                if (str(created.get('id')) != str(record['post_id'])
                        or registry.marker(fid) not in created.get('content', '')
                        or not registry.safe_url(created.get('url'))
                        or (record.get('url') and created['url'] != record['url'])):
                    raise RuntimeError('Legacy LIVE receipt identity changed; preserve post')
                record.update(status='published', title=created.get('title', record.get('title')),
                              url=created['url'])
                del state['pending'][fid]
                save(state)
                results.append({'fid': fid, 'action': 'existing-live-preview-preserved', 'url': created['url']})
                continue
        else:
            created = None
        if not record:
            # Old prepared bodies must pass the SAME gate before image checks or
            # insertion. A short candidate is held, not a failure of the whole run.
            try:
                validate_candidate(item)
            except editorial.PolicyError as blocked:
                results.append(hold_candidate(state, item['fixture'], item, [str(blocked)], now,
                                              source='pending-validation'))
                continue
            fresh = _fresh_candidate(item['fixture'], now, started)
            if fresh is None:
                results.append({'fid': fid, 'action': 'fixture-changed-or-deadline-closed-no-insert'})
                del state['pending'][fid]
                save(state)
                continue
            if legacy_preview(fresh):
                results.append({'fid': fid, 'action': 'existing-preview-preserved'})
                del state['pending'][fid]
                save(state)
                continue
            if find_existing(fresh):
                results.append({'fid': fid, 'action': 'existing-live-draft-or-scheduled-preview-preserved'})
                del state['pending'][fid]
                save(state)
                continue
            if _new_draft_budget() <= 0:
                results.append({'fid': fid, 'action': 'shared-daily-budget-exhausted'})
                continue
            verify_public_image(item)
            # Image synchronization can be slow. Re-fetch identity/status and
            # advance the clock at the insert boundary, not just at run start.
            if _fresh_candidate(item['fixture'], now, started) is None:
                results.append({'fid': fid, 'action': 'fixture-changed-or-deadline-closed-no-insert'})
                del state['pending'][fid]
                save(state)
                continue
            # Final Arabic title in the single draft insert: no transient LIVE,
            # English-slug insert, title PATCH, publish or revert operation.
            created = sb.blogger('/posts/', 'POST',
                                 {'title': item['title'], 'content': item['body'],
                                  'labels': item['labels'], 'status': 'DRAFT'},
                                 isDraft='true', article_kind=ARTICLE_KIND)
            state['posts'][fid] = {**registry.identity(item['fixture']), 'owner': registry.OWNER, 'status': 'inserted',
                                   'post_id': str(created['id']), 'url': created.get('url', ''), 'match_day': item['match_day'],
                                   'creation_status': 'DRAFT', 'inserted_at': now.isoformat(),
                                   'title': item['title'], 'image': item['image']}
            save(state)
            write_json(ARTIFACTS / ('receipt-' + fid + '.json'), state['posts'][fid])
            if created.get('status') != 'DRAFT':
                raise RuntimeError('Insert response did not explicitly confirm DRAFT; preserve receipt')
        current = verify_insert(item, created)
        record = state['posts'][fid]
        record.update(status='draft', url=current.get('url', ''), title=current['title'],
                      draft_verified_at=now.isoformat())
        if not record.get('draft_counted'):
            seo = sp.load()
            counts = sp.Q.day_counts(seo)
            counts['draft'] = counts.get('draft', 0) + 1
            sp.save(seo)
            record['draft_counted'] = True
        del state['pending'][fid]
        save(state)
        results.append({'fid': fid, 'action': 'draft', 'post_id': str(current['id'])})
    return results


def verified_tweets(fid):
    path = ROOT / 'data/embed_tweets.json'
    if not path.exists():
        return ''
    rows = json.loads(path.read_text()).get('matches', {}).get(str(fid), [])
    blocks = []
    for row in rows:
        url = row.get('u') or ''
        if re.fullmatch(r'https://(?:x|twitter)\.com/(?:beinsports|beinsports_en|beinsportsnews)/status/\d+', url, re.I):
            blocks.append('<blockquote class="twitter-tweet" data-lang="ar"><a href="' + html.escape(url) + '"></a></blockquote>')
    if blocks:
        blocks.append('<script async src="https://platform.twitter.com/widgets.js" charset="utf-8"></script>')
    return '\n'.join(blocks)


def update_owned(state, now):
    results = []
    for fid, saved_record in list(state['posts'].items()):
        record = dict(saved_record)
        if record.get('status') != 'published' or record.get('updates_complete'):
            continue
        start = datetime.fromisoformat(record['kickoff'])
        if now < start - timedelta(minutes=75):
            continue
        if now > start + timedelta(days=2):
            continue
        values = sb.football('fixtures', id=int(fid))
        if len(values) != 1:
            continue
        f = values[0]
        if not registry.preview_for_fixture(f, state=state, published_only=True):
            results.append({'fid': fid, 'action': 'identity-changed-preserve-post'})
            continue
        status = f['fixture']['status']['short']
        current = sb.blogger('/posts/' + record['post_id'], view='ADMIN')
        if registry.marker(fid) not in current.get('content', '') or current.get('url') != record['url'] or current.get('status', 'LIVE').upper() != 'LIVE':
            raise RuntimeError('Owned preview identity/status changed; no old-post update')
        original = current['content']
        updated = original
        title = current['title']
        if not record.get('official') and status not in {'PST', 'CANC', 'ABD', 'WO', 'AWD'}:
            lineups = sb.football('fixtures/lineups', fixture=int(fid))
            official = content.official_lineups_html(f, lineups)
            if official:
                updated = section(updated, 'lineups', official)
                title = title.replace('التشكيل المتوقع', 'التشكيل الرسمي').replace('التشكيلة المتوقعة', 'التشكيلة الرسمية')
                record['official'] = True
        if status in LIVE or sp.confirmed_finished(f):
            events = f.get('events')
            if events is None:
                events = sb.football('fixtures/events', fixture=int(fid))
            live = content.live_html(f, events, now) + verified_tweets(fid)
            updated = section(updated, 'events', live)
        seo = sp.load()
        report_id = seo.get('report_posts', {}).get(fid)
        final = fid in {str(x) for x in seo.get('reports', [])}
        if sp.confirmed_finished(f) and not final:
            # Existing worker, one selected fixture only; never run seo all/news.
            sp._reports_loop(seo, [f], 1, pages=sp._pages())
            sp.save(seo)
            report_id = seo.get('report_posts', {}).get(fid)
            final = fid in {str(x) for x in seo.get('reports', [])}
        if final and report_id:
            report = sb.blogger('/posts/' + str(report_id), view='ADMIN')
            if registry.safe_url(report.get('url')) and '<!-- match-report:fixture=' + fid + ' -->' in report.get('content', ''):
                updated = section(updated, 'reportlink', '<p><a href="' + html.escape(report['url']) + '">اقرأ تقرير المباراة والنتيجة والأهداف</a></p>')
                record['report_url'] = report['url']
                record['updates_complete'] = True
        if updated != original or title != current['title']:
            # Compare immediately before patch: do not overwrite user edits.
            fresh = sb.blogger('/posts/' + record['post_id'], view='ADMIN')
            if (fresh.get('content') != original or fresh.get('title') != current['title']
                    or fresh.get('url') != record['url'] or fresh.get('status', 'LIVE').upper() != 'LIVE'):
                raise RuntimeError('Concurrent preview edit; update postponed')
            (ARTIFACTS / ('before-update-' + fid + '.html')).write_text(original, encoding='utf-8')
            title, updated, _ = prepare_content(title, updated)
            sb.blogger('/posts/' + record['post_id'], 'PATCH', {'title': title, 'content': updated})
            check = sb.blogger('/posts/' + record['post_id'], view='ADMIN')
            if (check.get('content') != updated or check.get('url') != record['url']
                    or check.get('title') != title or check.get('status', 'LIVE').upper() != 'LIVE'):
                raise RuntimeError('Owned preview update verification mismatch')
            record['last_update'] = now.isoformat()
            record['title'] = title
            results.append({'fid': fid, 'action': 'updated-same-post', 'url': record['url'], 'official': record.get('official')})
        state['posts'][fid] = record
        save(state)
    return results


def run(mode, now=None):
    now = datetime.now(RUH) if now is None else now.astimezone(RUH)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    state = registry.load_state()
    if mode in {'dry', 'prepare'}:
        summary = prepare(state, now, dry=mode == 'dry')
    else:
        summary = {'mode': mode, 'drafts': publish_pending(state, now), 'updates': update_owned(state, now),
                   'total_article_limit': None, 'limit': None, 'article_kind': ARTICLE_KIND, 'quota_exempt': True}
    write_json(ARTIFACTS / ('summary-' + mode + '.json'), summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['dry', 'prepare', 'apply'])
    run(parser.parse_args().mode)
