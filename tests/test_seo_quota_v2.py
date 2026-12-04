"""Offline quota-v2 regressions: ten ordinary drafts, important kinds exempt.

No CLI posting, model/provider call, or external network is permitted. Synthetic
paragraphs are word counters; the existing semantic QC assertions remain active.
"""
from contextlib import ExitStack
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import seo_poster as seo
import editorial_policy as policy
import test_adsense_draft_generation as fixtures

EXEMPT = {"remaining": float("inf"), "limit": None, "quota_exempt": True}
ORDINARY_TITLE = "Liverpool discuss training approach"
IMPORTANT_TITLE = "Liverpool confirm Salah injury blow"
IMPORTANT_DESC = "The club confirmed Salah is ruled out following medical tests."


def candidate(title=IMPORTANT_TITLE, desc=IMPORTANT_DESC, key="important", score=3):
    return (score, f"https://source.invalid/football/{key}", key, title, desc)


class OfflineCase(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "REPORT_DRY": "0", "FORCE_URLS": "", "MAX_NEWS": "1", "SEO_DRAFT": "0"}))
        self.stack.enter_context(patch.object(seo, "DRY", False))
        self.stack.enter_context(patch.object(seo.sb, "_http", side_effect=AssertionError("No network")))
        self.stack.enter_context(patch.object(seo.urllib.request, "urlopen", side_effect=AssertionError("No network")))
        self.saudi = self.stack.enter_context(patch.object(seo, "supplement_feeds", return_value={
            "candidates": [], "source_text": {}, "health": {"status": "offline_fixture"}}))

    def run_news(self, cands=None, *, ordinary_remaining=0, forced=False, data=None,
                 source=None, extracted=None, max_news=1, seen=None, duplicate=False):
        cands = [candidate()] if cands is None else cands
        default_source, default_extracted = fixtures.news_evidence()
        source = default_source if source is None else source
        extracted = default_extracted if extracted is None else extracted
        data = fixtures.news_data() if data is None else data
        # These deliberately exceed every old local cap. They are telemetry only.
        state = {"reports": [], "news": [], "daily": {
            seo.Q.today(): {"rep": 40, "pub": 30, "draft": 10}}}
        seen = set() if seen is None else seen
        self.stack.enter_context(patch.dict(os.environ, {
            "FORCE_URLS": " ".join(c[1] for c in cands) if forced else "",
            "MAX_NEWS": str(max_news)}))
        for owner, name, value in ((seo, "_collect", cands), (seo, "_forced", cands),
                                   (seo.Q, "site_titles", []), (seo, "source_text", source),
                                   (seo.Q, "dup_site", duplicate), (seo, "ai_dup", False),
                                   (seo, "related_links", fixtures.INTERNAL)):
            self.stack.enter_context(patch.object(owner, name, return_value=value))
        self.stack.enter_context(patch.object(seo.Q, "proofread", side_effect=lambda value: value))
        budget = self.stack.enter_context(patch.object(seo.sb, "editorial_budget", side_effect=lambda *, article_kind:
            {"remaining": ordinary_remaining, "limit": 10, "quota_exempt": False}
            if article_kind == "standard" else copy.deepcopy(EXEMPT)))
        generated_candidates = list(cands) + ([] if forced else self.saudi.return_value["candidates"])
        responses = [json.dumps(value) for _ in generated_candidates for value in (extracted, data)]
        model = self.stack.enter_context(patch.object(seo.sb, "claude", side_effect=responses))
        image = self.stack.enter_context(patch.object(seo, "news_image", return_value=(fixtures.photo(), fixtures.photo().photo_credit)))
        insert = self.stack.enter_context(patch.object(seo.sb, "blogger", return_value={"id": "new-draft", "status": "DRAFT"}))
        seo._news_loop(seen, state)
        return state, seen, budget, model, image, insert


