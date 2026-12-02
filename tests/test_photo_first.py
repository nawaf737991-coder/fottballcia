"""photo-v1 policy tests. All sources are local fixtures; no publishing or network."""
import copy
from contextlib import ExitStack
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import article_photo as ap
import photos
import seo_poster as sp

REAL_MAKE_COVER = sp.make_cover
UPLOAD = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Subject.jpg"
SOURCE = "https://commons.wikimedia.org/wiki/File:Subject.jpg"
LICENCE = "https://creativecommons.org/licenses/by-sa/4.0/"
LOGO = "https://media.api-sports.io/football/teams/40.png"
LOGO2 = "https://media.api-sports.io/football/teams/42.png"


def raster(size=(900, 1200), color="#b2a391", fmt="JPEG"):
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, fmt)
    return data.getvalue()


def photo(subject="Mohamed Salah", kind="person", **changes):
    value = {"bytes": raster(), "credit": "Artist & Owner", "license": "CC BY-SA 4.0",
             "license_url": LICENCE, "page": SOURCE, "image_url": UPLOAD,
             "subject": subject, "kind": kind, "verified": True,
             "file_title": "File:Mohamed Salah Liverpool 2026.jpg",
             "source_description": "Mohamed Salah in Liverpool kit at Anfield"}
    value.update(changes)
    return value


def fixture():
    return {"fixture": {"id": 9, "venue": {"name": "Anfield"}},
            "teams": {"home": {"name": "Liverpool", "logo": LOGO},
                      "away": {"name": "Arsenal", "logo": LOGO2}},
            "league": {"name": "Premier League"},
            "events": [{"type": "Goal", "player": {"name": "Mohamed Salah"}},
                       {"type": "Goal", "player": {"name": "Bukayo Saka"}}]}


class Offline(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.object(sp, "ROOT", self.tmp))
        self.stack.enter_context(patch.object(sp, "related_links", return_value=""))
        for obj, name in ((photos.urllib.request, "urlopen"),
                          (photos.urllib.request.OpenerDirector, "open"),
                          (sp.sb, "football"), (sp.sb, "blogger"), (sp.sb, "publish"), (sp.sb, "claude")):
            self.stack.enter_context(patch.object(obj, name, side_effect=AssertionError("No live boundary: " + name)))
        self.wiki = self.stack.enter_context(patch.object(photos, "wiki_photo", return_value=None))
        self.logo = self.stack.enter_context(patch.object(photos, "team_logo", return_value=None))
        self.raw_logo = self.stack.enter_context(patch.object(photos, "logo_bytes", return_value=None))
        self.navy = self.stack.enter_context(patch.object(sp, "make_cover", return_value=sp.IMG_BASE + "fallback-navy-v1.jpg"))

    def news(self, **data):
        return sp.news_image(data, "source headline", "source-key", "عنوان موثق", [])

    def path_for(self, url):
        return Path(self.tmp) / "img" / str(url).removeprefix(sp.IMG_BASE)


