"""Offline team-cover regression tests; publisher and football APIs are mocked."""
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import navy_cover_migrate as migration

POST_ID = "1234567890123456789"
NAVY = migration.TARGET_BASE + POST_ID + ".jpg"
TITLE = "مباريات الهلال القادمة والقنوات الناقلة"
BODY = ('<div dir="rtl"><p><img src="https://media.api-sports.io/football/teams/2932.png" '
        'alt="مباريات الهلال القادمة" width="130" height="130" '
        'style="width:130px;height:auto"></p><h2>المواعيد</h2>'
        '<table><tr><td>الهلال &amp; النصر</td><td>20:00</td></tr></table>'
        '<p>آخر تحديث: لا يتغير</p><img src="later.png"></div>')
NOW = datetime(2026, 12, 1, 12, tzinfo=timezone(timedelta(hours=3)))
SIG = hashlib.md5(json.dumps(["v2", [], [], None], sort_keys=True).encode()).hexdigest()


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


def load_team_module():
    """Never import the real publishing/API modules, even during discovery."""
    sports = ModuleType("sports_bot")
    sports.TZ = NOW.tzinfo
    sports.blogger = mock.Mock(return_value={"content": '<img src="' + NAVY + '">'})
    sports.update = mock.Mock()
    sports.football = mock.Mock(return_value=[])
    seo = ModuleType("seo_poster")
    seo.LEAGUES = {307: "الدوري السعودي"}
    seo.check_billing = mock.Mock()
    seo.why = str
    matches = ModuleType("matches_page")
    matches.CACHE = "mock-cache.json"
    matches.NAMES = {"teams": {}}
    matches.SITE = "https://example.test"
    matches.load = mock.Mock(return_value={})
    matches.save = mock.Mock()
    spec = importlib.util.spec_from_file_location("team_pages_cover_test", ROOT / "team_pages.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {
        "sports_bot": sports, "seo_poster": seo, "matches_page": matches,
    }):
        spec.loader.exec_module(module)
    return module


