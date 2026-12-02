"""Offline regional-policy regressions; no API, publishing, or secret access.

The two Al Ahly snapshots copy the saved fetched findings.json under
/home/ubuntu/footballcia-ahly-confederation-2026-12-02. Their original flat
match fields are retained below; ID 20 is the separately confirmed provider
competition ID. The provider-style group round is mocked, not a fetched fact.
"""
import copy
from datetime import datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import match_policy as policy
import match_pages as mp
import seo_poster as sp

RUH = ZoneInfo("Asia/Riyadh")
DEC2 = datetime(2026, 12, 2, 12, tzinfo=RUH)
DEC6 = datetime(2026, 12, 6, 12, tzinfo=RUH)

# Source: local fetched JSON, not an invented API fixture or another network call.
SAVED_AHLY_MATCHES = (
    {"id": 1647719, "league": "World - CAF Confederation Cup", "home": "Al Ahly",
     "away": "1º de Agosto", "hl": "https://media.api-sports.io/football/teams/1577.png",
     "al": "https://media.api-sports.io/football/teams/4913.png", "gh": 4, "ga": 0,
     "status": "FT", "minute": 90, "time": "2026-11-29T19:00:00+03:00", "ev": []},
    {"id": 1647729, "league": "World - CAF Confederation Cup", "home": "ASC Kara",
     "away": "Al Ahly", "hl": "https://media.api-sports.io/football/teams/6424.png",
     "al": "https://media.api-sports.io/football/teams/1577.png", "gh": None, "ga": None,
     "status": "NS", "minute": None, "time": "2026-12-06T19:00:00+03:00"},
)


def fixture(home="Al Ahly", away="ASC Kara", *, lid=20,
            league="CAF Confederation Cup", country="World", rnd="Group Stage - 2",
            date="2026-12-02T19:00:00+03:00", fid=100, status="NS"):
    f = {
        "fixture": {"id": fid, "date": date, "status": {"short": status}},
        "league": {"id": lid, "name": league, "round": rnd},
        "teams": {"home": {"name": home}, "away": {"name": away}},
        "goals": {"home": None, "away": None},
    }
    if country is not None:
        f["league"]["country"] = country
    return f


def saved_fixture(match):
    f = fixture(match["home"], match["away"], date=match["time"],
                fid=match["id"], status=match["status"])
    f["goals"] = {"home": match["gh"], "away": match["ga"]}
    f["teams"]["home"]["logo"] = match["hl"]
    f["teams"]["away"]["logo"] = match["al"]
    return f


class EgyptPremierPolicyTests(unittest.TestCase):
    def test_egyptian_big_three_against_nonmajor_opponents_both_venues(self):
        for club in ("Al Ahly", "Zamalek", "Pyramids FC", "Pyramids"):
            for home, away in ((club, "ENPPI"), ("El Gouna FC", club)):
                with self.subTest(home=home, away=away):
                    f = fixture(home, away, lid=233, league="Premier League", country="Egypt")
                    self.assertTrue(policy.major_reasons(f))
                    self.assertTrue(policy.is_major_match(f))

    def test_egypt_id_without_country_or_name_still_identifies_league(self):
        for name in ("Premier League", "", "Egyptian Premier League"):
            with self.subTest(name=name):
                self.assertTrue(policy.is_major_match(fixture(
                    "Al Ahly", "ENPPI", lid=233, league=name, country=None)))

    def test_exact_egyptian_name_with_absent_country_and_unknown_id(self):
        for name in ("Egyptian Premier League", "Egypt Premier League", "الدوري المصري الممتاز"):
            with self.subTest(name=name):
                self.assertTrue(policy.is_major_match(fixture(
                    "Pyramids FC", "ENPPI", lid=None, league=name, country=None)))
        self.assertTrue(policy.is_major_match(fixture(
            "Al Ahly", "ENPPI", lid=None, league="Premier League", country="Egypt")))

    def test_ambiguous_premier_league_without_egypt_evidence_fails_closed(self):
        self.assertFalse(policy.is_major_match(fixture(
            "Al Ahly", "ENPPI", lid=99999, league="Premier League", country=None)))
        self.assertFalse(policy.is_major_match(fixture(
            "Al Ahly", "ENPPI", lid=None, league="Premier League", country=None)))

    def test_conflicting_countries_reject_even_verified_id_and_exact_name(self):
        for country in ("Saudi Arabia", "England", "Fake Egypt", "Egypt U23"):
            with self.subTest(country=country):
                self.assertEqual(policy.major_reasons(fixture(
                    "Al Ahly", "ENPPI", lid=233, league="Egyptian Premier League",
                    country=country)), [])

    def test_egyptian_identity_is_not_saudi_ahli_or_ahly_substring(self):
        for club in ("Al-Ahli Jeddah", "Al-Ahli Saudi FC", "Al Ahli", "Ahly",
                     "Al Ahly Town", "Al Ahly Academy", "Al Ahly W", "Al Ahly B"):
            with self.subTest(club=club):
                self.assertFalse(policy.is_major_match(fixture(
                    club, "ENPPI", lid=233, league="Premier League", country="Egypt")))

    def test_exact_egyptian_aliases_are_scoped(self):
        for club in ("Al-Ahly", "Al Ahly SC", "Al Ahly Cairo", "Al Ahly (Egypt)", "Zamalek SC"):
            with self.subTest(club=club):
                self.assertTrue(policy.is_major_match(fixture(
                    club, "ENPPI", lid=233, league="Premier League", country="Egypt")))
                self.assertFalse(policy.is_major_match(fixture(
                    club, "Small Club", lid=99999, league="Friendlies Clubs", country="World")))

    def test_other_egyptian_games_and_other_leagues_stay_strict(self):
        for home, away, lid, league, country in (
            ("ENPPI", "El Gouna FC", 233, "Premier League", "Egypt"),
            ("Al Ahly", "ENPPI", 99999, "Egypt Cup", "Egypt"),
            ("Al Ahly", "ENPPI", 39, "Premier League", "England"),
            ("Pyramids", "ENPPI", 99999, "Friendly", "Egypt"),
        ):
            with self.subTest(home=home, away=away, league=league):
                self.assertFalse(policy.is_major_match(fixture(
                    home, away, lid=lid, league=league, country=country)))


