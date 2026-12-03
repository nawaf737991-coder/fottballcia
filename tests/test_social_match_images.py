"""Offline SOCIAL image contracts; all fixtures, logos and dates are synthetic.

Only TemporaryDirectory holds generated assets. No Blogger, X or network access
is allowed, and existing videos/results must be untouched by image backfill.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import social_match_images as social


IMAGE_BASE = "https://images.example.test/img/"
HOME_COLOR = (235, 30, 40)
AWAY_COLOR = (25, 70, 235)


def logo_url(team_id):
    return f"https://media.api-sports.io/football/teams/{team_id}.png"


def entry(now, fid=100, home_id=2932, away_id=26738, *, hours=-2):
    """Minimal current SOCIAL state, deliberately not an API fixture response."""
    return {
        "fid": fid, "src": "social", "img": "",
        "home_id": home_id, "away_id": away_id,
        "home_ar": "الهلال", "away_ar": "الدرعية",
        "kickoff": (now + timedelta(hours=hours)).isoformat(),
        "url": f"https://www.fottballcia.com/p/match.html?id={fid}",
        "official": False, "fixture_status": "FT", "social_status": "FT",
        "tweet": "نص تغريدة محفوظ", "video": "https://video.example.test/prematch.mp4",
        "result": {"gh": 3, "ga": 0, "goals": ["هدف محفوظ"]},
        "result_caption": "وصف نتيجة محفوظ", "result_done": True,
        "result_video": "https://video.example.test/result.mp4",
        "tk": {
            "home": "الهلال", "away": "الدرعية", "league": "الدوري السعودي",
            "when": "موعد اختباري", "home_logo": logo_url(home_id),
            "away_logo": logo_url(away_id), "channels": ["قناة اختبارية"],
        },
    }


class SocialMatchImagesTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.temp = TemporaryDirectory(prefix="social-image-tests-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.network = []
        for target in ("urllib.request.urlopen", "requests.sessions.Session.request",
                       "socket.create_connection"):
            guard = patch(target, side_effect=AssertionError("No network allowed"))
            self.network.append(guard.start())
            self.addCleanup(guard.stop)
        self.logo_objects = {}
        self.loader = Mock(side_effect=self.load_logo)
        self.renderer = Mock(side_effect=self.render)

    def tearDown(self):
        for guard in self.network:
            guard.assert_not_called()

    def load_logo(self, url, size=140):
        self.assertEqual(size, 140)
        color = HOME_COLOR if url == logo_url(2932) else AWAY_COLOR
        image = Image.new("RGBA", (90, 90), color + (255,))
        self.logo_objects[url] = image
        return image

    def render(self, path, title, league, date_text, home_name, away_name,
               home_logo, away_logo):
        self.assertIsInstance(home_logo, Image.Image)
        self.assertIsInstance(away_logo, Image.Image)
        self.assertTrue(home_name.strip())
        self.assertTrue(away_name.strip())
        destination = Path(path)
        self.assertTrue(destination.resolve().is_relative_to(self.root.resolve()))
        destination.parent.mkdir(parents=True, exist_ok=True)
        image = Image.new("RGB", (1200, 675), "white")
        image.paste(home_logo.convert("RGB"), (850, 150))
        image.paste(away_logo.convert("RGB"), (250, 150))
        image.save(destination, "JPEG")

    def sync(self, state, **options):
        defaults = {"root": str(self.root), "image_base": IMAGE_BASE,
                    "now": self.now, "logo_loader": self.loader,
                    "renderer": self.renderer}
        defaults.update(options)
        result = social.sync_social_images(state, **defaults)
        self.assertIsInstance(result, dict)
        self.assertIsInstance(result["made"], list)
        self.assertIsInstance(result["warnings"], list)
        self.assertTrue(all(isinstance(warning, str) for warning in result["warnings"]))
        return result

    def jpg_for(self, post):
        filename = f'{post["fid"]}-{post["home_id"]}-{post["away_id"]}.jpg'
        matches = list(self.root.rglob(filename))
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].parent.name, "social-matches-blue-v1")
        return matches[0]

    def assert_no_assets(self):
        self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [])

    def test_image_is_assigned_only_after_successful_jpeg_and_both_logos(self):
        post = entry(self.now)
        before = deepcopy(post)
        state = {"posts": [post], "official_state": {"preserved": True}}

        def checking_renderer(*args):
            self.assertEqual(post["img"], "")
            self.assertFalse(Path(args[0]).exists())
            self.assertEqual(args[6].getpixel((0, 0)), HOME_COLOR + (255,))
            self.assertEqual(args[7].getpixel((0, 0)), AWAY_COLOR + (255,))
            self.assertEqual(args[2], before["tk"]["league"])
            self.assertEqual(args[4:6], (before["home_ar"], before["away_ar"]))
            self.render(*args)
            self.assertEqual(post["img"], "")

        result = self.sync(state, renderer=checking_renderer)
        self.assertEqual(result["made"], [100])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(post["img"], IMAGE_BASE + "social-matches-blue-v1/100-2932-26738.jpg")
        with Image.open(self.jpg_for(post)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (1200, 675))
            image.verify()
        self.assertEqual({k: v for k, v in post.items() if k != "img"},
                         {k: v for k, v in before.items() if k != "img"})
        self.assertEqual(state["official_state"], {"preserved": True})
        self.assertTrue(all(p.suffix == ".jpg" for p in self.root.rglob("*") if p.is_file()))

    def test_all_sixteen_current_cards_are_created_with_per_call_logo_cache(self):
        posts = [entry(self.now, fid=1000 + i, hours=-24 + i) for i in range(16)]
        state = {"posts": posts}
        result = self.sync(state)
        self.assertEqual(set(result["made"]), {post["fid"] for post in posts})
        self.assertEqual(self.renderer.call_count, 16)
        self.assertEqual(self.loader.call_count, 2)
        self.assertEqual({call.args[0] for call in self.loader.call_args_list},
                         {logo_url(2932), logo_url(26738)})
        for post in posts:
            self.assertEqual(post["img"], IMAGE_BASE +
                             f'social-matches-blue-v1/{post["fid"]}-2932-26738.jpg')
            self.jpg_for(post)
        before = deepcopy(state)
        self.loader.reset_mock()
        self.renderer.reset_mock()
        self.assertEqual(self.sync(state)["made"], [])
        self.assertEqual(state, before)
        self.loader.assert_not_called()
        self.renderer.assert_not_called()

    def test_existing_image_urls_and_all_result_video_official_state_are_preserved(self):
        existing = entry(self.now)
        existing["img"] = "https://images.example.test/existing-cover.jpg"
        existing["official"] = True
        existing["url"] = "https://www.fottballcia.com/2026/12/published-report.html"
        missing = entry(self.now, fid=101)
        state = {"posts": [existing, missing], "official_posts": ["receipt"],
                 "result_worker": {"last": "untouched"}}
        before = deepcopy(state)
        self.assertEqual(self.sync(state)["made"], [101])
        self.assertEqual(existing, before["posts"][0])
        missing_without_img = {k: v for k, v in missing.items() if k != "img"}
        self.assertEqual(missing_without_img,
                         {k: v for k, v in before["posts"][1].items() if k != "img"})
        for key in ("official_posts", "result_worker"):
            self.assertEqual(state[key], before[key])
        self.assertEqual(self.renderer.call_count, 1)

    def test_legacy_page_missing_or_unknown_source_entries_are_never_touched(self):
        posts = []
        for source in ("page", "legacy", "news", "SOCIAL", "", None):
            post = entry(self.now, fid=100 + len(posts))
            post["src"] = source
            posts.append(post)
        post = entry(self.now, fid=200)
        post.pop("src")
        posts.append(post)
        state = {"posts": posts}
        before = deepcopy(state)
        self.assertEqual(self.sync(state)["made"], [])
        self.assertEqual(state, before)
        self.loader.assert_not_called()
        self.renderer.assert_not_called()
        self.assert_no_assets()

    def test_fixture_and_team_ids_must_be_distinct_strict_positive_integers(self):
        posts = []
        for key in ("fid", "home_id", "away_id"):
            for invalid in (None, True, False, 0, -1, 1.0, "100", "bad", "../100"):
                post = entry(self.now, fid=100 + len(posts))
                post[key] = invalid
                posts.append(post)
            post = entry(self.now, fid=100 + len(posts))
            post.pop(key)
            posts.append(post)
        identical = entry(self.now, fid=900)
        identical["away_id"] = identical["home_id"]
        identical["tk"]["away_logo"] = identical["tk"]["home_logo"]
        posts.append(identical)
        state = {"posts": posts}
        before = deepcopy(state)
        self.assertEqual(self.sync(state)["made"], [])
        self.assertEqual(state, before)
        self.loader.assert_not_called()
        self.renderer.assert_not_called()
        self.assert_no_assets()

    def test_aware_kickoff_has_inclusive_minus_48_plus_40_hour_window(self):
        eligible = [entry(self.now, fid=1, hours=-48), entry(self.now, fid=2, hours=40)]
        eligible[1]["kickoff"] = eligible[1]["kickoff"].replace("+00:00", "Z")
        invalid = [entry(self.now, fid=3, hours=-48.001),
                   entry(self.now, fid=4, hours=40.001)]
        for value in (None, "", "not-a-date", self.now.replace(tzinfo=None).isoformat(), 123):
            post = entry(self.now, fid=10 + len(invalid))
            post["kickoff"] = value
            invalid.append(post)
        no_kickoff = entry(self.now, fid=30)
        no_kickoff.pop("kickoff")
        invalid.append(no_kickoff)
        before_invalid = deepcopy(invalid)
        result = self.sync({"posts": eligible + invalid})
        self.assertEqual(set(result["made"]), {1, 2})
        self.assertEqual(invalid, before_invalid)
        self.assertEqual(self.renderer.call_count, 2)

    def test_both_team_names_are_required(self):
        posts = []
        for side in ("home", "away"):
            for bad in (None, "", "   "):
                post = entry(self.now, fid=100 + len(posts))
                post[side + "_ar"] = bad
                post["tk"][side] = bad
                posts.append(post)
            post = entry(self.now, fid=100 + len(posts))
            post.pop(side + "_ar")
            post["tk"].pop(side)
            posts.append(post)
        state = {"posts": posts}
        before = deepcopy(state)
        self.assertEqual(self.sync(state)["made"], [])
        self.assertEqual(state, before)
        self.loader.assert_not_called()
        self.renderer.assert_not_called()
        self.assert_no_assets()

    def test_team_logo_url_must_exactly_match_provider_team_id(self):
        posts = []
        for side, team_id in (("home", 2932), ("away", 26738)):
            expected = logo_url(team_id)
            for bad in (None, "", 123, expected + "?x=1", expected + "#logo",
                        expected.replace("https:", "http:"),
                        expected.replace("media.api-sports.io", "media.api-sports.io.evil.test"),
                        logo_url(99999), "file:///tmp/logo.png", "https://example.test/logo.png"):
                post = entry(self.now, fid=100 + len(posts))
                post["tk"][side + "_logo"] = bad
                posts.append(post)
        state = {"posts": posts}
        before = deepcopy(state)
        self.assertEqual(self.sync(state)["made"], [])
        self.assertEqual(state, before)
        self.loader.assert_not_called()
        self.renderer.assert_not_called()
        self.assert_no_assets()

    def test_missing_or_failed_logo_never_renders_blank_badges_and_can_retry(self):
        for failed_side in ("home", "away"):
            for raises in (False, True):
                with self.subTest(side=failed_side, raises=raises):
                    post = entry(self.now)
                    state = {"posts": [post]}
                    before = deepcopy(state)
                    bad_url = post["tk"][failed_side + "_logo"]

                    def unavailable(url, size):
                        self.assertEqual(size, 140)
                        if url == bad_url:
                            if raises:
                                raise RuntimeError("synthetic missing logo")
                            return None
                        return self.load_logo(url, size)

                    result = self.sync(state, logo_loader=unavailable)
                    self.assertEqual(result["made"], [])
                    self.assertTrue(result["warnings"])
                    self.assertEqual(state, before)
                    self.renderer.assert_not_called()
                    self.assert_no_assets()
        retry = {"posts": [entry(self.now)]}
        self.assertEqual(self.sync(retry)["made"], [100])

    def test_failed_missing_corrupt_wrong_size_or_non_jpeg_output_is_not_assigned(self):
        for kind in ("exception", "missing", "corrupt", "wrong_size", "png"):
            with self.subTest(kind=kind):
                post = entry(self.now, fid=100 + len(list(self.root.rglob("*.jpg"))))
                state = {"posts": [post]}
                before = deepcopy(state)

                def invalid_renderer(path, *args):
                    self.assertEqual(post["img"], "")
                    destination = Path(path)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if kind == "exception":
                        raise RuntimeError("synthetic render failure")
                    if kind == "missing":
                        return
                    if kind == "corrupt":
                        destination.write_bytes(b"not an image")
                    elif kind == "wrong_size":
                        Image.new("RGB", (800, 450), "white").save(destination, "JPEG")
                    else:
                        Image.new("RGB", (1200, 675), "white").save(destination, "PNG")

                result = self.sync(state, renderer=invalid_renderer)
                self.assertEqual(result["made"], [])
                self.assertTrue(result["warnings"])
                self.assertEqual(state, before)
        retry = {"posts": [entry(self.now, fid=999)]}
        self.assertEqual(self.sync(retry)["made"], [999])
        with Image.open(self.jpg_for(retry["posts"][0])) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (1200, 675)))

    def test_attempt_budget_is_at_most_24_even_when_all_renderers_fail(self):
        for requested, expected in ((24, 24), (99, 24), (2, 2), (0, 0)):
            with self.subTest(max_new_images=requested):
                state = {"posts": [entry(self.now, fid=1000 + i) for i in range(30)]}
                before = deepcopy(state)
                failing_renderer = Mock(side_effect=RuntimeError("synthetic rendering failure"))
                result = self.sync(state, renderer=failing_renderer, max_new_images=requested)
                self.assertEqual(failing_renderer.call_count, expected)
                self.assertEqual(result["made"], [])
                self.assertEqual(state, before)
                if "attempts" in result:
                    self.assertLessEqual(result["attempts"], expected)
        self.assert_no_assets()

    def test_default_teams_cover_reuses_template_and_renders_both_pil_logos_offline(self):
        import cover

        post = entry(self.now)
        with patch.object(cover, "teams_cover", wraps=cover.teams_cover) as teams_cover:
            result = self.sync({"posts": [post]}, renderer=None)
        self.assertEqual(result["made"], [100])
        teams_cover.assert_called_once()
        self.assertEqual(self.loader.call_count, 2)
        with Image.open(self.jpg_for(post)) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (1200, 675)))
            # Existing template places the home badge on the right, away left.
            for point, expected in (((940, 235), HOME_COLOR), ((260, 235), AWAY_COLOR)):
                actual = image.convert("RGB").getpixel(point)
                self.assertTrue(all(abs(a - b) <= 12 for a, b in zip(actual, expected)),
                                f"Expected both colored synthetic logos, got {actual} at {point}")

    def test_managed_green_image_migrates_but_preserves_videos_and_other_fields(self):
        post=entry(self.now)
        post['img']=IMAGE_BASE+'social-matches/100-2932-26738.jpg'
        before=deepcopy(post)
        self.assertEqual(self.sync({'posts':[post]})['made'],[100])
        self.assertEqual(post['img'],IMAGE_BASE+'social-matches-blue-v1/100-2932-26738.jpg')
        self.assertEqual({k:v for k,v in post.items() if k!='img'},
                         {k:v for k,v in before.items() if k!='img'})
        self.assertEqual(self.sync({'posts':[post]})['made'],[])

    def test_palette_is_local_and_restored_even_when_render_fails(self):
        import cover
        original={key:getattr(cover,key) for key in social.PALETTE}
        def failing(*args):
            self.assertEqual(cover.BG1,(18,34,61))
            self.assertEqual(cover.ACCENT,(47,128,237))
            raise RuntimeError('synthetic render failure')
        with patch.object(cover,'teams_cover',side_effect=failing):
            with self.assertRaises(RuntimeError):social.navy_teams_cover('unused')
        self.assertEqual({key:getattr(cover,key) for key in social.PALETTE},original)


if __name__ == "__main__":
    unittest.main()
