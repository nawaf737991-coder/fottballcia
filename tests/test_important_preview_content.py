"""Focused offline regressions: no API, LLM, Blogger, browser or media calls."""
import copy
from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import important_preview_content as content

NOW = datetime(2026, 12, 2, 12, tzinfo=content.RUH)


def fixture(fid=100, home=1, away=2, status="NS", hours=12, goals=(None, None)):
    return {"fixture": {"id": fid, "date": (NOW + timedelta(hours=hours)).isoformat(),
                        "status": {"short": status}, "venue": {"name": "ملعب الاختبار", "city": "الرياض"}},
            "league": {"id": 307, "season": 2026, "name": "Pro League"},
            "teams": {"home": {"id": home, "name": "Al-Hilal Saudi FC" if home == 1 else "Other Club"},
                      "away": {"id": away, "name": "Al-Nassr" if away == 2 else "Another Club"}},
            "goals": {"home": goals[0], "away": goals[1]}}


def lineup(tid, offset=0):
    return {"team": {"id": tid, "name": "do not trust array order"}, "formation": "4-3-3",
            "startXI": [{"player": {"id": offset + i, "name": f"فريق {tid} لاعب {i}"}} for i in range(1, 12)],
            "substitutes": [{"player": {"id": offset + 12, "name": f"فريق {tid} بديل"}}]}


def injury(pid=1, tid=1, kind="Missing Fixture", fid=100):
    return {"fixture": {"id": fid}, "team": {"id": tid, "name": "Untrusted identity"},
            "player": {"id": pid, "name": f"فريق {tid} لاعب {pid}", "type": kind, "reason": "إصابة مسجلة"}}


def event(tid, kind, detail, minute=45, extra=2, name=None, incoming=None):
    return {"team": {"id": tid, "name": "Wrong name"}, "type": kind, "detail": detail,
            "time": {"elapsed": minute, "extra": extra}, "player": {"name": name}, "assist": {"name": incoming}}