class Priority(Offline):
    def test_person_beats_club_logos_and_navy(self):
        self.wiki.return_value = photo()
        image, credit = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        self.assertIn("-photo-v1-", image)
        self.assertEqual(image.photo_metadata["subject_kind"], "person")
        self.assertEqual(self.wiki.call_args.args, ("Mohamed Salah",))
        self.logo.assert_not_called()
        self.navy.assert_not_called()
        self.assertIn("Artist &amp; Owner", credit)
        self.assertIn('rel="license noopener"', credit)
        self.assertIn(LICENCE, credit)
        self.assertIn("صورة توضيحية", credit)

    def test_person_miss_then_club_photo(self):
        self.wiki.side_effect = [None, photo("Liverpool F.C.", "club")]
        image, credit = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool F.C."])
        self.assertEqual([c.args[0] for c in self.wiki.call_args_list], ["Mohamed Salah", "Liverpool F.C."])
        self.assertEqual(image.photo_metadata["subject_kind"], "club")
        self.assertIn("Liverpool F.C.", credit)
        self.navy.assert_not_called()

    def test_every_known_topic_is_attempted_before_logos_then_navy(self):
        image, credit = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool", "Arsenal"],
                                  venue_en="Anfield", competition_en="Premier League")
        self.assertEqual([c.args[0] for c in self.wiki.call_args_list],
                         ["Mohamed Salah", "Liverpool", "Arsenal", "Anfield", "Premier League"])
        self.assertEqual([c.args[0] for c in self.logo.call_args_list], ["Liverpool", "Arsenal"])
        self.assertEqual(image.photo_metadata["kind"], "navy")
        self.assertEqual(credit, "")
        self.navy.assert_called_once()
        self.assertEqual(len(image.photo_metadata["attempts"]), 7)
        sidecars = list((Path(self.tmp) / "img").rglob("*.photo.json"))
        self.assertEqual(len(sidecars), 1)
        self.assertEqual(json.loads(sidecars[0].read_text())["selected_url"], image)

    def test_second_club_is_not_skipped_after_first_miss(self):
        self.wiki.side_effect = [None, photo("Arsenal F.C.", "club")]
        image, _ = self.news(teams_en=["Liverpool", "Arsenal F.C."])
        self.assertEqual(image.photo_metadata["subject"], "Arsenal F.C.")
        self.navy.assert_not_called()

    def test_known_venue_and_competition_are_real_candidates(self):
        for key, kind, name in (("venue_en", "venue", "Anfield"),
                                ("competition_en", "competition", "Premier League")):
            with self.subTest(kind=kind):
                self.wiki.return_value = photo(name, kind)
                image, _ = self.news(**{key: name})
                self.assertEqual(image.photo_metadata["subject_kind"], kind)
        self.navy.assert_not_called()

    def test_known_team_logos_after_all_photo_misses(self):
        self.logo.side_effect = lambda name: {"Liverpool": LOGO, "Arsenal": LOGO2}.get(name)
        self.raw_logo.return_value = raster((300, 300), fmt="PNG")
        image, credit = self.news(teams_en=["Liverpool", "Arsenal"])
        self.assertEqual(image.photo_metadata["kind"], "teams")
        self.assertEqual(len(image.photo_metadata["subjects"]), 2)
        self.assertIn("ليست صورًا برخصة المشاع", credit)
        self.assertNotIn("CC BY", credit)
        self.navy.assert_not_called()

    def test_single_logo_still_relevant_when_other_logo_unavailable(self):
        self.logo.side_effect = [None, LOGO2]
        self.raw_logo.return_value = raster((300, 300), fmt="PNG")
        image, _ = self.news(teams_en=["Liverpool", "Arsenal"])
        self.assertEqual(image.photo_metadata["kind"], "teams")
        self.assertEqual(image.photo_metadata["subjects"][0]["subject"], "Arsenal")
        self.navy.assert_not_called()

    def test_lookup_exception_does_not_skip_other_topics_or_fail_publication(self):
        self.wiki.side_effect = [OSError("offline"), photo("Liverpool", "club")]
        image, _ = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        self.assertEqual(image.photo_metadata["kind"], "photo")
        self.assertIn("lookup-or-render-failed", image.photo_metadata["attempts"][0]["reason"])

    def test_corrupt_photo_continues_to_club_not_immediate_navy(self):
        self.wiki.side_effect = [photo(bytes=b"not an image"), photo("Liverpool", "club")]
        image, _ = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        self.assertEqual(image.photo_metadata["subject_kind"], "club")
        self.navy.assert_not_called()

    def test_all_lookup_and_render_failures_use_available_navy(self):
        self.wiki.side_effect = RuntimeError("lookup failure")
        self.logo.side_effect = RuntimeError("logo failure")
        image, credit = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        self.assertEqual((str(image), credit), (sp.IMG_BASE + "fallback-navy-v1.jpg", ""))
        self.assertEqual(image.photo_metadata["kind"], "navy")

    def test_no_grounded_topics_records_reason_without_inventing_a_subject(self):
        image, _ = self.news()
        self.wiki.assert_not_called()
        self.assertEqual(image.photo_metadata["attempts"][0]["reason"], "no-explicit-grounded-subject")

    def test_womens_team_does_not_become_a_logo_fallback(self):
        image, _ = self.news(teams_en=["Arsenal Women"], competition_en="Women's Super League")
        self.assertEqual(image.photo_metadata["kind"], "navy")
        self.wiki.assert_not_called()
        self.logo.assert_not_called()

    def test_missing_navy_after_all_misses_fails_closed(self):
        self.navy.return_value = ""
        with self.assertRaisesRegex(RuntimeError, "الكحلي"):
            self.news()

    def test_unverified_metadata_not_published_as_free_photo(self):
        for changes in ({"verified": False}, {"license": "CC BY-NC 4.0"},
                        {"page": "https://evil.invalid/file"}, {"image_url": "https://evil.invalid/image.jpg"}):
            with self.subTest(changes=changes):
                self.wiki.return_value = photo(**changes)
                image, credit = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
                self.assertEqual(image.photo_metadata["kind"], "navy")
                self.assertEqual(credit, "")

    def test_no_green_helpers_are_imported_or_called(self):
        with patch.dict(sys.modules, {"cover": None}):
            self.wiki.return_value = photo()
            image, _ = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        self.assertTrue(self.path_for(image).is_file())


