"""Offline checks for the owner-requested 2026 Bono award article."""
import hashlib
import json
from pathlib import Path
import re
import unittest

from tools.publish_verified_article import prepare, check_duplicates

ROOT = Path(__file__).resolve().parents[1]


class BonoVerifiedArticleTests(unittest.TestCase):
    def setUp(self):
        self.article = json.loads((ROOT / 'content/manual/yassine-bounou-caf-award-2026.json').read_text())
        self.title, self.body, self.description, self.marker = prepare(self.article)

    def test_title_description_one_news_schema_and_correct_source(self):
        self.assertLessEqual(len(self.title), 60)
        self.assertLessEqual(len(self.description), 155)
        self.assertEqual(self.body.count('"@type": "NewsArticle"'), 1)
        self.assertNotIn('SportsEvent', self.body)
        self.assertIn('إعلان الاتحاد الأفريقي', self.body)
        self.assertNotIn('بيان نادي الهلال الرسمي المؤرخ 30 نوفمبر', self.body)
        self.assertIn(self.article['source'], self.body)
        self.assertIn('2023 و2025', self.body)

    def test_differently_worded_same_award_is_blocked(self):
        for name, wording, year in [('بونو', 'أفضل حارس', '2026'), ('Yassine Bounou', 'goalkeeper of the year', '2026'), ('ياسين بونو', 'أفضل حارس', '٢٠٢٦')]:
            with self.subTest(name=name):
                with self.assertRaises(RuntimeError):
                    check_duplicates([{'id': '8', 'title': name + ' ' + wording, 'content': 'أفريقيا ' + year, 'published': '2026-12-02'}], self.article, self.marker)

    def test_previous_2025_award_and_unrelated_injury_do_not_block_2026_news(self):
        posts = [{'id': '8', 'title': 'بونو أفضل حارس في أفريقيا 2025', 'content': 'جائزة العام الماضي', 'published': '2025-11-20'},
                 {'id': '9', 'title': 'إصابة سمرفيل', 'content': 'العضلة الخلفية', 'published': '2026-12-02'},
                 {'id': '10', 'title': 'بونو يتألق مع الهلال', 'content': 'تصديات في عام 2026', 'published': '2026-12-02'}]
        self.assertIsNone(check_duplicates(posts, self.article, self.marker))

    def test_same_source_title_and_multiple_markers_block_duplicates(self):
        for post in [{'id': '1', 'content': self.article['source']}, {'id': '2', 'title': self.title}]:
            with self.assertRaises(RuntimeError):
                check_duplicates([post], self.article, self.marker)
        post = {'id': '3', 'content': self.marker}
        self.assertEqual(check_duplicates([post], self.article, self.marker), post)
        with self.assertRaises(RuntimeError):
            check_duplicates([post, {'id': '4', 'content': self.marker}], self.article, self.marker)

    def test_archival_free_image_matches_hash_and_not_trophy_photo(self):
        path = ROOT / 'img/2026/12/yassine-bounou-caf-award-2026-archive-photo-v1.jpg'
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), self.article['image_sha256'])
        for value in ['صورة أرشيفية', 'Bryan Berlin', 'CC BY-SA 4.0', 'ليست من حفل']:
            self.assertIn(value, self.body)
        self.assertNotIn('http://www.fottballcia.com', self.body)

    def test_reviewed_semantic_patterns_are_required_when_overridden(self):
        for patterns in [[], 'بونو', [None]]:
            with self.assertRaises(ValueError):
                check_duplicates([], dict(self.article, duplicate_patterns=patterns), self.marker)


if __name__ == '__main__':
    unittest.main()
