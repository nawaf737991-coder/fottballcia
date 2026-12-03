"""Owner-approved 2026-12-03 23:53:38 Riyadh policy. Synthetic/offline only."""
import copy
import inspect
import json
import math
import os
import uuid
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import Mock, patch

import editorial_policy as ep
import sports_bot as sb
from test_editorial_policy import NOW, OfflineFixture, article

EXEMPT = ("important_match_preview", "important_match_report", "important_news")
MISSING = object()


class PolicyV2Tests(OfflineFixture):
    def create_kind(self, kind="standard", payload=None, insert=None, listing=None, now=NOW):
        if insert is None:
            insert = lambda body, query: {"id": str(len(self.entries()) + 10), "status": "DRAFT"}
        return ep.insert_draft(
            payload or article(), {"isDraft": "false"}, insert=insert,
            list_page=listing or self.empty, blog_id="blog-test", ledger_path=self.path,
            now=now, article_kind=kind)

    def budget_kind(self, kind="standard", listing=None, now=NOW):
        return ep.remaining_budget(listing or self.empty, blog_id="blog-test",
                                   ledger_path=self.path, now=now, article_kind=kind)

    def listing_posts(self, posts):
        def listing(**params):
            self.calls.append(params)
            return {"items": posts} if params["status"] == "draft" else {}
        return listing

    def marker_post(self, kind=MISSING, *, post_id="marked", reserved_at=None):
        marker = {"reservation_id": str(uuid.uuid4()),
                  "reserved_at": reserved_at or NOW.isoformat()}
        if kind is not MISSING:
            marker["article_kind"] = kind
        return {"id": post_id, "content": "<!--fc-editorial-v1:" + json.dumps(marker) + "-->"}

    def write_entries(self, entries):
        self.path.write_text(json.dumps({"version": 1, "blog_id": "blog-test", "entries": entries}))

    def test_canonical_v2_approval_and_exact_categories(self):
        policy = ep.load_policy()
        self.assertEqual(policy["version"], 2)
        self.assertEqual(policy["approved_at"], "2026-12-03T23:53:38+03:00")
        self.assertEqual(policy["max_new_articles_per_riyadh_day"], 10)
        self.assertEqual(policy["article_kinds"], ["standard", *EXEMPT])
        self.assertEqual(policy["quota_exempt_article_kinds"], list(EXEMPT))
        self.assertEqual(policy["new_post_status"], "DRAFT")
        self.assertFalse(policy["automatic_live_publishing"])
        self.assertEqual(policy["min_original_prose_words"], 600)

    def test_default_budget_is_ten_standard_integer_slots(self):
        budget = self.budget()
        self.assertEqual((budget["limit"], budget["remaining"], budget["used"]), (10, 10, 0))
        self.assertIs(type(budget["remaining"]), int)
        self.assertIs(budget["quota_exempt"], False)
        self.create()
        self.assertEqual(self.entries()[0]["article_kind"], "standard")
        self.assertEqual(self.budget()["remaining"], 9)

    def test_exempt_budget_contract_numeric_infinity_none_limit(self):
        for kind in EXEMPT:
            with self.subTest(kind=kind):
                budget = self.budget_kind(kind)
                self.assertTrue(math.isinf(budget["remaining"]))
                self.assertGreater(budget["remaining"], 0)
                self.assertIsNone(budget["limit"])
                self.assertIs(budget["quota_exempt"], True)
        # Infinity is a Python budget contract; the durable JSON remains strict JSON.
        json.dumps(json.loads(self.path.read_text()), allow_nan=False)

    def test_article_kind_is_keyword_only_everywhere(self):
        for operation in (ep.remaining_budget, ep.insert_draft, sb.editorial_budget, sb.blogger):
            with self.subTest(operation=operation.__name__):
                param = inspect.signature(operation).parameters["article_kind"]
                self.assertEqual(param.kind, inspect.Parameter.KEYWORD_ONLY)
                self.assertEqual(param.default, "standard")

    def test_unknown_kinds_rejected_before_listing_insert_or_credentials(self):
        for kind in ("important", "LIVE", "Standard", "", None, 123, [], {}):
            listing, insert = Mock(), Mock()
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(ep.PolicyError, "article_kind"):
                    self.create_kind(kind, listing=listing, insert=insert)
                with self.assertRaisesRegex(ep.PolicyError, "article_kind"):
                    self.budget_kind(kind, listing=listing)
                with patch.object(sb, "env") as credentials, patch.object(sb, "_blogger_request") as transport:
                    with self.assertRaises(ep.PolicyError):
                        sb.blogger("/posts", "POST", article(), article_kind=kind)
                    with self.assertRaises(ep.PolicyError):
                        sb.blogger("/posts", article_kind=kind)
                    with self.assertRaises(ep.PolicyError):
                        sb.blogger("/posts/existing", "PATCH", {"title": "عنوان"}, article_kind=kind)
                    with self.assertRaises(ep.PolicyError):
                        sb.editorial_budget(article_kind=kind)
                credentials.assert_not_called()
                transport.assert_not_called()
            listing.assert_not_called()
            insert.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_each_important_kind_continues_after_ten_ordinary(self):
        for i in range(10):
            self.create_kind(payload=article(offset=i * 1000))
        self.assertEqual(self.budget()["remaining"], 0)
        with self.assertRaises(ep.QuotaExceeded):
            self.create_kind(payload=article(offset=11000))
        for i, kind in enumerate(EXEMPT):
            self.create_kind(kind, payload=article(offset=(i + 20) * 1000))
        budget = self.budget()
        self.assertEqual((budget["used"], budget["remaining"], budget["quota_exempt_used"]), (10, 0, 3))
        self.assertEqual(len(self.entries()), 13)

    def test_important_articles_do_not_consume_standard_budget(self):
        for i in range(12):
            self.create_kind(EXEMPT[i % 3], payload=article(offset=i * 1000))
        self.assertEqual(self.budget()["remaining"], 10)
        self.assertEqual(self.budget()["quota_exempt_used"], 12)
        self.create_kind(payload=article(offset=13000))
        self.assertEqual(self.budget()["remaining"], 9)

    def test_midnight_quota_window_blocks_only_standard(self):
        for i, kind in enumerate(EXEMPT):
            self.create_kind(kind, payload=article(offset=i * 1000), now=NOW.replace(hour=23, minute=59))
        with self.assertRaisesRegex(ep.PolicyError, "midnight"):
            self.create_kind(payload=article(offset=4000), now=NOW.replace(hour=23, minute=59))
        self.assertEqual(len(self.entries()), 3)
        self.assertEqual(self.budget(now=NOW + timedelta(days=1))["remaining"], 10)

    def test_kind_is_durable_before_insert_and_in_recoverable_marker_only(self):
        for i, kind in enumerate(EXEMPT):
            def insert(body, query):
                entry = self.entries()[-1]
                self.assertEqual((entry["article_kind"], entry["state"]), (kind, "reserved"))
                marker = ep._marker(body)
                self.assertEqual(marker["article_kind"], kind)
                self.assertEqual(marker["reservation_id"], entry["reservation_id"])
                self.assertNotIn("article_kind", body)
                self.assertNotIn("article_kind", query)
                self.assertEqual(body["status"], "DRAFT")
                self.assertEqual(query["isDraft"], "true")
                return {"id": f"draft-{i}", "status": "DRAFT"}
            self.create_kind(kind, payload=dict(article(offset=i * 1000), status="LIVE"), insert=insert)
        self.assertTrue(all(e["state"] == "succeeded" for e in self.entries()))

    def test_article_kind_never_allowed_as_extra_post_or_query_field(self):
        for payload, query in ((dict(article(), article_kind="important_news"), {}),
                               (article(), {"article_kind": "important_news"})):
            with self.subTest(query=query), self.assertRaisesRegex(ep.PolicyError, "internal keyword"):
                ep.prepare_new_post(payload, query)

    def test_crash_recovered_exempt_markers_do_not_count_as_standard(self):
        posts = [self.marker_post(kind, post_id=f"recovered-{i}") for i, kind in enumerate(EXEMPT)]
        listing = self.listing_posts(posts)
        budget = self.budget(listing)
        self.assertEqual((budget["used"], budget["remaining"], budget["quota_exempt_used"]), (0, 10, 3))
        self.assertEqual([entry["article_kind"] for entry in self.entries()], list(EXEMPT))
        self.assertEqual(self.budget(listing)["quota_exempt_used"], 3)
        self.path.unlink()
        self.assertEqual(self.budget(listing)["remaining"], 10)

    def test_legacy_and_unknown_marker_categories_are_standard(self):
        kinds = (MISSING, "unknown", None, [], {})
        posts = [self.marker_post(kind, post_id=f"legacy-{i}") for i, kind in enumerate(kinds)]
        budget = self.budget(self.listing_posts(posts))
        self.assertEqual((budget["used"], budget["remaining"]), (5, 5))
        self.assertTrue(all(entry["article_kind"] == "standard" for entry in self.entries()))

    def test_legacy_and_unknown_ledger_categories_are_standard(self):
        entries = []
        for kind in (MISSING, "unknown", None, [], {}, "important_news"):
            entry = {"reservation_id": str(uuid.uuid4()), "reserved_at": NOW.isoformat(), "state": "reserved"}
            if kind is not MISSING:
                entry["article_kind"] = kind
            entries.append(entry)
        self.write_entries(entries)
        budget = self.budget()
        self.assertEqual((budget["used"], budget["remaining"], budget["quota_exempt_used"]), (5, 5, 1))

    def test_unmarked_posts_cannot_self_declare_exemption(self):
        posts = [{"id": "untrusted", "published": NOW.isoformat(), "article_kind": "important_news"}]
        self.assertEqual(self.budget(self.listing_posts(posts))["remaining"], 9)

    def test_unknown_creation_bounds_audited_but_important_not_stalled(self):
        posts = [{"id": "missing", "updated": NOW.isoformat()},
                 {"id": "invalid", "published": "not-a-date"},
                 {"id": "future", "published": (NOW + timedelta(days=3)).isoformat()}]
        listing = self.listing_posts(posts)
        for i, kind in enumerate(EXEMPT):
            self.assertEqual(self.budget_kind(kind, listing)["untracked_unknown_creation_count"], 3)
            self.create_kind(kind, payload=article(offset=i * 1000), listing=listing)
        stored = json.loads(self.path.read_text())
        self.assertEqual(stored["last_reconciliation"]["untracked_unknown_creation_count"], 3)
        self.assertEqual(set(call["status"] for call in self.calls), {"live", "draft", "scheduled"})
        with self.assertRaisesRegex(ep.ReconciliationError, "3 untracked"):
            self.budget(listing)
        with self.assertRaises(ep.ReconciliationError):
            self.create_kind(payload=article(offset=4000), listing=listing)
        # Unknown dates do not become fabricated evidence on the next Riyadh day.
        self.create_kind("important_match_report", payload=article(offset=5000), listing=listing,
                         now=NOW + timedelta(days=1))
        with self.assertRaises(ep.ReconciliationError):
            self.budget(listing, now=NOW + timedelta(days=1))

    def test_important_still_deduplicates_unknown_timestamp_api_posts(self):
        posts = [dict(article(), id="unknown-creation-time")]
        insert = Mock()
        with self.assertRaisesRegex(ep.PolicyError, "duplicates existing"):
            self.create_kind("important_news", listing=self.listing_posts(posts), insert=insert)
        insert.assert_not_called()
        self.assertEqual(self.entries(), [])

    def test_important_scans_every_status_and_page_even_without_creation_bounds(self):
        seen = []
        def listing(**params):
            seen.append((params["status"], params.get("pageToken")))
            if not params.get("pageToken"):
                return {"items": [{"id": params["status"] + "-unknown"}], "nextPageToken": "last"}
            if params["status"] == "scheduled":
                return {"items": [dict(article(), id="duplicate-on-last-page")]}
            return {"items": [{"id": params["status"] + "-last", "published": NOW.isoformat()}]}
        insert = Mock()
        with self.assertRaisesRegex(ep.PolicyError, "duplicates existing"):
            self.create_kind("important_match_report", listing=listing, insert=insert)
        self.assertEqual(seen, [(status, token) for status in ("live", "draft", "scheduled")
                                for token in (None, "last")])
        insert.assert_not_called()

    def test_important_does_not_relax_content_quality(self):
        invalid = [article(595), dict(article(), title="أخبار السيدات"),
                   dict(article(), title="أ" * 61), dict(article(), labels=["واحد"]),
                   dict(article(), content=article()["content"].replace("<h2>", "<h1>").replace("</h2>", "</h1>")),
                   dict(article(), content=article()["content"].replace("https://fottballcia.com/2026/12/earlier-report.html", "https://evil.example/x")),
                   dict(article(), content=article()["content"] + '<meta name="description" content="' + "أ" * 151 + '">')]
        for kind in EXEMPT:
            for payload in invalid:
                listing, insert = Mock(), Mock()
                with self.subTest(kind=kind, title=payload["title"]), self.assertRaises(ep.PolicyError):
                    self.create_kind(kind, payload=payload, listing=listing, insert=insert)
                listing.assert_not_called()
                insert.assert_not_called()

    def test_important_still_refuses_backdates_and_forged_markers(self):
        for payload in (dict(article(), published="2020-01-01T00:00:00Z"),
                        dict(article(), content=article()["content"] + "<!--fc-editorial-v1:{}-->")):
            with self.assertRaises(ep.PolicyError):
                self.create_kind("important_news", payload=payload)
        self.assertFalse(self.path.exists())

    def test_important_dedup_crosses_kind_and_day_boundaries(self):
        self.create_kind("important_news")
        for kind in ("standard", *EXEMPT):
            with self.subTest(kind=kind), self.assertRaisesRegex(ep.PolicyError, "Duplicate"):
                self.create_kind(kind, now=NOW + timedelta(days=1))
        self.assertEqual(len(self.entries()), 1)

    def test_important_ambiguous_outcome_retained_and_never_auto_retried(self):
        insert = Mock(side_effect=TimeoutError("secret"))
        with self.assertRaisesRegex(ep.PolicyError, "reservation retained") as caught:
            self.create_kind("important_match_report", insert=insert)
        self.assertNotIn("secret", str(caught.exception))
        insert.assert_called_once()
        self.assertEqual(self.entries()[0]["state"], "ambiguous")
        self.assertEqual(self.entries()[0]["article_kind"], "important_match_report")
        budget = self.budget(now=NOW + timedelta(days=2))
        self.assertEqual((budget["used"], budget["quota_exempt_used"]), (0, 1))
        with self.assertRaisesRegex(ep.PolicyError, "Duplicate"):
            self.create_kind("important_news", now=NOW + timedelta(days=2))

    def test_important_definite_rejection_releases_only_rejected_reservation(self):
        insert = Mock(side_effect=sb.HTTPRequestError(400, "test.invalid"))
        with self.assertRaisesRegex(ep.PolicyError, "no quota consumed"):
            self.create_kind("important_news", insert=insert)
        self.assertEqual(self.entries()[0]["state"], "rejected")
        self.assertEqual(self.budget()["quota_exempt_used"], 0)
        self.create_kind("important_news")

    def test_important_response_must_confirm_draft_id(self):
        for i, response in enumerate(({"id": "unexpected-live", "status": "LIVE"}, {"status": "DRAFT"})):
            with self.assertRaisesRegex(ep.PolicyError, "manual review"):
                self.create_kind("important_news", payload=article(offset=i * 1000),
                                 insert=lambda body, query: response)
        self.assertTrue(all(entry["state"] == "ambiguous" for entry in self.entries()))
        self.assertEqual(self.budget()["quota_exempt_used"], 2)

    def test_important_requires_working_lock_for_budget_and_insert(self):
        for operation in (lambda: self.budget_kind("important_news"),
                          lambda: self.create_kind("important_news")):
            with patch.object(ep.fcntl, "flock", side_effect=OSError("lock unavailable")), self.assertRaises(OSError):
                operation()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.path.exists())

    def test_important_entire_reconcile_reserve_insert_is_under_lock(self):
        held = False
        @contextmanager
        def locked(path):
            nonlocal held
            self.assertEqual(path, self.path)
            held = True
            try:
                yield
            finally:
                held = False
        def listing(**params):
            self.assertTrue(held)
            return {}
        def insert(body, query):
            self.assertTrue(held)
            self.assertEqual(self.entries()[0]["state"], "reserved")
            return {"id": "locked-draft", "status": "DRAFT"}
        with patch.object(ep, "_locked", side_effect=locked):
            self.create_kind("important_news", listing=listing, insert=insert)
        self.assertFalse(held)

    def test_important_cannot_insert_if_durable_reservation_write_fails(self):
        real_write = ep._write_ledger
        def write(path, ledger):
            if ledger["entries"]:
                raise OSError("disk full")
            real_write(path, ledger)
        insert = Mock()
        with patch.object(ep, "_write_ledger", side_effect=write), self.assertRaises(OSError):
            self.create_kind("important_news", insert=insert)
        insert.assert_not_called()

    def test_important_still_refuses_corrupt_or_different_blog_ledger(self):
        for raw in ("not json", json.dumps({"version": 1, "blog_id": "other", "entries": []})):
            self.path.write_text(raw)
            with self.assertRaises(ep.ReconciliationError):
                self.budget_kind("important_news")
            with self.assertRaises(ep.ReconciliationError):
                self.create_kind("important_news")
        self.assertEqual(self.calls, [])

    def test_important_still_requires_complete_valid_api_reconciliation(self):
        for listing in (Mock(side_effect=TimeoutError()), lambda **query: {"nextPageToken": "again"},
                        lambda **query: {"items": [{}]}):
            insert = Mock()
            with self.assertRaises(ep.ReconciliationError):
                self.create_kind("important_match_preview", listing=listing, insert=insert)
            insert.assert_not_called()

    def test_marker_identity_and_category_disagreements_still_refused(self):
        self.create_kind("important_news", insert=lambda body, query: {"id": "known", "status": "DRAFT"})
        saved = json.loads(self.path.read_text())
        entry = self.entries()[0]
        for changed in ({"reservation_id": str(uuid.uuid4())},
                        {"article_kind": "important_match_report"},
                        {"reserved_at": (NOW - timedelta(days=1)).isoformat()}):
            self.path.write_text(json.dumps(saved))
            marker = {key: entry[key] for key in ("reservation_id", "reserved_at", "article_kind")}
            marker.update(changed)
            post = {"id": "known", "content": "<!--fc-editorial-v1:" + json.dumps(marker) + "-->"}
            with self.subTest(changed=changed), self.assertRaises(ep.ReconciliationError):
                self.budget_kind("important_news", self.listing_posts([post]))

    def test_future_recovery_marker_never_bypassed_for_important(self):
        post = self.marker_post("important_news", reserved_at=(NOW + timedelta(days=1)).isoformat())
        with self.assertRaises(ep.ReconciliationError):
            self.budget_kind("important_news", self.listing_posts([post]))


