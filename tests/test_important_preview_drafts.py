"""3-Dec preview worker contracts: offline only, real article gate, no live writes.

Synthetic alphabetic tokens exercise word counting, not production prose. Every
network/media/model entry point is forbidden unless replaced with a local fake.
"""
import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import editorial_policy as editorial
import important_previews as engine
import important_preview_registry as registry

NOW = datetime(2026, 12, 3, 12, tzinfo=engine.RUH)
TITLE = 'الهلال ضد النصر: قراءة قبل المواجهة'
URL = 'https://www.fottballcia.com/2026/12/preview-100.html'
REAL_BUDGET = engine.sb.editorial_budget
EXEMPT_BUDGET = {'remaining': float('inf'), 'limit': None, 'quota_exempt': True}


def fixture(fid=100):
    return {'fixture': {'id': fid, 'date': (NOW + timedelta(hours=12)).isoformat(),
                        'status': {'short': 'NS'}, 'venue': {'name': 'Test Stadium'}},
            'teams': {'home': {'id': 1, 'name': 'Al-Hilal Saudi FC'},
                      'away': {'id': 2, 'name': 'Al-Nassr'}},
            'league': {'id': 307, 'name': 'Pro League', 'season': 2026},
            'goals': {'home': None, 'away': None}}


def token(number):
    result = ''
    while True:
        result = chr(97 + number % 26) + result
        number = number // 26 - 1
        if number < 0:
            return 'fixture' + result


def candidate(words=620, offset=0):
    return {'title': TITLE, 'description': 'سياق موثق قبل المواجهة وحدود البيانات المتاحة.',
            'body': '<h2>سياق المباراة</h2><p>' + ' '.join(token(i + offset) for i in range(words)) + '</p><p>'
                    '<a href="https://www.fottballcia.com/2026/11/earlier-analysis.html">تحليل سابق</a> '
                    '<a href="https://www.fottballcia.com/2026/12/earlier-report.html">تقرير سابق</a></p>',
            'home_ar': 'الهلال', 'away_ar': 'النصر', 'league_ar': 'الدوري السعودي'}


def pending(f, words=620, offset=0):
    item = candidate(words, offset)
    item.update(registry.identity(f), fixture=copy.deepcopy(f),
                slug='al hilal vs al nassr preview ' + str(f['fixture']['id']),
                image='https://image.test/cover.jpg', image_sha256='offline-hash',
                labels=['ما قبل المباريات', 'الدوري السعودي', 'الهلال', 'النصر'],
                match_day=engine.policy.kickoff(f).date().isoformat())
    item['body'] = registry.marker(item['fid']) + '\n' + item['body']
    return item


class PreviewDraftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.artifacts = self.root / 'artifacts'
        self.state = {'version': 1, 'plans': {}, 'posts': {}, 'pending': {}}
        self.fixtures = {100: fixture()}
        self.posts = {}
        self.seo = {'daily': {}}
        self.counts = {'pub': 8, 'draft': 2, 'rep': 1}
        self.patch(engine, 'ROOT', self.root)
        self.patch(engine, 'ARTIFACTS', self.artifacts)
        self.patch(registry, 'STATE', self.root / 'data/important_previews_state.json')
        self.patch(editorial, 'ROOT', self.root)
        self.patch('urllib.request.urlopen', side_effect=AssertionError('No network'))
        self.network = self.patch(engine, 'urlopen', side_effect=AssertionError('No image network'))
        self.patch(engine.sb, '_http', side_effect=AssertionError('No HTTP'))
        self.patch(engine.sb, 'http', side_effect=AssertionError('No HTTP'))
        self.model = self.patch(engine.sb, 'claude', side_effect=AssertionError('No model'))
        self.api = self.patch(engine.sb, 'football', side_effect=self.football)
        self.blogger = self.patch(engine.sb, 'blogger', side_effect=self.blog)
        self.publish = self.patch(engine.sb, 'publish', side_effect=AssertionError('No unclassified publisher'))
        self.new_post = mock.Mock(side_effect=self.insert)
        self.budget = self.patch(engine.sb, 'editorial_budget', return_value=EXEMPT_BUDGET.copy())
        self.find = self.patch(engine, 'find_existing', return_value=None)
        self.collect = self.patch(engine.content, 'collect', side_effect=lambda f: {'fixture': f})
        self.render = self.patch(engine.content, 'render_preview', return_value=candidate())
        self.image = self.patch(engine.sp, 'match_image', side_effect=AssertionError('No media'))
        self.public_image = self.patch(engine, 'verify_public_image')
        self.patch(engine.sp, 'load', return_value=self.seo)
        self.seo_save = self.patch(engine.sp, 'save')
        self.patch(engine.sp.Q, 'day_counts', return_value=self.counts)
        self.reports = self.patch(engine.sp, '_reports_loop', side_effect=AssertionError('No old report job'))

    def patch(self, *args, **kwargs):
        if isinstance(args[0], str):
            patcher = mock.patch(*args, **kwargs)
        else:
            patcher = mock.patch.object(*args, **kwargs)
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def football(self, path, **params):
        self.assertEqual(path, 'fixtures')
        if 'id' in params:
            return [copy.deepcopy(self.fixtures[params['id']])]
        return [copy.deepcopy(f) for f in self.fixtures.values()
                if engine.policy.kickoff(f).date().isoformat() == params.get('date')]

    def blog(self, path, method='GET', data=None, **params):
        if method == 'POST':
            self.assertEqual(path, '/posts/')
            self.assertEqual(params, {'isDraft': 'true', 'article_kind': 'important_match_preview'})
            self.assertEqual(data['status'], 'DRAFT')
            return self.new_post(data)
        self.assertEqual(method, 'GET', 'No PATCH, publish, revert, DELETE or direct insert')
        self.assertEqual(params.get('view'), 'ADMIN')
        if path == '/posts':
            self.assertEqual(params['status'], 'draft')
            return {'items': [copy.deepcopy(p) for p in self.posts.values() if p.get('status') == 'DRAFT']}
        return copy.deepcopy(self.posts[path.rsplit('/', 1)[-1]])

    def insert(self, data):
        self.assertEqual(data['title'], TITLE)
        self.assertEqual(data['status'], 'DRAFT')
        editorial.validate_article(data)
        pid = 'post-' + str(len(self.posts) + 1)
        post = {**copy.deepcopy(data), 'id': pid, 'url': URL}
        self.posts[pid] = post
        return copy.deepcopy(post)

    def add_pending(self, fid=100, words=620, offset=0):
        f = self.fixtures.setdefault(fid, fixture(fid))
        item = pending(f, words, offset)
        self.state['pending'][str(fid)] = item
        return item

    def add_receipt(self, *, status='inserted', remote_status='DRAFT', modern=True):
        item = self.add_pending()
        record = {**registry.identity(item['fixture']), 'owner': registry.OWNER,
                  'status': status, 'post_id': 'receipt-100', 'url': URL,
                  'title': TITLE, 'match_day': item['match_day'], 'image': item['image']}
        if modern:
            record['creation_status'] = 'DRAFT'
        self.state['posts']['100'] = record
        self.posts['receipt-100'] = {'id': 'receipt-100', 'title': TITLE, 'content': item['body'],
                                     'url': URL, 'status': remote_status}
        return record

    def test_render_block_is_persisted_with_fid_reasons_and_no_media(self):
        blocked = candidate(words=20)
        blocked.update(blocked=True, blocked_reasons=['insufficient-original-analysis'])
        self.render.side_effect = engine.content.PreviewPolicyBlocked(blocked)
        result = engine.prepare(self.state, NOW)
        held = self.state['held']['100']
        self.assertEqual(held['fid'], '100')
        self.assertEqual(held['candidate'], blocked)
        self.assertEqual(held['reasons'], blocked['blocked_reasons'])
        self.assertEqual(held['status'], 'held')
        self.assertEqual(result['held'][0]['action'], 'held')
        self.assertEqual(self.state['pending'], {})
        disk = json.loads(registry.STATE.read_text())
        self.assertEqual(disk['held']['100'], held)
        self.assertEqual(json.loads((self.artifacts / 'held-100.json').read_text()), held)
        self.assertEqual((self.artifacts / 'held-100.html').read_text(), blocked['body'])
        self.image.assert_not_called()
        self.publish.assert_not_called()
        self.model.assert_not_called()

    def test_one_render_block_continues_other_fixtures_and_held_is_not_retried(self):
        self.fixtures[101] = fixture(101)
        blocked = candidate(words=20)
        blocked['blocked_reasons'] = ['short-original-analysis']
        self.render.side_effect = engine.content.PreviewPolicyBlocked(blocked)
        result = engine.prepare(self.state, NOW)
        self.assertEqual(set(self.state['held']), {'100', '101'})
        self.assertEqual(len(result['held']), 2)
        self.assertEqual(self.collect.call_count, 2)
        engine.prepare(self.state, NOW)
        self.assertEqual(self.collect.call_count, 2)
        self.image.assert_not_called()
        self.model.assert_not_called()

    def test_real_render_contract_is_caught_without_expanding_context(self):
        # Exercise the actual deterministic renderer, not merely an exception fake.
        self.render.side_effect = REAL_RENDER
        f = fixture()
        self.collect.side_effect = None
        self.collect.return_value = {'fixture': f, 'injuries': [], 'recent': {}, 'lineups': {},
                                     'h2h': [], 'standings': {}, 'scorers': {},
                                     'channel_registry': {}, 'unavailable': []}
        result = engine.prepare(self.state, NOW)
        held = self.state['held']['100']
        self.assertIn('insufficient-original-analysis', ' '.join(held['reasons']))
        self.assertLess(held['candidate']['original_prose_words'], 600)
        self.assertEqual(result['prepared'], [])
        self.image.assert_not_called()
        self.publish.assert_not_called()
        self.model.assert_not_called()

    def test_prepare_checks_actual_remaining_before_collection_or_media(self):
        self.budget.return_value = {'remaining': 0}
        result = engine.prepare(self.state, NOW)
        self.budget.assert_called_once_with(article_kind='important_match_preview')
        self.collect.assert_not_called()
        self.render.assert_not_called()
        self.image.assert_not_called()
        self.find.assert_not_called()
        self.assertEqual(len(result['skipped']), 1)

    def test_bad_or_unavailable_budget_fails_closed_before_expensive_calls(self):
        for report in ({'remaining': True}, {'remaining': -1}, {'remaining': 4.0}, {'remaining': '3'}, {}):
            with self.subTest(report=report):
                self.budget.return_value = report
                with self.assertRaises((editorial.PolicyError, KeyError)):
                    engine.prepare(copy.deepcopy(self.state), NOW)
        self.budget.side_effect = editorial.ReconciliationError('incomplete ADMIN listing')
        with self.assertRaises(editorial.ReconciliationError):
            engine.prepare(self.state, NOW)
        self.collect.assert_not_called()
        self.image.assert_not_called()

    def test_successful_render_still_validates_before_image(self):
        self.render.return_value = candidate(words=20)
        result = engine.prepare(self.state, NOW)
        self.assertEqual(result['held'][0]['action'], 'held')
        self.assertIn('600', ' '.join(self.state['held']['100']['reasons']))
        self.image.assert_not_called()
        self.publish.assert_not_called()

    def test_budget_rechecked_before_media_when_other_writer_uses_slot(self):
        self.budget.side_effect = [{'remaining': 1}, {'remaining': 0}]
        result = engine.prepare(self.state, NOW)
        self.collect.assert_called_once()
        self.render.assert_called_once()
        self.image.assert_not_called()
        self.assertEqual(result['prepared'], [])
        self.assertEqual(len(result['skipped']), 1)

    def test_finite_pending_slots_fail_closed_but_drafts_no_longer_freeze_top_three(self):
        self.add_pending(101)
        self.budget.return_value = {'remaining': 1}
        result = engine.prepare(self.state, NOW)
        self.collect.assert_not_called()
        self.assertEqual(len(result['skipped']), 1)
        old = [fixture(i) for i in (200, 201, 202)]
        day = engine.policy.kickoff(fixture()).date().isoformat()
        self.state['plans'][day] = {'fixtures': old}
        self.state['posts']['999'] = {'match_day': day, 'status': 'draft'}
        result = engine.prepare(self.state, NOW, dry=True)
        self.assertEqual([row['fid'] for row in result['plans'][day]], [100, 101])

    def test_dry_remains_read_only_without_budget_or_artifacts(self):
        before = copy.deepcopy(self.state)
        result = engine.prepare(self.state, NOW, dry=True)
        self.assertEqual(self.state, before)
        self.assertIsNone(result['total_article_limit'])
        self.assertTrue(result['quota_exempt'])
        self.assertEqual(result['article_kind'], 'important_match_preview')
        self.budget.assert_not_called()
        self.collect.assert_not_called()
        self.image.assert_not_called()
        self.assertFalse(self.artifacts.exists())
        self.assertFalse(registry.STATE.exists())

    def test_short_old_pending_held_before_image_insert_or_remote_lookups(self):
        original = copy.deepcopy(self.add_pending(words=20))
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result[0]['action'], 'held')
        self.assertEqual(self.state['held']['100']['candidate'], original)
        self.assertEqual(self.state['pending'], {})
        self.assertEqual(self.state['posts'], {})
        self.public_image.assert_not_called()
        self.publish.assert_not_called()
        self.blogger.assert_not_called()
        self.api.assert_not_called()
        self.budget.assert_not_called()

    def test_short_pending_continues_next_valid_fixture(self):
        self.add_pending(words=20)
        self.add_pending(101, offset=1000)
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual([r['action'] for r in result], ['held', 'draft'])
        self.assertIn('100', self.state['held'])
        self.assertEqual(self.state['posts']['101']['status'], 'draft')
        self.new_post.assert_called_once()
        self.publish.assert_not_called()
        self.assertEqual(self.counts, {'pub': 8, 'draft': 3, 'rep': 1})

    def test_repeated_padding_and_embeds_cannot_pass_pending_gate(self):
        item = self.add_pending(words=20)
        padding = 'تحليل رياضي موثق يعتمد على وقائع المباراة دون حشو. ' * 100
        item['body'] += '<p>' + padding + '</p><table><tr><td>' + candidate()['body'] + '</td></tr></table>'
        self.assertEqual(engine.publish_pending(self.state, NOW)[0]['action'], 'held')
        self.assertLess(editorial.prose_word_count(item['body']), 600)
        self.public_image.assert_not_called()
        self.publish.assert_not_called()

    def test_new_insert_final_arabic_title_draft_verified_counted_not_published(self):
        item = self.add_pending()
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result, [{'fid': '100', 'action': 'draft', 'post_id': 'post-1'}])
        self.new_post.assert_called_once_with({'title': TITLE, 'content': item['body'],
                                               'labels': item['labels'], 'status': 'DRAFT'})
        self.publish.assert_not_called()
        record = self.state['posts']['100']
        self.assertEqual(record['status'], 'draft')
        self.assertEqual(record['creation_status'], 'DRAFT')
        self.assertNotIn('published', record)
        self.assertTrue(record['draft_counted'])
        self.assertEqual(self.counts, {'pub': 8, 'draft': 3, 'rep': 1})
        self.assertEqual(self.state['pending'], {})
        self.assertIsNone(registry.preview_for_fixture(item['fixture'], state=self.state, published_only=True))
        self.assertEqual(engine.update_owned(self.state, NOW + timedelta(hours=13)), [])
        self.reports.assert_not_called()
        engine.publish_pending(self.state, NOW)
        self.new_post.assert_called_once()
        receipt = json.loads((self.artifacts / 'receipt-100.json').read_text())
        self.assertEqual(receipt['post_id'], 'post-1')
        self.assertEqual(receipt['creation_status'], 'DRAFT')

    def test_exhausted_shared_budget_keeps_pending_and_never_checks_image(self):
        self.add_pending()
        self.budget.return_value = {'remaining': 0}
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result[0]['action'], 'shared-daily-budget-exhausted')
        self.assertIn('100', self.state['pending'])
        self.public_image.assert_not_called()
        self.publish.assert_not_called()
        self.assertEqual(self.state['posts'], {})

    def test_guard_quota_race_does_not_create_receipt_or_repeat_insert(self):
        self.add_pending()
        self.new_post.side_effect = editorial.QuotaExceeded('Shared daily quota used by another writer')
        with self.assertRaises(editorial.QuotaExceeded):
            engine.publish_pending(self.state, NOW)
        self.assertEqual(self.state['posts'], {})
        self.assertIn('100', self.state['pending'])
        self.new_post.assert_called_once()
        self.assertFalse((self.artifacts / 'receipt-100.json').exists())

    def test_three_existing_drafts_do_not_cap_exempt_fixture_day(self):
        item = self.add_pending()
        for fid in ('101', '102', '103'):
            self.state['posts'][fid] = {'match_day': item['match_day'], 'status': 'draft'}
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result[0]['action'], 'draft')
        self.public_image.assert_called_once()
        self.new_post.assert_called_once()
        self.publish.assert_not_called()

    def test_existing_live_draft_scheduled_owned_or_foreign_never_modified(self):
        for status in ('live', 'draft', 'scheduled'):
            for own in (False, True):
                with self.subTest(status=status, own=own):
                    self.state = {'plans': {}, 'posts': {}, 'pending': {}}
                    self.add_pending()
                    old = {'id': 'old', 'content': 'untouched', 'status': status.upper()}
                    self.find.return_value = {'post': old, 'own': own, 'status': status}
                    before = copy.deepcopy(old)
                    result = engine.publish_pending(self.state, NOW)
                    self.assertEqual(result[0]['action'], 'existing-live-draft-or-scheduled-preview-preserved')
                    self.assertEqual(old, before)
                    self.assertEqual(self.state['posts'], {})
        self.blogger.assert_not_called()
        self.publish.assert_not_called()
        self.public_image.assert_not_called()

    def test_unverified_insert_receipt_survives_and_resumes_after_window(self):
        self.add_pending()
        real_blog = self.blogger.side_effect
        def interrupt_verification(path, method='GET', data=None, **params):
            if method == 'POST':
                return real_blog(path, method, data, **params)
            raise RuntimeError('interrupted authenticated GET')
        self.blogger.side_effect = interrupt_verification
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            engine.publish_pending(self.state, NOW)
        persisted = json.loads(registry.STATE.read_text())
        self.assertEqual(persisted['posts']['100']['status'], 'inserted')
        self.assertIn('100', persisted['pending'])
        self.assertEqual(self.counts['draft'], 2)
        self.blogger.side_effect = real_blog
        self.budget.side_effect = AssertionError('Recovery must not create or reconcile quota')
        self.public_image.reset_mock()
        result = engine.publish_pending(persisted, NOW + timedelta(hours=13))
        self.assertEqual(result[0]['action'], 'draft')
        self.new_post.assert_called_once()
        self.public_image.assert_not_called()
        self.assertEqual(persisted['posts']['100']['status'], 'draft')
        self.assertEqual(self.counts['draft'], 3)

    def test_insert_response_must_explicitly_confirm_draft_and_never_promotes_live(self):
        for status in (None, 'LIVE', 'SCHEDULED'):
            with self.subTest(status=status):
                self.state = {'plans': {}, 'posts': {}, 'pending': {}}
                self.add_pending()
                self.new_post.side_effect = None
                self.new_post.return_value = {'id': 'unexpected', 'status': status, 'url': URL}
                with self.assertRaisesRegex(RuntimeError, 'explicitly confirm DRAFT'):
                    engine.publish_pending(self.state, NOW)
                self.assertEqual(self.state['posts']['100']['status'], 'inserted')
                self.assertEqual(self.state['posts']['100']['creation_status'], 'DRAFT')
        self.assertTrue(all(c.args[1] == 'POST' for c in self.blogger.call_args_list))
        self.publish.assert_not_called()
        self.assertEqual(self.counts['pub'], 8)

    def test_verify_requires_explicit_draft_get_and_authenticated_draft_listing(self):
        item = pending(fixture())
        for status in (None, 'LIVE', 'SCHEDULED', 'draft'):
            with self.subTest(status=status):
                self.posts['p'] = {'id': 'p', 'title': TITLE, 'content': item['body'], 'status': status}
                with self.assertRaisesRegex(RuntimeError, 'not proved DRAFT'):
                    engine.verify_insert(item, {'id': 'p'})
        self.posts['p']['status'] = 'DRAFT'
        self.assertEqual(engine.verify_insert(item, {'id': 'p'})['status'], 'DRAFT')
        self.assertTrue(all(c.kwargs.get('view') == 'ADMIN' for c in self.blogger.call_args_list))
        self.assertTrue(all(c.kwargs['status'] == 'draft' for c in self.blogger.call_args_list if c.args[0] == '/posts'))

    def test_verify_paginates_draft_list_and_rejects_missing_or_repeated_page(self):
        item = pending(fixture())
        post = {'id': 'p', 'title': TITLE, 'content': item['body'], 'status': 'DRAFT'}
        self.blogger.side_effect = [post, {'nextPageToken': 'next'}, {'items': [{'id': 'p', 'status': 'DRAFT'}]}]
        self.assertEqual(engine.verify_insert(item, {'id': 'p'}), post)
        self.assertEqual(self.blogger.call_args.kwargs['pageToken'], 'next')
        for pages in ((post, {}), (post, {'items': [{'id': 'p'}]}),
                      (post, {'items': [{'id': 'p', 'status': 'LIVE'}]}),
                      (post, {'nextPageToken': 'loop'}, {'nextPageToken': 'loop'})):
            self.blogger.side_effect = list(pages)
            with self.assertRaises(RuntimeError):
                engine.verify_insert(item, {'id': 'p'})

    def test_verify_rejects_wrong_identity_title_marker_and_foreign_url(self):
        item = pending(fixture())
        base = {'id': 'p', 'title': TITLE, 'content': item['body'], 'status': 'DRAFT', 'url': URL}
        for change in ({'id': 'wrong'}, {'title': item['slug']}, {'content': 'old unmarked'},
                       {'url': 'https://evil.test/2026/12/article.html'}):
            with self.subTest(change=change):
                post = {**base, **change}
                self.blogger.side_effect = [post, {'items': [{'id': 'p', 'status': 'DRAFT'}]}]
                with self.assertRaises(RuntimeError):
                    engine.verify_insert(item, {'id': 'p'})

    def test_draft_receipt_recovery_is_read_only_and_not_counted_twice(self):
        record = self.add_receipt(status='draft')
        record['draft_counted'] = True
        result = engine.publish_pending(self.state, NOW + timedelta(days=1))
        self.assertEqual(result[0]['action'], 'draft')
        self.assertEqual(self.counts['draft'], 2)
        self.publish.assert_not_called()
        self.budget.assert_not_called()
        self.public_image.assert_not_called()
        self.api.assert_not_called()

    def test_legacy_live_insertion_receipt_preserved_without_revert_or_patch(self):
        record = self.add_receipt(remote_status='LIVE', modern=False)
        old = copy.deepcopy(self.posts['receipt-100'])
        self.posts['receipt-100']['title'] = self.state['pending']['100']['slug']
        old['title'] = self.posts['receipt-100']['title']
        result = engine.publish_pending(self.state, NOW + timedelta(days=1))
        self.assertEqual(result[0]['action'], 'existing-live-preview-preserved')
        self.assertEqual(self.posts['receipt-100'], old)
        self.assertEqual(record['status'], 'published')
        self.assertIsNotNone(registry.preview_for_fixture(fixture(), state=self.state, published_only=True))
        self.publish.assert_not_called()
        self.budget.assert_not_called()
        self.public_image.assert_not_called()
        self.assertEqual(self.counts, {'pub': 8, 'draft': 2, 'rep': 1})

    def test_modern_draft_receipt_now_live_is_not_reclassified_or_reverted(self):
        record = self.add_receipt(remote_status='LIVE', modern=True)
        before = copy.deepcopy(self.posts)
        with self.assertRaisesRegex(RuntimeError, 'not proved DRAFT'):
            engine.publish_pending(self.state, NOW)
        self.assertEqual(record['status'], 'inserted')
        self.assertEqual(self.posts, before)
        self.publish.assert_not_called()
        self.public_image.assert_not_called()

    def test_old_published_record_and_foreign_receipts_remain_safe(self):
        record = self.add_receipt(status='published', remote_status='LIVE', modern=False)
        before = copy.deepcopy(record)
        engine.publish_pending(self.state, NOW)
        self.assertEqual(record, before)
        self.blogger.assert_not_called()
        self.publish.assert_not_called()
        self.state['pending']['100'] = pending(fixture())
        record['owner'] = 'someone-else'
        with self.assertRaisesRegex(RuntimeError, 'does not match'):
            engine.publish_pending(self.state, NOW)
        self.blogger.assert_not_called()

    def test_real_shared_guard_inserts_single_draft_with_final_title_no_patch(self):
        self.add_pending()
        transport_calls = []
        def transport(path, method='GET', data=None, **query):
            transport_calls.append((path, method, copy.deepcopy(data), dict(query)))
            if method == 'GET' and path == '/posts':
                return {'items': [copy.deepcopy(p) for p in self.posts.values()
                                  if p['status'].lower() == query['status']]}
            self.assertEqual((path, method), ('/posts', 'POST'))
            self.assertEqual(data['status'], 'DRAFT')
            self.assertEqual(data['title'], TITLE)
            self.assertEqual(query['isDraft'], 'true')
            self.assertIn('<!--fc-editorial-v1:', data['content'])
            post = {**data, 'id': 'guarded', 'url': URL}
            self.posts['guarded'] = post
            return copy.deepcopy(post)
        self.patch(engine.sb, '_blogger_request', side_effect=transport)
        self.patch(engine.sb, 'env', side_effect=lambda name: 'offline-blog' if name == 'BLOGGER_BLOG_ID' else None)
        self.patch(editorial, '_now', side_effect=lambda value=None: value or NOW)
        # Keep the fake ADMIN reads but route the explicitly classified POST into the real
        # Blogger guard. No external transport or credentials are ever used.
        real_blogger = REAL_BLOGGER
        self.blogger.side_effect = lambda path, method='GET', data=None, **query: (
            real_blogger(path, method, data, **query) if method == 'POST'
            else self.blog(path, method, data, **query))
        self.budget.side_effect = REAL_BUDGET
        result = engine.publish_pending(self.state, NOW)
        self.assertEqual(result[0]['action'], 'draft')
        inserts = [c for c in transport_calls if c[1] == 'POST']
        self.assertEqual(len(inserts), 1)
        self.assertEqual(self.state['posts']['100']['status'], 'draft')
        ledger = json.loads((self.root / 'data/editorial_draft_ledger.json').read_text())
        self.assertEqual(ledger['entries'][0]['state'], 'succeeded')
        self.assertEqual(ledger['entries'][0]['post_id'], 'guarded')
        self.assertEqual(ledger['entries'][0]['article_kind'], 'important_match_preview')
        self.assertEqual(self.counts['pub'], 8)
        self.network.assert_not_called()
        self.model.assert_not_called()


REAL_RENDER = engine.content.render_preview
REAL_BLOGGER = engine.sb.blogger

if __name__ == '__main__':
    unittest.main()
