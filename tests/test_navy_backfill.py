import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import navy_backfill as nb


class NavyBackfillTests(unittest.TestCase):
    def post(self, post_id='123', **extra):
        result = dict(id=post_id, title='هل تغيّر الدوري الإنجليزي الممتاز؟',
                      url='https://www.fottballcia.com/2026/12/example-' + post_id + '.html',
                      published='2026-12-01T21:17:32.000+03:00', updated='2026-12-01T21:17:33.000+03:00',
                      labels=['الدوري الإنجليزي الممتاز'], status='LIVE', etag='etag-' + post_id,
                      content='<div class="post-cover"><img src="https://example.com/old.jpg"></div><p>نص المقال كما هو.</p>')
        result.update(extra)
        return result

    def ready(self, directory, posts=None, **kwargs):
        with patch.object(nb, 'all_live', return_value=posts or [self.post()]):
            nb.plan_run(directory, **kwargs)
        plan = nb.load(directory / 'plan.json')
        nb.dump(directory / 'assets-ready.json', {'plan_sha256': nb.digest((directory / 'plan.json').read_bytes())})
        return plan

    def test_plan_is_read_only_and_saves_complete_before(self):
        post = self.post()
        with tempfile.TemporaryDirectory() as temp, patch.object(nb, 'api') as api:
            directory = Path(temp)
            plan = self.ready(directory, [post])
            api.assert_not_called()
            self.assertEqual(nb.load(directory / 'before/123.json'), post)
            self.assertEqual(nb.load(directory / 'before/all-live-posts.json'), [post])
            self.assertEqual(plan['candidate_count'], 1)
            self.assertEqual(plan['items'][0]['render']['date_text'], '2026-12-01')

    def test_priority_and_limit_do_not_expand_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            plan = self.ready(Path(temp), [self.post('123'), self.post('456')], limit=1, priority='456')
            self.assertEqual([p['id'] for p in plan['items']], ['456'])
            self.assertEqual(plan['live_count'], 2)

    def test_existing_new_covers_are_skipped(self):
        post = self.post(content='<img src="' + nb.ASSET_BASE + '123.jpg" data-cover="navy-v1"><p>keep</p>')
        with tempfile.TemporaryDirectory() as temp:
            plan = self.ready(Path(temp), [post])
            self.assertEqual(plan['candidate_count'], 0)
            self.assertEqual(plan['already_navy'], ['123'])

    def test_publication_day_converts_timezone_without_changing_post(self):
        post = self.post(published='2026-08-01T22:30:00Z')
        self.assertEqual(nb.cover_parameters(post)['date_text'], '2026-08-02')
        self.assertEqual(post['published'], '2026-08-01T22:30:00Z')

    def test_apply_sends_only_content_with_original_etag(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            plan = self.ready(directory)
            expected = (directory / 'planned-content/123.html').read_text()
            updated = self.post(content=expected, updated='2026-12-02T00:00:00Z')
            with patch.object(nb, 'api', return_value=updated) as api:
                nb.apply_run(directory)
            api.assert_called_once_with('/posts/123', 'PATCH', {'content': expected}, etag='etag-123')
            self.assertEqual(nb.journal_rows(directory)[0]['status'], 'applied')
            self.assertTrue(nb.journal_rows(directory)[0]['published_unchanged'])
            with patch.object(nb, 'api') as api:
                nb.apply_run(directory)
            api.assert_not_called()

    def test_missing_readiness_prevents_all_mutations(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.ready(directory)
            (directory / 'assets-ready.json').unlink()
            with patch.object(nb, 'api') as api, self.assertRaises(FileNotFoundError):
                nb.apply_run(directory)
            api.assert_not_called()

    def test_modified_plan_or_content_is_rejected_before_patch(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.ready(directory)
            (directory / 'planned-content/123.html').write_text('<p>unauthorized content</p>')
            with patch.object(nb, 'api') as api, self.assertRaisesRegex(RuntimeError, 'HTML changed'):
                nb.apply_run(directory)
            api.assert_not_called()

    def test_missing_etag_gets_fresh_post_and_rejects_concurrent_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.ready(directory, [self.post(etag='')])
            changed = self.post(content='<p>someone edited the article</p>', etag='fresh')
            with patch.object(nb, 'api', return_value=changed) as api, self.assertRaisesRegex(RuntimeError, 'Concurrent'):
                nb.apply_run(directory)
            self.assertEqual(api.call_count, 1)
            self.assertEqual(api.call_args.args, ('/posts/123',))

    def test_post_metadata_cannot_change(self):
        original = self.post()
        for field in ('title', 'url', 'published', 'labels'):
            changed = copy.deepcopy(original)
            changed[field] = ['other'] if field == 'labels' else 'other'
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, 'metadata'):
                nb.assert_preserved(original, changed)
        with self.assertRaisesRegex(RuntimeError, 'no longer LIVE'):
            nb.assert_preserved(original, self.post(status='DRAFT'))

    def test_verification_covers_every_applied_post(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.ready(directory)
            expected = (directory / 'planned-content/123.html').read_text()
            updated = self.post(content=expected)
            with patch.object(nb, 'api', return_value=updated):
                nb.apply_run(directory)
            with patch.object(nb, 'all_live', return_value=[updated]):
                nb.verify_run(directory)
            result = nb.load(directory / 'verification.json')
            self.assertEqual(result['verified'], 1)
            self.assertEqual(result['remaining'], 0)
            self.assertTrue(result['metadata_unchanged'])

    def test_all_live_follows_every_page_and_only_requests_live(self):
        replies = [dict(items=[self.post()], nextPageToken='page-2'), dict(items=[self.post('456')])]
        with patch.object(nb, 'api', side_effect=replies) as api:
            posts = nb.all_live()
        self.assertEqual([p['id'] for p in posts], ['123', '456'])
        self.assertEqual(api.call_count, 2)
        for call in api.call_args_list:
            self.assertEqual(call.args, ('/posts',))
            self.assertEqual(call.kwargs['status'], 'live')
            self.assertEqual(call.kwargs['fetchBodies'], 'true')


if __name__ == '__main__':
    unittest.main()