class AfricanClubPolicyTests(unittest.TestCase):
    def test_curated_clubs_qualify_in_caf_group_competitions(self):
        for club in policy.AFRICA_IMPORTANT_CLUBS:
            for lid, name in ((12, "CAF Champions League"), (20, "CAF Confederation Cup"),
                              (1043, "African Football League")):
                for home, away in ((club, "ASC Kara"), ("1º de Agosto", club)):
                    with self.subTest(club=club, lid=lid, home=home):
                        self.assertTrue(policy.major_reasons(fixture(home, away, lid=lid, league=name)))

    def test_round_is_not_required_or_mistaken_for_a_knockout_requirement(self):
        for rnd in ("Group Stage - 1", "Group A - 2", "Preliminary Round", "", None):
            with self.subTest(rnd=rnd):
                self.assertTrue(policy.is_major_match(fixture(rnd=rnd)))
        f = fixture()
        f["league"].pop("round")
        self.assertTrue(policy.is_major_match(f))

    def test_exact_regional_aliases_work_but_not_substrings(self):
        for club in ("Raja Club Athletic", "Raja CA", "Renaissance Berkane", "RSB Berkane",
                     "Pyramids", "Wydad Casablanca", "Esperance Tunis"):
            with self.subTest(club=club):
                self.assertTrue(policy.is_major_match(fixture(club)))
        for club in ("Raja Town", "Renaissance Berkane Academy", "Pyramids B",
                     "Al-Ahli Jeddah", "Al Ahli", "Ahly", "Pyramids FC II"):
            with self.subTest(club=club):
                self.assertFalse(policy.is_major_match(fixture(club)))

    def test_caf_names_are_exact_and_country_must_be_consistent(self):
        for name in policy.CAF_CLUB_COMPETITION_NAMES:
            for country in (None, "World", "Africa"):
                with self.subTest(name=name, country=country):
                    self.assertTrue(policy.is_major_match(fixture(lid=99999, league=name, country=country)))
        for name in ("Minor CAF Confederation Cup", "CAF Confederation Cup Friendly"):
            with self.subTest(name=name):
                self.assertFalse(policy.is_major_match(fixture(lid=99999, league=name)))
        for country in ("England", "Egypt", "Saudi Arabia", "Fake Africa"):
            with self.subTest(country=country):
                self.assertFalse(policy.is_major_match(fixture(country=country)))

    def test_regional_curated_clubs_do_not_expand_global_friendlies(self):
        self.assertNotIn("Pyramids FC", policy.MAJOR_CLUBS)
        self.assertNotIn("Raja Casablanca", policy.MAJOR_CLUBS)
        self.assertNotIn("RS Berkane", policy.MAJOR_CLUBS)
        for home, away in (("Pyramids FC", "Arsenal"), ("Raja Casablanca", "RS Berkane"),
                           ("Mamelodi Sundowns", "Liverpool")):
            with self.subTest(home=home, away=away):
                self.assertFalse(policy.is_major_match(fixture(
                    home, away, lid=99999, league="Friendlies Clubs")))

    def test_unimportant_caf_group_games_and_european_one_major_games_stay_excluded(self):
        self.assertFalse(policy.is_major_match(fixture("ASC Kara", "1º de Agosto")))
        self.assertFalse(policy.is_major_match(fixture("Arsenal", "ASC Kara")))
        self.assertFalse(policy.is_major_match(fixture(
            "Arsenal", "Small Club", lid=2, league="UEFA Champions League")))
        self.assertFalse(policy.is_major_match(fixture(
            "Al-Hilal Saudi FC", "Al Fateh", lid=307, league="Pro League", country="Saudi Arabia")))

    def test_existing_global_major_and_knockout_rules_are_preserved(self):
        self.assertTrue(policy.is_major_match(fixture(
            "Arsenal", "Liverpool", lid=39, league="Premier League", country="England")))
        self.assertTrue(policy.is_major_match(fixture(
            "Arsenal", "Small Club", lid=2, league="UEFA Champions League", rnd="Quarter-finals")))
        self.assertTrue(policy.is_major_match(fixture(
            "Small Town", "Small City", lid=45, league="FA Cup", rnd="Final", country="England")))


