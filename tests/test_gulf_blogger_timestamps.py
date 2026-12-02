import unittest
from gulf_content import digest, signature


class BloggerTimestampPrecisionTests(unittest.TestCase):
    def record(self, published):
        return dict(id='852293650741452676', url='https://www.fottballcia.com/p/saudi-league-tv-thmanyah.html',
                    title='saudi league tv thmanyah', content='<section data-gulf-key="thmanyah-guide">verified</section>',
                    labels=None, status='LIVE', published=published)

    def test_insert_seconds_and_get_milliseconds_are_same_resource(self):
        self.assertEqual(signature(self.record('2026-12-02T03:24:12+03:00')),
                         signature(self.record('2026-12-02T03:24:12.763+03:00')))

    def test_equivalent_utc_and_riyadh_instants_match(self):
        self.assertEqual(signature(self.record('2026-12-02T00:24:12.763Z')),
                         signature(self.record('2026-12-02T03:24:12+03:00')))

    def test_initial_pending_state_hash_remains_compatible(self):
        initial = self.record('2026-12-02T03:24:12+03:00')
        self.assertEqual(digest(initial), signature(self.record('2026-12-02T03:24:12.763+03:00')))

    def test_actual_date_content_title_and_url_edits_still_block(self):
        before = self.record('2026-12-02T03:24:12+03:00')
        for field, value in [('published','2026-12-02T03:24:13.763+03:00'),
                             ('content','edited'),('title','edited'),('url','https://www.fottballcia.com/p/another.html')]:
            with self.subTest(field=field):
                changed = dict(before, **{field:value})
                self.assertNotEqual(signature(before), signature(changed))


if __name__ == '__main__':
    unittest.main()
