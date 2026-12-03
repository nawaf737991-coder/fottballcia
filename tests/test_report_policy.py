"""Major-only report policy, factual headlines and read-only deduplication.

All provider/model/publish operations are mocked; these tests never publish.
"""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seo_poster as sp
from match_titles import report_title
from article_photo import ArticleImage


def fixture_words(count, offset=0):
    """Unique alphabetic counters for offline length tests, not editorial prose."""
    def token(n):
        out = ''
        while True:
            out = chr(0x0628 + n % 5) + out
            n //= 5
            if not n:
                return 'اختبار' + out
    return ' '.join(token(i + offset) for i in range(count))


def report_fixture_data():
    return {'intro': fixture_words(80), 'home_ar': 'ليفربول', 'away_ar': 'آرسنال',
            'description': 'قراءة موثقة في المباراة وحدود البيانات.',
            'first_half': [fixture_words(80, 100)], 'second_half': [fixture_words(80, 200)],
            'analysis': [fixture_words(180, 300), fixture_words(190, 500)],
            'conclusion': fixture_words(80, 800)}


def licensed_photo():
    return ArticleImage('https://images.invalid/report-photo-v1.jpg', {
        'kind': 'photo', 'source': 'https://commons.wikimedia.org/wiki/File:Anfield.jpg',
        'license': 'CC BY-SA 4.0', 'license_url': 'https://creativecommons.org/licenses/by-sa/4.0/'})


def fixture(home="Liverpool", away="Arsenal", gh=2, ga=1, status="FT", fid=999999101,
            lid=39, league="Premier League", round_="Regular Season - 14"):
    return {
        "fixture": {"id": fid, "status": {"short": status},
                    "date": (datetime.now(sp.sb.TZ) - timedelta(minutes=100)).isoformat()},
        "teams": {"home": {"id": 40, "name": home}, "away": {"id": 42, "name": away}},
        "league": {"id": lid, "name": league, "round": round_, "season": 2026},
        "goals": {"home": gh, "away": ga},
        "score": {"halftime": {"home": 1, "away": 0}, "penalty": {"home": None, "away": None}},
        "events": [],
    }


def ordinary_fixtures():
    red = fixture("Brentford", "Fulham", gh=1, ga=0, fid=999999103)
    red["events"] = [{"type": "Card", "detail": "Red Card", "team": {"id": 40},
                      "time": {"elapsed": 20}, "player": {"name": "A Player"}}]
    return [
        fixture("Brentford", "Fulham", gh=4, ga=2, fid=999999102),
        red,
        fixture("Liverpool", "Fulham", gh=4, ga=0, fid=999999104),
        fixture("Minnow FC", "Small United", gh=2, ga=1, fid=999999105,
                lid=2, league="UEFA Champions League", round_="League Stage - 5"),
        fixture("Minnow FC", "Small United", gh=2, ga=2, status="PEN", fid=999999106),
    ]


