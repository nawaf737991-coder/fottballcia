"""Offline tests for the additive new preview policy; no publishers or network."""
import copy
from datetime import date, datetime, timezone
from itertools import combinations
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import important_match_policy as policy
import match_policy as legacy

RUH = ZoneInfo("Asia/Riyadh")
DAY = date(2026, 12, 2)


def fixture(home="Liverpool", away="Arsenal", *, lid=39, league="Premier League",
            country=None, rnd="Regular Season - 14", kickoff="2026-12-02T19:00:00+03:00", fid=100):
    result = {
        "fixture": {"id": fid, "date": kickoff, "status": {"short": "NS"}},
        "teams": {"home": {"name": home}, "away": {"name": away}},
        "league": {"id": lid, "name": league, "round": rnd},
        "goals": {"home": None, "away": None},
    }
    if country is not None:
        result["league"]["country"] = country
    return result


def ids(fixtures):
    return [int(f["fixture"]["id"]) for f in fixtures]


class ListedClubTests(unittest.TestCase):
    def test_exact_new_club_scope(self):
        self.assertEqual(policy.SAUDI_CLUBS, {
            "Al-Hilal Saudi FC", "Al-Nassr", "Al-Ittihad FC", "Al-Ahli Jeddah", "Al-Qadisiyah FC",
        })
        self.assertEqual(policy.LISTED_CLUBS - policy.SAUDI_CLUBS, {
            "Real Madrid", "Barcelona", "Atletico Madrid", "Manchester City", "Liverpool",
            "Arsenal", "Manchester United", "Chelsea", "Tottenham", "Newcastle", "Inter",
            "AC Milan", "Juventus", "Napoli", "AS Roma", "Bayern München", "Borussia Dortmund",
            "Paris Saint Germain",
        })

    def test_any_two_listed_clubs_qualify_without_round_or_result(self):
        for home, away in combinations(sorted(policy.LISTED_CLUBS), 2):
            with self.subTest(home=home, away=away):
                f = fixture(home, away)
                f["league"].pop("round")
                self.assertTrue(policy.important_reasons(f))
                self.assertGreater(policy.priority(f), 0)

    def test_one_listed_club_is_not_enough(self):
        for club in policy.LISTED_CLUBS:
            for home, away in ((club, "Small Club"), ("Small Club", club)):
                with self.subTest(home=home, away=away):
                    f = fixture(home, away)
                    f["goals"] = {"home": 9, "away": 8}
                    f["events"] = [{"type": "Card", "detail": "Red Card"}]
                    self.assertEqual(policy.important_reasons(f), [])
                    self.assertEqual(policy.priority(f), 0)

    def test_qadisiyah_and_exact_saudi_aliases(self):
        for alias in ("Al-Qadisiyah FC", "Al Qadisiyah FC", "Al-Qadsiah", "Al Qadsiah",
                      "Al-Qadsiah Saudi", "Al Qadsiah Saudi", "Al-Qadisiyah Saudi FC"):
            with self.subTest(alias=alias):
                self.assertTrue(policy.important_reasons(fixture(alias, "Al Nassr", lid=307)))
        self.assertTrue(policy.important_reasons(fixture("Al Hilal SFC", "Al-Ahli Saudi FC", lid=307)))
        self.assertFalse(policy.important_reasons(fixture("Al-Qadisiyah", "Al Nassr", lid=307)))

    def test_relevant_existing_european_aliases(self):
        for alias in ("PSG", "Paris Saint-Germain", "Bayern Munich", "FC Bayern München",
                      "Man City", "Man Utd", "Man United", "Tottenham Hotspur", "Newcastle United",
                      "Inter Milan", "Internazionale", "Milan", "Roma", "Atlético Madrid"):
            with self.subTest(alias=alias):
                self.assertTrue(policy.important_reasons(fixture(alias, "Liverpool")))

    def test_no_leverkusen_african_clubs_or_legacy_derby_fallback(self):
        for home, away in (("Bayer Leverkusen", "Bayern Munich"), ("Al Ahly", "Zamalek"),
                           ("Liverpool", "Everton"), ("AS Roma", "Lazio"),
                           ("Celtic", "Rangers"), ("Al Shabab", "Al-Nassr")):
            with self.subTest(home=home, away=away):
                self.assertEqual(policy.important_reasons(fixture(home, away)), [])

    def test_no_substring_or_identity_collision(self):
        for home in ("Arsenal Town", "PSG FC Town", "Al-Qadsiah Town", "Al Ahli", "Bayern"):
            with self.subTest(home=home):
                self.assertEqual(policy.important_reasons(fixture(home, "Chelsea")), [])
        self.assertEqual(policy.important_reasons(fixture("PSG", "Paris Saint-Germain")), [])
        self.assertEqual(policy.important_reasons(fixture("Al-Qadsiah", "Al-Qadisiyah FC")), [])


