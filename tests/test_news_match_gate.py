"""Mock-only tests for RSS fixture validation; no API calls or publication."""
import copy
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from news_match_gate import FixtureNewsGate, score_in_title

RUH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2026, 12, 1, 15, 0, tzinfo=RUH)


def fixture(home="Barcelona", away="Atletico Madrid", day=1, status="NS"):
    return {
        "fixture": {"id": 999, "date": datetime(2026, 12, day, 23, 0, tzinfo=RUH).isoformat(),
                    "status": {"short": status}},
        "league": {"id": 140, "name": "La Liga", "round": "Regular Season - 15"},
        "teams": {"home": {"name": home}, "away": {"name": away}},
        "goals": {"home": 2 if status == "FT" else None, "away": 1 if status == "FT" else None},
    }


def article(category="schedule", teams=None):
    return {"category": category, "teams_en": teams or ["Barcelona", "Atletico Madrid"]}


class NewsMatchGateTests(unittest.TestCase):
    def test_nonmatch_news_does_not_fetch_fixtures(self):
        api = Mock()
        self.assertTrue(FixtureNewsGate(NOW, api).allow({"category": "transfer", "article_type": "news"}))
        api.assert_not_called()

    def test_today_major_preview_allowed_and_fetch_cached(self):
        api = Mock(return_value=[fixture()])
        gate = FixtureNewsGate(NOW, api)
        self.assertTrue(gate.allow(article()))
        self.assertTrue(gate.allow(article("lineup")))
        api.assert_called_once_with("fixtures", date="2026-12-01", timezone="Asia/Riyadh")

    def test_tomorrow_major_preview_rejected_even_if_api_returns_it(self):
        self.assertFalse(FixtureNewsGate(NOW, Mock(return_value=[fixture(day=2)])).allow(article()))

    def test_live_clock_and_fixture_cache_refresh_across_midnight(self):
        api = Mock(return_value=[fixture()])
        gate = FixtureNewsGate(fetch=api)
        with patch("news_match_gate.datetime") as clock:
            clock.now.return_value = NOW
            self.assertTrue(gate.allow(article()))
            clock.now.return_value = NOW + timedelta(days=1)
            self.assertFalse(gate.allow(article()))
        self.assertEqual(api.call_count, 2)
        self.assertEqual(api.call_args.kwargs["date"], "2026-12-02")

    def test_one_big_team_or_no_big_teams_not_enough(self):
        for home, away in (("Brentford", "Arsenal"), ("Bournemouth", "Brighton")):
            with self.subTest(home=home):
                f = fixture(home, away)
                f["league"] = {"id": 39, "name": "Premier League", "round": "Regular Season - 15"}
                gate = FixtureNewsGate(NOW, Mock(return_value=[f]))
                self.assertFalse(gate.allow(article(teams=[home, away])))

    def test_missing_teams_or_api_failure_fails_closed(self):
        gate = FixtureNewsGate(NOW, Mock(side_effect=RuntimeError("offline")))
        self.assertFalse(gate.allow(article()))
        self.assertFalse(gate.allow({"category": "match", "teams_en": ["Barcelona"]}))

    def test_report_requires_official_end_and_valid_goals(self):
        self.assertFalse(FixtureNewsGate(NOW, Mock(return_value=[fixture()])).allow(article("match")))
        finished = fixture(status="FT")
        self.assertTrue(FixtureNewsGate(NOW, Mock(return_value=[finished])).allow(article("match")))
        finished["goals"]["home"] = None
        self.assertFalse(FixtureNewsGate(NOW, Mock(return_value=[finished])).allow(article("match")))

    def test_finished_match_is_not_an_upcoming_preview(self):
        self.assertFalse(FixtureNewsGate(NOW, Mock(return_value=[fixture(status="FT")])).allow(article()))

    def test_article_type_and_source_cannot_bypass_gate_via_category(self):
        gate = FixtureNewsGate(NOW, Mock(return_value=[]))
        data = {"category": "star", "article_type": "match_preview", "teams_en": ["Barcelona", "Atletico Madrid"]}
        self.assertFalse(gate.allow(data))
        data["article_type"] = "news"
        self.assertFalse(gate.allow(data, "Barcelona v Atletico preview"))

    def test_new_headlines_not_result_templates_or_numeric_scores(self):
        for title in ("نتيجة مباراة الهلال والنصر", "برشلونة يهزم أتلتيكو 2-1", "تعادل ١:١ بين الفريقين"):
            self.assertTrue(score_in_title(title))
        for title in ("برشلونة يتفوق على أتلتيكو في الدوري الإسباني", "النصر يجدد عقد نجمه حتى 2028"):
            self.assertFalse(score_in_title(title))


if __name__ == "__main__":
    unittest.main()