class MajorReportPolicyTests(unittest.TestCase):
    def test_run_reports_prefilters_events_one_big_and_page_bypass(self):
        allowed = fixture()
        rejected = ordinary_fixtures()
        women = fixture("Liverpool Women", "Arsenal Women", fid=999999107)
        state = {"reports": [], "news": []}
        pages = {str(f["fixture"]["id"]): {"home_ar": "فريق", "final": False} for f in rejected}
        with patch.object(sp, "load", return_value=state), \
                patch.object(sp, "save") as save, \
                patch.object(sp.sb, "football", side_effect=[[allowed, *rejected, women], []]), \
                patch.object(sp, "_pages", return_value=pages), \
                patch.object(sp, "_page_fids", return_value=set(pages)), \
                patch.object(sp, "_reports_loop") as loop, \
                patch.object(sp.Q, "report_notable", side_effect=AssertionError("old event filter used")), \
                patch.object(sp, "publish") as publish, \
                patch.dict(os.environ, {"DAILY_REPORTS": "4", "MAX_REPORTS": "3", "DAILY_LIVE_TOTAL": "60"}):
            sp.run_reports()
        self.assertEqual(loop.call_args.args[1], [allowed])
        self.assertEqual(state["reports"], [])
        save.assert_called_once_with(state)
        publish.assert_not_called()

    def test_authoritative_filter_not_a_hardcoded_league_allowlist(self):
        final = fixture("Crystal Palace", "Nottingham Forest", lid=45, league="FA Cup", round_="Final")
        with patch.object(sp, "load", return_value={"reports": [], "news": []}), \
                patch.object(sp, "save"), \
                patch.object(sp.sb, "football", side_effect=[[final], []]), \
                patch.object(sp, "_reports_loop") as loop, \
                patch.object(sp, "_pages", return_value={}), \
                patch.object(sp, "_page_fids", return_value=set()), \
                patch.dict(os.environ, {"DAILY_REPORTS": "4", "MAX_REPORTS": "1", "DAILY_LIVE_TOTAL": "60"}):
            sp.run_reports()
        self.assertEqual(loop.call_args.args[1], [final])

    def test_loop_rejects_ordinary_even_with_prior_or_final_page_without_marking_done(self):
        for f in ordinary_fixtures():
            for pg in (None, {"final": False}, {"final": True}):
                fid = f["fixture"]["id"]
                with self.subTest(fid=fid, page=pg), \
                        patch.object(sp.sb, "football", return_value=[f]), \
                        patch.object(sp.sb, "claude") as writer, \
                        patch.object(sp, "match_facts") as facts, \
                        patch.object(sp.Q, "report_notable", side_effect=AssertionError("old event filter used")), \
                        patch.object(sp, "publish") as publish:
                    state = {"reports": []}
                    sp._reports_loop(state, [f], 1, pages={str(fid): pg} if pg else {})
                self.assertEqual(state, {"reports": []})
                writer.assert_not_called()
                facts.assert_not_called()
                publish.assert_not_called()

    def test_rechecked_fixture_not_cached_candidate_controls_eligibility(self):
        original = fixture()
        revised = fixture("Liverpool", "Fulham")
        with patch.object(sp.sb, "football", return_value=[revised]), \
                patch.object(sp, "match_facts") as facts, patch.object(sp, "publish") as publish:
            state = {"reports": []}
            sp._reports_loop(state, [original], 1, pages={str(original["fixture"]["id"]): {"final": False}})
        facts.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(state["reports"], [])

    def test_women_rejected_independently_of_policy_and_existing_pages(self):
        f = fixture("Liverpool Women", "Arsenal Women")
        with patch.object(sp.sb, "football", return_value=[f]), \
                patch.object(sp, "major_reasons", return_value=["forced reason"]) as policy, \
                patch.object(sp, "match_facts") as facts, patch.object(sp, "publish") as publish:
            state = {"reports": []}
            sp._reports_loop(state, [f], 1, pages={str(f["fixture"]["id"]): {"final": True}})
        policy.assert_called_once_with(f)
        facts.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(state["reports"], [])

    def test_prefilter_rejects_women_independently_of_policy(self):
        f = fixture("Liverpool Women", "Arsenal Women")
        with patch.object(sp, "load", return_value={"reports": [], "news": []}), \
                patch.object(sp, "save"), patch.object(sp.sb, "football", side_effect=[[f], []]), \
                patch.object(sp, "major_reasons", return_value=["forced reason"]), \
                patch.object(sp, "_reports_loop") as loop, patch.object(sp, "_pages", return_value={}), \
                patch.object(sp, "_page_fids", return_value=set()), \
                patch.dict(os.environ, {"DAILY_REPORTS": "4", "MAX_REPORTS": "1", "DAILY_LIVE_TOTAL": "60"}):
            sp.run_reports()
        self.assertEqual(loop.call_args.args[1], [])

    def test_major_reaches_facts_immediately_and_policy_remains_authoritative(self):
        f = fixture()
        with patch.object(sp.sb, "football", return_value=[f]), \
                patch.object(sp, "major_reasons", wraps=sp.major_reasons) as policy, \
                patch.object(sp.Q, "report_notable", side_effect=AssertionError("old event filter used")), \
                patch.object(sp, "match_facts", side_effect=ValueError("stop before writing")) as facts, \
                patch.object(sp, "publish") as publish:
            sp._reports_loop({"reports": []}, [f], 1)
        policy.assert_called_once_with(f)
        facts.assert_called_once_with(f)
        publish.assert_not_called()

    def test_string_ids_in_historical_state_are_still_duplicates(self):
        f = fixture()
        with patch.object(sp.sb, "football") as api, patch.object(sp, "publish") as publish:
            sp._reports_loop({"reports": [str(f["fixture"]["id"])]}, [f], 1)
        api.assert_not_called()
        publish.assert_not_called()

    def test_historical_converted_major_page_is_not_republished(self):
        f = fixture()
        with patch.object(sp.sb, "football", return_value=[f]), \
                patch.object(sp, "match_facts") as facts, patch.object(sp, "publish") as publish:
            state = {"reports": []}
            sp._reports_loop(state, [f], 1, pages={str(f["fixture"]["id"]): {"final": True}})
        facts.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(state["reports"], [f["fixture"]["id"]])

    def test_pending_reserves_only_today_major_not_single_team_or_existing_page(self):
        now = datetime.now(sp.sb.TZ)
        time = now.isoformat()
        tomorrow = (now + timedelta(days=1)).isoformat()
        matches = [
            {"id": 1, "home": "Liverpool", "away": "Arsenal", "league": "Premier League", "time": time},
            {"id": 2, "home": "Liverpool", "away": "Fulham", "league": "Premier League", "time": time},
            {"id": 3, "home": "Minnow FC", "away": "Small United", "league": "Premier League", "time": time},
            {"id": 4, "home": "Liverpool", "away": "Arsenal", "league": "Premier League", "time": tomorrow},
        ]
        with patch("builtins.open", mock_open(read_data=json.dumps({"matches": matches}))), \
                patch.object(sp, "_page_fids", return_value={"2", "3", "4"}):
            self.assertEqual(sp._pending_important({"reports": []}), 1)