class CompetitionTests(unittest.TestCase):
    def test_saudi_afc_both_ids_all_rounds_and_sides(self):
        for lid, name in ((17, "AFC Champions League Elite"), (18, "AFC Champions League Two")):
            for club in policy.SAUDI_CLUBS:
                for country in (None, "World", "Asia"):
                    for home, away in ((club, "Al Sadd"), ("Al Sadd", club)):
                        for rnd in (None, "Group Stage - 1", "League Stage - 5", "Final"):
                            with self.subTest(lid=lid, club=club, country=country, rnd=rnd, home=home):
                                self.assertTrue(policy.important_reasons(fixture(
                                    home, away, lid=lid, league=name, country=country, rnd=rnd)))

    def test_afc_exact_names_without_guessed_id(self):
        for name in ("AFC Champions League", "AFC Champions League Elite", "AFC Champions League Two"):
            self.assertTrue(policy.important_reasons(fixture(
                "Al-Qadsiah Saudi", "Al Sadd", lid=None, league=name, country="Asia")))
        for name in ("Minor AFC Champions League", "AFC Champions League Elite Reserves", "AFC Cup"):
            self.assertEqual(policy.important_reasons(fixture(
                "Al-Hilal Saudi FC", "Al Sadd", lid=None, league=name)), [])

    def test_afc_needs_listed_saudi_club_and_consistent_country(self):
        for club in ("Al Shabab", "Al Ahly", "Arsenal", "Al-Ahli", "Al-Hilal Omdurman"):
            self.assertFalse(policy.important_reasons(fixture(club, "Al Sadd", lid=17,
                                                            league="AFC Champions League")))
        for country in ("Saudi Arabia", "England", "Africa", "Fake Asia"):
            self.assertFalse(policy.important_reasons(fixture("Al-Nassr", "Al Sadd", lid=18,
                                                            league="AFC Champions League Two", country=country)))

    def test_any_ucl_last_16_onward_including_legs(self):
        for rnd in ("Round of 16", "Last 16", "1/8-finals", "Round of 16 - 1st Leg",
                    "Quarter-finals", "Quarter Final - 2nd Leg", "Semi-finals - 1",
                    "Semi-Final - Second Leg", "Final", "Final - 2", "Finals"):
            with self.subTest(rnd=rnd):
                reasons = policy.important_reasons(fixture("Small Town", "Small City", lid=2,
                                                          league="UEFA Champions League", rnd=rnd))
                self.assertTrue(reasons)
                self.assertTrue(any("دوري أبطال أوروبا" in r for r in reasons))
        self.assertTrue(policy.important_reasons(fixture("Small Town", "Small City", lid=None,
                                                        league="UEFA Champions League", rnd="Quarter-finals")))
        self.assertTrue(policy.important_reasons(fixture("Bayer Leverkusen", "Small City", lid=2,
                                                        league="UEFA Champions League", rnd="Round of 16")))

    def test_ucl_earlier_ambiguous_and_non_ucl_rounds_do_not_qualify(self):
        for rnd in (None, "", "Round of 32", "Group Stage - 2", "League Stage - 8",
                    "Knockout Round Play-offs", "Play-offs", "Qualifying Final", "Final Group",
                    "Third Place", "Round of 16 Friendly", "Round of 16 - 3rd Leg"):
            with self.subTest(rnd=rnd):
                self.assertFalse(policy.important_reasons(fixture("Arsenal", "Small Club", lid=2,
                                                                 league="UEFA Champions League", rnd=rnd)))
        for lid, name in ((3, "UEFA Europa League"), (848, "UEFA Conference League"),
                          (99999, "Minor UEFA Champions League")):
            self.assertFalse(policy.important_reasons(fixture("Arsenal", "Small Club", lid=lid,
                                                              league=name, rnd="Final")))

    def test_domestic_only_five_scoped_cups_semis_and_final(self):
        cups = ((504, "King's Cup", "Saudi Arabia"), (143, "Copa del Rey", "Spain"),
                (45, "FA Cup", "England"), (137, "Coppa Italia", "Italy"), (81, "DFB-Pokal", "Germany"))
        for lid, name, country in cups:
            for supplied in (None, country):
                for rnd in ("Semi-finals", "Semi-finals - 1st Leg", "Final", "Final - 2nd Leg"):
                    with self.subTest(lid=lid, country=supplied, rnd=rnd):
                        self.assertTrue(policy.important_reasons(fixture("Small Town", "Small City", lid=lid,
                                                                        league=name, country=supplied, rnd=rnd)))
            for rnd in ("Quarter-finals", "Round of 16", "Regular Season", "Final Group", "Play-offs"):
                self.assertFalse(policy.important_reasons(fixture("Arsenal", "Small Club", lid=lid,
                                                                  league=name, country=country, rnd=rnd)))
            self.assertFalse(policy.important_reasons(fixture("Small Town", "Small City", lid=lid,
                                                              league=name, country="Brazil", rnd="Final")))
        self.assertTrue(policy.important_reasons(fixture("Small Town", "Small City", lid=504,
                                                        league="Kings Cup", country="Saudi-Arabia", rnd="Final")))

    def test_no_carabao_french_cup_or_ambiguous_names_by_the_cup_rule(self):
        for lid, name in ((48, "League Cup"), (48, "Carabao Cup"), (66, "Coupe de France"),
                          (None, "FA Cup"), (99999, "King's Cup"), (None, "Copa del Rey")):
            with self.subTest(lid=lid, name=name):
                self.assertFalse(policy.important_reasons(fixture("Small Town", "Small City", lid=lid,
                                                                  league=name, rnd="Final")))
        # Rules are OR-based: two listed clubs still qualify independently of cup.
        self.assertTrue(policy.important_reasons(fixture("Liverpool", "Arsenal", lid=48,
                                                        league="Carabao Cup", rnd="Quarter-finals")))

    def test_any_caf_champions_semis_and_final_only(self):
        for rnd in ("Semi-finals", "Semi-final - 1st Leg", "Semi-finals - 2", "Final", "Final - 2nd Leg"):
            with self.subTest(rnd=rnd):
                self.assertTrue(policy.important_reasons(fixture("ASC Kara", "Small Club", lid=12,
                                                                league="CAF Champions League", rnd=rnd)))
        self.assertTrue(policy.important_reasons(fixture("ASC Kara", "Small Club", lid=None,
                                                        league="CAF Champions League", country="Africa", rnd="Final")))
        for rnd in (None, "Group Stage - 1", "Preliminary Round", "Round of 16", "Quarter-finals"):
            self.assertFalse(policy.important_reasons(fixture("Al Ahly", "ASC Kara", lid=12,
                                                              league="CAF Champions League", rnd=rnd)))
        for lid, name in ((20, "CAF Confederation Cup"), (1043, "African Football League"),
                          (533, "CAF Super Cup")):
            self.assertFalse(policy.important_reasons(fixture("Al Ahly", "ASC Kara", lid=lid,
                                                              league=name, rnd="Final")))
        self.assertFalse(policy.important_reasons(fixture("Al Ahly", "ASC Kara", lid=12,
                                                          league="CAF Champions League", country="Egypt", rnd="Final")))

    def test_competition_known_id_name_conflicts_fail_closed(self):
        cases = ((2, "CAF Champions League"), (12, "UEFA Champions League"),
                 (20, "CAF Champions League"), (48, "UEFA Champions League"),
                 (504, "FA Cup"), (66, "Copa del Rey"))
        for lid, name in cases:
            with self.subTest(lid=lid, name=name):
                self.assertFalse(policy.important_reasons(fixture("Small Town", "Small City", lid=lid,
                                                                  league=name, rnd="Final")))

    def test_outside_competition_name_is_not_overridden_by_eligible_id(self):
        for lid, name in ((2, "UEFA Europa League"), (12, "CAF Confederation Cup"),
                          (45, "Carabao Cup"), (504, "Club World Cup")):
            with self.subTest(lid=lid, name=name):
                self.assertFalse(policy.important_reasons(fixture("Small Town", "Small City", lid=lid,
                                                                  league=name, rnd="Final")))
        self.assertFalse(policy.important_reasons(fixture("Al-Nassr", "Al Sadd", lid=17, league="AFC Cup")))

    def test_malformed_supplied_country_is_not_treated_as_absent(self):
        for country in (False, 123, [], {}):
            for original in (
                fixture("Small Town", "Small City", lid=45, league="FA Cup", rnd="Final"),
                fixture("Small Town", "Small City", lid=2, league="UEFA Champions League", rnd="Final"),
                fixture("Al-Nassr", "Al Sadd", lid=17, league="AFC Champions League"),
                fixture("Saudi Arabia", "Japan", lid=30, league="World Cup - Qualification Asia"),
            ):
                with self.subTest(country=country, lid=original["league"]["id"]):
                    original["league"]["country"] = country
                    self.assertFalse(policy.important_reasons(original))