class AfricanNationalPolicyTests(unittest.TestCase):
    def test_new_ids_match_the_locally_verified_provider_catalog(self):
        self.assertEqual(policy.CAF_CLUB_COMPETITION_IDS, frozenset({12, 20, 1043}))
        self.assertEqual(policy.AFCON_QUALIFIER_IDS, frozenset({36}))
        self.assertEqual(policy.CAF_SUPER_CUP_IDS, frozenset({533}))
        self.assertEqual(policy.AFRICAN_NATIONS_CHAMPIONSHIP_IDS, frozenset({19}))
        self.assertEqual(policy.AFRICAN_NATIONS_CHAMPIONSHIP_QUALIFIER_IDS, frozenset({1163}))

    def test_afcon_finals_covers_nonmajor_nations_in_group_stage(self):
        for home, away in (("Comoros", "Botswana"), ("Benin", "Zambia"),
                           ("Côte d’Ivoire", "Cape Verde")):
            with self.subTest(home=home, away=away):
                self.assertTrue(policy.major_reasons(fixture(
                    home, away, lid=6, league="Africa Cup of Nations")))

    def test_afcon_verified_id_and_exact_names_without_round(self):
        f = fixture("Tanzania", "Namibia", lid=6, league="", rnd=None)
        self.assertTrue(policy.is_major_match(f))
        for name in policy.AFCON_FINALS_NAMES:
            with self.subTest(name=name):
                self.assertTrue(policy.is_major_match(fixture(
                    "Tanzania", "Namibia", lid=None, league=name, country=None)))

    def test_all_curated_african_majors_get_world_cup_qualifier_coverage(self):
        for nation in policy.AFRICA_IMPORTANT_NATIONS:
            for home, away in ((nation, "Lesotho"), ("Eswatini", nation)):
                with self.subTest(home=home, away=away):
                    self.assertTrue(policy.major_reasons(fixture(
                        home, away, lid=29, league="World Cup - Qualification Africa")))

    def test_qualification_is_not_all_nations_or_all_world_qualifiers(self):
        self.assertFalse(policy.is_major_match(fixture(
            "Lesotho", "Eswatini", lid=29, league="World Cup - Qualification Africa")))
        self.assertFalse(policy.is_major_match(fixture(
            "Egypt", "Lesotho", lid=30, league="World Cup - Qualification Asia")))
        self.assertFalse(policy.is_major_match(fixture(
            "Senegal", "Lesotho", lid=99999, league="Friendly")))
        self.assertFalse(policy.is_major_match(fixture(
            "Senegal", "Nigeria", lid=99999, league="Friendly")))
        self.assertNotIn("Senegal", policy.MAJOR_NATIONS)
        self.assertFalse(policy.is_major_match(fixture(
            "Senegal", "Lesotho", lid=1072, league="All Africa Games")))

    def test_qualifier_exact_names_work_without_guessing_provider_ids(self):
        for name in (policy.AFCON_QUALIFIER_NAMES | policy.AFRICA_WORLD_CUP_QUALIFIER_NAMES
                     | policy.AFRICAN_NATIONS_CHAMPIONSHIP_QUALIFIER_NAMES):
            with self.subTest(name=name):
                self.assertTrue(policy.is_major_match(fixture(
                    "Egypt", "Lesotho", lid=None, league=name)))
                self.assertFalse(policy.is_major_match(fixture(
                    "Lesotho", "Eswatini", lid=None, league=name)))
        for name in ("AFCON Qualification Friendly", "Minor Africa Cup of Nations", "Qualifier"):
            with self.subTest(name=name):
                self.assertFalse(policy.is_major_match(fixture(
                    "Egypt", "Lesotho", lid=99999, league=name)))

    def test_verified_afcon_and_chan_qualifier_ids_cover_majors_without_names(self):
        for lid in (36, 1163):
            with self.subTest(lid=lid):
                self.assertTrue(policy.is_major_match(fixture(
                    "Egypt", "Lesotho", lid=lid, league="")))
                self.assertFalse(policy.is_major_match(fixture(
                    "Lesotho", "Eswatini", lid=lid, league="")))

    def test_national_aliases_are_exact_and_do_not_turn_clubs_into_nations(self):
        for nation in ("Cote d'Ivoire", "Côte d’Ivoire", "Congo DR", "Democratic Republic of the Congo"):
            with self.subTest(nation=nation):
                self.assertTrue(policy.is_major_match(fixture(
                    nation, "Lesotho", lid=29, league="World Cup - Qualification Africa")))
        for home, away in (("Al Ahly", "ASC Kara"), ("Egypt FC", "Lesotho"),
                           ("Egypt", "Lesotho Town"), ("Arsenal", "Lesotho")):
            with self.subTest(home=home, away=away):
                self.assertFalse(policy.is_major_match(fixture(
                    home, away, lid=6, league="Africa Cup of Nations")))

    def test_finals_names_are_distinct_from_qualification_and_conflicting_ids(self):
        for lid, name in ((None, "Africa Cup of Nations Qualification"),
                          (29, "Africa Cup of Nations"), (6, "AFCON Qualification")):
            with self.subTest(lid=lid, name=name):
                self.assertFalse(policy.is_major_match(fixture(
                    "Lesotho", "Eswatini", lid=lid, league=name)))
        self.assertFalse(policy.is_major_match(fixture(
            "Al Ahly", "ASC Kara", lid=233, league="CAF Confederation Cup")))

    def test_national_competitions_reject_conflicting_countries(self):
        for lid, name in ((6, "Africa Cup of Nations"),
                          (29, "World Cup - Qualification Africa"),
                          (None, "AFCON Qualification"),
                          (None, "African Nations Championship")):
            with self.subTest(lid=lid, name=name):
                self.assertFalse(policy.is_major_match(fixture(
                    "Egypt", "Lesotho", lid=lid, league=name, country="England")))

    def test_chan_finals_verified_id_and_exact_name(self):
        self.assertTrue(policy.is_major_match(fixture(
            "Namibia", "Uganda", lid=19, league="")))
        self.assertTrue(policy.is_major_match(fixture(
            "Namibia", "Uganda", lid=None, league="African Nations Championship")))
        self.assertFalse(policy.is_major_match(fixture(
            "Namibia", "Uganda", lid=None, league="African Nations Championship Qualification")))
        self.assertFalse(policy.is_major_match(fixture(
            "Namibia", "Uganda", lid=99999, league="CHAN")))

    def test_caf_super_cup_verified_id_and_exact_name_with_major_club(self):
        self.assertTrue(policy.is_major_match(fixture(
            "RS Berkane", "Small Club", lid=533, league="", rnd="Final")))
        for name in policy.CAF_SUPER_CUP_NAMES:
            with self.subTest(name=name):
                self.assertTrue(policy.is_major_match(fixture(
                    "RS Berkane", "Small Club", lid=None, league=name, rnd="Final")))
        self.assertFalse(policy.is_major_match(fixture(
            "RS Berkane", "Small Club", lid=99999, league="Minor CAF Super Cup")))
        self.assertFalse(policy.is_major_match(fixture(
            "RS Berkane", "Small Club", lid=None, league="CAF Super Cup", country="Saudi Arabia")))


