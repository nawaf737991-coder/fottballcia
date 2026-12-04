"""Offline regressions for the owner's 2026-12-04 club-list alignment.

No API, model, publisher, credentials, browser or external research is used.
"""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import match_policy as policy
import important_match_policy as important


# Freeze the full legacy list, including clubs beyond the important-preview list.
PRIOR_MAJOR_CLUBS = frozenset({
    "Al-Hilal Saudi FC", "Al-Nassr", "Al-Ittihad FC", "Al-Ahli Jeddah",
    "Real Madrid", "Barcelona", "Atletico Madrid", "Manchester City", "Arsenal",
    "Liverpool", "Chelsea", "Manchester United", "Tottenham", "Bayern München",
    "Borussia Dortmund", "Bayer Leverkusen", "Paris Saint Germain", "Inter",
    "AC Milan", "Juventus", "Napoli", "AS Roma", "Newcastle", "Al Ahly", "Zamalek",
    "Wydad AC", "Esperance Sportive De Tunis",
})
QADISIYAH_NAMES = (
    "Al-Qadisiyah FC", "Al Qadisiyah FC", "Al-Qadsiah", "Al Qadsiah",
    "Al-Qadsiah Saudi", "Al Qadsiah Saudi", "Al-Qadisiyah Saudi FC",
)


def fixture(home, away, *, lid=307, league="Pro League", country="Saudi Arabia",
            rnd="Regular Season - 14", status="NS"):
    return {
        "fixture": {"id": 1001, "date": "2026-12-04T21:00:00+03:00",
                    "status": {"short": status}},
        "teams": {"home": {"name": home}, "away": {"name": away}},
        "league": {"id": lid, "name": league, "country": country, "round": rnd},
        "goals": {"home": None, "away": None},
    }