class MetadataAndRendering(Offline):
    def test_contain_preserves_portrait_edges_and_lightweight_jpeg(self):
        source = Image.new("RGB", (500, 1000), "red")
        for x in range(500):
            for y in list(range(20)) + list(range(980, 1000)):
                source.putpixel((x, y), (0, 0, 255))
        raw = io.BytesIO()
        source.save(raw, "PNG")
        self.wiki.return_value = photo(bytes=raw.getvalue())
        image, _ = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        path = self.path_for(image)
        with Image.open(path) as output:
            self.assertEqual((output.format, output.size), ("JPEG", (1200, 675)))
            self.assertTrue(output.info.get("progressive"))
            for y in (3, 671):
                r, g, b = output.getpixel((600, y))
                self.assertGreater(b, r + 100)
        self.assertLess(path.stat().st_size, 600_000)
        self.assertFalse(list(path.parent.glob(".photo-v1-*")))

    def test_credit_source_and_schema_stay_with_the_actual_article(self):
        self.wiki.side_effect = [photo("Mohamed Salah"), photo("Liverpool", "club", credit="Second Author")]
        first, first_credit = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        second, _ = sp.news_image({"teams_en": ["Liverpool"]}, "another", "another", "عنوان آخر", [])
        self.assertEqual(second.photo_metadata["credit"], "Second Author")
        body = sp.wrap_article("عنوان", "وصف", first, "<p>نص المقال</p>", "أخبار", first_credit)
        self.assertIn('data-cover="photo-v1"', body)
        self.assertIn('data-photo-policy="photo-v1"', body)
        self.assertEqual(body.count('data-ph="1"'), 1)
        self.assertIn("Artist &amp; Owner", body)
        self.assertNotIn("Second Author", body)
        self.assertIn('width="1200" height="675"', body)
        self.assertIn("width:100%;height:auto", body)
        schema = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', body).group(1))
        self.assertEqual(schema["image"], [first])
        self.assertEqual(schema["@type"], "NewsArticle")
        self.assertNotIn("source", schema)  # The article's publisher isn't the photographer.

    def test_navy_html_includes_photo_attempt_audit_but_no_stale_credit(self):
        image, credit = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        body = sp.wrap_article("عنوان", "وصف", image, "body", "news", credit)
        self.assertIn('data-cover="navy-v1"', body)
        self.assertIn('data-photo-policy="photo-v1"', body)
        self.assertIn("Mohamed Salah", body)
        self.assertNotIn("Artist", body)
        self.assertNotIn('data-ph="1"', body)

    def test_marker_uses_filename_not_query_or_hostname(self):
        for url in ("https://photo-v1.invalid/old.jpg", sp.IMG_BASE + "old.jpg?v=photo-v1",
                    sp.IMG_BASE + "notphoto-v1x.jpg"):
            self.assertFalse(sp.is_photo_image_url(url))
        self.assertFalse(sp.is_article_cover_url(sp.IMG_BASE + "new-photo-v1-123.jpg"))
        self.assertNotIn("photo-v1", sp.image_name("tiktok", "key"))

    def test_credit_is_not_lost_when_page_caller_omits_optional_argument(self):
        self.wiki.return_value = photo()
        image, _ = self.news(photo_subject_en="Mohamed Salah", teams_en=["Liverpool"])
        body = sp.wrap_article("عنوان", "وصف", image, "body", "أخبار")
        self.assertIn("Artist &amp; Owner", body)
        self.assertIn('alt="صورة توضيحية: Mohamed Salah"', body)

    def test_navy_renderer_cannot_write_into_photo_version_filename(self):
        import article_cover
        with patch.object(article_cover, "render_cover") as renderer:
            with self.assertRaises(article_cover.CoverError):
                REAL_MAKE_COVER("news", sp.photo_image_name("headline", "key"), title="عنوان")
        renderer.assert_not_called()


