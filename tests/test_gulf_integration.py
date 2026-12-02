import html
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from gulf_content import Engine
from gulf_round_report import render_round_summary


class GulfIntegrationTests(unittest.TestCase):
    def engine(self, football):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'team_pages.py').write_text("TEAMS = {2932:('al-hilal','الهلال',307,'Hilal'),2939:('al-nassr','النصر',307,'Nassr'),2938:('al-ittihad','الاتحاد',307,'Ittihad'),2929:('al-ahli','الأهلي',307,'Ahli')}\n")
        return Engine(blogger=Mock(), football=football, root=root, now=datetime(2027, 12, 1, tzinfo=timezone.utc))

    def test_strict_official_schedule_is_not_replaced_by_partial_api_rows(self):
        feed = Mock(return_value=[])
        engine = self.engine(feed)
        schedule = {'key':'asian-cup-schedule','slug':'asian-cup-2027-schedule','kind':'page','publication_ready':True,
                    'title':'جدول كأس آسيا 2027','html':'Official full schedule','sources':[{'url':'https://assets.the-afc.com/official.pdf'}]}
        settings = {'asian_cup_enabled':True,'asian_cup_review':{'status':'verified'},
                    'asia_schedule_key':'asian-cup-schedule','asian_cup_window':{'start':'2027-12-23','end':'2028-01-21','status':'afc_announced_fifa_approval_not_confirmed'}}
        entries = [schedule.copy()]
        engine.asia({'pages':[schedule],'settings':settings}, entries)
        self.assertEqual(entries[0], schedule)
        self.assertTrue(all(call.args[0] != 'fixtures' for call in feed.call_args_list))
        self.assertEqual(len(entries), 1)

    def test_empty_asia_data_never_creates_standings_placeholder(self):
        feed = Mock(return_value=[])
        engine = self.engine(feed)
        settings = {'asian_cup_enabled':True,'asian_cup_review':{'status':'verified'},
                    'asian_cup_window':{'start':'2027-12-23','end':'2028-01-21','status':'afc_announced_fifa_approval_not_confirmed'}}
        entries = []
        engine.asia({'pages':[],'settings':settings}, entries)
        self.assertEqual(entries, [])
        self.assertTrue(any(x['action']=='asia-standings-awaiting-complete-groups' for x in engine.actions))

    def test_complete_provider_groups_can_activate_real_standings_after_schedule_gate(self):
        rows = [[{'rank':i+1,'points':0,'all':{'played':0},'group':'Group '+str(g+1),
                  'team':{'id':g*4+i+1,'name':'Team '+str(g*4+i+1)}} for i in range(4)] for g in range(6)]
        feed = Mock(return_value=[{'league':{'id':7,'season':2027,'standings':rows}}])
        engine = self.engine(feed)
        settings = {'asian_cup_enabled':True,'asian_cup_review':{'status':'verified'},
                    'asian_cup_window':{'start':'2027-12-23','end':'2028-01-21','status':'afc_announced_fifa_approval_not_confirmed','source_url':'https://assets.the-afc.com/current.pdf'}}
        entries=[]
        engine.asia({'pages':[],'settings':settings},entries)
        self.assertEqual(len(entries),1)
        self.assertEqual(entries[0]['key'],'asian-cup-standings')
        self.assertIn('https://assets.the-afc.com/current.pdf',[s['url'] for s in entries[0]['sources']])

    def test_round_prose_preserves_winner_and_away_result(self):
        fixtures=[{'fixture':{'id':123,'date':'2026-12-01T18:00:00+03:00','status':{'short':'FT'},'venue':{'name':'ملعب موثق'}},
                   'teams':{'home':{'name':'الهلال'},'away':{'name':'النصر'}},'goals':{'home':1,'away':2}}]
        body=render_round_summary(fixtures,2026,'الجولة 12',lambda t:html.escape(t['name']))
        self.assertIn('فاز النصر على الهلال بنتيجة 2–1',body)
        self.assertIn('ملعب موثق',body)
        self.assertNotIn('http://www.fottballcia.com',body)
        self.assertNotIn('الاستحواذ 60',body)

    def test_round_report_does_not_guess_missing_venue_or_scorers(self):
        fixtures=[{'fixture':{'id':123,'date':'2026-12-01T18:00:00+03:00','status':{'short':'FT'}},
                   'teams':{'home':{'name':'الهلال'},'away':{'name':'النصر'}},'goals':{'home':0,'away':0}}]
        body=render_round_summary(fixtures,2026,'الجولة 12',lambda t:t['name'])
        self.assertIn('تعادل الهلال والنصر بنتيجة 0–0',body)
        self.assertNotIn('الملك فهد',body)
        self.assertNotIn('رونالدو',body)


if __name__ == '__main__':
    unittest.main()
