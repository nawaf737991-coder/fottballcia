"""Canonical Blogger branding checks; no network or Blogger changes."""
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from update_theme_logo import LOGO_URL, OLD_LOGO_ID, TARGET, apply_logo

B = "{http://www.google.com/2005/gml/b}"
H = "{http://www.w3.org/1999/xhtml}"


class BrandingTests(unittest.TestCase):
    def setUp(self):
        self.text = TARGET.read_text(encoding="utf-8")
        self.tree = ET.fromstring(self.text)
        self.header = next(w for w in self.tree.iter(B + "widget") if w.get("id") == "Header1")

    def test_canonical_header_setting_is_existing_f_logo(self):
        settings = {s.get("name"): s.text for s in self.header.iter(B + "widget-setting")}
        self.assertEqual(settings["displayUrl"], LOGO_URL)
        self.assertEqual(settings["useImage"], "true")
        self.assertTrue((ROOT / "img/pages/logo-f.png").is_file())

    def test_rendered_header_uses_pinned_f_not_stale_widget_fallback(self):
        renderer = next(x for x in self.header.iter(B + "includable") if x.get("id") == "image")
        imgs = list(renderer.iter(H + "img"))
        self.assertEqual(len(imgs), 1)
        self.assertEqual(imgs[0].get("src"), LOGO_URL)
        self.assertNotIn("super.image", ET.tostring(renderer, encoding="unicode"))

    def test_old_globe_url_is_not_in_maintained_theme(self):
        self.assertNotIn(OLD_LOGO_ID, self.text)

    def test_sync_is_idempotent(self):
        self.assertEqual(apply_logo(self.text), self.text)

    def test_header_wrapper_and_description_preserved(self):
        self.assertIn("class='header-image-wrapper'", self.text)
        self.assertIsNotNone(self.header.find(".//" + B + "includable[@id='description']"))
        self.assertIn("#header .header-image-wrapper", self.text)


if __name__ == "__main__":
    unittest.main()
