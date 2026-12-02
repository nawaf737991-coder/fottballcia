"""Read-only bridge for the additive 12-hour preview exception.

The separate worker is the sole writer of this ledger. Existing news, match pages
and reports retain their own policies, schedules, state and publication limits.
"""
import json
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'data/important_previews_state.json'
OWNER = 'important-preview-v1'


def load_state():
    if not STATE.exists():
        return {'version': 1, 'plans': {}, 'posts': {}, 'pending': {}}
    state = json.loads(STATE.read_text(encoding='utf-8'))
    if not isinstance(state, dict) or any(not isinstance(state.get(key, {}), dict) for key in ('plans', 'posts', 'pending')):
        raise ValueError('Malformed important-preview ledger; refusing duplicate publication')
    for key in ('plans', 'posts', 'pending'):
        state.setdefault(key, {})
    return state


def safe_url(url):
    try:
        parsed = urlsplit(url or '')
        return (parsed.scheme == 'https' and parsed.hostname == 'www.fottballcia.com'
                and parsed.username is None and parsed.password is None
                and parsed.port in (None, 443) and not parsed.query and not parsed.fragment
                and parsed.path.endswith('.html') and '/p/' not in parsed.path)
    except (TypeError, ValueError):
        return False


def identity(f):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    fix, teams, league = f['fixture'], f['teams'], f['league']
    dt = datetime.fromisoformat(fix['date'])
    if dt.utcoffset() is None:
        raise ValueError('Naive fixture date')
    return {'fid': str(fix['id']), 'home_id': teams['home']['id'], 'away_id': teams['away']['id'],
            'league_id': league['id'], 'kickoff': dt.astimezone(ZoneInfo('Asia/Riyadh')).isoformat(timespec='seconds')}


def registered_preview(fid, *, state=None, published_only=False):
    record = (load_state() if state is None else state).get('posts', {}).get(str(fid))
    statuses = {'published'} if published_only else {'inserted', 'published'}
    if (not isinstance(record, dict) or record.get('owner') != OWNER
            or record.get('status') not in statuses or not record.get('post_id')
            or not safe_url(record.get('url'))):
        return None
    return record


def preview_for_fixture(f, *, state=None, published_only=False):
    try:
        record = registered_preview(f['fixture']['id'], state=state, published_only=published_only)
        if not record:
            return None
        current = identity(f)
        if any(record.get(key) != value for key, value in current.items()):
            return None
        from important_match_policy import important_reasons
        return record if important_reasons(f) else None
    except (KeyError, TypeError, ValueError):
        return None


def additional_report_reasons(f):
    if preview_for_fixture(f, published_only=True):
        return ['مباراة مهمة لها معاينة منشورة ضمن استثناء الاثنتي عشرة ساعة']
    return []


def marker(fid):
    return '<!-- important-preview:fixture=' + str(fid) + ' -->'


def is_owned_preview(body):
    import re
    return bool(re.search(r'<!--\s*important-preview:fixture=\d+\s*-->', body or ''))
