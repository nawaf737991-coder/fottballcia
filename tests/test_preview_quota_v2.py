"""Offline v2 preview quota contracts; no HTTP, credentials, media or LLM calls.

The draft harness supplies synthetic unique prose solely to test the real gate;
these tokens are not production content or a remedy for content-readiness holds.
"""
import copy
from datetime import timedelta
import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_important_preview_drafts as drafts

engine = drafts.engine
editorial = drafts.editorial
registry = drafts.registry
NOW = drafts.NOW


class PreviewQuotaV2Tests(unittest.TestCase):
    def setUp(self):
        # Reuse the guarded offline fixture harness without inheriting/rerunning
        # its existing tests under this separate test class.
        self.h = drafts.PreviewDraftTests(methodName='runTest')
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()

    def test_budget_passes_explicit_kind_and_accepts_infinity_only_with_exemption(self):
        self.assertEqual(engine._new_draft_budget(), math.inf)
        self.h.budget.assert_called_once_with(article_kind='important_match_preview')
        self.h.budget.return_value = {'remaining': 10, 'limit': 10, 'quota_exempt': False}
        self.assertEqual(engine._new_draft_budget(), 10)
        self.h.model.assert_not_called()
        self.h.blogger.assert_not_called()

    def test_incoherent_exempt_or_finite_budget_fails_closed(self):
        invalid = [
            {'remaining': math.inf},
            {'remaining': math.inf, 'limit': None, 'quota_exempt': False},
            {'remaining': math.inf, 'quota_exempt': True},
            {'remaining': math.inf, 'limit': 10, 'quota_exempt': True},
            {'remaining': math.nan, 'limit': None, 'quota_exempt': True},
            {'remaining': -math.inf, 'limit': None, 'quota_exempt': True},
            {'remaining': 10, 'limit': None, 'quota_exempt': True},
            {'remaining': True, 'limit': 10},
            {'remaining': 11, 'limit': 10},
            {'remaining': -1, 'limit': 10},
        ]
        for budget in invalid:
            with self.subTest(budget=budget):
                self.h.budget.return_value = budget
                with self.assertRaises(editorial.PolicyError):
                    engine._new_draft_budget()
        self.h.collect.assert_not_called()
        self.h.image.assert_not_called()
        self.h.new_post.assert_not_called()

    def test_dry_plans_every_eligible_fixture_without_three_or_ten_cap(self):
        self.h.fixtures = {fid: drafts.fixture(fid) for fid in range(100, 112)}
        minor = drafts.fixture(500)
        minor['teams']['away']['name'] = 'Minor Club'
        self.h.fixtures[500] = minor
        women = drafts.fixture(501)
        women['teams']['home']['name'] += ' Women'
        self.h.fixtures[501] = women
        day = engine.policy.kickoff(drafts.fixture()).date().isoformat()
        before = copy.deepcopy(self.h.state)
        result = engine.prepare(self.h.state, NOW, dry=True)
        self.assertEqual([row['fid'] for row in result['plans'][day]], list(range(100, 112)))
        self.assertEqual(len(result['prepared']), 12)
        self.assertIsNone(result['total_article_limit'])
        self.assertIsNone(result['limit'])
        self.assertEqual(result['article_kind'], 'important_match_preview')
        self.assertTrue(result['quota_exempt'])
        json.dumps(result, allow_nan=False)
        self.assertEqual(self.h.state, before)
        self.h.budget.assert_not_called()
        self.h.collect.assert_not_called()
        self.h.blogger.assert_not_called()
        self.assertFalse(self.h.artifacts.exists())

    def test_apply_summary_reports_null_limit_without_json_infinity(self):
        self.h.patch(registry, 'load_state', return_value=self.h.state)
        self.h.patch(engine, 'update_owned', return_value=[])
        self.h.patch('builtins.print')
        result = engine.run('apply', now=NOW)
        self.assertIsNone(result['limit'])
        self.assertIsNone(result['total_article_limit'])
        self.assertTrue(result['quota_exempt'])
        json.dumps(result, allow_nan=False)
        saved = json.loads((self.h.artifacts / 'summary-apply.json').read_text())
        self.assertEqual(saved, result)
        self.h.budget.assert_not_called()
        self.h.blogger.assert_not_called()

    def test_frozen_three_plan_does_not_hide_other_due_important_fixtures(self):
        self.h.fixtures = {fid: drafts.fixture(fid) for fid in range(100, 112)}
        day = engine.policy.kickoff(drafts.fixture()).date().isoformat()
        self.h.state['plans'][day] = {'fixtures': [drafts.fixture(i) for i in (100, 101, 102)]}
        for fid in (100, 101, 102):
            self.h.state['posts'][str(fid)] = {'match_day': day, 'status': 'draft'}
        blocked = drafts.candidate(words=20)
        blocked['blocked_reasons'] = ['insufficient-original-analysis']
        self.h.render.side_effect = engine.content.PreviewPolicyBlocked(blocked)
        result = engine.prepare(self.h.state, NOW)
        self.assertEqual(len(result['plans'][day]), 12)
        self.assertEqual({row['fid'] for row in result['held']}, {str(i) for i in range(103, 112)})
        self.assertEqual(self.h.collect.call_count, 9)
        self.assertEqual(self.h.state['pending'], {})
        self.h.image.assert_not_called()
        self.h.new_post.assert_not_called()
        self.h.model.assert_not_called()
        engine.prepare(self.h.state, NOW)
        self.assertEqual(self.h.collect.call_count, 9, 'Once-fixture held/draft receipts must remain effective')

    def test_unlimited_budget_does_not_override_twelve_hour_window_or_status(self):
        for fid, delta, status in ((100, 13, 'NS'), (101, 24, 'NS'), (102, 12, 'LIVE'), (103, 12, 'FT')):
            f = drafts.fixture(fid)
            f['fixture']['date'] = (NOW + timedelta(hours=delta)).isoformat()
            f['fixture']['status']['short'] = status
            self.h.fixtures[fid] = f
        result = engine.prepare(self.h.state, NOW)
        self.assertEqual(result['prepared'], [])
        self.assertEqual(result['held'], [])
        self.h.budget.assert_not_called()
        self.h.collect.assert_not_called()
        self.h.blogger.assert_not_called()

    def test_timing_target_remains_t_minus_twelve_with_pre_kickoff_catchup(self):
        f = drafts.fixture()
        for seconds, due in ((-1, False), (0, True), (2700, True), (2701, True), (43200, False)):
            with self.subTest(seconds=seconds):
                self.assertEqual(engine.due(f, NOW + timedelta(seconds=seconds)), due)
        self.h.blogger.assert_not_called()

    def legacy_content_hold(self, *, status='held', reasons=None):
        f = self.h.fixtures[100]
        held = {**registry.identity(f), 'status': status,
                'reasons': reasons or ['insufficient-original-analysis: fewer than 600 original Arabic prose words'],
                'candidate': drafts.candidate(words=20)}
        self.h.state['held'] = {'100': held}
        return held

    def test_legacy_insufficient_hold_retries_once_per_changed_generator(self):
        self.legacy_content_hold()
        version = self.h.patch(engine, '_generator_version', return_value='writer-v2')
        blocked = drafts.candidate(words=20)
        blocked['blocked_reasons'] = ['insufficient-original-analysis']
        self.h.render.side_effect = engine.content.PreviewPolicyBlocked(blocked)
        result = engine.prepare(self.h.state, NOW)
        self.assertEqual(result['held'][0]['action'], 'held')
        attempt = self.h.state['generation_attempts']['100']
        self.assertEqual(attempt['generator_version'], 'writer-v2')
        self.assertEqual(len(attempt['facts_sha256']), 64)
        self.assertEqual(self.h.state['held']['100']['generation_attempt'], attempt)
        self.assertEqual(self.h.state['held']['100']['generator_version'], 'writer-v2')
        engine.prepare(self.h.state, NOW)
        self.assertEqual(self.h.render.call_count, 1)
        self.assertEqual(self.h.collect.call_count, 1)
        version.return_value = 'writer-v3'
        engine.prepare(self.h.state, NOW)
        self.assertEqual(self.h.render.call_count, 2)
        engine.prepare(self.h.state, NOW)
        self.assertEqual(self.h.render.call_count, 2)
        self.h.image.assert_not_called()
        self.h.new_post.assert_not_called()
        self.h.model.assert_not_called()

    def test_legacy_content_review_can_recover_to_validated_pending_not_live(self):
        self.legacy_content_hold(status='held_content_review', reasons=['content-review-required'])
        self.h.patch(engine, '_generator_version', return_value='writer-v2')
        self.h.image.side_effect = None
        self.h.image.return_value = ('https://image.test/cover.jpg', 'Verified photo credit')
        self.h.patch(engine.sp, 'wrap_article', side_effect=lambda title, desc, image, body, category, credit: body)
        self.h.patch(engine, 'prepare_content', side_effect=lambda title, body, desc: (title, body, desc))
        self.h.patch(engine, 'image_evidence', return_value='offline-hash')
        result = engine.prepare(self.h.state, NOW)
        self.assertEqual([row['fid'] for row in result['prepared']], ['100'])
        self.assertNotIn('100', self.h.state['held'])
        item = self.h.state['pending']['100']
        self.assertEqual(item['generation_attempt']['generator_version'], 'writer-v2')
        editorial.validate_article({'title': item['title'], 'content': item['body'], 'labels': item['labels']},
                                   description=item['description'])
        engine.prepare(self.h.state, NOW)
        self.h.render.assert_called_once()
        self.h.image.assert_called_once()
        self.h.new_post.assert_not_called()
        self.h.publish.assert_not_called()
        self.h.model.assert_not_called()

    def test_saved_attempt_prevents_legacy_hold_regeneration_after_crash(self):
        self.legacy_content_hold()
        self.h.patch(engine, '_generator_version', return_value='writer-v2')
        self.h.render.side_effect = RuntimeError('local simulated interruption')
        with self.assertRaisesRegex(RuntimeError, 'simulated interruption'):
            engine.prepare(self.h.state, NOW)
        disk = json.loads(registry.STATE.read_text())
        self.assertEqual(disk['generation_attempts']['100']['generator_version'], 'writer-v2')
        engine.prepare(disk, NOW)
        self.h.render.assert_called_once()
        self.h.collect.assert_called_once()
        self.h.image.assert_not_called()
        self.h.new_post.assert_not_called()

    def test_changed_generator_does_not_retry_noncontent_or_changed_identity_holds(self):
        self.h.patch(engine, '_generator_version', return_value='writer-v2')
        for kind in ('image', 'identity', 'current-version', 'posted', 'ready', 'late'):
            with self.subTest(kind=kind):
                self.h.state = {'plans': {}, 'posts': {}, 'pending': {}}
                self.h.fixtures[100] = drafts.fixture()
                held = self.legacy_content_hold()
                if kind == 'image':
                    held['reasons'] = ['image-rights-unverified']
                elif kind == 'identity':
                    held['home_id'] = 999
                elif kind == 'current-version':
                    held['generator_version'] = 'writer-v2'
                elif kind == 'posted':
                    self.h.state['posts']['100'] = {'status': 'draft'}
                elif kind == 'ready':
                    self.h.add_pending()
                elif kind == 'late':
                    self.h.fixtures[100]['fixture']['date'] = (NOW + timedelta(hours=13)).isoformat()
                engine.prepare(self.h.state, NOW)
        self.h.collect.assert_not_called()
        self.h.render.assert_not_called()
        self.h.image.assert_not_called()
        self.h.new_post.assert_not_called()

    def test_generator_fingerprint_changes_only_when_content_owner_sources_change(self):
        source = self.h.root / 'important_preview_content.py'
        writer = self.h.root / 'important_preview_analysis.py'
        source.write_text('content-version-one\n')
        self.h.patch(engine.content, '__file__', str(source))
        first = engine._generator_version()
        self.assertEqual(engine._generator_version(), first)
        writer.write_text('reviewed-writer-v2\n')
        second = engine._generator_version()
        self.assertNotEqual(second, first)
        self.assertEqual(engine._generator_version(), second)
        self.h.model.assert_not_called()

    def test_exemption_does_not_override_fresh_identity_or_eligibility(self):
        self.h.add_pending()
        self.h.fixtures[100]['teams']['away']['name'] = 'Minor Club'
        result = engine.publish_pending(self.h.state, NOW)
        self.assertEqual(result[0]['action'], 'fixture-changed-or-deadline-closed-no-insert')
        self.h.public_image.assert_not_called()
        self.h.new_post.assert_not_called()
        self.h.budget.assert_not_called()

    def test_empty_short_and_invalid_metadata_remain_held_before_any_insert(self):
        changes = [
            {'body': ''},
            {'body': drafts.candidate(words=20)['body']},
            {'title': 'a' * 61},
            {'description': 'a' * 151},
            {'labels': ['ما قبل المباريات', 'الهلال']},
            {'body': drafts.candidate()['body'].replace('<h2>سياق المباراة</h2>', '')},
            {'body': drafts.candidate()['body'].replace('/2026/11/earlier-analysis.html', '/p/matches-today.html')},
        ]
        for change in changes:
            with self.subTest(change=tuple(change)):
                self.h.state = {'plans': {}, 'posts': {}, 'pending': {}}
                item = self.h.add_pending()
                item.update(change)
                result = engine.publish_pending(self.h.state, NOW)
                self.assertEqual(result[0]['action'], 'held')
                self.assertEqual(self.h.state['pending'], {})
                self.assertEqual(self.h.state['posts'], {})
        self.h.public_image.assert_not_called()
        self.h.budget.assert_not_called()
        self.h.api.assert_not_called()
        self.h.new_post.assert_not_called()
        self.h.blogger.assert_not_called()

    def test_real_boundary_inserts_twelve_exempt_drafts_after_ten_standard_slots_used(self):
        # All posts, counters, reservations and HTTP responses are local fakes.
        for fid in range(10):
            pid = 'standard-' + str(fid)
            self.h.posts[pid] = {'id': pid, 'status': 'DRAFT', 'published': NOW.isoformat(),
                                'content': drafts.candidate(offset=100000 + fid * 1000)['body']}
        for fid in range(100, 112):
            self.h.add_pending(fid, offset=(fid - 100) * 1000)
        transport_calls = []

        def transport(path, method='GET', data=None, **params):
            transport_calls.append((path, method, copy.deepcopy(data), dict(params)))
            self.assertNotIn('article_kind', params, 'Internal kind must never leak into Blogger query')
            if method == 'GET' and path == '/posts':
                return {'items': [copy.deepcopy(post) for post in self.h.posts.values()
                                  if post['status'].lower() == params['status']]}
            self.assertEqual((path, method), ('/posts', 'POST'))
            self.assertEqual(params, {'isDraft': 'true'})
            self.assertEqual(data['status'], 'DRAFT')
            self.assertNotIn('article_kind', data)
            pid = 'important-' + str(len(transport_calls))
            post = {**copy.deepcopy(data), 'id': pid, 'url': drafts.URL}
            self.h.posts[pid] = post
            return copy.deepcopy(post)

        self.h.patch(engine.sb, '_blogger_request', side_effect=transport)
        self.h.patch(engine.sb, 'env', side_effect=lambda name: 'offline-blog' if name == 'BLOGGER_BLOG_ID' else None)
        self.h.patch(editorial, '_now', side_effect=lambda value=None: value or NOW)
        self.h.budget.side_effect = drafts.REAL_BUDGET
        self.h.blogger.side_effect = lambda path, method='GET', data=None, **params: (
            drafts.REAL_BLOGGER(path, method, data, **params) if method == 'POST'
            else self.h.blog(path, method, data, **params))
        before = drafts.REAL_BUDGET(article_kind='standard')
        self.assertEqual((before['used'], before['remaining'], before['limit']), (10, 0, 10))
        result = engine.publish_pending(self.h.state, NOW)
        self.assertEqual(len(result), 12)
        self.assertTrue(all(row['action'] == 'draft' for row in result))
        self.assertEqual(len([call for call in transport_calls if call[1] == 'POST']), 12)
        self.assertEqual(len(self.h.state['posts']), 12)
        self.assertEqual(self.h.state['pending'], {})
        after = drafts.REAL_BUDGET(article_kind='standard')
        self.assertEqual((after['used'], after['remaining'], after['limit']), (10, 0, 10))
        self.assertEqual(after['quota_exempt_used'], 12)
        ledger = json.loads((self.h.root / 'data/editorial_draft_ledger.json').read_text())
        self.assertEqual(len(ledger['entries']), 12)
        self.assertTrue(all(entry['article_kind'] == 'important_match_preview' for entry in ledger['entries']))
        self.assertTrue(all(entry['state'] == 'succeeded' for entry in ledger['entries']))
        self.h.publish.assert_not_called()
        self.h.network.assert_not_called()
        self.h.model.assert_not_called()
        prior = len(transport_calls)
        self.assertEqual(engine.publish_pending(self.h.state, NOW), [])
        self.assertEqual(len(transport_calls), prior, 'No once-fixture duplicate insert')


if __name__ == '__main__':
    unittest.main()
