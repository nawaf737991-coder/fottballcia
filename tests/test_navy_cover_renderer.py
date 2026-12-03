"""Offline checks of the owner-approved fixed cover renderer, never publishing."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import article_cover as ac


class NavyCoverSourceTests(unittest.TestCase):
    def test_palette_and_original_assets_are_fixed_in_source(self):
        template = ac.TEMPLATE.read_text()
        for colour in ('#12223D', '#2A4470', '#F2C230', '#E03C31', '#FFFFFF', '#B9C7E0'):
            self.assertIn(colour, template)
        self.assertIn('padding:64px', template)
        self.assertIn('تابع آخر الأخبار والنتائج على Footballcia', template)
        self.assertNotIn('عالم المستديرة', template)
        self.assertIn('fottballcia.com', template)
        self.assertIn('dir="rtl"', template)
        html = ac.build_html('عنوان اختبار', 'الدوري السعودي', 'تحليل', '2026-12-02')
        self.assertIn('2 ديسمبر 2026', html)
        self.assertIn('data:image/png;base64,', html)
        self.assertIn('data:font/ttf;base64,', html)
        self.assertNotIn('src="http', html)
        self.assertNotIn('{{', html)

    def test_title_is_escaped_not_executable_html(self):
        html = ac.build_html('<script>not executable</script> & "عنوان"')
        self.assertIn('&lt;script&gt;not executable&lt;/script&gt;', html)
        self.assertNotIn('<script>not executable', html)

    def test_dates_use_riyadh_and_never_invent_invalid_values(self):
        self.assertEqual(ac.format_date('2026-12-01T23:20:00+03:00'), '1 ديسمبر 2026')
        self.assertEqual(ac.format_date('1 ديسمبر 2026'), '1 ديسمبر 2026')
        for value in ('2026-02-31', 'not a date'):
            with self.assertRaises(ac.CoverError):
                ac.format_date(value)

    def test_empty_title_and_wrong_extension_fail_before_browser(self):
        with self.assertRaises(ac.CoverError):
            ac.build_html('   ')
        with self.assertRaises(ac.CoverError):
            ac.render_cover('/tmp/not-a-jpeg.png', 'اختبار')


class NavyCoverBrowserTests(unittest.TestCase):
    def test_actual_offline_jpegs_fit_two_lines_and_preserve_original_logo(self):
        logo = ac.ROOT / 'img/pages/logo-f.png'
        before = hashlib.sha256(logo.read_bytes()).hexdigest()
        cases = [
            ('رحيل جيسون ويلكوكس\nعن مانشستر يونايتد', 'خبر عاجل'),
            ('هل انتهى عصر «الكبار الستة»\nفي الدوري الإنجليزي؟', 'تحليل'),
            ('أرسنال يواصل سباق الصدارة بعد قمة مثيرة ' * 15, 'نتيجة مباراة'),
            ('اختبار' * 70, 'انتقالات'),
        ]
        with tempfile.TemporaryDirectory() as directory:
            for i, (title, category) in enumerate(cases):
                with self.subTest(category=category):
                    path = Path(directory) / f'{i}.jpg'
                    ac.render_cover(path, title, 'الدوري الإنجليزي الممتاز', category, '2026-12-02')
                    self.assertLess(path.stat().st_size, 150000)
                    with Image.open(path) as image:
                        self.assertEqual(image.format, 'JPEG')
                        self.assertEqual(image.size, (1200, 675))
                        metadata = json.loads(image.info['comment'])
                    self.assertEqual(metadata['template'], 'navy-v1')
                    self.assertEqual(metadata['date'], '2 ديسمبر 2026')
                    self.assertEqual(metadata['category'], category)
                    self.assertLessEqual(metadata['lines'], 2)
                    if i >= 2:
                        self.assertTrue(metadata['shortened'])
                        self.assertTrue(metadata['headline'].endswith('…'))
        self.assertEqual(hashlib.sha256(logo.read_bytes()).hexdigest(), before)

    def test_browser_failure_does_not_reuse_or_replace_existing_cover(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'existing.jpg'
            path.write_bytes(b'old image sentinel')
            with patch.object(ac, '_launch_browser', side_effect=ac.CoverError('browser unavailable')):
                with self.assertRaises(ac.CoverError):
                    ac.render_cover(path, 'عنوان اختبار')
            self.assertEqual(path.read_bytes(), b'old image sentinel')
            self.assertEqual(list(Path(directory).glob('.navy-cover-*')), [])


if __name__ == '__main__':
    unittest.main()