class SeniorOnlyAndActualFixtureTests(unittest.TestCase):
    def test_public_senior_helper_is_independent_of_importance_dates_and_leagues(self):
        f = fixture("ENPPI", "El Gouna FC", lid=233, league="Premier League", country="Egypt",
                    date="2026-12-06T19:00:00+03:00")
        self.assertTrue(policy.is_senior_fixture(f))
        self.assertFalse(policy.is_major_match(f))
        self.assertFalse(policy.is_today_fixture(f, now=DEC2))
        f["league"] = {"id": 99999, "name": "Unknown League"}
        self.assertTrue(policy.is_senior_fixture(f))

    def test_public_senior_helper_rejects_missing_or_malformed_sides(self):
        for f in (None, {}, {"teams": {}}, fixture("", "ASC Kara"),
                  fixture("Al Ahly", None), fixture("Al Ahly", "Al-Ahly")):
            with self.subTest(f=f):
                self.assertFalse(policy.is_senior_fixture(f))

    def test_every_new_path_rejects_women_youth_and_reserve_teams(self):
        cases = (
            ("Al Ahly", "ENPPI", 233, "Premier League", "Egypt"),
            ("Pyramids FC", "ASC Kara", 20, "CAF Confederation Cup", "World"),
            ("Raja Casablanca", "ASC Kara", 12, "CAF Champions League", "World"),
            ("Comoros", "Botswana", 6, "Africa Cup of Nations", "World"),
            ("Egypt", "Lesotho", 29, "World Cup - Qualification Africa", "World"),
            ("Egypt", "Lesotho", 36, "AFCON Qualification", "World"),
            ("RS Berkane", "Small Club", 533, "CAF Super Cup", "World"),
            ("Namibia", "Uganda", 19, "African Nations Championship", "World"),
            ("Egypt", "Lesotho", 1163, "African Nations Championship - Qualification", "World"),
        )
        for home, away, lid, name, country in cases:
            for suffix in (" Women", " W", " (W)", " w", " (w) ", " U20", " U-23",
                           " Reserves", " II", " ii ", " B", " b"):
                for side in ("home", "away"):
                    with self.subTest(lid=lid, name=name, suffix=suffix, side=side):
                        f = fixture(home, away, lid=lid, league=name, country=country, rnd="Final")
                        f["teams"][side]["name"] += suffix
                        self.assertFalse(policy.is_senior_fixture(f))
                        self.assertEqual(policy.major_reasons(f), [])

    def test_women_youth_or_reserve_competition_names_always_rejected(self):
        for suffix in (" Women", " U17", " Reserves", " للسيدات", " تحت 20 سنة"):
            with self.subTest(suffix=suffix):
                f = fixture(league="CAF Confederation Cup" + suffix)
                self.assertFalse(policy.is_senior_fixture(f))
                self.assertFalse(policy.is_major_match(f))

    def test_saved_actual_al_ahly_group_matches_are_report_eligible(self):
        for match in SAVED_AHLY_MATCHES:
            with self.subTest(fid=match["id"]):
                f = saved_fixture(match)
                self.assertTrue(policy.major_reasons(f))
                # Both report and page modules import the same shared function.
                self.assertEqual(sp.major_reasons(f), policy.major_reasons(f))
                self.assertEqual(mp.major_reasons(f), policy.major_reasons(f))
        self.assertEqual(saved_fixture(SAVED_AHLY_MATCHES[0])["goals"], {"home": 4, "away": 0})

    def test_dec6_remains_rejected_for_dec2_prematch_but_accepted_on_dec6(self):
        f = saved_fixture(SAVED_AHLY_MATCHES[1])
        self.assertTrue(policy.is_major_match(f))
        self.assertFalse(policy.is_today_fixture(f, now=DEC2))
        self.assertEqual(mp.page_reasons(f, now=DEC2), [])
        self.assertTrue(policy.is_today_fixture(f, now=DEC6))
        self.assertTrue(mp.page_reasons(f, now=DEC6))
        self.assertEqual(mp.page_reasons(f, now=DEC6.replace(hour=20)), [])

    def test_past_finished_fixture_is_not_a_prematch_candidate(self):
        f = saved_fixture(SAVED_AHLY_MATCHES[0])
        self.assertTrue(policy.is_major_match(f))
        self.assertEqual(mp.page_reasons(f, now=DEC2), [])
        self.assertEqual(mp.page_reasons(f, now=datetime(2026, 11, 29, 12, tzinfo=RUH)), [])

    def test_create_page_rejects_future_actual_match_before_any_generation(self):
        f = saved_fixture(SAVED_AHLY_MATCHES[1])
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(DEC2.timestamp(), tz=tz)
        with patch.object(mp, "datetime", Clock), patch.object(mp, "facts_for") as facts, \
                patch.object(mp.sp, "publish") as publish:
            self.assertFalse(mp.create_page(f, {}, {"pages": {}, "styles": {}}, {}, 0))
        facts.assert_not_called()
        publish.assert_not_called()

    def test_policy_never_mutates_saved_fixture(self):
        f = saved_fixture(SAVED_AHLY_MATCHES[1])
        before = copy.deepcopy(f)
        policy.major_reasons(f)
        mp.page_reasons(f, now=DEC6)
        self.assertEqual(f, before)


if __name__ == "__main__":
    unittest.main()
