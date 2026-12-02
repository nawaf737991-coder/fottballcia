"""Offline regressions for the existing writers: no APIs, publishing or full suite."""
import ast
import contextlib
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import tempfile
from types import ModuleType
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gulf_page_blocks as gulf
import matches_page as matches
import tables_pages as tables

RUH = timezone(timedelta(hours=3))
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=RUH)
RECORD = {"channels": ["ثمانية 1"], "source": "https://thmanyah.com/matches/42?lang=ar&view=tv",
          "verified_at": NOW.isoformat()}
RIGHTS = {"platform": "تطبيق ثمانية", "all_matches": True, "season_from": 2025, "season_to": 2030,
          "territory": "السعودية والخليج ضمن دول الحقوق", "source": "https://ask.thmanyah.com/النطاق-الجغرافي-لحقوق-البث",
          "verified_at": (NOW - timedelta(days=20)).isoformat(), "valid_until": "2027-06-30"}
ROWS = [
    {"r": 1, "t": "Arsenal", "pts": 30, "p": 12, "w": 9, "d": 3, "ls": 0,
     "gd": 20, "f": "WWDWW", "g": "League Stage"},
    {"r": 2, "t": "Chelsea", "pts": 25, "p": 12, "w": 8, "d": 1, "ls": 3,
     "gd": 8, "f": "WWLWD", "g": "League Stage"},
]
SCORERS = [{"n": "E. Haaland", "t": "Manchester City", "g": 13, "a": 2, "pen": 3},
           {"n": "M. Salah", "t": "Liverpool", "g": 10, "a": 5, "pen": 1}]


def registry(record=None, fid="42"):
    return {"fixtures": {fid: copy.deepcopy(RECORD if record is None else record)}}


def raw_fixture(fid=42, status="NS", lid=307):
    return {"fixture": {"id": fid, "timestamp": int((NOW + timedelta(hours=8)).timestamp()),
                        "date": (NOW + timedelta(hours=8)).isoformat(),
                        "status": {"short": status, "elapsed": 63}, "venue": {"name": "الملعب"}},
            "league": {"id": lid, "name": "League", "round": "Regular Season - 12"},
            "teams": {"home": {"id": 2932, "name": "Al-Hilal Saudi FC"},
                      "away": {"id": 2939, "name": "Al-Nassr"}},
            "goals": {"home": 2, "away": 1}}


def slim_fixture(fid=42, tid=2932, status="NS", date=None):
    return {"id": fid, "date": date or (NOW + timedelta(hours=8)).isoformat(), "st": status,
            "lg": {"id": 307, "name": "Saudi League"}, "venue": "الملعب",
            "h": {"id": tid, "name": "Al-Qadisiyah FC" if tid == 2933 else "Al-Hilal Saudi FC"},
            "a": {"id": 2939, "name": "Al-Nassr"}, "gh": 2, "ga": 1}


def load_team_module():
    """Isolate real publishers and their dependencies, including at import time."""
    sports = ModuleType("sports_bot")
    sports.TZ = RUH
    sports.blogger = mock.Mock()
    sports.update = mock.Mock()
    sports.football = mock.Mock(return_value=[])
    seo = ModuleType("seo_poster")
    seo.LEAGUES = {307: "الدوري السعودي", 39: "الدوري الإنجليزي"}
    seo.check_billing = mock.Mock()
    seo.why = str
    dependencies = ModuleType("matches_page")
    dependencies.CACHE = "mock-cache.json"
    dependencies.NAMES = {"teams": {}}
    dependencies.SITE = "https://example.test"
    dependencies.load = mock.Mock(return_value={})
    dependencies.save = mock.Mock()
    spec = importlib.util.spec_from_file_location("team_pages_gulf_test", ROOT / "team_pages.py")
    team = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"sports_bot": sports, "seo_poster": seo,
                                      "matches_page": dependencies}):
        spec.loader.exec_module(team)
    return team