class NationalTests(unittest.TestCase):
    def test_explicit_arab_list_and_uae_alias(self):
        expected = {"Algeria", "Morocco", "Egypt", "Tunisia", "Qatar", "Jordan", "Iraq",
                    "United Arab Emirates", "Saudi Arabia", "Oman", "Bahrain", "Kuwait",
                    "Palestine", "Syria", "Lebanon", "Yemen", "Sudan", "Libya", "Mauritania",
                    "Comoros", "Djibouti", "Somalia"}
        self.assertEqual(policy.ARAB_NATIONS, expected)
        for nation in sorted(expected | {"UAE"}):
            for home, away in ((nation, "Japan"), ("Japan", nation)):
                with self.subTest(home=home, away=away):
                    self.assertTrue(policy.important_reasons(fixture(home, away, lid=1,
                                                                    league="World Cup", rnd="Group Stage - 1")))

    def test_all_supplied_official_national_ids_without_round_or_name(self):
        for lid in (1, 6, 7, 29, 30, 32, 36, 860):
            for nation in ("Saudi Arabia", "Egypt", "Qatar", "Djibouti"):
                with self.subTest(lid=lid, nation=nation):
                    self.assertTrue(policy.important_reasons(fixture(nation, "Japan", lid=lid,
                                                                    league="", rnd=None)))

    def test_exact_official_national_names_without_id(self):
        for name in ("FIFA World Cup", "AFCON", "Asian Cup", "FIFA Arab Cup",
                     "World Cup - Qualification Asia", "World Cup - Qualification Africa",
                     "World Cup - Qualification Europe", "AFCON Qualifiers",
                     "AFC Asian Cup Qualification", "FIFA Arab Cup Qualification"):
            with self.subTest(name=name):
                self.assertTrue(policy.important_reasons(fixture("Saudi Arabia", "Japan", lid=None,
                                                                league=name, rnd=None)))
                self.assertTrue(policy.important_reasons(fixture("Morocco", "Japan", lid=None,
                                                                league=name, rnd=None)))

    def test_saudi_official_exact_gulf_cup_names(self):
        for name in ("Gulf Cup", "Gulf Cup of Nations", "Arabian Gulf Cup"):
            self.assertTrue(policy.important_reasons(fixture("Saudi Arabia", "Oman", lid=None,
                                                            league=name, rnd="Group Stage - 1")))
        for name in ("Gulf Cup Friendly", "Minor Gulf Cup", "Gulf Club Cup"):
            self.assertFalse(policy.important_reasons(fixture("Saudi Arabia", "Oman", lid=None, league=name)))

    def test_no_arbitrary_national_league_or_clubs_masquerading_as_nations(self):
        for home, away, lid, name in (("Saudi Arabia", "Oman", 307, "Pro League"),
                                     ("Saudi Arabia FC", "Oman", 1, "World Cup"),
                                     ("Saudi Arabia", "Arsenal", 1, "World Cup"),
                                     ("Egypt FC", "Japan", 6, "Africa Cup of Nations"),
                                     ("Saudi Arabia", "Oman Town", 860, "Arab Cup"),
                                     ("Al-Nassr", "Japan", 7, "Asian Cup"),
                                     ("Saudi Arabia", "Japan", None, "Qualifier"),
                                     ("Saudi Arabia", "Japan", None, "Minor World Cup")):
            with self.subTest(home=home, away=away, lid=lid):
                self.assertFalse(policy.important_reasons(fixture(home, away, lid=lid, league=name, rnd="Final")))

    def test_global_major_nations_do_not_enter_new_two_club_rule(self):
        for home, away in (("Brazil", "Argentina"), ("France", "England"), ("Japan", "South Korea")):
            self.assertFalse(policy.important_reasons(fixture(home, away, lid=1, league="World Cup", rnd="Final")))

    def test_friendlies_rejected_even_known_id_or_two_listed_clubs(self):
        for home, away in (("Saudi Arabia", "Brazil"), ("Egypt", "Morocco"), ("Liverpool", "Arsenal")):
            for lid, name in ((10, ""), (10, "World Cup"), (None, "Friendlies"),
                              (1, "World Cup Friendly"), (None, "Friendlies Clubs"), (None, "مباراة ودية")):
                with self.subTest(home=home, lid=lid, name=name):
                    self.assertFalse(policy.important_reasons(fixture(home, away, lid=lid, league=name, rnd="Final")))

    def test_chan_local_selection_not_in_new_scope(self):
        for lid, name in ((19, ""), (1163, ""), (None, "CHAN"), (None, "African Nations Championship"),
                          (None, "African Nations Championship - Qualification"),
                          (6, "African Nations Championship")):
            with self.subTest(lid=lid, name=name):
                self.assertFalse(policy.important_reasons(fixture("Egypt", "Morocco", lid=lid, league=name, rnd="Final")))

    def test_official_competition_country_and_id_name_consistency(self):
        for lid, name, country in ((6, "AFCON", "England"), (7, "Asian Cup", "Africa"),
                                   (29, "World Cup - Qualification Africa", "Asia"),
                                   (30, "World Cup - Qualification Asia", "Europe"),
                                   (860, "Arab Cup", "England"), (307, "World Cup", "Saudi Arabia"),
                                   (10, "Arab Cup", "World"), (20, "AFCON", "World")):
            with self.subTest(lid=lid, name=name, country=country):
                self.assertFalse(policy.important_reasons(fixture("Egypt", "Japan", lid=lid, league=name, country=country)))


