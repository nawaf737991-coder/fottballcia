import copy
from datetime import datetime
import os
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import match_pages
import matches_page
import previews
import seo_poster

RUH = ZoneInfo('Asia/Riyadh')
EXPECTED = {
    233: 'الدوري المصري الممتاز', 12: 'دوري أبطال أفريقيا',
    20: 'كأس الكونفدرالية الأفريقية', 533: 'كأس السوبر الأفريقي',
    1043: 'الدوري الأفريقي لكرة القدم', 6: 'كأس أمم أفريقيا',
    36: 'تصفيات كأس أمم أفريقيا', 19: 'بطولة أمم أفريقيا للمحليين',
    1163: 'تصفيات أمم أفريقيا للمحليين', 29: 'تصفيات كأس العالم - أفريقيا',
}


def fixture(fid=1647719, status='FT', date='2026-11-29T19:00:00+03:00'):
    return {
        'fixture': {'id': fid, 'date': date,
                    'timestamp': int(datetime.fromisoformat(date).timestamp()),
                    'status': {'short': status, 'elapsed': 90 if status == 'FT' else None},
                    'venue': {'name': 'Cairo International Stadium', 'city': 'Cairo'}},
        'league': {'id': 20, 'name': 'CAF Confederation Cup', 'country': 'World',
                   'season': 2026, 'round': 'Caf Confederation Cup - 1'},
        'teams': {'home': {'id': 1577, 'name': 'Al Ahly'},
                  'away': {'id': 4913, 'name': '1º de Agosto'}},
        'goals': {'home': 4 if status == 'FT' else None, 'away': 0 if status == 'FT' else None},
    }


class EgyptAfricaIntegrationTests(unittest.TestCase):
    def test_all_verified_competitions_have_consistent_arabic_names(self):
        for lid, label in EXPECTED.items():
            with self.subTest(lid=lid):
                self.assertEqual(seo_poster.LEAGUES[lid], label)
                self.assertEqual(previews.LEAGUE_AR[lid], label)
                self.assertEqual(matches_page.LNAME[lid], label)
                self.assertGreater(previews.WEIGHT[lid], 0)
        for lid in (6, 19, 29, 36, 1163):
            self.assertEqual(match_pages.NAT_LEAGUES[lid], EXPECTED[lid])
        self.assertNotIn(922, matches_page.ORDER)  # Women's AFCON.
        self.assertNotIn(1164, matches_page.ORDER)  # Women's CAF Champions League.
        self.assertNotIn(538, matches_page.ORDER)  # AFCON U20.

    def test_actual_missing_fixture_reaches_report_worker(self):
        f = fixture()
        excluded = copy.deepcopy(f)
        excluded['fixture']['id'] = 90001
        excluded['teams']['home']['name'] = 'Al Ahly Women'

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 11, 29, 23, tzinfo=RUH).astimezone(tz)

        def api(path, **params):
            self.assertEqual(path, 'fixtures')
            return [f, excluded] if params.get('date') == '2026-11-29' else []

        with patch.object(seo_poster, 'datetime', Clock), \
                patch.object(seo_poster, 'load', return_value={'reports': [], 'news': []}), \
                patch.object(seo_poster, 'save'), \
                patch.object(seo_poster.Q, 'day_counts', return_value={'rep': 0, 'pub': 0}), \
                patch.object(seo_poster.sb, 'football', side_effect=api), \
                patch.object(seo_poster, '_page_fids', return_value=set()), \
                patch.object(seo_poster, '_pages', return_value={}), \
                patch.object(seo_poster, '_reports_loop') as reports, \
                patch.dict(os.environ, {'MAX_REPORTS': '6', 'DAILY_REPORTS': '10', 'DAILY_LIVE_TOTAL': '60'}):
            seo_poster.run_reports()
        self.assertEqual(reports.call_args.args[1], [f])
        self.assertEqual(reports.call_args.args[2], 6)

    def test_next_ahly_fixture_is_not_eligible_for_a_prematch_page_on_december_2(self):
        f = fixture(1647729, 'NS', '2026-12-06T19:00:00+03:00')
        f['teams'] = {'home': {'id': 6424, 'name': 'ASC Kara'},
                      'away': {'id': 1577, 'name': 'Al Ahly'}}
        self.assertEqual(match_pages.page_reasons(f, datetime(2026, 12, 2, 20, tzinfo=RUH)), [])
        self.assertTrue(match_pages.page_reasons(f, datetime(2026, 12, 6, 10, tzinfo=RUH)))
        self.assertFalse(seo_poster.confirmed_finished(f))

    def test_confederation_fixture_has_the_correct_center_link_and_label(self):
        html = matches_page.day_section('اختبار', [fixture()], {})
        self.assertIn('كأس الكونفدرالية الأفريقية', html)
        self.assertIn('/p/match.html?id=1647719', html)
        self.assertIn('Cairo International Stadium', html)

    def test_schedule_keeps_senior_coverage_and_rejects_women_and_youth(self):
        adult = fixture()
        women = copy.deepcopy(adult)
        women['teams']['home']['name'] = 'Al Ahly Women'
        youth = copy.deepcopy(adult)
        youth['teams']['away']['name'] = 'ASC Kara U20'
        with patch.object(matches_page.sb, 'football', return_value=[women, adult, youth]):
            self.assertEqual(matches_page.fetch(datetime(2026, 11, 29, tzinfo=RUH)), [adult])


if __name__ == '__main__':
    unittest.main()
