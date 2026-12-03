"""Restore the established two-team image template for manual match tweets.

Only approved src=social state entries are used. No fixture, Blogger, X or LLM
calls. The sole external assets are exact API-Sports logos bound to team IDs.
Images never show an unconfirmed or future score; the existing VS template is
stable before and after a match. All video/result/article fields are preserved.
"""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

RUH = ZoneInfo('Asia/Riyadh')
STYLE_PATH = 'social-matches-blue-v1'
PALETTE = {'BG1': (18, 34, 61), 'BG2': (26, 51, 84),
           'ACCENT': (47, 128, 237), 'INK': (255, 255, 255),
           'TEXT': (255, 255, 255), 'MUTED': (185, 199, 224)}


def navy_teams_cover(*args):
    """Same template and real logos; palette is scoped to this still image only."""
    import cover
    original = {key: getattr(cover, key) for key in PALETTE}
    try:
        for key, value in PALETTE.items():
            setattr(cover, key, value)
        cover.teams_cover(*args)
    finally:
        for key, value in original.items():
            setattr(cover, key, value)


def _eligible(e, now, image_base):
    if not isinstance(e, dict) or e.get('src') != 'social':
        return False
    if any(type(e.get(k)) is not int or e[k] <= 0 for k in ('fid', 'home_id', 'away_id')):
        return False
    old_managed = image_base.rstrip('/') + f'/social-matches/{e["fid"]}-{e["home_id"]}-{e["away_id"]}.jpg'
    if e.get('img') and e['img'] != old_managed:
        return False
    if e['home_id'] == e['away_id']:
        return False
    if any(not isinstance(e.get(side+'_ar'), str) or not e[side+'_ar'].strip() for side in ('home', 'away')):
        return False
    try:
        ko = datetime.fromisoformat(e['kickoff'])
        if ko.utcoffset() is None or not -48 <= (ko-now).total_seconds()/3600 <= 40:
            return False
    except (TypeError, ValueError, KeyError):
        return False
    tk = e.get('tk') or {}
    return all(tk.get(side+'_logo') == f'https://media.api-sports.io/football/teams/{e[side+"_id"]}.png'
               for side in ('home', 'away'))


def sync_social_images(state, *, root, image_base, now=None, max_new_images=24,
                       logo_loader=None, renderer=None):
    """Fill missing team-pair images, reusing assets and retrying failures next run."""
    if not isinstance(state, dict) or not isinstance(state.get('posts'), list):
        raise ValueError('Malformed social image state')
    if type(max_new_images) is not int or max_new_images < 0:
        raise ValueError('max_new_images must be a nonnegative integer')
    now = now or datetime.now(RUH)
    if now.utcoffset() is None:
        raise ValueError('An aware clock is required')
    import cover
    loader = logo_loader or cover._logo
    render = renderer or navy_teams_cover
    root = Path(root)
    cache = {}
    summary = {'made': [], 'warnings': [], 'attempts': 0}
    for e in state['posts']:
        if not _eligible(e, now, image_base) or summary['attempts'] >= min(max_new_images, 24):
            continue
        summary['attempts'] += 1
        name = f'{STYLE_PATH}/{e["fid"]}-{e["home_id"]}-{e["away_id"]}.jpg'
        path = root/'img'/name
        try:
            if path.exists():
                with Image.open(path) as image:
                    if image.size != (1200, 675):
                        raise ValueError('Existing team image has unexpected dimensions')
            else:
                logos = []
                for side in ('home', 'away'):
                    url = e['tk'][side+'_logo']
                    if url not in cache:
                        cache[url] = loader(url, 140)
                    logo = cache[url]
                    if not isinstance(logo, Image.Image) or logo.width < 1 or logo.height < 1:
                        raise ValueError('Both real team logos are required')
                    logos.append(logo.copy())
                path.parent.mkdir(parents=True, exist_ok=True)
                pending = path.with_suffix('.pending.jpg')
                ko = datetime.fromisoformat(e['kickoff']).astimezone(RUH)
                try:
                    render(str(pending), f'{e["home_ar"]} × {e["away_ar"]}', e['tk'].get('league') or '',
                           ko.strftime('%Y-%m-%d %H:%M')+' بتوقيت السعودية',
                           e['home_ar'], e['away_ar'], logos[0], logos[1])
                    with Image.open(pending) as image:
                        if image.size != (1200, 675) or image.format != 'JPEG':
                            raise ValueError('Invalid team-pair image')
                        image.load()
                    pending.replace(path)
                finally:
                    pending.unlink(missing_ok=True)
            e['img'] = image_base.rstrip('/')+'/'+name
            summary['made'].append(e['fid'])
        except Exception as ex:
            summary['warnings'].append(f'{e["fid"]}: {ex}')
    return summary
