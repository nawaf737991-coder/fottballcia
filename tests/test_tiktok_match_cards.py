"""Offline UI contract for existing match videos, never a publishing job.

Run from the repository root:
    PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests \
        -p 'test_tiktok_match_cards.py' -v

Scores and example.test URLs below are deliberately synthetic and distinct;
these tests do not inspect or regenerate the real fixture assets.
"""

import copy
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

import previews
import social_ready
import x_post


NOW = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)
NEWS_STUB = '<section id="social-ready">news</section>'


def match_fixtures():
    """Keep IDs, home/away order, captions and both videos fixture-specific."""
    return [
        {
            "fid": 1570555,
            "kickoff": "2026-12-02T20:00:00+03:00",
            "home_ar": "برشلونة",
            "away_ar": "أتلتيكو مدريد",
            "tweet": 'تقديم برشلونة وأتلتيكو: "النص القديم" & تفاصيله',
            "url": "https://example.test/articles/barcelona.html",
            "img": "https://media.example.test/barcelona-cover.jpg",
            "video": "https://media.example.test/barcelona-preview.mp4?cut=pre&fid=1570555",
            "video_official": True,
            "result_video": "https://media.example.test/barcelona-result.mp4?cut=final&fid=1570555",
            "result_caption": 'نتيجة برشلونة أمام أتلتيكو\nوصف أول: "الأهداف" & <التحليل> #برشلونة',
            "result": {"gh": 2, "ga": 1},
            "tk": {},
        },
        {
            "fid": 1557495,
            "kickoff": "2026-12-02T22:00:00+03:00",
            "home_ar": "نيوكاسل",
            "away_ar": "فولهام",
            "tweet": "تقديم نيوكاسل وفولهام: نص مستقل تمامًا",
            "url": "https://example.test/articles/newcastle.html",
            "img": "https://media.example.test/newcastle-cover.jpg",
            "video": "https://media.example.test/newcastle-preview.mp4?cut=pre&fid=1557495",
            "video_official": False,
            "result_video": "https://media.example.test/newcastle-result.mp4?cut=final&fid=1557495",
            "result_caption": 'نتيجة نيوكاسل أمام فولهام\nوصف ثانٍ: "مختلف" & <التفاصيل> #نيوكاسل',
            "result": {"gh": 0, "ga": 4},
            "tk": {},
        },
    ]


def preview_caption(entry):
    return f'وصف ما قبل المباراة: {entry["home_ar"]} × {entry["away_ar"]}\n{entry["url"]}'


def article_feed(count=24):
    """A complete public-feed-shaped payload; no feed request is necessary."""
    return {"feed": {"entry": [
        {
            "title": {"$t": f"خبر الهلال المنشور رقم {i}"},
            "published": {"$t": (NOW - timedelta(hours=1, minutes=i)).isoformat()},
            "link": [{"rel": "alternate", "href": f"{social_ready.SITE}/2026/12/news-{i}.html"}],
            "content": {"$t": (
                f'<div class="post-cover"><img src="https://media.example.test/news-{i}.jpg" '
                'alt="صورة المقال"></div>'
                f'<p>أعلن الهلال تفاصيل برنامجه التدريبي في الخبر رقم {i}.</p>'
            )},
        }
        for i in range(count)
    ]}}


class TikTokMatchCardsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(previews, "ROOT", str(self.root)))
        self.stack.enter_context(patch.object(previews, "tiktok_caption", side_effect=preview_caption))
        clock = self.stack.enter_context(patch.object(previews, "datetime"))
        clock.now.return_value = NOW
        clock.fromisoformat.side_effect = datetime.fromisoformat
        self.forbidden = {}

        # Assert after rendering as well: some production code catches exceptions.
        for label, target, name in (
            ("football API", previews.sb, "football"),
            ("HTTP API", previews.sb, "http"),
            ("Blogger API", previews.sb, "blogger"),
            ("Blogger publish", previews.sb, "publish"),
            ("Blogger update", previews.sb, "update"),
            ("SEO publish", previews.sp, "publish"),
            ("X send", x_post, "tweet"),
            ("preview generator", previews, "make_tiktok"),
            ("result generation job", previews, "run_results"),
            ("state write", previews, "save"),
            ("news feed request", social_ready, "fetch_feed"),
        ):
            self.forbidden[label] = self.stack.enter_context(patch.object(
                target, name, side_effect=AssertionError(f"Rendering must not call {label}")
            ))
        for target in ("urllib.request.urlopen", "socket.create_connection", "subprocess.run"):
            self.forbidden[target] = self.stack.enter_context(patch(
                target, side_effect=AssertionError(f"Rendering must not call {target}")
            ))

        # Import-safe sentinels: no real media module, font setup or ffmpeg work.
        for module, function in (("tiktok", "make_video"), ("tiktok_results", "make_result_video")):
            generator = Mock(side_effect=AssertionError("Rendering must not generate videos"))
            self.forbidden[module + "." + function] = generator
            self.stack.enter_context(patch.dict(sys.modules, {
                module: SimpleNamespace(**{function: generator})
            }))

    def tearDown(self):
        for label, operation in self.forbidden.items():
            with self.subTest(forbidden_operation=label):
                operation.assert_not_called()

    def render(self, posts=None, *, real_news=False):
        state = {"posts": match_fixtures() if posts is None else copy.deepcopy(posts)}
        before = copy.deepcopy(state)
        payload = article_feed() if real_news else {"feed": {"entry": []}}
        if real_news:
            previews.tweets_page(state, social_feed=payload)
        else:
            with patch.object(social_ready, "render_section", return_value=NEWS_STUB) as section:
                previews.tweets_page(state, social_feed=payload)
            section.assert_called_once_with(payload, now=NOW)
        self.assertEqual(state, before, "Rendering must not mutate stored fixture data")
        self.assertEqual([p.name for p in self.root.iterdir()], ["tweets.html"])
        markup = (self.root / "tweets.html").read_text(encoding="utf-8")
        return markup, BeautifulSoup(markup, "html.parser")

    def card(self, soup, entry):
        cards = soup.select(f'#match-{entry["fid"]}')
        self.assertEqual(len(cards), 1, "Each fixture needs one unique stable card ID")
        self.assertIn("c", cards[0].get("class", []))
        return cards[0]

    def assert_score(self, card, entry):
        scores = card.select(".result-score")
        self.assertEqual(len(scores), 1, "Exactly one visible numerical result per card")
        score = scores[0]
        isolated = score.find_all("bdi")
        self.assertEqual(len(isolated), 1)
        self.assertEqual(isolated[0].get("dir"), "ltr")
        expected = entry["result"]
        self.assertRegex(isolated[0].get_text(strip=True),
                         rf'^{expected["gh"]}\s*[-–]\s*{expected["ga"]}$')
        surrounding = score.get_text(" ", strip=True)
        self.assertIn(entry["home_ar"], surrounding)
        self.assertIn(entry["away_ar"], surrounding)
        self.assertLess(surrounding.index(entry["home_ar"]), surrounding.index(entry["away_ar"]))
        for node in [score] + list(score.parents):
            self.assertFalse(node.has_attr("hidden"), "Score must be visible, not hidden metadata")
            style = "".join(node.get("style", "").lower().split())
            self.assertNotIn("display:none", style)
            self.assertNotIn("visibility:hidden", style)
            self.assertNotEqual(node.get("aria-hidden"), "true")

    def test_existing_match_cards_are_in_match_ready_before_news(self):
        markup, soup = self.render()
        matches = soup.select('section#match-ready')
        news = soup.select('section#social-ready')
        self.assertEqual(len(matches), 1)
        self.assertEqual(len(news), 1)
        self.assertNotIn(news[0], matches[0].descendants)
        self.assertLess(markup.index('id="match-ready"'), markup.index('id="social-ready"'))
        self.assertEqual(news[0].get_text(), "news")
        for entry in match_fixtures():
            card = self.card(soup, entry)
            self.assertIs(card.find_parent("section", id="match-ready"), matches[0])
            self.assertLess(markup.index(f'id="match-{entry["fid"]}"'),
                            markup.index('id="social-ready"'))
        self.assertEqual([card["id"] for card in matches[0].select('.c[id^="match-"]')],
                         [f'match-{entry["fid"]}' for entry in reversed(match_fixtures())])

    def test_distinct_results_keep_home_away_scores_captions_videos_and_ids_together(self):
        _, soup = self.render()
        entries = match_fixtures()
        for entry, other in (entries, entries[::-1]):
            with self.subTest(fid=entry["fid"]):
                card = self.card(soup, entry)
                self.assert_score(card, entry)
                buttons = card.select('button[data-name="result.mp4"]')
                self.assertEqual(len(buttons), 1)
                button = buttons[0]
                self.assertEqual(button.get("data-img"), entry["result_video"])
                self.assertEqual(button.get("data-text"), entry["result_caption"])
                self.assertEqual(button.get("data-type"), "video/mp4")
                result_block = button.find_parent(class_="rs")
                self.assertIsNotNone(result_block)
                self.assertEqual(result_block.find("video")["src"], entry["result_video"] + "#t=0.5")
                self.assertEqual(result_block.find("pre").get_text(), entry["result_caption"])
                downloads = result_block.select("a[download]")
                self.assertEqual([link["href"] for link in downloads], [entry["result_video"]])
                self.assertNotIn(other["result_caption"], card.get_text())
                self.assertNotIn(other["home_ar"], card.get_text())
                self.assertNotIn(other["away_ar"], card.get_text())
                for element in card.find_all(attrs={"data-img": True}):
                    self.assertNotIn(element["data-img"], (other["video"], other["result_video"]))

    def test_prematch_and_result_remain_separate_in_the_same_legacy_card(self):
        _, soup = self.render()
        for entry in match_fixtures():
            with self.subTest(fid=entry["fid"]):
                card = self.card(soup, entry)
                result_button = card.select_one('button[data-name="result.mp4"]')
                preview_buttons = card.select('button[data-name="match.mp4"]')
                self.assertEqual(len(preview_buttons), 1)
                preview_button = preview_buttons[0]
                self.assertEqual(preview_button.get("data-img"), entry["video"])
                self.assertEqual(preview_button.get("data-text"), preview_caption(entry))
                self.assertEqual(preview_button.get("data-type"), "video/mp4")
                preview_block = preview_button.find_parent(class_="tk")
                self.assertIsNotNone(preview_block)
                self.assertNotIn("rs", preview_block.get("class", []))
                self.assertIsNot(preview_block, result_button.find_parent(class_="tk"))
                self.assertEqual(preview_block.find("pre").get_text(), preview_caption(entry))
                self.assertEqual(preview_block.find("video")["src"], entry["video"] + "#t=0.5")
                self.assertEqual(len(card.find_all("video")), 2)
                self.assertIn(entry["tweet"], [pre.get_text() for pre in card.find_all("pre")])
                self.assertEqual(card.find("img")["src"], entry["img"])
                image_buttons = card.find_all("button", attrs={"data-img": entry["img"]})
                self.assertEqual(len(image_buttons), 1)
                self.assertEqual(image_buttons[0]["data-text"], entry["tweet"])
                self.assertTrue(card.find_all("a", href=entry["url"]))
                intent_texts = [parse_qs(urlsplit(a["href"]).query).get("text", [""])[0]
                                for a in card.find_all("a", href=True)
                                if a["href"].startswith("https://x.com/intent/tweet?")]
                self.assertIn(entry["tweet"], intent_texts)
                if entry["video_official"]:
                    self.assertIn("بالتشكيلة الرسمية", preview_block.get_text())

    def test_zero_and_multi_digit_nonnegative_integer_scores_are_visible(self):
        for gh, ga in ((0, 0), (0, 3), (5, 0), (12, 3)):
            with self.subTest(gh=gh, ga=ga):
                entry = match_fixtures()[0]
                entry["result"] = {"gh": gh, "ga": ga}
                _, soup = self.render([entry])
                self.assert_score(self.card(soup, entry), entry)

    def test_unknown_or_invalid_scores_never_become_a_fabricated_result(self):
        invalid_results = [{}, {"gh": 2}, {"ga": 1}]
        for invalid in (None, True, False, -1, "2", 2.0, "", [], {}):
            invalid_results.extend(({"gh": invalid, "ga": 1}, {"gh": 2, "ga": invalid}))
        for result in invalid_results:
            with self.subTest(result=result):
                entry = match_fixtures()[0]
                entry["result"] = result
                _, soup = self.render([entry])
                card = self.card(soup, entry)
                self.assertEqual(card.select(".result-score"), [])
                button = card.select_one('button[data-name="result.mp4"]')
                self.assertIsNotNone(button, "Unknown scores must not hide an existing result video")
                self.assertEqual(button["data-img"], entry["result_video"])
                self.assertEqual(button["data-text"], entry["result_caption"])

    def test_existing_video_without_any_stored_score_is_still_available(self):
        entry = match_fixtures()[0]
        del entry["result"]
        _, soup = self.render([entry])
        card = self.card(soup, entry)
        self.assertEqual(card.select(".result-score"), [])
        self.assertEqual(card.select_one('button[data-name="result.mp4"]')["data-img"],
                         entry["result_video"])

    def test_upcoming_prematch_card_is_preserved_without_a_result(self):
        entry = match_fixtures()[0]
        entry["kickoff"] = (NOW + timedelta(hours=12)).isoformat()
        for key in ("result", "result_caption", "result_video"):
            del entry[key]
        _, soup = self.render([entry])
        card = self.card(soup, entry)
        self.assertIn("قادمة", card.get_text())
        self.assertNotIn("past", card.get("class", []))
        self.assertEqual(card.select(".result-score"), [])
        self.assertEqual(card.select('button[data-name="result.mp4"]'), [])
        self.assertEqual(card.select_one('button[data-name="match.mp4"]')["data-img"], entry["video"])
        self.assertEqual(len(card.find_all("video")), 1)
        self.assertIsNotNone(soup.select_one("#social-ready"))

    def test_all_24_news_additions_survive_below_matches_as_manual_copy_only(self):
        markup, soup = self.render(real_news=True)
        news = soup.select_one("section#social-ready")
        self.assertIsNotNone(news)
        self.assertIsNotNone(soup.select_one("section#match-ready"))
        self.assertLess(markup.index('id="match-ready"'), markup.index('id="social-ready"'))
        articles = news.select("article.social-news")
        self.assertEqual(len(articles), 24)
        self.assertEqual({a["data-social-article"] for a in articles}, {
            f"{social_ready.SITE}/2026/12/news-{i}.html" for i in range(24)
        })
        self.assertIn("لا نشر تلقائي", news.get_text())
        self.assertIn("ولا فيديو مولّد", news.get_text())
        self.assertEqual(news.select("video, audio, form, button.sh, [data-img], [data-type]"), [])
        self.assertNotIn("fetch(", str(news))
        self.assertNotIn("api.x.com", str(news))
        for article in articles:
            buttons = article.select("button.social-copy[data-copy]")
            self.assertEqual(len(buttons), 3)
            self.assertEqual([b["data-copy"] for b in buttons],
                             [p.get_text() for p in article.find_all("pre")])
            self.assertIsNotNone(article.select_one("details button.social-copy"))
            intents = [a for a in article.find_all("a", href=True)
                       if a["href"].startswith("https://x.com/intent/tweet?")]
            self.assertEqual(len(intents), 2)
            self.assertTrue(all("نشر يدوي" in a.get_text() for a in intents))
        for entry in match_fixtures():
            self.assert_score(self.card(soup, entry), entry)

    def test_render_only_writes_temporary_html_and_retains_existing_share_handlers(self):
        markup, _ = self.render(real_news=True)
        for handler in ("function get(b)", "navigator.clipboard.writeText", "navigator.share(d)"):
            self.assertIn(handler, markup)
        # tearDown independently verifies that no guarded operation was invoked,
        # including one swallowed by a renderer's fail-soft exception handling.
        self.assertTrue(all(operation.call_count == 0 for operation in self.forbidden.values()))


if __name__ == "__main__":
    unittest.main()
