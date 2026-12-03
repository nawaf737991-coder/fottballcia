import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import previews as pv

NOW = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)


def entry(fid=42, hours_ago=20):
    from datetime import timedelta
    return {'src': 'social', 'fid': fid, 'post_id': None, 'home_id': 1, 'away_id': 2,
            'home_ar': 'الهلال', 'away_ar': 'النصر', 'players_ar': {}, 'official': True,
            'kickoff': (NOW-timedelta(hours=hours_ago)).isoformat(),
            'url': f'https://www.fottballcia.com/p/match.html?id={fid}',
            'tweet': 'بطاقة مباراة', 'fixture_status': '2H', 'tk': {'home': 'الهلال', 'away': 'النصر'}}


def fixture(fid=42, status='FT', home=1, away=2, gh=1, ga=0):
    return {'fixture': {'id': fid, 'status': {'short': status}},
            'teams': {'home': {'id': home}, 'away': {'id': away}},
            'goals': {'home': gh, 'away': ga}}


class SocialPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.video = Mock()
        self.media = SimpleNamespace(make_result_video=self.video, caption=lambda v: 'النتيجة مؤكدة')
        self.result = {'gh': 1, 'ga': 0, 'goals': [{'side': 'home', 'player': 'لاعب', 'min': '20'}], 'stats': {}}

    def run_result(self, posts, fx):
        with patch.object(pv, 'ROOT', self.tmp.name), patch.object(pv, 'datetime') as clock, \
                patch.object(pv.sb, 'football', side_effect=lambda endpoint, **kw:
                             [dict(fx, fixture=dict(fx['fixture'], id=kw['id']))]) as football, \
                patch.object(pv, 'result_data', return_value=copy.deepcopy(self.result)) as data, \
                patch.object(pv.sb, 'blogger', side_effect=AssertionError('no Blogger writes')) as blogger, \
                patch.object(pv.sb, 'update', side_effect=AssertionError('no Blogger updates')) as update, \
                patch.dict(sys.modules, {'tiktok_results': self.media}):
            clock.now.return_value = NOW
            clock.fromisoformat.side_effect = datetime.fromisoformat
            pv.run_results({'posts': posts})
        blogger.assert_not_called()
        update.assert_not_called()
        return football, data

    def test_finished_social_without_article_recovers_after_old_ten_hour_window(self):
        e = entry()
        self.run_result([e], fixture())
        self.video.assert_called_once()
        self.assertTrue(e['result_video'].endswith('-result-tiktok.mp4'))
        self.assertEqual(e['fixture_status'], 'FT')
        self.assertEqual(e['result']['gh'], 1)

    def test_live_or_unknown_score_never_generated(self):
        for f in (fixture(status='2H'), fixture(gh=None), fixture(ga=True), fixture(gh=-1)):
            with self.subTest(f=f):
                e=entry(); self.run_result([e], f)
                self.assertNotIn('result_video', e)
        self.video.assert_not_called()

    def test_wrong_team_or_incomplete_goal_events_never_generated(self):
        e=entry(); self.run_result([e], fixture(home=2,away=1))
        self.assertNotIn('result_video', e)
        self.result['goals']=[]
        e=entry(); self.run_result([e], fixture())
        self.assertNotIn('result_video', e)
        self.video.assert_not_called()

    def test_wrong_fixture_id_never_generates_result(self):
        e=entry()
        with patch.object(pv,'datetime') as clock, patch.object(pv.sb,'football',return_value=[fixture(fid=99)]), \
                patch.object(pv,'result_data') as data, patch.dict(sys.modules,{'tiktok_results':self.media}):
            clock.now.return_value=NOW;clock.fromisoformat.side_effect=datetime.fromisoformat
            pv.run_results({'posts':[e]})
        data.assert_not_called();self.video.assert_not_called()

    def test_existing_video_not_regenerated_and_social_batch_bounded(self):
        e=entry(); e['result_video']='https://example.test/existing.mp4'
        ff,_=self.run_result([e], fixture())
        ff.assert_not_called()
        self.video.assert_not_called()
        entries=[entry(fid=i) for i in range(5)]
        self.run_result(entries, fixture())
        self.assertEqual(self.video.call_count, 4)
        self.assertNotIn('result_video', entries[-1])

    def test_live_render_not_labelled_finished_merely_because_kickoff_past(self):
        e=entry(hours_ago=2)
        with patch.object(pv,'ROOT',self.tmp.name), patch.object(pv,'datetime') as clock:
            clock.now.return_value=NOW
            clock.fromisoformat.side_effect=datetime.fromisoformat
            pv.tweets_page({'posts':[e]},social_feed={})
        page=(Path(self.tmp.name)/'tweets.html').read_text()
        self.assertIn('لم تُعتمد النهاية بعد',page)
        self.assertNotIn('النتيجة النهائية:',page)
        self.assertNotIn('فيديو النتيجة جاهز',page)

    def test_social_official_lineup_never_updates_blogger_and_respects_team_order(self):
        from datetime import timedelta
        e=entry();e['official']=False;e['kickoff']=(NOW+timedelta(minutes=45)).isoformat()
        lu=[{'team':{'id':2},'formation':'4-4-2','startXI':[{'player':{'name':'Away'}}]},
            {'team':{'id':1},'formation':'4-3-3','startXI':[{'player':{'name':'Home'}}]}]
        with patch.object(pv,'datetime') as clock, patch.object(pv.sb,'football',return_value=lu), \
                patch.object(pv,'translate_names',return_value={'Home':'مضيف','Away':'ضيف'}), \
                patch.object(pv,'make_tiktok',return_value='https://example.test/official.mp4'), \
                patch.object(pv.sb,'blogger',side_effect=AssertionError('no Blogger')) as b, \
                patch.object(pv.sb,'update',side_effect=AssertionError('no update')) as u:
            clock.now.return_value=NOW;clock.fromisoformat.side_effect=datetime.fromisoformat
            pv.update_official({'posts':[e]})
        b.assert_not_called();u.assert_not_called()
        self.assertEqual(e['tk']['xi_home'],['مضيف']);self.assertEqual(e['tk']['xi_away'],['ضيف'])
        self.assertTrue(e['video_official'])

    def test_new_bridge_uses_bounded_dates_and_existing_arabic_names(self):
        from datetime import timedelta
        from social_match_sync import fixture_dates
        fx=fixture()
        fx['fixture']['date']=(NOW-timedelta(hours=5)).isoformat()
        fx['league']={'id':137,'name':'Coppa Italia','country':'Italy','round':'Round of 16'}
        fx['teams']['home'].update(name='Juventus')
        fx['teams']['away'].update(name='Sassuolo')
        st={'posts':[]}
        with patch.object(pv,'datetime') as clock, patch.object(pv.sb,'football',return_value=[fx]) as football, \
                patch.object(pv.sp,'load',return_value={'reports':[]}), patch.object(pv,'make_tiktok') as media, \
                patch.object(pv.sb,'blogger',side_effect=AssertionError('no Blogger')) as blogger:
            clock.now.return_value=NOW
            pv.sync_match_pages(st)
        self.assertEqual(football.call_count,len(fixture_dates(NOW)))
        self.assertTrue(all(c.args==('fixtures',) and set(c.kwargs)=={'date','timezone'} for c in football.call_args_list))
        self.assertEqual(len(st['posts']),1)
        self.assertEqual(st['posts'][0]['home_ar'],'يوفنتوس')
        self.assertEqual(st['posts'][0]['away_ar'],'ساسولو')
        self.assertEqual(st['posts'][0]['tk']['league'],'كأس إيطاليا')
        blogger.assert_not_called();media.assert_not_called()

    def test_caption_and_renderer_use_current_brand_and_honest_center_link(self):
        import tiktok_results as results
        cap=results.caption({'home':'الهلال','away':'النصر','league':'الدوري السعودي',
                             'gh':1,'ga':0,'goals':[]})
        self.assertIn('#Footballcia',cap);self.assertNotIn('عالم_المستديرة',cap)
        self.assertNotIn('التقرير الكامل',cap)
        e=entry();e['result_video']='https://example.test/result.mp4'
        e['result']={'gh':1,'ga':0}
        e['result_caption']='التقرير الكامل على موقع Footballcia #عالم_المستديرة'
        with patch.object(pv,'ROOT',self.tmp.name):
            pv.tweets_page({'posts':[e]},social_feed={})
        page=(Path(self.tmp.name)/'tweets.html').read_text()
        self.assertIn('فتح مركز المباراة',page)
        self.assertIn('تفاصيل المباراة على موقع Footballcia',page)
        self.assertNotIn('عالم_المستديرة',page)


if __name__=='__main__':
    unittest.main()
