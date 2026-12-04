"""Offline RSS/coverage regressions. No real model, football API or Blogger calls."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import editorial_news_coverage as coverage
import quality as q
import seo_poster as seo
import sports_bot as sb
import test_seo_quota_v2 as quota

EXISTING_FEEDS = [
    "https://feeds.bbci.co.uk/sport/football/rss.xml",
    "https://www.skysports.com/rss/12040",
    "https://www.theguardian.com/football/championsleague/rss",
    "https://www.skysports.com/rss/11095",
    "https://www.theguardian.com/football/rss",
    "https://feeds.bbci.co.uk/sport/football/european/rss.xml",
    "https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml",
]
TRUSTED = EXISTING_FEEDS[3]
AR_TITLE = "القادسية يؤكد إصابة قائده بعد الفحص الطبي"
AR_DESC = "أعلن نادي القادسية السعودي تفاصيل إصابة قائد الفريق بعد انتهاء الفحوص الطبية."


def item(title=AR_TITLE, desc=AR_DESC, link="https://www.skysports.com/sports/news/1", category=""):
    value = ET.Element("item")
    for name, text in (("title", title), ("description", desc), ("link", link), ("pubDate", "Fri, 04 Dec 2026 15:00:00 GMT")):
        ET.SubElement(value, name).text = text
    if category:
        ET.SubElement(value, "category").text = category
    return value


def response(items=(), raw=None):
    root = ET.Element("rss")
    channel = ET.SubElement(root, "channel")
    for value in items:
        channel.append(value)
    result = io.BytesIO(ET.tostring(root) if raw is None else raw)
    result.status = 200
    return result


class AliasTests(unittest.TestCase):
    def test_qadisiyah_arabic_and_english_are_exact_curated_aliases(self):
        self.assertIn("القادسية", q.BIG_EN)
        self.assertIn("al-qadisiyah", q.BIG_EN)
        self.assertGreaterEqual(q.news_score(AR_TITLE, AR_DESC), 3)
        self.assertEqual(seo.news_article_kind(AR_TITLE, AR_DESC), "important_news")
        self.assertEqual(coverage.club_matches(AR_TITLE + AR_DESC)["Al-Qadisiyah FC"], "Saudi Arabia")
        for spelling in ("Al-Qadisiyah", "Al Qadisiyah", "Al-Qadsiah", "Al Qadsiah"):
            self.assertEqual(q.news_score(spelling + " training update"), 1)
        self.assertEqual(q.news_score("Al-Qadisiyah Al Qadisiyah training"), 1)
        self.assertEqual(q.news_score("notal-qadisiyahish training"), 0)

    def test_all_scoped_clubs_have_curated_arabic_context(self):
        for league, clubs in coverage.CLUBS.items():
            for club, aliases in clubs.items():
                arabic = next(alias for alias in aliases if any("\u0621" <= c <= "\u064a" for c in alias))
                with self.subTest(club=club):
                    self.assertIn(club, coverage.club_matches(arabic + " تدريب الفريق السعودي"))

    def test_ambiguous_saudi_names_require_context_and_egypt_is_preserved(self):
        self.assertNotIn("Al-Ahli Jeddah", coverage.club_matches("الأهلي المصري يعلن تفاصيل إصابة لاعبه"))
        self.assertIn("Al Ahly", coverage.club_matches("الأهلي المصري يعلن تفاصيل إصابة لاعبه"))
        self.assertNotIn("Al-Qadisiyah FC", coverage.club_matches("القادسية الكويتي يعلن خبر الفريق"))
        self.assertIn("Al-Qadisiyah FC", coverage.club_matches("النصر والقادسية في الدوري السعودي"))
        for club in ("الزمالك", "الوداد", "الترجي"):
            self.assertGreaterEqual(q.news_score(club + " يعلن إصابة لاعبه"), 3)

    def test_single_arabic_inter_is_not_two_milan_clubs(self):
        self.assertEqual(coverage.club_matches("إنتر ميلان يعلن إصابة لاعبه"), {"Inter": "Italy"})
        self.assertIn("AC Milan", coverage.club_matches("إيه سي ميلان يعلن إصابة لاعبه"))
        self.assertEqual(coverage.club_matches("Inter training update"), {"Inter": "Italy"})
        self.assertNotIn("Inter", coverage.club_matches("Inter Miami training update"))

    def test_existing_threshold_and_concrete_event_are_not_relaxed(self):
        self.assertEqual(seo.IMPORTANT_NEWS_SCORE, 3)
        self.assertEqual(seo.news_article_kind("الهلال السعودي والنصر السعودي والقادسية السعودي يجرون التدريبات"), "standard")
        self.assertEqual(seo.news_article_kind(AR_TITLE + " معاينة", AR_DESC), "standard")
        self.assertEqual(seo.news_article_kind("Liverpool confirm Salah injury blow", "Salah ruled out"), "important_news")
        self.assertEqual(q.news_score("Liverpool training update"), 1)

    def test_arabic_story_deduplication(self):
        self.assertTrue(q.same_story(AR_TITLE, "بعد الفحص الطبي القادسية يؤكد إصابة قائده"))
        self.assertFalse(q.same_story(AR_TITLE, "ليفربول يعلن تمديد عقد مدربه"))


class FeedCoverageTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.state = {}
        self.audit = coverage.CoverageAudit(self.state, now=datetime(2026, 12, 4, 19, 0, tzinfo=sb.TZ))
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        self.model = self.stack.enter_context(patch.object(sb, "claude", side_effect=AssertionError("No LLM")))
        self.blogger = self.stack.enter_context(patch.object(sb, "blogger", side_effect=AssertionError("No Blogger")))
        self.football = self.stack.enter_context(patch.object(sb, "football", side_effect=AssertionError("No football API")))
        self.stack.enter_context(patch.object(sb, "_http", side_effect=AssertionError("No provider HTTP")))

    def collect(self, entries, feed=TRUSTED, seen=None, recent=None):
        return seo._collect(set() if seen is None else seen, recent or [], self.audit, snapshots=[(feed, entries)])

    def test_trusted_football_feed_with_sports_url_and_curated_club_is_admitted(self):
        cands = self.collect([item()])
        self.assertEqual(len(cands), 1)
        self.assertGreaterEqual(cands[0][0], 3)
        self.audit.finish()
        self.assertEqual(self.audit.run["confirmed_drafts"], 0)
        self.model.assert_not_called()
        self.blogger.assert_not_called()
        self.football.assert_not_called()

    def test_unknown_host_or_feed_cannot_receive_sports_url_exception(self):
        for feed, link in ((TRUSTED, "https://unknown.invalid/sports/news/1"),
                           ("https://unknown.invalid/rss", "https://www.skysports.com/sports/news/1"),
                           (EXISTING_FEEDS[1], "https://www.skysports.com/sports/news/1")):
            with self.subTest(feed=feed, link=link):
                self.assertEqual(self.collect([item(link=link)], feed), [])
        self.assertFalse(coverage.football_url_allowed(TRUSTED, "https://www.skysports.com/sports/1", "ordinary sport item"))
        self.assertFalse(coverage.football_url_allowed(TRUSTED, "https://www.skysports.com.evil.invalid/sports/1", AR_TITLE, AR_DESC))

    def test_women_youth_nonfootball_and_betting_are_blocked_before_model(self):
        for suffix in (" للسيدات", " للناشئين", " فريق الشباب", " تحت 17", " under-21", " basketball", " كرة السلة", " مراهنات", " betting"):
            with self.subTest(suffix=suffix):
                title = AR_TITLE + suffix
                self.assertEqual(q.news_score(title, AR_DESC), 0)
                self.assertEqual(self.collect([item(title=title)]), [])
        for category in ("Women's football", "Youth football", "كرة اليد", "Tennis"):
            self.assertEqual(self.collect([item(category=category)]), [])
        self.model.assert_not_called()
        self.blogger.assert_not_called()
        self.football.assert_not_called()

    def test_existing_english_feed_order_and_admission_are_preserved(self):
        self.assertEqual(sb.NEWS_FEEDS[:7], EXISTING_FEEDS)
        self.assertLessEqual(len(sb.NEWS_FEEDS) - 7, 2)
        self.assertFalse(any("espn" in url or "twitter" in url or "x.com" in url for url in sb.NEWS_FEEDS))
        for feed in EXISTING_FEEDS:
            entry = item(title="Liverpool confirm Salah injury blow", desc="Salah is ruled out following medical tests and the club announcement.",
                         link="https://www.bbc.co.uk/sport/football/articles/unique")
            self.assertEqual(len(self.collect([entry], feed)), 1)

    def test_duplicate_rss_observation_does_not_erase_eligible_candidate(self):
        entry = item()
        cands = seo._collect(set(), [], self.audit, snapshots=[(TRUSTED, [entry]), (EXISTING_FEEDS[0], [entry])])
        self.assertEqual(len(cands), 1)
        record = self.audit.day["candidates"][cands[0][2]]
        self.assertTrue(record["eligible"])
        self.assertEqual(record["reason"], "eligible")
        self.assertEqual(len(record["feed_observations"]), 2)
        self.assertEqual(self.audit.run["eligible_candidates"], 1)

    def test_arabic_duplicates_and_legacy_normalized_seen_are_excluded(self):
        entry = item()
        seen = {hashlib.md5(q.norm_link(entry.findtext("link")).encode()).hexdigest()}
        self.assertEqual(self.collect([entry], seen=seen), [])
        self.assertEqual(self.collect([entry], recent=["بعد الفحص الطبي القادسية يؤكد إصابة قائده"]), [])

    def test_read_feeds_once_health_and_zero_fresh_are_persisted(self):
        with patch.object(sb, "NEWS_FEEDS", EXISTING_FEEDS[:2]), patch.object(seo.urllib.request, "urlopen", side_effect=[response(), response(raw=b"not XML")]) as transport:
            self.assertEqual(seo._collect(set(), [], self.audit), [])
        self.assertEqual(transport.call_count, 2)
        self.audit.finish()
        self.assertEqual(self.audit.run["feeds_checked"], 2)
        self.assertEqual(self.audit.run["feeds_ok"], 1)
        self.assertTrue(self.audit.run["zero_fresh_candidates"])
        self.assertEqual(self.audit.day["feeds"][EXISTING_FEEDS[1]]["status"], "failed")
        with tempfile.TemporaryDirectory() as directory:
            coverage.persist(self.state, directory)
            saved = json.loads((Path(directory) / "data/news_coverage/2026-12-04.json").read_text())
        self.assertIn("does not prove absence", saved["limitation"])
        self.assertEqual(saved["approved_clubs"]["Al-Qadisiyah FC"]["observed_candidates"], 0)
        self.model.assert_not_called()
        self.blogger.assert_not_called()

    def test_forced_run_reuses_same_rss_bytes_for_coverage(self):
        with patch.object(sb, "NEWS_FEEDS", [TRUSTED]), patch.object(seo.urllib.request, "urlopen", return_value=response([item()])) as transport:
            result = seo._forced([item().findtext("link")], self.audit)
        self.assertEqual(len(result), 1)
        transport.assert_called_once()
        self.assertEqual(self.audit.run["feeds_checked"], 1)

    def test_forced_unknown_sports_url_and_women_category_are_not_exceptions(self):
        entries = [item(category="Women's football")]
        with patch.object(sb, "NEWS_FEEDS", [TRUSTED]), patch.object(seo.urllib.request, "urlopen", return_value=response(entries)):
            result = seo._forced([item().findtext("link"), "https://unknown.invalid/sports/news/2"], self.audit)
        self.assertEqual(result, [])
        self.model.assert_not_called()
        self.blogger.assert_not_called()

    def test_next_riyadh_day_does_not_inherit_candidates_or_success(self):
        self.collect([item()])
        later = coverage.CoverageAudit(self.state, now=datetime(2026, 12, 4, 21, 0, tzinfo=sb.TZ))
        self.assertEqual(len(later.day["runs"]), 2)
        next_day = coverage.CoverageAudit(self.state, now=datetime(2026, 12, 5, 0, 1, tzinfo=sb.TZ))
        self.assertEqual(next_day.day["candidates"], {})
        self.assertEqual(next_day.run["confirmed_drafts"], 0)
        self.assertIn("2026-12-04", self.state["news_coverage"])

    def test_interrupted_run_is_saved_without_fake_success(self):
        with tempfile.TemporaryDirectory() as directory:
            coverage.persist(self.state, directory)
            saved = json.loads((Path(directory) / "data/news_coverage/2026-12-04.json").read_text())
        self.assertEqual(saved["runs"][-1]["status"], "interrupted")
        self.assertEqual(saved["runs"][-1]["confirmed_drafts"], 0)

    def test_success_requires_actual_draft_id_and_survives_rescan(self):
        cands = self.collect([item()])
        key = cands[0][2]
        for post in (None, {}, {"id": "x"}, {"id": "x", "status": "LIVE"}):
            with self.assertRaises(ValueError):
                self.audit.outcome(key, "confirmed_draft", post=post)
        self.audit.outcome(key, "confirmed_draft", post={"id": "real-response", "status": "DRAFT"})
        self.collect([item()], seen={key})
        self.audit.finish()
        self.assertEqual(self.audit.day["candidates"][key]["post_id"], "real-response")
        self.assertEqual(self.audit.day["approved_clubs"]["Al-Qadisiyah FC"]["confirmed_drafts"], 1)


class GenerationSuccessTests(quota.OfflineCase):
    def test_none_publish_return_and_stale_last_post_are_not_success(self):
        seo._last["post"] = {"id": "stale", "status": "DRAFT"}
        with patch.object(seo, "publish", return_value=None):
            state, seen, _, _, _, insert = self.run_news()
        self.assertEqual(seen, set())
        self.assertEqual(seo.Q.day_counts(state)["draft"], 10)
        self.assertEqual(state["news_coverage"][q.today()]["runs"][-1]["confirmed_drafts"], 0)
        insert.assert_not_called()

    def test_actual_draft_response_not_model_success_counts(self):
        state, seen, _, _, _, insert = self.run_news()
        insert.assert_called_once()
        self.assertEqual(seen, {"important"})
        self.assertEqual(state["news_coverage"][q.today()]["runs"][-1]["confirmed_drafts"], 1)


class WorkflowPreservationTests(unittest.TestCase):
    def test_only_coverage_artifact_and_state_recovery_are_added(self):
        workflow = (ROOT / ".github/workflows/seo.yml").read_text()
        self.assertIn('cron: "17 * * * *"', workflow)
        self.assertIn("group: seo-posts\n  cancel-in-progress: false", workflow)
        self.assertIn("MAX_NEWS: '1'", workflow)
        self.assertIn("MAX_REPORTS: '1'", workflow)
        for name in ("DAILY_REPORTS", "DAILY_LIVE_TOTAL", "DAILY_NEWS", "DAILY_DRAFTS"):
            self.assertIn(name + ": '10'", workflow)
        self.assertIn("data/news_coverage/*.json", workflow)
        self.assertIn("data/seo_state.json data/news_coverage img", workflow)
        self.assertIn("if [ -d data/news_coverage ]; then git add data/news_coverage; fi", workflow)
        self.assertIn("daily-news-coverage-${{ github.run_id }}-${{ github.run_attempt }}", workflow)


if __name__ == "__main__":
    unittest.main()
