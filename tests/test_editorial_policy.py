"""Latest 3-Dec editorial policy. All fixtures are synthetic; NO network."""
import copy
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import editorial_policy as ep
import sports_bot as sb

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=ep.RIYADH)


def token(number):
    # Distinct alphabetic test tokens, not digit strings that inflate word count.
    chars = ""
    while True:
        chars = chr(97 + number % 26) + chars
        number = number // 26 - 1
        if number < 0:
            return "fixture" + chars


def article(words=620, offset=0):
    prose = " ".join(token(i + offset) for i in range(words))
    return {"title": "تحليل رياضي موثق", "labels": ["أخبار", "تحليل", "كرة القدم"],
            "content": '<h2>سياق التحليل</h2><p>' + prose + '</p><p>'
            '<a href="https://www.fottballcia.com/2026/11/earlier-analysis.html">تحليل سابق</a> '
            '<a href="https://fottballcia.com/2026/12/earlier-report.html">تقرير سابق</a></p>'}


class OfflineFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "editorial_draft_ledger.json"
        self.network = patch("urllib.request.urlopen", side_effect=AssertionError("Tests must not use network"))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.calls = []

    def empty(self, **params):
        self.calls.append(params)
        return {}

    def create(self, payload=None, insert=None, listing=None, now=NOW):
        if insert is None:
            insert = lambda body, query: {"id": str(len(self.entries()) + 10), "status": "DRAFT"}
        return ep.insert_draft(payload or article(), {"isDraft": "false"}, insert=insert,
                               list_page=listing or self.empty, blog_id="blog-test",
                               ledger_path=self.path, now=now)

    def entries(self):
        if not self.path.exists():
            return []
        return json.loads(self.path.read_text())["entries"]

    def budget(self, listing=None, now=NOW):
        return ep.remaining_budget(listing or self.empty, blog_id="blog-test", ledger_path=self.path, now=now)


