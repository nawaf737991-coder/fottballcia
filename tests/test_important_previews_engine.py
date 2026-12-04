"""Offline regressions for the additive preview worker and its narrow bridges.

Only temporary fixture ledgers/artifacts are written; every external dependency
is guarded. Run with PYTHONDONTWRITEBYTECODE=1 unittest discover -s tests -p
 test_important_previews_engine.py.
"""
import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import important_previews as engine
import important_preview_registry as registry
import match_pages
from test_report_policy import fixture_words

NOW = datetime(2026, 12, 2, 12, tzinfo=engine.RUH)
URL = "https://www.fottballcia.com/2026/12/important-preview-100.html"
TITLE = "الهلال ضد النصر: التشكيل المتوقع"


def fixture(fid=100, *, start=None, status="NS"):
    return {"fixture": {"id": fid, "date": (start or NOW + timedelta(hours=12)).isoformat(),
                        "status": {"short": status}, "venue": {"name": "Test Stadium"}},
            "teams": {"home": {"id": 1, "name": "Al-Hilal Saudi FC"},
                      "away": {"id": 2, "name": "Al-Nassr"}},
            "league": {"id": 307, "name": "Pro League", "season": 2026},
            "goals": {"home": None, "away": None}}


def body(fid=100):
    return (registry.marker(fid) + '\n<img class="cover" src="https://image.test/cover.jpg">'
            '<p id="outside">keep outside content exactly</p>'
            '<!-- important-preview:section=lineups --><h2>التشكيل المتوقع</h2>'
            '<!-- important-preview:end=lineups -->'
            '<!-- important-preview:section=events --><p>not started</p>'
            '<!-- important-preview:end=events -->'
            '<!-- important-preview:section=reportlink --><p>report pending</p>'
            '<!-- important-preview:end=reportlink -->'
            '<div id="mc-root" data-id="' + str(fid) + '"></div><footer>keep footer</footer>')


def record(f, *, status="published"):
    return {**registry.identity(f), "owner": registry.OWNER, "status": status,
            "post_id": "post-100", "url": URL, "title": TITLE, "official": False,
            "match_day": engine.policy.kickoff(f).date().isoformat(),
            "image": "https://image.test/cover.jpg", "published": NOW.isoformat()}


def pending(f):
    return {**registry.identity(f), "fixture": copy.deepcopy(f), "title": TITLE,
            "body": body(f["fixture"]["id"]) + '<h2>تحليل اختباري</h2><p>' + fixture_words(620) + '</p><p>'
                    '<a href="https://www.fottballcia.com/2026/11/analysis.html">تحليل سابق</a> '
                    '<a href="https://www.fottballcia.com/2026/12/report.html">تقرير سابق</a></p>',
            "slug": "al hilal vs al nassr preview 100",
            "description": "A factual preview", "image": "https://image.test/cover.jpg",
            "image_sha256": "not-a-network-image", "labels": ["ما قبل المباريات", "الدوري السعودي", "الهلال", "النصر"],
            "match_day": engine.policy.kickoff(f).date().isoformat()}


class ImportantPreviewEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        (self.root / "data").mkdir()
        self.state = {"version": 1, "plans": {}, "posts": {}, "pending": {}}
        self.f = fixture()
        self.clock = self.patch(engine, "datetime", wraps=datetime)
        self.clock.now.return_value = NOW
        self.patch(engine, "ROOT", self.root)
        self.patch(engine, "ARTIFACTS", self.artifacts)
        self.patch(registry, "ROOT", self.root)
        self.patch(registry, "STATE", self.root / "data/important_previews_state.json")
        self.patch(engine.sp, "ROOT", str(self.root))
        self.patch(match_pages, "ROOT", str(self.root))
        self.api = self.patch(engine.sb, "football", side_effect=AssertionError("No real football API"))
        self.blogger = self.patch(engine.sb, "blogger", side_effect=AssertionError("No real Blogger"))
        self.publish = self.patch(engine.sb, "publish", side_effect=AssertionError("No real publication"))
        self.patch(engine.sb, "http", side_effect=AssertionError("No real HTTP"))
        self.patch(engine.sb, "claude", side_effect=AssertionError("No real LLM"))
        self.budget = self.patch(engine.sb, "editorial_budget", return_value={
            "remaining": float("inf"), "limit": None, "quota_exempt": True})
        self.patch(engine, "urlopen", side_effect=AssertionError("No real image/X network"))
        self.image = self.patch(engine.sp, "match_image", side_effect=AssertionError("No real media"))
        self.collect = self.patch(engine.content, "collect", side_effect=AssertionError("No real facts collection"))
        self.old_publish = self.patch(engine.sp, "publish", side_effect=AssertionError("No old publisher"))
        self.old_reports = self.patch(engine.sp, "_reports_loop", side_effect=AssertionError("No old task"))
        self.seo = {"reports": [], "report_posts": {}}
        self.patch(engine.sp, "load", return_value=self.seo)
        self.seo_save = self.patch(engine.sp, "save", side_effect=AssertionError("No legacy state writes"))

    def patch(self, target, name, *args, **kwargs):
        patcher = mock.patch.object(target, name, *args, **kwargs)
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def write(self, relative, value):
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(value), encoding="utf-8")
        return target

    def add_pending(self):
        self.state["pending"]["100"] = pending(self.f)
        self.api.side_effect = None
        self.api.return_value = [self.f]
        return self.state["pending"]["100"]

    def add_owned(self, *, status="NS"):
        self.f["fixture"]["status"]["short"] = status
        self.state["posts"]["100"] = record(self.f)
        self.api.side_effect = None
        self.api.return_value = [self.f]
        post = {"id": "post-100", "title": TITLE, "content": body(), "url": URL, "status": "LIVE"}
        self.blogger.side_effect = None
        self.blogger.return_value = post
        return post

    def test_due_twelve_hour_boundaries_and_midnight_are_riyadh_fixture_day(self):
        for offset, expected in ((-1, False), (0, True), (45 * 60, True), (45 * 60 + 1, True), (12 * 3600, False)):
            with self.subTest(seconds=offset):
                self.assertEqual(engine.due(self.f, NOW + timedelta(seconds=offset)), expected)
        for status in ("1H", "FT", "PST", "CANC"):
            with self.subTest(status=status):
                self.assertFalse(engine.due(fixture(status=status), NOW))
        midnight = datetime(2026, 12, 3, 0, 10, tzinfo=engine.RUH)
        f = fixture(start=midnight)
        self.assertTrue(engine.due(f, datetime(2026, 12, 2, 12, 10, tzinfo=engine.RUH)))
        self.assertEqual(engine.policy.select_day([f], "2026-12-02"), [])
        self.assertEqual(engine.policy.select_day([f], "2026-12-03"), [f])

    def test_prepare_rechecks_fresh_fixture_before_collection(self):
        changed = fixture(start=NOW + timedelta(hours=13))
        self.api.side_effect = lambda path, **kw: [changed] if kw.get("id") else [self.f] if kw.get("date") == "2026-12-03" else []
        summary = engine.prepare(self.state, NOW)
        self.assertEqual(summary["skipped"], [{"fid": "100", "reason": "fixture-changed-or-window-closed"}])
        self.assertEqual(self.state["pending"], {})
        self.collect.assert_not_called()
        self.blogger.assert_not_called()
        self.image.assert_not_called()

    def test_dry_has_no_blogger_media_state_or_old_task_writes(self):
        self.api.side_effect = lambda path, **kw: [self.f] if kw.get("date") == "2026-12-03" else []
        writer = self.patch(engine, "write_json")
        saver = self.patch(engine, "save")
        before = copy.deepcopy(self.state)
        result = engine.prepare(self.state, NOW, dry=True)
        self.assertEqual(result["prepared"], [{"fid": "100", "action": "would-prepare"}])
        self.assertIsNone(result["total_article_limit"])
        self.assertIsNone(result["limit"])
        self.assertEqual(result["article_kind"], "important_match_preview")
        self.assertTrue(result["quota_exempt"])
        self.assertEqual(self.state, before)
        saver.assert_not_called()
        writer.assert_not_called()
        self.blogger.assert_not_called()
        self.publish.assert_not_called()
        self.image.assert_not_called()
        self.collect.assert_not_called()
        self.old_publish.assert_not_called()
        self.old_reports.assert_not_called()
        self.seo_save.assert_not_called()

    def test_all_eligible_plan_includes_new_fixtures_after_inserted_or_published_receipt(self):
        original = [fixture(i) for i in (100, 101, 102)]
        revised = original + [fixture(i) for i in (200, 201, 202, 203)]
        self.api.side_effect = lambda path, **kw: revised if kw.get("date") == "2026-12-03" else []
        for status in ("inserted", "published"):
            with self.subTest(status=status):
                state = {"plans": {"2026-12-03": {"fixtures": original}},
                         "posts": {"100": record(self.f, status=status)}, "pending": {}}
                before = copy.deepcopy(state)
                result = engine.prepare(state, NOW, dry=True)
                self.assertEqual([r["fid"] for r in result["plans"]["2026-12-03"]],
                                 [100, 101, 102, 200, 201, 202, 203])
                self.assertEqual(result["prepared"], [
                    {"fid": str(fid), "action": "would-prepare"}
                    for fid in (101, 102, 200, 201, 202, 203)])
                self.assertEqual(state, before, "Dry planning must preserve receipts and stored plans")
        fresh = {"plans": {}, "posts": {}, "pending": {}}
        self.assertEqual(len(engine.prepare(fresh, NOW, dry=True)["plans"]["2026-12-03"]), 7)

    def test_fourth_preview_is_inserted_as_exempt_draft_and_old_drafts_unchanged(self):
        item = self.add_pending()
        self.state["posts"] = {str(i): record(fixture(i), status="inserted" if i == 101 else "published") for i in (101, 102, 103)}
        old_posts = copy.deepcopy(self.state["posts"])
        old = self.write("data/seo_state.json", {"drafts": [{"id": str(i)} for i in range(3)]})
        original = old.read_bytes()
        verify_image = self.patch(engine, "verify_public_image")
        self.seo_save.side_effect = None
        counts = {"pub": 10, "rep": 0, "draft": 3}
        self.patch(engine.sp.Q, "day_counts", return_value=counts)
        post = {"id": "post-100", "title": TITLE, "content": item["body"], "status": "DRAFT"}
        inserted = False

        def blogger(path, method="GET", data=None, **kw):
            nonlocal inserted
            if method == "POST":
                self.assertFalse(inserted, "Only one new draft may be inserted")
                self.assertEqual((path, data, kw), ("/posts/", {
                    "title": TITLE, "content": item["body"], "labels": item["labels"], "status": "DRAFT"
                }, {"isDraft": "true", "article_kind": "important_match_preview"}))
                inserted = True
                return copy.deepcopy(post)
            self.assertEqual(method, "GET", "Old drafts must never be patched or published")
            self.assertEqual(kw["view"], "ADMIN")
            if path == "/posts":
                return {"items": [copy.deepcopy(post)] if inserted and kw["status"] == "draft" else []}
            self.assertEqual(path, "/posts/post-100")
            return copy.deepcopy(post)

        self.blogger.side_effect = blogger
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result, [{"fid": "100", "action": "draft", "post_id": "post-100"}])
        self.assertEqual(self.state["pending"], {})
        self.assertEqual(self.state["posts"]["100"]["status"], "draft")
        self.assertEqual({fid: self.state["posts"][fid] for fid in old_posts}, old_posts)
        self.assertEqual(counts, {"pub": 10, "rep": 0, "draft": 4})
        self.budget.assert_called_once_with(article_kind="important_match_preview")
        verify_image.assert_called_once_with(item)
        self.assertEqual(sum(c.args[1:2] == ("POST",) for c in self.blogger.call_args_list), 1)
        self.assertEqual([c.kwargs["status"] for c in self.blogger.call_args_list
                          if c.args == ("/posts",)], ["live", "draft", "scheduled", "draft"])
        self.publish.assert_not_called()
        self.assertEqual(old.read_bytes(), original)

    def test_section_replacement_preserves_cover_outside_footer_and_other_sections(self):
        original = body()
        changed = engine.section(original, "lineups", "<h2>التشكيل الرسمي</h2>")
        before, rest = original.split("<!-- important-preview:section=lineups -->", 1)
        _, after = rest.split("<!-- important-preview:end=lineups -->", 1)
        self.assertTrue(changed.startswith(before))
        self.assertTrue(changed.endswith(after))
        self.assertIn('<img class="cover" src="https://image.test/cover.jpg">', changed)
        self.assertNotIn("التشكيل المتوقع", changed)
        self.assertIn("التشكيل الرسمي", changed)

    def test_section_missing_or_duplicated_fails_closed(self):
        duplicate = '<!-- important-preview:section=lineups -->old<!-- important-preview:end=lineups -->'
        for original in ("<p>unmarked old article</p>", body() + duplicate):
            with self.subTest(original=original):
                with self.assertRaises(ValueError):
                    engine.section(original, "lineups", "new")

    def test_registry_requires_matching_identity_senior_criteria_and_published_report(self):
        self.state["posts"]["100"] = record(self.f)
        engine.save(self.state)
        self.assertTrue(registry.preview_for_fixture(self.f, published_only=True))
        self.assertTrue(registry.additional_report_reasons(self.f))
        changed = []
        for side in ("home", "away"):
            f = copy.deepcopy(self.f)
            f["teams"][side]["id"] += 100
            changed.append(f)
        f = copy.deepcopy(self.f)
        f["fixture"]["date"] = (NOW + timedelta(hours=13)).isoformat()
        changed.append(f)
        f = copy.deepcopy(self.f)
        f["league"]["id"] = 39
        changed.append(f)
        f = copy.deepcopy(self.f)
        f["teams"]["home"]["name"] += " Women"
        changed.append(f)
        f = copy.deepcopy(self.f)
        f["teams"]["away"]["name"] = "Minor Club"
        changed.append(f)
        with mock.patch.object(engine.sp, "major_reasons", return_value=[]):
            for f in changed:
                with self.subTest(f=f):
                    self.assertIsNone(registry.preview_for_fixture(f, published_only=True))
                    self.assertEqual(registry.additional_report_reasons(f), [])
                    self.assertEqual(engine.sp.report_reasons(f), [])
        for status in ("inserted", "draft"):
            self.state["posts"]["100"]["status"] = status
            engine.save(self.state)
            self.assertEqual(registry.additional_report_reasons(self.f), [])

    def test_prematch_link_returns_actual_new_published_url_not_old_or_placeholder(self):
        self.state["posts"]["100"] = record(self.f)
        engine.save(self.state)
        self.write("data/match_pages_state.json", {"pages": {"100": {"url": "https://old.test/page.html"}}})
        self.assertEqual(engine.sp.prematch_link(100), URL)
        self.blogger.assert_not_called()
        self.state["posts"]["100"]["status"] = "inserted"
        engine.save(self.state)
        self.assertEqual(engine.sp.prematch_link(100), "https://old.test/page.html")

    def test_same_match_report_never_accepts_live_marked_preview_even_final_score(self):
        post = {"title": "الهلال 2-1 النصر", "content": registry.marker(100) +
                "<!-- match-report:fixture=100 --><h2>تقرير المباراة</h2><p>الهلال 2-1 النصر</p>",
                "labels": ["تقارير المباريات"], "published": NOW.isoformat()}
        self.assertFalse(engine.sp._same_match_report(post, "الهلال", "النصر", "2-1", self.f))
        post["content"] = post["content"].replace(registry.marker(100), "")
        self.assertTrue(engine.sp._same_match_report(post, "الهلال", "النصر", "2-1", self.f))

    def test_legacy_create_page_skips_valid_new_preview_before_llm_otherwise_continues(self):
        self.state["posts"]["100"] = record(self.f)
        engine.save(self.state)
        ps, st = {"pages": {}, "styles": {}}, {"report_posts": {}}
        before = copy.deepcopy((ps, st))
        with mock.patch.object(match_pages, "page_reasons", return_value=["legacy eligible"]), \
             mock.patch.object(match_pages, "daily_slots", return_value=3), \
             mock.patch.object(match_pages, "DRY", False), \
             mock.patch.object(match_pages, "facts_for", side_effect=RuntimeError("legacy facts reached")) as facts, \
             mock.patch.object(match_pages, "write_paragraph") as llm:
            self.assertFalse(match_pages.create_page(self.f, {}, ps, st, 0))
            facts.assert_not_called()
            llm.assert_not_called()
            self.assertEqual((ps, st), before)
            self.state["posts"]["100"]["home_id"] = 999
            engine.save(self.state)
            with self.assertRaisesRegex(RuntimeError, "legacy facts reached"):
                match_pages.create_page(self.f, {}, ps, st, 0)
            facts.assert_called_once_with(self.f, {})
        self.old_publish.assert_not_called()

    def test_existing_lookup_paginates_all_live_draft_and_scheduled_lists(self):
        calls = []
        def blogger(path, **kw):
            calls.append((path, dict(kw)))
            if kw["status"] == "draft" and kw.get("pageToken") == "draft-next":
                return {"items": [{"id": "old-draft", "content": '<div data-id="100"></div>'}]}
            if not kw.get("pageToken"):
                return {"items": [], "nextPageToken": kw["status"] + "-next"}
            return {"items": []}
        self.blogger.side_effect = blogger
        result = engine.find_existing(self.f)
        self.assertEqual(result["status"], "draft")
        self.assertFalse(result["own"])
        self.assertEqual(len(calls), 6)
        self.assertEqual({kw["status"] for _, kw in calls}, {"live", "draft", "scheduled"})
        self.assertTrue(all(kw["view"] == "ADMIN" for _, kw in calls))
        self.assertTrue(all("startDate" not in kw for _, kw in calls if kw["status"] != "live"))
        self.publish.assert_not_called()

    def test_existing_lookup_errors_repeated_tokens_or_multiple_identities_fail_closed(self):
        responses = ((RuntimeError("lookup unavailable"),),
                     ({"nextPageToken": "loop"}, {"nextPageToken": "loop"}),
                     ({"items": [{"id": "a", "content": body()}, {"id": "b", "content": body()}]}, {}, {}))
        for sequence in responses:
            with self.subTest(sequence=sequence):
                self.blogger.side_effect = list(sequence)
                with self.assertRaises(RuntimeError):
                    engine.find_existing(self.f)
        self.publish.assert_not_called()

    def test_verify_insert_requires_explicit_draft_get_and_draft_list_proof(self):
        item = pending(self.f)
        post = {"id": "post-100", "title": TITLE, "content": body(), "status": "DRAFT"}
        for listed, expected in (([], False), ([{"id": "different-post", "status": "DRAFT"}], False),
                                 ([{"id": "post-100"}], False), ([{"id": "post-100", "status": "DRAFT"}], True)):
            with self.subTest(listed=listed):
                self.blogger.side_effect = [copy.deepcopy(post), {"items": listed}]
                if expected:
                    self.assertEqual(engine.verify_insert(item, post), post)
                else:
                    with self.assertRaisesRegex(RuntimeError, "not proved DRAFT"):
                        engine.verify_insert(item, post)
        for status in (None, "LIVE", "SCHEDULED"):
            with self.subTest(status=status):
                self.blogger.reset_mock()
                self.blogger.side_effect = [{**post, "status": status}]
                with self.assertRaisesRegex(RuntimeError, "not proved DRAFT"):
                    engine.verify_insert(item, post)
                self.assertEqual(self.blogger.call_count, 1)

    def test_verify_insert_paginates_admin_drafts_without_requiring_public_url(self):
        post = {"id": "post-100", "title": TITLE, "content": body(), "status": "DRAFT"}
        self.blogger.side_effect = [post, {"items": [], "nextPageToken": "draft-next"},
                                   {"items": [{"id": "post-100", "status": "DRAFT"}]}]
        self.assertEqual(engine.verify_insert(pending(self.f), post), post)
        self.assertEqual(self.blogger.call_args_list[-1].kwargs["pageToken"], "draft-next")
        self.assertEqual(self.blogger.call_args_list[-1].kwargs["status"], "draft")
        self.assertTrue(all(c.kwargs.get("view") == "ADMIN" for c in self.blogger.call_args_list))

    def test_verified_tweets_only_exact_bein_feed_fixture_and_no_network(self):
        good = ["https://x.com/beinsports/status/123", "https://twitter.com/beINSPORTS_en/status/456",
                "https://x.com/beinsportsnews/status/789"]
        bad = ["https://x.com/beinsports_fake/status/1", "https://x.com/other/status/2",
               "https://x.com.evil.test/beinsports/status/3", "https://evil.test/x.com/beinsports/status/4",
               "https://x.com/beinsports/status/5?source=spoof", "https://x.com/beinsports/status/6/extra",
               "http://x.com/beinsports/status/7", "https://beinsports@x.com/other/status/8"]
        self.write("data/embed_tweets.json", {"matches": {"100": [{"u": url, "h": "beinsports"} for url in good + bad],
                                                         "999": [{"u": "https://x.com/beinsports/status/999"}]}})
        result = engine.verified_tweets(100)
        for url in good:
            self.assertIn('href="' + url + '"', result)
        for url in bad:
            self.assertNotIn('href="' + url + '"', result)
        self.assertNotIn("status/999", result)
        self.assertEqual(result.count('class="twitter-tweet"'), 3)
        self.assertEqual(engine.verified_tweets(555), "")
        engine.urlopen.assert_not_called()
        self.blogger.assert_not_called()

    def test_update_owned_never_modifies_unmarked_old_changed_url_or_nonlive_post(self):
        post = self.add_owned()
        for changes in ({"content": "unmarked old article"}, {"url": URL.replace("100", "different")},
                        {"status": "DRAFT"}, {"status": "SCHEDULED"}):
            with self.subTest(changes=changes):
                self.blogger.reset_mock()
                self.blogger.return_value = {**post, **changes}
                with self.assertRaisesRegex(RuntimeError, "identity/status changed"):
                    engine.update_owned(self.state, NOW + timedelta(hours=11))
                self.assertFalse(any(c.args[1:2] == ("PATCH",) for c in self.blogger.call_args_list))
                self.old_reports.assert_not_called()

    def test_update_owned_rechecks_url_and_status_immediately_before_patch(self):
        post = self.add_owned()
        self.patch(engine.content, "official_lineups_html", return_value="<h2>التشكيل الرسمي</h2>")
        for changes in ({"url": URL.replace("100", "changed")}, {"status": "DRAFT"}):
            with self.subTest(changes=changes):
                self.state["posts"]["100"]["official"] = False
                self.blogger.reset_mock()
                reads = iter([copy.deepcopy(post), {**post, **changes}])
                def blogger(path, method="GET", data=None, **kw):
                    if method == "PATCH":
                        raise RuntimeError("unsafe PATCH attempted")
                    return next(reads)
                self.blogger.side_effect = blogger
                with self.assertRaises(RuntimeError):
                    engine.update_owned(self.state, NOW + timedelta(hours=11))
                self.assertFalse(any(c.args[1:2] == ("PATCH",) for c in self.blogger.call_args_list),
                                 "URL/status changes at the final GET must block PATCH")

    def test_official_lineup_false_never_claims_official_or_changes_title(self):
        self.add_owned()
        self.patch(engine.content, "official_lineups_html", return_value=False)
        result = engine.update_owned(self.state, NOW + timedelta(hours=11))
        self.assertEqual(result, [])
        self.assertFalse(self.state["posts"]["100"]["official"])
        self.assertEqual(self.state["posts"]["100"]["title"], TITLE)
        self.assertFalse(any(c.args[1:2] == ("PATCH",) for c in self.blogger.call_args_list))
        self.old_reports.assert_not_called()

    def test_owned_official_update_changes_only_section_and_same_post_url(self):
        post = self.add_owned()
        original = copy.deepcopy(post)
        self.patch(engine.content, "official_lineups_html", return_value="<h2>التشكيل الرسمي</h2><p>exact starters</p>")
        self.patch(engine, "prepare_content", side_effect=lambda title, full, *args: (title, full, ""))
        def blogger(path, method="GET", data=None, **kw):
            self.assertEqual(path, "/posts/post-100")
            if method == "PATCH":
                post.update(data)
            return copy.deepcopy(post)
        self.blogger.side_effect = blogger
        result = engine.update_owned(self.state, NOW + timedelta(hours=11))
        self.assertEqual(result[0]["url"], URL)
        self.assertTrue(result[0]["official"])
        self.assertEqual(post["url"], original["url"])
        self.assertEqual(post["content"], engine.section(original["content"], "lineups", "<h2>التشكيل الرسمي</h2><p>exact starters</p>"))
        self.assertEqual((self.artifacts / "before-update-100.html").read_text(), original["content"])
        self.assertEqual(sum(c.args[1:2] == ("PATCH",) for c in self.blogger.call_args_list), 1)
        self.publish.assert_not_called()

    def test_official_flag_not_saved_when_patch_or_readback_fails(self):
        post = self.add_owned()
        self.patch(engine.content, "official_lineups_html", return_value="<h2>التشكيل الرسمي</h2>")
        self.patch(engine, "prepare_content", side_effect=lambda title, full, *args: (title, full, ""))
        engine.save(self.state)
        original_state = copy.deepcopy(self.state)
        original_disk = registry.STATE.read_bytes()
        for failure in ("PATCH", "readback"):
            with self.subTest(failure=failure):
                reads = 0
                def blogger(path, method="GET", data=None, **kw):
                    nonlocal reads
                    if method == "PATCH":
                        if failure == "PATCH":
                            raise RuntimeError("patch failed")
                        return {"id": "post-100"}
                    reads += 1
                    return copy.deepcopy(post)  # Stale readback does not prove update.
                self.blogger.side_effect = blogger
                with self.assertRaises(RuntimeError):
                    engine.update_owned(self.state, NOW + timedelta(hours=11))
                self.assertEqual(self.state, original_state)
                self.assertEqual(registry.STATE.read_bytes(), original_disk)
                self.assertFalse(self.state["posts"]["100"]["official"])
        self.publish.assert_not_called()

    def test_pending_at_kickoff_never_inserts_or_checks_images(self):
        self.add_pending()
        self.clock.now.return_value = NOW + timedelta(hours=12)
        verify_image = self.patch(engine, "verify_public_image")
        result = engine.publish_pending(self.state, NOW + timedelta(hours=12))
        self.assertEqual(result, [{"fid": "100", "action": "fixture-changed-or-deadline-closed-no-insert"}])
        self.assertEqual(self.state["pending"], {})
        self.publish.assert_not_called()
        self.blogger.assert_not_called()
        verify_image.assert_not_called()

    def test_pending_existing_old_draft_is_preserved_without_image_or_post(self):
        self.add_pending()
        self.patch(engine, "find_existing", return_value={"post": {"id": "old-draft", "content": "old"}, "own": False, "status": "draft"})
        verify_image = self.patch(engine, "verify_public_image")
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result[0]["action"], "existing-live-draft-or-scheduled-preview-preserved")
        self.assertEqual(self.state["posts"], {})
        self.assertEqual(self.state["pending"], {})
        self.publish.assert_not_called()
        self.blogger.assert_not_called()
        verify_image.assert_not_called()

    def test_draft_insert_once_failed_verification_retains_receipt_and_resumes_after_window(self):
        item = self.add_pending()
        self.patch(engine, "find_existing", return_value=None)
        self.patch(engine, "verify_public_image")
        post = {"id": "post-100", "title": TITLE, "content": item["body"], "status": "DRAFT"}
        self.blogger.side_effect = [{"id": "post-100", "status": "DRAFT"},
                                    RuntimeError("ADMIN verification interrupted")]
        with self.assertRaisesRegex(RuntimeError, "ADMIN verification interrupted"):
            engine.publish_pending(self.state, NOW)
        insert_call = mock.call("/posts/", "POST", {
            "title": TITLE, "content": item["body"], "labels": item["labels"], "status": "DRAFT"
        }, isDraft="true", article_kind="important_match_preview")
        self.assertEqual(self.blogger.call_args_list, [
            insert_call, mock.call("/posts/post-100", view="ADMIN")])
        self.publish.assert_not_called()
        self.assertEqual(self.state["posts"]["100"]["status"], "inserted")
        self.assertEqual(self.state["posts"]["100"]["creation_status"], "DRAFT")
        receipt = self.artifacts / "receipt-100.json"
        self.assertEqual(json.loads(receipt.read_text())["post_id"], "post-100")
        persisted = json.loads(registry.STATE.read_text())
        self.assertIn("100", persisted["pending"])
        self.seo_save.side_effect = None
        counts = {"pub": 12, "rep": 0, "draft": 0}
        self.patch(engine.sp.Q, "day_counts", return_value=counts)

        def blogger(path, method="GET", data=None, **kw):
            self.assertEqual(method, "GET", "No title PATCH, publish, revert or duplicate POST")
            self.assertEqual(kw["view"], "ADMIN")
            if path == "/posts":
                self.assertEqual(kw["status"], "draft")
                return {"items": [{"id": "post-100", "status": "DRAFT"}]}
            self.assertEqual(path, "/posts/post-100")
            return copy.deepcopy(post)

        self.blogger.side_effect = blogger
        self.clock.now.return_value = NOW + timedelta(hours=13)
        result = engine.publish_pending(persisted, NOW + timedelta(hours=13))
        self.assertEqual(result, [{"fid": "100", "action": "draft", "post_id": "post-100"}])
        self.assertEqual(self.blogger.call_args_list.count(insert_call), 1)
        self.publish.assert_not_called()
        self.assertEqual(persisted["posts"]["100"]["status"], "draft")
        self.assertTrue(persisted["posts"]["100"]["draft_counted"])
        self.assertIn("draft_verified_at", persisted["posts"]["100"])
        self.assertEqual(persisted["pending"], {})
        self.assertEqual(counts, {"pub": 12, "rep": 0, "draft": 1})
        self.assertTrue(receipt.exists(), "Identity receipt remains for audit/recovery")
        engine.publish_pending(persisted, NOW + timedelta(hours=13))
        self.assertEqual(self.blogger.call_args_list.count(insert_call), 1)
        self.publish.assert_not_called()
        self.old_publish.assert_not_called()
        self.old_reports.assert_not_called()

    def test_short_pending_candidate_is_held_before_media_or_network(self):
        item = self.add_pending()
        item["body"] = body()
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result[0]["action"], "held")
        self.assertIn("600", ";".join(result[0]["reasons"]))
        self.assertEqual(self.state["held"]["100"]["candidate"]["body"], item["body"])
        self.assertEqual(self.state["pending"], {})
        self.blogger.assert_not_called()
        self.publish.assert_not_called()
        self.api.assert_not_called()
        self.image.assert_not_called()

    def test_final_report_created_once_and_linked_to_same_owned_preview(self):
        post = self.add_owned(status="FT")
        self.f["goals"] = {"home": 2, "away": 1}
        engine.save(self.state)
        report_url = URL.replace("important-preview", "final-report")
        self.patch(engine.content, "official_lineups_html", return_value="")
        self.patch(engine.content, "live_html", return_value="<h2>أحداث المباراة</h2><p>2 - 1</p>")
        self.patch(engine, "prepare_content", side_effect=lambda title, full, *args: (title, full, ""))
        self.patch(engine.sp, "_pages", return_value={})
        self.seo_save.side_effect = None
        def publish_report(seo, candidates, limit, pages):
            self.assertEqual(candidates, [self.f])
            self.assertEqual(limit, 1)
            self.assertEqual(engine.sp.prematch_link(100), URL)
            seo["reports"].append(100)
            seo["report_posts"]["100"] = "report-100"
        self.old_reports.side_effect = publish_report
        def blogger(path, method="GET", data=None, **kw):
            if path == "/posts/report-100":
                return {"url": report_url, "content": "<!-- match-report:fixture=100 -->"}
            self.assertEqual(path, "/posts/post-100")
            if method == "PATCH":
                post.update(data)
            return copy.deepcopy(post)
        self.blogger.side_effect = blogger
        result = engine.update_owned(self.state, NOW + timedelta(hours=15))
        self.assertEqual(result[0]["url"], URL)
        self.assertIn('href="' + report_url + '"', post["content"])
        self.assertTrue(self.state["posts"]["100"]["updates_complete"])
        self.assertEqual(self.state["posts"]["100"]["report_url"], report_url)
        self.old_reports.assert_called_once()
        engine.update_owned(self.state, NOW + timedelta(hours=16))
        self.old_reports.assert_called_once()
        self.publish.assert_not_called()

    def test_preliminary_or_incomplete_final_score_never_triggers_report(self):
        self.add_owned(status="FT")
        self.patch(engine.content, "official_lineups_html", return_value="")
        engine.update_owned(self.state, NOW + timedelta(hours=15))
        self.old_reports.assert_not_called()
        self.publish.assert_not_called()
        self.assertFalse(self.state["posts"]["100"].get("updates_complete", False))


if __name__ == "__main__":
    unittest.main()