class BudgetContractTests(OfflineCase):
    def test_standard_budget_uses_article_kind_keyword_and_accepts_zero_through_ten(self):
        for remaining in range(11):
            with self.subTest(remaining=remaining), patch.object(seo.sb, "editorial_budget", return_value={"remaining": remaining}) as budget:
                self.assertEqual(seo.remaining_articles(), remaining)
                budget.assert_called_once_with(article_kind="standard")

    def test_every_important_kind_accepts_explicit_infinite_exempt_budget(self):
        for kind in seo.EXEMPT_ARTICLE_KINDS:
            with self.subTest(kind=kind), patch.object(seo.sb, "editorial_budget", return_value=EXEMPT) as budget:
                self.assertEqual(seo.remaining_articles(kind), float("inf"))
                budget.assert_called_once_with(article_kind=kind)

    def test_invalid_standard_budget_never_opens_gate(self):
        for remaining in (11, -1, True, "10", 1.0, None, float("inf"), float("nan")):
            with self.subTest(remaining=remaining), patch.object(seo.sb, "editorial_budget", return_value={"remaining": remaining}):
                with self.assertRaises(ValueError):
                    seo.remaining_articles()

    def test_unqualified_infinite_budget_and_unknown_kind_are_refused(self):
        for response in ({"remaining": float("inf")}, {**EXEMPT, "quota_exempt": False}, {**EXEMPT, "limit": 10}):
            with patch.object(seo.sb, "editorial_budget", return_value=response):
                with self.assertRaises(ValueError):
                    seo.remaining_articles("important_news")
        with patch.object(seo.sb, "editorial_budget") as budget:
            with self.assertRaises(ValueError):
                seo.remaining_articles("important_label")
            budget.assert_not_called()

    def test_dry_inspection_is_ten_or_exempt_without_budget_or_insert(self):
        with patch.object(seo, "DRY", True), patch.object(seo.sb, "editorial_budget") as budget:
            self.assertEqual(seo.remaining_articles(), 10)
            for kind in seo.EXEMPT_ARTICLE_KINDS:
                self.assertEqual(seo.remaining_articles(kind), float("inf"))
            budget.assert_not_called()

    def test_post_always_forces_draft_and_passes_kind_not_a_payload_label(self):
        for kind in ("standard", *sorted(seo.EXEMPT_ARTICLE_KINDS)):
            with self.subTest(kind=kind), patch.object(seo.sb, "blogger", return_value={"id": "new", "status": "DRAFT"}) as insert:
                seo.publish("قراءة في أداء الفريق", "<p>بيانات الاختبار.</p>", fixtures.LABELS,
                            draft=False, article_kind=kind, description="وصف " * 50)
                path, method, payload = insert.call_args.args
                self.assertEqual((path, method), ("/posts/", "POST"))
                self.assertEqual(payload["status"], "DRAFT")
                self.assertEqual(insert.call_args.kwargs, {"isDraft": "true", "article_kind": kind})
                self.assertNotIn("article_kind", payload)
                self.assertLessEqual(len(seo._last["description"]), 150)


class NewsClassificationTests(unittest.TestCase):
    def test_source_scoring_and_event_threshold_are_reused(self):
        self.assertEqual(seo.IMPORTANT_NEWS_SCORE, 3)
        self.assertGreaterEqual(seo.Q.news_score(IMPORTANT_TITLE, IMPORTANT_DESC), 3)
        self.assertEqual(seo.news_article_kind(IMPORTANT_TITLE, IMPORTANT_DESC), "important_news")
        self.assertEqual(seo.news_article_kind("Liverpool manager sacked after board decision"), "important_news")

    def test_all_rss_or_all_big_club_mentions_are_not_important(self):
        for title in (ORDINARY_TITLE, "Liverpool and Arsenal discuss Chelsea training plans",
                      "Small Town record a routine result", "Liverpool training update"):
            with self.subTest(title=title):
                self.assertEqual(seo.news_article_kind(title), "standard")

    def test_preview_prediction_banned_and_women_metadata_cannot_claim_exemption(self):
        for title in (IMPORTANT_TITLE + " Women", IMPORTANT_TITLE + " preview",
                      IMPORTANT_TITLE + " prediction", IMPORTANT_TITLE + " live stream"):
            self.assertEqual(seo.news_article_kind(title), "standard")


