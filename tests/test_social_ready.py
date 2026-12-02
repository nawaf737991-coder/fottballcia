import copy
import html
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import previews
import social_ready as social

NOW = datetime(2026, 12, 2, 22, 45, tzinfo=timezone.utc)
URL = social.SITE + "/2026/12/hilal-news.html"
COVER = "https://nawaf737991-coder.github.io/fottballcia/img/current-cover.jpg"


def entry(title="إصابة لاعب الهلال وبرنامج التأهيل", slug="hilal-news", age=1, content=None, labels=()):
    return {
        "title": {"$t": title},
        "published": {"$t": (NOW - timedelta(hours=age)).isoformat()},
        "link": [{"rel": "alternate", "href": social.SITE + "/2026/12/" + slug + ".html"}],
        "category": [{"term": x} for x in labels],
        "content": {"$t": content if content is not None else (
            '<div class="post-cover" data-cover="photo-v1"><img src="' + COVER + '" alt="صورة أرشيفية">'
            '<div>حقوق الصورة: اسم المصور</div></div>'
            '<p>أعلن الهلال أن اللاعب سيخضع لبرنامج علاجي وتأهيلي يمتد من أسبوعين إلى ثلاثة أسابيع.</p>'
            '<p>لم يتضمن البيان يومًا محددًا لعودته إلى المشاركة.</p>')},
    }


def feed(*entries):
    return {"feed": {"entry": list(entries)}}


