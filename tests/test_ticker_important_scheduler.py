"""Native ticker must dispatch the additive important DRAFT worker as well."""
from pathlib import Path
import re
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ImportantTickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / '.github/workflows/ticker.yml').read_text()

    def test_initial_important_draft_scan_is_present(self):
        startup = self.source.split('while [', 1)[0]
        self.assertIn('fire important-previews.yml -f dry=0', startup)
        self.assertIn('fire seo.yml -f mode=reports', startup)

    def test_same_ten_minute_slots_as_existing_preview_cron(self):
        self.assertIn('[ $((m % 10)) -eq 6 ] && fire important-previews.yml -f dry=0', self.source)
        slots = [m for m in range(60) if m % 10 == 6]
        self.assertEqual(slots, [6, 16, 26, 36, 46, 56])
        preview = (ROOT / '.github/workflows/important-previews.yml').read_text()
        self.assertIn('6,16,26,36,46,56 * * * *', preview)
        self.assertIn("SEO_DRAFT: '1'", preview)

    def test_all_existing_dispatches_and_intervals_preserved(self):
        lines = [
            '[ $((m % 10)) -eq 0 ] && fire site.yml',
            '{ [ $m -eq 7 ] || [ $m -eq 37 ]; } && fire matches-page.yml',
            '{ [ $m -eq 47 ] || [ $m -eq 17 ]; } && fire previews.yml',
            '[ $m -eq 17 ] && fire seo.yml',
            '[ $((m % 5)) -eq 0 ] && fire seo.yml -f mode=reports',
            '{ [ $m -eq 27 ] || [ $m -eq 57 ]; } && fire match-pages.yml',
        ]
        for line in lines:
            with self.subTest(line=line):
                self.assertIn(line, self.source)
        self.assertIn('sleep 20', self.source)
        self.assertIn('group: ticker', self.source)
        self.assertIn('cancel-in-progress: false', self.source)
        self.assertIn('run: gh workflow run ticker.yml', self.source)

    def test_scheduler_shell_is_syntactically_valid_without_execution(self):
        block = self.source.split('      - name: Loop\n        run: |\n', 1)[1]
        block = block.split('      - name: Restart myself', 1)[0]
        shell = '\n'.join(line[10:] if line.startswith('          ') else line for line in block.splitlines())
        result = subprocess.run(['bash', '-n'], input=shell, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_no_new_blogger_or_public_social_write_from_ticker(self):
        self.assertNotIn('isDraft=false', self.source)
        self.assertNotIn('blogger.com', self.source)
        self.assertNotIn('SEO_DRAFT: \'0\'', self.source)
        self.assertNotRegex(self.source, r'fire .*?(?:x-post|tiktok-publish)')


if __name__ == '__main__':
    unittest.main()
