"""Offline guards for one explicitly requested news article, not an automatic feed."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.publish_verified_article import prepare, check_duplicates


class VerifiedArticleTests(unittest.TestCase):
    def setUp(self):
        self.article = json.loads((ROOT/'content/manual/summerville-hilal-injury-2026-12-02.json').read_text())
        self.title, self.body, self.description, self.marker = prepare(self.article)

    def test_prepared_title_description_and_one_news_schema(self):
        self.assertEqual(self.title, self.article['title'])
        self.assertLessEqual(len(self.title), 60)
        self.assertLessEqual(len(self.description), 155)
        self.assertEqual(self.body.count('"@type": "NewsArticle"'), 1)
        self.assertNotIn('SportsEvent', self.body)
        self.assertIn(self.marker, self.body)

    def test_official_source_and_archival_photo_credit_are_explicit(self):
        self.assertIn(self.article['source'], self.body)
        self.assertIn('30 نوفمبر 2026', self.body)
        for value in ['صورة أرشيفية', 'Egghead06', 'CC BY-SA 4.0', '2024']:
            self.assertIn(value, self.body)
        self.assertNotIn('http://www.fottballcia.com', self.body)

    def test_no_duplicate_candidate_is_clear(self):
        self.assertIsNone(check_duplicates([], self.article, self.marker))
        self.assertIsNone(check_duplicates([{'id':'8', 'title':'الهلال يهزم الاتفاق', 'content':'تقرير المباراة', 'published':'2026-11-29'}], self.article, self.marker))

    def test_same_title_is_blocked(self):
        with self.assertRaises(RuntimeError):
            check_duplicates([{'id':'8', 'title':self.title}], self.article, self.marker)

    def test_same_official_source_is_blocked(self):
        with self.assertRaises(RuntimeError):
            check_duplicates([{'id':'8', 'content':self.article['source']}], self.article, self.marker)

    def test_differently_spelled_same_injury_is_blocked(self):
        for name in ['سامرفيل','سمرفيل','سومرفيل','Summerville']:
            with self.assertRaises(RuntimeError):
                check_duplicates([{'id':'8', 'title':'الهلال: '+name, 'content':'إصابة في العضلة الخلفية', 'published':'2026-12-01'}], self.article, self.marker)

    def test_own_marker_is_returned_for_idempotent_verification_only(self):
        post = {'id':'8', 'content':self.marker}
        self.assertEqual(check_duplicates([post], self.article, self.marker), post)
        with self.assertRaises(RuntimeError):
            check_duplicates([post, {'id':'9','content':self.marker}], self.article, self.marker)

    def test_missing_or_long_fields_fail_before_a_blogger_call(self):
        for field in ['source','image','title','labels']:
            value = dict(self.article);value.pop(field)
            with self.assertRaises(ValueError):
                prepare(value)
        value = dict(self.article, description='أ'*156)
        with self.assertRaises(ValueError):
            prepare(value)


if __name__ == '__main__':
    unittest.main()
