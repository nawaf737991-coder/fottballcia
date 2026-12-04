"""Approved article-cover routes: local JPEG fixtures and mocks, never publishing.

The real renderer's browser entry point is never called. Network, photo lookup,
model, API, and publisher boundaries fail loudly unless explicitly mocked.
"""
import copy
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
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
import article_cover
import match_pages as mp
import photo_backfill as backfill
import photos
import seo_poster as sp
from test_report_policy import report_fixture_data
from test_news_cover_integration import news_fixture


RUH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2026, 12, 2, 0, 30, tzinfo=RUH)
VERSION = "navy-v1"


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def local_jpeg(path, title, **kwargs):
    """A deliberately unstyled local fixture, not a production design/render."""
    Image.new("RGB", (1200, 675), "#102542").save(path, format="JPEG")
    return str(path)


def fixture(status="NS"):
    return {
        "fixture": {
            "id": 990001,
            "date": (NOW + timedelta(hours=18)).isoformat(),
            "status": {"short": status},
            "venue": {"name": "Stadium", "city": "City"},
        },
        "league": {"id": 39, "name": "Premier League", "season": 2026,
                   "round": "Regular Season - 14"},
        "teams": {
            "home": {"id": 40, "name": "Liverpool", "logo": "https://forbidden.invalid/home.png"},
            "away": {"id": 42, "name": "Arsenal", "logo": "https://forbidden.invalid/away.png"},
        },
        "goals": {"home": 2 if status == "FT" else None, "away": 1 if status == "FT" else None},
        "score": {"halftime": {"home": 1, "away": 0}},
        "events": [],
    }


class LocalOnlyTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.object(sp, "ROOT", self.directory))
        self.stack.enter_context(patch.object(sp, "datetime", Clock))
        self.stack.enter_context(patch.object(mp, "datetime", Clock))
        self.stack.enter_context(patch.object(sp.sb, 'editorial_budget', return_value={'remaining': 3}))
        for owner, name in (
            (sp.urllib.request, "urlopen"), (sp.sb, "football"),
            (sp.sb, "blogger"), (sp.sb, "claude"), (sp, "publish"),
            (photos, "wiki_photo"), (photos, "team_logo"),
            (article_cover, "render_cover"),
        ):
            self.stack.enter_context(patch.object(
                owner, name, side_effect=AssertionError(f"Unexpected external boundary: {name}")
            ))
        self.stack.enter_context(patch.object(sp, "related_links", return_value=""))


