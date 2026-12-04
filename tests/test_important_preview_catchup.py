"""Bounded important-preview catch-up regressions; no external operations.

Fixture 1603093's supplied kickoff is retained as an offline regression input,
not a claim that its status is fresh. Synthetic prose tests the unchanged gate.
"""
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import editorial_policy as editorial
import important_previews as engine
import important_preview_registry as registry
from test_important_preview_drafts import candidate, pending

NOW = datetime(2026, 12, 4, 19, 55, tzinfo=engine.RUH)
KICKOFF = datetime(2026, 12, 4, 20, 30, tzinfo=engine.RUH)
FID = '1603093'


def fixture(fid=1603093, *, start=KICKOFF, status='NS'):
    return {'fixture': {'id': fid, 'date': start.isoformat(),
                        'status': {'short': status}, 'venue': {'name': 'Al-Awwal Park'}},
            'teams': {'home': {'id': 2939, 'name': 'Al-Nassr'},
                      'away': {'id': 2933, 'name': 'Al-Qadisiyah FC'}},
            'league': {'id': 307, 'name': 'Pro League', 'season': 2026},
            'goals': {'home': None, 'away': None}}


class ImportantPreviewCatchupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = {'version': 1, 'plans': {}, 'posts': {}, 'pending': {}}
        self.fixtures = {1603093: fixture()}
        self.patch(engine, 'ROOT', self.root)
        self.patch(engine, 'ARTIFACTS', self.root / 'artifacts')
        self.patch(registry, 'STATE', self.root / 'data/state.json')
        self.patch(editorial, 'ROOT', self.root)
        self.monotonic = self.patch(engine.time, 'monotonic', return_value=1000)
        self.api = self.patch(engine.sb, 'football', side_effect=self.football)
        self.blogger = self.patch(engine.sb, 'blogger', side_effect=AssertionError('No real Blogger'))
        self.patch(engine.sb, 'http', side_effect=AssertionError('No HTTP'))
        self.patch(engine.sb, '_http', side_effect=AssertionError('No HTTP'))
        self.patch(engine, 'urlopen', side_effect=AssertionError('No image network'))
        self.patch('urllib.request.urlopen', side_effect=AssertionError('No network'))
        self.model = self.patch(engine.sb, 'claude', side_effect=AssertionError('No model'))
        self.publish = self.patch(engine.sb, 'publish', side_effect=AssertionError('No publishing'))
        self.patch(engine.sp, '_reports_loop', side_effect=AssertionError('No report generation'))
        self.budget = self.patch(engine.sb, 'editorial_budget', return_value={
            'remaining': float('inf'), 'limit': None, 'quota_exempt': True})
        self.find = self.patch(engine, 'find_existing', return_value=None)
        self.collect = self.patch(engine.content, 'collect', side_effect=lambda f: {'fixture': f})
        self.render = self.patch(engine.content, 'render_preview', return_value=candidate())
        self.image = self.patch(engine.sp, 'match_image', return_value=('https://image.test/cover.jpg', 'offline'))
        self.patch(engine.sp, 'wrap_article', side_effect=lambda title, desc, image, body, *args: body)
        self.patch(engine, 'prepare_content', side_effect=lambda title, body, desc: (title, body, desc))
        self.patch(engine, 'image_evidence', return_value='offline-hash')
        self.public_image = self.patch(engine, 'verify_public_image')
        self.patch(engine.sp, 'load', return_value={})
        self.patch(engine.sp, 'save')
        self.counts = {'pub': 8, 'draft': 3, 'rep': 1}
        self.patch(engine.sp.Q, 'day_counts', return_value=self.counts)
        self.version = self.patch(engine, '_generator_version', return_value='generator-unchanged')

    def patch(self, *args, **kwargs):
        patcher = (mock.patch(*args, **kwargs) if isinstance(args[0], str)
                   else mock.patch.object(*args, **kwargs))
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def football(self, path, **params):
        self.assertEqual(path, 'fixtures')
        if 'id' in params:
            return [copy.deepcopy(self.fixtures[params['id']])]
        return [copy.deepcopy(f) for f in self.fixtures.values()
                if engine.policy.kickoff(f).date().isoformat() == params.get('date')]

    def add_pending(self):
        item = pending(self.fixtures[1603093])
        self.state['pending'][FID] = item
        return item

    def draft_transport(self, item):
        post = {'id': 'offline-post', 'title': item['title'],
                'content': item['body'], 'status': 'DRAFT'}

        def blogger(path, method='GET', data=None, **params):
            if method == 'POST':
                self.assertEqual(path, '/posts/')
                self.assertEqual(params, {'isDraft': 'true', 'article_kind': 'important_match_preview'})
                self.assertEqual(data, {'title': item['title'], 'content': item['body'],
                                        'labels': item['labels'], 'status': 'DRAFT'})
                return copy.deepcopy(post)
            self.assertEqual(method, 'GET', 'Never PATCH, publish, revert or DELETE')
            self.assertEqual(params['view'], 'ADMIN')
            if path == '/posts':
                self.assertEqual(params['status'], 'draft')
                return {'items': [copy.deepcopy(post)]}
            self.assertEqual(path, '/posts/offline-post')
            return copy.deepcopy(post)
        self.blogger.side_effect = blogger
        return post

    def test_target_and_boundaries_including_supplied_1955_catchup(self):
        f = fixture()
        target = KICKOFF - timedelta(hours=12)
        for now, expected in ((KICKOFF - timedelta(hours=13), False),
                              (target - timedelta(microseconds=1), False),
                              (target, True), (target + timedelta(minutes=45, seconds=1), True),
                              (NOW, True), (KICKOFF - timedelta(microseconds=1), True),
                              (KICKOFF, False), (KICKOFF + timedelta(seconds=1), False)):
            with self.subTest(now=now):
                self.assertEqual(engine.due(f, now), expected)
        self.assertEqual(target.isoformat(), '2026-12-04T08:30:00+03:00')

    def test_only_ns_tbd_never_live_finished_cancelled_or_unknown(self):
        for status in ('NS', 'TBD', '1H', '2H', 'HT', 'ET', 'BT', 'P', 'LIVE', 'INT',
                       'FT', 'AET', 'PEN', 'PST', 'CANC', 'ABD', 'WO', 'AWD', None):
            with self.subTest(status=status):
                self.assertEqual(engine.due(fixture(status=status), NOW), status in {'NS', 'TBD'})

    def test_cross_date_aware_utc_target_and_naive_rejection(self):
        start = datetime(2026, 12, 5, 2, tzinfo=engine.RUH)
        f = fixture(start=start.astimezone(timezone.utc))
        target = datetime(2026, 12, 4, 14, tzinfo=engine.RUH)
        self.assertTrue(engine.due(f, target.astimezone(timezone.utc)))
        self.assertTrue(engine.due(f, NOW))
        self.assertFalse(engine.due(f, start.astimezone(timezone.utc)))
        self.assertFalse(engine.due(f, target.replace(tzinfo=None)))
        naive = fixture()
        naive['fixture']['date'] = KICKOFF.replace(tzinfo=None).isoformat()
        self.assertFalse(engine.due(naive, NOW))

    def test_dry_audit_distinguishes_covered_due_notyet_deadline_held_and_status(self):
        self.fixtures = {
            1603093: fixture(),
            2: fixture(2, start=NOW + timedelta(hours=13)),
            3: fixture(3, start=NOW),
            4: fixture(4), 5: fixture(5), 6: fixture(6, status='CANC'), 7: fixture(7)}
        self.state['posts']['4'] = {'status': 'draft', 'post_id': 'existing'}
        self.state['pending']['7'] = pending(self.fixtures[7])
        held = {**registry.identity(self.fixtures[5]), 'status': 'held',
                'reasons': ['insufficient-original-analysis'], 'generator_version': 'generator-unchanged'}
        self.state['held'] = {'5': held}
        before = copy.deepcopy(self.state)
        result = engine.prepare(self.state, NOW, dry=True)
        reasons = {row['fid']: row['reason'] for row in result['audit']}
        self.assertEqual(reasons, {FID: 'due', '2': 'not-yet-due', '3': 'deadline-passed',
                                   '4': 'covered', '5': 'held', '6': 'status-not-prematch', '7': 'covered'})
        self.assertEqual(result['prepared'], [{'fid': FID, 'action': 'would-prepare'}])
        self.assertEqual(self.state, before)
        self.assertFalse((self.root / 'artifacts').exists())
        self.assertFalse(registry.STATE.exists())
        self.collect.assert_not_called()
        self.find.assert_not_called()
        self.budget.assert_not_called()
        self.blogger.assert_not_called()

    def test_prepare_catchup_keeps_target_then_pending_deduplicates_rerun(self):
        result = engine.prepare(self.state, NOW)
        self.assertEqual(result['plans']['2026-12-04'][0]['publish_at'], '2026-12-04T08:30:00+03:00')
        self.assertEqual(result['prepared'][0]['fid'], FID)
        self.assertIn(FID, self.state['pending'])
        self.assertEqual(sum('id' in c.kwargs for c in self.api.call_args_list), 2)
        self.collect.assert_called_once()
        rerun = engine.prepare(self.state, NOW)
        self.assertEqual(rerun['prepared'], [])
        self.assertEqual(rerun['audit'][0]['reason'], 'covered')
        self.collect.assert_called_once()
        self.blogger.assert_not_called()
        self.model.assert_not_called()

    def test_prepare_lookahead_allows_tomorrow_kickoff_due_today(self):
        self.fixtures[1603093] = fixture(start=datetime(2026, 12, 5, 2, tzinfo=engine.RUH))
        result = engine.prepare(self.state, NOW)
        self.assertEqual(result['plans']['2026-12-04'], [])
        self.assertEqual(result['plans']['2026-12-05'][0]['publish_at'], '2026-12-04T14:00:00+03:00')
        self.assertEqual(result['prepared'][0]['fid'], FID)
        self.assertEqual(self.state['pending'][FID]['match_day'], '2026-12-05')

    def test_prepare_fresh_identity_status_and_eligibility_before_collection(self):
        for change in ('kickoff', 'home', 'away', 'league', 'live', 'cancelled', 'minor'):
            with self.subTest(change=change):
                f = fixture()
                changed = copy.deepcopy(f)
                if change == 'kickoff':
                    changed['fixture']['date'] = (KICKOFF + timedelta(minutes=5)).isoformat()
                elif change in {'home', 'away'}:
                    changed['teams'][change]['id'] += 1
                elif change == 'league':
                    changed['league']['id'] += 1
                elif change == 'minor':
                    changed['teams']['home']['name'] = 'Minor Club'
                else:
                    changed['fixture']['status']['short'] = '1H' if change == 'live' else 'CANC'
                self.api.side_effect = lambda path, **kw: [changed] if 'id' in kw else [f] if kw['date'] == '2026-12-04' else []
                state = {'plans': {}, 'posts': {}, 'pending': {}}
                result = engine.prepare(state, NOW)
                self.assertEqual(result['skipped'][0]['reason'], 'fixture-changed-or-window-closed')
                self.assertEqual(state['pending'], {})
        self.collect.assert_not_called()
        self.find.assert_not_called()
        self.image.assert_not_called()

    def test_prepare_final_fresh_check_blocks_status_change_during_generation(self):
        def image(*args, **kwargs):
            self.fixtures[1603093]['fixture']['status']['short'] = '1H'
            return 'https://image.test/cover.jpg', 'offline'
        self.image.side_effect = image
        result = engine.prepare(self.state, NOW)
        self.assertEqual(result['prepared'], [])
        self.assertEqual(self.state['pending'], {})
        self.assertEqual(result['audit'][0]['reason'], 'fresh-check-rejected')
        self.blogger.assert_not_called()

    def test_prepare_elapsed_time_cannot_queue_at_kickoff(self):
        def image(*args, **kwargs):
            self.monotonic.return_value = 1000 + 35 * 60
            return 'https://image.test/cover.jpg', 'offline'
        self.image.side_effect = image
        result = engine.prepare(self.state, NOW)
        self.assertEqual(result['prepared'], [])
        self.assertEqual(self.state['pending'], {})

    def test_apply_catchup_inserts_one_exempt_draft_all_guards_and_no_live(self):
        item = self.add_pending()
        self.draft_transport(item)
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result, [{'fid': FID, 'action': 'draft', 'post_id': 'offline-post'}])
        self.assertEqual(self.state['posts'][FID]['creation_status'], 'DRAFT')
        self.assertEqual(self.state['posts'][FID]['status'], 'draft')
        self.assertEqual(self.counts, {'pub': 8, 'draft': 4, 'rep': 1})
        self.budget.assert_called_once_with(article_kind='important_match_preview')
        self.public_image.assert_called_once_with(item)
        self.assertEqual(sum('id' in c.kwargs for c in self.api.call_args_list), 2)
        engine.publish_pending(self.state, NOW)
        self.assertEqual(sum(c.args[1:2] == ('POST',) for c in self.blogger.call_args_list), 1)
        self.publish.assert_not_called()

    def test_apply_allows_aware_tomorrow_kickoff_inside_today_target(self):
        self.fixtures[1603093] = fixture(start=datetime(2026, 12, 5, 2, tzinfo=engine.RUH))
        item = self.add_pending()
        self.draft_transport(item)
        result = engine.publish_pending(self.state, NOW.astimezone(timezone.utc))
        self.assertEqual(result[0]['action'], 'draft')
        self.assertEqual(self.state['posts'][FID]['match_day'], '2026-12-05')

    def test_apply_rejects_too_early_exact_kickoff_live_and_cancelled_before_image(self):
        for now, status in ((KICKOFF - timedelta(hours=13), 'NS'), (KICKOFF, 'NS'),
                            (NOW, '1H'), (NOW, 'FT'), (NOW, 'CANC')):
            with self.subTest(now=now, status=status):
                self.state['pending'] = {}
                self.fixtures[1603093] = fixture()
                self.add_pending()
                self.fixtures[1603093]['fixture']['status']['short'] = status
                result = engine.publish_pending(self.state, now)
                self.assertEqual(result[0]['action'], 'fixture-changed-or-deadline-closed-no-insert')
                self.assertEqual(self.state['pending'], {})
        self.public_image.assert_not_called()
        self.blogger.assert_not_called()

    def test_apply_final_fresh_check_rejects_changed_identity_or_status_after_image(self):
        for change in ('home', 'kickoff', 'live', 'cancelled'):
            with self.subTest(change=change):
                self.state['pending'] = {}
                self.fixtures[1603093] = fixture()
                self.add_pending()
                def verify(item):
                    f = self.fixtures[1603093]
                    if change == 'home':
                        f['teams']['home']['id'] += 1
                    elif change == 'kickoff':
                        f['fixture']['date'] = (KICKOFF + timedelta(minutes=5)).isoformat()
                    else:
                        f['fixture']['status']['short'] = '1H' if change == 'live' else 'CANC'
                self.public_image.side_effect = verify
                result = engine.publish_pending(self.state, NOW)
                self.assertEqual(result[0]['action'], 'fixture-changed-or-deadline-closed-no-insert')
                self.assertEqual(self.state['pending'], {})
        self.blogger.assert_not_called()

    def test_apply_image_wait_reaching_exact_kickoff_never_inserts(self):
        self.add_pending()
        self.public_image.side_effect = lambda item: setattr(self.monotonic, 'return_value', 1000 + 35 * 60)
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result[0]['action'], 'fixture-changed-or-deadline-closed-no-insert')
        self.blogger.assert_not_called()

    def test_catchup_preserves_existing_live_draft_scheduled_duplicates(self):
        for status in ('live', 'draft', 'scheduled'):
            with self.subTest(status=status):
                old = {'post': {'id': 'existing', 'content': 'never edit'}, 'status': status, 'own': False}
                before = copy.deepcopy(old)
                self.find.return_value = old
                state = {'plans': {}, 'posts': {}, 'pending': {}}
                result = engine.prepare(state, NOW)
                self.assertEqual(result['audit'][0]['reason'], 'covered')
                state['pending'][FID] = pending(fixture())
                applied = engine.publish_pending(state, NOW)
                self.assertEqual(applied[0]['action'], 'existing-live-draft-or-scheduled-preview-preserved')
                self.assertEqual(old, before)
        self.collect.assert_not_called()
        self.public_image.assert_not_called()
        self.blogger.assert_not_called()

    def test_short_catchup_is_held_not_weakened_or_inserted(self):
        self.render.return_value = candidate(words=590)
        self.assertLess(editorial.prose_word_count(self.render.return_value['body']), 600)
        result = engine.prepare(self.state, NOW)
        self.assertEqual(result['held'][0]['action'], 'held')
        self.assertEqual(result['audit'][0]['reason'], 'held')
        self.assertIn('600', ' '.join(self.state['held'][FID]['reasons']))
        self.assertEqual(self.state['pending'], {})
        self.image.assert_not_called()
        self.blogger.assert_not_called()
        self.publish.assert_not_called()

    def test_held_retries_only_changed_generator_and_never_silently_resets(self):
        held = {**registry.identity(fixture()), 'status': 'held',
                'reasons': ['insufficient-original-analysis'], 'generator_version': 'generator-unchanged',
                'candidate': candidate(words=20)}
        self.state['held'] = {FID: copy.deepcopy(held)}
        result = engine.prepare(self.state, NOW)
        self.assertEqual(result['audit'][0]['reason'], 'held')
        self.assertEqual(self.state['held'][FID], held)
        self.collect.assert_not_called()
        self.version.return_value = 'generator-changed'
        self.render.side_effect = RuntimeError('generation interrupted')
        with self.assertRaisesRegex(RuntimeError, 'generation interrupted'):
            engine.prepare(self.state, NOW)
        self.assertEqual(self.state['held'][FID], held)
        self.assertEqual(self.state['generation_attempts'][FID]['generator_version'], 'generator-changed')
        result = engine.prepare(self.state, NOW)
        self.assertEqual(result['audit'][0]['reason'], 'held')
        self.collect.assert_called_once()
        self.image.assert_not_called()

    def test_authenticated_receipt_resumes_after_kickoff_without_duplicate_or_new_gates(self):
        item = self.add_pending()
        self.state['posts'][FID] = {**registry.identity(item['fixture']), 'owner': registry.OWNER,
                                    'status': 'inserted', 'post_id': 'offline-post', 'creation_status': 'DRAFT'}
        self.draft_transport(item)
        result = engine.publish_pending(self.state, KICKOFF + timedelta(hours=1))
        self.assertEqual(result[0]['action'], 'draft')
        self.assertEqual(self.counts['draft'], 4)
        self.api.assert_not_called()
        self.public_image.assert_not_called()
        self.budget.assert_not_called()
        self.assertTrue(all(c.args[1:2] != ('POST',) for c in self.blogger.call_args_list))
        engine.publish_pending(self.state, KICKOFF + timedelta(days=1))
        self.assertEqual(self.counts['draft'], 4)
        self.publish.assert_not_called()


if __name__ == '__main__':
    unittest.main()