class PolicyTests(OfflineFixture):
    def test_valid_minimum_is_exactly_600_excluding_heading(self):
        self.assertEqual(ep.validate_article(article(596))["prose_words"], 600)

    def test_599_fails_before_any_http_or_insert(self):
        insert, listing = unittest.mock.Mock(), unittest.mock.Mock()
        with self.assertRaisesRegex(ep.PolicyError, "600"):
            self.create(article(595), insert=insert, listing=listing)
        insert.assert_not_called()
        listing.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_embed_schema_table_navigation_and_quotes_are_not_prose(self):
        extra = " ".join(token(i) for i in range(1000))
        for tag in ("script", "nav", "table", "iframe", "blockquote", "figure", "aside", "ul", "small"):
            with self.subTest(tag=tag):
                body = article(100)
                body["content"] += f"<{tag}>{extra}</{tag}>"
                with self.assertRaisesRegex(ep.PolicyError, "600"):
                    ep.validate_article(body)
        body = article(100)
        body["content"] += '<script type="application/ld+json">' + json.dumps({"articleBody": extra}) + '</script>'
        with self.assertRaisesRegex(ep.PolicyError, "600"):
            ep.validate_article(body)

    def test_hidden_embedded_and_navigation_classes_cannot_pad(self):
        for attrs in ('hidden', 'aria-hidden="true"', 'style="display: none"',
                      'class="twitter-tweet"', 'class="related-articles"', 'id="timetable"'):
            body = article(100)
            body["content"] += f'<div {attrs}>' + " ".join(token(i) for i in range(1000)) + '</div>'
            with self.subTest(attrs=attrs), self.assertRaises(ep.PolicyError):
                ep.validate_article(body)

    def test_repeated_prose_is_not_600_original_words(self):
        body = article(0)
        body["content"] += '<p>' + ('تحليل رياضي موثق يعتمد على وقائع المباراة دون حشو. ' * 100) + '</p>'
        self.assertLess(ep.prose_word_count(body["content"]), 100)
        with self.assertRaisesRegex(ep.PolicyError, "600"):
            self.create(body)

    def test_inline_markup_does_not_inflate_words(self):
        self.assertEqual(ep.prose_word_count('<p>foot<span>ball</span> analy<b>sis</b></p>'), 2)

    def test_title_and_present_metadata_limits(self):
        body = article()
        body["title"] = "أ" * 61
        with self.assertRaises(ep.PolicyError):
            ep.validate_article(body)
        body["title"] = "أ" * 60
        ep.validate_article(body, description="و" * 150)
        with self.assertRaises(ep.PolicyError):
            ep.validate_article(body, description="و" * 151)
        ep.validate_article(body)  # Native Blogger Search Description is NOT required.

    def test_overlong_jsonld_and_html_description_rejected(self):
        for extra in ('<meta name="description" content="' + 'و' * 151 + '">',
                      '<script type="application/ld+json">' + json.dumps({"@type": "Article", "description": "و" * 151}) + '</script>'):
            body = article()
            body["content"] += extra
            with self.assertRaises(ep.PolicyError):
                ep.validate_article(body)

    def test_three_to_five_distinct_labels(self):
        for labels in (["a", "b"], ["a"] * 3, ["a", "b", ""], [str(i) for i in range(6)]):
            with self.subTest(labels=labels), self.assertRaises(ep.PolicyError):
                ep.validate_article(dict(article(), labels=labels))
        ep.validate_article(dict(article(), labels=["a", "b", "c", "d", "e"]))

    def test_requires_real_article_paths_https_and_two_distinct_links(self):
        for replacement in ("http://www.fottballcia.com/2026/11/earlier-analysis.html",
                            "https://www.fottballcia.com/p/about.html",
                            "https://www.fottballcia.com/search/label/news",
                            "https://evil.example/2026/11/x.html",
                            "https://www.fottballcia.com:444/2026/11/x.html",
                            "https://www.fottballcia.com/2026/12/earlier-report.html#same"):
            body = article()
            body["content"] = body["content"].replace("https://www.fottballcia.com/2026/11/earlier-analysis.html", replacement)
            with self.subTest(replacement=replacement), self.assertRaises(ep.PolicyError):
                ep.validate_article(body)

    def test_requires_visible_nonempty_h2_or_h3(self):
        for heading in ('<h1>عنوان</h1>', '<h2></h2>', '<h2 hidden>عنوان</h2>', '<div hidden><h3>عنوان</h3></div>'):
            body = article()
            body["content"] = body["content"].replace('<h2>سياق التحليل</h2>', heading)
            with self.subTest(heading=heading), self.assertRaises(ep.PolicyError):
                ep.validate_article(body)
        ep.validate_article(dict(article(), content=article()["content"].replace("h2", "h3")))

    def test_old_brand_and_womens_content_refused(self):
        for text in ("عالم المستديرة", "كأس السيدات", "منتخب النساء", "Arsenal Women", "Women's Super League"):
            with self.subTest(text=text), self.assertRaises(ep.PolicyError):
                ep.validate_article(dict(article(), title=text))

    def test_timetable_only_is_refused(self):
        body = article(0)
        body["content"] += '<table><tr><td>' + " ".join(token(i) for i in range(800)) + '</td></tr></table>'
        with self.assertRaises(ep.PolicyError):
            self.create(body)

    def test_canonical_policy_cannot_be_replaced_by_environment(self):
        with patch.dict(os.environ, {"SEO_DRAFT": "0", "PUBLISH_AS_DRAFT": "0", "DAILY_DRAFTS": "999",
                                     "MIN_WORDS": "1", "EDITORIAL_POLICY": "/tmp/unsafe.json"}):
            result, query = ep.prepare_new_post(dict(article(), status="LIVE"), {"isDraft": "false"})
            self.assertEqual(result["status"], "DRAFT")
            self.assertEqual(query["isDraft"], "true")
            with self.assertRaises(ep.PolicyError):
                ep.validate_article(article(50))

    def test_missing_or_weakened_canonical_file_fails_closed(self):
        with patch.object(ep, "POLICY_PATH", Path(self.tmp.name) / "missing.json"):
            with self.assertRaises(ep.PolicyError):
                ep.load_policy()
        policy = ep.load_policy()
        policy["max_new_articles_per_riyadh_day"] = 4
        weakened = Path(self.tmp.name) / "weakened.json"
        weakened.write_text(json.dumps(policy))
        with patch.object(ep, "POLICY_PATH", weakened), self.assertRaises(ep.PolicyError):
            ep.load_policy()

    def test_reservation_and_draft_body_exist_before_first_insert_http(self):
        original = dict(article(), status="LIVE")
        before = copy.deepcopy(original)
        def insert(body, query):
            self.assertEqual(self.entries()[0]["state"], "reserved")
            self.assertEqual(body["status"], "DRAFT")
            self.assertEqual(query["isDraft"], "true")
            self.assertIn("<!--fc-editorial-v1:", body["content"])
            return {"id": "new", "status": "DRAFT"}
        self.create(original, insert=insert)
        self.assertEqual(original, before)
        self.assertEqual(self.entries()[0]["state"], "succeeded")
        self.assertEqual(self.entries()[0]["completed_at"], NOW.isoformat())

    def test_limit_nine_then_ten_across_engine_calls(self):
        def listing(**params):
            return {"items": [{"id": f"old{i}", "published": NOW.isoformat()}
                              for i in range(9)]} if params["status"] == "live" else {}
        self.assertEqual(self.budget(listing)["remaining"], 1)
        self.create(listing=listing)
        self.assertEqual(self.budget(listing)["remaining"], 0)
        insert = unittest.mock.Mock()
        with self.assertRaises(ep.QuotaExceeded):
            self.create(article(offset=1000), insert=insert, listing=listing)
        insert.assert_not_called()

    def test_global_ten_not_ten_per_engine(self):
        for i in range(10):
            self.create(article(offset=i * 1000))
        with self.assertRaises(ep.QuotaExceeded):
            self.create(article(offset=11000))
        self.assertEqual(self.budget()["used"], 10)

    def test_paginated_all_statuses_count_four_preexisting_today(self):
        seen = []
        def listing(**params):
            seen.append(params)
            if params["status"] == "live":
                if not params.get("pageToken"):
                    return {"items": [{"id": "one", "published": NOW.isoformat()}], "nextPageToken": "next"}
                return {"items": [{"id": "two", "published": NOW.isoformat()}]}
            return {"items": [{"id": params["status"], "published": NOW.isoformat()}]}
        result = self.budget(listing)
        self.assertEqual((result["used"], result["remaining"]), (4, 6))
        self.assertEqual([x["status"] for x in seen], ["live", "live", "draft", "scheduled"])
        self.assertTrue(all(x["view"] == "ADMIN" and x["fetchBodies"] == "true" for x in seen))
        self.assertTrue(all(x["orderBy"] == "updated" for x in seen))

    def test_missing_draft_published_never_uses_updated_as_creation(self):
        def listing(**params):
            return {"items": [{"id": "unknown", "updated": NOW.isoformat()}]} if params["status"] == "draft" else {}
        with self.assertRaises(ep.ReconciliationError):
            self.create(listing=listing)
        self.assertEqual(self.entries(), [])

    def test_missing_or_future_timestamps_fail_closed(self):
        for published in (None, (NOW + timedelta(days=3)).isoformat(), "invalid"):
            def listing(**params):
                return {"items": [{"id": "unknown", "published": published}]} if params["status"] == "scheduled" else {}
            with self.subTest(published=published), self.assertRaises(ep.ReconciliationError):
                self.budget(listing)

    def test_old_published_stamp_is_not_updated_today(self):
        def listing(**params):
            return {"items": [{"id": "old", "published": "2026-12-01T00:00:00Z", "updated": NOW.isoformat()}]}
        self.assertEqual(self.budget(listing)["remaining"], 10)

    def test_definite_insert_failure_does_not_count(self):
        def rejected(body, query):
            raise sb.HTTPRequestError(400, "www.googleapis.com")
        with self.assertRaisesRegex(ep.PolicyError, "no quota consumed"):
            self.create(insert=rejected)
        self.assertEqual(self.entries()[0]["state"], "rejected")
        self.assertEqual(self.budget()["remaining"], 10)
        self.create()  # A proved rejection may be tried again safely.

    def test_ambiguous_timeout_and_server_failure_retain_reservation(self):
        for i, error in enumerate((TimeoutError("secret-token"), sb.HTTPRequestError(503, "www.googleapis.com"))):
            def ambiguous(body, query):
                raise error
            with self.assertRaisesRegex(ep.PolicyError, "reservation retained") as caught:
                self.create(article(offset=i * 1000), insert=ambiguous)
            self.assertNotIn("secret-token", str(caught.exception))
        self.assertEqual(self.budget()["remaining"], 8)
        self.assertTrue(all(e["state"] == "ambiguous" for e in self.entries()))

    def test_ambiguous_reservation_does_not_vanish_at_midnight(self):
        def ambiguous(body, query):
            raise TimeoutError()
        with self.assertRaises(ep.PolicyError):
            self.create(insert=ambiguous)
        self.assertEqual(self.budget(now=NOW + timedelta(days=1))["used"], 1)
        self.assertEqual(self.budget(now=NOW + timedelta(days=2))["used"], 1)

    def test_crash_recovery_marker_counts_draft_without_published_once(self):
        saved = {}
        def ambiguous(body, query):
            saved.update(body)
            raise TimeoutError()
        with self.assertRaises(ep.PolicyError):
            self.create(insert=ambiguous)
        def listing(**params):
            return {"items": [{"id": "recovered", "content": saved["content"]}]} if params["status"] == "draft" else {}
        self.assertEqual(self.budget(listing)["used"], 1)
        self.assertEqual(self.entries()[0]["state"], "succeeded")
        self.assertEqual(self.entries()[0]["post_id"], "recovered")
        self.path.unlink()  # Lost checkout ledger can recover from the API marker.
        self.assertEqual(self.budget(listing)["used"], 1)

    def test_successful_ledger_id_counts_even_if_draft_published_absent(self):
        self.create(insert=lambda body, query: {"id": "known", "status": "DRAFT"})
        def listing(**params):
            return {"items": [{"id": "known"}]} if params["status"] == "draft" else {}
        self.assertEqual(self.budget(listing)["used"], 1)

    def test_non_draft_or_missing_id_response_retains_reservation(self):
        for i, response in enumerate(({"id": "unexpected", "status": "LIVE"}, {"status": "DRAFT"})):
            with self.assertRaisesRegex(ep.PolicyError, "manual review"):
                self.create(article(offset=i * 1000), insert=lambda body, query: response)
        self.assertEqual(self.budget()["used"], 2)

    def test_quota_rollover_uses_riyadh_not_utc(self):
        self.create(now=datetime(2026, 12, 3, 20, 57, tzinfo=timezone.utc))
        self.assertEqual(self.budget(now=datetime(2026, 12, 3, 21, 1, tzinfo=timezone.utc))["remaining"], 10)
        self.assertEqual(ep.riyadh_day(datetime(2026, 12, 3, 21, 1, tzinfo=timezone.utc)), "2026-12-04")

    def test_midnight_safety_window_does_not_insert_or_reserve(self):
        with self.assertRaisesRegex(ep.PolicyError, "midnight"):
            self.create(now=NOW.replace(hour=23, minute=59))
        self.assertEqual(self.entries(), [])

    def test_corrupt_ledger_or_blog_mismatch_fail_closed(self):
        self.path.write_text("not json")
        with self.assertRaises(ep.ReconciliationError):
            self.budget()
        self.path.write_text(json.dumps({"version": 1, "blog_id": "another", "entries": []}))
        with self.assertRaises(ep.ReconciliationError):
            self.budget()

    def test_incomplete_api_reconciliation_and_pagination_loops_refused(self):
        for listing in (lambda **query: (_ for _ in ()).throw(TimeoutError()),
                        lambda **query: {"nextPageToken": "again"}):
            with self.assertRaises(ep.ReconciliationError):
                self.budget(listing)

    def test_duplicate_prose_is_not_a_new_original_article(self):
        self.create()
        with self.assertRaisesRegex(ep.PolicyError, "Duplicate"):
            self.create()

    def test_publication_timestamp_and_spoofed_marker_not_allowed(self):
        for changed in (dict(article(), published="2020-01-01T00:00:00Z"),
                        dict(article(), content=article()["content"] + '<!--fc-editorial-v1:{}-->')):
            with self.assertRaises(ep.PolicyError):
                self.create(changed)


