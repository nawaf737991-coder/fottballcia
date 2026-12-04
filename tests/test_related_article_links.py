"""Offline regressions for contextual related links and the real editorial guard.

The existing synthetic Arabic fixtures are counters, not publishable journalism.
Only the private transport is mocked; related_links, wrap_article, news/report
loops and editorial validation remain real. No network or Blogger write occurs.
"""
from contextlib import ExitStack
import copy
import html
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import seo_poster as seo
import editorial_policy as policy
import test_adsense_draft_generation as fixtures

FIRST = "/2026/12/first.html"
SECOND = "/2026/11/second.html"
THIRD = "/2026/10/third.html"
ROWS = [
    {"title": "قراءة أولى", "url": "http://fottballcia.com" + FIRST},
    {"title": "قراءة ثانية", "url": "https://www.fottballcia.com" + SECOND},
    {"title": "قراءة ثالثة", "url": "https://fottballcia.com" + THIRD},
]


class OfflineCase(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(seo.sb, "_http", side_effect=AssertionError("No real network")))
        self.stack.enter_context(patch.object(seo.urllib.request, "urlopen", side_effect=AssertionError("No real network")))
        self.stack.enter_context(patch.dict(os.environ, {
            "BLOGGER_BLOG_ID": "offline-related-links", "REPORT_DRY": "0",
            "FORCE_URLS": "", "MAX_NEWS": "1", "SEO_DRAFT": "0"}))
        self.stack.enter_context(patch.object(seo, "DRY", False))
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.object(policy, "_ledger_path", return_value=Path(directory) / "ledger.json"))
        self.stack.enter_context(patch.object(policy, "_now", return_value=fixtures.NOW))
        self.response = {"items": copy.deepcopy(ROWS)}
        self.get_error = None
        self.calls = []
        self.writes = []
        self.transport = self.stack.enter_context(patch.object(seo.sb, "_blogger_request", side_effect=self.request))

    def request(self, path, method="GET", data=None, **params):
        self.calls.append((path, method, copy.deepcopy(data), params))
        self.assertEqual(path.rstrip("/"), "/posts")
        if method == "GET":
            if "labels" in params:
                if self.get_error:
                    raise self.get_error
                return copy.deepcopy(self.response)
            return {"items": []}  # Offline reconciliation: no existing drafts.
        self.assertEqual(method, "POST")
        self.assertEqual(data["status"], "DRAFT")
        self.assertEqual(params["isDraft"], "true")
        policy.validate_article(data)
        self.writes.append(copy.deepcopy(data))
        return {"id": "offline-draft", "status": "DRAFT"}

    def wrap(self, count=650):
        body = "<h2>قراءة للاختبار</h2><p>" + fixtures.words(count) + "</p>"
        return seo.wrap_article("قراءة أداء الفريق", "وصف قصير للاختبار", "", body, "تحليل")

    def payload(self, body):
        return {"title": "قراءة أداء الفريق", "content": body, "labels": fixtures.LABELS}

    def related_gets(self):
        return [call for call in self.calls if call[1] == "GET" and "labels" in call[3]]