class FixtureRelevance(Offline):
    def test_report_ignores_hallucinated_star_and_venue_and_uses_real_event_player(self):
        self.wiki.return_value = photo()
        full = fixture()
        image, _ = sp.match_image({"star_en": "Lionel Messi", "venue_en": "Camp Nou"}, "report", 9,
                                  "عنوان التقرير", "الدوري", full, "ليفربول", "أرسنال")
        self.assertEqual(self.wiki.call_args.args[0], "Mohamed Salah")
        self.assertEqual(image.photo_metadata["subject"], "Mohamed Salah")
        self.assertNotIn("Lionel Messi", json.dumps(image.photo_metadata))

    def test_report_tries_all_real_topics_and_fixture_logos_without_football_api_calls(self):
        self.raw_logo.return_value = raster((300, 300), fmt="PNG")
        full = fixture()
        original = copy.deepcopy(full)
        image, _ = sp.match_image({"star_en": "Lionel Messi", "venue_en": "Camp Nou"}, "report", 9,
                                  "عنوان التقرير", "الدوري", full, "ليفربول", "أرسنال")
        self.assertEqual([c.args[0] for c in self.wiki.call_args_list],
                         ["Mohamed Salah", "Bukayo Saka", "Liverpool", "Arsenal", "Anfield", "Premier League"])
        self.assertEqual([c.args[0] for c in self.raw_logo.call_args_list], [LOGO, LOGO2])
        self.assertEqual(image.photo_metadata["kind"], "teams")
        self.logo.assert_not_called()
        self.assertEqual(full, original)

    def test_prematch_uses_same_gateway_without_inventing_star_or_result(self):
        full = fixture()
        full["events"] = []
        self.wiki.return_value = photo("Liverpool", "club")
        image, _ = sp.match_image({"star_en": "Mohamed Salah"}, "page", "pg9", "عنوان الصفحة", "الدوري",
                                  full, "ليفربول", "أرسنال", category="متابعة مباراة")
        self.assertEqual(self.wiki.call_args.args[0], "Liverpool")
        self.assertEqual(image.photo_metadata["subject_kind"], "club")
        self.navy.assert_not_called()

    def test_prematch_navy_fallback_keeps_followup_category(self):
        sp.match_image({}, "page", "pg9", "عنوان الصفحة", "الدوري", {}, "أ", "ب", category="متابعة مباراة")
        self.assertEqual(self.navy.call_args.args[0], "news")
        self.assertEqual(self.navy.call_args.kwargs["category"], "متابعة مباراة")