class SeniorAndPurityTests(unittest.TestCase):
    def test_shared_senior_guard_is_reused(self):
        f = fixture()
        with patch.object(policy, "is_senior_fixture", return_value=False) as guard:
            self.assertEqual(policy.important_reasons(f), [])
            guard.assert_called_once_with(f)

    def test_all_criteria_reject_women_youth_and_reserves(self):
        base = (
            fixture(), fixture("Al-Nassr", "Al Sadd", lid=17, league="AFC Champions League"),
            fixture("Small Town", "Small City", lid=2, league="UEFA Champions League", rnd="Final"),
            fixture("Small Town", "Small City", lid=504, league="King's Cup", rnd="Semi-finals"),
            fixture("Egypt", "Morocco", lid=6, league="AFCON"),
            fixture("Saudi Arabia", "Japan", lid=30, league="World Cup - Qualification Asia"),
            fixture("Al Ahly", "ASC Kara", lid=12, league="CAF Champions League", rnd="Final"),
        )
        for original in base:
            for side in ("home", "away"):
                for suffix in (" Women", " W", " (w)", " U20", " U-23", " Reserves", " II", " B", " Academy"):
                    with self.subTest(league=original["league"]["name"], side=side, suffix=suffix):
                        f = copy.deepcopy(original)
                        f["teams"][side]["name"] += suffix
                        self.assertEqual(policy.important_reasons(f), [])
                        self.assertEqual(policy.priority(f), 0)
            for suffix in (" Women", " U17", " Reserves", " للسيدات", " تحت 20 سنة"):
                f = copy.deepcopy(original)
                f["league"]["name"] += suffix
                self.assertFalse(policy.important_reasons(f))

    def test_malformed_fixture_fail_closed(self):
        for f in (None, {}, [], "fixture", {"teams": {}},
                  {"teams": {"home": {"name": None}, "away": {"name": "Arsenal"}}},
                  {"teams": {"home": {"name": "Liverpool"}, "away": {"name": "Arsenal"}}, "league": [1, 2]}):
            with self.subTest(f=f):
                self.assertEqual(policy.important_reasons(f), [])
                self.assertEqual(policy.priority(f), 0)

    def test_importance_is_not_tied_to_date_status_or_due_window(self):
        f = fixture(kickoff="2026-12-31T19:00:00+03:00")
        f["fixture"]["status"]["short"] = "FT"
        self.assertTrue(policy.important_reasons(f))
        f["fixture"].pop("date")
        self.assertTrue(policy.important_reasons(f))
        self.assertEqual(policy.select_day([f], DAY), [])

    def test_all_public_functions_leave_inputs_and_legacy_sets_unchanged(self):
        f = fixture("Al-Qadsiah Saudi", "Al-Nassr", lid=307)
        before = copy.deepcopy(f)
        clubs, nations = legacy.MAJOR_CLUBS, legacy.MAJOR_NATIONS
        fixtures = [f, f]
        policy.important_reasons(f)
        policy.priority(f)
        policy.kickoff(f)
        self.assertEqual(policy.select_day(fixtures, DAY), [f])
        self.assertEqual(f, before)
        self.assertEqual(fixtures, [before, before])
        self.assertIs(legacy.MAJOR_CLUBS, clubs)
        self.assertIs(legacy.MAJOR_NATIONS, nations)
        self.assertNotIn("Al-Qadisiyah FC", legacy.MAJOR_CLUBS)
        self.assertIn("Bayer Leverkusen", legacy.MAJOR_CLUBS)

    def test_legacy_caf_chan_and_global_coverage_is_preserved(self):
        cases = (
            fixture("Al Ahly", "ASC Kara", lid=20, league="CAF Confederation Cup", country="World"),
            fixture("Al Ahly", "ASC Kara", lid=12, league="CAF Champions League", country="World"),
            fixture("Namibia", "Uganda", lid=19, league="African Nations Championship", country="World"),
            fixture("Brazil", "Argentina", lid=1, league="World Cup"),
            fixture("Bayer Leverkusen", "Bayern München", lid=78, league="Bundesliga"),
        )
        for f in cases:
            with self.subTest(league=f["league"]["name"]):
                before = legacy.major_reasons(f)
                self.assertTrue(before)
                self.assertFalse(policy.important_reasons(f))
                self.assertEqual(legacy.major_reasons(f), before)
        q = fixture("Al-Qadisiyah FC", "Al-Nassr", lid=307)
        self.assertFalse(legacy.major_reasons(q))
        self.assertTrue(policy.important_reasons(q))

    def test_explanations_are_explicit_arabic_content_not_scores(self):
        for f, term in (
            (fixture(), "ناديين"),
            (fixture("Al-Nassr", "Al Sadd", lid=17, league="AFC Champions League"), "آسيا"),
            (fixture("Small Town", "Small City", lid=2, league="UEFA Champions League", rnd="Round of 16"), "ثمن النهائي"),
            (fixture("Small Town", "Small City", lid=45, league="FA Cup", rnd="Semi-finals"), "نصف النهائي"),
            (fixture("Egypt", "Morocco", lid=6, league="AFCON"), "منتخب عربي أول"),
            (fixture("Saudi Arabia", "Japan", lid=30, league="World Cup - Qualification Asia"), "للمنتخب السعودي الأول"),
            (fixture("Al Ahly", "ASC Kara", lid=12, league="CAF Champions League", rnd="Final"), "أفريقيا"),
        ):
            with self.subTest(term=term):
                self.assertTrue(any(term in reason for reason in policy.important_reasons(f)))


