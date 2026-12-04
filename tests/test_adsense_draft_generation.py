"""Offline Dec-3 policy regressions; no provider, network write, or real post.

Synthetic words below are test counters, not generated editorial content.
"""
from contextlib import ExitStack
import copy
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import seo_poster as seo
import important_preview_content as preview
import editorial_policy as policy
from article_photo import ArticleImage

NOW = datetime(2026, 12, 3, 12, tzinfo=seo.sb.TZ)
LABELS = ["تحليل", "الدوري الإنجليزي", "ليفربول"]
INTERNAL = ('<h2>قراءات سابقة</h2><p><a href="https://www.fottballcia.com/2026/12/first.html">قراءة أولى</a>'
            ' · <a href="https://www.fottballcia.com/2026/11/second.html">قراءة ثانية</a></p>')


def words(count=110, offset=0):
    alphabet = "ابتثجحخدذرزسشصضطظعغفقكلمنهوي"
    def token(n):
        out = ""
        while True:
            out = alphabet[n % len(alphabet)] + out
            n //= len(alphabet)
            if not n:
                return "اختبار" + out
    return " ".join(token(i + offset) for i in range(count))


def fixture(status="FT", fid=101, date=None):
    return {"fixture": {"id": fid, "date": date or (NOW - timedelta(hours=2)).isoformat(),
                        "status": {"short": status}, "venue": {"name": "Anfield", "city": "Liverpool"}},
            "league": {"id": 39, "name": "Premier League", "season": 2026, "round": "Regular Season - 14"},
            "teams": {"home": {"id": 40, "name": "Liverpool"}, "away": {"id": 42, "name": "Arsenal"}},
            "goals": {"home": 2, "away": 1} if status == "FT" else {"home": None, "away": None},
            "events": [], "score": {"halftime": {"home": 1, "away": 0}}}


def photo():
    return ArticleImage("https://images.invalid/article-photo-v1.jpg", {
        "policy": "photo-v1", "kind": "photo", "subject": "Anfield", "subject_kind": "venue",
        "source": "https://commons.wikimedia.org/wiki/File:Anfield.jpg", "credit": "Test photographer",
        "license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0/"},
        '<a rel="license" href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>')


def report_data(short=False):
    return {"intro": words(80), "home_ar": "ليفربول", "away_ar": "آرسنال", "description": "قراءة في أداء الفريقين وحدود الأرقام المتاحة.",
            "first_half": [words(80, 100)], "second_half": [words(80, 200)],
            "analysis": [words(160, 300), words(170, 500)] if not short else [words(10, 300)],
            "conclusion": words(80, 800)}


def news_evidence():
    quotes = ["أكد النادي في بيانه الرسمي استمرار العمل مع المدرب الحالي دون تعديل الجهاز الفني.",
              "شرح المدرب في المؤتمر الصحفي أن القائمة الحالية ستبقى أساس العمل في المرحلة المقبلة.",
              "ذكر البيان أن مراجعة الخيارات الرياضية ستجري داخل النادي ولا تتضمن إعلان تعاقدات جديدة.",
              "أوضح المتحدث أن القرارات الفنية ستخضع لتقييم الجهاز المختص قبل عرض أي خطوات لاحقة."]
    source = "\n".join(quotes) + "\n" + words(220, 1500)
    extracted = {"blocked": False, "angle": "كيف تتحدد حدود القرار الفني؟",
                 "facts": [{"statement": q, "evidence": q} for q in quotes]}
    return source, extracted


def news_data(short=False, category="statement"):
    return {"title": "ليفربول وحدود القرار الفني: قراءة في بيان النادي", "intro": words(80),
            "description": "قراءة تحليلية في حدود القرار الفني وفق بيان النادي وتصريحات المدرب.",
            "category": category, "article_type": "news", "talk_today": "نعم", "confirmed": "نعم", "important": "نعم",
            "analysis_question": "كيف نفهم نطاق القرار؟", "reader_benefit": "التمييز بين القرار المؤكد وتفسيره",
            "sections": [{"heading": "أساس البيان", "kind": "facts", "source_ids": ["F1"], "paragraphs": [words(80, 100)]},
                         {"heading": "دلالة القرار", "kind": "analysis", "source_ids": ["F1", "F2"], "paragraphs": [words(170 if not short else 5, 300)]},
                         {"heading": "حدود الاستنتاج", "kind": "analysis", "source_ids": ["F3", "F4"], "paragraphs": [words(190 if not short else 5, 600)]}],
            "conclusion": words(90, 1000), "tags": ["ليفربول", "الدوري الإنجليزي", "تحليل فني"],
            "teams_en": ["Liverpool"], "takeaways": [words(400, 2000)]}


