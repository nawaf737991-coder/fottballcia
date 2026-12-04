"""Offline deterministic SPL tests; no model, Blogger, browser or network."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import time
import unittest
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import saudi_official_news as spl
from editorial_news_coverage import CoverageAudit

NOW = datetime(2026, 12, 4, 17, 20, tzinfo=timezone.utc)
URL = spl.SOURCE + "/official-al-nassr-update"
TITLE = "Al Nassr confirm injury update in Saudi Pro League"
BODY = "Al Nassr announced an injury update for their Saudi Pro League squad. " * 12


def detail(date="2026-12-04T11:00:12.489Z", title=TITLE, body=BODY, kind="NewsArticle"):
    data = {"@type": kind, "headline": title}
    if date is not None:
        data["datePublished"] = date
    return ('<script type="application/ld+json">' + json.dumps([data]) + '</script>'
            '<h1>' + title + '</h1><div class="markdown-story-part"><div class="html-content">'
            '<p>' + body + '</p></div></div><footer><p>Unrelated footer</p></footer>')


def listing(*urls):
    return ''.join('<a aria-label="news - update - 04/12/2026" href="' + u + '">News</a>' for u in urls)


class SaudiOfficialNewsTests(unittest.TestCase):
    def run_collect(self, pages=None, **kw):
        calls = []
        pages = pages or {spl.SOURCE: listing(URL), URL: detail()}
        def fetch(url, timeout):
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 20)
            calls.append(url)
            value = pages[url]
            if isinstance(value, Exception):
                raise value
            return value
        result = spl.supplement_feeds(fetch_article=fetch, now=kw.pop('now', NOW),
                                      score=lambda t, b: 3, **kw)
        return result, calls

    def test_exact_host_and_news_detail_only(self):
        self.assertTrue(spl.article_url(URL))
        self.assertTrue(spl.article_url('https://www.spl.com.sa/ar/news/12345'))
        for url in ['https://spl.com.sa/en/news/123', 'https://www.spl.com.sa.evil/en/news/123',
                    'https://evil@www.spl.com.sa/en/news/123', 'http://www.spl.com.sa/en/news/123',
                    spl.SOURCE, spl.SOURCE + '/index', spl.SOURCE + '/x?url=evil',
                    'https://www.spl.com.sa/en/fixtures/123', spl.SOURCE + '/x/fixtures']:
            with self.subTest(url=url):
                self.assertFalse(spl.article_url(url))

    def test_verified_title_body_date_and_footer_exclusion(self):
        article = spl.parse_article(URL, detail(), NOW)
        self.assertEqual(article['title'], TITLE)
        self.assertEqual(article['published_at'], '2026-12-04T11:00:12.489Z')
        self.assertIn('Al-Nassr', article['clubs'])
        self.assertNotIn('Unrelated footer', article['body'])

    def test_date_boundaries(self):
        for delta, allowed in [(timedelta(hours=48), True), (timedelta(hours=48, microseconds=1), False),
                               (timedelta(0), True), (-timedelta(microseconds=1), False)]:
            html = detail((NOW - delta).isoformat())
            if allowed:
                self.assertTrue(spl.parse_article(URL, html, NOW))
            else:
                with self.assertRaises(ValueError):
                    spl.parse_article(URL, html, NOW)

    def test_unknown_naive_and_modified_only_dates_rejected(self):
        for date in [None, '', 'unknown', '2026-12-04', '2026-12-04T11:00:00']:
            with self.subTest(date=date), self.assertRaises(ValueError):
                spl.parse_article(URL, detail(date), NOW)
        html = detail(None).replace('"headline":', '"dateModified": "2026-12-04T11:00:00Z", "headline":')
        with self.assertRaises(ValueError):
            spl.parse_article(URL, html, NOW)

    def test_fixture_structure_and_short_body_rejected(self):
        for html in [detail(kind='SportsEvent'), detail(body='Short'), detail().replace('<h1>', '<h2>').replace('</h1>', '</h2>')]:
            with self.assertRaises(ValueError):
                spl.parse_article(URL, html, NOW)

    def test_non_curated_clubs_not_added(self):
        with self.assertRaisesRegex(ValueError, 'no_curated_saudi_club'):
            spl.parse_article(URL, detail(title='Al Riyadh update', body='Al Riyadh squad news. ' * 40), NOW)

    def test_dedup_network_and_reusable_full_body(self):
        result, calls = self.run_collect({spl.SOURCE: listing(URL, URL), URL: detail()})
        self.assertEqual(calls.count(spl.SOURCE), 1)
        self.assertEqual(calls.count(URL), 1)
        self.assertEqual(len(result['candidates']), 1)
        self.assertEqual(len(result['candidates'][0]), 5)
        self.assertEqual(result['source_text'][URL], result['candidates'][0][4])
        self.assertEqual(result['health']['status'], 'ok')

    def test_audit_health_and_published_date(self):
        state = {}
        audit = CoverageAudit(state, now=NOW)
        result, _ = self.run_collect(coverage=audit, important=lambda t, b: True)
        row = result['candidates'][0]
        self.assertEqual(audit.day['candidates'][row[2]]['published_at'], '2026-12-04T11:00:12.489Z')
        self.assertTrue(audit.day['candidates'][row[2]]['important'])
        self.assertEqual(audit.run['feeds_checked'], 1)
        self.assertEqual(audit.day['feeds'][spl.SOURCE]['status'], 'ok')

    def test_listing_failure_visible_and_no_retry(self):
        result, calls = self.run_collect({spl.SOURCE: HTTPError(spl.SOURCE, 403, 'Forbidden', {}, None)})
        self.assertEqual(calls, [spl.SOURCE])
        self.assertEqual(result['health']['status'], 'failed')
        self.assertEqual(result['health']['errors'][0]['http_status'], 403)
        self.assertIn('not absence', result['health']['limitation'])
        self.assertFalse(result['candidates'])

    def test_missing_links_is_failure_not_silent_success(self):
        result, _ = self.run_collect({spl.SOURCE: '<html>unavailable</html>'})
        self.assertEqual(result['health']['status'], 'failed')
        self.assertIn('no_valid_article_links', result['health']['errors'][0]['error'])

    def test_one_detail_failure_does_not_drop_other_articles(self):
        bad = spl.SOURCE + '/broken'
        result, _ = self.run_collect({spl.SOURCE: listing(URL, bad), URL: detail(), bad: RuntimeError('detail_error')})
        self.assertEqual(len(result['candidates']), 1)
        self.assertEqual(result['health']['status'], 'partial')
        self.assertEqual(result['health']['errors'][0]['url'], bad)

    def test_stale_article_observation_not_absence(self):
        result, _ = self.run_collect({spl.SOURCE: listing(URL), URL: detail('2026-11-30T10:00:00Z')})
        self.assertFalse(result['candidates'])
        self.assertEqual(result['health']['errors'][0]['error'], 'stale_publication')
        self.assertIn('not absence', result['health']['limitation'])

    def test_zero_budget_and_slow_transport_return_bounded(self):
        calls = []
        def slow(url, timeout):
            calls.append(url)
            time.sleep(.15)
            return listing(URL)
        start = time.monotonic()
        result = spl.supplement_feeds(fetch_article=slow, now=NOW, score=lambda t, b: 3, budget_seconds=.02)
        self.assertLess(time.monotonic() - start, .12)
        self.assertEqual(result['health']['status'], 'failed')
        result = spl.supplement_feeds(fetch_article=slow, now=NOW, score=lambda t, b: 3, budget_seconds=0)
        self.assertFalse(result['candidates'])

    def test_naive_now_rejected(self):
        with self.assertRaises(ValueError):
            self.run_collect(now=datetime(2026, 12, 4))


if __name__ == '__main__':
    unittest.main()