class SocialReadyTests(unittest.TestCase):
    def cards(self, *entries, **kwargs):
        return social.build_cards(feed(*entries), now=NOW, **kwargs)

    def test_success_uses_live_title_editorial_sentences_cover_and_date(self):
        card, = self.cards(entry())
        self.assertEqual(card["url"], URL)
        self.assertEqual(card["image"], COVER)
        self.assertIn("الهلال", card["clubs"])
        self.assertIn("أعلن الهلال", card["variants"][0])
        self.assertNotIn("حقوق الصورة", " ".join(card["variants"]))
        self.assertEqual(len(card["variants"]), 2)
        self.assertTrue(card["question"].endswith("؟"))
        self.assertIn(card["question"], card["variants"][1])
        self.assertIn(card["question"], card["tiktok_caption"])
        section = social.render_section(feed(entry()), now=NOW)
        self.assertIn("منشورات الأندية والأخبار", section)
        self.assertIn("2026-12-03 00:45", section)
        self.assertIn("المصدر: مقال Footballcia", section)

    def test_prioritize_requested_clubs_without_filling_a_quota(self):
        unrelated = entry("خبر عن فريق آخر", "other", age=.1, content="<p>نص خبري عن فريق آخر في بطولة محلية.</p>")
        club = entry(age=50)
        self.assertEqual(self.cards(unrelated, club, limit=1)[0]["url"], URL)
        self.assertEqual(len(self.cards(club)), 1)
        many = [entry("خبر الهلال رقم " + str(i), "news-" + str(i)) for i in range(30)]
        self.assertEqual(len(self.cards(*many)), 24)
        self.assertEqual(self.cards(club, limit=0), [])

    def test_exact_requested_club_list_and_ambiguous_names(self):
        self.assertEqual(len(social.CLUBS), 23)
        for club, aliases in social.CLUBS:
            with self.subTest(club=club):
                self.assertIn(club, social.clubs_in(club))
        for other in ("باير ليفركوزن", "نيوكاسل جتس", "إنتر ميامي", "الاتحاد الإسباني لكرة القدم", "شباب الأهلي", "الأهلي المصري"):
            self.assertEqual(social.clubs_in(other), [], other)
        self.assertEqual(social.clubs_in("إنتر ميلان"), ["إنتر"])

    def test_no_draft_scheduled_future_stale_or_invalid_dates(self):
        entries = [entry("خبر قديم", "old", age=72.01), entry("خبر مستقبلي", "future", age=-.01)]
        for i, status in enumerate(("DRAFT", "SCHEDULED", "DELETED")):
            e = entry("خبر الهلال " + str(i), "status-" + str(i)); e["status"] = status; entries.append(e)
        e = entry(slug="app-draft"); e["app$control"] = {"app$draft": {"$t": "yes"}}; entries.append(e)
        e = entry(slug="draft"); e["draft"] = True; entries.append(e)
        e = entry(slug="bad-date"); e["published"]["$t"] = "not-a-date"; entries.append(e)
        e = entry(slug="naive"); e["published"]["$t"] = "2026-12-02T20:00:00"; entries.append(e)
        self.assertEqual(self.cards(*entries), [])
        self.assertEqual(len(self.cards(entry(age=72))), 1)
        self.assertEqual(len(self.cards(entry(age=0))), 1)

    def test_sort_dates_as_instants_not_offset_strings(self):
        older = entry("خبر الهلال الأقدم", "older", age=3)
        newer = entry("خبر الهلال الأحدث", "newer", age=1)
        older["published"]["$t"] = (NOW - timedelta(hours=3)).astimezone(timezone(timedelta(hours=8))).isoformat()
        cards = self.cards(older, newer)
        self.assertIn("newer.html", cards[0]["url"])

    def test_canonical_url_and_normalized_title_deduplication(self):
        a = entry()
        b = entry("عنوان مختلف لنفس المقال", "unused")
        b["link"][0]["href"] = "http://fottballcia.com/2026/12/hilal-news.html?m=1&utm_source=x#comments"
        c = entry("إِصَابَةُ لاعب الهـلال، وبرنامج التأهيل!!!", "another-url")
        self.assertEqual(len(self.cards(a, b, c)), 1)
        card = self.cards(b)[0]
        self.assertEqual(card["url"], URL)
        for text in card["variants"] + [card["tiktok_caption"]]:
            self.assertEqual(social.URL_RE.findall(text), [URL])

    def test_women_filter_applies_to_title_labels_and_editorial_body(self):
        entries = [entry("أخبار الهلال للسيدات", "women-title"), entry(slug="women-label", labels=("Women's football",)),
                   entry(slug="women-body", content="<p>حقق فريق السيدات فوزًا في البطولة.</p>")]
        self.assertEqual(self.cards(*entries), [])

    def test_credits_navigation_schema_embeds_and_widgets_are_not_facts(self):
        junk = ('<div class="post-cover"><img src="' + COVER + '"><p>سيدات في حقوق الصورة</p></div>'
                '<nav><p>سيدات وخبر مضلل من التنقل</p></nav><aside><p>سيدات</p></aside>'
                '<div class="related-widget"><p>سيدات</p></div><div class="photo-credit"><p>سيدات</p></div>'
                '<script type="application/ld+json">{"text":"سيدات"}</script>'
                '<iframe><p>سيدات</p></iframe><figure><figcaption>سيدات</figcaption></figure>'
                '<p>بقلم: فريق التحرير</p><p><small>المصدر: موقع آخر</small></p>'
                '<p><a href="https://example.com">ترتيب الدوري الإنجليزي ومباريات اليوم</a></p>'
                '<table><tr><td><p>سيدات</p></td></tr></table>'
                '<p>أعلن الهلال برنامجًا علاجيًا للاعب يمتد أسبوعين دون تحديد يوم للعودة.</p>')
        card, = self.cards(entry(content=junk))
        text = " ".join(card["variants"])
        self.assertNotIn("سيدات", text)
        self.assertNotIn("بقلم", text)
        self.assertNotIn("ترتيب الدوري", text)
        self.assertIn("أعلن الهلال", text)
        self.assertEqual(card["image"], COVER)

    def test_plain_text_and_plain_paragraphs_are_supported(self):
        plain = entry(content="أعلن الهلال تفاصيل برنامج تأهيل اللاعب من دون تحديد يوم للعودة.")
        self.assertIn("أعلن الهلال", self.cards(plain)[0]["variants"][0])
        para = entry(content="<p>أعلن الهلال تفاصيل برنامج تأهيل اللاعب من دون تحديد يوم للعودة.</p>")
        self.assertIn("أعلن الهلال", self.cards(para)[0]["variants"][0])

    def test_only_actual_current_cover_not_widget_or_arbitrary_inline_image(self):
        e = entry(content='<div class="widget"><img src="https://example.com/widget.jpg"></div><p>خبر الهلال.</p><img src="https://example.com/inline.jpg">')
        self.assertEqual(self.cards(e)[0]["image"], "")
        fresh_cover = COVER.replace("current-cover", "repaired-cover")
        e = entry(); e["content"]["$t"] = e["content"]["$t"].replace(COVER, fresh_cover)
        section = social.render_section(feed(e), now=NOW)
        self.assertIn(fresh_cover, section)
        self.assertNotIn(COVER, section)

    def test_all_variants_fit_x_weighted_limit_and_are_different(self):
        entries = [entry(), entry("فوز برشلونة على أتلتيكو مدريد", "barca", content="<p>انتهت المباراة بفوز برشلونة بهدفين مقابل هدف واحد.</p>"),
                   entry("بايرن ميونخ " + "خبر طويل 😀 漢字 " * 65, "long", content="<p>نص أطول من المساحة المتاحة " + "حقيقة " * 300 + "</p>")]
        cards = self.cards(*entries)
        for card in cards:
            self.assertEqual(len(card["variants"]), len(set(card["variants"])))
            for text in card["variants"]:
                self.assertLessEqual(social.weighted_length(text), 280)
                self.assertEqual(social.URL_RE.findall(text), [card["url"]])
        self.assertEqual(social.weighted_length("مرحبا https://example.com/" + "x" * 500), 6 + 23)
        self.assertEqual(social.weighted_length("😀漢A"), 5)
        self.assertEqual(social.weighted_length("e\u0301"), 1)
        self.assertEqual(len({c["variants"][0] for c in cards}), len(cards))

    def test_questions_are_topic_grounded_and_no_new_facts_are_invented(self):
        injury = self.cards(entry())[0]
        transfer = self.cards(entry("تقارير: ليفربول يناقش عقد لاعب الوسط", "transfer", content="<p>ذكرت تقارير أن المناقشات مستمرة من دون اتفاق نهائي.</p>"))[0]
        award = self.cards(entry("بونو أفضل حارس في أفريقيا", "award", content="<p>توج حارس الهلال بالجائزة للمرة الثالثة وفق بيان الاتحاد.</p>"))[0]
        self.assertNotEqual(injury["question"], transfer["question"])
        self.assertNotEqual(transfer["question"], award["question"])
        self.assertIn("تقارير:", transfer["variants"][0])
        self.assertNotIn("اتفاق نهائي مؤكد", transfer["variants"][0])
        for card in (injury, transfer, award):
            text = " ".join(card["variants"]) + card["tiktok_caption"]
            for claim in ("تم النشر", "نشرنا تلقائيًا", "شاهد الفيديو", "فيديو جاهز", "تم توليد", "حصري", "هدف في الدقيقة 90"):
                self.assertNotIn(claim, text)

    def test_html_xss_and_executable_urls_are_never_rendered(self):
        e = entry('الهلال &quot; onerror=&quot;alert(9) &lt;svg/onload=alert(9)&gt;', content=(
            '<div class="post-cover"><img src="javascript:alert(1)" onerror="alert(2)"></div>'
            '<script>alert(3)</script><p>خبر الهلال &lt;img src=x onerror=alert(4)&gt; مع تفاصيل معلنة في المقال.</p>'))
        section = social.render_section(feed(e), now=NOW)
        self.assertNotIn('<img src=x', section)
        self.assertNotIn('src="javascript:', section)
        self.assertNotIn('<svg/onload', section)
        self.assertNotIn('" onerror="', section)
        self.assertNotIn('alert(3)', section)
        self.assertIn('&lt;img', section)
        for bad in ("javascript:alert(1)", "https://evil.example/2026/12/x.html", "https://www.fottballcia.com@evil.example/2026/12/x.html", "data:text/html,x"):
            badentry = entry(); badentry["link"][0]["href"] = bad
            self.assertEqual(self.cards(badentry), [])

    def test_intent_is_only_a_link_and_copy_has_no_auto_post_or_video_claim(self):
        with patch("x_post.tweet", side_effect=AssertionError("must not post")) as tweet:
            section = social.render_section(feed(entry()), now=NOW)
        tweet.assert_not_called()
        self.assertIn("لا نشر تلقائي", section)
        self.assertIn("ولا فيديو مولّد", section)
        self.assertNotIn("<video", section)
        self.assertNotIn("api.x.com", section)
        self.assertNotIn("fetch(", section)
        intents = re.findall(r'href="(https://x.com/intent/tweet\?[^\"]+)"', section)
        self.assertEqual(len(intents), 2)
        for intent in intents:
            self.assertLessEqual(social.weighted_length(parse_qs(urlsplit(html.unescape(intent)).query)["text"][0]), 280)

    def test_no_stale_live_or_upcoming_match_cards_added(self):
        entries = [entry("نتيجة الهلال لحظة بلحظة", "live"), entry("موعد مباراة الهلال والقنوات الناقلة", "preview"),
                   entry("مباراة الهلال والنصر", "match-page", labels=("صفحات المباريات",))]
        self.assertEqual(self.cards(*entries), [])
        section = social.render_section(feed(entry()), now=NOW)
        self.assertNotIn("قادمة", section)
        self.assertIn("خبر منشور", section)

    def test_one_bounded_public_fetch_not_one_request_per_card(self):
        payload = json.dumps(feed(*[entry("خبر الهلال " + str(i), "item-" + str(i)) for i in range(10)])).encode()
        response = Mock(); response.read.return_value = payload
        context = Mock(); context.__enter__ = Mock(return_value=response); context.__exit__ = Mock(return_value=False)
        with patch("social_ready.urllib.request.urlopen", return_value=context) as fetcher:
            self.assertEqual(len(social.build_cards(now=NOW)), 10)
        fetcher.assert_called_once()
        request = fetcher.call_args.args[0]
        self.assertTrue(request.full_url.startswith(social.SITE + "/feeds/posts/default?"))
        self.assertNotIn("Authorization", request.headers)
        self.assertEqual(fetcher.call_args.kwargs["timeout"], 10)
        response.read.assert_called_once_with(social.MAX_FEED_BYTES + 1)

    def test_feed_failure_or_malformed_payload_fails_soft(self):
        with patch("social_ready.urllib.request.urlopen", side_effect=TimeoutError("unavailable")):
            self.assertEqual(social.render_section(now=NOW), "")
        for bad in ({}, {"feed": {"entry": [None, {}, {"title": "bad"}]}}, {"feed": {"entry": "bad"}}):
            self.assertEqual(social.render_section(bad, now=NOW), "")
        self.assertEqual(len(self.cards(None, {}, entry())), 1)


class TweetsPageIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = {"posts": [{
            "fid": 42, "kickoff": "2026-12-01T20:00:00+03:00", "home_ar": "الهلال", "away_ar": "النصر",
            "tweet": "نص المباراة القديم", "url": URL, "img": COVER,
            "video": "https://example.com/preview.mp4", "result_video": "https://example.com/result.mp4",
            "result_caption": "وصف النتيجة القديم", "tk": {},
        }]}

    def render(self, payload):
        with patch.object(previews, "ROOT", str(self.root)), patch.object(previews, "tiktok_caption", return_value="وصف تيك توك القديم"), patch.object(previews, "datetime") as clock:
            clock.now.return_value = NOW
            clock.fromisoformat.side_effect = datetime.fromisoformat
            previews.tweets_page(copy.deepcopy(self.state), social_feed=payload)
        return (self.root / "tweets.html").read_text()

    def test_old_cards_result_videos_buttons_and_handlers_byte_preserved(self):
        baseline = self.render({})
        expanded = self.render(feed(entry()))
        removed = re.sub(r'<section id="social-ready".*?</section>', "", expanded, flags=re.S)
        self.assertEqual(baseline, removed)
        self.assertLess(expanded.index('id="social-ready"'), expanded.index("نص المباراة القديم"))
        for old in ("result.mp4", "preview.mp4", "وصف النتيجة القديم", "وصف تيك توك القديم", "data-img=", "function get(b)", "navigator.share(d)"):
            self.assertIn(old, expanded)

    def test_feed_outage_is_the_exact_existing_page(self):
        baseline = self.render({})
        with patch("social_ready.fetch_feed", side_effect=TimeoutError("down")):
            expanded = self.render(None)
        self.assertEqual(baseline, expanded)

    def test_news_survives_ordinary_preview_disabled_main_finally(self):
        st = copy.deepcopy(self.state)
        with patch.dict("os.environ", {"PREVIEWS_ON": "0"}), patch.object(previews, "DRY", False), \
                patch.object(previews, "ROOT", str(self.root)), patch.object(previews, "load", return_value=st), \
                patch.object(previews, "save") as save, patch.object(previews, "sync_match_pages"), \
                patch.object(previews, "update_official"), patch.object(previews, "run_results"), \
                patch.object(previews, "candidates", side_effect=AssertionError("preview publisher disabled")) as candidates, \
                patch.object(previews, "tiktok_caption", return_value="قديم"), \
                patch.object(social, "fetch_feed", return_value=feed(entry())) as fetcher, \
                patch.object(previews.sb, "football", side_effect=AssertionError("no football API")), \
                patch("x_post.tweet", side_effect=AssertionError("no X posting")), patch.object(previews, "datetime") as clock:
            clock.now.return_value = NOW
            clock.fromisoformat.side_effect = datetime.fromisoformat
            previews.main()
        page = (self.root / "tweets.html").read_text()
        self.assertIn("منشورات الأندية والأخبار", page)
        self.assertIn("نص المباراة القديم", page)
        self.assertEqual(st, self.state)
        candidates.assert_not_called()
        fetcher.assert_called_once()
        save.assert_called_once_with(st)


if __name__ == "__main__":
    unittest.main()