class OfflineCase(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for owner, name in ((seo.sb, "_http"), (seo.urllib.request, "urlopen")):
            self.stack.enter_context(patch.object(owner, name, side_effect=AssertionError("No real network")))
        self.stack.enter_context(patch.dict(os.environ, {"REPORT_DRY": "0", "FORCE_URLS": "", "MAX_NEWS": "1"}))
        self.stack.enter_context(patch.object(seo, "DRY", False))


class DraftInsertionTests(OfflineCase):
    def test_english_slug_never_requires_live_patch_or_revert_even_with_overrides(self):
        for flag in (None, False, True):
            with self.subTest(flag=flag), patch.object(seo, "DRAFT", False), \
                    patch.dict(os.environ, {"SEO_DRAFT": "0"}), \
                    patch.object(seo.sb, "blogger", return_value={"id": "new", "status": "DRAFT"}) as insert, \
                    patch.object(seo.sb, "publish", side_effect=AssertionError("No untyped insertion")) as api:
                seo.publish("ليفربول يراجع أداء الفريق", "<p>نص اختباري.</p>", LABELS,
                            slug="liverpool new analysis", draft=flag)
            self.assertEqual(insert.call_args.args[:2], ("/posts/", "POST"))
            self.assertEqual(insert.call_args.args[2]["title"], "ليفربول يراجع أداء الفريق")
            self.assertEqual(insert.call_args.args[2]["status"], "DRAFT")
            self.assertEqual(insert.call_args.kwargs["isDraft"], "true")
            self.assertEqual(insert.call_args.kwargs["article_kind"], "standard")
            api.assert_not_called()

    def test_real_guard_receives_only_a_draft_creation_request(self):
        calls = []
        def transport(path, method="GET", data=None, **params):
            calls.append((path, method, copy.deepcopy(data), params))
            if method == "GET":
                return {"items": []}
            self.assertEqual(data["status"], "DRAFT")
            self.assertEqual(params["isDraft"], "true")
            return {"id": "created-here", "status": "DRAFT"}
        body = "<h2>تحليل أصلي للاختبار</h2><p>" + words(670) + "</p>" + INTERNAL
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(policy, "_ledger_path", return_value=Path(tmp) / "ledger.json"), \
                patch.object(policy, "_now", return_value=NOW), \
                patch.dict(os.environ, {"BLOGGER_BLOG_ID": "offline-blog", "SEO_DRAFT": "0"}), \
                patch.object(seo.sb, "_blogger_request", side_effect=transport):
            seo.publish("ليفربول يراجع أداء الفريق", body, LABELS, slug="english slug", draft=False)
        writes = [call for call in calls if call[1] != "GET"]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][0].rstrip("/"), "/posts")
        self.assertEqual(writes[0][2]["title"], "ليفربول يراجع أداء الفريق")
        self.assertTrue(all("revert" not in call[0] and "publish" not in call[0] for call in calls))

    def test_dry_is_not_permission_for_any_insert_or_budget_write(self):
        with patch.object(seo, "DRY", True), patch.object(seo.sb, "blogger") as insert, \
                patch.object(seo.sb, "editorial_budget") as budget:
            seo.publish("تحليل أداء الفريق", "<p>مرشح محلي.</p>", LABELS, slug="test analysis", draft=False)
            self.assertEqual(seo.remaining_articles(), 10)
        insert.assert_not_called()
        budget.assert_not_called()

    def test_description_never_exceeds_central_150_character_limit(self):
        with patch.object(seo.sb, "blogger", return_value={"id": "new", "status": "DRAFT"}):
            seo.publish("تحليل أداء الفريق", "<p>نص.</p>", LABELS, description="وصف " * 40)
        self.assertLessEqual(len(seo._last["description"]), 150)