class GatewayTests(LocalOnlyTests):
    def test_image_name_is_versioned_on_the_riyadh_publication_calendar(self):
        self.assertEqual(NOW.astimezone(timezone.utc).date().isoformat(), "2026-12-01")
        name = sp.article_image_name("a football headline", "key")
        self.assertRegex(name, r"^2026/12/a-football-headline-navy-v1-[a-f0-9]{6}\.jpg$")
        self.assertEqual(name, sp.article_image_name("a football headline", "key"))
        with patch.object(article_cover, "TEMPLATE_VERSION", "navy-v2"):
            self.assertNotEqual(name, sp.article_image_name("a football headline", "key"))
            self.assertIn("-navy-v2-", sp.article_image_name("a football headline", "key"))

    def test_shared_tiktok_artifact_names_stay_unchanged(self):
        legacy = sp.image_name("a football headline", "tk123")
        self.assertRegex(legacy, r"^2026/12/a-football-headline-[a-f0-9]{6}\.jpg$")
        with patch.object(article_cover, "TEMPLATE_VERSION", "navy-v2"):
            self.assertEqual(sp.image_name("a football headline", "tk123"), legacy)

    def test_every_legacy_kind_uses_only_the_approved_renderer(self):
        for kind in ("news", "match", "photo", "teams", "unknown"):
            with self.subTest(kind=kind), patch.object(
                article_cover, "render_cover", side_effect=local_jpeg
            ) as render:
                name = sp.article_image_name(kind, kind)
                url = sp.make_cover(
                    kind, name, title="خبر النادي", kicker="الدوري الإنجليزي",
                    date_text="2026-12-02", photo_bytes=b"must not be used",
                    home_logo="https://forbidden.invalid/logo.png", away_logo="away.png",
                    score={"home_goals": 2}, credit="must not be used",
                )
                render.assert_called_once()
                self.assertEqual(render.call_args.args[1], "خبر النادي")
                self.assertEqual(render.call_args.kwargs, {
                    "competition": "الدوري الإنجليزي",
                    "category": "نتيجة مباراة" if kind == "match" else "خبر",
                    "date_text": "2026-12-02",
                })
                self.assertEqual(url, sp.IMG_BASE + name)
                with Image.open(Path(self.directory) / "img" / name) as image:
                    self.assertEqual((image.format, image.size), ("JPEG", (1200, 675)))
                self.assertFalse(list((Path(self.directory) / "img").rglob(".article-cover-*")))

    def test_legacy_league_and_kicker_are_normalized_without_fake_urgency(self):
        with patch.object(article_cover, "render_cover", side_effect=local_jpeg) as render:
            url = sp.make_cover(
                "news", "2026/12/legacy.jpg", title="لماذا تغير أداء الفريق؟",
                league="دوري أبطال أوروبا", kicker="أخبار مهمة", date_text="",
            )
        self.assertTrue(url.endswith("legacy-navy-v1.jpg"))
        self.assertEqual(render.call_args.kwargs, {
            "competition": "دوري أبطال أوروبا", "category": "تحليل", "date_text": "2026-12-02",
        })

    def test_legacy_stale_or_incomplete_dates_cannot_replace_publication_day(self):
        for date_text in ("", "2026-11-30", "الأربعاء 2 ديسمبر"):
            with self.subTest(date_text=date_text), patch.object(
                article_cover, "render_cover", side_effect=local_jpeg
            ) as render:
                sp.make_cover("teams", "legacy.jpg", title="خبر النادي", date_text=date_text)
            self.assertEqual(render.call_args.kwargs["date_text"], "2026-12-02")

    def test_renderer_failure_never_returns_an_empty_url_or_a_stale_file(self):
        name = sp.image_name("old", "old")
        target = Path(self.directory) / "img" / name
        target.parent.mkdir(parents=True)
        Image.new("RGB", (1200, 675), "green").save(target, format="JPEG")
        original = target.read_bytes()
        for error in (RuntimeError("render failed"), article_cover.CoverError("render failed")):
            with self.subTest(error=type(error).__name__), patch.object(
                article_cover, "render_cover", side_effect=error
            ):
                with self.assertRaises(article_cover.CoverError):
                    sp.make_cover("photo", name, title="خبر جديد")
            self.assertEqual(target.read_bytes(), original)

    def test_noop_render_cannot_reuse_an_existing_valid_jpeg(self):
        name = sp.image_name("old", "old")
        target = Path(self.directory) / "img" / name
        target.parent.mkdir(parents=True)
        local_jpeg(target, "old")
        with patch.object(article_cover, "render_cover", return_value=str(target)):
            with self.assertRaises(article_cover.CoverError):
                sp.make_cover("news", name, title="خبر جديد")

    def test_invalid_missing_wrong_size_or_non_jpeg_output_fails_closed(self):
        def invalid(path, title, **kwargs):
            Path(path).write_bytes(b"not an image")

        def wrong_size(path, title, **kwargs):
            Image.new("RGB", (600, 338)).save(path, format="JPEG")

        def png(path, title, **kwargs):
            Image.new("RGB", (1200, 675)).save(path, format="PNG")

        def truncated(path, title, **kwargs):
            local_jpeg(path, title)
            Path(path).write_bytes(Path(path).read_bytes()[:-200])

        for renderer in (invalid, wrong_size, png, truncated, lambda *a, **k: None):
            with self.subTest(renderer=renderer.__name__), patch.object(
                article_cover, "render_cover", side_effect=renderer
            ):
                name = sp.image_name("invalid", "invalid")
                with self.assertRaises(article_cover.CoverError):
                    sp.make_cover("news", name, title="خبر جديد")
                self.assertFalse((Path(self.directory) / "img" / name).exists())