class SourceValidation(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name in ("urlopen",):
            self.stack.enter_context(patch.object(photos.urllib.request, name, side_effect=AssertionError("Network forbidden")))
        self.stack.enter_context(patch.object(photos.urllib.request.OpenerDirector, "open", side_effect=AssertionError("Network forbidden")))
        self.api = self.stack.enter_context(patch.object(photos, "_api"))
        self.get = self.stack.enter_context(patch.object(photos, "_get", return_value=raster()))
        self.page = {"title": "Mohamed Salah", "ns": 0, "pageid": 1, "pageimage": "Subject.jpg",
                     "description": "Egyptian footballer", "pageprops": {"wikibase_item": "Q1"}}
        self.claim = {"entities": {"Q1": {"claims": {
            "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}],
            "P21": [{"mainsnak": {"datavalue": {"value": {"id": "Q6581097"}}}}]}}}}
        self.meta = {"LicenseShortName": {"value": "CC BY-SA 4.0"}, "LicenseUrl": {"value": LICENCE},
                     "License": {"value": "cc-by-sa-4.0"}, "Artist": {"value": '<a href="evil">Artist &amp; Owner</a>'}}
        self.info = {"url": UPLOAD, "descriptionurl": SOURCE, "width": 900, "height": 1200,
                     "mime": "image/jpeg", "extmetadata": self.meta}
        self.commons = {"query": {"pages": [{"title": "File:Subject.jpg", "imageinfo": [self.info]}]}}
        self.query = {"query": {"pages": [self.page]}}
        def api(base, **kwargs):
            return self.claim if "wikidata" in base else self.commons if "commons" in base else self.query
        self.api.side_effect = api

    def test_valid_free_male_footballer_photo(self):
        audit = []
        result = photos.wiki_photo("Mohamed Salah", audit=audit)
        self.assertIsNotNone(result)
        self.assertEqual(result["credit"], "Artist & Owner")
        self.assertEqual(result["license_url"], LICENCE)
        self.assertTrue(result["verified"])
        self.assertEqual(audit[-1]["status"], "selected")

    def test_disambiguation_and_mismatch_rejected_before_image_fetch(self):
        for mutate in (lambda: self.page.update(title="Someone else"),
                       lambda: self.page["pageprops"].update(disambiguation=""),
                       lambda: self.page.update(missing=True)):
            self.page.update(title="Mohamed Salah", pageprops={"wikibase_item": "Q1"})
            mutate()
            self.assertIsNone(photos.wiki_photo("Mohamed Salah"))
        self.get.assert_not_called()

    def test_only_api_proven_redirect_is_accepted(self):
        self.page["title"] = "Mohamed Salah (footballer)"
        self.assertIsNone(photos.wiki_photo("Mohamed Salah"))
        self.query["query"]["redirects"] = [{"from": "Mohamed Salah", "to": "Mohamed Salah (footballer)"}]
        self.assertIsNotNone(photos.wiki_photo("Mohamed Salah"))

    def test_female_and_unverified_gender_rejected(self):
        claims = self.claim["entities"]["Q1"]["claims"]
        for gender in ("Q6581072", "Q0", None):
            claims["P21"] = [] if gender is None else [{"mainsnak": {"datavalue": {"value": {"id": gender}}}}]
            self.assertIsNone(photos.wiki_photo("Mohamed Salah"))
        self.get.assert_not_called()

    def test_city_cannot_be_used_as_club_photo(self):
        self.page.update(title="Liverpool", description="City in England")
        self.assertIsNone(photos.wiki_photo("Liverpool", expected_kind="club"))
        self.get.assert_not_called()

    def test_nonfree_unverified_and_restrictive_licenses_rejected(self):
        for name in ("CC BY-NC 4.0", "CC BY-ND 4.0", "CC BY-SA 4.0; non-commercial", "Fair use", "GFDL", "Attribution", "CC BY-SA 9.0"):
            with self.subTest(name=name):
                self.meta["LicenseShortName"]["value"] = name
                self.assertIsNone(photos.wiki_photo("Mohamed Salah"))
        self.meta["LicenseShortName"]["value"] = "CC BY-SA 4.0"
        self.meta["LicenseUrl"]["value"] = "https://evil.invalid/license"
        self.assertIsNone(photos.wiki_photo("Mohamed Salah"))
        self.get.assert_not_called()

    def test_true_cc0_and_verified_public_domain_only(self):
        for short, code, url, copyrighted, okay in (
            ("CC0", "cc-zero", "https://creativecommons.org/publicdomain/zero/1.0/", "False", True),
            ("Public domain", "pd-old", "", "False", True),
            ("Public domain", "", "", "", False),
            ("Public domain", "pd", "", "True", False),
        ):
            meta = {"LicenseShortName": {"value": short}, "License": {"value": code},
                    "LicenseUrl": {"value": url}, "Copyrighted": {"value": copyrighted}}
            self.assertEqual(bool(photos.free_license(meta)), okay)

    def test_commons_missing_mismatch_and_unsafe_image_domain_rejected(self):
        self.commons["query"]["pages"][0]["title"] = "File:Unrelated.jpg"
        self.assertIsNone(photos.wiki_photo("Mohamed Salah"))
        self.commons["query"]["pages"][0]["title"] = "File:Subject.jpg"
        for bad in ("https://evil.invalid/a.jpg", "http://127.0.0.1/a.jpg", "https://upload.wikimedia.org.evil.invalid/a.jpg"):
            self.info["url"] = bad
            self.assertIsNone(photos.wiki_photo("Mohamed Salah"))
        self.get.assert_not_called()

    def test_failed_thumbnail_tries_original_image_before_giving_up(self):
        self.info["thumburl"] = "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Subject.jpg/1280px-Subject.jpg"
        self.get.side_effect = [OSError("thumbnail"), raster()]
        result = photos.wiki_photo("Mohamed Salah")
        self.assertIsNotNone(result)
        self.assertEqual(self.get.call_count, 2)

    def test_current_commons_thumbnail_host_and_tracking_queries_are_allowed(self):
        query = "?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail"
        self.info["thumburl"] = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/Subject.jpg/1280px-Subject.jpg" + query
        self.info["url"] = UPLOAD + query.replace("thumbnail", "original")
        result = photos.wiki_photo("Mohamed Salah")
        self.assertIsNotNone(result)
        self.assertEqual(result["image_url"], self.info["thumburl"])
        self.get.assert_called_once_with(self.info["thumburl"], timeout=25)
        for bad in (self.info["url"] + "&next=http://localhost", UPLOAD + "?utm_source=evil.invalid",
                    self.info["url"] + "&utm_source=commons.wikimedia.org",
                    "https://thumb.wikimedia.org/wikipedia/commons/a/ab/Subject.jpg"):
            self.assertFalse(photos.image_url_allowed(bad))

    def test_nonfree_primary_tries_subject_named_file_on_same_verified_page(self):
        self.page["images"] = [{"title": "File:Lionel Messi.jpg"},
                               {"title": "File:Mohamed Salah 2020.jpg"}]
        self.meta["LicenseShortName"]["value"] = "Fair use"
        secondary = copy.deepcopy(self.commons)
        secondary["query"]["pages"][0]["title"] = "File:Mohamed Salah 2020.jpg"
        info = secondary["query"]["pages"][0]["imageinfo"][0]
        info["descriptionurl"] = "https://commons.wikimedia.org/wiki/File:Mohamed_Salah_2020.jpg"
        info["extmetadata"]["LicenseShortName"]["value"] = "CC BY-SA 4.0"
        initial_api = self.api.side_effect
        def api(base, **kwargs):
            if kwargs.get("titles") == "File:Mohamed Salah 2020.jpg":
                return secondary
            return initial_api(base, **kwargs)
        self.api.side_effect = api
        audit = []
        result = photos.wiki_photo("Mohamed Salah", audit=audit)
        self.assertIsNotNone(result)
        self.assertEqual(result["file_title"], "File:Mohamed Salah 2020.jpg")
        self.assertEqual([x["file"] for x in audit[0]["files"]], ["Subject.jpg", "Mohamed Salah 2020.jpg"])
        self.assertNotIn("File:Lionel Messi.jpg", [c.kwargs.get("titles") for c in self.api.call_args_list])

    def test_commons_credit_link_must_match_actual_file(self):
        self.info["descriptionurl"] = "https://commons.wikimedia.org/wiki/File:Different.jpg"
        self.assertIsNone(photos.wiki_photo("Mohamed Salah"))
        self.get.assert_not_called()

    def test_url_allowlist_does_not_allow_arbitrary_fetches_or_redirects(self):
        for bad in ("file:///etc/passwd", "http://127.0.0.1/", "https://upload.wikimedia.org@evil.invalid/a.jpg",
                    "https://upload.wikimedia.org:8080/wikipedia/commons/a/ab/a.jpg",
                    "https://upload.wikimedia.org/wikipedia/commons/a/ab/a.jpg?url=http://localhost"):
            self.assertFalse(photos.image_url_allowed(bad))
        with self.assertRaises(ValueError):
            photos._SafeRedirect().redirect_request(None, None, 302, "", {}, "http://localhost/secrets")

    def test_logo_lookup_is_local_exact_and_never_first_api_hit(self):
        api = unittest.mock.Mock(return_value=[{"team": {"name": "Arsenal Women", "logo": LOGO2}}])
        with patch.object(photos, "_LOGOS", {photos._norm("Arsenal"): LOGO}):
            self.assertEqual(photos.team_logo("Arsenal", api), LOGO)
            self.assertIsNone(photos.team_logo("Arsena", api))
            api.assert_not_called()
            self.assertIsNone(photos.team_logo("Arsena", api, allow_api=True))


if __name__ == "__main__":
    unittest.main()
