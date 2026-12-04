"""Mock-only policy regressions: never call a live API, LLM, image tool or publisher."""
import copy
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import match_policy as policy
import match_pages as mp

RUH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=RUH)


def fixture(home="Liverpool", away="Arsenal", *, date=None, lid=39,
            league="Premier League", rnd="Regular Season - 14", status="NS", fid=1001):
    return {
        "fixture": {"id": fid, "date": date if date is not None else (NOW + timedelta(hours=6)).isoformat(),
                    "status": {"short": status}, "venue": {"name": "Stadium", "city": "City"}},
        "league": {"id": lid, "name": league, "round": rnd},
        "teams": {"home": {"id": 1, "name": home, "logo": "home.png"},
                  "away": {"id": 2, "name": away, "logo": "away.png"}},
        "goals": {"home": None, "away": None},
        "events": [],
    }


class Clock(datetime):
    current = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)


class MajorMatchTests(unittest.TestCase):
    def test_two_curated_majors_qualify_without_round_or_result(self):
        f = fixture("Barcelona", "Atletico Madrid", lid=140, league="La Liga")
        f["league"].pop("round")
        self.assertTrue(policy.is_major_match(f))
        self.assertTrue(policy.major_reasons(f))
        self.assertTrue(policy.is_major_match(fixture()))
        self.assertTrue(policy.is_major_match(fixture("Brazil", "Argentina", lid=1, league="World Cup")))

    def test_explicitly_unimportant_fixtures_never_qualify(self):
        for home, away in (("Brentford", "Arsenal"), ("Bournemouth", "Brighton"),
                           ("Arsenal", "Burnley"), ("Al-Qadisiyah FC", "Al Shabab"),
                           ("Al-Hilal Saudi FC", "Al Fateh")):
            with self.subTest(home=home, away=away):
                f = fixture(home, away)
                f["goals"] = {"home": 4, "away": 2}
                f["events"] = [{"type": "Card", "detail": "Red Card"}]
                self.assertEqual(policy.major_reasons(f), [])
                self.assertFalse(policy.is_major_match(f))

    def test_saudi_approved_five_remain_major_but_not_every_saudi_fixture(self):
        clubs = ("Al-Hilal Saudi FC", "Al-Nassr", "Al-Ittihad FC", "Al-Ahli Jeddah",
                 "Al-Qadisiyah FC")
        for i, home in enumerate(clubs):
            for away in clubs[i + 1:]:
                with self.subTest(home=home, away=away):
                    self.assertTrue(policy.is_major_match(fixture(home, away, lid=307)))
        self.assertTrue(policy.is_major_match(fixture("Al-Qadisiyah FC", "Al-Nassr", lid=307)))
        self.assertFalse(policy.is_major_match(fixture("Al Shabab", "Al-Ahli Jeddah", lid=307)))

    def test_named_derby_is_explainable_not_a_claim_in_metadata(self):
        f = fixture("Liverpool", "Everton")
        self.assertIn("ديربي ميرسيسايد", policy.major_reasons(f))
        self.assertTrue(policy.is_major_match(fixture("Celtic", "Rangers")))
        f = fixture("Bournemouth", "Brighton")
        f["derby"] = "big derby"
        self.assertFalse(policy.is_major_match(f))

    def test_only_explicit_major_knockout_rounds_with_a_major_side(self):
        for rnd in ("Round of 16", "Quarter-finals", "Semi-finals", "Final",
                    "Quarter-finals - 1st Leg", "Semi-finals - 2", "1/8-finals"):
            with self.subTest(rnd=rnd):
                self.assertTrue(policy.is_major_match(fixture("Arsenal", "Small Club", lid=2,
                                                             league="UEFA Champions League", rnd=rnd)))
        for rnd in ("", "League Stage - 3", "Group Stage - 2", "Regular Season", "Qualifying Final",
                    "Play-offs", "Knockout Round Play-offs", "Round of 32", "Third Place", "Final Group"):
            with self.subTest(rnd=rnd):
                self.assertFalse(policy.is_major_match(fixture("Arsenal", "Small Club", lid=2,
                                                              league="UEFA Champions League", rnd=rnd)))
        self.assertFalse(policy.is_major_match(fixture("Small Town", "Small City", lid=2,
                                                      league="UEFA Champions League", rnd="Quarter-finals")))
        self.assertFalse(policy.is_major_match(fixture("Arsenal", "Small Club", lid=99999,
                                                      league="Minor Cup", rnd="Quarter-finals")))

    def test_finals_only_of_curated_major_cups(self):
        self.assertTrue(policy.is_major_match(fixture("Small Town", "Small City", lid=45,
                                                     league="FA Cup", rnd="Final")))
        self.assertTrue(policy.is_major_match(fixture("Small Town", "Small City", lid=504,
                                                     league="King's Cup", rnd="Final")))
        self.assertFalse(policy.is_major_match(fixture("Small Town", "Small City", lid=99999,
                                                      league="Minor Cup", rnd="Final")))
        self.assertFalse(policy.is_major_match(fixture("Arsenal", "Small City", lid=45,
                                                      league="FA Cup", rnd="Semi-finals")))

    def test_ambiguous_cup_names_never_grant_major_status(self):
        for name in ("Kings Cup", "King's Cup", "FA Cup"):
            with self.subTest(name=name):
                f = fixture("Dendele", "Funkbol", lid=99999, league=name, rnd="Final")
                f["league"]["country"] = "Brazil"
                self.assertFalse(policy.is_major_match(f))
                f["league"].pop("country")
                self.assertFalse(policy.is_major_match(f))
        f = fixture("Dendele", "Funkbol", lid=504, league="Kings Cup", rnd="Final")
        f["league"]["country"] = "Brazil"
        self.assertFalse(policy.is_major_match(f))
        f["league"]["country"] = "Saudi-Arabia"
        self.assertTrue(policy.is_major_match(f))

    def test_women_youth_and_reserve_teams_are_excluded_even_in_finals(self):
        cases = [
            fixture("Arsenal Women", "Chelsea Women"),
            fixture("Arsenal", "Chelsea", league="Women's Super League"),
            fixture("Arsenal W", "Chelsea W", lid=45, league="FA Cup"),
            fixture("Arsenal U21", "Chelsea U21"),
            fixture("Barcelona", "Atletico Madrid", league="La Liga U-19"),
            fixture("Brazil", "Argentina", lid=1, league="World Cup Under 20"),
            fixture("Brazil", "Argentina", lid=1, league="Olympic Games"),
            fixture("Barcelona B", "Real Madrid II"),
            fixture("Liverpool Reserves", "Arsenal Reserves"),
            fixture("Arsenal", "Chelsea", league="كأس السيدات"),
            fixture("Arsenal", "Chelsea", league="دوري تحت 21 سنة"),
        ]
        for f in cases:
            f["league"]["round"] = "Final"
            with self.subTest(f=f):
                self.assertFalse(policy.is_major_match(f))

    def test_aliases_exact_not_substring_popularity(self):
        self.assertTrue(policy.is_major_match(fixture("Atlético Madrid", "Barcelona")))
        self.assertTrue(policy.is_major_match(fixture("Al Hilal", "Al Nassr", lid=307)))
        self.assertFalse(policy.is_major_match(fixture("Barcelona Academy", "Real Madrid")))
        self.assertFalse(policy.is_major_match(fixture("Arsenal Town", "Chelsea")))

    def test_missing_or_malformed_teams_fail_closed(self):
        for f in ({}, None, {"teams": {}}, {"teams": {"home": {"name": None}, "away": {"name": "Arsenal"}}}):
            with self.subTest(f=f):
                self.assertEqual(policy.major_reasons(f), [])


