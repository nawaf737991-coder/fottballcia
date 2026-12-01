"""Arabic count agreement regression tests; no LLM or network requests."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import quality as q


class ArabicQualityTests(unittest.TestCase):
    def test_wrong_dual_after_six_is_fixed(self):
        self.assertEqual(q.fix_ar('بعد لعب 6 مباراتين'), 'بعد لعب 6 مباريات')
        self.assertEqual(q.fix_ar('بعد خوض ٦ مباراتين'), 'بعد خوض ٦ مباريات')

    def test_small_plural_and_large_singular(self):
        self.assertEqual(q.fix_ar('خاض 3 مباراة'), 'خاض 3 مباريات')
        self.assertEqual(q.fix_ar('خاض 10 مباراة'), 'خاض 10 مباريات')
        self.assertEqual(q.fix_ar('خاض 11 مباريات'), 'خاض 11 مباراة')
        self.assertEqual(q.fix_ar('خاض 100 مباريات'), 'خاض 100 مباراة')

    def test_correct_dual_and_numbers_unchanged(self):
        self.assertEqual(q.fix_ar('شارك في 2 مباراتين'), 'شارك في 2 مباراتين')
        self.assertEqual(q.fix_ar('النتيجة 3-1 بعد 6 مباريات'), 'النتيجة 3-1 بعد 6 مباريات')

    def test_article_objects_are_corrected_recursively(self):
        old = {'intro': 'بعد لعب 6 مباراتين', 'stats': {'points': 11}, 'paragraphs': ['خاض 3 مباراة']}
        new = q._walk(old, q.fix_ar)
        self.assertEqual(new['intro'], 'بعد لعب 6 مباريات')
        self.assertEqual(new['stats']['points'], 11)
        self.assertEqual(new['paragraphs'], ['خاض 3 مباريات'])


if __name__ == '__main__':
    unittest.main()