class RelatedLinksTests(OfflineCase):
    def test_contextual_paragraph_keeps_live_api_label_order_and_limit(self):
        result = seo.related_links("الدوري الإنجليزي", limit=2)
        self.assertEqual(result, '<h2>اقرأ أيضًا</h2><p>للمزيد من القراءة في هذا التصنيف: '
                         '<a href="https://www.fottballcia.com' + FIRST + '">قراءة أولى</a>، '
                         '<a href="https://www.fottballcia.com' + SECOND + '">قراءة ثانية</a>.</p>')
        self.assertNotIn("<ul", result)
        self.assertNotIn("<li", result)
        self.assertEqual(self.related_gets(), [("/posts", "GET", None, {
            "maxResults": 4, "labels": "الدوري الإنجليزي", "fetchBodies": "false",
            "status": "live", "orderBy": "published"})])
        self.assertEqual(self.writes, [])

    def test_default_limit_remains_three_actual_articles(self):
        self.response["items"].append({"title": "قراءة رابعة", "url": "https://fottballcia.com/2026/09/fourth.html"})
        links = policy._Article(seo.related_links("تحليل")).links
        self.assertEqual(links, [seo.SITE_URL.rstrip("/") + path for path in (FIRST, SECOND, THIRD)])
        self.assertEqual(self.related_gets()[0][3]["maxResults"], 5)

    def test_titles_are_exactly_escaped_not_rewritten_or_invented(self):
        title = 'قراءة <فنية> & "تعليق"'
        self.response = {"items": [{"title": title, "url": "https://fottballcia.com" + FIRST}]}
        result = seo.related_links("تحليل")
        self.assertIn('>' + html.escape(title) + '</a>', result)
        self.assertEqual(policy._Article(result).links, [seo.SITE_URL.rstrip("/") + FIRST])
        self.assertNotIn("قراءة ثانية", result)
        self.assertNotIn("<فنية>", result)

    def test_pages_external_hosts_credentials_bad_ports_and_missing_titles_stay_excluded(self):
        invalid = [
            "https://www.fottballcia.com/p/match.html", "https://www.fottballcia.com/",
            "https://evil.invalid" + FIRST, "https://fottballcia.com.evil.invalid" + FIRST,
            "https://user@fottballcia.com" + FIRST, "https://user:password@fottballcia.com" + FIRST,
            "https://fottballcia.com:444" + FIRST, "https://fottballcia.com:invalid" + FIRST,
            "ftp://fottballcia.com" + FIRST, "//fottballcia.com" + FIRST,
            "https://fottballcia.com/2026/13/article.html", "https://fottballcia.com/2026/12/nested/article.html",
        ]
        self.response = {"items": [{"title": "رابط غير صالح", "url": url} for url in invalid] + [
            {"title": "", "url": "https://fottballcia.com/2026/12/untitled.html"},
            {"url": "https://fottballcia.com/2026/12/missing-title.html"}, {"title": "بلا رابط"},
        ] + copy.deepcopy(ROWS[:2])}
        result = seo.related_links("تحليل")
        self.assertEqual(policy._Article(result).links, [seo.SITE_URL.rstrip("/") + path for path in (FIRST, SECOND)])
        self.assertNotIn("رابط غير صالح", result)
        self.assertNotIn("/p/", result)

    def test_deduplication_is_by_path_across_host_scheme_query_and_fragment(self):
        self.response = {"items": [ROWS[0],
            {"title": "عنوان مكرر", "url": "https://www.fottballcia.com" + FIRST + "?x=1#section"},
            ROWS[1], {"title": "مكرر ثان", "url": "http://fottballcia.com:80" + SECOND}]}
        result = seo.related_links("تحليل")
        self.assertEqual(policy._Article(result).links, [seo.SITE_URL.rstrip("/") + path for path in (FIRST, SECOND)])
        self.assertNotIn("مكرر", result)
        self.assertNotIn("?x=", result)
        self.assertNotIn("http://", result)

    def test_wrap_article_exposes_distinct_https_links_to_real_policy(self):
        body = self.wrap()
        self.assertEqual(policy._Article(body).links, [seo.SITE_URL.rstrip("/") + path for path in (FIRST, SECOND, THIRD)])
        report = policy.validate_article(self.payload(body))
        self.assertEqual(report["internal_article_links"], sorted((FIRST, SECOND, THIRD)))
        self.assertGreaterEqual(report["prose_words"], 600)
        self.assertIn('"@type": "NewsArticle"', body)
        self.assertEqual(len(self.related_gets()), 1)
        self.assertEqual(self.writes, [])

    def test_empty_or_malformed_responses_do_not_fabricate_links(self):
        for response in ({}, {"items": []}, {"items": None}, {"items": [None]}, None):
            with self.subTest(response=response):
                self.response = response
                self.assertEqual(seo.related_links("تحليل"), "")
                with self.assertRaisesRegex(policy.PolicyError, "two distinct HTTPS"):
                    policy.validate_article(self.payload(self.wrap()))
        self.assertEqual(self.writes, [])

    def test_get_failure_keeps_wrapper_but_policy_refuses_missing_links(self):
        self.get_error = RuntimeError("offline GET failure")
        self.assertEqual(seo.related_links("تحليل"), "")
        body = self.wrap()
        self.assertIn("<h2>قراءة للاختبار</h2>", body)
        self.assertNotIn("اقرأ أيضًا", body)
        with self.assertRaisesRegex(policy.PolicyError, "two distinct HTTPS"):
            policy.validate_article(self.payload(body))
        self.assertEqual(self.writes, [])

    def test_duplicate_only_articles_cannot_satisfy_two_link_requirement(self):
        self.response = {"items": [ROWS[0], {"title": "مكرر", "url": "https://www.fottballcia.com" + FIRST}]}
        body = self.wrap()
        self.assertEqual(len(policy._Article(body).links), 1)
        with self.assertRaisesRegex(policy.PolicyError, "two distinct HTTPS"):
            policy.validate_article(self.payload(body))

    def test_related_links_do_not_waive_the_original_prose_minimum(self):
        with self.assertRaisesRegex(policy.PolicyError, "at least 600 original prose"):
            policy.validate_article(self.payload(self.wrap(count=580)))