class RankingTests(unittest.TestCase):
    def test_deterministic_saudi_arab_africa_europe_priority(self):
        ordered = (
            fixture("Al-Hilal Saudi FC", "Al-Nassr", lid=307),
            fixture("Al-Qadisiyah FC", "Al-Ittihad FC", lid=307),
            fixture("Al-Nassr", "Al Sadd", lid=17, league="AFC Champions League"),
            fixture("Saudi Arabia", "Japan", lid=30, league="World Cup - Qualification Asia"),
            fixture("Egypt", "Morocco", lid=6, league="AFCON"),
            fixture("Small Town", "Small City", lid=12, league="CAF Champions League", rnd="Semi-finals"),
            fixture("Small Town", "Small City", lid=2, league="UEFA Champions League", rnd="Final"),
            fixture("Small Town", "Small City", lid=504, league="King's Cup", rnd="Semi-finals"),
            fixture("Small Town", "Small City", lid=45, league="FA Cup", rnd="Final"),
            fixture(),
        )
        scores = [policy.priority(f) for f in ordered]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(len(set(scores)), len(scores))

    def test_stage_bonus_is_monotonic_without_minor_score_fallback(self):
        scores = [policy.priority(fixture("Small Town", "Small City", lid=2,
                                         league="UEFA Champions League", rnd=rnd))
                  for rnd in ("Round of 16", "Quarter-finals", "Semi-finals", "Final")]
        self.assertEqual(scores, sorted(scores))
        self.assertEqual(len(set(scores)), 4)
        for rnd in ("Round of 16", "Quarter-finals", "Semi-finals", "Final"):
            self.assertEqual(policy.priority(fixture("Small Town", "Small City", lid=99999,
                                                     league="Minor Cup", rnd=rnd)), 0)

    def test_saudi_derby_is_explained_and_outranks_non_saudi_final(self):
        for home, away, term in (("Al Hilal", "Al Nassr", "ديربي الرياض"),
                                ("Al Ittihad", "Al Ahli Jeddah", "ديربي جدة")):
            f = fixture(home, away, lid=307)
            self.assertTrue(any(term in reason for reason in policy.important_reasons(f)))
            self.assertGreater(policy.priority(f), policy.priority(fixture(
                "Small Town", "Small City", lid=2, league="UEFA Champions League", rnd="Final")))


