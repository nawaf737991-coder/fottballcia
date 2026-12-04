"""Offline photo-first integration under the Dec-3 draft-only policy.

Both legacy draft flags select the same verified topical photo. A fallback
graphic remains available to media helpers but is not a licensed new article.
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
from test_report_policy import fixture_words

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


def news_fixture():
    quotes = ["أكد النادي في بيانه الرسمي استمرار العمل مع المدرب الحالي دون تعديل الجهاز الفني.",
              "شرح المدرب في المؤتمر الصحفي أن القائمة الحالية ستبقى أساس العمل في المرحلة المقبلة.",
              "ذكر البيان أن مراجعة الخيارات الرياضية ستجري داخل النادي ولا تتضمن إعلان تعاقدات جديدة.",
              "أوضح المتحدث أن القرارات الفنية ستخضع لتقييم الجهاز المختص قبل عرض أي خطوات لاحقة."]
    source = '\n'.join(quotes) + '\n' + fixture_words(220, 1500)
    extracted = {'blocked': False, 'angle': 'حدود القرار الفني',
                 'facts': [{'statement': q, 'evidence': q} for q in quotes]}
    data = {"title": "محمد صلاح يوضح موقفه من تطورات فريقه", "intro": 'تفاصيل مؤكدة عن تصريح اللاعب ' + fixture_words(80),
            "category": "statement", "article_type": "news", "talk_today": "نعم",
            "confirmed": "نعم", "important": "نعم", "description": "تفاصيل تصريح محمد صلاح",
            "analysis_question": "ما حدود القرار؟", "reader_benefit": "التمييز بين الوقائع والتفسير",
            "sections": [{"heading": "موقف اللاعب", "kind": "facts", "source_ids": ["F1"], "paragraphs": [fixture_words(80, 100)]},
                         {"heading": "قراءة القرار", "kind": "analysis", "source_ids": ["F1", "F2"], "paragraphs": [fixture_words(180, 300)]},
                         {"heading": "حدود الاستنتاج", "kind": "analysis", "source_ids": ["F3", "F4"], "paragraphs": [fixture_words(190, 600)]}],
            "conclusion": fixture_words(90, 1000),
            "photo_subject_en": "Mohamed Salah", "teams_en": ["Liverpool"], "teams_ar": ["ليفربول"],
            "competition_en": "Premier League", "tags": ["ليفربول", "الدوري الإنجليزي", "محمد صلاح"]}
    return source, extracted, data


class NewsPhotoIntegration(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.object(sp, "ROOT", self.tmp))
        self.stack.enter_context(patch.object(sp, "datetime", Clock))
        self.stack.enter_context(patch.object(sp, "supplement_feeds", return_value={
            "candidates": [], "source_text": {}, "health": {"status": "offline_fixture"}}))
        for obj, name in ((photos.urllib.request, "urlopen"),
                          (photos.urllib.request.OpenerDirector, "open"),
                          (sp.sb, "football"), (sp.sb, "blogger"), (sp.sb, "publish")):
            self.stack.enter_context(patch.object(obj, name, side_effect=AssertionError("Forbidden live call: " + name)))
        self.wiki = self.stack.enter_context(patch.object(photos, "wiki_photo", return_value=image_fixture()))
        self.stack.enter_context(patch.object(photos, "team_logo", return_value=None))
        self.stack.enter_context(patch.object(photos, "logo_bytes", return_value=None))
        self.navy = self.stack.enter_context(patch.object(sp, "make_cover", return_value=sp.IMG_BASE + "fallback-navy-v1.jpg"))
        self.stack.enter_context(patch.object(sp, "related_links", return_value=""))
        self.stack.enter_context(patch.object(sp.sb, 'editorial_budget', return_value={'remaining': 3}))
        self.text, self.extracted, self.data = news_fixture()

    def run_news(self, draft, *, expect_insert=True):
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
            stack.enter_context(patch.object(sp.sb, "claude", side_effect=[json.dumps(self.extracted), json.dumps(self.data)]))
            stack.enter_context(patch.object(sp.Q, "proofread", side_effect=lambda data: data))
            stack.enter_context(patch.object(sp.Q, "bad_title", return_value=False))
            stack.enter_context(patch.object(sp.Q, "is_women", return_value=False))
            stack.enter_context(patch.object(sp.Q, "dup_site", return_value=False))
            stack.enter_context(patch.object(sp, "ai_dup", return_value=False))
            publish = stack.enter_context(patch.object(sp, "publish", return_value={"id": "offline-draft", "status": "DRAFT"}))
            sp._news_loop(seen, state)
            if not expect_insert:
                publish.assert_not_called()
                self.assertEqual(seen, set())
                self.assertEqual(counts, {'rep': 0, 'pub': 0, 'draft': 0})
                return None
            publish.assert_called_once()
            self.assertIs(publish.call_args.kwargs["draft"], True)
            self.assertEqual(seen, {"key"})
            self.assertEqual(counts, {'rep': 0, 'pub': 0, 'draft': 1})
            return publish.call_args.args[1]

    def test_legacy_draft_flags_use_identical_verified_photo_and_only_create_drafts(self):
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

    def test_failed_photo_lookup_holds_new_article_after_documented_fallback_attempts(self):
        self.wiki.side_effect = OSError("simulated provider outage")
        self.assertIsNone(self.run_news(False, expect_insert=False))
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
