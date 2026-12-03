"""Owner-approved v24 name-only rebrand; offline, without Blogger writes."""
import hashlib
import json
from pathlib import Path
import re
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / 'themes/Footballcia_Theme.xml'
H = '{http://www.w3.org/1999/xhtml}'
B = '{http://www.google.com/2005/gml/b}'
HOME_TITLE = 'Footballcia | فوتبولسيا'
DESCRIPTION = 'Footballcia — تحليلات ومقالات كرة القدم السعودية والعالمية برؤية مختلفة.'
# Fingerprints taken BEFORE the rename, not regenerated from the candidate.
URLS_SHA256 = '42deb072ac6a5411f392099df2bcae2f0e214b6684a52f27d09b514c480e2079'
SETTINGS_SHA256 = '963ab4ba1d6fd7420c88c18416329bb65132257e39fde53b4fe36ba6845113ce'
# v25 request authorizes ONLY competition-name/eligibility mapping changes.
# test_egypt_africa_display also pins every byte outside those two declarations.
RUNTIME_SCRIPTS_SHA256 = '388ac02643981bce66ad194d3056f8005f6d3bbe425b5d521a67880218703356'


def digest(parts):
    return hashlib.sha256('\n'.join(parts).encode()).hexdigest()


def prior_identity_baseline(text):
    """Undo exact approved Dec-3 strings, never mask a widget/layout/JS region.

    Existing fingerprints still detect every unrelated byte change. Exact counts
    also prevent duplicate legal links or accidental broad identity rewrites.
    """
    replacements = [
        ('<title>' + HOME_TITLE + '</title>',
         '<title>Footballcia | مباريات اليوم ونتائج مباشرة وأخبار الكورة</title>'),
        ('"alternateName":["فوتبولسيا","fottballcia.com"]',
         '"alternateName":["Footballcia","fottballcia.com"]'),
        ("<p class='fc-footer-about'>" + DESCRIPTION + '</p>',
         "<p class='fc-footer-about'>موقع رياضي عربي لمتابعة نتائج المباريات المباشرة وترتيب الدوريات وأخبار وتقارير كرة القدم.</p>"),
        ("                <a href='https://www.fottballcia.com/p/terms-of-use.html'>شروط الاستخدام</a>\n", ''),
        ("                <a href='https://www.fottballcia.com/p/disclaimer.html'>إخلاء المسؤولية</a>\n", ''),
    ]
    for current, previous in replacements:
        if text.count(current) != 1:
            raise AssertionError('Approved theme identity/footer string missing or duplicated: ' + current)
        text = text.replace(current, previous, 1)
    return text


class ThemeBrandNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = THEME.read_text(encoding='utf-8')
        cls.tree = ET.fromstring(cls.text)

    def test_exact_homepage_title_and_nonhome_suffix(self):
        self.assertIn("<b:if cond='data:view.isHomepage'><title>" + HOME_TITLE + '</title>', self.text)
        self.assertIn('<title><data:view.title.escaped/> | Footballcia</title>', self.text)

    def test_no_legacy_brand_text_or_misspelled_english_name(self):
        for old in ['عالم المستديرة', 'عالم المستديره', 'Fottballcia', 'FOTTBALLCIA']:
            self.assertNotIn(old, self.text)
        self.assertIn("<p class='fc-footer-about'>" + DESCRIPTION + '</p>', self.text)
        self.assertNotIn('Footballcia  |  Footballcia', self.text)

    def test_site_name_and_schema_names_are_correct(self):
        site_names = [n for n in self.tree.iter(H+'meta') if n.get('property') == 'og:site_name']
        self.assertEqual(len(site_names), 1)
        self.assertEqual(site_names[0].get('content'), 'Footballcia')
        schemas = [json.loads(n.text) for n in self.tree.iter(H+'script')
                   if n.get('type') == 'application/ld+json' and n.text]
        identities = [s for s in schemas if s.get('@type') in ['WebSite', 'Organization']]
        self.assertEqual(len(identities), 2)
        self.assertTrue(all(s['name'] == 'Footballcia' for s in identities))

    def test_visible_names_and_logo_alt_without_changing_the_image(self):
        self.assertIn('content: "Footballcia";', self.text)
        self.assertIn('content:"Footballcia"', self.text)
        self.assertIn("<div class='fc-footer-brand'>Footballcia</div>", self.text)
        self.assertIn("<h1 class='fc-sr-only'>أخبار كرة القدم - Footballcia</h1>", self.text)
        header = next(w for w in self.tree.iter(B+'widget') if w.get('id') == 'Header1')
        image = next(i for i in header.iter(H+'img'))
        self.assertEqual(image.get('alt'), 'Footballcia')
        self.assertEqual(image.get('src'), 'https://nawaf737991-coder.github.io/fottballcia/img/pages/logo-f.png')
        self.assertEqual((image.get('height'), image.get('width')), ('1024', '1024'))

    def test_every_existing_url_is_unchanged_including_domain_and_about(self):
        urls = re.findall(r'https?://[^\s\"\'<>]+', prior_identity_baseline(self.text))
        self.assertEqual(len(urls), 74)
        self.assertEqual(digest(urls), URLS_SHA256)
        self.assertIn('https://www.fottballcia.com/p/blog-page_29.html', self.text)
        self.assertNotIn('https://www.footballcia.com', self.text)

    def test_all_widget_settings_remain_byte_identical(self):
        settings = re.findall(r'<b:widget-settings>[\s\S]*?</b:widget-settings>', self.text)
        self.assertEqual(digest(settings), SETTINGS_SHA256)

    def test_all_non_schema_javascript_remains_byte_identical(self):
        scripts = [n.text or '' for n in self.tree.iter(H+'script')
                   if n.get('type') != 'application/ld+json']
        self.assertEqual(len(scripts), 16)
        self.assertEqual(digest(scripts), RUNTIME_SCRIPTS_SHA256)

    def test_blogger_favicon_is_inherited_without_forcing_a_replacement(self):
        includes = [n for n in self.tree.iter(B+'include') if n.get('name') == 'all-head-content']
        self.assertEqual(len(includes), 1)
        icons = [n for n in self.tree.iter(H+'link') if 'icon' in n.get('rel', '').lower()]
        self.assertEqual(icons, [])


if __name__ == '__main__':
    unittest.main()
