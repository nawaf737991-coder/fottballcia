"""Offline news publisher integration for the owner's 2 Dec photo-first policy.

The former navy-only expectation is obsolete: drafts/live must select the same
verified topical photo and only use navy after documented failed attempts.
"""
from contextlib import ExitStack
from datetime import datetime
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import photos
import seo_poster as sp

NOW = datetime(2026, 12, 2, 2, 9, tzinfo=ZoneInfo("Asia/Riyadh"))


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def image_fixture():
    data = io.BytesIO()
    Image.new("RGB", (800, 1000), "#b5a5a0").save(data, "JPEG")
    return {"bytes": data.getvalue(), "credit": "Original Photographer", "license": "CC BY-SA 4.0",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
            "page": "https://commons.wikimedia.org/wiki/File:Salah.jpg",
            "image_url": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Salah.jpg",
            "subject": "Mohamed Salah", "kind": "person", "verified": True,
            "file_title": "File:Mohamed Salah Liverpool 2026.jpg",
            "source_description": "Mohamed Salah in Liverpool kit at Anfield"}


class NewsPhotoIntegration(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.object(sp, "ROOT", self.tmp))
        self.stack.enter_context(patch.object(sp, "datetime", Clock))
        for obj, name in ((photos.urllib.request, "urlopen"),
                          (photos.urllib.request.OpenerDirector, "open"),
                          (sp.sb, "football"), (sp.sb, "blogger"), (sp.sb, "publish")):
            self.stack.enter_context(patch.object(obj, name, side_effect=AssertionError("Forbidden live call: " + name)))
        self.wiki = self.stack.enter_context(patch.object(photos, "wiki_photo", return_value=image_fixture()))
        self.stack.enter_context(patch.object(photos, "team_logo", return_value=None))
        self.stack.enter_context(patch.object(photos, "logo_bytes", return_value=None))
        self.navy = self.stack.enter_context(patch.object(sp, "make_cover", return_value=sp.IMG_BASE + "fallback-navy-v1.jpg"))
        self.stack.enter_context(patch.object(sp, "related_links", return_value=""))
        self.text = " ".join(["تفاصيل مؤكدة عن تصريح اللاعب وتطورات فريقه وفق المصدر الأصلي"] * 75)
        self.data = {"title": "محمد صلاح يوضح موقفه من تطورات فريقه", "intro": self.text,
                     "category": "statement", "article_type": "news", "talk_today": "نعم",
                     "confirmed": "نعم", "important": "نعم", "description": "تفاصيل تصريح محمد صلاح",
                     "sections": [{"heading": "موقف اللاعب", "paragraphs": [self.text]}],
                     "photo_subject_en": "Mohamed Salah", "teams_en": ["Liverpool"], "teams_ar": ["ليفربول"],
                     "competition_en": "Premier League", "tags": ["ليفربول"]}

    def run_news(self, draft):
        counts = {"rep": 0, "pub": 0, "draft": 0}
        state = {"reports": [], "news": []}
        seen = set()
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sp.os.environ, {"FORCE_URLS": "", "MAX_NEWS": "1", "DAILY_DRAFTS": "3" if draft else "0", "DAILY_LIVE_TOTAL": "7"}))
            stack.enter_context(patch.object(sp.Q, "day_counts", return_value=counts))
            stack.enter_context(patch.object(sp.Q, "spread_allowed", return_value=7))
            stack.enter_context(patch.object(sp, "_pending_important", return_value=0))
            stack.enter_context(patch.object(sp, "_collect", return_value=[(3, "https://source.invalid/football/news", "key", "Salah statement", "source")]))
            stack.enter_context(patch.object(sp.Q, "site_titles", return_value=[]))
            stack.enter_context(patch.object(sp, "source_text", return_value=self.text))
            stack.enter_context(patch.object(sp.sb, "claude", return_value=json.dumps(self.data)))
            stack.enter_context(patch.object(sp.Q, "proofread", side_effect=lambda data: data))
            stack.enter_context(patch.object(sp.Q, "bad_title", return_value=False))
            stack.enter_context(patch.object(sp.Q, "is_women", return_value=False))
            stack.enter_context(patch.object(sp.Q, "dup_site", return_value=False))
            stack.enter_context(patch.object(sp, "ai_dup", return_value=False))
            publish = stack.enter_context(patch.object(sp, "publish"))
            sp._news_loop(seen, state)
            publish.assert_called_once()
            self.assertIs(publish.call_args.kwargs["draft"], draft)
            self.assertEqual(seen, {"key"})
            self.assertEqual(counts["draft" if draft else "pub"], 1)
            return publish.call_args.args[1]

    def test_draft_and_live_use_identical_verified_photo_markup_and_schema(self):
        draft = self.run_news(True)
        live = self.run_news(False)
        self.assertEqual(draft, live)
        self.assertIn('data-cover="photo-v1"', draft)
        self.assertIn('data-photo-policy="photo-v1"', draft)
        self.assertEqual(draft.count('data-ph="1"'), 1)
        self.assertIn("Original Photographer", draft)
        self.assertIn("صورة توضيحية", draft)
        self.assertIn("https://creativecommons.org/licenses/by-sa/4.0/", draft)
        self.assertIn("https://source.invalid/football/news", draft)
        self.assertIn("تفاصيل مؤكدة عن تصريح اللاعب", draft)
        schema = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', draft).group(1))
        self.assertEqual(schema["@type"], "NewsArticle")
        self.assertIn("-photo-v1-", schema["image"][0])
        self.assertEqual(schema["author"]["name"], sp.SITE_NAME)
        self.assertEqual(schema["datePublished"], "2026-12-02T02:09:00+03:00")
        self.assertTrue(list((Path(self.tmp) / "img").rglob("*.photo.json")))
        self.navy.assert_not_called()
        self.assertEqual([c.args[0] for c in self.wiki.call_args_list], ["Mohamed Salah", "Mohamed Salah"])

    def test_failed_photo_lookup_still_publishes_honest_article_with_navy(self):
        self.wiki.side_effect = OSError("simulated provider outage")
        body = self.run_news(False)
        self.assertIn('data-cover="navy-v1"', body)
        self.assertIn('data-photo-policy="photo-v1"', body)
        self.assertIn("lookup-or-render-failed:OSError", body)
        self.assertNotIn("Original Photographer", body)
        self.assertNotIn("CC BY-SA", body)
        self.assertEqual([c.args[0] for c in self.wiki.call_args_list], ["Mohamed Salah", "Liverpool", "Premier League"])
        self.navy.assert_called_once()

    def test_proofreader_cannot_change_english_photo_identities(self):
        with patch.object(sp.Q, "proofread", return_value={"intro": "نص مدقق"}) as proofread:
            result = sp.proofread_article({"intro": "نص", "competition_en": "Premier League", "venue_en": "Anfield",
                                           "teams_en": ["Liverpool"], "photo_subject_en": "Mohamed Salah"})
        self.assertEqual(proofread.call_args.args[0], {"intro": "نص"})
        self.assertEqual(result["competition_en"], "Premier League")
        self.assertEqual(result["photo_subject_en"], "Mohamed Salah")


if __name__ == "__main__":
    unittest.main()
