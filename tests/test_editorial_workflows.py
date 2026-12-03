"""Offline workflow/ledger diagnostics tests. No Blogger, OAuth, gh, or network."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime

import editorial_policy as ep
import sports_bot as sb
from tools import editorial_readiness as readiness

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 3, 11, 0, tzinfo=ep.RIYADH)
LEDGER = Path('data/editorial_draft_ledger.json')
WRITERS = ('seo', 'important-previews', 'match-pages', 'previews', 'gulf-content')


class WorkflowSafetyTests(unittest.TestCase):
    def text(self, name):
        return (ROOT / '.github/workflows' / (name + '.yml')).read_text()

    def test_all_possible_writers_share_lock_and_current_main(self):
        for name in WRITERS + ('verified-article', 'editorial-readiness'):
            with self.subTest(workflow=name):
                text = self.text(name)
                self.assertIn('group: seo-posts', text)
                self.assertIn('cancel-in-progress: false', text)
                self.assertIn('ref: main', text)
                self.assertLess(text.index('concurrency:'), text.index('actions/checkout@'))
        seo = self.text('seo')
        self.assertIn('pip install -q pillow arabic-reshaper python-bidi beautifulsoup4', seo)
        self.assertLess(seo.index('beautifulsoup4'), seo.index('python3 -m unittest discover'))

    def test_every_guarded_writer_always_saves_ledger_before_state_reset(self):
        for name in WRITERS:
            with self.subTest(workflow=name):
                text = self.text(name)
                self.assertIn('id: editorial_ledger\n        if: always()\n        run: bash tools/commit_editorial_ledger.sh', text)
                self.assertIn('path: data/editorial_draft_ledger.json', text)
                self.assertIn("steps.editorial_ledger.outcome == 'success'", text)
                self.assertNotIn('git add -A', text)
                self.assertNotIn('git add data\n', text)

    def test_manual_legacy_apply_is_unconditionally_noinsert(self):
        text = self.text('verified-article')
        self.assertIn('run(path, apply=False)', text)
        self.assertIn("APPLY: 'false'", text)
        self.assertNotIn("apply=os.environ", text)
        self.assertNotIn('git push', text)
        self.assertNotIn('contents: write', text)
        self.assertIn('persist-credentials: false', text)

    def test_important_prepare_saves_ledger_before_any_reset(self):
        text = (ROOT / 'tools/commit_important_previews.sh').read_text()
        self.assertLess(text.index('bash tools/commit_editorial_ledger.sh'), text.index('git reset'))
        # Ledger is handled only by the dedicated helper, never image snapshots.
        self.assertNotIn('data/editorial_draft_ledger.json', text)

    def test_ledger_helper_stages_exact_path_and_never_force_pushes_or_resets(self):
        text = (ROOT / 'tools/commit_editorial_ledger.sh').read_text()
        self.assertIn('if [[ ! -f "$ledger" ]]', text)
        self.assertIn('git add -- data/editorial_draft_ledger.json', text)
        self.assertIn('rebase origin/main', text)
        self.assertIn('git push -q origin HEAD:main', text)
        self.assertNotIn('git reset', text)
        self.assertNotIn('push --force', text)
        self.assertNotIn('git add -A', text)
        self.assertNotIn('.lock', text)

    def test_readiness_is_manual_readonly_and_always_artifacted(self):
        text = self.text('editorial-readiness')
        self.assertIn('workflow_dispatch:', text)
        self.assertNotIn('schedule:', text)
        self.assertIn('contents: read', text)
        self.assertNotIn('contents: write', text)
        self.assertNotIn('pip install', text)
        self.assertNotIn('git push', text)
        self.assertIn('if: always()', text)
        for secret in ('BLOGGER_BLOG_ID', 'GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'GOOGLE_REFRESH_TOKEN'):
            self.assertIn('${{ secrets.' + secret + ' }}', text)

    def test_existing_schedule_expressions_unchanged(self):
        expected = {'seo': '17 * * * *', 'important-previews': '6,16,26,36,46,56 * * * *',
                    'match-pages': '27,57 * * * *', 'previews': '47 * * * *',
                    'gulf-content': '5 4,9,15,20 * * *', 'site': '*/10 * * * *',
                    'matches-page': '7,37 * * * *', 'yt-videos': '23,53 * * * *', 'ticker': '3 */2 * * *'}
        for name, cron in expected.items():
            with self.subTest(workflow=name):
                self.assertIn('cron: "' + cron + '"', self.text(name))


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name)
        self.calls = []
        self.pages = {status: [{}] for status in readiness.STATUSES}
        self.env = patch.dict(os.environ, {'BLOGGER_BLOG_ID': 'offline-blog'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.clock = patch.object(ep, '_now', side_effect=lambda value=None: value or NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.network = patch('urllib.request.urlopen', side_effect=AssertionError('No network in offline tests'))
        self.network.start()
        self.addCleanup(self.network.stop)

    def transport(self, path, method='GET', data=None, **params):
        self.assertEqual(path, '/posts')
        self.assertEqual(method, 'GET')
        self.assertIsNone(data)
        self.assertEqual(params['view'], 'ADMIN')
        self.assertEqual(params['fetchBodies'], 'true')
        self.calls.append((path, method, copy.deepcopy(params)))
        status = params['status']
        index = int(params.get('pageToken', '0'))
        page = self.pages[status][index]
        if isinstance(page, Exception):
            raise page
        return copy.deepcopy(page)

    def run_report(self):
        with patch.object(sb, '_blogger_request', side_effect=self.transport):
            return readiness.inspect(source_root=self.source)

    def ledger(self, entries):
        path = self.source / LEDGER
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'version': 1, 'blog_id': 'offline-blog', 'entries': entries}))
        return path

    def test_empty_blog_ready_three_and_no_canonical_ledger_created(self):
        report = self.run_report()
        self.assertEqual(report['status'], 'ready')
        self.assertEqual((report['used'], report['remaining']), (0, 3))
        self.assertTrue(report['inventory_complete'])
        self.assertFalse((self.source / LEDGER).exists())
        self.assertEqual([c[2]['status'] for c in self.calls], list(readiness.STATUSES))

    def test_calls_canonical_sports_budget_not_a_replacement_gate(self):
        with patch.object(sb, 'editorial_budget', wraps=sb.editorial_budget) as budget:
            self.run_report()
        budget.assert_called_once_with()

    def test_full_pagination_all_statuses(self):
        for status in readiness.STATUSES:
            self.pages[status] = [
                {'items': [{'id': status + '-1', 'published': '2026-12-01T10:00:00+03:00'}], 'nextPageToken': '1'},
                {'items': [{'id': status + '-2', 'published': '2026-12-01T10:00:00+03:00'}]},
            ]
        report = self.run_report()
        self.assertEqual(report['post_count'], 6)
        self.assertEqual(len(self.calls), 6)
        for status in readiness.STATUSES:
            self.assertEqual(report['statuses'][status], {'pages': 2, 'items': 2, 'complete': True})

    def test_unknown_is_not_mistaken_for_daily_cap(self):
        self.pages['draft'] = [{'items': [{'id': 'unknown', 'updated': NOW.isoformat()}]}]
        report = self.run_report()
        self.assertEqual(report['status'], 'blocked_unknown_creation_dates')
        self.assertEqual(report['unknown_creation_count'], 1)
        self.assertIsNone(report['used'])
        self.assertEqual(report['remaining'], 0)
        self.assertEqual(report['known_used_lower_bound'], 0)
        self.assertNotIn('daily_cap_used', report['blocking_reasons'])
        self.assertFalse(report['updated_used_as_creation'])

    def test_future_and_invalid_published_are_held_without_guessing(self):
        self.pages['scheduled'] = [{'items': [
            {'id': 'future', 'published': '2026-12-04T00:00:00+03:00'},
            {'id': 'invalid', 'published': 'not-a-time', 'updated': '2026-01-01T00:00:00+03:00'},
            {'id': 'naive', 'published': '2026-12-01T00:00:00'},
        ]}]
        report = self.run_report()
        self.assertEqual(report['unknown_creation_count'], 3)
        self.assertEqual({p['creation_evidence'] for p in report['unknown_creation_posts']},
                         {'unknown_future_published', 'unknown_invalid_published'})
        self.assertFalse(report['ready'])

    def test_today_cap_used_is_distinct_and_authoritative(self):
        self.pages['live'] = [{'items': [{'id': str(i), 'published': NOW.isoformat()} for i in range(3)]}]
        report = self.run_report()
        self.assertEqual(report['status'], 'cap_used')
        self.assertEqual((report['used'], report['remaining']), (3, 0))
        self.assertEqual(report['unknown_creation_count'], 0)
        self.assertIn('daily_cap_used', report['blocking_reasons'])

    def test_unknown_and_known_cap_both_reported_without_positive_remaining(self):
        self.pages['live'] = [{'items': [{'id': str(i), 'published': NOW.isoformat()} for i in range(3)]}]
        self.pages['draft'] = [{'items': [{'id': 'unknown'}]}]
        report = self.run_report()
        self.assertEqual(report['status'], 'blocked_unknown_creation_dates')
        self.assertEqual(report['known_used_lower_bound'], 3)
        self.assertEqual(report['remaining'], 0)
        self.assertIsNone(report['used'])
        self.assertEqual(set(report['blocking_reasons']), {'unknown_creation_dates', 'daily_cap_used'})

    def test_all_three_statuses_count_towards_same_cap(self):
        for status in readiness.STATUSES:
            self.pages[status] = [{'items': [{'id': status, 'published': NOW.isoformat()}]}]
        report = self.run_report()
        self.assertEqual(report['used'], 3)
        self.assertEqual(report['remaining'], 0)

    def test_ledger_reservation_carries_forward_and_canonical_bytes_unchanged(self):
        path = self.ledger([{'reservation_id': '00000000-0000-0000-0000-000000000001',
                            'reserved_at': '2026-12-02T10:00:00+03:00', 'state': 'ambiguous'}])
        before = path.read_bytes()
        report = self.run_report()
        self.assertEqual(report['used'], 1)
        self.assertEqual(report['unresolved_reservations'][0]['state'], 'ambiguous')
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(Path(str(path) + '.lock').exists())

    def test_known_id_with_missing_timestamp_uses_ledger_not_guess(self):
        self.ledger([{'reservation_id': '00000000-0000-0000-0000-000000000001',
                      'reserved_at': NOW.isoformat(), 'state': 'succeeded', 'post_id': 'tracked'}])
        self.pages['draft'] = [{'items': [{'id': 'tracked'}]}]
        report = self.run_report()
        self.assertEqual(report['used'], 1)
        self.assertEqual(report['unknown_creation_count'], 0)
        self.assertEqual(report['posts'][0]['creation_evidence'], 'ledger')

    def test_marker_recovery_is_only_on_diagnostic_copy(self):
        marker = {'reservation_id': '00000000-0000-0000-0000-000000000001', 'reserved_at': NOW.isoformat()}
        self.pages['draft'] = [{'items': [{'id': 'marked', 'content': '<!--fc-editorial-v1:' + json.dumps(marker) + '-->'}]}]
        report = self.run_report()
        self.assertEqual(report['used'], 1)
        self.assertEqual(report['unknown_creation_count'], 0)
        self.assertFalse((self.source / LEDGER).exists())

    def test_missing_or_repeated_pagination_is_not_ready(self):
        self.pages['draft'] = [{'items': [], 'nextPageToken': '0'}]
        report = self.run_report()
        self.assertFalse(report['ready'])
        self.assertFalse(report['inventory_complete'])
        self.assertIn('incomplete_inventory', report['blocking_reasons'])
        self.assertIsNone(report['used'])

    def test_remote_error_text_and_post_html_are_never_reported(self):
        secret = 'SECRET-TEST-TOKEN'
        self.pages['live'] = [RuntimeError(secret)]
        report = self.run_report()
        self.assertNotIn(secret, json.dumps(report))
        self.assertFalse(report['ready'])
        self.assertEqual(report['remaining'], 0)

    def test_corrupt_ledger_does_not_prevent_full_diagnostic_inventory(self):
        path = self.ledger([])
        path.write_text('{broken-private-content')
        report = self.run_report()
        self.assertEqual(report['status'], 'blocked_reconciliation')
        self.assertTrue(report['inventory_complete'])
        self.assertFalse(report['ready'])
        self.assertNotIn('broken-private-content', json.dumps(report))
        self.assertEqual(path.read_text(), '{broken-private-content')

    def test_transport_refuses_any_mutation_or_nonposts_endpoint(self):
        transport = unittest.mock.Mock()
        inventory = readiness.Inventory(transport)
        for path, method, body in [('/posts', 'POST', {}), ('/posts/123', 'PATCH', {}),
                                   ('/pages', 'GET', None), ('/posts', 'DELETE', None)]:
            with self.subTest(path=path, method=method):
                with self.assertRaises(ep.PolicyError):
                    inventory.request(path, method, body, status='draft', view='ADMIN')
        transport.assert_not_called()

    def test_json_and_summary_do_not_leak_unexpected_exception_text(self):
        target = self.source / 'out/readiness.json'
        with patch.object(readiness, 'inspect', side_effect=RuntimeError('SECRET-TEST-TOKEN')):
            result = readiness.main(['--out', str(target)])
        report = json.loads(target.read_text())
        self.assertEqual(result, 1)
        self.assertEqual(report['status'], 'diagnostic_error')
        self.assertNotIn('SECRET-TEST-TOKEN', target.read_text())


@unittest.skipUnless(shutil.which('git'), 'git needed for local synthetic repository tests')
class LedgerPersistenceTests(unittest.TestCase):
    """Only temporary local repos/remotes are committed. No production Git writes."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.remote = self.base / 'remote.git'
        self.repo = self.base / 'worker'
        self.git('init', '--bare', '--initial-branch=main', str(self.remote), cwd=self.base)
        self.git('clone', str(self.remote), str(self.repo), cwd=self.base)
        self.git('config', 'user.name', 'offline-fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        (self.repo / 'data').mkdir()
        (self.repo / 'data/unrelated.json').write_text('baseline\n')
        self.git('add', '--', 'data/unrelated.json')
        self.git('commit', '-qm', 'synthetic fixture')
        self.git('push', '-q', 'origin', 'main')

    def git(self, *args, cwd=None, check=True):
        return subprocess.run(['git', *args], cwd=cwd or self.repo, check=check,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def helper(self, check=True):
        return subprocess.run(['bash', str(ROOT / 'tools/commit_editorial_ledger.sh')], cwd=self.repo,
                              env={**os.environ, 'EDITORIAL_LEDGER_RETRY_SECONDS': '0'}, check=check,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_missing_ledger_is_noop(self):
        before = self.git('rev-parse', 'HEAD').stdout
        self.helper()
        self.assertEqual(before, self.git('rev-parse', 'HEAD').stdout)
        self.assertEqual(before, self.git('--git-dir=' + str(self.remote), 'rev-parse', 'main').stdout)

    def test_new_ledger_only_saved_even_with_unrelated_staged_and_lock(self):
        ledger = self.repo / LEDGER
        ledger.write_text('{"offline": "ambiguous"}\n')
        Path(str(ledger) + '.lock').write_text('lock must not be committed')
        unrelated = self.repo / 'data/unrelated.json'
        unrelated.write_text('unrelated-dirty\n')
        self.git('add', '--', 'data/unrelated.json')
        self.helper()
        committed = self.git('--git-dir=' + str(self.remote), 'show', 'main:' + LEDGER.as_posix()).stdout
        self.assertEqual(committed, ledger.read_text())
        paths = self.git('--git-dir=' + str(self.remote), 'show', '--pretty=', '--name-only', 'main').stdout.strip().splitlines()
        self.assertEqual(paths, [LEDGER.as_posix()])
        self.assertEqual(unrelated.read_text(), 'unrelated-dirty\n')
        self.assertEqual(self.git('diff', '--cached', '--name-only').stdout.strip(), 'data/unrelated.json')
        self.assertEqual(self.git('--git-dir=' + str(self.remote), 'show', 'main:data/unrelated.json').stdout, 'baseline\n')

    def test_remote_unrelated_update_preserved_by_normal_rebase(self):
        other = self.base / 'other'
        self.git('clone', str(self.remote), str(other), cwd=self.base)
        self.git('config', 'user.name', 'other', cwd=other)
        self.git('config', 'user.email', 'other@example.invalid', cwd=other)
        (other / 'remote-only.txt').write_text('preserved\n')
        self.git('add', '--', 'remote-only.txt', cwd=other)
        self.git('commit', '-qm', 'other workflow update', cwd=other)
        self.git('push', '-q', 'origin', 'main', cwd=other)
        (self.repo / LEDGER).write_text('{"offline": "receipt"}\n')
        self.helper()
        self.assertEqual(self.git('--git-dir=' + str(self.remote), 'show', 'main:remote-only.txt').stdout, 'preserved\n')
        # The running worker is not reset, checked out, or committed by the helper.
        self.assertFalse((self.repo / 'remote-only.txt').exists())

    def test_ledger_conflict_fails_without_overwriting_remote_or_local_evidence(self):
        path = self.repo / LEDGER
        path.write_text('baseline-ledger\n')
        self.git('add', '--', LEDGER.as_posix())
        self.git('commit', '-qm', 'baseline ledger')
        self.git('push', '-q', 'origin', 'main')
        other = self.base / 'other'
        self.git('clone', str(self.remote), str(other), cwd=self.base)
        self.git('config', 'user.name', 'other', cwd=other)
        self.git('config', 'user.email', 'other@example.invalid', cwd=other)
        (other / LEDGER).write_text('remote-ledger-evidence\n')
        self.git('add', '--', LEDGER.as_posix(), cwd=other)
        self.git('commit', '-qm', 'remote evidence', cwd=other)
        self.git('push', '-q', 'origin', 'main', cwd=other)
        path.write_text('local-uncertain-evidence\n')
        result = self.helper(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(path.read_text(), 'local-uncertain-evidence\n')
        self.assertEqual(self.git('--git-dir=' + str(self.remote), 'show', 'main:' + LEDGER.as_posix()).stdout,
                         'remote-ledger-evidence\n')


if __name__ == '__main__':
    unittest.main()