class ReportTitleTests(unittest.TestCase):
    def title(self, f, state=None):
        return report_title(f, "ليفربول", "آرسنال", "الدوري الإنجليزي", state)

    def test_titles_are_varied_deterministic_non_numeric_and_include_both_teams(self):
        titles = set()
        for fid in range(100, 120):
            f = fixture(fid=fid)
            title = self.title(f)
            titles.add(title)
            self.assertEqual(title, self.title(f))
            self.assertIn("ليفربول", title)
            self.assertIn("آرسنال", title)
            self.assertIn("الدوري الإنجليزي", title)
            self.assertNotRegex(title, r"\d|نتيجة|ملخص|يكتسح|تاريخي|درامي|ريمونتادا|يتأهل|صدارة")
        self.assertGreaterEqual(len(titles), 4)

    def test_winner_is_correct_in_all_rotations_home_or_away(self):
        for home, away, winner, loser in ((2, 1, "ليفربول", "آرسنال"), (0, 2, "آرسنال", "ليفربول")):
            for fid in range(100, 120):
                with self.subTest(home=home, away=away, fid=fid):
                    title = self.title(fixture(gh=home, ga=away, fid=fid))
                    self.assertRegex(title, rf"(?:{winner} (?:يفوز|يتغلب|ينهي)|فوز {winner}|بفوز {winner})")
                    self.assertNotRegex(title, rf"{loser} (?:يفوز|يتغلب)|فوز {loser}")
                    if home and away:
                        self.assertNotIn("شباك نظيفة", title)

    def test_all_draw_rotations_are_factual(self):
        for goals in (0, 2):
            for fid in range(100, 120):
                title = self.title(fixture(gh=goals, ga=goals, fid=fid))
                self.assertRegex(title, r"يتعادلان|التعادل|تعادل|لا فائز|دون أهداف")
                self.assertNotRegex(title, r"يفوز|يتغلب|يتأهل|يحسم")
                if goals:
                    self.assertNotRegex(title, r"بلا أهداف|دون أهداف")

    def test_extra_time_does_not_imply_qualification_or_comeback(self):
        for fid in range(100, 112):
            title = self.title(fixture(status="AET", fid=fid))
            self.assertIn("بعد وقت إضافي", title)
            self.assertNotRegex(title, r"يتأهل|ريمونتادا|قلب|يكتسح")

    def test_penalty_winner_uses_official_penalties_not_tied_goals(self):
        for fid in range(100, 112):
            f = fixture(status="PEN", gh=1, ga=1, fid=fid)
            f["score"]["penalty"] = {"home": 3, "away": 4}
            title = self.title(f)
            self.assertIn("ركلات الترجيح", title)
            self.assertRegex(title, r"آرسنال (?:يتفوق|الفوز|يحسم)|فوز آرسنال")
            self.assertNotRegex(title, r"\d|يتأهل|نتيجة|ليفربول يفوز|فوز ليفربول")

    def test_missing_invalid_or_tied_penalties_never_invent_a_winner(self):
        for penalties in ({}, {"home": None, "away": None}, {"home": 3, "away": 3},
                          {"home": True, "away": 0}, {"home": "4", "away": 3}):
            for fid in range(100, 108):
                f = fixture(status="PEN", gh=1, ga=1, fid=fid)
                f["score"]["penalty"] = penalties
                title = self.title(f)
                self.assertIn("ركلات الترجيح", title)
                self.assertNotRegex(title, r"يفوز|الفوز|فوز|يتفوق|يحسم|يتأهل")

    def test_nonfinal_or_invalid_goals_cannot_generate_report_title(self):
        for f in (fixture(status="2H"), fixture(gh=None), fixture(gh=True), fixture(gh=-1), fixture(ga="1")):
            with self.assertRaises(ValueError):
                self.title(f)

    def test_saved_state_also_rotates_the_same_outcome(self):
        f = fixture()
        titles = {self.title(f, {"reports": list(range(n))}) for n in range(5)}
        self.assertGreaterEqual(len(titles), 4)


