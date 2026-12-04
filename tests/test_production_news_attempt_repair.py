"""Offline production regressions; reuse validated fixtures and mock every transport."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import copy
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import seo_poster as seo
import sports_bot as sb
import test_adsense_draft_generation as fixtures
import test_seo_quota_v2 as quota


class GeminiFallbackRepairTests(unittest.TestCase):
    def test_catalog_fallback_and_primary_are_preserved(self):
        self.assertEqual(sb.GEMINI_FALLBACK, "gemini-3.5-flash")
        self.assertIn('or "gemini-3.5-flash-lite"', (ROOT / "sports_bot.py").read_text())

    def test_retry_paths_keep_same_provider_and_never_print_credentials(self):
        for status in (404, 503, 500, 429):
            with self.subTest(status=status), ExitStack() as stack:
                key = "offline-credential-not-for-logs"
                output = io.StringIO()
                stack.enter_context(redirect_stdout(output))
                stack.enter_context(redirect_stderr(output))
                stack.enter_context(patch.dict(os.environ, {"GEMINI_API_KEY": key}))
                stack.enter_context(patch.object(sb, "GEMINI_MODEL", "offline-primary"))
                sleeps = stack.enter_context(patch.object(sb.time, "sleep"))
                failures = 1 if status == 404 else 3
                model = stack.enter_context(patch.object(sb, "_gemini_once", side_effect=
                    [RuntimeError(f"HTTP {status}")] * failures + ["جاهز"]))
                transport = stack.enter_context(patch.object(sb, "http", side_effect=AssertionError("No network")))
                self.assertEqual(sb.claude("offline prompt", 900), "جاهز")
                self.assertEqual([call.args[0] for call in model.call_args_list],
                                 ["offline-primary"] * failures + ["gemini-3.5-flash"])
                self.assertTrue(all(call.args[3] == key for call in model.call_args_list))
                self.assertEqual([call.args[0] for call in sleeps.call_args_list], [] if status == 404 else [20, 60])
                transport.assert_not_called()
                self.assertNotIn(key, output.getvalue())

    def test_unretryable_and_exhausted_errors_do_not_switch_to_anthropic(self):
        for failures in ([RuntimeError("HTTP 403")], [RuntimeError("HTTP 404")] * 2):
            with self.subTest(failures=len(failures)), patch.dict(os.environ, {"GEMINI_API_KEY": "offline-key"}), \
                    patch.object(sb, "GEMINI_MODEL", "offline-primary"), \
                    patch.object(sb, "_gemini_once", side_effect=failures) as model, \
                    patch.object(sb, "http", side_effect=AssertionError("No network")) as transport, \
                    patch.object(sb.time, "sleep") as sleep:
                with self.assertRaises(RuntimeError):
                    sb.claude("offline prompt")
                self.assertEqual(model.call_count, len(failures))
                transport.assert_not_called()
                sleep.assert_not_called()


class OrdinaryAttemptRepairTests(quota.OfflineCase):
    def run_candidates(self, cands, *, sources=None, responses=None, max_news=1, remaining=10):
        source, evidence = fixtures.news_evidence()
        state = {"reports": [], "news": [], "daily": {seo.Q.today(): {"rep": 0, "pub": 0, "draft": 0}}}
        seen = set()
        self.stack.enter_context(patch.dict(os.environ, {"MAX_NEWS": str(max_news), "FORCE_URLS": ""}))
        for owner, name, value in ((seo, "_collect", cands), (seo.Q, "site_titles", []),
                                  (seo.Q, "dup_site", False), (seo, "ai_dup", False),
                                  (seo, "related_links", fixtures.INTERNAL)):
            self.stack.enter_context(patch.object(owner, name, return_value=value))
        fetch = self.stack.enter_context(patch.object(seo, "source_text", return_value=source, side_effect=sources))
        self.stack.enter_context(patch.object(seo.Q, "proofread", side_effect=lambda value: value))
        budget_left = [remaining]
        budget = self.stack.enter_context(patch.object(seo.sb, "editorial_budget", side_effect=lambda *, article_kind:
            {"remaining": budget_left[0], "limit": 10, "quota_exempt": False}
            if article_kind == "standard" else copy.deepcopy(quota.EXEMPT)))
        if responses is None:
            responses = [json.dumps(value) for _ in cands for value in (evidence, fixtures.news_data())]
        model = self.stack.enter_context(patch.object(seo.sb, "claude", side_effect=responses))
        self.stack.enter_context(patch.object(seo, "news_image", return_value=(fixtures.photo(), fixtures.photo().photo_credit)))
        def inserted(*args, **kwargs):
            if kwargs["article_kind"] == "standard":
                budget_left[0] -= 1
            return {"id": "offline-draft", "status": "DRAFT"}
        insert = self.stack.enter_context(patch.object(seo.sb, "blogger", side_effect=inserted))
        seo._news_loop(seen, state)
        for call in insert.call_args_list:
            quota.policy.validate_article(call.args[2])
            self.assertTrue(call.kwargs["isDraft"] == "true")
        return seen, fetch, model, insert, budget

    def ordinary(self, key):
        return quota.candidate("Liverpool bulletin topic" + key, "Training", key=key)

    def test_cheap_rejections_do_not_spend_generation_attempts(self):
        source, _ = fixtures.news_evidence()
        cands = [self.ordinary(str(i)) for i in range(7)]
        cands[0] = quota.candidate("Liverpool Women training", "Training", key="0")
        cands[1] = (1, "http://source.invalid/football/1", "1", quota.ORDINARY_TITLE, "Training")
        seen, fetch, model, insert, _ = self.run_candidates(cands, sources=["short", source + " Liverpool Women", "short", source])
        self.assertEqual(seen, {"5"})
        self.assertEqual(fetch.call_count, 4)
        self.assertEqual(model.call_count, 2)
        insert.assert_called_once()

    def test_failed_basis_allows_next_valid_candidate_and_stays_unconsumed(self):
        _, evidence = fixtures.news_evidence()
        bad = copy.deepcopy(evidence)
        bad["facts"][0]["evidence"] = "invented quotation not in the source"
        seen, _, model, insert, _ = self.run_candidates([self.ordinary("bad"), self.ordinary("valid"), self.ordinary("later")],
            responses=[json.dumps(bad), json.dumps(evidence), json.dumps(fixtures.news_data())])
        self.assertEqual(seen, {"valid"})
        self.assertEqual(model.call_count, 3)
        insert.assert_called_once()

    def test_third_attempt_can_succeed_but_success_cap_is_one(self):
        _, evidence = fixtures.news_evidence()
        seen, fetch, model, insert, _ = self.run_candidates([self.ordinary(str(i)) for i in range(5)], responses=
            [RuntimeError("HTTP 503"), RuntimeError("HTTP 404"), json.dumps(evidence), json.dumps(fixtures.news_data())])
        self.assertEqual(seen, {"2"})
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(model.call_count, 4)
        insert.assert_called_once()

    def test_exhausted_standard_attempts_still_scan_important(self):
        _, evidence = fixtures.news_evidence()
        cands = [self.ordinary(str(i)) for i in range(5)] + [quota.candidate()]
        seen, fetch, model, insert, _ = self.run_candidates(cands, responses=
            [RuntimeError("HTTP 404")] * 3 + [json.dumps(evidence), json.dumps(fixtures.news_data())])
        self.assertEqual(seen, {"important"})
        self.assertEqual(fetch.call_count, 4)
        self.assertEqual(model.call_count, 5)
        insert.assert_called_once()
        self.assertEqual(insert.call_args.kwargs["article_kind"], "important_news")

    def test_success_and_daily_limits_are_not_raised(self):
        for max_news, remaining, expected in ((1, 10, 1), (99, 10, 10), (99, 1, 1), (99, 0, 0)):
            with self.subTest(max_news=max_news, remaining=remaining):
                seen, _, _, insert, _ = self.run_candidates([self.ordinary(str(i)) for i in range(15)],
                    max_news=max_news, remaining=remaining)
                self.assertEqual(insert.call_count, expected)
                self.assertEqual(len(seen), expected)

    def test_attempt_budget_scales_with_slots_without_consuming_failures(self):
        cands = [self.ordinary(str(i)) for i in range(9)] + [quota.candidate()]
        _, evidence = fixtures.news_evidence()
        seen, fetch, model, insert, _ = self.run_candidates(cands, max_news=2, responses=
            [RuntimeError("HTTP 404")] * 6 + [json.dumps(evidence), json.dumps(fixtures.news_data())])
        self.assertEqual(seen, {"important"})
        self.assertEqual(fetch.call_count, 7)
        self.assertEqual(model.call_count, 8)
        insert.assert_called_once()


if __name__ == "__main__":
    unittest.main()
