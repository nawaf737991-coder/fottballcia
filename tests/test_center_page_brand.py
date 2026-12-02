import contextlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class CenterPageBrandTests(unittest.TestCase):
    def test_page_uses_new_brand_asset_and_script_version_without_changing_its_url(self):
        source = (ROOT / 'mkpage.py').read_text()
        self.assertIn('match-center-footballcia-v1.jpg', source)
        self.assertIn('alt="مركز المباراة - Footballcia"', source)
        self.assertIn('match.js?v=8', source)
        self.assertIn('endswith("/p/match.html")', source)
        self.assertNotIn('عالم المستديرة', source)
        self.assertIn('https://www.fottballcia.com/p/matches-today.html', source)

    def test_original_center_generator_reuses_the_approved_artwork_exactly(self):
        spec = importlib.util.spec_from_file_location('center_banner_source',ROOT / 'page_banners.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            expected = b'approved-brand-artwork-test'
            (out / 'match-center-footballcia-v1.jpg').write_bytes(expected)
            with patch.object(module,'OUT',str(out)), contextlib.redirect_stdout(io.StringIO()):
                module.banner('مركز المباراة','subtitle','match-center.jpg')
            self.assertEqual((out / 'match-center.jpg').read_bytes(),expected)

    def test_generator_refuses_to_recreate_the_outdated_center_image(self):
        spec = importlib.util.spec_from_file_location('center_banner_missing',ROOT / 'page_banners.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory, patch.object(module,'OUT',directory):
            with self.assertRaises(FileNotFoundError):
                module.banner('مركز المباراة','subtitle','match-center.jpg')


if __name__ == '__main__':
    unittest.main()