class EvidenceTests(OfflineCase):
    def test_exact_quotes_and_bounded_urls_are_preserved(self):
        source, extracted = news_evidence()
        with patch.object(seo.sb, "claude", return_value=json.dumps(extracted)):
            result = seo.verified_news_basis(source, "https://source.invalid/football/article")
        self.assertEqual(len(result["facts"]), 4)
        self.assertEqual(result["facts"][0]["id"], "F1")
        self.assertTrue(all(row["url"] == "https://source.invalid/football/article" for row in result["facts"]))

    def test_fake_quote_duplicate_quote_and_invented_number_are_refused(self):
        source, extracted = news_evidence()
        variants = []
        fake = copy.deepcopy(extracted)
        fake["facts"][0]["evidence"] = "اقتباس مصنوع لم يظهر في نص المصدر ويجب ألا يمر إلى الكاتب."
        variants.append(fake)
        fake = copy.deepcopy(extracted)
        fake["facts"][1] = fake["facts"][0]
        variants.append(fake)
        fake = copy.deepcopy(extracted)
        fake["facts"][0]["statement"] += " 999"
        variants.append(fake)
        for variant in variants:
            with self.subTest(variant=variant), patch.object(seo.sb, "claude", return_value=json.dumps(variant)):
                with self.assertRaises(ValueError):
                    seo.verified_news_basis(source, "https://source.invalid/article")

    def test_non_https_or_insufficient_basis_is_refused(self):
        source, extracted = news_evidence()
        with patch.object(seo.sb, "claude") as model:
            with self.assertRaises(ValueError):
                seo.verified_news_basis(source, "http://source.invalid/article")
        model.assert_not_called()
        for change in ({"blocked": True}, {**extracted, "facts": extracted["facts"][:3]}):
            with patch.object(seo.sb, "claude", return_value=json.dumps(change)):
                with self.assertRaises(ValueError):
                    seo.verified_news_basis(source, "https://source.invalid/article")

    def test_prose_excludes_lists_metadata_markup_and_duplicate_paragraphs(self):
        data = {"intro": "نثر أصلي قصير", "sections": [{"heading": words(800), "paragraphs": ["نثر أصلي قصير"]}],
                "tags": [words(900)], "takeaways": [words(800)], "description": words(800)}
        self.assertEqual(seo.original_prose(data), "نثر أصلي قصير")
        self.assertLess(len(seo.original_prose(data, report=True).split()), 600)

    def test_stats_follow_exact_team_ids_and_unknown_is_not_zero(self):
        rows = [{"team": {"id": 42}, "statistics": [{"type": "Total Shots", "value": 7}]},
                {"team": {"id": 40}, "statistics": [{"type": "Total Shots", "value": None}]}]
        with patch.object(seo.sb, "football", return_value=rows):
            self.assertEqual(seo.match_stats(101, home_id=40, away_id=42)["إجمالي التسديدات"], [None, 7])
            self.assertEqual(seo.match_stats(101, home_id=40, away_id=99), {})

    def test_lineups_are_mapped_by_exact_team_identity_not_array_position(self):
        rows = [{"team": {"id": 42, "name": "Arsenal"}, "formation": "4-4-2"},
                {"team": {"id": 40, "name": "Liverpool"}, "formation": "4-3-3"}]
        with patch.object(seo.sb, "football", return_value=rows):
            result = seo.match_lineups(101, home_id=40, away_id=42)
            self.assertEqual([row["team"] for row in result], ["Liverpool", "Arsenal"])
            self.assertEqual(seo.match_lineups(101, home_id=40, away_id=99), [])

    def test_only_actual_internal_article_permalinks_become_related_links(self):
        rows = [{"title": "صفحة", "url": "https://www.fottballcia.com/p/match.html"},
                {"title": "خارجي", "url": "https://evil.invalid/2026/12/article.html"},
                {"title": "تحليل أول", "url": "http://fottballcia.com/2026/12/first.html"},
                {"title": "مكرر", "url": "https://www.fottballcia.com/2026/12/first.html"},
                {"title": "تحليل ثان", "url": "https://www.fottballcia.com/2026/11/second.html"}]
        with patch.object(seo.sb, "blogger", return_value={"items": rows}):
            result = seo.related_links("تحليل")
        self.assertEqual(result.count("<a "), 2)
        self.assertNotIn("http://", result)
        self.assertNotIn("/p/", result)

    def test_fallback_graphics_and_nonfree_photos_are_not_licensed_photos(self):
        seo.require_licensed_photo(photo())
        for image in ("https://images.invalid/plain.jpg", ArticleImage("https://images.invalid/logo.jpg", {"kind": "teams"}),
                      ArticleImage("https://images.invalid/bad.jpg", {**photo().photo_metadata, "license": "All rights reserved"})):
            with self.assertRaises(ValueError):
                seo.require_licensed_photo(image)