class EditorialRoutingTests(LocalOnlyTests):
    def test_news_attempts_player_and_teams_before_navy_fallback(self):
        data = {
            "photo_subject_en": "Mohamed Salah", "teams_en": ["Liverpool", "Arsenal"],
            "teams_ar": ["ليفربول", "أرسنال"], "important": "نعم",
        }
        with patch.object(sp, "make_cover", return_value="mock-image.jpg") as make, \
                patch.object(photos, "wiki_photo", return_value=None) as wiki, \
                patch.object(photos, "team_logo", return_value=None) as logos:
            image, credit = sp.news_image(
                data, "headline", "key", "صلاح يوضح موقفه", ["أخبار مهمة", "محمد صلاح", "الدوري الإنجليزي"]
            )
        self.assertEqual((image, credit), ("mock-image.jpg", ""))
        self.assertEqual(sp.LAST_IMAGE_KIND, "navy")
        self.assertEqual([call.args[0] for call in wiki.call_args_list], ["Mohamed Salah", "Liverpool", "Arsenal"])
        self.assertEqual([call.args[0] for call in logos.call_args_list], ["Liverpool", "Arsenal"])
        self.assertEqual(image.photo_metadata["policy"], "photo-v1")
        self.assertEqual(make.call_args.kwargs, {
            "title": "صلاح يوضح موقفه", "competition": "الدوري الإنجليزي",
            "category": "خبر", "date_text": "2026-12-02",
        })

    def test_report_always_has_result_category_and_current_publication_date(self):
        old = fixture("FT")
        old["fixture"]["date"] = "2026-11-30T23:00:00+03:00"
        data = {"star_en": "Mohamed Salah", "venue_en": "Anfield"}
        with patch.object(sp, "make_cover", return_value="mock-image.jpg") as make:
            result = sp.match_image(
                data, "report", 1, "لماذا فاز ليفربول؟", "الدوري الإنجليزي", old, "ليفربول", "أرسنال"
            )
        self.assertEqual(result, ("mock-image.jpg", ""))
        self.assertEqual(make.call_args.kwargs, {
            "title": "لماذا فاز ليفربول؟", "competition": "الدوري الإنجليزي",
            "category": "نتيجة مباراة", "date_text": "2026-12-02",
        })

    def test_empty_mocked_gateway_is_also_rejected_by_news_and_report_helpers(self):
        with patch.object(sp, "make_cover", return_value=""):
            with self.assertRaises(RuntimeError):
                sp.news_image({}, "news", "key", "خبر النادي", [])
            with self.assertRaises(RuntimeError):
                sp.match_image({}, "report", 1, "فوز النادي", "الدوري الإنجليزي", {}, "أ", "ب")

    def test_category_classification_is_explicit_not_an_importance_guess(self):
        cases = [
            ("النادي يعلن إصابة لاعبه", ["أخبار مهمة"], "خبر"),
            ("تصريح جديد لمحمد صلاح", ["محمد صلاح"], "خبر"),
            ("برشلونة يقترب من ضم مهاجم", [], "انتقالات"),
            ("النادي يعلن صفقة جديدة", [], "انتقالات"),
            ("تقارير عن انتقال اللاعب", [], "انتقالات"),
            ("لماذا تراجع أداء الفريق؟", [], "تحليل"),
            ("كيف تغير أداء الفريق", [], "تحليل"),
            ("قراءة فنية في أداء الفريق", [], "تحليل"),
            ("أداء الفريق في البطولة", ["تحليل"], "تحليل"),
            ("عاجل: النادي يعلن قراره", [], "خبر عاجل"),
            ("النادي يعلن قراره", ["خبر عاجل"], "خبر عاجل"),
            ("النادي يستعد للمباراة", [], "خبر"),
        ]
        for title, labels, expected in cases:
            with self.subTest(title=title, labels=labels):
                self.assertEqual(sp.cover_category(title, labels), expected)
        self.assertEqual(sp.cover_category("خبر مهم", category="important"), "خبر")

    def test_competition_is_not_a_generic_label_or_a_person(self):
        cases = [
            (["أخبار", "أخبار مهمة", "محمد صلاح", "الدوري الإنجليزي"], "", "الدوري الإنجليزي"),
            (["محمد صلاح", "أخبار كرة القدم"], "صلاح يتألق", "كرة القدم"),
            (["أخبار مهمة"], "فوز الفريق في دوري أبطال أوروبا", "دوري أبطال أوروبا"),
            ([{"id": 39, "name": "Premier League"}], "", sp.LEAGUES[39]),
            (["كأس الملك"], "", "كأس الملك"),
            (["محمد صلاح", "UEFA Conference League"], "", "UEFA Conference League"),
            (["أخبار Premier League", "أخبار مهمة"], "", "كرة القدم"),
        ]
        for labels, title, expected in cases:
            with self.subTest(labels=labels):
                self.assertEqual(sp.cover_competition(labels, title), expected)