class ReportDedupTests(unittest.TestCase):
    HOME, AWAY = "ليفربول", "آرسنال"

    def setUp(self):
        budget = patch.object(sp.sb, 'editorial_budget', return_value={'remaining': 3})
        budget.start()
        self.addCleanup(budget.stop)

    def post(self, content=None, title="ليفربول يتغلب على آرسنال في الدوري الإنجليزي", **extra):
        post = {"id": "post-id", "url": "https://example.invalid/report", "title": title}
        if content is not None:
            post["content"] = content
        post.update(extra)
        return post

    def exists(self, post, f=None):
        with patch.object(sp.sb, "blogger", return_value={"items": [post]}) as api:
            found = sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=f)
        for call in api.call_args_list:
            self.assertIn(call.args[0], ("/posts/search", "/posts"))
            self.assertEqual(call.kwargs["fetchBodies"], "true")
        return found

    def test_new_fixture_marker_is_authoritative_even_if_score_corrected(self):
        f = fixture()
        post = self.post(f'<!-- match-report:fixture={f["fixture"]["id"]} --><p>ليفربول وآرسنال</p>')
        self.assertEqual(self.exists(post, f), post["url"])

    def test_other_fixture_marker_never_matches_same_teams_and_score(self):
        post = self.post('<!-- match-report:fixture=123 --><h2>أهداف المباراة</h2><p>ليفربول 2-1 آرسنال</p>',
                         title="نتيجة وملخص مباراة ليفربول وآرسنال 2-1")
        self.assertFalse(self.exists(post, fixture()))

    def test_nonnumeric_title_dedupes_actual_result_in_body(self):
        post = self.post('<p>ليفربول 2-1 آرسنال</p><h2>أهداف المباراة</h2>')
        self.assertEqual(self.exists(post, fixture()), post["url"])

    def test_reversed_score_arabic_digits_and_html_names_are_supported(self):
        post = self.post('<p><b>ليفربول</b> ١ – ٢ <b>أرسنال</b></p><h2>مجريات المباراة</h2>')
        self.assertEqual(self.exists(post, fixture()), post["url"])

    def test_historical_numeric_title_keeps_three_argument_signature(self):
        for score in ("2-1", "1-2"):
            post = self.post("", title=f"نتيجة وملخص مباراة ليفربول وآرسنال {score}")
            self.assertEqual(self.exists(post), post["url"])

    def test_generic_preview_or_unrelated_score_is_not_a_duplicate(self):
        for content in (
            '<p>ليفربول وآرسنال يلتقيان. آخر مواجهة انتهت 2-1</p><h2>أهمية المباراة</h2>',
            '<p>ليفربول 3-0 آرسنال</p><h2>أهداف المباراة</h2>',
            '<p>ليفربول 12-10 آرسنال</p><h2>أهداف المباراة</h2>',
            '<p>ليفربول وآرسنال</p><h2>المباريات القادمة</h2><p>ليفربول 2-1 آرسنال</p><h2>أهداف المباراة</h2>',
        ):
            self.assertFalse(self.exists(self.post(content), fixture()))

    def test_another_fixture_date_or_old_publication_does_not_block_rematch(self):
        f = fixture()
        old = (datetime.fromisoformat(f["fixture"]["date"]) - timedelta(days=30)).isoformat()
        body = '<p>ليفربول 2-1 آرسنال</p><h2>أهداف المباراة</h2>'
        event = '<script type="application/ld+json">' + json.dumps({"@type": "SportsEvent", "startDate": old}) + '</script>'
        self.assertFalse(self.exists(self.post(body + event), f))
        self.assertFalse(self.exists(self.post(body, published=old), f))

    def test_historical_reports_state_works_without_search(self):
        f = fixture()
        with patch.object(sp.sb, "blogger") as api:
            self.assertTrue(sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=f,
                                           state={"reports": [str(f["fixture"]["id"])]}))
        api.assert_not_called()

    def test_saved_report_posts_pointer_to_prematch_page_is_not_enough(self):
        f = fixture()
        page = self.post('<h2>أهمية المباراة</h2><p>ليفربول وآرسنال يلتقيان بعد فوز سابق 2-1</p>')
        state = {"reports": [], "report_posts": {str(f["fixture"]["id"]): page["id"]}}
        with patch.object(sp.sb, "blogger", side_effect=[page, {"items": [page]}, {"items": []}]) as api:
            self.assertFalse(sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=f, state=state))
        self.assertEqual(api.call_count, 3)

    def test_saved_report_posts_pointer_is_checked_read_only(self):
        f = fixture()
        post = self.post(f'<!-- match-report:fixture={f["fixture"]["id"]} -->')
        state = {"reports": [], "report_posts": {str(f["fixture"]["id"]): post["id"]}}
        with patch.object(sp.sb, "blogger", return_value=post) as api:
            self.assertEqual(sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=f, state=state), post["url"])
        api.assert_called_once_with("/posts/post-id")

    def test_body_is_fetched_if_search_provider_omits_it(self):
        f = fixture()
        summary = self.post()
        full = dict(summary, content=f'<!-- match-report:fixture={f["fixture"]["id"]} -->')
        with patch.object(sp.sb, "blogger", side_effect=[{"items": [summary]}, full]) as api:
            self.assertEqual(sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=f), full["url"])
        self.assertEqual(api.call_args_list[1].args, ("/posts/post-id",))

    def test_list_fallback_paginates_using_documented_blogger_parameters(self):
        post = self.post('<p>ليفربول 2-1 آرسنال</p><h2>أهداف المباراة</h2>')
        replies = [{"items": []}, {"items": [], "nextPageToken": "next"}, {"items": [post]}]
        with patch.object(sp.sb, "blogger", side_effect=replies) as api:
            self.assertEqual(sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=fixture()), post["url"])
        self.assertEqual(api.call_args_list[0].args, ("/posts/search",))
        self.assertNotIn("maxResults", api.call_args_list[0].kwargs)
        self.assertEqual(api.call_args_list[1].args, ("/posts",))
        self.assertEqual(api.call_args_list[2].kwargs["pageToken"], "next")

    def test_fixture_marker_fallback_handles_different_transliteration_and_search_lag(self):
        f = fixture()
        post = self.post(f'<!-- match-report:fixture={f["fixture"]["id"]} -->', title="ليفربول يفوز على أرسنال")
        with patch.object(sp.sb, "blogger", side_effect=[{"items": []}, {"items": [post]}]) as api:
            self.assertEqual(sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=f), post["url"])
        self.assertEqual(api.call_args_list[1].args, ("/posts",))

    def test_failed_or_looping_list_fallback_also_blocks_possible_duplicate(self):
        for replies in ([{"items": []}, OSError("offline")],
                        [{"items": []}, {"nextPageToken": "same"}, {"nextPageToken": "same"}]):
            with self.subTest(replies=replies), patch.object(sp.sb, "blogger", side_effect=replies):
                with self.assertRaisesRegex(RuntimeError, "نؤجل النشر"):
                    sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=fixture())

    def test_failed_search_is_not_permission_to_publish_a_possible_duplicate(self):
        with patch.object(sp.sb, "blogger", side_effect=OSError("offline")), patch.object(sp, "publish") as publish:
            with self.assertRaisesRegex(RuntimeError, "نؤجل النشر"):
                sp.report_exists(self.HOME, self.AWAY, "2-1", fixture=fixture())
        publish.assert_not_called()

    def test_report_body_keeps_numeric_score_and_embeds_exact_report_identifier(self):
        f = fixture()
        facts = sp.match_facts(f)
        data = {"intro": "فاز ليفربول على آرسنال.", "home_ar": self.HOME, "away_ar": self.AWAY}
        with patch.object(sp, "tweets_html", return_value=""), patch.object(sp, "videos_html", return_value=""), \
                patch.object(sp, "extras_html", return_value=""):
            body = sp.report_html(facts, data, "الدوري الإنجليزي")
        self.assertIn(f'<!-- match-report:fixture={f["fixture"]["id"]} -->', body)
        self.assertIn("ليفربول 2-1 آرسنال", body)

    def test_existing_nonnumeric_report_prevents_publish_in_full_report_loop(self):
        f = fixture()
        data = report_fixture_data()
        existing = self.post('<p>ليفربول 2-1 آرسنال</p><h2>أهداف المباراة</h2>')
        with patch.object(sp.sb, "football", return_value=[f]), \
                patch.object(sp.sb, "claude", return_value=json.dumps(data)), \
                patch.object(sp.sb, "blogger", return_value={"items": [existing]}), \
                patch.object(sp.Q, "proofread", side_effect=lambda x: x), \
                patch.object(sp, "match_stats", return_value={}), \
                patch.object(sp, "match_lineups", return_value=[]), \
                patch.object(sp, "match_standings", return_value={}), \
                patch.object(sp, "prematch_link", return_value=""), \
                patch.object(sp, "match_image") as image, patch.object(sp, "publish") as publish:
            state = {"reports": []}
            sp._reports_loop(state, [f], 1)
        publish.assert_not_called()
        image.assert_not_called()
        self.assertEqual(state["reports"], [f["fixture"]["id"]])

    def test_major_report_saves_draft_with_editorial_title_score_body_and_schema(self):
        f = fixture()
        f["fixture"]["venue"] = {"name": "Anfield", "city": "Liverpool"}
        f["league"]["country"] = "England"
        data = report_fixture_data()
        with patch.object(sp.sb, "football", return_value=[f]), \
                patch.object(sp.sb, "claude", return_value=json.dumps(data)), \
                patch.object(sp.sb, "blogger", return_value={"items": []}) as blogger, \
                patch.object(sp.Q, "proofread", side_effect=lambda x: x), \
                patch.object(sp, "match_stats", return_value={}), \
                patch.object(sp, "match_lineups", return_value=[]), \
                patch.object(sp, "match_standings", return_value={}), \
                patch.object(sp, "prematch_link", return_value=""), \
                patch.object(sp, "extras_html", return_value=""), \
                patch.object(sp, "tweets_html", return_value=""), \
                patch.object(sp, "videos_html", return_value=""), \
                patch.object(sp, "match_image", return_value=(licensed_photo(), "Test photographer")), \
                patch.object(sp, "publish") as publish, \
                patch.dict(sp._last, {"post": {"id": "new-report", "url": "https://example.invalid/new"}}, clear=True), \
                patch.dict(os.environ, {"REPORT_DRY": "0"}):
            state = {"reports": []}
            sp._reports_loop(state, [f], 1)
        publish.assert_called_once()
        title, body = publish.call_args.args[:2]
        self.assertNotRegex(title, r"\d|نتيجة|ملخص|يكتسح")
        self.assertIn(self.HOME, title)
        self.assertIn(self.AWAY, title)
        self.assertIn("ليفربول 2-1 آرسنال", body)
        self.assertIn(f'<!-- match-report:fixture={f["fixture"]["id"]} -->', body)
        self.assertIn('"@type": "SportsEvent"', body)
        self.assertIn('"@type": "NewsArticle"', body)
        self.assertIs(publish.call_args.kwargs["draft"], True)
        self.assertEqual(state["reports"], [f["fixture"]["id"]])
        self.assertEqual(state["report_posts"][str(f["fixture"]["id"])], "new-report")
        self.assertEqual(sp.Q.day_counts(state)["rep"], 1)
        self.assertTrue(all(len(call.args) == 1 for call in blogger.call_args_list))  # GETs only; no old edits.


if __name__ == "__main__":
    unittest.main()