class KickoffAndSelectionTests(unittest.TestCase):
    def test_aware_kickoff_converted_to_riyadh(self):
        f = fixture(kickoff="2026-12-01T21:00:00Z")
        result = policy.kickoff(f)
        self.assertEqual(result, datetime(2026, 12, 2, 0, tzinfo=RUH))
        self.assertEqual(result.tzinfo, RUH)
        self.assertEqual(policy.kickoff(fixture(kickoff=datetime(2026, 12, 1, 21, tzinfo=timezone.utc))), result)

    def test_invalid_and_naive_dates_are_rejected(self):
        for value in (None, "", "not a date", "2026-12-02", "2026-12-02T19:00:00",
                      "2026-13-02T19:00:00+03:00", 123, datetime(2026, 12, 2, 19)):
            with self.subTest(value=value):
                f = fixture(kickoff=value)
                self.assertIsNone(policy.kickoff(f))
                self.assertEqual(policy.select_day([f], DAY), [])
        for f in (None, {}, [], {"fixture": {}}, {"fixture": None}):
            self.assertIsNone(policy.kickoff(f))

    def test_date_and_iso_string_day_select_the_same_original_fixture(self):
        f = fixture()
        self.assertEqual(policy.select_day([f], DAY), [f])
        self.assertEqual(policy.select_day([f], "2026-12-02"), [f])
        self.assertIs(policy.select_day([f], DAY)[0], f)

    def test_riyadh_midnight_boundaries_and_no_outside_target_day(self):
        previous = fixture(fid=1, kickoff="2026-12-01T20:59:59Z")
        start = fixture(fid=2, kickoff="2026-12-01T21:00:00Z")
        end = fixture(fid=3, kickoff="2026-12-02T20:59:59Z")
        following = fixture(fid=4, kickoff="2026-12-02T21:00:00Z")
        local_next = fixture(fid=5, kickoff="2026-12-03T00:01:00+03:00")
        self.assertEqual(ids(policy.select_day([previous, following, end, start, local_next], DAY)), [2, 3])
        self.assertEqual(ids(policy.select_day([following], "2026-12-03")), [4])

    def test_all_eligible_previews_and_no_minimum_or_ordinary_article_count(self):
        many = [fixture(fid=fid) for fid in range(1, 21)]
        with patch.dict("os.environ", {"ARTICLES_MAX_DAY": "10", "PAGES_MAX_DAY": "100"}):
            self.assertEqual(ids(policy.select_day(many, DAY)), list(range(1, 21)))
        self.assertEqual(policy.select_day([], DAY), [])
        self.assertEqual(policy.select_day([fixture("Arsenal", "Small Club")], DAY), [])
        self.assertEqual(policy.select_day([many[0]], DAY), [many[0]])

    def test_all_eligible_are_ranked_not_input_order_or_first_kickoffs(self):
        candidates = [
            fixture(fid=1, kickoff="2026-12-02T01:00:00+03:00"),
            fixture("Small Town", "Small City", lid=2, league="UEFA Champions League", rnd="Final", fid=2),
            fixture("Egypt", "Morocco", lid=6, league="AFCON", fid=3),
            fixture("Al-Nassr", "Al Sadd", lid=17, league="AFC Champions League", fid=4),
            fixture("Al-Hilal Saudi FC", "Al-Nassr", lid=307, fid=5, kickoff="2026-12-02T23:00:00+03:00"),
        ]
        self.assertEqual(ids(policy.select_day(candidates, DAY)), [5, 4, 3, 2, 1])
        self.assertEqual(ids(policy.select_day(reversed(candidates), DAY)), [5, 4, 3, 2, 1])

    def test_ties_use_kickoff_then_numeric_fixture_id_independent_of_input_order(self):
        candidates = [fixture(fid=100), fixture(fid=2), fixture(fid=10),
                      fixture(fid=50, kickoff="2026-12-02T18:00:00+03:00")]
        expected = [50, 2, 10, 100]
        self.assertEqual(ids(policy.select_day(candidates, DAY)), expected)
        self.assertEqual(ids(policy.select_day(reversed(candidates), DAY)), expected)

    def test_dedup_ids_including_string_ids(self):
        a = fixture(fid=1)
        b = fixture(fid="001")
        c = fixture(fid=2)
        d = fixture(fid=3)
        self.assertEqual(ids(policy.select_day([a, a, b, c, c, d], DAY)), [1, 2, 3])

    def test_duplicate_payloads_choose_highest_rank_then_earliest_on_target_day(self):
        minor = fixture("Arsenal", "Small Club", fid=1)
        common = fixture(fid=1)
        high = fixture("Al Hilal", "Al Nassr", lid=307, fid="1")
        outside = fixture("Al Hilal", "Al Nassr", lid=307, fid=1, kickoff="2026-12-03T01:00:00+03:00")
        early = fixture(fid=2, kickoff="2026-12-02T18:00:00+03:00")
        late = fixture(fid=2, kickoff="2026-12-02T20:00:00+03:00")
        self.assertEqual(policy.select_day([outside, minor, common, high, late, early], DAY), [high, early])

    def test_missing_or_invalid_ids_do_not_consume_slots(self):
        candidates = []
        for fid in (None, "", 0, -1, True, 1.0, {}, [], "abc"):
            candidates.append(fixture(fid=fid))
        missing = fixture()
        missing["fixture"].pop("id")
        candidates.extend([missing, fixture(fid=2)])
        self.assertEqual(ids(policy.select_day(candidates, DAY)), [2])

    def test_invalid_days_fail_closed(self):
        for day in (None, "", "2026-13-02", "20261202", "2026-12-02T00:00:00+03:00",
                    20261202, datetime(2026, 12, 2)):
            with self.subTest(day=day):
                self.assertEqual(policy.select_day([fixture()], day), [])
        self.assertEqual(policy.select_day(None, DAY), [])

    def test_all_eligible_per_kickoff_date_not_across_all_dates(self):
        fixtures = [fixture(fid=i, kickoff=f"2026-12-{d:02d}T19:00:00+03:00")
                    for d in (2, 3) for i in range(d * 100, d * 100 + 5)]
        self.assertEqual(len(policy.select_day(fixtures, "2026-12-02")), 5)
        self.assertEqual(len(policy.select_day(fixtures, "2026-12-03")), 5)


if __name__ == "__main__":
    unittest.main()