class TeamCoverPreservationTests(unittest.TestCase):
    def setUp(self):
        self.team = load_team_module()

    def run_main(self, state, **options):
        team = self.team
        def load(path, default):
            return state if path == team.STATE else {}
        with contextlib.ExitStack() as stack:
            patches = {
                "DRY": False, "TEAMS": {2932: team.TEAMS[2932]},
                "PER_RUN": 6, "REFRESH_H": 6, "datetime": FixedDateTime,
                "load": mock.Mock(side_effect=load),
                "previews_map": mock.Mock(return_value={}),
                "build": mock.Mock(return_value=(TITLE, BODY)),
            }
            patches.update(options)
            for key, value in patches.items():
                stack.enter_context(mock.patch.object(team, key, value))
            stack.enter_context(mock.patch.object(team.time, "sleep"))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            team.main()

    def assert_fixture_requests(self, tids):
        expected = []
        for tid in tids:
            expected.extend([
                mock.call("fixtures", team=tid, next=6, timezone="Asia/Riyadh"),
                mock.call("fixtures", team=tid, last=6, timezone="Asia/Riyadh"),
            ])
        self.assertEqual(self.team.sb.football.call_args_list, expected)

    def test_protected_existing_cover_kept(self):
        result = self.team.preserve_migrated_cover(POST_ID, TITLE, BODY)
        cover = migration.first_cover(result)
        self.assertEqual(cover["src"], NAVY)
        self.assertEqual((cover["width"], cover["height"], cover["marker"]),
                         ("1200", "675", "navy-v1"))
        self.team.sb.blogger.assert_called_once_with("/posts/" + POST_ID, fields="content")
        self.team.sb.football.assert_not_called()
        self.team.sb.update.assert_not_called()

    def test_unprotected_unchanged(self):
        for content in ('<img src="old.jpg" data-cover="navy-v1">',
                        '<p>بدون صورة</p>', '<img alt="no source">',
                        '<img src="old.jpg"><img src="' + NAVY + '">'):
            with self.subTest(content=content):
                self.team.sb.blogger.return_value = {"content": content}
                with mock.patch.object(migration, "migrate_cover") as migrate:
                    result = self.team.preserve_migrated_cover(POST_ID, TITLE, BODY)
                self.assertIs(result, BODY)
                migrate.assert_not_called()

    def test_malformed_host_and_nonexact_paths_not_accepted(self):
        urls = (
            NAVY.replace(".github.io", ".github.io.evil.test"),
            NAVY.replace("https://", "https://evil@"),
            NAVY.replace(".github.io", ".github.io:443"),
            NAVY.replace("https://", "http://"),
            NAVY.replace("https://", "//"),
            NAVY.replace("nawaf737991-coder", "another-owner"),
            NAVY.replace("/fottballcia/", "/other/"),
            NAVY.replace("navy-backfill-v1", "navy-backfill-v2"),
            NAVY.replace(POST_ID, "not-numeric"),
            NAVY.replace(POST_ID, "١٢٣"),
            NAVY.replace(POST_ID, "../123"),
            NAVY.replace(POST_ID, "%31%32%33"),
            NAVY + "?v=1", NAVY + "#fragment", NAVY + "/extra",
            NAVY + "\n", " " + NAVY,
        )
        for url in urls:
            with self.subTest(url=url):
                self.team.sb.blogger.return_value = {"content": '<img src="' + url + '">'}
                with mock.patch.object(migration, "migrate_cover") as migrate:
                    self.assertIs(self.team.preserve_migrated_cover(POST_ID, TITLE, BODY), BODY)
                migrate.assert_not_called()

    def test_helper_delegates_original_new_body_src_and_title(self):
        with mock.patch.object(migration, "migrate_cover", return_value=("migrated", {})) as migrate:
            self.assertEqual(self.team.preserve_migrated_cover(POST_ID, TITLE, BODY), "migrated")
        migrate.assert_called_once_with(BODY, NAVY, TITLE)

    def test_all_body_text_unchanged_except_first_img_via_helper(self):
        team = self.team
        fixture = {"id": 42, "date": "2026-12-02T20:00:00+03:00", "st": "NS",
                   "lg": {"id": 307, "name": "Saudi League"}, "venue": "الملعب",
                   "h": {"id": 2932, "name": "Al-Hilal Saudi FC"},
                   "a": {"id": 2939, "name": "Al-Nassr"}, "gh": 2, "ga": 1}
        with mock.patch.object(team, "table_row", return_value=(None, 0)), \
                mock.patch.object(team, "tv", return_value="القناة الرياضية"):
            title, body = team.build(2932, [fixture], [fixture], {}, NOW, {})
        # Include another image and an unrelated link to guard against broad edits.
        body += '<p><a href="keep.html">الرابط</a><img src="later.jpg"></p>'
        result = team.preserve_migrated_cover(POST_ID, title, body)
        old_cover = migration.first_cover(body)
        new_cover = migration.first_cover(result)
        self.assertEqual(body[:old_cover["start"]], result[:new_cover["start"]])
        self.assertEqual(body[old_cover["end"]:], result[new_cover["end"]:])
        self.assertEqual(new_cover["alt"], old_cover["alt"])
        self.assertEqual(result, migration.migrate_cover(body, NAVY, title)[0])
        self.assertIn("مواعيد مباريات الهلال القادمة", result)
        self.assertIn("نتائج آخر مباريات الهلال", result)
        self.assert_fixture_requests([])

    def test_main_updates_existing_with_preserved_cover_and_same_title(self):
        self.run_main({"2932": {"id": POST_ID}})
        self.team.sb.update.assert_called_once()
        post_id, title, body = self.team.sb.update.call_args.args
        self.assertEqual((post_id, title), (POST_ID, TITLE))
        self.assertEqual(migration.first_cover(body)["src"], NAVY)
        self.team.sb.blogger.assert_called_once_with("/posts/" + POST_ID, fields="content")
        self.assert_fixture_requests([2932])
        self.team.save.assert_called_once()

    def test_get_failure_prevents_update(self):
        self.team.sb.blogger.side_effect = RuntimeError("GET failed")
        with mock.patch.object(migration, "migrate_cover") as migrate:
            self.run_main({"2932": {"id": POST_ID}})
        self.team.sb.update.assert_not_called()
        self.team.save.assert_not_called()
        migrate.assert_not_called()
        self.team.sp.check_billing.assert_called_once()
        self.assert_fixture_requests([2932])

    def test_migration_failure_also_prevents_update(self):
        with mock.patch.object(migration, "migrate_cover", side_effect=ValueError("unsafe")):
            self.run_main({"2932": {"id": POST_ID}})
        self.team.sb.update.assert_not_called()
        self.team.save.assert_not_called()
        self.assert_fixture_requests([2932])

    def test_new_post_creation_unchanged_without_cover_lookup(self):
        self.team.sb.blogger.return_value = {"id": "new-id", "url": "https://example.test/new"}
        with mock.patch.object(self.team, "preserve_migrated_cover") as preserve:
            self.run_main({})
        preserve.assert_not_called()
        self.team.sb.blogger.assert_called_once_with(
            "/posts/", "POST", {"title": "al-hilal fixtures results", "content": BODY,
                                "labels": ["مباريات الفرق", "الهلال"],
                                "published": "2026-08-01T12:00:00+03:00"})
        self.team.sb.update.assert_called_once_with("new-id", TITLE, BODY)
        self.assert_fixture_requests([2932])

    def test_unchanged_current_day_post_has_no_cover_lookup_or_update(self):
        self.run_main({"2932": {"id": POST_ID, "sig": SIG, "day": "2026-12-01"}})
        self.team.sb.blogger.assert_not_called()
        self.team.sb.update.assert_not_called()
        self.assert_fixture_requests([2932])

    def test_no_change_to_football_api_refresh_frequency(self):
        self.assertEqual(self.team.REFRESH_H, float(__import__("os").environ.get("TEAM_REFRESH_H", "6")))
        self.run_main({"2932": {"id": POST_ID, "fetched": (NOW - timedelta(hours=5)).isoformat()}})
        self.assert_fixture_requests([])
        self.team.sb.blogger.assert_not_called()
        self.team.sb.update.assert_not_called()
        self.run_main({"2932": {"id": POST_ID, "fetched": (NOW - timedelta(hours=6)).isoformat()}})
        self.assert_fixture_requests([2932])
        self.team.sb.blogger.assert_called_once_with("/posts/" + POST_ID, fields="content")

    def test_no_change_to_per_run_limit_or_two_requests_per_team(self):
        teams = dict(list(self.team.TEAMS.items())[:3])
        state = {str(tid): {"id": POST_ID} for tid in teams}
        self.run_main(state, TEAMS=teams, PER_RUN=2)
        self.assert_fixture_requests(list(teams)[:2])
        self.assertEqual(self.team.sb.blogger.call_count, 2)
        self.assertEqual(self.team.sb.update.call_count, 2)


if __name__ == "__main__":
    unittest.main()
