import unittest
from match_titles import report_title


class ConciseReportTitleTests(unittest.TestCase):
    def test_secondary_league_phrase_can_be_omitted_without_truncating_teams(self):
        f = {'fixture': {'id': 123, 'status': {'short': 'FT'}}, 'goals': {'home': 2, 'away': 1}}
        title = report_title(f, 'الهلال', 'الاتحاد', 'اسم بطولة رسمي طويل للغاية لا ينبغي بتر أسماء الفرق بسببه' * 2)
        self.assertLessEqual(len(title), 60)
        self.assertIn('الهلال', title)
        self.assertIn('الاتحاد', title)
        self.assertIn('يفوز', title)

    def test_draw_remains_draw(self):
        f = {'fixture': {'id': 124, 'status': {'short': 'FT'}}, 'goals': {'home': 1, 'away': 1}}
        title = report_title(f, 'الهلال', 'النصر', 'بطولة ' * 30)
        self.assertLessEqual(len(title), 60)
        self.assertIn('تعادل', title)
        self.assertNotIn('يفوز', title)

    def test_names_are_not_silently_cut(self):
        f = {'fixture': {'id': 124, 'status': {'short': 'FT'}}, 'goals': {'home': 1, 'away': 1}}
        with self.assertRaises(ValueError):
            report_title(f, 'اسم فريق كامل طويل جدا ' * 5, 'اسم فريق آخر كامل طويل ' * 5, 'بطولة')


if __name__ == '__main__':
    unittest.main()
