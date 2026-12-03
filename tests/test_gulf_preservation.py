import hashlib
import json
from pathlib import Path
import re
import unittest

from test_theme_brand_name import prior_identity_baseline

ROOT = Path(__file__).resolve().parents[1]


class ExistingSetupPreservationTests(unittest.TestCase):
    def test_existing_schedules_remain_separate_and_unchanged(self):
        expected = {
            'seo.yml': ['17 * * * *'],
            'matches-page.yml': ['7,37 * * * *'],
            'site.yml': ['*/10 * * * *'],
            'previews.yml': ['47 * * * *'],
        }
        for name, crons in expected.items():
            with self.subTest(workflow=name):
                text = (ROOT / '.github/workflows' / name).read_text()
                self.assertEqual(re.findall(r'cron:\s*[\"\']([^\"\']+)', text), crons)
        seo = (ROOT / '.github/workflows/seo.yml').read_text()
        self.assertRegex(seo, r"DAILY_DRAFTS:\s*['\"]10['\"]")
        preview = (ROOT / '.github/workflows/previews.yml').read_text()
        self.assertRegex(preview, r"PREVIEWS_ON:\s*['\"]0['\"]")

    def test_reused_public_urls_are_https_and_not_new_daily_posts(self):
        policy = json.loads((ROOT / 'content/gulf_editorial_policy.json').read_text())
        expected = {
            '7': 'https://www.fottballcia.com/p/saudi-league-table.html',
            '8': 'https://www.fottballcia.com/p/saudi-league-table.html#top-scorers',
            '16': 'https://www.fottballcia.com/p/matches-today.html',
            '20_epl': 'https://www.fottballcia.com/p/premier-league-table.html',
            '20_ucl': 'https://www.fottballcia.com/p/champions-league-table.html',
        }
        self.assertEqual(policy['reused_pages'], expected)
        self.assertTrue(policy['preserve_published_urls'])

    def test_native_blogger_search_description_not_claimed(self):
        import content_seo
        self.assertIs(content_seo.NATIVE_SEARCH_DESCRIPTION_SUPPORTED, False)
        policy = json.loads((ROOT / 'content/gulf_editorial_policy.json').read_text())
        self.assertIs(policy['native_blogger_search_description_api_supported'], False)

    def test_theme_matches_owner_approved_brand_baseline(self):
        # v25: the new request authorizes ONLY Egypt/Africa competition mappings.
        # All bytes outside those maps remain pinned in test_egypt_africa_display.
        data = prior_identity_baseline((ROOT / 'themes/Footballcia_Theme.xml').read_text()).encode()
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         'be56e51e6eb337d65f4c29746162bc024f612e40f2829b9d8caaba207e14ed9a')

    def test_four_existing_team_urls_and_ids_are_reused(self):
        state = json.loads((ROOT / 'data/team_pages.json').read_text())
        expected = {
            '2932': ('6497787097647418132', 'al-hilal'),
            '2939': ('5859024600116688437', 'al-nassr'),
            '2938': ('8865779236939864877', 'al-ittihad'),
            '2929': ('5934576884284647633', 'al-ahli'),
        }
        for key, (post_id, slug) in expected.items():
            self.assertEqual(str(state[key]['id']), post_id)
            self.assertEqual(state[key]['url'],
                             f'https://www.fottballcia.com/2026/08/{slug}-fixtures-results.html')

    def test_new_path_has_its_own_schedule_and_shared_article_lock(self):
        text = (ROOT / '.github/workflows/gulf-content.yml').read_text()
        self.assertIn('cron: "5 4,9,15,20 * * *"', text)
        self.assertIn('group: seo-posts', text)
        self.assertLess(text.index('Save pre-publication inspection and backups'),
                        text.index('Apply verified additive content'))


if __name__ == '__main__':
    unittest.main()