class NewsQuotaTests(OfflineCase):
    def test_important_news_passes_when_ten_ordinary_drafts_already_exist(self):
        state, seen, budget, model, image, insert = self.run_news()
        insert.assert_called_once()
        self.assertEqual(model.call_count, 2)
        self.assertEqual(insert.call_args.kwargs["article_kind"], "important_news")
        self.assertEqual(insert.call_args.kwargs["isDraft"], "true")
        payload = insert.call_args.args[2]
        policy.validate_article(payload)
        self.assertIn("المصدر [F1]", payload["content"])
        self.assertIn("أخبار مهمة", payload["labels"])
        self.assertEqual(seen, {"important"})
        self.assertEqual(seo.Q.day_counts(state)["draft"], 11)
        budget.assert_called_once_with(article_kind="important_news")

    def test_standard_full_quota_blocks_before_source_model_or_image(self):
        _, seen, budget, model, image, insert = self.run_news([candidate(ORDINARY_TITLE, "Training")])
        budget.assert_called_once_with(article_kind="standard")
        model.assert_not_called()
        image.assert_not_called()
        insert.assert_not_called()
        seo.source_text.assert_not_called()
        self.assertEqual(seen, set())

    def test_blocked_ordinary_does_not_hide_later_important_candidate(self):
        cands = [candidate(ORDINARY_TITLE, "Training", key="ordinary"), candidate()]
        _, seen, budget, _, _, insert = self.run_news(cands)
        self.assertEqual([c.kwargs["article_kind"] for c in budget.call_args_list], ["standard", "important_news"])
        insert.assert_called_once()
        self.assertEqual(seen, {"important"})

    def test_completed_ordinary_batch_does_not_hide_later_important_candidate(self):
        cands = [candidate(ORDINARY_TITLE, "Training", key="ordinary"), candidate()]
        _, seen, _, _, _, insert = self.run_news(cands, ordinary_remaining=10)
        self.assertEqual(insert.call_count, 2)
        self.assertEqual([c.kwargs["article_kind"] for c in insert.call_args_list], ["standard", "important_news"])
        self.assertEqual(seen, {"ordinary", "important"})

    def test_generated_important_yes_and_cached_forced_score_cannot_escalate_standard(self):
        # The fixture has generated important=yes; the source has no important event.
        _, _, _, _, _, insert = self.run_news([candidate(ORDINARY_TITLE, "Training", score=999)], ordinary_remaining=1, forced=True)
        insert.assert_called_once()
        self.assertEqual(insert.call_args.kwargs["article_kind"], "standard")
        self.assertNotIn("أخبار مهمة", insert.call_args.args[2]["labels"])

    def test_manual_force_cannot_bypass_full_standard_quota(self):
        _, _, _, model, image, insert = self.run_news([candidate(ORDINARY_TITLE, "Training", score=999)], forced=True)
        model.assert_not_called()
        image.assert_not_called()
        insert.assert_not_called()

    def test_ordinary_per_run_never_exceeds_ten_even_when_env_or_forced_urls_exceed_it(self):
        cands = [candidate(f"Liverpool bulletin topic{i}", "Training", key=f"ordinary{i}") for i in range(15)]
        _, seen, _, model, _, insert = self.run_news(cands, ordinary_remaining=10, forced=True, max_news=99)
        self.assertEqual(insert.call_count, 10)
        self.assertEqual(model.call_count, 20)
        self.assertEqual(len(seen), 10)
        self.assertTrue(all(c.kwargs["article_kind"] == "standard" for c in insert.call_args_list))

    def test_failed_ordinary_candidates_are_bounded_without_hiding_important_news(self):
        cands = [candidate("Liverpool bulletin Alpha", "Training", key="first"),
                 candidate("Liverpool bulletin Beta", "Training", key="second"), candidate()]
        _, _, budget, model, _, insert = self.run_news(cands, ordinary_remaining=10, source="Too short")
        self.assertEqual([c.kwargs["article_kind"] for c in budget.call_args_list], ["standard", "standard", "important_news"])
        self.assertEqual(seo.source_text.call_count, 3)
        model.assert_not_called()
        insert.assert_not_called()