class ReportGenerationTests(OfflineCase):
    def run_report(self, data, *, reviewer_error=False, budget=3):
        f = fixture()
        for owner, name, value in ((seo.sb, "football", [f]), (seo, "match_stats", {"إجمالي التسديدات": [8, 4]}),
                                   (seo, "match_lineups", []), (seo, "match_standings", {}),
                                   (seo, "prematch_link", ""), (seo, "report_exists", False),
                                   (seo, "related_links", INTERNAL), (seo.sb, "editorial_budget", {"remaining": budget})):
            self.stack.enter_context(patch.object(owner, name, return_value=value))
        self.stack.enter_context(patch.object(seo.Q, "proofread", side_effect=lambda value: value))
        model = self.stack.enter_context(patch.object(seo.sb, "claude", side_effect=[json.dumps(data), RuntimeError("offline reviewer")] if reviewer_error else None,
                                                       return_value=json.dumps(data)))
        image = self.stack.enter_context(patch.object(seo, "match_image", return_value=(photo(), photo().photo_credit)))
        insert = self.stack.enter_context(patch.object(seo.sb, "blogger", return_value={"id": "report-draft", "status": "DRAFT"}))
        state = {"reports": []}
        seo._reports_loop(state, [f], 1)
        return state, model, image, insert

    def test_eligible_report_is_only_draft_with_citations_brand_and_original_prose(self):
        state, model, image, insert = self.run_report(report_data())
        insert.assert_called_once()
        self.assertEqual(insert.call_args.kwargs["isDraft"], "true")
        self.assertEqual(insert.call_args.kwargs["article_kind"], "important_match_report")
        payload = insert.call_args.args[2]
        body = payload["content"]
        policy.validate_article(payload)
        self.assertIn("Footballcia", body)
        self.assertNotIn("عالم المستديرة", body)
        self.assertIn("https://v3.football.api-sports.io/fixtures/statistics?fixture=101", body)
        self.assertEqual(state["reports"], [101])
        self.assertIn("650-850", model.call_args_list[0].args[0])
        self.assertNotIn("500 و800", model.call_args_list[0].args[0])

    def test_short_report_is_held_without_done_marker_or_image(self):
        data = report_data(short=True)
        data["highlights"] = [words(1500)]
        state, _, image, insert = self.run_report(data)
        self.assertEqual(state["reports"], [])
        image.assert_not_called()
        insert.assert_not_called()

    def test_long_result_narrative_is_not_a_substitute_for_original_analysis(self):
        data = report_data()
        data["intro"] = words(650, 3000)
        data["analysis"] = ["قراءة قصيرة", "استنتاج قصير"]
        state, _, image, insert = self.run_report(data)
        self.assertEqual(state["reports"], [])
        image.assert_not_called()
        insert.assert_not_called()

    def test_missing_reviewer_fails_closed(self):
        state, _, image, insert = self.run_report(report_data(), reviewer_error=True)
        self.assertEqual(state["reports"], [])
        image.assert_not_called()
        insert.assert_not_called()

    def test_zero_shared_budget_does_not_call_model_or_image(self):
        _, model, image, insert = self.run_report(report_data(), budget=0)
        model.assert_not_called()
        image.assert_not_called()
        insert.assert_not_called()

    def test_missing_player_statistics_never_claims_man_of_the_match(self):
        facts = seo.match_facts(fixture())
        data = {"intro": "وقائع المباراة", "star_ar": "لاعب مزعوم", "star_reason": "أفضل لاعب بلا أرقام"}
        with patch.object(seo, "tweets_html", return_value=""), patch.object(seo, "videos_html", return_value=""), patch.object(seo, "extras_html", return_value=""):
            body = seo.report_html(facts, data, "الدوري الإنجليزي")
        self.assertNotIn("نجم المباراة", body)
        self.assertNotIn("لاعب مزعوم", body)


