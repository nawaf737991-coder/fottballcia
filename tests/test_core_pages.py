"""Offline tests: no real OAuth, Blogger writes, browser login, sports API or LLM."""
import copy
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from tools import maintain_core_pages as core


ROOT = Path(__file__).resolve().parents[1]


def manifest():
    rows = []
    for key in core.KEYS:
        ident, url = core.KNOWN.get(key, ('', ''))
        rows.append({'key': key, 'title': 'صفحة ' + key, 'existing_id': ident or None,
                     'existing_url': url or None,
                     'slug': url.rsplit('/', 1)[-1][:-5] if url else core.NEW[key],
                     'html': '<article dir="rtl"><h1>صفحة ' + key + '</h1><p>نص عربي واضح ومعتمد.</p></article>'})
    return {'target_blog': {'name': 'فوتبولسيا | Footballcia', 'description': 'موقع كرة القدم العربية والعالمية.'},
            'pages': rows}


class FakeBlogger:
    """An in-memory API with pagination, conditional ETags and a separate live set."""
    def __init__(self, missing_status=True):
        self.blog = {'id': '987', 'url': core.SITE + '/', 'name': 'Old native title',
                     'description': 'Old native description', 'customMetadata': {'keep': True},
                     'published': '2010-01-01T00:00:00Z', 'locale': {'language': 'ar'}}
        self.pages = {}
        self.statuses = {}
        self.calls = []
        self.missing_status = missing_status
        self.counter = 0
        for key, (ident, url) in core.KNOWN.items():
            self.add(ident, url, 'Old ' + key, '<p>Old ' + key + '</p>')
        self.add('400', core.page_url('unrelated'), 'Other page', '<p>Must never change</p>')
        self.add('500', core.page_url('draft-unrelated'), 'Unrelated draft', '<p>Draft body</p>', 'DRAFT')
        self.add('600', core.page_url('trashed-unrelated'), 'Unrelated trash', '', 'SOFT_TRASHED')

    def add(self, ident, url, title, body, status='LIVE'):
        page = {'id': str(ident), 'url': url, 'title': title, 'content': body,
                'published': '2015-01-01T00:00:00Z', 'updated': '2026-12-01T00:00:00Z',
                'author': {'id': 'author-1'}, 'blog': {'id': self.blog['id']},
                'selfLink': 'https://www.googleapis.com/blogger/v3/blogs/987/pages/' + str(ident),
                'etag': '"tag-' + str(ident) + '-0"', 'customMetadata': {'keep': ident}}
        if not self.missing_status:
            page['status'] = status
        if status == 'SOFT_TRASHED':
            page['trashed'] = '2026-01-01T00:00:00Z'
        self.pages[str(ident)] = page
        self.statuses[str(ident)] = status
        return page

    def __call__(self, path='', method='GET', data=None, etag='', **params):
        self.calls.append((path, method, copy.deepcopy(data), etag, copy.deepcopy(params)))
        if path == '':
            if method != 'GET':
                raise AssertionError('Blog settings are read-only')
            return copy.deepcopy(self.blog)
        if not (path == '/pages' or path.startswith('/pages/')):
            raise AssertionError('Non-pages endpoint attempted')
        if path == '/pages' and method == 'GET':
            if params.get('fetchBodies') != 'true' or params.get('view') != 'ADMIN':
                raise AssertionError('Full bodies/admin listing required')
            status = params['status'].upper()
            rows = [page for ident, page in self.pages.items() if self.statuses[ident] == status]
            start = int(params.get('pageToken', '0'))
            stop = start + 2  # Force pagination for the live pages.
            result = {'kind': 'blogger#pageList', 'items': copy.deepcopy(rows[start:stop])}
            if stop < len(rows):
                result['nextPageToken'] = str(stop)
            return result
        if path == '/pages' and method == 'POST':
            if set(data) != {'title', 'content'} or params != {'isDraft': 'false'}:
                raise AssertionError('Only title/body and explicit live insert allowed')
            self.counter += 1
            ident = str(700 + self.counter)
            result = self.add(ident, core.page_url(data['title']), data['title'], data['content'])
            return copy.deepcopy(result)
        ident = path.split('/')[-1]
        if method == 'GET':
            return copy.deepcopy(self.pages[ident])
        if method != 'PATCH' or set(data) != {'title', 'content'} or params:
            raise AssertionError('Only title/body PATCH allowed')
        if not etag or etag != self.pages[ident]['etag']:
            raise RuntimeError('Blogger HTTP 412')
        self.pages[ident].update(data)
        self.pages[ident]['updated'] = '2026-12-03T00:00:00Z'
        self.pages[ident]['etag'] = self.pages[ident]['etag'] + '-next'
        return copy.deepcopy(self.pages[ident])

    def writes(self):
        return [call for call in self.calls if call[1] != 'GET']


class CorePageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name) / 'core-pages'
        self.api = FakeBlogger()
        self.data = manifest()
        self.quiet = patch('sys.stdout', new_callable=StringIO)
        self.quiet.start()
        self.addCleanup(self.quiet.stop)
        self.environment = patch.dict(os.environ, {'GITHUB_RUN_ID': '12345', 'GITHUB_RUN_ATTEMPT': '1'})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def prepare(self, upload=True):
        result = core.plan(self.data, self.out, self.api)
        if upload:
            core.backup_uploaded(self.out, '45678')
        return result

    def test_dry_plan_is_readonly_and_backs_up_all_pages_and_native_blog(self):
        result = self.prepare(upload=False)
        self.assertFalse(self.api.writes())
        self.assertEqual(result['page_count_backed_up'], 6)
        self.assertEqual([entry['action'] for entry in result['entries']], ['update'] * 3 + ['create'] * 2)
        self.assertEqual(core.load(self.out / 'backup/blog.json'), self.api.blog)
        for ident, page in self.api.pages.items():
            self.assertEqual(core.load(self.out / ('backup/pages/' + ident + '.json')), page)
            self.assertEqual((self.out / ('backup/pages/' + ident + '.html')).read_text(), page['content'])
        self.assertTrue((self.out / 'backup/list-live-1.json').is_file())
        self.assertEqual({call[4]['status'] for call in self.api.calls if call[0] == '/pages'},
                         {'LIVE', 'DRAFT', 'SOFT_TRASHED'})
        self.assertFalse((self.out / 'apply-receipt.json').exists())
        self.assertTrue(result['native_header_requires_ui'])
        self.assertFalse(result['native_header_changed'])

    def test_only_five_pages_written_and_old_ids_urls_dates_and_status_preserved(self):
        before = copy.deepcopy(self.api.pages)
        blog = copy.deepcopy(self.api.blog)
        self.prepare()
        result = core.apply(self.out, self.api)
        self.assertEqual(len(result['pages']), 5)
        self.assertEqual(self.api.blog, blog)
        self.assertEqual(sum(call[1] == 'POST' for call in self.api.writes()), 2)
        self.assertEqual(sum(call[1] == 'PATCH' for call in self.api.writes()), 5)
        for key, (ident, url) in core.KNOWN.items():
            self.assertEqual(self.api.pages[ident]['url'], url)
            self.assertEqual(core.preserved(before[ident]), core.preserved(self.api.pages[ident]))
        for ident in ('400', '500', '600'):
            self.assertEqual(before[ident], self.api.pages[ident])
        for call in self.api.writes():
            self.assertTrue(call[0] == '/pages' or call[0].startswith('/pages/'))
            self.assertEqual(set(call[2]), {'title', 'content'})
            if call[1] == 'PATCH':
                self.assertTrue(call[3])
                self.assertEqual(call[4], {})
        self.assertEqual([call[2]['title'] for call in self.api.writes() if call[1] == 'POST'],
                         ['terms-of-use', 'disclaimer'])
        actual = core.load(self.out / 'manifest-actual.json')
        self.assertEqual(actual['target_blog'], self.data['target_blog'])
        self.assertEqual(actual['native_blog_before'], {'name': blog['name'], 'description': blog['description']})
        self.assertTrue(core.load(self.out / 'apply-receipt.json')['complete'])
        self.assertTrue(all(page['verified_live'] and page['posthash'] for page in actual['pages']))

    def test_rerun_apply_is_idempotent(self):
        self.prepare()
        first = core.apply(self.out, self.api)
        count = len(self.api.writes())
        second = core.apply(self.out, self.api)
        self.assertEqual(first['pages'], second['pages'])
        self.assertEqual(len(self.api.writes()), count)

    def test_new_workflow_plan_reuses_existing_new_pages_by_slug_and_final_name(self):
        self.prepare()
        core.apply(self.out, self.api)
        next_out = Path(self.temp.name) / 'next-run'
        count = len(self.api.writes())
        plan = core.plan(self.data, next_out, self.api)
        self.assertEqual([entry['action'] for entry in plan['entries']], ['noop'] * 5)
        core.backup_uploaded(next_out, '999')
        core.apply(next_out, self.api)
        self.assertEqual(len(self.api.writes()), count)

    def test_apply_requires_prior_uploaded_backup_before_even_reading_api(self):
        self.prepare(upload=False)
        self.api.calls.clear()
        with self.assertRaises(FileNotFoundError):
            core.apply(self.out, self.api)
        self.assertEqual(self.api.calls, [])

    def test_backup_receipt_is_plan_bound(self):
        self.prepare()
        plan = core.load(self.out / 'plan.json')
        plan['entries'][0]['row']['html'] = '<p>تحوير</p>'
        core.dump(self.out / 'plan.json', plan)
        self.api.calls.clear()
        with self.assertRaisesRegex(ValueError, 'plan-bound'):
            core.apply(self.out, self.api)
        self.assertEqual(self.api.calls, [])

    def test_backup_all_pages_or_native_blog_tamper_blocks_before_api(self):
        self.prepare()
        (self.out / 'backup/blog.json').write_text('{}')
        self.api.calls.clear()
        with self.assertRaisesRegex(ValueError, 'backup changed or missing'):
            core.apply(self.out, self.api)
        self.assertEqual(self.api.calls, [])

    def test_missing_unrelated_page_backup_also_blocks(self):
        self.prepare()
        (self.out / 'backup/pages/500.json').unlink()
        with self.assertRaisesRegex(ValueError, 'backup changed or missing'):
            core.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_receipt_from_another_run_or_attempt_is_not_accepted(self):
        self.prepare()
        with patch.dict(os.environ, {'GITHUB_RUN_ATTEMPT': '2'}):
            self.api.calls.clear()
            with self.assertRaisesRegex(ValueError, 'exact run/attempt'):
                core.apply(self.out, self.api)
            self.assertEqual(self.api.calls, [])
            with self.assertRaisesRegex(ValueError, 'exact workflow run'):
                core.backup_uploaded(self.out, '777')

    def test_backup_upload_requires_numeric_artifact_id(self):
        self.prepare(upload=False)
        for ident in (None, '', 'abc', 'https://example.test/123'):
            with self.subTest(ident=ident), self.assertRaises(ValueError):
                core.backup_uploaded(self.out, ident)

    def test_concurrent_title_body_and_url_edits_each_abort_without_writes(self):
        self.prepare()
        ident = core.KNOWN['about'][0]
        before = copy.deepcopy(self.api.pages[ident])
        for field, value in [('title', 'Manual title'), ('content', '<p>Manual edit</p>'),
                             ('url', core.page_url('moved-manually'))]:
            self.api.pages[ident] = dict(before, **{field: value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                core.apply(self.out, self.api)
            self.assertFalse(self.api.writes())
        self.api.pages[ident] = before

    def test_concurrent_publication_date_edit_aborts(self):
        self.prepare()
        self.api.pages[core.KNOWN['about'][0]]['published'] = '2026-12-03T00:00:00Z'
        with self.assertRaisesRegex(ValueError, 'publication date'):
            core.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_etag_guard_blocks_edit_after_fresh_get(self):
        self.prepare()
        real = self.api
        ident = core.KNOWN['about'][0]

        def race(path='', method='GET', data=None, etag='', **params):
            if method == 'PATCH':
                real.pages[ident]['etag'] = '"manual-race"'
                real.pages[ident]['content'] = '<p>Manual edit between GET and PATCH</p>'
            return real(path, method, data, etag=etag, **params)

        with self.assertRaisesRegex(RuntimeError, '412'):
            core.apply(self.out, race)
        self.assertEqual(real.pages[ident]['content'], '<p>Manual edit between GET and PATCH</p>')
        self.assertFalse(core.load(self.out / 'apply-receipt.json')['complete'])

    def test_no_fresh_etag_means_no_unguarded_patch(self):
        self.prepare()
        self.api.pages[core.KNOWN['about'][0]].pop('etag')
        with self.assertRaisesRegex(ValueError, 'ETag missing'):
            core.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_missing_status_is_accepted_only_with_matching_live_id_and_body(self):
        self.prepare()
        core.apply(self.out, self.api)
        self.assertTrue(all('status' not in p for p in self.api.pages.values()))
        self.assertTrue(core.load(self.out / 'apply-receipt.json')['complete'])

    def test_missing_status_without_live_list_membership_is_not_treated_as_live(self):
        self.prepare()
        self.api.statuses[core.KNOWN['about'][0]] = 'DRAFT'
        with self.assertRaisesRegex(ValueError, 'Live LIST'):
            core.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_live_list_body_must_match_get_body(self):
        self.prepare()
        real = self.api

        def inconsistent(path='', method='GET', data=None, etag='', **params):
            result = real(path, method, data, etag=etag, **params)
            if path == '/pages' and params['status'] == 'LIVE':
                for row in result['items']:
                    if row['id'] == core.KNOWN['about'][0]:
                        row['content'] = '<p>Wrong listing body</p>'
            return result

        with self.assertRaisesRegex(ValueError, 'Live LIST'):
            core.apply(self.out, inconsistent)
        self.assertFalse(self.api.writes())

    def test_explicit_draft_cannot_be_modified(self):
        self.api = FakeBlogger(missing_status=False)
        self.prepare()
        self.api.pages[core.KNOWN['about'][0]]['status'] = 'DRAFT'
        self.api.statuses[core.KNOWN['about'][0]] = 'DRAFT'
        with self.assertRaisesRegex(ValueError, 'not live'):
            core.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_fresh_get_before_every_patch_and_write_receipt_before_next_api_request(self):
        self.prepare()
        real = self.api
        successful_writes = []
        gets = set()

        def observe(path='', method='GET', data=None, etag='', **params):
            if successful_writes:
                receipt = core.load(self.out / 'apply-receipt.json')
                self.assertEqual(len(receipt['writes']), len(successful_writes))
                self.assertEqual(receipt['writes'][-1]['operation'], successful_writes[-1])
            if method == 'GET' and path.startswith('/pages/'):
                gets.add(path)
            if method == 'PATCH':
                self.assertIn(path, gets)
                gets.remove(path)
            result = real(path, method, data, etag=etag, **params)
            if method in ('POST', 'PATCH'):
                successful_writes.append('create' if method == 'POST' else 'patch')
            return result

        core.apply(self.out, observe)
        self.assertEqual(len(successful_writes), 7)

    def test_successful_create_is_receipted_even_if_returned_body_is_invalid(self):
        self.prepare()
        real = self.api

        def wrong_body(path='', method='GET', data=None, etag='', **params):
            result = real(path, method, data, etag=etag, **params)
            if method == 'POST':
                real.pages[result['id']]['content'] = '<p>Unexpected server rewrite</p>'
                result['content'] = '<p>Unexpected server rewrite</p>'
            return result

        with self.assertRaisesRegex(ValueError, 'Created page body differs'):
            core.apply(self.out, wrong_body)
        receipt = core.load(self.out / 'apply-receipt.json')
        self.assertEqual(receipt['writes'][-1]['operation'], 'create')
        self.assertEqual(receipt['writes'][-1]['url'], core.page_url('terms-of-use'))
        self.assertEqual(sum(call[1] == 'POST' for call in real.calls), 1)

    def test_interruption_after_create_resumes_english_title_without_a_second_post(self):
        self.prepare()
        real = self.api
        interrupted = False

        def interrupt(path='', method='GET', data=None, etag='', **params):
            nonlocal interrupted
            if path == '/pages/701' and method == 'PATCH' and not interrupted:
                interrupted = True
                raise RuntimeError('Simulated temporary failure before Arabic title PATCH')
            return real(path, method, data, etag=etag, **params)

        with self.assertRaises(RuntimeError):
            core.apply(self.out, interrupt)
        self.assertEqual(real.pages['701']['title'], 'terms-of-use')
        self.assertEqual(core.load(self.out / 'apply-receipt.json')['writes'][-1]['operation'], 'create')
        core.apply(self.out, real)
        self.assertEqual(sum(call[1] == 'POST' for call in real.calls), 2)
        self.assertEqual(real.pages['701']['title'], self.data['pages'][3]['title'])
        self.assertTrue(core.load(self.out / 'apply-receipt.json')['complete'])

    def test_ambiguous_post_success_recovered_by_listing_and_never_blindly_retried(self):
        self.prepare()
        real = self.api
        failed = False

        def uncertain(path='', method='GET', data=None, etag='', **params):
            nonlocal failed
            result = real(path, method, data, etag=etag, **params)
            if method == 'POST' and not failed:
                failed = True
                raise TimeoutError('Response lost after server inserted page')
            return result

        with self.assertRaises(TimeoutError):
            core.apply(self.out, uncertain)
        self.assertEqual(sum(call[1] == 'POST' for call in real.calls), 1)
        core.apply(self.out, real)
        self.assertEqual(sum(call[1] == 'POST' for call in real.calls), 2)
        receipt = core.load(self.out / 'apply-receipt.json')
        self.assertEqual(receipt['recovered_creates'][0]['id'], '701')
        self.assertNotIn('pending_create', receipt)
        self.assertTrue(receipt['complete'])

    def test_uncertain_post_not_found_aborts_rerun_instead_of_second_post(self):
        self.prepare()
        real = self.api
        attempts = []

        def uncertain(path='', method='GET', data=None, etag='', **params):
            if method == 'POST':
                attempts.append(path)
                raise TimeoutError('Unknown insert outcome')
            return real(path, method, data, etag=etag, **params)

        with self.assertRaises(TimeoutError):
            core.apply(self.out, uncertain)
        with self.assertRaisesRegex(ValueError, 'no second POST'):
            core.apply(self.out, uncertain)
        self.assertEqual(attempts, ['/pages'])

    def test_foreign_same_name_page_at_unexpected_url_aborts_dry(self):
        self.api.add('800', core.page_url('foreign-terms'), self.data['pages'][3]['title'], '<p>Foreign content</p>')
        with self.assertRaisesRegex(ValueError, 'Foreign same-name'):
            self.prepare(upload=False)
        self.assertFalse(self.api.writes())

    def test_foreign_same_name_page_appearing_after_plan_aborts_without_duplicate_post(self):
        self.prepare()
        self.api.add('800', core.page_url('foreign-terms'), 'terms-of-use', '<p>Foreign content</p>')
        with self.assertRaisesRegex(ValueError, 'Foreign same-name'):
            core.apply(self.out, self.api)
        self.assertFalse(any(call[1] == 'POST' for call in self.api.calls))
        self.assertEqual(self.api.pages['800']['content'], '<p>Foreign content</p>')

    def test_established_id_at_wrong_url_aborts_and_never_creates_replacement(self):
        self.api.pages[core.KNOWN['about'][0]]['url'] = core.page_url('not-approved')
        with self.assertRaisesRegex(ValueError, 'ID/URL mismatch'):
            self.prepare(upload=False)
        self.assertFalse(self.api.writes())

    def test_nonempty_body_and_arabic_title_required_before_network(self):
        for field, value in [('html', ''), ('html', '   '), ('html', '<!-- hidden --><p> </p>'),
                             ('html', '<script>onlyCode()</script>'), ('title', ''), ('title', 'English only')]:
            data = manifest()
            data['pages'][0][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                core.plan(data, self.out, self.api)
            self.assertEqual(self.api.calls, [])

    def test_pin_id_url_and_new_page_slug_and_reject_partial_or_duplicate_manifest(self):
        cases = []
        for field, value in [('existing_id', '123'), ('existing_url', core.page_url('wrong'))]:
            data = manifest()
            data['pages'][0][field] = value
            cases.append(data)
        data = manifest()
        data['pages'][3]['slug'] = 'unapproved-terms'
        cases.append(data)
        data = manifest()
        data['pages'][3]['existing_id'] = '123'
        cases.append(data)
        data = manifest()
        data['pages'].pop()
        cases.append(data)
        data = manifest()
        data['pages'][-1] = data['pages'][0]
        cases.append(data)
        for data in cases:
            with self.subTest(data=data), self.assertRaises(ValueError):
                core.plan(data, self.out, self.api)
        self.assertEqual(self.api.calls, [])

    def test_repeated_pagination_token_aborts(self):
        def repeated(path='', method='GET', data=None, etag='', **params):
            return {'items': [], 'nextPageToken': 'same-token'}
        with self.assertRaisesRegex(ValueError, 'Repeated pagination'):
            core.listing(repeated, 'LIVE')

    def test_incomplete_body_listing_aborts_instead_of_ignoring_page(self):
        def no_bodies(*args, **kwargs):
            return {'items': [{'id': '123', 'title': 'Hidden body'}]}
        with self.assertRaisesRegex(ValueError, 'omitted a body'):
            core.listing(no_bodies, 'LIVE')

    def test_final_all_five_api_readback_catches_last_moment_edit(self):
        self.prepare()
        real = self.api
        reads_after_all_updates = 0

        def last_edit(path='', method='GET', data=None, etag='', **params):
            nonlocal reads_after_all_updates
            if len(real.writes()) == 7 and path.startswith('/pages/') and method == 'GET':
                reads_after_all_updates += 1
                if reads_after_all_updates == 2:
                    real.pages[core.KNOWN['about'][0]]['content'] = '<p>Last-minute manual edit</p>'
            return real(path, method, data, etag=etag, **params)

        with self.assertRaisesRegex(ValueError, 'Final all-five'):
            core.apply(self.out, last_edit)
        self.assertFalse(core.load(self.out / 'apply-receipt.json')['complete'])
        self.assertFalse((self.out / 'manifest-actual.json').exists())

    def test_plan_cannot_overwrite_an_existing_run_or_backup(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, 'Output already contains a run'):
            core.plan(self.data, self.out, self.api)


class WireScopeTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'BLOGGER_BLOG_ID': '987', 'GOOGLE_CLIENT_ID': 'client',
                                          'GOOGLE_CLIENT_SECRET': 'secret', 'GOOGLE_REFRESH_TOKEN': 'refresh'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.api = core.BloggerAPI()
        self.api.token = 'test-access-token'

    def test_api_allowlist_denies_articles_blog_patch_and_non_content_payloads_before_network(self):
        bad = [('/posts', 'POST', {'title': 'x', 'content': 'y'}, {}),
               ('/posts/123', 'PATCH', {'title': 'x', 'content': 'y'}, {}),
               ('', 'PATCH', {'name': 'x', 'description': 'y'}, {}),
               ('/pages/123/publish', 'POST', {}, {}),
               ('/pages/123', 'DELETE', None, {}),
               ('/pages/123', 'PATCH', {'title': 'x', 'content': 'y', 'published': 'z'}, {'etag': 'e'}),
               ('/pages/123', 'PATCH', {'title': 'x', 'content': 'y'}, {}),
               ('/pages/123', 'PATCH', {'title': 'x', 'content': 'y'}, {'etag': 'e', 'publish': 'true'}),
               ('/pages', 'POST', {'title': 'x', 'content': 'y'}, {'isDraft': 'true'}),
               ('/pages', 'POST', {'title': 'x', 'content': ''}, {'isDraft': 'false'})]
        with patch.object(core, 'urlopen') as network:
            for path, method, data, kwargs in bad:
                with self.subTest(path=path, method=method), self.assertRaises(ValueError):
                    self.api(path, method, data, **kwargs)
            network.assert_not_called()

    def test_http_conditional_patch_sends_if_match_and_never_retries(self):
        failure = HTTPError('https://example.test', 412, 'Precondition failed', {}, None)
        with patch.object(core, 'urlopen', side_effect=failure) as network:
            with self.assertRaisesRegex(RuntimeError, '412'):
                self.api('/pages/123', 'PATCH', {'title': 'عربي', 'content': '<p>نص</p>'}, etag='"fresh-etag"')
        self.assertEqual(network.call_count, 1)
        request = network.call_args.args[0]
        self.assertEqual(request.get_method(), 'PATCH')
        self.assertEqual(request.get_header('If-match'), '"fresh-etag"')
        self.assertEqual(request.full_url, 'https://www.googleapis.com/blogger/v3/blogs/987/pages/123')
        self.assertEqual(set(json.loads(request.data)), {'title', 'content'})

    def test_insert_network_timeout_never_retries(self):
        with patch.object(core, 'urlopen', side_effect=TimeoutError('ambiguous')) as network:
            with self.assertRaises(TimeoutError):
                self.api('/pages', 'POST', {'title': 'terms-of-use', 'content': '<p>نص</p>'}, isDraft='false')
        self.assertEqual(network.call_count, 1)
        self.assertTrue(network.call_args.args[0].full_url.endswith('/pages?isDraft=false'))

    def test_workflow_manual_default_dry_minimal_permissions_and_upload_before_apply(self):
        text = (ROOT / '.github/workflows/core-pages.yml').read_text()
        self.assertIn('workflow_dispatch:', text)
        self.assertIn("default: '1'", text)
        self.assertIn('contents: read', text)
        self.assertIn('group: seo-posts', text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertIn("github.event_name == 'workflow_dispatch'", text)
        for forbidden in ('schedule:', 'push:', 'pull_request:', 'workflow_call:', 'contents: write',
                          'API_FOOTBALL_KEY', 'ANTHROPIC_API_KEY', 'GEMINI_API_KEY', 'git push', 'git commit'):
            self.assertNotIn(forbidden, text)
        for secret in ('BLOGGER_BLOG_ID', 'GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'GOOGLE_REFRESH_TOKEN'):
            self.assertEqual(text.count('secrets.' + secret + ' '), 1)
        upload = text.index('uses: actions/upload-artifact@v4')
        marker = text.index('maintain_core_pages.py backup-uploaded')
        apply = text.index('maintain_core_pages.py apply')
        self.assertLess(upload, marker)
        self.assertLess(marker, apply)
        self.assertEqual(text.count("if: success() && inputs.dry == '0'"), 2)
        self.assertIn('if: always()', text)
        self.assertIn('persist-credentials: false', text)


if __name__ == '__main__':
    unittest.main()