class ImportantPreviewTests(unittest.TestCase):
    def setUp(self):
        patches = [mock.patch.object(content.pv, "names", return_value={}),
                   mock.patch.object(content.gulf, "load_channels", return_value={}),
                   mock.patch.object(content, "_now", return_value=NOW),
                   mock.patch.object(content.sb, "football", side_effect=AssertionError("No real API"))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.f = fixture()
        self.home_last = fixture(10, 1, 9, "FT", -24, (3, 1))
        self.away_last = fixture(20, 9, 2, "FT", -48, (2, 1))
        self.h2h = fixture(30, 2, 1, "AET", -72, (2, 3))
        self.calls = []

    def api(self, path, **params):
        self.calls.append((path, params))
        if path == "injuries":
            return [injury(), injury(2, kind="Questionable"), injury(1, tid=99), injury(1, fid=999)]
        if path == "fixtures":
            return [self.home_last] if params["team"] == 1 else [self.away_last]
        if path == "fixtures/lineups":
            return [lineup(99, 900), lineup(2, 100), lineup(1)]
        if path == "fixtures/headtohead":
            return [self.h2h]
        if path == "standings":
            return [{"league": {"id": 307, "season": 2026, "standings": [[
                {"team": {"id": 2, "name": "Wrong name"}, "rank": 5, "points": 20, "group": "Group A"},
                {"team": {"id": 1}, "rank": 1, "points": 31},
                {"team": {"id": 99}, "rank": 2, "points": 30}]]}}]
        if path == "players/topscorers":
            return [{"player": {"id": 7, "name": "هداف موثق"}, "statistics": [
                {"team": {"id": 1}, "league": {"id": 307, "season": 2026}, "goals": {"total": 9}},
                {"team": {"id": 2}, "league": {"id": 39, "season": 2026}, "goals": {"total": 999}}]}]
        self.fail(f"Unexpected endpoint {path}")

    def facts(self):
        return content.collect(self.f, football=self.api)

    def render_candidate(self, facts, reasons, now):
        # Rendering regressions inspect local factual context, not an insertable
        # article. A short deterministic result must remain an explicit hold.
        with self.assertRaises(content.PreviewPolicyBlocked) as held:
            content.render_preview(facts, reasons, now)
        self.assertTrue(held.exception.candidate["blocked"])
        self.assertIn("insufficient-original-analysis", ";".join(held.exception.reasons))
        return held.exception.candidate

    def test_short_deterministic_context_is_held_without_prose_padding(self):
        facts = self.facts()
        candidate = self.render_candidate(facts, [], NOW)
        analysis = content.build_analysis(facts)
        self.assertLess(candidate["original_prose_words"], 600)
        self.assertEqual(candidate["original_prose_words"], analysis["original_prose_words"])
        self.assertEqual(candidate["analysis_basis"], analysis["basis"])
        self.assertEqual(candidate["blocked_reasons"], analysis["blocked_reasons"])

    def test_exact_endpoints_bounded_queries_and_json_compatible_facts(self):
        import json
        facts = self.facts()
        json.dumps(facts, ensure_ascii=False)
        self.assertEqual(len(self.calls), 8)
        self.assertIn(("fixtures/headtohead", {"h2h": "1-2", "last": 5}), self.calls)
        self.assertIn(("fixtures", {"team": 1, "last": 5}), self.calls)
        self.assertEqual(sum(path == "players/topscorers" for path, _ in self.calls), 1)
        self.assertNotIn("predictions", [p for p, _ in self.calls])
        self.assertEqual(len(facts["injuries"]), 2)
        self.assertEqual(facts["standings"]["2"]["rank"], 5)
        self.assertEqual(facts["scorers"]["1"][0]["goals"], 9)
        self.assertNotIn("2", facts["scorers"])

    def test_render_factual_date_rank_results_marker_ranges_and_brand(self):
        result = self.render_candidate(self.facts(), ["مواجهة قمة محددة بالسياسة", "سبب <script>"], NOW)
        self.assertEqual(set(result), {"title", "description", "body", "home_ar", "away_ar", "league_ar",
                                       "blocked", "blocked_reasons", "original_prose_words", "analysis_basis"})
        self.assertLessEqual(len(result["title"]), 60)
        self.assertLessEqual(len(result["description"]), 155)
        self.assertIn(result["home_ar"], result["title"])
        self.assertIn(result["away_ar"], result["title"])
        body = result["body"]
        for name in ("lineups", "events", "reportlink"):
            self.assertEqual(body.count(f"<!-- important-preview:section={name} -->"), 1)
            self.assertEqual(body.count(f"<!-- important-preview:end={name} -->"), 1)
        self.assertIn("2026-12-03 الساعة 00:00", body)
        self.assertIn("بتوقيت السعودية", body)
        self.assertIn("المركز: 1؛ النقاط: 31", body)
        self.assertIn("الأهداف المسجلة: 3؛ الأهداف المستقبلة: 1", body)
        self.assertIn("الأهداف المسجلة: 1؛ الأهداف المستقبلة: 2", body)
        self.assertIn("Footballcia", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertNotIn("<script", body)
        self.assertNotIn("SportsEvent", body)
        self.assertNotIn("<img", body)
        self.assertNotIn("0 - 0", body)
        self.assertIn("https://www.fottballcia.com/", body)

    def test_probable_missing_excluded_questionable_retained_and_subs_labeled(self):
        body = self.render_candidate(self.facts(), [], NOW)["body"]
        segment = body.split("<!-- important-preview:section=lineups -->")[1].split("<!-- important-preview:end=lineups -->")[0]
        self.assertNotIn("فريق 1 لاعب 1،", segment)
        self.assertIn("فريق 1 لاعب 2،", segment)
        self.assertIn("فريق 1 بديل", segment)
        self.assertIn("أُكملت القائمة احتماليًا", segment)
        self.assertIn("ليست تشكيلة رسمية", segment)

    def test_insufficient_substitutes_do_not_publish_short_or_fabricated_xi(self):
        facts = self.facts()
        facts["lineups"]["1"]["row"]["substitutes"] = []
        body = self.render_candidate(facts, [], NOW)["body"]
        self.assertIn("لا تتوفر أسماء كافية", body)

    def test_history_filters_future_ns_women_youth_wrong_identity_duplicate(self):
        bad = [fixture(31, 1, 2, "NS", -10, (9, 9)), fixture(32, 1, 2, "FT", 1, (8, 8)),
               fixture(33, 1, 99, "FT", -10, (7, 7)), fixture(100, 1, 2, "FT", -10, (6, 6))]
        for fid, name in ((34, "Women League"), (35, "U21 League"), (36, "Friendlies Clubs")):
            row = fixture(fid, 1, 2, "FT", -2, (5, 5))
            row["league"]["name"] = name
            bad.append(row)
        def api(path, **params):
            if path == "fixtures/headtohead":
                return bad + [self.h2h, copy.deepcopy(self.h2h)]
            if path == "fixtures" and params["team"] == 1:
                return [bad[0], bad[-1], self.home_last]
            return self.api(path, **params)
        facts = content.collect(self.f, football=api)
        self.assertEqual([r["fixture"]["id"] for r in facts["h2h"]], [36, 30])
        self.assertEqual(facts["lineups"]["1"]["source_fixture"]["fixture"]["id"], 10)

    def test_h2h_last_five_finished_actual_results_sorted(self):
        rows = [fixture(40 + n, 1, 2, "FT", -24 * (n + 1), (n, 1)) for n in range(7)]
        out = content._history(rows[::-1], NOW, {"1", "2"}, "100")
        self.assertEqual([r["fixture"]["id"] for r in out], [40, 41, 42, 43, 44])

    def test_latest_finished_missing_lineup_does_not_claim_older_base(self):
        def api(path, **params):
            if path == "fixtures/lineups" and params["fixture"] == 10:
                return [lineup(2, 100)]
            return self.api(path, **params)
        facts = content.collect(self.f, football=api)
        self.assertNotIn("1", facts["lineups"])

    def test_last_official_fixture_is_lineup_source_even_if_goals_are_missing(self):
        self.home_last["goals"] = {"home": None, "away": None}
        older = fixture(11, 1, 9, "FT", -72, (5, 0))
        def api(path, **params):
            if path == "fixtures" and params["team"] == 1:
                return [older, self.home_last]
            return self.api(path, **params)
        facts = content.collect(self.f, football=api)
        self.assertEqual(facts["lineups"]["1"]["source_fixture"]["fixture"]["id"], 10)
        self.assertEqual([r["fixture"]["id"] for r in facts["recent"]["1"]], [11])

    def test_wrong_league_season_standings_do_not_match_names(self):
        def api(path, **params):
            if path == "standings":
                return [{"league": {"id": 307, "season": 2025, "standings": [[{"team": {"id": 1}, "rank": 1, "points": 999}]]}}]
            return self.api(path, **params)
        facts = content.collect(self.f, football=api)
        self.assertEqual(facts["standings"], {})
        self.assertNotIn("999", self.render_candidate(facts, [], NOW)["body"])

    def test_missing_season_skips_standings_and_topscorer_calls(self):
        del self.f["league"]["season"]
        self.facts()
        self.assertFalse({"standings", "players/topscorers"} & {p for p, _ in self.calls})

    def test_empty_and_failed_api_never_means_no_injuries_or_fake_numbers(self):
        for api in (lambda *a, **k: [], mock.Mock(side_effect=RuntimeError("sensitive error"))):
            with self.subTest(api=api):
                facts = content.collect(self.f, football=api)
                body = self.render_candidate(facts, [], NOW)["body"]
                self.assertIn("هذا لا يعني عدم وجود إصابات", body)
                self.assertNotIn("لا توجد إصابات", body)
                self.assertNotIn("sensitive error", str(facts))
                self.assertNotIn("0 - 0", body)
                self.assertIn("لم يتوفر ترتيب موثق", body)

    def test_exact_verified_channels_only_and_never_external_urls(self):
        facts = self.facts()
        record = {"channels": ["ثمانية <1>"], "source": "https://thmanyah.com/fixture/100", "verified_at": NOW.isoformat()}
        facts["channel_registry"] = {"fixtures": {"100": record}}
        body = self.render_candidate(facts, [], NOW)["body"]
        self.assertIn("ثمانية &lt;1&gt;", body)
        self.assertNotIn("https://thmanyah.com", body)
        for registry in ({"competitions": {"307": record}}, {"fixtures": {"999": record}},
                         {"fixtures": {"100": dict(record, verified_at=(NOW - timedelta(days=8)).isoformat())}}):
            facts["channel_registry"] = registry
            body = self.render_candidate(facts, [], NOW)["body"]
            self.assertIn(content.gulf.NO_CHANNEL, body)
            self.assertNotIn("ثمانية &lt;1&gt;", body)

    def test_long_title_uses_complete_names_fallback_or_raises_never_blind_truncation(self):
        self.f["teams"]["home"]["name"] = "نادٍ باسم رسمي طويل"
        self.f["teams"]["away"]["name"] = "نادٍ آخر باسم رسمي"
        result = self.render_candidate(self.facts(), [], NOW)
        self.assertLessEqual(len(result["title"]), 60)
        for team in content._teams(self.f):
            self.assertIn(team["name"], result["title"])
        self.f["teams"]["home"]["name"] = "اسم" * 30
        with self.assertRaises(ValueError):
            self.render_candidate(self.facts(), [], NOW)

    def test_official_reverse_order_both_teams_ids_and_formations_escaped(self):
        rows = [lineup(2, 100), lineup(1)]
        rows[0]["formation"] = "<4-3-3>"
        body = content.official_lineups_html(self.f, rows)
        self.assertIn("التشكيل الرسمي", body)
        self.assertLess(body.index("فريق 1 لاعب"), body.index("فريق 2 لاعب"))
        self.assertIn("&lt;4-3-3&gt;", body)
        rows[1]["formation"] = None
        self.assertEqual(content.official_lineups_html(self.f, rows).count("طريقة اللعب المعلنة"), 1)

    def test_official_rejects_one_team_duplicate_ids_names_short_xi_duplicate_team(self):
        invalid = []
        for mutation in ("id", "name", "short"):
            rows = [lineup(1), lineup(2, 100)]
            if mutation == "short":
                rows[0]["startXI"].pop()
            else:
                rows[0]["startXI"][1]["player"][mutation] = rows[0]["startXI"][0]["player"][mutation]
            invalid.append(rows)
        invalid += [[lineup(1)], [lineup(1), lineup(1), lineup(2, 100)], [lineup(1), lineup(99, 100)]]
        for rows in invalid:
            self.assertEqual(content.official_lineups_html(self.f, rows), "")

    def test_live_event_identity_time_extra_penalty_cards_substitutions_and_escaping(self):
        self.f["fixture"]["status"]["short"] = "2H"
        self.f["goals"] = {"home": 2, "away": 1}
        events = [event(2, "Goal", "Missed Penalty", name="<مهاجم>"),
                  event(1, "Goal", "Normal Goal", 10, 0, "هداف"),
                  event(2, "Card", "Red Card", 60, None),
                  event(1, "Card", "Yellow Card", 30, 0, "مدافع"),
                  event(1, "subst", "Substitution 1", 70, 0, "خارج", "داخل"),
                  event(99, "Goal", "Normal Goal", 80, 0, "UNRELATED")]
        body = content.live_html(self.f, events, NOW)
        self.assertIn("45+2′", body)
        self.assertIn("ركلة جزاء مهدرة — &lt;مهاجم&gt;", body)
        self.assertNotIn("هدف — &lt;مهاجم&gt;", body)
        self.assertIn("بطاقة حمراء", body)
        self.assertIn("بطاقة صفراء", body)
        self.assertIn("تبديل: خروج خارج، دخول داخل", body)
        self.assertIn("2 - 1", body)
        self.assertNotIn("UNRELATED", body)
        self.assertNotIn("Wrong name", body)
        self.assertNotIn("لاعب غير معروف", body)
        self.assertLess(body.index("10′"), body.index("45+2′"))
        self.assertIn(content._ar("Al-Nassr", {}), body.split("45+2′")[1].split("</li>")[0])

    def test_no_prestart_scores_or_events_even_if_api_has_zeroes_or_stale_events(self):
        self.f["goals"] = {"home": 0, "away": 0}
        body = content.live_html(self.f, [event(1, "Goal", "Normal Goal", name="Stale")], NOW)
        self.assertIn("لم تبدأ المباراة", body)
        self.assertNotIn("0 - 0", body)
        self.assertNotIn("Stale", body)

    def test_live_invalid_score_and_invalid_event_minutes_are_omitted(self):
        self.f["fixture"]["status"]["short"] = "FT"
        for goals in ((None, None), (True, 1), (-1, 0), ("2", 1)):
            self.f["goals"] = {"home": goals[0], "away": goals[1]}
            body = content.live_html(self.f, [event(1, "Goal", "Normal Goal", minute=None)], NOW)
            self.assertNotIn("النتيجة المسجلة", body)
            self.assertNotIn("<li>", body)
            self.assertIn("انتهت المباراة", body)

    def test_malformed_outer_rows_are_ignored_without_official_claims(self):
        self.assertEqual(content.official_lineups_html(self.f, [None, {}]), "")
        self.assertEqual(content.official_lineups_html(self.f, {"startXI": []}), "")
        row = lineup(1)
        row["startXI"][0] = None
        self.assertEqual(content.official_lineups_html(self.f, [row, lineup(2, 100)]), "")
        self.f["fixture"]["status"]["short"] = "1H"
        self.assertNotIn("<li>", content.live_html(self.f, [None, {}], NOW))

    def test_fix_ar_only_receives_plain_templates_and_preserves_names_and_numbers(self):
        self.f["teams"]["home"]["name"] = "هاذا نـادي"
        self.f["teams"]["away"]["name"] = "نـادٍ آخر"
        with mock.patch.object(content.Q, "fix_ar", wraps=content.Q.fix_ar) as fix_ar:
            result = self.render_candidate(self.facts(), [], NOW)
            self.assertTrue(fix_ar.called)
            for call in fix_ar.call_args_list:
                template = call.args[0]
                self.assertNotIn("<", template)
                self.assertNotIn("هاذا نـادي", template)
                self.assertNotIn("نـادٍ آخر", template)
        self.assertIn("هاذا نـادي", result["title"])
        self.assertIn("نـادٍ آخر", result["body"])
        self.assertIn("النقاط: 31", result["body"])
        self.assertIn("الأهداف المسجلة: 3", result["body"])
        self.assertEqual(content._copy("هاذا {name}: 6 مباراتين", name="نـجم هاذا"), "هذا نـجم هاذا: 6 مباريات")

    def test_input_fixture_is_not_mutated_and_default_dependency_is_supported(self):
        original = copy.deepcopy(self.f)
        with mock.patch.object(content.sb, "football", side_effect=self.api) as football:
            facts = content.collect(self.f)
            self.assertTrue(football.called)
        self.render_candidate(facts, [], NOW)
        self.assertEqual(self.f, original)
        self.assertIsNot(facts["fixture"], self.f)


if __name__ == "__main__":
    unittest.main()
