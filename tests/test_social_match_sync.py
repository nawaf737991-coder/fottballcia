"""Offline SOCIAL sync contracts. All scores/fixtures below are synthetic tests."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import social_match_sync as social

NOW = datetime(2026, 12, 4, 1, 49, tzinfo=ZoneInfo("Asia/Riyadh"))


def fixture(fid=100, home="Al-Hilal Saudi FC", away="Al Diriyah", *, hours=-5,
            lid=307, league="Pro League", country="Saudi-Arabia", status="FT", gh=3, ga=0):
    return {"fixture": {"id": fid, "date": (NOW + timedelta(hours=hours)).isoformat(),
                        "status": {"short": status, "elapsed": 90}},
            "teams": {"home": {"id": 2932, "name": home, "logo": "https://example.test/home.png"},
                      "away": {"id": 26738, "name": away, "logo": "https://example.test/away.png"}},
            "league": {"id": lid, "name": league, "country": country, "round": "Regular Season - 1"},
            "goals": {"home": gh, "away": ga}, "score": {"penalty": {"home": None, "away": None}}}


def post(body, *, status="LIVE", url=None):
    return {"id": "123456", "content": body, "title": "عنوان ليس دليلاً على هوية المباراة",
            "status": status, "published": (NOW - timedelta(hours=1)).isoformat(),
            "url": url or social.SITE + "/2026/12/real-published-report.html"}


def event_body(f, home=None, away=None, when=None):
    event = {"@type": "SportsEvent", "startDate": when or f["fixture"]["date"],
             "homeTeam": {"name": home or f["teams"]["home"]["name"]},
             "awayTeam": {"name": away or f["teams"]["away"]["name"]}}
    return '<script type="application/ld+json">' + json.dumps(event) + '</script>'


class SocialMatchSyncTests(unittest.TestCase):
    def setUp(self):
        self.network = patch("urllib.request.urlopen", side_effect=AssertionError("No network allowed")).start()
        self.addCleanup(patch.stopall)
        self.files = patch("builtins.open", side_effect=AssertionError("No ledger or file writes allowed")).start()

    def tearDown(self):
        self.network.assert_not_called()
        self.files.assert_not_called()

    def choose(self, fixtures, **options):
        return social.candidates(fixtures, now=NOW, **options)

    def sync(self, state, fixtures, **options):
        return social.sync_social_matches(state, fixtures, now=NOW, **options)

    def test_selected_latest_listed_clubs_in_official_competitions(self):
        fixtures = [fixture(1603091), fixture(1557496, "Tottenham", "Fulham", lid=39,
                    league="Premier League", country="England", status="2H", gh=1, ga=1),
                    fixture(1638134, "Juventus", "Sassuolo", lid=137,
                    league="Coppa Italia", country="Italy", status="2H", gh=2, ga=1)]
        rows = self.choose(fixtures)
        self.assertEqual({r["entry"]["fid"] for r in rows}, {1603091, 1557496, 1638134})
        self.assertEqual({r["entry"]["fid"]: r["finished"] for r in rows},
                         {1603091: True, 1557496: False, 1638134: False})
        for row in rows:
            e = row["entry"]
            self.assertEqual(e["src"], "social")
            self.assertIsNone(e["post_id"])
            self.assertEqual(e["home_id"], row["fixture"]["teams"]["home"]["id"])
            self.assertEqual(e["away_id"], row["fixture"]["teams"]["away"]["id"])
            self.assertEqual(e["fixture_status"], row["fixture"]["fixture"]["status"]["short"])
            self.assertEqual(e["url"], f'{social.SITE}/p/match.html?id={e["fid"]}')
        for row in rows:
            if not row["finished"]:
                self.assertNotIn("النتيجة النهائية:", row["entry"]["tweet"])

    def test_important_and_existing_major_gates_are_independent(self):
        big = fixture(1, "Liverpool", "Arsenal", lid=39, league="Premier League", country="England")
        egypt = fixture(2, "Al Ahly", "Small Town", lid=233, league="Premier League", country="Egypt")
        self.assertEqual({r["entry"]["fid"] for r in self.choose([big, egypt])}, {1, 2})
        self.assertTrue(social.major_reasons(egypt))
        self.assertFalse(social.important_reasons(egypt))

    def test_plain_and_wrong_competitions_do_not_gain_listed_eligibility(self):
        cases = [fixture(home="Small Town", away="Small City"),
                 fixture(league="Club Friendlies", lid=10, country="World"),
                 fixture(league="Club Friendlies", lid=307),
                 fixture(country="England"), fixture(lid=999),
                 fixture(home="Al Hilal Town"), fixture(home="Al-Qadisiyah")]
        for f in cases:
            with self.subTest(f=f):
                self.assertEqual(self.choose([f]), [])

    def test_exact_aliases_and_approved_qadisiyah_social_only(self):
        for name in ("Al Hilal", "Al Hilal SFC", "Al-Qadsiah", "Al Qadisiyah FC"):
            with self.subTest(name=name):
                self.assertEqual(len(self.choose([fixture(home=name)])), 1)

    def test_senior_guard_applies_even_to_reports_and_published_markers(self):
        cases = [fixture(home="Al-Hilal Saudi FC U21"), fixture(home="Al-Hilal Saudi FC W"),
                 fixture(home="Al-Hilal Saudi FC II"), fixture(league="Pro League Women"),
                 fixture(league="Youth League"), fixture(away="Al Diriyah U20")]
        for f in cases:
            with self.subTest(f=f):
                self.assertEqual(self.choose([f], report_ids=[100],
                    published_posts=[post("<!-- match-report:fixture=100 -->")]), [])

    def test_aware_dates_and_inclusive_48_40_window(self):
        fixtures = [fixture(1, hours=-48), fixture(2, hours=40, status="NS"),
                    fixture(3, hours=-48.001), fixture(4, hours=40.001)]
        self.assertEqual([r["entry"]["fid"] for r in self.choose(fixtures)], [1, 2])
        for value in (None, "bad", "2026-12-03T20:30:00", 123):
            f = fixture(); f["fixture"]["date"] = value
            self.assertEqual(self.choose([f]), [])
        with self.assertRaises(ValueError):
            social.candidates([], now=NOW.replace(tzinfo=None))
        f = fixture(); f["fixture"]["date"] = f["fixture"]["date"].replace("+03:00", "Z")
        self.assertEqual(len(self.choose([f])), 1)

    def test_bounded_date_buckets_cover_every_day_not_three_only(self):
        self.assertEqual(social.fixture_dates(NOW), ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"])
        evening = NOW.replace(hour=22)
        self.assertEqual(len(social.fixture_dates(evening)), 5)
        self.assertEqual(social.fixture_dates(evening)[-1], "2026-12-06")

    def test_reject_malformed_fake_ids_and_flattened_snapshot(self):
        for value in (None, True, False, 0, -1, "bad", 1.0):
            for container, key in (("fixture", "id"), ("league", "id")):
                f = fixture(); f[container][key] = value
                self.assertEqual(self.choose([f]), [])
        for f in (None, {}, {"id": 1603091, "home": "Al-Hilal Saudi FC", "away": "Al Diriyah",
                           "time": "2026-12-03T20:30:00+03:00", "status": "FT", "gh": 3, "ga": 0}):
            self.assertEqual(self.choose([f]), [])
        f = fixture(); f["teams"]["away"]["id"] = f["teams"]["home"]["id"]
        self.assertEqual(self.choose([f]), [])

    def test_numeric_string_ids_dedup_and_inputs_remain_immutable(self):
        a = fixture(1); b = fixture("1")
        before = deepcopy([a, b])
        self.assertEqual(len(self.choose({"response": [a, b]})), 1)
        self.assertEqual([a, b], before)

    def test_published_exact_marker_and_report_receipt_recover_nonmajor(self):
        f = fixture(home="Small Town", away="Small City")
        self.assertEqual(len(self.choose([f], report_ids=["100"])), 1)
        p = post("<!-- match-report:fixture=100 -->")
        e = self.choose([f], published_posts=[p])[0]["entry"]
        self.assertEqual(e["url"], p["url"])
        self.assertIsNone(e["post_id"])
        p["status"] = "DRAFT"
        self.assertEqual(self.choose([f], published_posts=[p]), [])

    def test_draft_unknown_future_and_unsafe_articles_never_linked(self):
        f = fixture()
        bad = [post("<!-- match-report:fixture=100 -->", status="DRAFT"),
               post("<!-- match-report:fixture=100 -->", url="https://evil.test/fake.html"),
               post("<!-- match-report:fixture=100 -->", url=social.SITE + "/p/fake.html")]
        p = post("<!-- match-report:fixture=100 -->"); p["published"] = (NOW + timedelta(hours=1)).isoformat(); bad.append(p)
        p = post("<!-- match-report:fixture=100 -->"); p["url"] = 123; bad.append(p)
        p = post("<!-- match-report:fixture=100 -->"); p["published"] = None; bad.append(p)
        for p in bad:
            with self.subTest(post=p):
                self.assertEqual(self.choose([f], published_posts=[p])[0]["entry"]["url"],
                                 social.SITE + "/p/match.html?id=100")

    def test_sports_event_requires_ordered_teams_and_exact_aware_kickoff(self):
        f = fixture(home="Small Town", away="Small City")
        p = post(event_body(f))
        self.assertEqual(len(self.choose([f], published_posts=[p])), 1)
        bodies = [event_body(f, home="Small City", away="Small Town"),
                  event_body(f, when=(NOW - timedelta(days=5)).isoformat()),
                  event_body(f, when="2026-12-03T20:30:00"),
                  '<p>Small Town Small City 3-0</p>',
                  "<!-- match-report:fixture=101 -->" + event_body(f)]
        for body in bodies:
            self.assertEqual(self.choose([f], published_posts=[post(body)]), [])
        p = post(event_body(f, home="البلدة", away="المدينة"))
        names = {"Small Town": "البلدة", "Small City": "المدينة"}
        self.assertEqual(len(self.choose([f], published_posts=[p], ar_team=names.get)), 1)

    def test_reuses_names_tv_and_timezones_without_predicted_claims(self):
        names = {"Al-Hilal Saudi FC": "الهلال", "Al Diriyah": "الدرعية"}
        e = self.choose([fixture(status="NS", hours=12, gh=None, ga=None)], ar_team=names.get,
                        leagues={307: "الدوري السعودي"}, tv={307: ["ثمانية"]})[0]["entry"]
        self.assertEqual(e["home_ar"], "الهلال")
        self.assertEqual(e["tk"]["away"], "الدرعية")
        self.assertEqual(e["tk"]["channels"], ["ثمانية"])
        self.assertEqual(e["tk"]["league"], "الدوري السعودي")
        self.assertEqual(e["tk"]["times"][1], ("الإمارات", "14:49"))
        self.assertEqual(e["tk"]["pred"], "")
        self.assertNotIn("التشكيلة المتوقعة", e["tweet"])

    def test_final_result_requires_ft_aet_pen_valid_goals_and_past_kickoff(self):
        for status in ("FT", "AET", "PEN"):
            state = {"posts": []}
            maker = Mock()
            self.sync(state, [fixture(status=status, gh=0, ga=0)], make_tiktok=maker)
            self.assertEqual(state["posts"][0]["result"], {"gh": 0, "ga": 0})
            maker.assert_not_called()
        for status in ("NS", "2H", "P", "HT"):
            state = {"posts": []}; self.sync(state, [fixture(status=status)])
            self.assertNotIn("result", state["posts"][0])
            self.assertNotIn("النتيجة النهائية:", state["posts"][0]["tweet"])
        for invalid in (None, True, -1, "3", 3.0):
            state = {"posts": []}; self.sync(state, [fixture(gh=invalid)])
            self.assertNotIn("result", state["posts"][0])
        state = {"posts": []}; self.sync(state, [fixture(hours=5)])
        self.assertEqual(state["posts"], [])
        for status in ("PST", "CANC", "ABD", "AWD", "WO"):
            self.assertEqual(self.choose([fixture(status=status)]), [])

    def test_recover_after_ten_hours_only_verified_without_recreating_done_videos(self):
        f = fixture(hours=-30)
        old = {"fid": "100", "src": "page", "post_id": "999", "url": social.SITE + "/2026/12/known.html",
               "result_done": "gaveup", "video": "https://example.test/existing.mp4", "tk": {"home": "الهلال"},
               "tweet": "manual text", "players_ar": {"Player": "لاعب"}}
        state = {"posts": [deepcopy(old)]}; maker = Mock()
        self.sync(state, [f], make_tiktok=maker)
        e = state["posts"][0]
        self.assertNotIn("result_done", e)
        for key in ("url", "video", "tk", "tweet", "players_ar", "src", "post_id"):
            self.assertEqual(e[key], old[key])
        self.assertEqual(e["result"], {"gh": 3, "ga": 0})
        maker.assert_not_called()
        for receipt in (True, "done", "CANC"):
            old["result_done"] = receipt
            state = {"posts": [deepcopy(old)]}; self.sync(state, [f])
            self.assertEqual(state["posts"][0]["result_done"], receipt)
        old["result_video"] = "https://example.test/result.mp4"
        old["result"] = {"gh": 2, "ga": 1, "goals": ["existing"]}
        old["result_done"] = "gaveup"
        state = {"posts": [deepcopy(old)]}; self.sync(state, [f], make_tiktok=maker)
        self.assertEqual(state["posts"][0]["result"], old["result"])
        self.assertEqual(state["posts"][0]["result_video"], old["result_video"])
        self.assertEqual(state["posts"][0]["result_done"], "gaveup")

    def test_live_cannot_clear_gaveup_or_result_receipts(self):
        state = {"posts": [{"fid": 100, "result_done": "gaveup"}]}
        self.sync(state, [fixture(status="2H")])
        self.assertEqual(state["posts"][0]["result_done"], "gaveup")
        self.assertNotIn("result", state["posts"][0])

    def test_discover_all_cards_but_cap_new_videos_at_four_retry_failures(self):
        fixtures = [fixture(i, hours=12, status="NS", gh=None, ga=None) for i in range(1, 7)]
        state = {"posts": []}
        maker = Mock(side_effect=["", RuntimeError("ffmpeg unavailable"), "video3", "video4"])
        result = self.sync(state, fixtures, make_tiktok=maker, max_new_videos=99)
        self.assertEqual(len(state["posts"]), 6)
        self.assertEqual(result["video_attempts"], 4)
        self.assertEqual(maker.call_count, 4)
        self.assertEqual(len(result["warnings"]), 1)
        maker = Mock(side_effect=lambda tk, slug, fid: f"video{fid}")
        self.sync(state, fixtures, make_tiktok=maker)
        self.assertEqual([call.args[2] for call in maker.call_args_list], [1, 2, 5, 6])
        self.assertEqual(len(state["posts"]), 6)
        maker.reset_mock(); self.sync(state, fixtures, make_tiktok=maker)
        maker.assert_not_called()

    def test_default_sync_no_media_callback_and_new_state_is_not_alias_of_fixture(self):
        f = fixture(status="NS", hours=5, gh=None, ga=None)
        before = deepcopy(f); state = {"posts": []}
        self.sync(state, [f])
        self.assertEqual(f, before)
        self.assertEqual(state["posts"][0]["video"], "")
        self.assertNotIn("result", state["posts"][0])
        state["posts"][0]["tk"]["home"] = "changed"
        self.assertEqual(f, before)

    def test_import_and_sync_do_not_expose_publish_or_network_dependencies(self):
        self.assertFalse(hasattr(social, "sb"))
        self.assertFalse(hasattr(social, "x_post"))
        self.assertFalse(hasattr(social, "publish"))
        with self.assertRaises(ValueError):
            self.sync({"posts": {}}, [])
        with self.assertRaises(ValueError):
            self.sync({"posts": []}, [], max_new_videos=True)


if __name__ == "__main__":
    unittest.main()
