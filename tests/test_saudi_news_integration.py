"""Offline integration: official SPL is source admission, never a quality bypass."""
import sys
from pathlib import Path
from unittest.mock import patch
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import seo_poster as seo
import test_seo_quota_v2 as quota
import test_adsense_draft_generation as fixtures
from saudi_official_news import SOURCE

URL = SOURCE + "/al-nassr-confirm-player-injury"
TITLE = "Al Nassr confirm influential player injury blow"
DESC = "The club confirmed the player is ruled out following medical tests."


class OfficialSourceIntegration(quota.OfflineCase):
    def official(self, *, body=None, title=TITLE):
        source, _ = fixtures.news_evidence()
        value = {"candidates": [(3, URL, "saudi", title, DESC)],
                 "source_text": {URL: source if body is None else body},
                 "health": {"status": "ok"}}
        self.saudi.return_value = value
        def observed(audit, *, important):
            audit.feed(SOURCE, status="ok", items=1)
            audit.item(SOURCE, URL, "saudi", title, DESC, "eligible", score=3,
                       important=important(title, DESC), published_at="2026-12-04T11:00:00Z")
            return value
        self.saudi.side_effect = observed

    def test_once_per_run_reuses_verified_body_and_confirms_draft(self):
        self.official()
        state, seen, _, model, _, insert = self.run_news(cands=[])
        self.saudi.assert_called_once()
        seo.source_text.assert_not_called()
        self.assertEqual(model.call_count, 2)
        insert.assert_called_once()
        self.assertEqual(insert.call_args.kwargs["isDraft"], "true")
        self.assertEqual(seen, {"saudi"})
        day = state["news_coverage"][seo.Q.today()]
        self.assertEqual(day["feeds"][SOURCE]["status"], "ok")
        self.assertEqual(day["candidates"]["saudi"]["post_id"], "new-draft")
        self.assertEqual(day["runs"][-1]["confirmed_drafts"], 1)

    def test_forced_mode_does_not_change_or_supplement_manual_selection(self):
        self.official()
        self.run_news(forced=True)
        self.saudi.assert_not_called()

    def test_seen_official_source_cannot_generate_again(self):
        self.official()
        _, seen, _, model, _, insert = self.run_news(cands=[], seen={"saudi"})
        model.assert_not_called()
        insert.assert_not_called()
        seo.source_text.assert_not_called()
        self.assertEqual(seen, {"saudi"})

    def test_women_short_source_and_wrong_generated_route_remain_blocked(self):
        for case in ("women", "short", "preview"):
            with self.subTest(case=case):
                source, _ = fixtures.news_evidence()
                self.official(body=source + " Liverpool Women" if case == "women" else "short" if case == "short" else source)
                data = fixtures.news_data()
                if case == "preview":
                    data["article_type"] = "match_preview"
                _, _, _, _, image, insert = self.run_news(cands=[], data=data)
                image.assert_not_called()
                insert.assert_not_called()
                seo.source_text.assert_not_called()

    def test_source_failure_does_not_replace_existing_rss_candidates(self):
        self.saudi.return_value = {"candidates": [], "source_text": {}, "health": {"status": "failed"}}
        _, seen, _, _, _, insert = self.run_news()
        insert.assert_called_once()
        self.assertEqual(seen, {"important"})
        self.saudi.assert_called_once()


if __name__ == "__main__":
    unittest.main()
