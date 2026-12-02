import json
import unittest
from pathlib import Path

from gulf_editorial import gulf_priority

ROOT = Path(__file__).resolve().parents[1]


class GulfEditorialTests(unittest.TestCase):
    def test_roshn_and_january_transfers_have_first_priority(self):
        self.assertGreater(gulf_priority("Saudi Pro League transfer"), gulf_priority("AFC Asian Cup 2027 draw"))

    def test_ronaldo_priority_requires_nassr_context(self):
        self.assertEqual(gulf_priority("Cristiano Ronaldo Portugal news"), 0)
        self.assertGreater(gulf_priority("Ronaldo scores for Al-Nassr"), 0)

    def test_arabic_and_english_saudi_interest(self):
        self.assertGreater(gulf_priority("انتقالات دوري روشن في يناير"), 0)
        self.assertGreater(gulf_priority("Al-Hilal Asian Champions League Elite"), 0)
        self.assertEqual(gulf_priority("Generic European football story"), 0)

    def test_policy_preserves_existing_draft_and_link_rules(self):
        policy = json.loads((ROOT / "content/gulf_editorial_policy.json").read_text())
        self.assertEqual(policy["daily_review_drafts"], 3)
        self.assertTrue(policy["preserve_published_urls"])
        self.assertTrue(policy["preserve_existing_workflow_schedules"])
        self.assertFalse(policy["native_blogger_search_description_api_supported"])
        self.assertTrue(all(url.startswith("https://") for url in policy["reused_pages"].values()))

    def test_existing_news_and_page_crons_are_retained(self):
        self.assertIn('cron: "17 * * * *"', (ROOT / ".github/workflows/seo.yml").read_text())
        self.assertIn('cron: "7,37 * * * *"', (ROOT / ".github/workflows/matches-page.yml").read_text())
        workflow = (ROOT / ".github/workflows/gulf-content.yml").read_text()
        self.assertIn('cron: "5 4,9,15,20 * * *"', workflow)
        self.assertIn('group: seo-posts', workflow)
        self.assertIn('--dry', workflow)
        self.assertIn('--apply', workflow)


if __name__ == "__main__":
    unittest.main()
