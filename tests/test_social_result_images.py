"""Offline verified-final SOCIAL still-image contracts.

All identities, fixtures, scores, dates and logos are synthetic. Generated files
live only in TemporaryDirectory; these tests do not publish X, call Blogger,
fetch fixtures/logos, or change the existing video/result/article assets.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import social_match_images as images
import social_match_sync as matches


NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
IMAGE_BASE = "https://images.example.test/img/"
HOME_COLOR = (235, 30, 40)
AWAY_COLOR = (25, 70, 235)
FINALS = ("FT", "AET", "PEN")
NONFINALS = ("NS", "TBD", "1H", "HT", "2H", "ET", "BT", "P", "LIVE",
             "INT", "SUSP", "PST", "CANC", "ABD", "AWD", "WO")


def logo_url(team_id):
    return f"https://media.api-sports.io/football/teams/{team_id}.png"


def fixture(*, fid=100, status="FT", gh=3, ga=1, hours=-3):
    return {
        "fixture": {"id": fid, "date": (NOW + timedelta(hours=hours)).isoformat(),
                    "status": {"short": status, "elapsed": 90}},
        "teams": {
            "home": {"id": 2932, "name": "Al-Hilal Saudi FC", "logo": logo_url(2932)},
            "away": {"id": 26738, "name": "Al Diriyah", "logo": logo_url(26738)},
        },
        "league": {"id": 307, "name": "Pro League", "country": "Saudi-Arabia",
                   "round": "Regular Season - 1"},
        "goals": {"home": gh, "away": ga},
        "score": {"penalty": {"home": None, "away": None}},
    }


def post(*, fid=100, status="FT", hours=-3, evidence=True, gh=3, ga=1):
    kickoff = (NOW + timedelta(hours=hours)).isoformat()
    entry = {
        "fid": fid, "src": "social", "home_id": 2932, "away_id": 26738,
        "home_ar": "الهلال", "away_ar": "الدرعية", "kickoff": kickoff,
        "fixture_status": status, "social_status": status,
        "social_verified_at": NOW.isoformat(), "img": "", "official": False,
        "post_id": None, "tweet_id": None, "tweet": "نص تغريدة محفوظ",
        "url": "https://www.fottballcia.com/2026/12/existing-report.html",
        "video": "https://video.example.test/prematch.mp4",
        "result_video": "https://video.example.test/result.mp4",
        "result_done": True, "result_caption": "وصف نتيجة محفوظ",
        "result": {"gh": 9, "ga": 8, "goals": ["هدف سابق محفوظ"]},
        "tk": {"home": "الهلال", "away": "الدرعية", "league": "الدوري السعودي",
               "when": "موعد اختباري", "home_logo": logo_url(2932),
               "away_logo": logo_url(26738), "channels": []},
    }
    if evidence:
        entry["social_final_score"] = {
            "fid": fid, "home_id": 2932, "away_id": 26738, "kickoff": kickoff,
            "status": status, "verified_at": NOW.isoformat(), "gh": gh, "ga": ga,
        }
    return entry


class OfflineTestCase(unittest.TestCase):
    def setUp(self):
        self.network_guards = []
        for target in ("urllib.request.urlopen", "requests.sessions.Session.request",
                       "socket.create_connection", "socket.socket.connect"):
            guard = patch(target, side_effect=AssertionError("No network allowed"))
            self.network_guards.append(guard.start())
            self.addCleanup(guard.stop)

    def tearDown(self):
        for guard in self.network_guards:
            guard.assert_not_called()


class VerifiedFinalScoreTests(OfflineTestCase):
    def verify(self, entry, now=NOW):
        return images.verified_final_score(entry, now)

    def test_exact_verified_ft_aet_pen_and_zero_goals_are_accepted_without_mutation(self):
        for status in FINALS:
            with self.subTest(status=status):
                entry = post(status=status, gh=0, ga=0)
                if status == "PEN":
                    entry["social_final_score"].update(pen_home=5, pen_away=4)
                before = deepcopy(entry)
                self.assertEqual(self.verify(entry), entry["social_final_score"])
                self.assertEqual(entry, before)

    def test_legacy_result_status_tweet_or_video_is_not_final_evidence(self):
        entry = post(evidence=False)
        entry["tweet"] = "النتيجة النهائية: الهلال 9-8 الدرعية"
        before = deepcopy(entry)
        self.assertIsNone(self.verify(entry))
        self.assertEqual(entry, before)
        for invalid in (None, False, True, {}, [], "3-1"):
            with self.subTest(evidence=invalid):
                entry["social_final_score"] = invalid
                self.assertIsNone(self.verify(entry))

    def test_only_exact_social_source_is_accepted(self):
        for source in ("page", "news", "legacy", "SOCIAL", "", None):
            with self.subTest(source=source):
                entry = post()
                entry["src"] = source
                self.assertIsNone(self.verify(entry))
        entry = post()
        entry.pop("src")
        self.assertIsNone(self.verify(entry))

    def test_each_live_or_nonfinal_status_is_rejected_even_with_valid_goals(self):
        for status in NONFINALS + ("ft", "", None):
            with self.subTest(status=status):
                entry = post(status=status)
                self.assertIsNone(self.verify(entry))

    def test_fresh_status_must_not_conflict_with_final_evidence(self):
        for key in ("fixture_status", "social_status"):
            for status in ("2H", "P", "AET"):
                with self.subTest(key=key, status=status):
                    entry = post(status="FT")
                    entry[key] = status
                    self.assertIsNone(self.verify(entry))

    def test_boolean_null_negative_float_string_or_missing_goals_are_rejected(self):
        for key in ("gh", "ga"):
            for value in (True, False, None, -1, 1.0, "3", [], {}):
                with self.subTest(key=key, value=value):
                    entry = post()
                    entry["social_final_score"][key] = value
                    self.assertIsNone(self.verify(entry))
            entry = post()
            entry["social_final_score"].pop(key)
            self.assertIsNone(self.verify(entry))

    def test_pen_requires_both_strict_nonnegative_penalty_goals(self):
        entry = post(status="PEN", gh=1, ga=1)
        self.assertIsNone(self.verify(entry))
        entry["social_final_score"].update(pen_home=0, pen_away=0)
        self.assertEqual(self.verify(entry), entry["social_final_score"])
        for key in ("pen_home", "pen_away"):
            for value in (True, False, None, -1, 4.0, "4"):
                with self.subTest(key=key, value=value):
                    candidate = post(status="PEN", gh=1, ga=1)
                    candidate["social_final_score"].update(pen_home=5, pen_away=4)
                    candidate["social_final_score"][key] = value
                    self.assertIsNone(self.verify(candidate))

    def test_wrong_fixture_or_ordered_team_identity_is_rejected(self):
        for key in ("fid", "home_id", "away_id"):
            for target in ("entry", "evidence"):
                with self.subTest(key=key, target=target):
                    entry = post()
                    container = entry if target == "entry" else entry["social_final_score"]
                    container[key] += 1
                    self.assertIsNone(self.verify(entry))
        entry = post()
        score = entry["social_final_score"]
        score["home_id"], score["away_id"] = score["away_id"], score["home_id"]
        self.assertIsNone(self.verify(entry))

    def test_identity_must_be_strict_positive_int_even_if_both_sides_match(self):
        for key in ("fid", "home_id", "away_id"):
            for value in (True, False, None, 0, -1, 100.0, "100"):
                with self.subTest(key=key, value=value):
                    entry = post()
                    entry[key] = entry["social_final_score"][key] = value
                    self.assertIsNone(self.verify(entry))
        entry = post()
        entry["away_id"] = entry["home_id"]
        entry["social_final_score"]["away_id"] = entry["home_id"]
        self.assertIsNone(self.verify(entry))

    def test_kickoff_matches_exact_moment_not_raw_timezone_text(self):
        entry = post()
        kickoff = datetime.fromisoformat(entry["kickoff"])
        entry["social_final_score"]["kickoff"] = kickoff.astimezone(
            timezone(timedelta(hours=3))).isoformat()
        self.assertEqual(self.verify(entry), entry["social_final_score"])
        entry["social_final_score"]["kickoff"] = (kickoff + timedelta(seconds=1)).isoformat()
        self.assertIsNone(self.verify(entry))

    def test_future_kickoff_never_renders_a_score(self):
        entry = post(hours=1)
        entry["social_final_score"]["verified_at"] = (NOW + timedelta(hours=1)).isoformat()
        self.assertIsNone(self.verify(entry))
        entry = post(hours=1)
        self.assertIsNone(self.verify(entry))

    def test_aware_verification_is_at_or_after_kickoff_and_no_more_than_60_seconds_ahead(self):
        entry = post()
        kickoff = datetime.fromisoformat(entry["kickoff"])
        for value in (kickoff, NOW, NOW + timedelta(seconds=60)):
            with self.subTest(verified_at=value):
                entry["social_final_score"]["verified_at"] = value.isoformat()
                self.assertEqual(self.verify(entry), entry["social_final_score"])
        for value in (kickoff - timedelta(seconds=1), NOW + timedelta(seconds=61)):
            entry["social_final_score"]["verified_at"] = value.isoformat()
            self.assertIsNone(self.verify(entry))

    def test_stale_verification_is_rejected_and_48_hour_boundary_is_inclusive(self):
        entry = post(hours=-48)
        entry["social_final_score"]["verified_at"] = (NOW - timedelta(hours=48)).isoformat()
        self.assertEqual(self.verify(entry), entry["social_final_score"])
        entry = post(hours=-50)
        entry["social_final_score"]["verified_at"] = (
            NOW - timedelta(hours=48, seconds=1)).isoformat()
        self.assertIsNone(self.verify(entry))

    def test_naive_missing_malformed_dates_are_rejected(self):
        for target, key in (("entry", "kickoff"), ("evidence", "kickoff"),
                            ("evidence", "verified_at")):
            for value in (None, "", "not-a-date", 123, NOW.replace(tzinfo=None).isoformat()):
                with self.subTest(target=target, key=key, value=value):
                    entry = post()
                    container = entry if target == "entry" else entry["social_final_score"]
                    container[key] = value
                    self.assertIsNone(self.verify(entry))
            entry = post()
            container = entry if target == "entry" else entry["social_final_score"]
            container.pop(key)
            self.assertIsNone(self.verify(entry))


class SocialFinalEvidenceSyncTests(OfflineTestCase):
    def sync(self, state, fixtures):
        # This seam is deliberately disabled: image evidence must not regenerate videos.
        maker = Mock(side_effect=AssertionError("Existing video assets must not be recreated"))
        result = matches.sync_social_matches(state, fixtures, now=NOW, make_tiktok=maker)
        maker.assert_not_called()
        return result

    def assert_media_preserved(self, entry, before):
        for key in ("result", "result_video", "result_done", "result_caption", "video", "img", "url"):
            self.assertEqual(entry[key], before[key], key)

    def test_new_and_existing_social_entries_receive_fresh_identity_bound_evidence(self):
        for status in FINALS:
            with self.subTest(status=status):
                f = fixture(status=status, gh=0, ga=0)
                if status == "PEN":
                    f["score"]["penalty"] = {"home": 5, "away": 4}
                fixture_before = deepcopy(f)
                for existing in (False, True):
                    entry = post(status=status, evidence=False)
                    before = deepcopy(entry)
                    state = {"posts": [entry] if existing else [], "unrelated": {"receipt": True}}
                    self.sync(state, [f])
                    saved = state["posts"][0]
                    score = saved.get("social_final_score")
                    self.assertIsInstance(score, dict)
                    for key in ("fid", "home_id", "away_id"):
                        self.assertEqual(score[key], saved[key])
                        self.assertIs(type(score[key]), int)
                    self.assertEqual(score["status"], status)
                    self.assertEqual((score["gh"], score["ga"]), (0, 0))
                    self.assertIs(type(score["gh"]), int)
                    self.assertIs(type(score["ga"]), int)
                    self.assertEqual(datetime.fromisoformat(score["kickoff"]),
                                     datetime.fromisoformat(f["fixture"]["date"]))
                    self.assertEqual(datetime.fromisoformat(score["verified_at"]), NOW)
                    if status == "PEN":
                        self.assertEqual((score["pen_home"], score["pen_away"]), (5, 4))
                    self.assertEqual(images.verified_final_score(saved, NOW), score)
                    if existing:
                        self.assert_media_preserved(saved, before)
                    self.assertEqual(state["unrelated"], {"receipt": True})
                self.assertEqual(f, fixture_before)

    def test_non_social_entries_never_acquire_image_score_evidence(self):
        for source in ("page", "news", "legacy", None):
            with self.subTest(source=source):
                entry = post(evidence=False)
                entry["src"] = source
                before = deepcopy(entry)
                self.sync({"posts": [entry]}, [fixture()])
                self.assertNotIn("social_final_score", entry)
                self.assert_media_preserved(entry, before)

    def test_live_or_invalid_final_goals_clear_old_evidence_but_not_result_or_videos(self):
        cases = [fixture(status=status) for status in sorted(matches.ACTIVE)]
        cases.extend(fixture(gh=value) for value in (True, False, None, -1, "3", 3.0))
        cases.extend(fixture(ga=value) for value in (True, False, None, -1, "1", 1.0))
        for f in cases:
            with self.subTest(status=f["fixture"]["status"]["short"], goals=f["goals"]):
                entry = post()
                before = deepcopy(entry)
                self.sync({"posts": [entry]}, [f])
                self.assertIsNone(entry.get("social_final_score"))
                self.assert_media_preserved(entry, before)

    def test_stored_team_or_kickoff_mismatch_clears_evidence_without_rebinding_assets(self):
        for key in ("home_id", "away_id", "kickoff"):
            with self.subTest(key=key):
                entry = post()
                if key == "kickoff":
                    entry[key] = (datetime.fromisoformat(entry[key]) + timedelta(seconds=1)).isoformat()
                else:
                    entry[key] += 1
                before = deepcopy(entry)
                self.sync({"posts": [entry]}, [fixture()])
                self.assertIsNone(entry.get("social_final_score"))
                self.assert_media_preserved(entry, before)

    def test_equivalent_aware_stored_kickoff_is_the_same_fixture_moment(self):
        entry = post(evidence=False)
        entry["kickoff"] = datetime.fromisoformat(entry["kickoff"]).astimezone(
            timezone(timedelta(hours=3))).isoformat()
        self.sync({"posts": [entry]}, [fixture()])
        self.assertIsInstance(entry.get("social_final_score"), dict)
        self.assertEqual(images.verified_final_score(entry, NOW), entry["social_final_score"])

    def test_future_final_does_not_create_a_card_or_evidence(self):
        state = {"posts": []}
        self.sync(state, [fixture(hours=1)])
        self.assertEqual(state["posts"], [])


class SocialResultImageTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        self.temp = TemporaryDirectory(prefix="social-result-image-tests-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.loader = Mock(side_effect=self.load_logo)
        self.teams_renderer = Mock(side_effect=self.render_teams)
        self.result_renderer = Mock(side_effect=self.render_result)

    def load_logo(self, url, size):
        self.assertEqual(size, 140)
        self.assertIn(url, (logo_url(2932), logo_url(26738)))
        color = HOME_COLOR if url == logo_url(2932) else AWAY_COLOR
        return Image.new("RGBA", (90, 90), color + (255,))

    def render_teams(self, path, title, league, date_text, home, away, home_logo, away_logo):
        self.assertEqual((home, away), ("الهلال", "الدرعية"))
        self.assertEqual(home_logo.getpixel((0, 0)), HOME_COLOR + (255,))
        self.assertEqual(away_logo.getpixel((0, 0)), AWAY_COLOR + (255,))
        destination = Path(path)
        self.assertTrue(destination.resolve().is_relative_to(self.root.resolve()))
        destination.parent.mkdir(parents=True, exist_ok=True)
        image = Image.new("RGB", (1200, 675), (18, 34, 61))
        image.paste(home_logo.convert("RGB"), (895, 190))
        image.paste(away_logo.convert("RGB"), (215, 190))
        image.save(destination, "JPEG")

    def render_result(self, path, title, league, date_text, home, away, home_logo, away_logo, gh, ga):
        self.assertIs(type(gh), int)
        self.assertIs(type(ga), int)
        self.assertGreaterEqual(gh, 0)
        self.assertGreaterEqual(ga, 0)
        self.render_teams(path, title, league, date_text, home, away, home_logo, away_logo)

    def sync(self, entry, **overrides):
        options = {"root": str(self.root), "image_base": IMAGE_BASE, "now": NOW,
                   "logo_loader": self.loader, "renderer": self.teams_renderer,
                   "result_renderer": self.result_renderer}
        options.update(overrides)
        return images.sync_social_images({"posts": [entry]}, **options)

    def assert_only_img_changed(self, entry, before):
        self.assertEqual({k: v for k, v in entry.items() if k != "img"},
                         {k: v for k, v in before.items() if k != "img"})

    def result_path(self, entry):
        self.assertTrue(entry["img"].startswith(IMAGE_BASE + "social-results-blue-v1/"))
        return self.root / "img" / entry["img"][len(IMAGE_BASE):]

    def test_final_renderer_gets_home_first_away_second_and_verified_not_legacy_score(self):
        for status in FINALS:
            with self.subTest(status=status):
                entry = post(fid=100 + FINALS.index(status), status=status, gh=3, ga=1)
                suffix = ""
                if status == "PEN":
                    entry["social_final_score"].update(pen_home=5, pen_away=4)
                    suffix = "-pens-5-4"
                before = deepcopy(entry)
                summary = self.sync(entry)
                self.assertEqual(summary["made"], [entry["fid"]])
                self.assertEqual(summary["warnings"], [])
                args = self.result_renderer.call_args.args
                self.assertEqual(len(args), 10)
                self.assertEqual(args[4:6], (entry["home_ar"], entry["away_ar"]))
                self.assertEqual(args[6].getpixel((0, 0)), HOME_COLOR + (255,))
                self.assertEqual(args[7].getpixel((0, 0)), AWAY_COLOR + (255,))
                self.assertEqual(args[8:10], (3, 1))
                self.assertEqual(args[2], entry["tk"]["league"])
                self.assertIn("بتوقيت السعودية", args[3])
                self.assertEqual(entry["img"], IMAGE_BASE +
                                 f'social-results-blue-v1/{entry["fid"]}-2932-26738-3-1-{status}{suffix}-result.jpg')
                with Image.open(self.result_path(entry)) as image:
                    self.assertEqual((image.format, image.size), ("JPEG", (1200, 675)))
                    image.verify()
                self.assert_only_img_changed(entry, before)
        self.teams_renderer.assert_not_called()
        self.assertEqual(self.result_renderer.call_count, 3)

    def test_finished_status_and_legacy_result_without_evidence_still_use_vs(self):
        entry = post(evidence=False)
        before = deepcopy(entry)
        summary = self.sync(entry)
        self.assertEqual(summary["made"], [100])
        self.teams_renderer.assert_called_once()
        self.result_renderer.assert_not_called()
        self.assertEqual(len(self.teams_renderer.call_args.args), 8)
        self.assertEqual(entry["img"], IMAGE_BASE + "social-matches-blue-v1/100-2932-26738.jpg")
        self.assert_only_img_changed(entry, before)

    def test_live_future_bad_identity_bad_score_or_stale_evidence_never_calls_result_renderer(self):
        entries = [post(fid=1000 + i, status=status) for i, status in enumerate(NONFINALS)]
        entries.append(post(fid=2000, hours=1))
        for key in ("gh", "ga"):
            for value in (True, False, None, -1, "3", 3.0):
                entry = post(fid=3000 + len(entries))
                entry["social_final_score"][key] = value
                entries.append(entry)
        for key in ("fid", "home_id", "away_id"):
            entry = post(fid=4000 + len(entries))
            entry["social_final_score"][key] += 1
            entries.append(entry)
        entry = post(fid=5000)
        entry["social_final_score"]["kickoff"] = (NOW - timedelta(hours=4)).isoformat()
        entries.append(entry)
        entry = post(fid=5001, hours=-50)
        entry["social_final_score"]["verified_at"] = (NOW - timedelta(hours=49)).isoformat()
        entries.append(entry)
        for entry in entries:
            with self.subTest(fid=entry["fid"], status=entry["fixture_status"]):
                self.sync(entry)
                self.assertNotIn("social-results-blue-v1", entry["img"])
        self.result_renderer.assert_not_called()

    def test_managed_green_and_blue_vs_images_migrate_to_verified_result_only(self):
        for index, style in enumerate(("social-matches", "social-matches-blue-v1")):
            with self.subTest(style=style):
                entry = post(fid=100 + index)
                entry["img"] = IMAGE_BASE + f'{style}/{entry["fid"]}-2932-26738.jpg'
                before = deepcopy(entry)
                self.assertEqual(self.sync(entry)["made"], [entry["fid"]])
                self.assertTrue(self.result_path(entry).is_file())
                self.assert_only_img_changed(entry, before)

    def test_external_article_image_and_url_are_never_replaced(self):
        for url in ("https://blogger.googleusercontent.com/img/existing-article.jpg",
                    IMAGE_BASE + "article-photo-v1/100.jpg",
                    "https://other.example.test/img/social-matches-blue-v1/100-2932-26738.jpg"):
            with self.subTest(url=url):
                entry = post()
                entry["img"] = url
                before = deepcopy(entry)
                self.assertEqual(self.sync(entry)["made"], [])
                self.assertEqual(entry, before)
        self.loader.assert_not_called()
        self.teams_renderer.assert_not_called()
        self.result_renderer.assert_not_called()

    def test_versioned_result_cache_is_reused_without_logo_fetch_or_render(self):
        entry = post()
        self.assertEqual(self.sync(entry)["made"], [100])
        path = self.result_path(entry)
        content = path.read_bytes()
        self.loader.reset_mock()
        self.result_renderer.reset_mock()
        before = deepcopy(entry)
        self.sync(entry)
        self.assertEqual(entry, before)
        self.assertEqual(path.read_bytes(), content)
        self.loader.assert_not_called()
        self.result_renderer.assert_not_called()
        # A second equivalent card with a managed VS URL can use the existing result file.
        equivalent = post()
        equivalent["img"] = IMAGE_BASE + "social-matches-blue-v1/100-2932-26738.jpg"
        self.sync(equivalent)
        self.assertEqual(equivalent["img"], entry["img"])
        self.loader.assert_not_called()
        self.result_renderer.assert_not_called()

    def test_changed_verified_score_and_status_use_distinct_cache_versions(self):
        entry = post(gh=3, ga=1)
        self.sync(entry)
        first = self.result_path(entry)
        first_content = first.read_bytes()
        entry["social_final_score"]["gh"] = 4
        self.sync(entry)
        second = self.result_path(entry)
        self.assertNotEqual(first, second)
        self.assertIn("-4-1-FT-result.jpg", second.name)
        entry["fixture_status"] = entry["social_status"] = "AET"
        entry["social_final_score"]["status"] = "AET"
        self.sync(entry)
        third = self.result_path(entry)
        self.assertNotEqual(second, third)
        self.assertIn("-4-1-AET-result.jpg", third.name)
        self.assertEqual(first.read_bytes(), first_content)
        self.assertEqual(self.result_renderer.call_count, 3)

    def test_penalty_scores_are_in_cache_identity_without_replacing_match_goals(self):
        entry = post(status="PEN", gh=1, ga=1)
        entry["social_final_score"].update(pen_home=5, pen_away=4)
        self.sync(entry)
        first = self.result_path(entry)
        self.assertTrue(first.name.startswith("100-2932-26738-1-1-PEN"))
        self.assertTrue(first.name.endswith("-result.jpg"))
        # The optional suffix's exact spelling is intentionally implementation-neutral.
        self.assertIn("5", first.name[len("100-2932-26738-1-1-PEN"):])
        self.assertIn("4", first.name[len("100-2932-26738-1-1-PEN"):])
        self.assertEqual(self.result_renderer.call_args.args[8:10], (1, 1))
        entry["social_final_score"]["pen_home"] = 6
        self.sync(entry)
        second = self.result_path(entry)
        self.assertNotEqual(first, second)
        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())
        self.assertEqual(self.result_renderer.call_args.args[8:10], (1, 1))

    def test_missing_logo_preserves_old_url_and_all_media_then_retries(self):
        entry = post()
        entry["img"] = IMAGE_BASE + "social-matches-blue-v1/100-2932-26738.jpg"
        before = deepcopy(entry)

        def unavailable(url, size):
            return None if url == logo_url(26738) else self.load_logo(url, size)

        summary = self.sync(entry, logo_loader=unavailable)
        self.assertEqual(summary["made"], [])
        self.assertTrue(summary["warnings"])
        self.assertEqual(entry, before)
        self.result_renderer.assert_not_called()
        self.assertEqual(list(self.root.rglob("*.jpg")), [])
        self.assertEqual(self.sync(entry)["made"], [100])
        self.assert_only_img_changed(entry, before)

    def test_render_failure_or_invalid_jpeg_preserves_old_url_and_media_then_retries(self):
        for index, kind in enumerate(("exception", "missing", "corrupt", "wrong-size", "png")):
            with self.subTest(kind=kind):
                entry = post(fid=100 + index)
                entry["img"] = IMAGE_BASE + f'social-matches-blue-v1/{entry["fid"]}-2932-26738.jpg'
                before = deepcopy(entry)

                def failing(path, *args):
                    self.assertEqual(entry["img"], before["img"])
                    destination = Path(path)
                    if kind == "exception":
                        raise RuntimeError("Synthetic result renderer failure")
                    if kind == "missing":
                        return
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if kind == "corrupt":
                        destination.write_bytes(b"not a JPEG")
                    elif kind == "wrong-size":
                        Image.new("RGB", (800, 450)).save(destination, "JPEG")
                    else:
                        Image.new("RGB", (1200, 675)).save(destination, "PNG")

                summary = self.sync(entry, result_renderer=failing)
                self.assertEqual(summary["made"], [])
                self.assertTrue(summary["warnings"])
                self.assertEqual(entry, before)
                self.assertEqual(list(self.root.rglob("*.pending.jpg")), [])
                self.assertEqual(self.sync(entry)["made"], [entry["fid"]])
                self.assert_only_img_changed(entry, before)

    def test_default_result_template_uses_home_right_away_left_score_and_local_navy_palette(self):
        import cover

        entry = post(gh=3, ga=1)
        original = {key: getattr(cover, key) for key in images.PALETTE}
        draws = []
        from PIL import ImageDraw
        draw_text = ImageDraw.ImageDraw.text

        def capture_text(draw, xy, text, *args, **kwargs):
            draws.append((xy, str(text), kwargs.get("fill")))
            return draw_text(draw, xy, text, *args, **kwargs)

        with patch.object(cover, "match_cover", wraps=cover.match_cover) as match_cover, \
                patch.object(cover, "teams_cover", wraps=cover.teams_cover) as teams_cover, \
                patch.object(ImageDraw.ImageDraw, "text", new=capture_text):
            summary = self.sync(entry, result_renderer=None)
        self.assertEqual(summary["made"], [100])
        match_cover.assert_called_once()
        teams_cover.assert_not_called()
        self.assertEqual(match_cover.call_args.args[8:10], (3, 1))
        self.assertEqual({key: getattr(cover, key) for key in images.PALETTE}, original)
        self.assertIn(((680.0, 243), "3", (255, 255, 255)), draws)
        self.assertIn(((520.0, 243), "1", (255, 255, 255)), draws)
        with Image.open(self.result_path(entry)) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (1200, 675)))
            for point, expected in (((940, 235), HOME_COLOR), ((260, 235), AWAY_COLOR),
                                    ((200, cover.H - 252), (47, 128, 237))):
                actual = image.convert("RGB").getpixel(point)
                self.assertTrue(all(abs(a - b) <= 12 for a, b in zip(actual, expected)),
                                f"Expected {expected} at {point}, got {actual}")


if __name__ == "__main__":
    unittest.main()