class SaudiDateTests(unittest.TestCase):
    def test_utc_previous_day_can_be_saudi_today(self):
        now = datetime(2026, 12, 2, 0, 30, tzinfo=RUH)
        self.assertTrue(policy.is_today_fixture(fixture(date="2026-12-01T22:00:00Z"), now=now))

    def test_clock_is_also_converted_to_riyadh_not_compared_as_given(self):
        now = datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc)
        self.assertTrue(policy.is_today_fixture(fixture(date="2026-12-02T20:00:00+03:00"), now=now))
        self.assertFalse(policy.is_today_fixture(fixture(date="2026-12-01T20:00:00+03:00"), now=now))

    def test_next_saudi_day_rejected_even_if_utc_date_is_today(self):
        self.assertFalse(policy.is_today_fixture(fixture(date="2026-12-01T21:30:00+00:00"), now=NOW))
        self.assertFalse(policy.is_today_fixture(fixture(date="2026-12-02T12:00:00+03:00"), now=NOW))
        self.assertFalse(policy.is_today_fixture(fixture(date="2026-11-30T23:59:00+03:00"), now=NOW))

    def test_calendar_day_not_rolling_24_hours(self):
        now = datetime(2026, 12, 1, 23, 59, tzinfo=RUH)
        self.assertFalse(policy.is_today_fixture(fixture(date="2026-12-02T00:01:00+03:00"), now=now))

    def test_missing_invalid_and_timezone_naive_dates_rejected(self):
        for value in (None, "", "garbage", "2026-12-01", "2026-12-01T18:00:00", "2026-13-01T18:00:00+03:00", 12345):
            with self.subTest(value=value):
                f = fixture()
                f["fixture"]["date"] = value
                self.assertFalse(policy.is_today_fixture(f, now=NOW))
        self.assertFalse(policy.is_today_fixture({}, now=NOW))
        self.assertFalse(policy.is_today_fixture(fixture(), now=NOW.replace(tzinfo=None)))

    def test_default_clock_is_aware_saudi_time(self):
        class PolicyClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(NOW.timestamp(), tz=tz)
        with patch.object(policy, "datetime", PolicyClock):
            self.assertTrue(policy.is_today_fixture(fixture()))


class MatchPageTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        Clock.current = NOW
        self.stack.enter_context(patch.object(mp, "datetime", Clock))
        self.stack.enter_context(patch.object(mp, "DRY", False))
        self.stack.enter_context(patch.object(mp.sb, "football", side_effect=AssertionError("unexpected API call")))
        self.stack.enter_context(patch.object(mp.sb, "blogger", side_effect=AssertionError("unexpected Blogger call")))
        self.stack.enter_context(patch.object(mp.sb, "claude", side_effect=AssertionError("unexpected LLM call")))
        self.stack.enter_context(patch.object(mp.sp, "publish", side_effect=AssertionError("unexpected publish")))
        self.stack.enter_context(patch.dict(mp.os.environ, {"PAGES_MAX_DAY": "5", "PAGES_PER_RUN": "5",
                                                         "PAGES_MIN_DAY": "3", "MIN_PAGE": "0"}))
        self.ps, self.st = {"pages": {}, "styles": {}}, {"reports": [], "news": []}

    def rendered(self, f):
        facts = {"home": f["teams"]["home"]["name"], "away": f["teams"]["away"]["name"],
                 "league": "الدوري الإنجليزي الممتاز", "venue": "Stadium", "city": "City"}
        data = {"home_ar": "ليفربول", "away_ar": "أرسنال", "description": "مواجهة الفريقين في الدوري",
                "paragraph": "فقرة واقعية قبل المباراة"}
        self.stack.enter_context(patch.object(mp, "facts_for", return_value=facts))
        self.stack.enter_context(patch.object(mp, "write_paragraph", return_value=data))
        self.stack.enter_context(patch.object(mp.pv, "names", return_value={}))
        self.stack.enter_context(patch.object(mp.sp, "make_cover", return_value="image.png"))
        self.stack.enter_context(patch.object(mp.schema_ld, "event_ld", return_value=""))
        self.stack.enter_context(patch.object(mp.sp, "wrap_article", return_value="<p>body</p>"))
        return data

    def select(self, fixtures):
        with patch.object(mp.sb, "football", return_value=fixtures) as api, \
                patch.object(mp.pv, "tables", return_value={}), \
                patch.object(mp, "create_page", return_value=True) as create:
            mp.create_pages(self.ps, self.st)
        api.assert_called_once_with("fixtures", date="2026-12-01", timezone="Asia/Riyadh")
        return [call.args[0] for call in create.call_args_list]

    def test_selection_has_no_minimum_or_score_fallback(self):
        unimportant = [fixture("Brentford", "Arsenal", fid=2), fixture("Bournemouth", "Brighton", fid=3)]
        self.assertEqual(self.select(unimportant), [])
        major = fixture()
        self.assertEqual(self.select([major] + unimportant), [major])

    def test_only_today_fetched_and_next_day_payload_rejected(self):
        tomorrow = fixture(date=(NOW + timedelta(days=1)).isoformat(), fid=2)
        utc_tomorrow = fixture(date="2026-12-01T21:05:00Z", fid=3)
        today = fixture()
        self.assertEqual(self.select([tomorrow, today, utc_tomorrow]), [today])

    def test_no_105_minute_or_30_minute_lead_requirement_for_prematch(self):
        imminent = fixture(date=(NOW + timedelta(minutes=1)).isoformat())
        self.assertEqual(self.select([imminent]), [imminent])
        stale = fixture(date=(NOW - timedelta(minutes=1)).isoformat())
        self.assertEqual(self.select([stale]), [])

    def test_ceiling_five_cannot_be_overridden_by_minimum_or_large_env_cap(self):
        fixtures = [fixture(fid=i) for i in range(10, 20)]
        with patch.dict(mp.os.environ, {"PAGES_MAX_DAY": "50", "PAGES_PER_RUN": "50", "PAGES_MIN_DAY": "50"}):
            self.assertEqual(len(self.select(fixtures)), 5)
            self.ps["pages"] = {str(i): {"kickoff": fixtures[0]["fixture"]["date"]} for i in range(4)}
            self.assertEqual(len(self.select(fixtures)), 1)
            self.ps["pages"]["4"] = {"kickoff": fixtures[0]["fixture"]["date"]}
            self.assertEqual(self.select(fixtures), [])

    def test_per_run_limit_duplicates_and_existing_pages(self):
        f = fixture()
        with patch.dict(mp.os.environ, {"PAGES_PER_RUN": "1"}):
            self.assertEqual(len(self.select([f, f, fixture(fid=2)])), 1)
        self.ps["pages"][str(f["fixture"]["id"])] = {"kickoff": f["fixture"]["date"]}
        self.assertEqual(self.select([f, f]), [])

    def test_qadisiyah_prematch_preserves_status_date_existing_page_and_quota_gates(self):
        for status in ("NS", "TBD"):
            with self.subTest(status=status):
                f = fixture("Al-Nassr", "Al-Qadsiah", lid=307, status=status)
                self.assertTrue(mp.page_reasons(f, now=NOW))
                self.assertEqual(self.select([f]), [f])
        for status in ("1H", "2H", "FT", "AET", "PEN", "PST", "CANC"):
            with self.subTest(status=status):
                f = fixture("Al-Qadisiyah FC", "Al-Nassr", lid=307, status=status)
                self.assertEqual(mp.page_reasons(f, now=NOW), [])
                self.assertEqual(self.select([f]), [])
        tomorrow = fixture("Al-Nassr", "Al-Qadisiyah FC", lid=307,
                           date=(NOW + timedelta(days=1)).isoformat())
        self.assertEqual(self.select([tomorrow]), [])
        fixtures = [fixture("Al-Nassr", "Al-Qadisiyah FC", lid=307, fid=i)
                    for i in range(10, 20)]
        with patch.dict(mp.os.environ, {"PAGES_MAX_DAY": "50", "PAGES_PER_RUN": "50"}):
            self.assertEqual(len(self.select(fixtures)), 5)
        f = fixtures[0]
        self.ps["pages"][str(f["fixture"]["id"])] = {"kickoff": f["fixture"]["date"]}
        self.assertEqual(self.select([f, f]), [])

    def test_qadisiyah_report_route_still_requires_official_finished_and_complete_score(self):
        for status, goals, expected in (
            ("FT", {"home": 1, "away": 0}, True),
            ("2H", {"home": 1, "away": 0}, False),
            ("NS", {"home": 1, "away": 0}, False),
            ("FT", {"home": None, "away": 0}, False),
        ):
            with self.subTest(status=status, goals=goals):
                f = fixture("Al-Nassr", "Al-Qadisiyah FC", lid=307, status=status,
                            date=(NOW - timedelta(minutes=1)).isoformat())
                f["goals"] = goals
                self.ps["pages"][str(f["fixture"]["id"])] = {"kickoff": f["fixture"]["date"]}
                with patch.object(mp.sb, "football", return_value=[f]), \
                        patch.object(mp.sp.Q, "day_counts", return_value={"rep": 0, "pub": 0}), \
                        patch.object(mp.sp, "_reports_loop") as reports:
                    mp.finish_pages(self.ps, self.st)
                if expected:
                    reports.assert_called_once()
                    self.assertEqual(reports.call_args.args[1], [f])
                else:
                    reports.assert_not_called()

    def test_templates_are_varied_factual_and_have_no_score_or_live_claim(self):
        titles = [template.format(H="برشلونة", A="أتلتيكو مدريد", L="الدوري الإسباني") for template in mp.TITLES]
        self.assertGreaterEqual(len(set(titles)), 4)
        for title in titles:
            with self.subTest(title=title):
                self.assertIn("برشلونة", title)
                self.assertIn("أتلتيكو مدريد", title)
                self.assertIn("الدوري الإسباني", title)
                self.assertIsNone(mp.UNSAFE_TITLE.search(title))

    def test_create_page_rejects_tomorrow_or_minor_before_generation(self):
        for f in (fixture(date=(NOW + timedelta(days=1)).isoformat()), fixture("Brentford", "Arsenal")):
            with self.subTest(f=f), patch.object(mp, "facts_for") as facts:
                self.assertFalse(mp.create_page(f, {}, self.ps, self.st, 0))
                facts.assert_not_called()

    def test_create_page_refreshes_and_commits_state_only_after_publish(self):
        f = fixture()
        self.rendered(f)
        before = copy.deepcopy((self.ps, self.st))
        def publish(*args, **kwargs):
            self.assertEqual((self.ps, self.st), before)
            mp.sp._last["post"] = {"id": "post-1", "url": "https://example.test/post"}
        with patch.object(mp.sb, "football", return_value=[copy.deepcopy(f)]) as api, \
                patch.object(mp.sp, "_last", {}), patch.object(mp.sp, "publish", side_effect=publish) as pub:
            self.assertTrue(mp.create_page(f, {}, self.ps, self.st, 0))
        api.assert_called_once_with("fixtures", id=f["fixture"]["id"])
        pub.assert_called_once()
        self.assertIsNone(mp.UNSAFE_TITLE.search(pub.call_args.args[0]))
        self.assertNotIn("live", pub.call_args.kwargs["slug"].split())
        self.assertIn(str(f["fixture"]["id"]), self.ps["pages"])
        self.assertEqual(self.st["report_posts"][str(f["fixture"]["id"])], "post-1")

    def test_api_reschedule_live_status_or_minor_opponent_blocks_publish(self):
        f = fixture()
        self.rendered(f)
        changed = []
        tomorrow = copy.deepcopy(f)
        tomorrow["fixture"]["date"] = (NOW + timedelta(days=1)).isoformat()
        changed.append(tomorrow)
        live = copy.deepcopy(f)
        live["fixture"]["status"]["short"] = "1H"
        changed.append(live)
        minor = copy.deepcopy(f)
        minor["teams"]["home"]["name"] = "Brentford"
        changed.append(minor)
        time_change = copy.deepcopy(f)
        time_change["fixture"]["date"] = (NOW + timedelta(hours=7)).isoformat()
        changed.append(time_change)
        for latest in changed:
            with self.subTest(latest=latest), patch.object(mp.sb, "football", return_value=[latest]), \
                    patch.object(mp.sp, "publish") as publish:
                before = copy.deepcopy((self.ps, self.st))
                self.assertFalse(mp.create_page(f, {}, self.ps, self.st, 0))
                publish.assert_not_called()
                self.assertEqual((self.ps, self.st), before)

    def test_midnight_during_generation_blocks_publish_and_state_changes(self):
        Clock.current = NOW.replace(hour=23, minute=58)
        f = fixture(date=NOW.replace(hour=23, minute=59).isoformat())
        self.rendered(f)
        def midnight(*args, **kwargs):
            Clock.current = NOW + timedelta(days=1)
            return [copy.deepcopy(f)]
        with patch.object(mp.sb, "football", side_effect=midnight), patch.object(mp.sp, "publish") as pub:
            before = copy.deepcopy((self.ps, self.st))
            self.assertFalse(mp.create_page(f, {}, self.ps, self.st, 0))
            pub.assert_not_called()
            self.assertEqual((self.ps, self.st), before)

    def test_unsafe_generated_names_cannot_inject_score_or_result_title(self):
        f = fixture()
        data = self.rendered(f)
        for injected in ("نتيجة ليفربول", "ليفربول 3-1", "ليفربول مباشر", "ملخص ليفربول", "صراع ليفربول"):
            data["home_ar"] = injected
            with self.subTest(injected=injected), patch.object(mp.sp, "publish") as pub:
                with self.assertRaises(ValueError):
                    mp.create_page(f, {}, self.ps, self.st, 0)
                pub.assert_not_called()

    def test_dry_run_has_no_publish_or_in_memory_or_disk_state_changes(self):
        f = fixture()
        self.ps["pages"]["old"] = {"kickoff": (NOW - timedelta(days=1)).isoformat(), "post_id": "old-post"}
        before = copy.deepcopy((self.ps, self.st))
        with patch.object(mp, "DRY", True), patch.object(mp, "facts_for") as facts, \
                patch.object(mp.sp, "publish") as publish, patch.object(mp.sp, "_reports_loop") as reports, \
                patch.object(mp.sp, "make_cover") as cover, patch("builtins.open") as opened:
            self.assertFalse(mp.create_page(f, {}, self.ps, self.st, 0))
            mp.finish_pages(self.ps, self.st)
            mp.save(self.ps)
        self.assertEqual((self.ps, self.st), before)
        for mock in (facts, publish, reports, cover, opened):
            mock.assert_not_called()

    def test_dry_main_does_not_authenticate_or_save_either_state(self):
        before = copy.deepcopy((self.ps, self.st))
        with patch.object(mp, "DRY", True), patch.object(mp, "load", return_value=self.ps), \
                patch.object(mp.sp, "load", return_value=self.st), patch.object(mp.pv, "tables", return_value={}), \
                patch.object(mp.sb, "football", return_value=[fixture()]), patch.object(mp.sb, "blogger_token") as token, \
                patch.object(mp, "save") as save_pages, patch.object(mp.sp, "save") as save_reports:
            mp.main()
        for mock in (token, save_pages, save_reports):
            mock.assert_not_called()
        self.assertEqual((self.ps, self.st), before)

    def test_final_route_uses_official_finished_without_105_minute_wait(self):
        f = fixture(status="FT", date=(NOW - timedelta(minutes=1)).isoformat())
        f["goals"] = {"home": 1, "away": 0}
        self.ps["pages"][str(f["fixture"]["id"])] = {"kickoff": f["fixture"]["date"], "post_id": "old-post"}
        with patch.object(mp.sb, "football", return_value=[f]), \
                patch.object(mp.sp.Q, "day_counts", return_value={"rep": 0, "pub": 0}), \
                patch.object(mp.sp, "_reports_loop") as reports:
            mp.finish_pages(self.ps, self.st)
        reports.assert_called_once()
        self.assertEqual(reports.call_args.args[1], [f])

    def test_live_or_incomplete_final_does_not_reach_report_writer(self):
        for status, goals in (("2H", {"home": 1, "away": 0}), ("FT", {"home": None, "away": 0})):
            f = fixture(status=status)
            f["goals"] = goals
            self.ps["pages"][str(f["fixture"]["id"])] = {"kickoff": f["fixture"]["date"]}
            with self.subTest(status=status), patch.object(mp.sb, "football", return_value=[f]), \
                    patch.object(mp.sp, "_reports_loop") as reports:
                mp.finish_pages(self.ps, self.st)
                reports.assert_not_called()


if __name__ == "__main__":
    unittest.main()