class VerifiedChannelTests(unittest.TestCase):
    def channels(self, record=None, fid=42, data=None, now=NOW):
        return gulf.channels_for_fixture(fid, registry=registry(record) if data is None else data, now=now)

    def test_exact_fixture_only_and_string_integer_ids(self):
        data = registry()
        for fid in (42, "42"):
            self.assertEqual(self.channels(fid=fid, data=data), ["ثمانية 1"])
        for fid in (43, 307, None, True, False, -42, 0, "042", "42 ", "٤٢", 42.0, [], {}):
            with self.subTest(fid=fid):
                self.assertEqual(self.channels(fid=fid, data=data), [])

    def test_generic_rights_and_unrelated_fixture_never_fall_back(self):
        data = {"fixtures": {"43": RECORD}, "competitions": {"307": RECORD}, "307": RECORD,
                "rights": {"Saudi Pro League": RECORD}, "channels": ["SSC"]}
        self.assertEqual(self.channels(data=data), [])
        self.assertEqual(gulf.fixture_channels_html(42, registry=data, now=NOW),
                         "<span class='fc-fixture-channels'>" + gulf.NO_CHANNEL + "</span>")

    def test_official_https_domains_and_real_subdomains(self):
        for source in ("https://thmanyah.com/match/42", "https://www.thmanyah.com/match/42",
                       "https://spl.sa/ar/match/42", "https://www.spl.sa/ar/match/42"):
            with self.subTest(source=source):
                self.assertEqual(self.channels(dict(RECORD, source=source)), ["ثمانية 1"])

    def test_external_spoofed_insecure_and_malformed_sources_rejected(self):
        for source in ("http://thmanyah.com/match/42", "//thmanyah.com/match/42", "https://example.org/42",
                       "https://evilthmanyah.com/42", "https://thmanyah.com.evil.test/42",
                       "https://spl.sa.evil.test/42", "https://thmanyah.com@evil.test/42",
                       "https://evil@thmanyah.com/42", "https://thmanyah.com:444/42",
                       "https://thmanyah.com:bad/42", "https://thmanyah.com\\@evil.test/42",
                       "https://[broken/42", " https://spl.sa/42", "https://spl.sa/42\n",
                       "javascript:alert(1)", "", None, {}, 42):
            with self.subTest(source=source):
                self.assertEqual(self.channels(dict(RECORD, source=source)), [])

    def test_timestamp_seven_day_boundary_and_timezone_offsets(self):
        for stamp in (NOW.isoformat(), (NOW - timedelta(days=7)).isoformat(),
                      NOW.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")):
            with self.subTest(stamp=stamp):
                self.assertEqual(self.channels(dict(RECORD, verified_at=stamp)), ["ثمانية 1"])

    def test_stale_future_naive_and_invalid_timestamp_rejected(self):
        for stamp in ((NOW - timedelta(days=7, microseconds=1)).isoformat(),
                      (NOW + timedelta(microseconds=1)).isoformat(), "2026-12-01T12:00:00",
                      "2026-12-01", "not-a-date", None, 7, [], ""):
            with self.subTest(stamp=stamp):
                self.assertEqual(self.channels(dict(RECORD, verified_at=stamp)), [])
        self.assertEqual(self.channels(now=NOW.replace(tzinfo=None)), [])

    def test_invalid_channel_lists_cannot_create_claim(self):
        for channels in (None, "SSC", [], [""], ["  "], [None], ["ثمانية", 42],
                         ["x" * 121], ["channel\nname"]):
            with self.subTest(channels=channels):
                self.assertEqual(self.channels(dict(RECORD, channels=channels)), [])

    def test_deduplicate_strip_and_return_independent_list(self):
        data = registry(dict(RECORD, channels=[" ثمانية 1 ", "ثمانية 1", "ثمانية 2"]))
        actual = self.channels(data=data)
        self.assertEqual(actual, ["ثمانية 1", "ثمانية 2"])
        actual.append("not real")
        self.assertEqual(self.channels(data=data), ["ثمانية 1", "ثمانية 2"])
        self.assertEqual(len(data["fixtures"]["42"]["channels"]), 3)

    def test_malformed_registry_never_raises(self):
        for data in ({}, [], "bad", {"fixtures": []}, {"fixtures": {"42": None}},
                     {"fixtures": {"42": []}}, {"fixtures": {"42": {}}}):
            with self.subTest(data=data):
                self.assertEqual(self.channels(data=data), [])

    def test_file_loader_missing_malformed_and_real_fixture_contract(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "channels.json"
            with mock.patch.object(gulf, "CHANNELS_PATH", path):
                self.assertEqual(gulf.channels_for_fixture(42, now=NOW), [])
                for invalid in ("broken", "[]", "null"):
                    path.write_text(invalid, encoding="utf-8")
                    self.assertEqual(gulf.channels_for_fixture(42, now=NOW), [])
                path.write_text(json.dumps(registry()), encoding="utf-8")
                self.assertEqual(gulf.channels_for_fixture(42, now=NOW), ["ثمانية 1"])

    def test_render_escapes_channel_and_source_and_omits_fallback_when_verified(self):
        data = registry(dict(RECORD, channels=["ثمانية <script> & \"2\""]))
        body = gulf.fixture_channels_html(42, registry=data, now=NOW)
        self.assertIn("&lt;script&gt; &amp; &quot;2&quot;", body)
        self.assertIn("https://thmanyah.com/matches/42?lang=ar&amp;view=tv", body)
        self.assertIn("المصدر الرسمي", body)
        self.assertNotIn("<script>", body)
        self.assertNotIn(gulf.NO_CHANNEL, body)


class GuideRegistryTests(unittest.TestCase):
    def state(self, **changes):
        record = {"status": "published", "url": "https://www.fottballcia.com/p/thmanyah-guide.html"}
        record.update(changes)
        return {"pages": {gulf.GUIDE_KEY: record}}

    def test_published_exact_key_is_required_no_guessing(self):
        for data in ({}, None, {"pages": {}}, {"items": {"other-guide": {"status": "published"}}},
                     {"pages": {"wrong-key": self.state()["pages"][gulf.GUIDE_KEY]}}):
            with self.subTest(data=data), mock.patch.object(gulf, "_load_object", return_value={}):
                self.assertEqual(gulf.guide_block(data), "")
        for status in ("draft", "scheduled", "planned", "", True, None):
            self.assertEqual(gulf.guide_block(self.state(status=status)), "")

    def test_real_published_https_internal_page_only(self):
        data = self.state()
        self.assertIn("https://www.fottballcia.com/p/thmanyah-guide.html", gulf.guide_block(data))
        self.assertIn("https://www.fottballcia.com/p/thmanyah-guide.html",
                      gulf.guide_block(self.state(url="http://www.fottballcia.com/p/thmanyah-guide.html")))
        for url in ("https://thmanyah.com/", "https://evil.test/p/thmanyah-guide.html",
                    "https://www.fottballcia.com.evil.test/p/guide.html", "javascript:alert(1)",
                    "https://www.fottballcia.com/p/guide.html?draft=1",
                    "https://www.fottballcia.com/p/guide.html#preview",
                    "https://www.fottballcia.com/", None):
            with self.subTest(url=url):
                self.assertEqual(gulf.guide_block(self.state(url=url)), "")

    def test_engine_entries_require_explicit_successful_publication_not_just_url(self):
        record = self.state()["pages"][gulf.GUIDE_KEY]
        for collection in ("entries", "pages", "items"):
            self.assertTrue(gulf.published_guide_url({collection: {gulf.GUIDE_KEY: dict(record, kind="page")}}))
        self.assertFalse(gulf.published_guide_url({"entries": {gulf.GUIDE_KEY: {"url": record["url"], "id": "42"}}}))
        self.assertFalse(gulf.published_guide_url({"entries": {gulf.GUIDE_KEY: dict(record, kind="post")}}))

    def test_internal_http_upgrade_does_not_rewrite_external_or_relative_urls(self):
        for host in gulf.INTERNAL_DOMAINS:
            self.assertEqual(gulf.internal_https("http://" + host + "/p/match.html?id=42"),
                             "https://" + host + "/p/match.html?id=42")
        for url in ("http://other.test/path", "/p/match.html", "https://www.fottballcia.com/x", None):
            self.assertEqual(gulf.internal_https(url), url)


class RoshnRightsReferenceTests(unittest.TestCase):
    def block(self, record=None, lid=307, season=2026, now=NOW):
        return gulf.roshn_rights_block(lid, season, registry={"competitions": {"307": RIGHTS if record is None else record}}, now=now)

    def test_long_term_rights_have_valid_until_not_fixture_ttl(self):
        body = self.block()
        self.assertIn("تطبيق ثمانية — داخل دول الحقوق", body)
        self.assertIn("2026-2027", body)
        self.assertIn("ليس تحديدًا لقناة فضائية لأي مباراة", body)
        self.assertIn("ولا يشمل مباريات بطولات الاتحاد الآسيوي", body)
        self.assertIn("https://ask.thmanyah.com/النطاق-الجغرافي-لحقوق-البث", body)
        self.assertNotIn("ثمانية.1", body)
        self.assertNotIn("مجانا", body)
        self.assertNotIn("ريال", body)
        # These same 20-day-old records would not qualify as fixture channels.
        self.assertEqual(gulf.channels_for_fixture(42, registry={"competitions": {"307": RIGHTS}}, now=NOW), [])
        self.assertIn(gulf.NO_CHANNEL, gulf.fixture_channels_html(42, registry={"competitions": {"307": RIGHTS}}, now=NOW))

    def test_never_infer_roshn_rights_for_afc_missing_or_out_of_range_season(self):
        for lid, season in ((17, 2026), (39, 2026), (307, None), (307, "2026"), (307, True), (307, 2024), (307, 2031)):
            with self.subTest(lid=lid, season=season):
                self.assertEqual(self.block(lid=lid, season=season), "")

    def test_invalid_expired_future_or_unverified_rights_rejected(self):
        cases = [{"all_matches": False}, {"all_matches": "true"}, {"valid_until": "2026-11-30"},
                 {"valid_until": "bad"}, {"valid_until": None}, {"verified_at": (NOW + timedelta(seconds=1)).isoformat()},
                 {"verified_at": "2026-11-01T00:00:00"}, {"verified_at": "bad"}, {"source": "https://evil.test"},
                 {"season_from": "2025"}, {"season_to": None}, {"territory": ""}, {"platform": None}]
        for changes in cases:
            with self.subTest(changes=changes):
                self.assertEqual(self.block(dict(RIGHTS, **changes)), "")
        self.assertEqual(self.block(now=NOW.replace(tzinfo=None)), "")
        self.assertTrue(self.block(dict(RIGHTS, source="https://www.spl.com.sa/ar/news/rights")))

    def test_today_reference_rendered_once_only_with_actual_fixture_season(self):
        data = {"competitions": {"307": RIGHTS}, "fixtures": {}}
        fixtures = [raw_fixture(42), raw_fixture(43)]
        for fixture in fixtures:
            fixture["league"]["season"] = 2026
        with mock.patch.object(gulf, "load_channels", return_value=data), mock.patch.object(gulf, "guide_block", return_value=""):
            body = matches.build(fixtures, [], NOW, {})
            self.assertEqual(body.count("class='fc-roshn-rights'"), 1)
            self.assertEqual(body.count(gulf.NO_CHANNEL), 2)
            self.assertNotIn("ثمانية.1", body)
            for fixture in fixtures:
                fixture["league"]["id"] = 17
            self.assertNotIn("class='fc-roshn-rights'", matches.build(fixtures, [], NOW, {}))
            for fixture in fixtures:
                fixture["league"] = {"id": 307}
            self.assertNotIn("class='fc-roshn-rights'", matches.build(fixtures, [], NOW, {}))


class ExistingPageTests(unittest.TestCase):
    def test_today_title_intro_channels_and_direct_match_links(self):
        with mock.patch.object(gulf, "load_channels", return_value=registry()) as loader, \
                mock.patch.object(gulf, "guide_block", return_value=""), \
                mock.patch.object(matches.sb, "football", side_effect=AssertionError("unexpected API")), \
                mock.patch.object(matches.sb, "blogger", side_effect=AssertionError("unexpected publisher")):
            body = matches.build([raw_fixture()], [raw_fixture(43)], NOW, {})
        loader.assert_called_once_with()
        self.assertEqual(matches.TITLE, "مباريات اليوم والقنوات الناقلة")
        self.assertIn("مباريات اليوم والقنوات الناقلة", body)
        self.assertEqual(body.count("ثمانية 1"), 1)
        self.assertEqual(body.count(gulf.NO_CHANNEL), 1)
        self.assertIn("https://thmanyah.com/matches/42?lang=ar&amp;view=tv", body)
        for fid in (42, 43):
            self.assertEqual(body.count("https://www.fottballcia.com/p/match.html?id=" + str(fid)), 4)
        self.assertNotIn("<meta", body.lower())
        self.assertNotIn("<style", body.lower())
        self.assertNotIn("<script", body.lower())
        self.assertNotRegex(body, r"href=['\"]http://(?:www\.)?fottballcia\.com")

    def test_unverified_channels_do_not_change_score_venue_or_status_rendering(self):
        with mock.patch.object(gulf, "load_channels", return_value={}):
            for status, score, label in (("FT", "2 - 1", "انتهت"), ("PEN", "2 - 1", "انتهت (ركلات ترجيح)"),
                                         ("HT", "2 - 1", "استراحة"), ("2H", "2 - 1", "مباشر 63'"),
                                         ("NS", "20:00", "لم تبدأ"), ("PST", "20:00", "مؤجلة")):
                with self.subTest(status=status):
                    f = raw_fixture(status=status)
                    self.assertEqual(matches.cell_status(f), (score, label))
                    block = matches.league_block(307, [f], {}, now=NOW)
                    self.assertIn(">" + score + "</a>", block)
                    self.assertIn(label, block)
                    self.assertIn("الملعب: الملعب", block)
                    self.assertEqual(block.count(gulf.NO_CHANNEL), 1)

    def test_all_current_leagues_and_empty_schedule_remain(self):
        original = {1, 2, 3, 5, 6, 7, 10, 12, 17, 18, 29, 30, 32, 39, 45, 48,
                    61, 66, 78, 81, 88, 94, 135, 137, 140, 143, 200, 203, 233,
                    301, 305, 307, 308, 504, 848, 860}
        self.assertEqual(set(matches.ORDER), original | {19, 20, 36, 533, 1043, 1163})
        self.assertEqual(len(matches.LEAGUES), len(matches.ORDER))
        with mock.patch.object(gulf, "load_channels", return_value={}), \
                mock.patch.object(gulf, "guide_block", return_value=""):
            body = matches.build([], [], NOW, {})
        self.assertIn("لا توجد مباريات في البطولات الكبرى والعربية المتابعة في هذا اليوم.", body)
        self.assertIn("مباريات الغد", body)
        self.assertNotIn(gulf.NO_CHANNEL, body)

    def test_stable_standings_scorers_and_data_season_anchor(self):
        for lid, expected in ((307, "d1ea908910c6cfe054b121633f4149075e438e15788fcabfc15025aefd2e9028"),
                              (39, "d1ea908910c6cfe054b121633f4149075e438e15788fcabfc15025aefd2e9028"),
                              (2, "7ecbfa1af1911d126fa3b53b0805c668327882d74ab265eaa68f086328378745")):
            with self.subTest(lid=lid):
                self.assertEqual(hashlib.sha256(tables.standings_table(ROWS, {}, lid).encode()).hexdigest(), expected)
                league = {"id": lid, "season": 2024, "table": ROWS, "scorers": SCORERS}
                body = tables.build(league, {}, NOW, [307, 39, 2])
                self.assertEqual(body.count('id="top-scorers"'), 1)
                self.assertEqual(body.count("<table "), 2)
                self.assertIn("2024-2025", body)
                self.assertNotIn("2026-2027", body)
                self.assertIn(tables.standings_table(ROWS, {}, lid), body)
                self.assertIn(tables.scorers_table(SCORERS, {}), body)
                self.assertNotIn("<meta", body.lower())
        self.assertEqual(hashlib.sha256(tables.scorers_table(SCORERS, {}).encode()).hexdigest(),
                         "2864bb85fb177ae69ab2aa0c296a6e905b4fc04cf44bd2711caa1aaef9fe5991")

    def test_titles_fit_whole_words_and_keep_actual_data_season(self):
        self.assertEqual(tables.title_of(307, 2024), "ترتيب دوري روشن السعودي 2024-2025 والهدافين")
        for lid in tables.PAGES:
            actual = tables.title_of(lid, 2024)
            self.assertLessEqual(len(actual), 60)
            self.assertIn("2024-2025", actual)
            if lid != 307:
                old = f"ترتيب {tables.PAGES[lid][1]} 2024-2025 وقائمة الهدافين"
                self.assertTrue(old == actual or old.startswith(actual + " "))
            self.assertLessEqual(len(tables.description_of(lid, 2024)), 155)
        self.assertLessEqual(len(matches.DESCRIPTION), 155)
        self.assertEqual(gulf.truncate_words("كلمة ثانية ثالثة", 10), "كلمة ثانية")

    def test_sensitive_existing_functions_ast_unchanged(self):
        expected = {
            "matches_page.py": {
                # Dec 2 Egypt/Africa expansion adds the shared senior-only guard.
                "fetch": "3f437fda888d1da1fc0f1e136a6c9da30d88595fa953232d5e90214f44b56641",
                "cell_status": "24193a6c3ac690a0071dcb0d48b956ea9478e15ab4eb2f4e565983f5ed61600b",
                "find_page": "a50977c5a53b6c291ff9742a7af891c4fae7abc30597637e27f968f35482e102"},
            "tables_pages.py": {
                "api": "64140317af1246dc5dd51f6bf9d8d8dabd53d2e51f070ddea0c0926054a18290",
                "find_page": "5c15e792ec1e102df71e60a4ce7c936c3b09e1156812ca0f403775ef61f2d775"},
            "team_pages.py": {
                "fetch": "bd6993cd4691f07251993e6d9b364d7f48ae50bfd80fd4ff5ffe82fd50050cac",
                "tv": "9ec025aa5269672910669af781fea524c1e9dbef7dd2e354f530f2984b78e276",
                "preserve_migrated_cover": "679027c69c1eca40f6aa67578b6c2157b2234bdf137f9937f7e2b317ccc758ae"},
        }
        for filename, functions in expected.items():
            tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
            nodes = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
            for name, digest in functions.items():
                with self.subTest(filename=filename, name=name):
                    if filename == "team_pages.py" and name == "fetch":
                        # The sole allowed metadata addition carries the actual
                        # provider season. Every prior call/field stays identical.
                        season = ast.dump(ast.parse('f["league"].get("season")', mode="eval").body)
                        for item in ast.walk(nodes[name]):
                            if isinstance(item, ast.Dict):
                                pairs = [(k, v) for k, v in zip(item.keys, item.values)
                                         if not (isinstance(k, ast.Constant) and k.value == "season" and ast.dump(v) == season)]
                                item.keys = [k for k, v in pairs]
                                item.values = [v for k, v in pairs]
                    self.assertEqual(hashlib.sha256(ast.dump(nodes[name], include_attributes=False).encode()).hexdigest(), digest)

    def test_existing_matches_page_id_reused_no_unsupported_api_property(self):
        state = {"matches_page_id": "existing-id"}
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(matches, "DRY", False))
            stack.enter_context(mock.patch.object(matches, "load", side_effect=lambda path, default: state if path == matches.STATE else {}))
            stack.enter_context(mock.patch.object(matches, "save"))
            stack.enter_context(mock.patch.object(matches, "fetch", return_value=[]))
            stack.enter_context(mock.patch.object(matches, "translate_missing"))
            stack.enter_context(mock.patch.object(gulf, "load_channels", return_value={}))
            stack.enter_context(mock.patch.object(gulf, "guide_block", return_value=""))
            publisher = stack.enter_context(mock.patch.object(matches.sb, "blogger", return_value={}))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            matches.main()
        publisher.assert_called_once()
        path, method, payload = publisher.call_args.args
        self.assertEqual((path, method), ("/pages/existing-id", "PATCH"))
        self.assertEqual(set(payload), {"title", "content"})
        self.assertEqual(payload["title"], matches.TITLE)
        self.assertEqual(state["matches_page_id"], "existing-id")


class SaudiTeamReuseTests(unittest.TestCase):
    def setUp(self):
        self.team = load_team_module()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.object(self.team, "table_row", return_value=(None, 0)))
        self.stack.enter_context(mock.patch.object(gulf, "guide_block", return_value=""))
        self.stack.enter_context(mock.patch.object(gulf, "published_guide_url", return_value=""))
        self.stack.enter_context(mock.patch.object(gulf, "load_channels", return_value=registry()))

    def test_four_titles_only_non_target_titles_unchanged(self):
        team = self.team
        for tid, (slug, name, lid, _) in team.TEAMS.items():
            title, body = team.build(tid, [], [], {}, NOW, {})
            if tid in team.SAUDI_FOUR:
                self.assertEqual(title, f"موعد مباراة {name} القادمة والقناة الناقلة")
                self.assertLessEqual(len(title), 60)
                self.assertNotIn("موسم 2026", body)
            else:
                self.assertEqual(title, f"مباريات {name} القادمة 2026-27 والقنوات الناقلة ونتائج آخر المباريات")
            self.assertNotIn("<meta", body.lower())
            self.assertNotIn("<style", body.lower())

    def test_fixture_channels_replace_static_tv_only_for_four(self):
        for tid in self.team.SAUDI_FOUR:
            with mock.patch.object(self.team, "tv", side_effect=AssertionError("static rights used")):
                title, body = self.team.build(tid, [slim_fixture(tid=tid), slim_fixture(43, tid)], [], {}, NOW, {})
            self.assertIn("ثمانية 1", body)
            self.assertIn(gulf.NO_CHANNEL, body)
            self.assertNotIn("SSC", body)
            self.assertNotIn("حسب حقوق البث", body)
            self.assertIn("https://thmanyah.com/matches/42?lang=ar&amp;view=tv", body)
        with mock.patch.object(self.team, "tv", return_value="القناة القديمة") as tv:
            _, body = self.team.build(2933, [slim_fixture(tid=2933)], [], {}, NOW, {})
        self.assertIn("القناة القديمة", body)
        self.assertEqual(tv.call_count, 2)
        self.team.sb.football.assert_not_called()
        self.team.sb.blogger.assert_not_called()
        self.team.sb.update.assert_not_called()

    def test_first_real_upcoming_uses_saudi_time_and_keeps_both_six_match_tables(self):
        nxt = [slim_fixture(40 + n, date=(NOW + timedelta(days=n + 1)).isoformat()) for n in range(6)]
        nxt[0]["st"] = "FT"
        nxt[1]["date"] = "2026-12-02T19:00:00+00:00"
        last = [slim_fixture(10 + n, status="FT") for n in range(6)]
        _, body = self.team.build(2932, nxt, last, {}, NOW, {})
        self.assertEqual(body.count("<table "), 2)
        for table in re.findall(r"<tbody>(.*?)</tbody>", body, re.S):
            self.assertEqual(table.count("<tr>"), 6)
        self.assertIn("<h2>موعد مباراة الهلال القادمة</h2>", body)
        compact = body.split("<h2>موعد مباراة الهلال القادمة</h2>")[1].split("</p>")[0]
        self.assertIn("22:00", compact)
        self.assertIn("2026", compact)
        self.assertIn("بتوقيت السعودية", compact)
        self.assertIn("متى مباراة الهلال القادمة؟", body)
        self.assertIn("2 - 1", body)

    def test_team_provider_keeps_two_requests_and_supplies_actual_not_calendar_season(self):
        raw = raw_fixture()
        raw["league"]["season"] = 2024
        self.team.sb.football.side_effect = [[raw], [raw]]
        nxt, last = self.team.fetch(2932)
        self.assertEqual(nxt[0]["lg"]["season"], 2024)
        self.assertEqual(last[0]["lg"]["season"], 2024)
        self.assertEqual(self.team.sb.football.call_args_list, [
            mock.call("fixtures", team=2932, next=6, timezone="Asia/Riyadh"),
            mock.call("fixtures", team=2932, last=6, timezone="Asia/Riyadh")])

    def test_team_reference_requires_true_roshn_fixture_and_actual_season(self):
        fixture = slim_fixture()
        fixture["lg"]["season"] = 2026
        with mock.patch.object(gulf, "load_channels", return_value={"competitions": {"307": RIGHTS}}):
            _, body = self.team.build(2932, [fixture], [], {}, NOW, {})
            self.assertEqual(body.count("class='fc-roshn-rights'"), 1)
            self.assertIn(gulf.NO_CHANNEL, body)
            fixture["lg"]["id"] = 17
            _, body = self.team.build(2932, [fixture], [], {}, NOW, {})
            self.assertNotIn("class='fc-roshn-rights'", body)

    def test_no_next_match_claim_for_finished_cancelled_unknown_or_past(self):
        for values in ([slim_fixture(status="FT")], [slim_fixture(status="PST")],
                       [slim_fixture(status="TBD")], [slim_fixture(date=(NOW - timedelta(days=1)).isoformat())], []):
            with self.subTest(values=values):
                _, body = self.team.build(2932, values, [], {}, NOW, {})
                self.assertNotIn("<h2>موعد مباراة الهلال القادمة</h2>", body)
                self.assertNotIn("متى مباراة الهلال القادمة؟", body)
        self.assertIsNone(self.team.first_upcoming([dict(slim_fixture(), date="not-a-date")], NOW))
        self.assertIsNone(self.team.first_upcoming([dict(slim_fixture(), date="2026-12-02T20:00:00")], NOW))

    def test_internal_http_preview_and_team_links_upgrade_without_changing_ids(self):
        state = {"2939": {"url": "http://www.fottballcia.com/2026/08/al-nassr.html"}}
        self.team.load.return_value = state
        _, body = self.team.build(2932, [slim_fixture()], [], {}, NOW,
                                  {42: "http://www.fottballcia.com/2026/12/match-42.html"})
        self.assertIn("https://www.fottballcia.com/2026/12/match-42.html", body)
        self.assertIn("https://www.fottballcia.com/2026/08/al-nassr.html", body)
        self.assertNotRegex(body, r"href=['\"]http://(?:www\.)?fottballcia\.com")
        self.assertEqual(state["2939"]["url"], "http://www.fottballcia.com/2026/08/al-nassr.html")

    def test_non_target_render_unchanged_except_intended_https_upgrade(self):
        fixture = slim_fixture(tid=2933, date="2026-12-02T20:00:00+03:00")
        with mock.patch.object(self.team, "tv", return_value="القناة الرياضية"):
            title, body = self.team.build(2933, [fixture], [fixture], {}, NOW,
                                          {42: "http://www.fottballcia.com/a.html"})
        # Golden from the pre-change writer with exactly the same mock fixture.
        body = body.replace("https://www.fottballcia.com/a.html", "http://www.fottballcia.com/a.html")
        self.assertEqual(hashlib.sha256((title + "\n" + body).encode()).hexdigest(),
                         "2b99e0f7239d5575e617b63a9c848eb7956813e6905ee2ae1e336015481daae6")

    def test_new_title_forces_once_and_channel_expiry_invalidates_at_normal_due_run(self):
        team = self.team
        nxt = [slim_fixture()]
        old = hashlib.md5(json.dumps(["v2", nxt, [], None], sort_keys=True).encode()).hexdigest()
        title = team.next_match_title(2932)
        current = team.update_signature(2932, title, nxt, [], {}, NOW)
        self.assertNotEqual(current, old)
        self.assertEqual(team.update_signature(2932, title, nxt, [], {}, NOW), current)
        self.assertNotEqual(team.update_signature(2932, title, nxt, [], {}, NOW + timedelta(days=8)), current)
        other_title = "مباريات القادسية القادمة 2026-27 والقنوات الناقلة ونتائج آخر المباريات"
        self.assertEqual(team.update_signature(2933, other_title, nxt, [], {}, NOW), old)

    def test_existing_saudi_post_reused_even_with_old_unchanged_signature(self):
        team = self.team
        original = {"id": "existing-team-id", "url": "https://example.test/2026/08/al-hilal.html",
                    "published": "2026-08-01T12:00:00+03:00", "status": "LIVE",
                    "sig": hashlib.md5(json.dumps(["v2", [], [], None], sort_keys=True).encode()).hexdigest(),
                    "day": NOW.strftime("%Y-%m-%d")}
        state = {"2932": dict(original)}
        clock = mock.Mock(wraps=datetime)
        clock.now.return_value = NOW
        with contextlib.ExitStack() as stack:
            for key, value in {"DRY": False, "TEAMS": {2932: team.TEAMS[2932]}, "datetime": clock,
                               "load": mock.Mock(side_effect=lambda path, default: state if path == team.STATE else {}),
                               "fetch": mock.Mock(return_value=([], [])), "previews_map": mock.Mock(return_value={}),
                               "preserve_migrated_cover": mock.Mock(side_effect=lambda pid, title, body: body)}.items():
                stack.enter_context(mock.patch.object(team, key, value))
            stack.enter_context(mock.patch.object(team.time, "sleep"))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            team.main()
        team.sb.update.assert_called_once()
        self.assertEqual(team.sb.update.call_args.args[:2], ("existing-team-id", "موعد مباراة الهلال القادمة والقناة الناقلة"))
        team.sb.blogger.assert_not_called()
        for key in ("id", "url", "published", "status"):
            self.assertEqual(state["2932"][key], original[key])
        self.assertNotEqual(state["2932"]["sig"], original["sig"])


if __name__ == "__main__":
    unittest.main()
