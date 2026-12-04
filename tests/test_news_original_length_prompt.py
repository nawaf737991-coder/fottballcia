"""Prompt guidance must target counted prose; the real quality gates stay mandatory."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_adsense_draft_generation as fixtures
import test_seo_quota_v2 as quota
import test_production_news_attempt_repair as repair


class NewsOriginalLengthPromptTests(quota.OfflineCase):
    run_candidates = repair.OrdinaryAttemptRepairTests.run_candidates

    def candidate(self):
        return quota.candidate('Liverpool bulletin topic length', 'Training', key='length')

    def test_counted_fields_and_safety_margin_reach_actual_generation_prompt(self):
        seen, _, model, insert, _ = self.run_candidates([self.candidate()])
        prompt = model.call_args_list[1].args[0]
        self.assertIn('850-1000', prompt)
        self.assertIn('intro وsections[].paragraphs وconclusion وحدها', prompt)
        self.assertIn('لا يدخل title أوdescription أوheading أوtakeaways أوsource_ids', prompt)
        self.assertIn('ثلاثة أقسام تحليلية مختلفة', prompt)
        self.assertIn('لا تكرر الفكرة', prompt)
        self.assertIn('بلا حشو فأعد blocked=true', prompt)
        self.assertEqual(seen, {'length'})
        insert.assert_called_once()
        self.assertEqual(insert.call_args.args[2]['status'], 'DRAFT')
        quota.policy.validate_article(insert.call_args.args[2])

    def test_short_output_is_still_rejected_and_not_consumed(self):
        _, evidence = fixtures.news_evidence()
        short = fixtures.news_data(short=True)
        seen, _, model, insert, _ = self.run_candidates([self.candidate()],
            responses=[json.dumps(evidence), json.dumps(short)])
        self.assertEqual(model.call_count, 2)
        self.assertEqual(seen, set())
        insert.assert_not_called()

    def test_insufficient_basis_is_not_padded_or_sent_to_article_generation(self):
        seen, _, model, insert, _ = self.run_candidates([self.candidate()],
            responses=[json.dumps({'blocked': True, 'angle': '', 'facts': []})])
        self.assertEqual(model.call_count, 1)
        self.assertEqual(seen, set())
        insert.assert_not_called()
