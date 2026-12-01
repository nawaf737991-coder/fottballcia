"""Regression tests for immediate final reports; no API calls or publishing."""
import copy
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seo_poster as sp


def fixture(status="FT", home=2, away=1):
    return {
        "fixture": {
            "id": 999999001,
            "status": {"short": status},
            "date": (datetime.now(sp.sb.TZ) - timedelta(minutes=100)).isoformat(),
        },
        "league": {"id": 39, "name": "Premier League"},
        "teams": {"home": {"name": "Liverpool"}, "away": {"name": "Arsenal"}},
        "goals": {"home": home, "away": away},
        "events": [],
    }


class ReportTimingTests(unittest.TestCase):
    def test_only_official_final_statuses(self):
        for status in ("FT", "AET", "PEN"):
            with self.subTest(status=status):
                self.assertTrue(sp.confirmed_finished(fixture(status)))
        for status in ("NS", "1H", "HT", "2H", "ET", "BT", "P", "INT", "PST", "CANC", "ABD"):
            with self.subTest(status=status):
                self.assertFalse(sp.confirmed_finished(fixture(status)))

    def test_incomplete_or_invalid_result_is_not_published(self):
        for home, away in ((None, 1), (2, None), (-1, 0), (True, 0), ("2", 1)):
            with self.subTest(home=home, away=away):
                self.assertFalse(sp.confirmed_finished(fixture(home=home, away=away)))
        self.assertTrue(sp.confirmed_finished(fixture(home=0, away=0)))

    def test_no_wait_until_125_minutes_after_kickoff(self):
        f = fixture()
        with patch.object(sp.sb, "football", return_value=[f]) as api, \
                patch.object(sp.Q, "report_notable", return_value=["big match"]), \
                patch.object(sp, "match_facts", side_effect=ValueError("stop test before writing")) as facts, \
                patch.object(sp, "publish") as publish:
            sp._reports_loop({"reports": []}, [f], 1)
        api.assert_called_once_with("fixtures", id=f["fixture"]["id"])
        facts.assert_called_once_with(f)
        publish.assert_not_called()

    def test_source_rechecked_before_writing(self):
        f = fixture()
        for status in ("2H", "ET"):
            revised = copy.deepcopy(f)
            revised["fixture"]["status"]["short"] = status
            with self.subTest(status=status), \
                    patch.object(sp.sb, "football", return_value=[revised]), \
                    patch.object(sp, "match_facts") as facts, \
                    patch.object(sp, "publish") as publish:
                state = {"reports": []}
                sp._reports_loop(state, [f], 1)
                facts.assert_not_called()
                publish.assert_not_called()
                self.assertEqual(state["reports"], [])

    def test_existing_report_never_regenerated(self):
        f = fixture()
        with patch.object(sp.sb, "football") as api, patch.object(sp, "publish") as publish:
            sp._reports_loop({"reports": [f["fixture"]["id"]]}, [f], 1)
        api.assert_not_called()
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