class TransportTests(OfflineFixture):
    def setUp(self):
        super().setUp()
        real_now = ep._now
        self.clock = patch.object(ep, "_now", side_effect=lambda value=None: real_now(NOW if value is None else value))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.environment = patch.dict(os.environ, {"BLOGGER_BLOG_ID": "blog-test", "SEO_DRAFT": "0", "PUBLISH_AS_DRAFT": "0"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.ledger_override = patch.object(ep, "_ledger_path", return_value=self.path)
        self.ledger_override.start()
        self.addCleanup(self.ledger_override.stop)

    def test_sports_publish_draft_false_has_no_initial_live_request(self):
        captured = []
        def transport(url, method="GET", headers=None, data=None):
            captured.append((url, method, data))
            if method == "POST":
                self.assertEqual(data["status"], "DRAFT")
                self.assertEqual(parse_qs(urlsplit(url).query)["isDraft"], ["true"])
                return {"id": "created", "status": "DRAFT"}
            return {}
        body = article()
        with patch.object(sb, "_http", side_effect=transport), patch.object(sb, "blogger_token", return_value="test-only"):
            sb.publish(body["title"], body["content"], body["labels"], draft=False)
        self.assertEqual(sum(method == "POST" for _, method, _ in captured), 1)
        self.assertEqual(len(captured), 4)  # 3 status lists + exactly one draft insert.

    def test_direct_blogger_insert_cannot_force_live_or_skip_validation(self):
        body = dict(article(), status="LIVE")
        with patch.object(sb, "_blogger_request", side_effect=lambda path, method="GET", data=None, **query:
                          {"id": "new", "status": "DRAFT"} if method == "POST" else {}) as transport:
            sb.blogger("/posts/", "POST", body, isDraft="false")
        sent = transport.call_args
        self.assertEqual(sent.args[2]["status"], "DRAFT")
        self.assertEqual(sent.kwargs["isDraft"], "true")
        with patch.object(sb, "_blogger_request") as transport, self.assertRaises(ep.PolicyError):
            sb.blogger("/posts", "POST", article(20), isDraft="false")
        transport.assert_not_called()

    def test_publish_and_revert_endpoints_and_delete_blocked_before_auth(self):
        for path, method in (("/posts/123/publish", "POST"), ("/posts/123/%70ublish", "POST"),
                             ("/posts/123/revert", "POST"), ("/posts/123", "DELETE")):
            with self.subTest(path=path), patch.object(sb, "blogger_token") as token_request, self.assertRaises(ep.PolicyError):
                sb.blogger(path, method)
            token_request.assert_not_called()

    def test_patch_maintenance_allowed_but_no_auto_publish(self):
        with patch.object(sb, "_blogger_request", return_value={"id": "existing"}) as transport:
            sb.blogger("/posts/existing", "PATCH", {"content": "authorized photo/tweet correction"})
        transport.assert_called_once()
        for data, params in (({"status": "LIVE"}, {}), ({"content": "x"}, {"isDraft": "false"}),
                             ({"published": NOW.isoformat()}, {})):
            with self.subTest(data=data), patch.object(sb, "_blogger_request") as transport, self.assertRaises(ep.PolicyError):
                sb.blogger("/posts/existing", "PATCH", data, **params)
            transport.assert_not_called()

    def test_raw_public_http_helper_cannot_bypass_publish_guard(self):
        with patch.object(sb, "_http") as transport, self.assertRaises(ep.PolicyError):
            sb.http("https://www.googleapis.com/blogger/v3/blogs/blog-test/posts/123/publish", method="POST")
        transport.assert_not_called()

    def test_english_initial_slug_still_draft_no_transient_live(self):
        body = dict(article(), title="verified football analysis")
        seen = []
        def request(path, method="GET", data=None, **query):
            if method == "POST":
                seen.append(data)
                return {"id": "english-slug", "status": "DRAFT"}
            return {}
        with patch.object(sb, "_blogger_request", side_effect=request):
            sb.publish(body["title"], body["content"], body["labels"], draft=False)
            sb.blogger("/posts/english-slug", "PATCH", {"title": "عنوان المقال العربي"})
        self.assertEqual(seen[0]["status"], "DRAFT")

    def test_legacy_short_writers_refuse_without_network_or_generation(self):
        with patch.object(sb, "load_state", return_value={}), patch.object(sb, "claude") as model, patch.object(sb, "football") as fixtures:
            sb.run_news()
            sb.run_results()
            sb.run_live()
        model.assert_not_called()
        fixtures.assert_not_called()


if __name__ == "__main__":
    unittest.main()