class NewsGenerationTests(OfflineCase):
    def run_news(self, *, forced=False, short=False, category="statement", budget=3, count=0, altered=None):
        source, extracted = news_evidence()
        data = news_data(short=short, category=category)
        if altered:
            altered(data)
        candidates = [(3, "https://source.invalid/football/article", "key", "Club decision", "Official statement")]
        self.stack.enter_context(patch.dict(os.environ, {"FORCE_URLS": candidates[0][1] if forced else "", "DAILY_DRAFTS": "0", "DAILY_LIVE_TOTAL": "999"}))
        for owner, name, value in ((seo, "_collect", candidates), (seo, "_forced", candidates),
                                   (seo, "supplement_feeds", {"candidates": [], "source_text": {}, "health": {"status": "offline_fixture"}}),
                                   (seo.Q, "site_titles", []), (seo, "source_text", source),
                                   (seo.Q, "dup_site", False), (seo, "ai_dup", False),
                                   (seo, "related_links", INTERNAL), (seo.sb, "editorial_budget", {"remaining": budget})):
            self.stack.enter_context(patch.object(owner, name, return_value=value))
        self.stack.enter_context(patch.object(seo.Q, "proofread", side_effect=lambda value: value))
        model = self.stack.enter_context(patch.object(seo.sb, "claude", side_effect=[json.dumps(extracted), json.dumps(data)]))
        image = self.stack.enter_context(patch.object(seo, "news_image", return_value=(photo(), photo().photo_credit)))
        insert = self.stack.enter_context(patch.object(seo.sb, "blogger", return_value={"id": "news-draft", "status": "DRAFT"}))
        state = {"reports": [], "news": [], "daily": {seo.Q.today(): {"rep": count, "pub": 0, "draft": 0}}}
        seen = set()
        seo._news_loop(seen, state)
        return state, seen, model, image, insert

    def test_normal_news_is_original_cited_and_draft_despite_live_overrides(self):
        state, seen, model, image, insert = self.run_news()
        insert.assert_called_once()
        self.assertEqual(insert.call_args.kwargs["isDraft"], "true")
        self.assertEqual(insert.call_args.kwargs["article_kind"], "standard")
        payload = insert.call_args.args[2]
        body = payload["content"]
        policy.validate_article(payload)
        self.assertIn("المصدر [F1]", body)
        self.assertIn("قراءة Footballcia", body)
        self.assertTrue(3 <= len(payload["labels"]) <= 5)
        self.assertEqual(seen, {"key"})
        self.assertEqual(seo.Q.day_counts(state)["draft"], 1)
        self.assertEqual(seo.Q.day_counts(state)["pub"], 0)
        self.assertIn("650-850", model.call_args_list[1].args[0])
        self.assertNotIn("350 إلى 500", model.call_args_list[1].args[0])

    def test_forced_news_is_not_a_live_or_quality_exception(self):
        _, _, _, _, insert = self.run_news(forced=True)
        insert.assert_called_once()
        self.assertEqual(insert.call_args.kwargs["isDraft"], "true")
        self.assertEqual(insert.call_args.args[2]["status"], "DRAFT")

    def test_short_forced_news_is_held_and_not_consumed_even_with_large_lists(self):
        _, seen, _, image, insert = self.run_news(forced=True, short=True)
        self.assertEqual(seen, set())
        image.assert_not_called()
        insert.assert_not_called()

    def test_forced_schedule_category_cannot_bypass_ban(self):
        _, _, _, image, insert = self.run_news(forced=True, category="schedule")
        image.assert_not_called()
        insert.assert_not_called()

    def test_forced_women_category_cannot_bypass_ban(self):
        _, _, _, image, insert = self.run_news(forced=True, category="women")
        image.assert_not_called()
        insert.assert_not_called()

    def test_match_preview_cannot_enter_through_forced_news(self):
        _, _, _, image, insert = self.run_news(forced=True, altered=lambda data: data.update(article_type="match_preview"))
        image.assert_not_called()
        insert.assert_not_called()

    def test_invented_number_after_extraction_is_refused(self):
        _, seen, _, image, insert = self.run_news(altered=lambda data: data.update(intro=data["intro"] + " 999"))
        self.assertEqual(seen, set())
        image.assert_not_called()
        insert.assert_not_called()

    def test_invented_number_in_takeaways_is_not_exempt_from_fact_check(self):
        _, seen, _, image, insert = self.run_news(altered=lambda data: data.update(takeaways=["نسبة مزعومة 999"]))
        self.assertEqual(seen, set())
        image.assert_not_called()
        insert.assert_not_called()

    def test_zero_standard_budget_applies_to_forced_ordinary_news(self):
        _, _, model, image, insert = self.run_news(forced=True, budget=0)
        model.assert_not_called()
        image.assert_not_called()
        insert.assert_not_called()

    def test_legacy_three_articles_do_not_override_typed_budget(self):
        state, seen, model, image, insert = self.run_news(forced=True, count=3)
        self.assertEqual(model.call_count, 2)
        image.assert_called_once()
        insert.assert_called_once()
        self.assertEqual(seen, {"key"})
        self.assertEqual(seo.Q.day_counts(state), {"rep": 3, "pub": 0, "draft": 1})


