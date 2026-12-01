"""Homepage-only presentation invariants; no network and no Blogger writes."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from update_homepage_layout import TARGET, DESCRIPTION, apply_layout
H = '{http://www.w3.org/1999/xhtml}'
B = '{http://www.google.com/2005/gml/b}'


class HomepageLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = TARGET.read_text(encoding='utf-8')
        cls.tree = ET.fromstring(cls.text)
        cls.home = next(e for e in cls.tree.iter(H+'div') if e.get('id') == 'fb-home')

    def test_xml_and_idempotent_patcher(self):
        self.assertEqual(apply_layout(self.text), self.text)

    def test_lead_then_ticker_with_no_repeated_hero(self):
        children = [e for e in self.home if e.tag != H+'h1']
        self.assertEqual([e.get('id') for e in children[:3]], ['sec-articles','fb-ticker','sec-matches'])
        self.assertFalse(any('hero' in e.get('class','').split() for e in self.home.iter()))
        self.assertNotIn('المباريات والأخبار الرياضية', ET.tostring(self.home, encoding='unicode'))

    def test_home_has_one_h1_and_feature_title_is_unclamped(self):
        self.assertEqual(len(list(self.home.iter(H+'h1'))), 1)
        self.assertIn('h("h2", { text: p.title })', self.text)
        rule = re.search(r'#fb-home \.lead-story h2\{([^}]+)', self.text).group(1)
        self.assertNotIn('line-clamp', rule)
        self.assertNotIn('text-overflow', rule)

    def test_lead_has_real_eager_image_and_clickable_article_link(self):
        fn = self.text.split('function renderFeatured(p) {',1)[1].split('function renderArticles',1)[0]
        self.assertIn('src: p.img', fn)
        self.assertIn('loading: "eager"', fn)
        self.assertIn('fetchpriority: "high"', fn)
        self.assertIn('alt: p.title', fn)
        self.assertIn('class: "lead-story", href: p.url', fn)
        self.assertNotIn('imp-list', self.text.split('function loadPosts()',1)[1])

    def test_compact_description_home_only_with_original_else(self):
        header = next(e for e in self.tree.iter(B+'widget') if e.get('id') == 'Header1')
        desc = next(e for e in header.iter(B+'includable') if e.get('id') == 'description')
        condition = desc.find(B+'if')
        self.assertEqual(condition.get('cond'), 'data:view.isHomepage')
        self.assertIn(DESCRIPTION, ''.join(condition.itertext()))
        self.assertIsNotNone(condition.find(B+'else'))
        self.assertIsNotNone(condition.find('.//{http://www.google.com/2005/gml/data}this.description'))

    def test_logo_dimensions_name_and_header_controls_remain(self):
        self.assertIn("height='1024' src='https://nawaf737991-coder.github.io/fottballcia/img/pages/logo-f.png' width='1024'", self.text)
        self.assertIn('content: "عالم المستديرة  |  FOTTBALLCIA"', self.text)
        self.assertIn('.centered-top-container .hamburger-menu,.centered-top-container .search .search-expand .flat-icon-button', self.text)
        css = self.text.split('/* Footballcia homepage layout v20 */',1)[1].split('/* End Footballcia homepage layout v20 */',1)[0]
        self.assertNotIn('header-image-wrapper', css)
        self.assertNotIn('hamburger', css)
        self.assertNotIn('.search', css)

    def test_existing_navigation_and_tools_remain(self):
        ids = {e.get('id') for e in self.home.iter()}
        for id_ in ['sec-days','sec-day','fb-search','sec-standings','sec-scorers','sec-results','fb-match-modal']:
            self.assertIn(id_, ids)
        self.assertIn('/p/match.html?id=', self.text)

    def test_home_javascript_has_valid_node_syntax(self):
        js = next(e.text for e in self.tree.iter(H+'script') if e.text and 'var box = document.getElementById("fb-home")' in e.text)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'home.js'
            path.write_text(js)
            r = subprocess.run(['node','--check',str(path)], text=True, capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