class MarkupAndProtectionTests(LocalOnlyTests):
    def test_new_marker_preserves_image_dimensions_and_newsarticle_schema(self):
        url = sp.IMG_BASE + "2026/12/headline-navy-v1-123456.jpg"
        body = sp.wrap_article("العنوان", "الوصف", url, "<p>المقال كما هو</p>", "أخبار")
        self.assertIn('data-cover="navy-v1"', body)
        self.assertIn('width="1200" height="675"', body)
        self.assertIn("<p>المقال كما هو</p>", body)
        raw = re.search(r'<script type="application/ld\+json">(.*?)</script>', body).group(1)
        schema = json.loads(raw)
        self.assertEqual(schema["@type"], "NewsArticle")
        self.assertEqual(schema["image"], [url])
        self.assertTrue(schema["datePublished"].startswith("2026-12-02T00:30:00+03:00"))

    def test_old_images_are_not_marked_by_query_string_or_hostname(self):
        for url in (
            sp.IMG_BASE + "old-green.jpg", "https://navy-v1.example.test/old.jpg",
            sp.IMG_BASE + "old.jpg?version=navy-v1", sp.IMG_BASE + "notnavy-v1x.jpg",
        ):
            with self.subTest(url=url):
                body = sp.wrap_article("عنوان", "وصف", url, "body", "أخبار")
                self.assertNotIn("data-cover=", body)

    def test_hide_cover_preserves_protection_and_other_attributes(self):
        body = ('<div class="post-cover" data-cover="navy-v1" data-other="keep" '
                'style="margin:0 0 16px"><img src="cover-navy-v1.jpg"/></div><p>unchanged</p>')
        hidden = mp.hide_cover(body)
        for value in ('data-cover="navy-v1"', 'data-other="keep"', 'data-ph="1"',
                      "margin:0 0 16px", "display:none", "<p>unchanged</p>"):
            self.assertIn(value, hidden)
        self.assertEqual(mp.hide_cover(hidden), hidden)
        self.assertEqual(mp.hide_cover("<p>no cover</p>"), "<p>no cover</p>")

    def test_backfill_skips_protected_news_and_forced_reports_before_analysis(self):
        posts = []
        for index, content in enumerate((
            '<div class="post-cover" data-cover="navy-v1"><img src="old.jpg"/></div>',
            "<div class='post-cover' data-cover='navy-v1'><img src='old.jpg'/></div>",
            '<div class="post-cover"><img src="https://example.test/title-navy-v1-123.jpg"/></div>',
        )):
            for report in (False, True):
                posts.append({"id": f"{index}-{report}", "content": content,
                              "labels": ["تقارير المباريات"] if report else ["أخبار كرة القدم"]})
        state = {post["id"]: "photo" for post in posts}
        original = copy.deepcopy(state)
        with patch.object(backfill, "all_posts", return_value=iter(posts)), \
                patch.object(backfill, "load", return_value=state), \
                patch.object(backfill, "save") as save, \
                patch.object(backfill, "FORCE_REPORTS", True), \
                patch.object(backfill, "LIMIT", 0), \
                patch.object(backfill, "ask_subject") as subject, \
                patch.object(backfill, "ask_report") as report, \
                patch.object(backfill, "report_image") as image, \
                patch.object(sp, "news_image") as news, \
                patch.object(backfill.time, "sleep") as sleep:
            backfill.main()
        for boundary in (subject, report, image, news, sleep):
            boundary.assert_not_called()
        self.assertEqual(state, original)
        save.assert_called_once_with(state)