class NewsQualityStillMandatoryTests(OfflineCase):
    def assert_held(self, **kwargs):
        _, _, _, _, image, insert = self.run_news(forced=True, **kwargs)
        image.assert_not_called()
        insert.assert_not_called()

    def test_exemption_and_force_do_not_bypass_original_600_words(self):
        data = fixtures.news_data(short=True)
        data["takeaways"] = [fixtures.words(1500)]
        self.assert_held(data=data)

    def test_exemption_and_force_do_not_bypass_verified_numbers(self):
        data = fixtures.news_data()
        data["intro"] += " 999"
        self.assert_held(data=data)

    def test_exemption_and_force_do_not_bypass_exact_source_quotes(self):
        _, extracted = fixtures.news_evidence()
        extracted["facts"][0]["evidence"] = "مقتطف مختلق غير موجود في نص المصدر ويجب حجبه قبل إنشاء المقال."
        self.assert_held(extracted=extracted)

    def test_exemption_and_force_do_not_bypass_women_in_source_or_generated_body(self):
        source, _ = fixtures.news_evidence()
        self.assert_held(source=source + "\nLiverpool Women confirmed the appointment.")

    def test_exemption_and_force_do_not_bypass_women_in_generated_body(self):
        data = fixtures.news_data()
        data["intro"] += " كرة القدم للسيدات"
        self.assert_held(data=data)

    def test_exemption_and_force_do_not_bypass_generated_duplicate_story(self):
        self.assert_held(duplicate=True)

    def test_exemption_and_force_do_not_bypass_consumed_source_key(self):
        _, _, budget, model, image, insert = self.run_news(forced=True, seen={"important"})
        budget.assert_not_called()
        model.assert_not_called()
        image.assert_not_called()
        insert.assert_not_called()

    def test_exemption_and_force_do_not_bypass_normalized_legacy_source_identity(self):
        key = hashlib.md5(seo.Q.norm_link(candidate()[1]).encode()).hexdigest()
        _, _, budget, model, _, insert = self.run_news(forced=True, seen={key})
        budget.assert_not_called()
        model.assert_not_called()
        insert.assert_not_called()

    def test_exemption_and_force_do_not_bypass_missing_section_evidence(self):
        data = fixtures.news_data()
        data["sections"][1]["source_ids"] = ["invented"]
        self.assert_held(data=data)

    def test_exemption_and_force_do_not_bypass_report_preview_or_schedule_route(self):
        data = fixtures.news_data(category="schedule")
        self.assert_held(data=data)


class CentralQualityContractTests(OfflineCase):
    def test_exempt_kind_cannot_bypass_central_six_hundred_words_or_internal_https_links(self):
        valid = "<h2>قراءة أصلية للاختبار</h2><p>" + fixtures.words(670) + "</p>" + fixtures.INTERNAL
        bad_bodies = ["<h2>عنوان</h2><p>نص قصير</p>" + fixtures.INTERNAL,
                      valid.replace(fixtures.INTERNAL, ""),
                      valid.replace("https://www.fottballcia.com/2026/11/second.html", "http://external.invalid/2026/11/second.html"),
                      valid + "<p>كرة القدم للسيدات</p>"]
        for kind in seo.EXEMPT_ARTICLE_KINDS:
            for body in bad_bodies:
                with self.subTest(kind=kind, body=body[:40]), patch.object(seo.sb, "_blogger_request") as transport:
                    with self.assertRaises(policy.PolicyError):
                        seo.publish("قراءة أصلية في أداء الفريق", body, fixtures.LABELS, article_kind=kind, draft=False)
                    transport.assert_not_called()

    def test_exempt_kind_cannot_bypass_central_three_to_five_labels(self):
        body = "<h2>قراءة أصلية للاختبار</h2><p>" + fixtures.words(670) + "</p>" + fixtures.INTERNAL
        for kind in seo.EXEMPT_ARTICLE_KINDS:
            with self.subTest(kind=kind), patch.object(seo.sb, "_blogger_request") as transport:
                with self.assertRaises(policy.PolicyError):
                    seo.publish("قراءة أصلية في أداء الفريق", body, ["تحليل"], article_kind=kind)
                transport.assert_not_called()


