"""Offline v24 sidebar hub guards; no network, Blogger writes or backup dependency."""
from io import BytesIO
import hashlib
from pathlib import Path
import re
import unittest
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from test_theme_brand_name import prior_identity_baseline

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / "themes" / "Footballcia_Theme.xml"
B = "{http://www.google.com/2005/gml/b}"
H = "{http://www.w3.org/1999/xhtml}"
WIDGET_PATTERN = rb"<b:widget\b[^>]*\bid='%s'[^>]*>.*?</b:widget>"
INTRO = "الأخبار والنتائج في مكان واحد"
LINKS = [
    ("https://www.fottballcia.com/p/matches-today.html", "مباريات اليوم"),
    ("https://www.fottballcia.com/search/label/أخبار%20مهمة", "أهم الأخبار"),
    ("https://www.fottballcia.com/p/saudi-league-table.html", "ترتيب الدوري السعودي"),
    ("https://www.fottballcia.com/p/champions-league-table.html", "ترتيب دوري الأبطال"),
]
# Header remains the approved v24 identity. The owner-authorized v25 Egypt/Africa
# competition maps deliberately change the outside-Image1 fingerprint only.
# test_egypt_africa_display also pins every byte outside those two maps to v24.
HEADER1_V24_SHA256 = "389d194217ce156a40f9e25203779832a85039760c5194c0e950f49387035ee9"
OUTSIDE_IMAGE1_V25_SHA256 = "ddbda5354a80aa9bbe6eff742fcdcbd9054d093ebceeb6672a01a9ecc9947ad8"


class SidebarHubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = THEME.read_bytes()
        cls.tree = ET.fromstring(cls.raw)
        widgets = [w for w in cls.tree.iter(B + "widget") if w.get("id") == "Image1"]
        if len(widgets) != 1:
            raise AssertionError("Expected exactly one existing Image1 widget")
        cls.widget = widgets[0]
        cls.content = cls.widget.find(B + "includable[@id='content']")
        if cls.content is None:
            raise AssertionError("Image1 must override its own content includable")
        cls.widget_raw = re.search(WIDGET_PATTERN % b"Image1", cls.raw, re.S).group()
        cls.styles = [s.text or "" for s in cls.widget.iter(H + "style")]
        cls.css = "\n".join(cls.styles)

    def rule(self, selector):
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", self.css):
            if selector in [part.strip() for part in selectors.split(",")]:
                return body
        self.fail("Missing scoped CSS rule: " + selector)

    def test_xml_is_well_formed_and_http_namespaces_preserved(self):
        self.assertEqual(self.tree.tag, H + "html")
        namespaces = dict(value for event, value in ET.iterparse(BytesIO(self.raw), events=["start-ns"]))
        self.assertEqual(namespaces["b"], "http://www.google.com/2005/gml/b")
        self.assertEqual(namespaces["data"], "http://www.google.com/2005/gml/data")
        self.assertEqual(namespaces["expr"], "http://www.google.com/2005/gml/expr")
        self.assertEqual(namespaces[""], "http://www.w3.org/1999/xhtml")

    def test_existing_widget_identity_title_and_main_are_preserved(self):
        self.assertEqual(self.widget.attrib, {
            "id": "Image1", "locked": "false", "title": "Footballcia",
            "type": "Image", "visible": "true",
        })
        main = self.widget.find(B + "includable[@id='main']")
        includes = [n.get("name") for n in main.iter(B + "include")]
        self.assertEqual(includes, ["widget-title", "content", "shrinkToFitStyle"])
        self.assertNotIn("super.content", self.widget_raw.decode())

    def test_four_real_https_links_have_correct_arabic_labels(self):
        links = list(self.content.iter(H + "a"))
        self.assertEqual(len(links), 4)
        actual = []
        for link in links:
            label = link.find(H + "span[@class='fc-sidebar-hub-label']")
            self.assertIsNotNone(label)
            actual.append((link.get("href"), label.text))
            parsed = urlsplit(link.get("href"))
            self.assertEqual(parsed.scheme, "https")
            self.assertEqual(parsed.netloc, "www.fottballcia.com")
            self.assertNotIn("target", link.attrib)
            self.assertEqual(link.find(H + "span[@class='fc-sidebar-hub-arrow']").get("aria-hidden"), "true")
        self.assertEqual(actual, LINKS)

    def test_image_widget_keeps_valid_legacy_settings_for_blogger_restore(self):
        settings = {s.get("name"): s.text for s in self.widget.iter(B + "widget-setting")}
        self.assertEqual(settings["displayUrl"], "https://upload.wikimedia.org/wikipedia/commons/thumb/d/da/Chelsea_on_Tour_-_Barcelona_311006.jpg/500px-Chelsea_on_Tour_-_Barcelona_311006.jpg")
        self.assertEqual(settings["displayHeight"], "233")
        self.assertEqual(settings["displayWidth"], "311")
        self.assertEqual(settings["sectionWidth"], "311")
        self.assertEqual(settings["shrinkToFit"], "true")
        # These retained settings satisfy the existing Image widget schema only;
        # our content includable does not render its source/caption/link at all.
        self.assertEqual(settings["caption"], "متعة كرة القدم")

    def test_no_images_scripts_remote_assets_or_api_calls_in_image1(self):
        for tag in ["img", "picture", "source", "script", "iframe", "video", "audio", "object", "embed", "link"]:
            self.assertEqual(list(self.widget.iter(H + tag)), [], tag)
        for node in self.widget.iter():
            self.assertFalse(any(key.split("}")[-1] in {"src", "srcset", "poster"} for key in node.attrib))
        source = ET.tostring(self.content, encoding="unicode").lower()
        for token in ["wikimedia", "unsplash", "chelsea", "stadium", "sourceurl", "url(", "@import", "fetch(", "xmlhttprequest", "<script"]:
            self.assertNotIn(token, source)
        self.assertNotIn("متعة كرة القدم", source)

    def test_all_css_selectors_are_scoped_to_image1(self):
        self.assertTrue(self.styles)
        for css in self.styles:
            self.assertNotIn("@", css)
            rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
            self.assertTrue(rules)
            for selectors, _body in rules:
                for selector in selectors.split(","):
                    self.assertTrue(selector.strip().startswith("#Image1 "), selector)
        self.assertTrue(list(self.content.iter(H + "style")))

    def test_touch_targets_and_visible_keyboard_focus(self):
        link = self.rule("#Image1 .fc-sidebar-hub-link")
        height = re.search(r"min-height\s*:\s*(\d+)px", link)
        self.assertIsNotNone(height)
        self.assertGreaterEqual(int(height.group(1)), 44)
        self.assertIn("width:100%", link)
        focus = self.rule("#Image1 .fc-sidebar-hub-link:focus")
        self.assertIn("outline:3px solid #e8b933", focus)
        self.assertIn("outline-offset:2px", focus)
        self.assertNotIn("outline:none", self.css)

    def test_rtl_responsive_card_and_accessible_navigation(self):
        card = self.content.find(H + "div[@class='widget-content fc-sidebar-hub']")
        self.assertIsNotNone(card)
        self.assertEqual(card.get("dir"), "rtl")
        self.assertEqual(card.find(H + "p").text, INTRO)
        nav = card.find(H + "nav")
        self.assertEqual(nav.get("aria-label"), "اختصارات Footballcia")
        self.assertIn("grid-template-columns:minmax(0,1fr)", self.rule("#Image1 .fc-sidebar-hub-links"))
        card_rule = self.rule("#Image1 .fc-sidebar-hub")
        for declaration in ["box-sizing:border-box", "max-width:100%", "min-width:0", "direction:rtl"]:
            self.assertIn(declaration, card_rule)
        link = self.rule("#Image1 .fc-sidebar-hub-link")
        self.assertIn("box-sizing:border-box", link)
        self.assertIn("min-width:0", link)
        self.assertIn("white-space:normal", link)
        self.assertIn("overflow-wrap:anywhere", self.rule("#Image1 .fc-sidebar-hub-label"))
        self.assertNotIn("white-space:nowrap", self.css)

    def test_entire_header1_is_byte_identical_to_approved_v24(self):
        header = re.search(WIDGET_PATTERN % b"Header1", self.raw, re.S).group()
        self.assertEqual(hashlib.sha256(header).hexdigest(), HEADER1_V24_SHA256)

    def test_every_byte_outside_image1_is_unchanged(self):
        baseline = prior_identity_baseline(self.raw.decode()).encode()
        masked, count = re.subn(WIDGET_PATTERN % b"Image1", b"<!-- Image1 -->", baseline, flags=re.S)
        self.assertEqual(count, 1)
        self.assertEqual(hashlib.sha256(masked).hexdigest(), OUTSIDE_IMAGE1_V25_SHA256)


if __name__ == "__main__":
    unittest.main()