class PublisherBoundaryTests(LocalOnlyTests):
    def prepare_page(self):
        facts = {"home": "Liverpool", "away": "Arsenal", "league": "الدوري الإنجليزي",
                 "venue": "Stadium", "city": "City"}
        paragraph = {"home_ar": "ليفربول", "away_ar": "أرسنال", "description": "مواجهة في الدوري",
                     "paragraph": "فقرة واقعية لا تتغير"}
        self.stack.enter_context(patch.object(mp, "DRY", False))
        self.stack.enter_context(patch.object(mp, "facts_for", return_value=facts))
        self.stack.enter_context(patch.object(mp, "write_paragraph", return_value=paragraph))
        self.stack.enter_context(patch.object(mp.pv, "names", return_value={}))
        self.stack.enter_context(patch.object(mp.schema_ld, "event_ld", return_value=""))
        return {"pages": {}, "styles": {}}, {"reports": [], "news": []}

    def test_pending_page_tries_grounded_photos_then_keeps_hidden_navy_fallback(self):
        pages, state = self.prepare_page()
        match = fixture()

        def published(*args, **kwargs):
            sp._last["post"] = {"id": "mock-post", "url": "https://example.test/mock"}

        with patch.object(article_cover, "render_cover", side_effect=local_jpeg) as render, \
                patch.object(sp.sb, "football", return_value=[copy.deepcopy(match)]) as api, \
                patch.object(sp, "publish", side_effect=published) as publish, \
                patch.object(photos, "wiki_photo", return_value=None) as wiki, \
                patch.object(photos, "team_logo", return_value=None), \
                patch.object(sp, "_last", {}):
            self.assertTrue(mp.create_page(match, {}, pages, state, 0))
        self.assertEqual(render.call_args.kwargs, {
            "competition": "الدوري الإنجليزي", "category": "متابعة مباراة", "date_text": "2026-12-02",
        })
        self.assertEqual([call.args[0] for call in wiki.call_args_list],
                         ["Liverpool", "Arsenal", "Stadium", "Premier League"])
        api.assert_called_once_with("fixtures", id=match["fixture"]["id"])
        body = publish.call_args.args[1]
        self.assertIn('data-cover="navy-v1"', body)
        self.assertIn('data-photo-policy="photo-v1"', body)
        self.assertIn("display:none", body)
        self.assertIn('data-ph="1"', body)
        self.assertNotIn("forbidden.invalid", body)
        self.assertIn("فقرة واقعية لا تتغير", body)

    def test_page_render_failure_prevents_publication_and_state_changes(self):
        pages, state = self.prepare_page()
        original = copy.deepcopy((pages, state))
        with patch.object(article_cover, "render_cover", side_effect=article_cover.CoverError("failed")), \
                patch.object(sp, "publish") as publish:
            with self.assertRaises(article_cover.CoverError):
                mp.create_page(fixture(), {}, pages, state, 0)
        publish.assert_not_called()
        self.assertEqual((pages, state), original)

    def test_report_render_failure_does_not_publish_or_consume_report_quota(self):
        match = fixture("FT")
        data = report_fixture_data()
        state = {"reports": []}
        with patch.object(sp.sb, "football", return_value=[match]), \
                patch.object(sp.sb, "claude", return_value=json.dumps(data)), \
                patch.object(sp.Q, "proofread", side_effect=lambda value: value), \
                patch.object(sp, "match_stats", return_value={}), \
                patch.object(sp, "match_lineups", return_value=[]), \
                patch.object(sp, "match_standings", return_value={}), \
                patch.object(sp, "prematch_link", return_value=""), \
                patch.object(sp, "report_exists", return_value=False), \
                patch.object(article_cover, "render_cover", side_effect=article_cover.CoverError("failed")) as render, \
                patch.object(sp, "publish") as publish:
            sp._reports_loop(state, [match], 1)
        render.assert_called_once()
        publish.assert_not_called()
        self.assertEqual(state["reports"], [])
        self.assertNotIn("report_posts", state)

    def test_news_render_failure_does_not_publish_or_consume_news_quota(self):
        text, extracted, data = news_fixture()
        counts = {"rep": 0, "pub": 0, "draft": 0}
        state = {"reports": [], "news": []}
        seen = set()
        with patch.dict(sp.os.environ, {"FORCE_URLS": "", "MAX_NEWS": "1"}), \
                patch.object(sp.Q, "day_counts", return_value=counts), \
                patch.object(sp, "_pending_important", return_value=0), \
                patch.object(sp, "supplement_feeds", return_value={"candidates": [], "source_text": {}, "health": {"status": "offline_fixture"}}), \
                patch.object(sp, "_collect", return_value=[(3, "https://example.test/football/news", "key", "Salah news", "source")]), \
                patch.object(sp.Q, "site_titles", return_value=[]), \
                patch.object(sp, "source_text", return_value=text), \
                patch.object(sp.sb, "claude", side_effect=[json.dumps(extracted), json.dumps(data)]), \
                patch.object(sp.Q, "proofread", side_effect=lambda value: value), \
                patch.object(sp.Q, "bad_title", return_value=False), \
                patch.object(sp.Q, "is_women", return_value=False), \
                patch.object(sp.Q, "dup_site", return_value=False), \
                patch.object(sp, "ai_dup", return_value=False), \
                patch.object(article_cover, "render_cover", side_effect=article_cover.CoverError("failed")) as render, \
                patch.object(sp, "publish") as publish:
            sp._news_loop(seen, state)
        render.assert_called_once()
        publish.assert_not_called()
        self.assertEqual(counts, {"rep": 0, "pub": 0, "draft": 0})
        self.assertEqual(seen, set())


if __name__ == "__main__":
    unittest.main()