class TransportV2Tests(OfflineFixture):
    def setUp(self):
        super().setUp()
        real_now = ep._now
        self.clock = patch.object(ep, "_now", side_effect=lambda value=None: real_now(NOW if value is None else value))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.environment = patch.dict(os.environ, {"BLOGGER_BLOG_ID": "blog-test"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.ledger_override = patch.object(ep, "_ledger_path", return_value=self.path)
        self.ledger_override.start()
        self.addCleanup(self.ledger_override.stop)

    def test_blogger_passes_kind_to_insert_not_post_json_or_query(self):
        for i, kind in enumerate(EXEMPT):
            calls = []
            def transport(path, method="GET", data=None, **query):
                calls.append((path, method, copy.deepcopy(data), query))
                self.assertNotIn("article_kind", query)
                if method == "POST":
                    self.assertNotIn("article_kind", data)
                    self.assertEqual(data["status"], "DRAFT")
                    self.assertEqual(ep._marker(data)["article_kind"], kind)
                    self.assertEqual(query["isDraft"], "true")
                    return {"id": f"transport-{i}", "status": "DRAFT"}
                return {}
            with patch.object(sb, "_blogger_request", side_effect=transport), patch.object(ep, "insert_draft", wraps=ep.insert_draft) as create:
                sb.blogger("/posts/", "POST", dict(article(offset=i * 1000), status="LIVE"),
                           article_kind=kind, isDraft="false")
            self.assertEqual(create.call_args.kwargs["article_kind"], kind)
            self.assertEqual(sum(method == "POST" for _, method, _, _ in calls), 1)
            self.assertEqual(len(calls), 4)

    def test_budget_wrapper_routes_kind_without_sending_api_parameter(self):
        with patch.object(sb, "_blogger_request", return_value={}) as transport:
            result = sb.editorial_budget(article_kind="important_match_report")
        self.assertTrue(math.isinf(result["remaining"]))
        self.assertTrue(result["quota_exempt"])
        self.assertEqual(len(transport.call_args_list), 3)
        self.assertTrue(all("article_kind" not in call.kwargs for call in transport.call_args_list))

    def test_get_and_maintenance_do_not_send_kind_or_invoke_insert(self):
        with patch.object(sb, "_blogger_request", return_value={}) as transport, patch.object(ep, "insert_draft") as create:
            sb.blogger("/posts", article_kind="important_news")
            sb.blogger("/posts/existing", "PATCH", {"title": "عنوان معدل"}, article_kind="important_news")
        create.assert_not_called()
        self.assertTrue(all("article_kind" not in call.kwargs for call in transport.call_args_list))

    def test_important_cannot_open_publish_revert_or_delete_routes(self):
        for path, method in (("/posts/id/publish", "POST"), ("/posts/id/revert", "POST"), ("/posts/id", "DELETE")):
            with patch.object(sb, "_blogger_request") as transport, self.assertRaises(ep.PolicyError):
                sb.blogger(path, method, article_kind="important_news")
            transport.assert_not_called()