class ReportQuotaTests(OfflineCase):
    def test_fresh_finished_report_has_no_daily_or_shared_ordinary_quota(self):
        state = {"reports": [], "news": [], "daily": {
            seo.Q.today(): {"rep": 100, "pub": 100, "draft": 10}}}
        final = fixtures.fixture()
        for max_reports in ("0", "1", "8"):
            with self.subTest(max_reports=max_reports), patch.object(seo, "load", return_value=state), \
                    patch.object(seo, "save"), patch.object(seo.sb, "football", side_effect=[[final], []]), \
                    patch.object(seo, "_reports_loop") as loop, patch.object(seo, "_pages", return_value={}), \
                    patch.object(seo, "_page_fids", return_value=set()), \
                    patch.dict(os.environ, {"DAILY_REPORTS": "0", "MAX_REPORTS": max_reports}):
                seo.run_reports()
                self.assertEqual(loop.call_args.args[1], [final])
                self.assertEqual(loop.call_args.args[2], max(1, int(max_reports)))

    def test_ft_aet_pen_reports_route_through_exempt_budget_and_draft_insert(self):
        for status in ("FT", "AET", "PEN"):
            with self.subTest(status=status), ExitStack() as stack:
                f = fixtures.fixture()
                f["fixture"]["status"]["short"] = status
                data = fixtures.report_data()
                state = {"reports": [], "daily": {seo.Q.today(): {"rep": 50, "pub": 30, "draft": 10}}}
                for owner, name, value in ((seo.sb, "football", [f]), (seo, "match_stats", {"إجمالي التسديدات": [8, 4]}),
                                           (seo, "match_lineups", []), (seo, "match_standings", {}),
                                           (seo, "prematch_link", ""), (seo, "report_exists", False),
                                           (seo, "related_links", fixtures.INTERNAL), (seo, "extras_html", ""),
                                           (seo, "tweets_html", ""), (seo, "videos_html", "")):
                    stack.enter_context(patch.object(owner, name, return_value=value))
                stack.enter_context(patch.object(seo.Q, "proofread", side_effect=lambda value: value))
                stack.enter_context(patch.object(seo.sb, "claude", return_value=json.dumps(data)))
                stack.enter_context(patch.object(seo, "match_image", return_value=(fixtures.photo(), fixtures.photo().photo_credit)))
                budget = stack.enter_context(patch.object(seo.sb, "editorial_budget", side_effect=lambda *, article_kind:
                    copy.deepcopy(EXEMPT) if article_kind == "important_match_report" else {"remaining": 0}))
                insert = stack.enter_context(patch.object(seo.sb, "blogger", return_value={"id": "report", "status": "DRAFT"}))
                seo._reports_loop(state, [f], 1)
                insert.assert_called_once()
                budget.assert_called_once_with(article_kind="important_match_report")
                self.assertEqual(insert.call_args.kwargs["article_kind"], "important_match_report")
                self.assertEqual(insert.call_args.kwargs["isDraft"], "true")
                policy.validate_article(insert.call_args.args[2])
                self.assertEqual(state["reports"], [101])
                self.assertEqual(state["report_posts"], {"101": "report"})

    def test_nonfinal_unconfirmed_and_women_fixtures_still_cannot_generate(self):
        bad = [fixtures.fixture(status="2H"), fixtures.fixture(), fixtures.fixture()]
        bad[1]["goals"]["home"] = None
        bad[2]["teams"]["home"]["name"] = "Liverpool Women"
        for f in bad:
            with self.subTest(fixture=f), patch.object(seo.sb, "football", return_value=[f]), \
                    patch.object(seo.sb, "claude") as model, patch.object(seo, "publish") as insert:
                state = {"reports": []}
                seo._reports_loop(state, [f], 1)
                model.assert_not_called()
                insert.assert_not_called()
                self.assertEqual(state["reports"], [])

    def test_saved_report_identity_still_prevents_regeneration_at_full_quota(self):
        f = fixtures.fixture()
        with patch.object(seo.sb, "football") as api, patch.object(seo.sb, "claude") as model, \
                patch.object(seo, "publish") as insert:
            seo._reports_loop({"reports": ["101"], "report_posts": {"101": "old"}}, [f], 1)
            api.assert_not_called()
            model.assert_not_called()
            insert.assert_not_called()


if __name__ == "__main__":
    unittest.main()
