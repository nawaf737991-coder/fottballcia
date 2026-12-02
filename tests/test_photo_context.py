"""Permanent article kit-context regression tests; no network or publication."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import article_photo as ap
import photos
from photo_context import person_context, photo_matches_context, team_identity


def raster():
    out = io.BytesIO()
    Image.new("RGB", (600, 400), "navy").save(out, "JPEG")
    return out.getvalue()


def photo(subject="Raphinha", kind="person", title="File:Raphinha Brazil.jpg", description=""):
    return {"bytes": raster(), "verified": True, "subject": subject, "kind": kind,
            "credit": "Photographer", "license": "CC BY-SA 4.0",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
            "page": "https://commons.wikimedia.org/wiki/File:Photo.jpg",
            "image_url": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Photo.jpg",
            "file_title": title, "source_description": description}


def fixture():
    return {"teams": {"home": {"id": 1, "name": "FC Barcelona"},
                      "away": {"id": 2, "name": "Real Madrid"}},
            "events": [{"type": "Goal", "player": {"name": "Raphinha"}, "team": {"id": 1}}],
            "fixture": {"venue": {"name": "Camp Nou"}}}


class ContextTests(unittest.TestCase):
    def matches(self, title, teams, description=""):
        return photo_matches_context(photo(title=title, description=description), person_context({"teams_en": teams}))

    def test_barcelona_brazil_wrong_shirt(self):
        self.assertFalse(self.matches("File:Raphinha Brazil 2024.jpg", ["Barcelona"]))

    def test_barca_alias_correct_shirt(self):
        self.assertTrue(self.matches("File:Raphinha FC Barcelona 2024.jpg", ["Barça"]))

    def test_archival_disclaimer_never_excuses_wrong_kit(self):
        self.assertFalse(self.matches("File:Raphinha Brazil.jpg", ["FCBarcelona"], "Archival illustrative photograph, not the current event."))

    def test_other_clubs_sharing_name_are_not_source_aliases(self):
        self.assertFalse(self.matches("File:Player Newcastle Jets.jpg", ["Newcastle"]))
        self.assertFalse(self.matches("File:Player Barcelona SC.jpg", ["Barcelona"]))

    def test_mixed_club_country_is_ambiguous(self):
        self.assertFalse(self.matches("File:Raphinha Barcelona Brazil.jpg", ["FC Barcelona"]))

    def test_description_can_supply_positive_evidence(self):
        self.assertTrue(self.matches("File:Raphinha 2024.jpg", ["Barcelona"], "Raphinha wearing the FC Barcelona kit."))

    def test_article_data_is_not_source_evidence(self):
        self.assertFalse(self.matches("File:Raphinha 2024.jpg", ["Barcelona"]))

    def test_description_can_contradict_title(self):
        self.assertFalse(self.matches("File:Raphinha Barcelona.jpg", ["Barcelona"], "Playing for Brazil."))

    def test_mac_allister_argentina_not_liverpool(self):
        self.assertFalse(self.matches("File:Alexis Mac Allister Argentina.jpg", ["Liverpool"]))

    def test_mac_allister_liverpool_allowed(self):
        self.assertTrue(self.matches("File:Alexis Mac Allister Liverpool FC.jpg", ["Liverpool F.C."]))

    def test_bono_morocco_not_hilal_injury(self):
        self.assertFalse(self.matches("File:Bono Morocco.jpg", ["Al-Hilal"]))

    def test_hilal_not_saudi_national(self):
        self.assertFalse(self.matches("File:Player Saudi Arabia.jpg", ["Al Hilal SFC"]))

    def test_nassr_not_hilal(self):
        self.assertFalse(self.matches("File:Player Al Nassr FC.jpg", ["Al-Hilal"]))

    def test_summerville_leeds_not_west_ham(self):
        self.assertFalse(self.matches("File:Crysencio Summerville Leeds United.jpg", ["West Ham United"]))

    def test_real_and_man_united_aliases(self):
        self.assertTrue(self.matches("File:Player Real Madrid CF.jpg", ["Real Madrid"]))
        self.assertTrue(self.matches("File:Player Manchester United.jpg", ["ManU"]))

    def test_exact_team_identity_not_substring(self):
        for unknown in ("Newcastle Jets", "Manchester United Women", "Liverpool Montevideo", "Brazilian", "Saudi", "Real"):
            self.assertIsNone(team_identity(unknown), unknown)
        self.assertEqual(team_identity("Newcastle United F.C."), "newcastle")

    def test_unknown_context_fails_closed(self):
        self.assertFalse(self.matches("File:Player Liverpool.jpg", []))
        self.assertFalse(self.matches("File:Player Liverpool.jpg", ["Unknown FC"]))

    def test_neutral_article_does_not_invent_club(self):
        self.assertFalse(person_context({"photo_subject_en": "Bono", "title": "International award"}))

    def test_full_fixture_overrides_news_fields(self):
        self.assertEqual(person_context({"teams_en": ["Brazil"]}, fixture(), "Raphinha"), {"barcelona"})

    def test_fixture_player_not_opponent_kit(self):
        context = person_context({}, fixture(), "Raphinha")
        self.assertTrue(photo_matches_context(photo(title="File:Raphinha FC Barcelona.jpg"), context))
        self.assertFalse(photo_matches_context(photo(title="File:Raphinha Real Madrid.jpg"), context))

    def test_fixture_lineup_narrows_exact_team(self):
        f = fixture()
        f["events"] = []
        f["lineups"] = [{"team": {"name": "Real Madrid"}, "startXI": [{"player": {"name": "Player"}}]}]
        self.assertEqual(person_context({}, f, "Player"), {"real-madrid"})

    def test_no_team_id_guess(self):
        f = fixture()
        f["teams"]["home"] = {"id": 1, "name": "Unlisted Club"}
        self.assertFalse(person_context({}, f, "Raphinha"))

    def test_explicit_unresolved_event_team_fails_closed(self):
        f = fixture()
        f["events"][0]["team"] = {"id": 99999}
        self.assertFalse(person_context({}, f, "Raphinha"))

    def test_non_person_club_stadium_context_unaffected(self):
        for kind in ("club", "venue", "competition"):
            self.assertTrue(photo_matches_context(photo(kind=kind), frozenset()))


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.net = patch.object(photos, "_get", side_effect=AssertionError("No real network"))
        self.net.start()
        self.addCleanup(self.net.stop)

    def select(self, data, lookup, fixture_data=None):
        with patch.object(photos, "wiki_photo", side_effect=lookup) as wiki, \
             patch.object(photos, "team_logo", return_value=None), \
             patch.object(photos, "logo_bytes", return_value=None):
            result = ap.select_image(data, "context-photo-v1.jpg", root=self.tmp.name,
                                     image_base="https://site/img/", navy_fallback=lambda: "navy-v1.jpg",
                                     fixture=fixture_data)
        return result, wiki

    def test_wrong_shirt_then_club_photo(self):
        def lookup(subject, **kw):
            return photo() if kw["expected_kind"] == "person" else photo(subject, "club")
        (image, _), wiki = self.select({"photo_subject_en": "Raphinha", "teams_en": ["Barcelona"]}, lookup)
        self.assertEqual(image.photo_metadata["subject_kind"], "club")
        self.assertEqual(wiki.call_args_list[0].kwargs["context"], {"barcelona"})

    def test_valid_context_keeps_person_first(self):
        (image, _), wiki = self.select({"photo_subject_en": "Raphinha", "teams_en": ["Barcelona"]},
                                      lambda *a, **k: photo(title="File:Raphinha FC Barcelona.jpg"))
        self.assertEqual(image.photo_metadata["subject_kind"], "person")
        self.assertEqual(wiki.call_count, 1)

    def test_unknown_context_skips_person_and_uses_navy(self):
        (image, credit), wiki = self.select({"photo_subject_en": "Raphinha"}, lambda *a, **k: photo())
        wiki.assert_not_called()
        self.assertEqual(image.photo_metadata["kind"], "navy")
        self.assertEqual(credit, "")

    def test_wrong_shirt_keeps_actual_logo_fallback(self):
        with patch.object(photos, "wiki_photo", return_value=photo()), \
             patch.object(photos, "team_logo", return_value="https://media.api-sports.io/football/teams/40.png"), \
             patch.object(photos, "logo_bytes", return_value=raster()):
            image, _ = ap.select_image({"photo_subject_en": "Raphinha", "teams_en": ["Barcelona"]},
                                       "logos-photo-v1.jpg", root=self.tmp.name, image_base="/img/",
                                       navy_fallback=lambda: "navy-v1.jpg")
        self.assertEqual(image.photo_metadata["kind"], "teams")

    def test_fixture_star_absent_from_source_not_invented(self):
        topics, _ = ap.candidates({"star_en": "Lionel Messi", "photo_subject_en": "Bono"}, fixture())
        self.assertEqual([n for k, n, _ in topics if k == "person"], ["Raphinha"])

    def test_optional_wiki_context_checks_linked_files_and_default_unchanged(self):
        page = {"title": "Raphinha", "ns": 0, "pageimage": "Raphinha Brazil.jpg",
                "images": [{"title": "File:Raphinha FC Barcelona.jpg"}]}
        def commons(fname, subject, kind, min_w, record):
            return photo(title="File:" + fname)
        with patch.object(photos, "_api", return_value={"query": {"pages": [page]}}), \
             patch.object(photos, "_subject_ok", return_value=True), \
             patch.object(photos, "_commons_photo", side_effect=commons) as source:
            selected = photos.wiki_photo("Raphinha", context={"barcelona"})
            self.assertEqual(selected["file_title"], "File:Raphinha FC Barcelona.jpg")
            self.assertEqual(source.call_count, 2)
            # Independent neutral/manual award pipeline is intentionally unchanged.
            self.assertEqual(photos.wiki_photo("Raphinha")["file_title"], "File:Raphinha Brazil.jpg")

    def test_commons_description_exposed_safely_without_added_api(self):
        p = photo()
        metadata = {"LicenseShortName": {"value": p["license"]}, "LicenseUrl": {"value": p["license_url"]},
                    "Artist": {"value": "Photographer"},
                    "ImageDescription": {"value": "<p>Raphinha &amp; FC Barcelona</p>"}}
        payload = {"query": {"pages": [{"title": "File:Photo.jpg", "imageinfo": [{
            "url": p["image_url"], "descriptionurl": p["page"], "width": 600, "height": 400,
            "mime": "image/jpeg", "extmetadata": metadata}]}]}}
        with patch.object(photos, "_api", return_value=payload) as api, patch.object(photos, "_get", return_value=raster()):
            selected = photos._commons_photo("Photo.jpg", "Raphinha", "person", 300, {})
        self.assertEqual(selected["source_description"], "Raphinha & FC Barcelona")
        self.assertEqual(selected["file_title"], "File:Photo.jpg")
        api.assert_called_once()


if __name__ == "__main__":
    unittest.main()
