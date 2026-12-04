"""Managed blue/navy manual tweet images: VS before FT, verified score after FT.

Only src=social cards and exact provider team logos are accepted. Result proof
is bound to fixture/team/kickoff identity by the fresh fixture sync. Videos,
article covers, posted tweets and Blogger content are never changed here.
"""
from datetime import datetime
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from PIL import Image

RUH = ZoneInfo('Asia/Riyadh')
STYLE_PATH = 'social-matches-blue-v1'
RESULT_STYLE_PATH = 'social-results-blue-v1'
PALETTE = {'BG1': (18, 34, 61), 'BG2': (26, 51, 84),
           'ACCENT': (47, 128, 237), 'INK': (255, 255, 255),
           'TEXT': (255, 255, 255), 'MUTED': (185, 199, 224)}


def _palette_render(method, args):
    import cover
    original = {key: getattr(cover, key) for key in PALETTE}
    try:
        for key, value in PALETTE.items():
            setattr(cover, key, value)
        getattr(cover, method)(*args)
    finally:
        for key, value in original.items():
            setattr(cover, key, value)


def navy_teams_cover(*args):
    """Retain the approved source-controlled template, scoped palette only."""
    _palette_render('teams_cover', args)


def navy_result_cover(*args):
    """Existing match template: home logo and home score right, away left."""
    _palette_render('match_cover', args)


def _aware(value):
    try:
        clock = datetime.fromisoformat(value)
        return clock if clock.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def verified_final_score(e, now):
    """Never use a bare result dict or video as proof of a finished match."""
    proof = e.get('social_final_score')
    if e.get('src') != 'social' or not isinstance(proof, dict):
        return None
    if any(type(proof.get(k)) is not int or proof[k] <= 0 or proof[k] != e.get(k)
           for k in ('fid', 'home_id', 'away_id')):
        return None
    if proof['home_id'] == proof['away_id']:
        return None
    status = proof.get('status')
    if status not in ('FT', 'AET', 'PEN') or any(e.get(k) != status for k in ('fixture_status', 'social_status')):
        return None
    if any(type(proof.get(k)) is not int or proof[k] < 0 for k in ('gh', 'ga')):
        return None
    ko, proof_ko, checked = (_aware(e.get('kickoff')), _aware(proof.get('kickoff')),
                             _aware(proof.get('verified_at')))
    if ko is None or proof_ko != ko or checked is None or now.utcoffset() is None:
        return None
    if ko > now or checked < ko or not -60 <= (now - checked).total_seconds() <= 48 * 3600:
        return None
    if status == 'PEN' and any(type(proof.get(k)) is not int or proof[k] < 0 for k in ('pen_home', 'pen_away')):
        return None
    return proof


def _managed_image(e, image_base):
    url = e.get('img')
    if not url:
        return True
    prefix = image_base.rstrip('/') + '/'
    identity = f'{e["fid"]}-{e["home_id"]}-{e["away_id"]}'
    if url in (prefix + f'social-matches/{identity}.jpg', prefix + f'{STYLE_PATH}/{identity}.jpg'):
        return True
    return (isinstance(url, str) and re.fullmatch(
        re.escape(prefix + f'{RESULT_STYLE_PATH}/{identity}') + r'-\d+-\d+-(?:FT|AET|PEN)(?:-pens-\d+-\d+)?-result\.jpg', url) is not None)


def _eligible(e, now, image_base):
    if not isinstance(e, dict) or e.get('src') != 'social':
        return False
    if any(type(e.get(k)) is not int or e[k] <= 0 for k in ('fid', 'home_id', 'away_id')):
        return False
    if not _managed_image(e, image_base) or e['home_id'] == e['away_id']:
        return False
    if any(not isinstance(e.get(side+'_ar'), str) or not e[side+'_ar'].strip() for side in ('home', 'away')):
        return False
    ko = _aware(e.get('kickoff'))
    if ko is None or not -48 <= (ko-now).total_seconds()/3600 <= 40:
        return False
    tk = e.get('tk') or {}
    return all(tk.get(side+'_logo') == f'https://media.api-sports.io/football/teams/{e[side+"_id"]}.png'
               for side in ('home', 'away'))


def sync_social_images(state, *, root, image_base, now=None, max_new_images=24,
                       logo_loader=None, renderer=None, result_renderer=None):
    """Create/cache versioned result assets, preserving old image on failure."""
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
    result_render = result_renderer or navy_result_cover
    root = Path(root)
    cache = {}
    summary = {'made': [], 'warnings': [], 'attempts': 0}
    for e in state['posts']:
        if not _eligible(e, now, image_base):
            continue
        final = verified_final_score(e, now)
        identity = f'{e["fid"]}-{e["home_id"]}-{e["away_id"]}'
        name = f'{STYLE_PATH}/{identity}.jpg'
        if final:
            penalties = (f'-pens-{final["pen_home"]}-{final["pen_away"]}' if final['status'] == 'PEN' else '')
            name = f'{RESULT_STYLE_PATH}/{identity}-{final["gh"]}-{final["ga"]}-{final["status"]}{penalties}-result.jpg'
        path = root/'img'/name
        url = image_base.rstrip('/')+'/'+name
        if e.get('img') == url and path.exists():
            continue
        if summary['attempts'] >= min(max_new_images, 24):
            continue
        summary['attempts'] += 1
        try:
            if path.exists():
                with Image.open(path) as image:
                    if image.size != (1200, 675) or image.format != 'JPEG':
                        raise ValueError('Existing team image has unexpected format/dimensions')
                    image.load()
            else:
                logos = []
                for side in ('home', 'away'):
                    logo_url = e['tk'][side+'_logo']
                    if logo_url not in cache:
                        cache[logo_url] = loader(logo_url, 140)
                    logo = cache[logo_url]
                    if not isinstance(logo, Image.Image) or logo.width < 1 or logo.height < 1:
                        raise ValueError('Both real team logos are required')
                    logos.append(logo.copy())
                path.parent.mkdir(parents=True, exist_ok=True)
                pending = path.with_suffix('.pending.jpg')
                ko = datetime.fromisoformat(e['kickoff']).astimezone(RUH)
                title = f'{e["home_ar"]} × {e["away_ar"]}'
                if final:
                    title = f'النتيجة النهائية: {e["home_ar"]} × {e["away_ar"]}'
                    if final['status'] == 'AET':
                        title += ' — بعد التمديد'
                    elif final['status'] == 'PEN':
                        title += f' — الترجيح: {e["home_ar"]} {final["pen_home"]}، {e["away_ar"]} {final["pen_away"]}'
                args = (str(pending), title, e['tk'].get('league') or '',
                        ko.strftime('%Y-%m-%d %H:%M')+' بتوقيت السعودية',
                        e['home_ar'], e['away_ar'], logos[0], logos[1])
                try:
                    if final:
                        result_render(*args, final['gh'], final['ga'])
                    else:
                        render(*args)
                    with Image.open(pending) as image:
                        if image.size != (1200, 675) or image.format != 'JPEG':
                            raise ValueError('Invalid team-pair image')
                        image.load()
                    pending.replace(path)
                finally:
                    pending.unlink(missing_ok=True)
            e['img'] = url
            summary['made'].append(e['fid'])
        except Exception as ex:
            summary['warnings'].append(f'{e["fid"]}: {ex}')
    return summary