class HeldPreviewTests(OfflineCase):
    def make_facts(self, rich=False):
        f = fixture("NS", date=(NOW + timedelta(hours=12)).isoformat())
        facts = {"fixture": f, "injuries": [], "recent": {}, "lineups": {}, "h2h": [],
                 "standings": {}, "scorers": {}, "unavailable": [], "channel_registry": {}}
        if rich:
            facts["recent"] = {"40": [fixture(fid=80, date=(NOW - timedelta(days=2)).isoformat())],
                               "42": [fixture(fid=81, date=(NOW - timedelta(days=3)).isoformat())]}
            facts["standings"] = {"40": {"rank": 1, "points": 30}, "42": {"rank": 2, "points": 29}}
        return facts

    def test_empty_context_is_explicitly_held_with_inspectable_candidate(self):
        with patch.object(preview.pv, "names", return_value={}), patch.object(preview, "_now", return_value=NOW), \
                patch.object(preview.sb, "claude", side_effect=AssertionError("No model in deterministic context")), \
                patch.object(preview.sb, "football", side_effect=AssertionError("No API in renderer")):
            with self.assertRaises(preview.PreviewPolicyBlocked) as held:
                preview.render_preview(self.make_facts(), ["مباراة كبرى"], NOW)
        candidate = held.exception.candidate
        self.assertTrue(candidate["blocked"])
        self.assertEqual(candidate["original_prose_words"], 0)
        self.assertIn("missing-verified-analysis-basis", candidate["blocked_reasons"])
        self.assertIn("Footballcia", candidate["body"])
        self.assertNotIn("عالم المستديرة", candidate["body"])
        self.assertLessEqual(len(candidate["title"]), 60)
        for name in ("events", "lineups", "reportlink"):
            self.assertIn("<!-- important-preview:section=" + name + " -->", candidate["body"])

    def test_rich_deterministic_context_cannot_be_padded_into_an_article(self):
        facts = self.make_facts(rich=True)
        original = copy.deepcopy(facts)
        with patch.object(preview.pv, "names", return_value={}), patch.object(preview, "_now", return_value=NOW):
            analysis = preview.build_analysis(facts)
            with self.assertRaises(preview.PreviewPolicyBlocked) as held:
                preview.render_preview(facts, [words(1000)], NOW)
        self.assertTrue(analysis["blocked"])
        self.assertLess(analysis["original_prose_words"], 600)
        self.assertEqual({row["fixture_id"] for row in analysis["basis"]}, {"80", "81"})
        self.assertNotIn("missing-verified-analysis-basis", analysis["blocked_reasons"])
        self.assertTrue(held.exception.candidate["blocked"])
        self.assertEqual(facts, original)


if __name__ == "__main__":
    unittest.main()