class EngineIntegrationTests(OfflineCase):
    def run_engine(self, kind):
        self.stack.enter_context(patch.object(seo.Q, "proofread", side_effect=lambda value: value))
        if kind == "report":
            fixture = fixtures.fixture()
            data = fixtures.report_data()
            for owner, name, value in (
                (seo.sb, "football", [fixture]), (seo, "match_stats", {"إجمالي التسديدات": [8, 4]}),
                (seo, "match_lineups", []), (seo, "match_standings", {}),
                (seo, "prematch_link", ""), (seo, "report_exists", False),
                (seo, "match_image", (fixtures.photo(), fixtures.photo().photo_credit)),
            ):
                self.stack.enter_context(patch.object(owner, name, return_value=value))
            self.stack.enter_context(patch.object(seo.sb, "claude", return_value=json.dumps(data)))
            state = {"reports": []}
            seo._reports_loop(state, [fixture], 1)
            return state, None
        source, extracted = fixtures.news_evidence()
        candidates = [(3, "https://source.invalid/football/article", "key", "Club decision", "Official statement")]
        for owner, name, value in (
            (seo, "_collect", candidates), (seo.Q, "site_titles", []), (seo, "source_text", source),
            (seo, "supplement_feeds", {"candidates": [], "source_text": {}, "health": {"status": "offline_fixture"}}),
            (seo.Q, "dup_site", False), (seo, "ai_dup", False),
            (seo, "news_image", (fixtures.photo(), fixtures.photo().photo_credit)),
        ):
            self.stack.enter_context(patch.object(owner, name, return_value=value))
        self.stack.enter_context(patch.object(seo.sb, "claude", side_effect=[json.dumps(extracted), json.dumps(fixtures.news_data())]))
        state, seen = {"reports": [], "news": []}, set()
        seo._news_loop(seen, state)
        return state, seen

    def test_news_real_related_links_pass_real_guard_and_only_create_offline_draft(self):
        state, seen = self.run_engine("news")
        self.assertEqual(seen, {"key"})
        self.assertEqual(seo.Q.day_counts(state)["draft"], 1)
        self.assert_created_with_links("أخبار كرة القدم")

    def test_report_real_related_links_pass_real_guard_and_only_create_offline_draft(self):
        state, _ = self.run_engine("report")
        self.assertEqual(state["reports"], [101])
        self.assert_created_with_links("الدوري الإنجليزي الممتاز")

    def assert_created_with_links(self, label):
        self.assertEqual(len(self.writes), 1)
        payload = self.writes[0]
        report = policy.validate_article(payload)
        self.assertEqual(report["internal_article_links"], sorted((FIRST, SECOND, THIRD)))
        self.assertGreaterEqual(report["prose_words"], 600)
        self.assertIn('<p>للمزيد من القراءة في هذا التصنيف:', payload["content"])
        self.assertEqual([call[3]["labels"] for call in self.related_gets()], [label])
        self.assertTrue(all(call[1] in ("GET", "POST") for call in self.calls))

    def test_news_get_failure_prevents_insert_and_consumption(self):
        self.get_error = RuntimeError("offline GET failure")
        state, seen = self.run_engine("news")
        self.assertEqual(self.writes, [])
        self.assertEqual(seen, set())
        self.assertEqual(seo.Q.day_counts(state)["draft"], 0)

    def test_report_duplicate_only_links_prevent_insert_and_done_marker(self):
        self.response = {"items": [ROWS[0], {"title": "مكرر", "url": "https://www.fottballcia.com" + FIRST}]}
        state, _ = self.run_engine("report")
        self.assertEqual(self.writes, [])
        self.assertEqual(state["reports"], [])


if __name__ == "__main__":
    unittest.main()