class PriorityClubAlignmentTests(unittest.TestCase):
    def test_only_qadisiyah_is_added_and_all_prior_clubs_remain(self):
        self.assertEqual(policy.MAJOR_CLUBS, PRIOR_MAJOR_CLUBS | {"Al-Qadisiyah FC"})
        self.assertLessEqual(important.LISTED_CLUBS, policy.MAJOR_CLUBS)
        for club in sorted(PRIOR_MAJOR_CLUBS | important.LISTED_CLUBS):
            opponent = "Arsenal" if club != "Arsenal" else "Liverpool"
            with self.subTest(club=club):
                self.assertIn(club, policy.MAJOR_CLUBS)
                self.assertTrue(policy.major_reasons(fixture(club, opponent)))

    def test_nassr_qadisiyah_and_all_exact_aliases_qualify_both_sides(self):
        for qadisiyah in QADISIYAH_NAMES:
            for nassr in ("Al-Nassr", "Al Nassr", "Al-Nassr FC"):
                for home, away in ((nassr, qadisiyah), (qadisiyah, nassr)):
                    with self.subTest(home=home, away=away):
                        f = fixture(home, away)
                        self.assertTrue(policy.is_senior_fixture(f))
                        self.assertTrue(policy.is_major_match(f))
                        self.assertTrue(important.important_reasons(f))

    def test_qadisiyah_alias_map_matches_important_policy_exactly(self):
        canonical = policy._key("Al-Qadisiyah FC")
        expected = {important._key(name) for name in QADISIYAH_NAMES[1:]}
        for module in (policy, important):
            with self.subTest(module=module.__name__):
                actual = {name for name, target in module._ALIASES.items()
                          if target == canonical}
                self.assertEqual(actual, expected)

    def test_unapproved_names_and_substrings_do_not_become_major(self):
        for name in ("Al-Qadisiyah", "Al Qadisiyah", "Qadisiyah", "Al-Qadsiah FC",
                     "Al-Qadsiah Town", "Al-Qadisiyah FC Town", "Al-Qadisiyah FC United"):
            for home, away in ((name, "Al-Nassr"), ("Al-Nassr", name)):
                with self.subTest(home=home, away=away):
                    self.assertEqual(policy.major_reasons(fixture(home, away)), [])

    def test_new_membership_does_not_allow_every_ordinary_fixture(self):
        for home, away in (("Al-Qadisiyah FC", "Al Shabab"),
                           ("Al Fateh", "Al-Qadsiah"),
                           ("Al-Hilal Saudi FC", "Al Fateh"),
                           ("Al Shabab", "Al-Ahli Jeddah"),
                           ("Arsenal", "Burnley"), ("Brentford", "Arsenal"),
                           ("Bournemouth", "Brighton")):
            with self.subTest(home=home, away=away):
                f = fixture(home, away)
                f["goals"] = {"home": 4, "away": 2}
                f["events"] = [{"type": "Card", "detail": "Red Card"}]
                self.assertFalse(policy.is_major_match(f))

    def test_women_youth_reserve_teams_are_rejected_for_every_alias(self):
        for name in QADISIYAH_NAMES:
            for suffix in (" Women", " W", " (W)", " U20", " U-23", " Under 21",
                           " Youth", " Academy", " Reserves", " B", " II", " III",
                           " سيدات", " تحت 20", " رديف"):
                for side in ("home", "away"):
                    with self.subTest(name=name, suffix=suffix, side=side):
                        f = fixture(name, "Al-Nassr", rnd="Final", lid=504,
                                    league="King's Cup")
                        f["teams"][side]["name"] += suffix
                        self.assertFalse(policy.is_senior_fixture(f))
                        self.assertEqual(policy.major_reasons(f), [])

    def test_non_senior_competitions_and_rounds_still_fail_closed(self):
        for field in ("name", "round"):
            for label in ("Women", "Women's League", "U19", "Youth", "Reserves",
                          "دوري السيدات", "دوري تحت 20 سنة"):
                with self.subTest(field=field, label=label):
                    f = fixture("Al-Nassr", "Al-Qadisiyah FC")
                    f["league"][field] = label
                    self.assertFalse(policy.is_senior_fixture(f))
                    self.assertFalse(policy.is_major_match(f))

    def test_aliases_of_same_team_are_not_a_fixture(self):
        for alias in QADISIYAH_NAMES:
            with self.subTest(alias=alias):
                f = fixture("Al-Qadisiyah FC", alias)
                self.assertFalse(policy.is_senior_fixture(f))
                self.assertEqual(policy.major_reasons(f), [])

    def test_existing_egypt_africa_coverage_and_boundaries_remain(self):
        for club in policy.EGYPT_IMPORTANT_CLUBS:
            self.assertTrue(policy.is_major_match(fixture(
                club, "ENPPI", lid=233, league="Premier League", country="Egypt")))
        for club in policy.AFRICA_IMPORTANT_CLUBS:
            for lid, league in ((12, "CAF Champions League"),
                                (20, "CAF Confederation Cup"),
                                (1043, "African Football League")):
                with self.subTest(club=club, lid=lid):
                    self.assertTrue(policy.is_major_match(fixture(
                        club, "ASC Kara", lid=lid, league=league, country="World")))
        self.assertTrue(policy.is_major_match(fixture(
            "Comoros", "Botswana", lid=6, league="Africa Cup of Nations", country="World")))
        self.assertFalse(policy.is_major_match(fixture(
            "Pyramids FC", "Al-Qadisiyah FC", lid=10, league="Friendlies Clubs", country="World")))
        self.assertFalse(policy.is_major_match(fixture(
            "Al-Qadisiyah FC", "ASC Kara", lid=20, league="CAF Confederation Cup", country="World")))

    def test_status_does_not_grant_importance_or_mutate_fixture(self):
        for status in ("NS", "TBD", "1H", "2H", "FT", "AET", "PEN", "PST", "CANC"):
            with self.subTest(status=status):
                f = fixture("Al-Nassr", "Al-Qadsiah", status=status)
                before = copy.deepcopy(f)
                self.assertTrue(policy.is_major_match(f))
                self.assertEqual(f, before)
                self.assertFalse(policy.is_major_match(fixture(
                    "Al-Qadsiah", "Al Shabab", status=status)))


if __name__ == "__main__":
    unittest.main()
