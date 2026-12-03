"""Offline only: all HTTP/OAuth and Blogger resources are mocked."""
import copy
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from tools import repair_brand_identity as brand

ROOT = Path(__file__).resolve().parents[1]


class FakeBlogger:
    def __init__(self, missing_status=True):
        self.blog = {'id': '987', 'url': brand.SITE + '/', 'name': 'Footballcia',
                     'description': 'native description', 'customMetadata': {'preserve': True},
                     'posts': {'totalItems': 2}}
        self.rows, self.statuses, self.calls = {}, {}, []
        self.missing_status = missing_status
        self.add('posts', '101', '<p>عالم المستديرة نص أصلي.</p>', 'LIVE')
        self.add('posts', '102', '<p>عالم المستديره مسودة خاصة.</p>', 'DRAFT')
        self.add('posts', '103', '<p>تحليل أصلي فوتبولسيا.</p>', 'SCHEDULED')
        self.add('posts', '104', '<a href="https://example.test/عالم المستديرة">Footballcia</a>', 'LIVE')
        self.add('pages', '201', '<img src="https://img.test/original.jpg" alt="عالم المستديرة">', 'LIVE')
        self.add('pages', '202', '<p>الخصوصية Footballcia</p>', 'DRAFT')
        self.add('pages', '203', '<p>عالم المستديرة</p>', 'SOFT_TRASHED')

    def add(self, collection, ident, content, status):
        url = brand.SITE + ('/2026/12/' if collection == 'posts' else '/p/') + ident + '.html'
        row = {'id': ident, 'url': url, 'title': 'عنوان ثابت ' + ident, 'content': content,
               'published': '2026-12-01T00:00:00Z', 'updated': '2026-12-02T00:00:00Z',
               'author': {'id': '7', 'displayName': 'عالم المستديرة'}, 'labels': ['تصنيف ثابت'],
               'blog': {'id': '987'}, 'etag': '"etag-' + ident + '"',
               'customMetaData': {'do-not-edit': True}}
        if not self.missing_status:
            row['status'] = status
        if status == 'SOFT_TRASHED':
            row['trashed'] = '2026-12-02T00:00:00Z'
        key = collection + '/' + ident
        self.rows[key], self.statuses[key] = row, status
        return row

    def __call__(self, path='', method='GET', data=None, etag='', **params):
        self.calls.append((path, method, copy.deepcopy(data), etag, copy.deepcopy(params)))
        if path == '':
            if method != 'GET':
                raise AssertionError('Blog settings must be read-only')
            return copy.deepcopy(self.blog)
        if path in ('/posts', '/pages'):
            if method != 'GET':
                raise AssertionError('No insertion or deletion')
            if (params.get('view') != 'ADMIN' or params.get('fetchBodies') != 'true' or
                    params.get('maxResults') != 100):
                raise AssertionError('Full ADMIN listing at 100 results required')
            if path == '/posts' and params.get('orderBy') != 'updated':
                raise AssertionError('Updated-order Posts pagination required')
            collection, status = path[1:], params['status']
            rows = [row for key, row in self.rows.items()
                    if key.startswith(collection + '/') and self.statuses[key] == status]
            start = int(params.get('pageToken', '0'))
            stop = start + 1  # Force pagination even with a tiny fixture.
            result = {'items': copy.deepcopy(rows[start:stop])}
            if stop < len(rows):
                result['nextPageToken'] = str(stop)
            return result
        key = path.lstrip('/')
        if key not in self.rows:
            raise AssertionError('Unapproved endpoint')
        if method == 'GET':
            if params != {'view': 'ADMIN'}:
                raise AssertionError('ADMIN individual GET required')
            return copy.deepcopy(self.rows[key])
        if method != 'PATCH' or set(data) != {'content'} or params:
            raise AssertionError('Only content PATCH is allowed')
        if not etag or etag != self.rows[key].get('etag'):
            raise RuntimeError('Blogger HTTP 412')
        self.rows[key]['content'] = data['content']
        self.rows[key]['etag'] = etag + '-next'
        self.rows[key]['updated'] = '2026-12-03T00:00:00Z'
        return copy.deepcopy(self.rows[key])

    def writes(self):
        return [call for call in self.calls if call[1] != 'GET']


class RewriteTests(unittest.TestCase):
    def test_exact_two_literals_only_in_plaintext_alt_and_schema(self):
        before = ('<p>بقلم عالم المستديرة — نص أصلي، 123.</p>\r\n'
                  '<img src="https://img.test/cover.jpg" alt="عالم المستديره">'
                  '<script type="application/ld+json">{"author":{"name":"عالم المستديرة"}}</script>')
        after, edits, protected = brand.rewrite(before)
        expected = before.replace(brand.OLD[0], brand.BRAND).replace(brand.OLD[1], brand.BRAND)
        self.assertEqual(after, expected)
        self.assertEqual(len(edits), 3)
        self.assertEqual(protected, 0)
        rebuilt, cursor = [], 0
        for edit in edits:
            self.assertIn(edit['old'], brand.OLD)
            self.assertEqual(edit['new'], brand.BRAND)
            rebuilt.extend((before[cursor:edit['start']], edit['new']))
            cursor = edit['end']
        rebuilt.append(before[cursor:])
        self.assertEqual(after, ''.join(rebuilt))

    def test_all_hyperlinks_cover_embeds_and_url_text_preserved(self):
        before = ('<a href="https://example.test/عالم المستديرة">عالم المستديرة</a>'
                  '<img SRC=\'https://img.test/عالم المستديره.jpg\' alt="عالم المستديره">'
                  '<iframe src="https://video.test/x" data-src="https://embed.test/x"></iframe>'
                  '<a href="/p/عالم المستديرة">link</a>'
                  '<img srcset="https://img.test/عالم المستديرة 1x, https://img.test/x 2x">'
                  '<p>https://example.test/عالم%20المستديرة Footballcia</p>'
                  '<style>.x{background:url("https://img.test/عالم المستديرة")}</style>')
        after, edits, protected = brand.rewrite(before)
        self.assertEqual(len(edits), 2)
        self.assertEqual(protected, 5)
        self.assertIn('>Footballcia</a>', after)
        self.assertIn('alt="Footballcia"', after)
        for pattern in (brand.ATTR_URL, brand.CSS_URL):
            self.assertEqual([m.group() for m in pattern.finditer(before)],
                             [m.group() for m in pattern.finditer(after)])

    def test_json_escaped_arabic_replaced_without_json_reserialization(self):
        escaped = json.dumps(brand.OLD[0], ensure_ascii=True)[1:-1]
        before = '<script>{ "author" : { "name" : "' + escaped + '" }, "n":1 }</script>'
        after, edits, protected = brand.rewrite(before)
        self.assertEqual(after, before.replace(escaped, brand.BRAND))
        self.assertEqual(len(edits), 1)
        self.assertEqual(protected, 0)
        uppercase = escaped.replace('064a', '064A')
        self.assertEqual(brand.rewrite(uppercase)[0], brand.BRAND)

    def test_escaped_json_url_with_brand_preserved(self):
        escaped = json.dumps(brand.OLD[0], ensure_ascii=True)[1:-1]
        # A valid URL has an encoded space; exact full brand cannot occur here.
        url = 'https:\\/\\/example.test/' + escaped.replace(' ', '%20')
        before = '{"url":"' + url + '","name":"' + escaped + '"}'
        self.assertEqual(brand.rewrite(before)[0], before.replace('"name":"' + escaped, '"name":"Footballcia'))

    def test_existing_brand_near_spellings_and_ordinary_prose_unchanged(self):
        before = '<p>Footballcia فوتبولسيا عالم  المستديرة عالم المستديرات، خبر 600 كلمة.</p>'
        self.assertEqual(brand.rewrite(before), (before, [], 0))

    def test_quoted_data_mailto_and_unicode_encoded_uri_values_never_change(self):
        escaped = json.dumps(brand.OLD[0], ensure_ascii=True)[1:-1]
        urls = ['data:image/svg+xml,<svg><text>عالم المستديرة</text></svg>',
                'mailto:عالم المستديرة@example.test',
                'https\\u003a\\u002f\\u002fexample.test/' + escaped,
                'blob:https://example.test/عالم المستديرة']
        for url in urls:
            before = '{"url":"' + url + '","name":"عالم المستديرة"}'
            with self.subTest(url=url):
                after, edits, protected = brand.rewrite(before)
                self.assertEqual(after, '{"url":"' + url + '","name":"Footballcia"}')
                self.assertEqual(len(edits), 1)
                self.assertEqual(protected, 1)

    def test_idempotent_even_with_existing_replacement_tokens(self):
        before = 'Footballcia عالم المستديرة Footballcia عالم المستديره'
        after = brand.rewrite(before)[0]
        self.assertEqual(brand.rewrite(after), (after, [], 0))
        self.assertEqual(after, 'Footballcia Footballcia Footballcia Footballcia')


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name) / 'run'
        self.api = FakeBlogger()
        self.stdout = patch('sys.stdout', new_callable=StringIO)
        self.output = self.stdout.start()
        self.addCleanup(self.stdout.stop)
        self.env = patch.dict(os.environ, {'GITHUB_RUN_ID': '12345', 'GITHUB_RUN_ATTEMPT': '1'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def prepare(self, upload=True):
        result = brand.plan(self.out, self.api)
        if upload:
            brand.backup_uploaded(self.out, '45678')
        return result

    def test_plan_readonly_full_pagination_all_statuses_full_json_and_exact_html(self):
        planned = self.prepare(upload=False)
        self.assertFalse(self.api.writes())
        self.assertEqual(len(planned['entries']), 7)
        self.assertEqual(planned['counts']['posts']['scanned'], 4)
        self.assertEqual(planned['counts']['pages']['scanned'], 3)
        self.assertEqual(planned['counts']['posts']['planned'], 2)
        self.assertEqual(planned['counts']['pages']['planned'], 1)
        self.assertEqual(brand.load(self.out / 'backup/blog.json'), self.api.blog)
        for key, row in self.api.rows.items():
            self.assertEqual(brand.load(self.out / ('backup/' + key + '.json')), row)
            self.assertEqual((self.out / ('backup/' + key + '.html')).read_bytes(), row['content'].encode())
        self.assertTrue((self.out / 'backup/lists/posts-LIVE-1.json').exists())
        statuses = {(c[0], c[4]['status']) for c in self.api.calls if c[0] in ('/posts', '/pages')}
        self.assertEqual(statuses, {('/' + collection, status) for collection, values in brand.STATUSES.items() for status in values})
        self.assertNotIn('مسودة خاصة', self.output.getvalue())
        self.assertNotIn('عنوان ثابت', self.output.getvalue())
        self.assertFalse((self.out / 'backup-receipt.json').exists())

    def test_content_only_patches_preserve_metadata_links_images_and_all_lifecycle(self):
        before, blog = copy.deepcopy(self.api.rows), copy.deepcopy(self.api.blog)
        self.prepare()
        result = brand.apply(self.out, self.api)
        self.assertEqual(result['applied'], ['posts/101', 'posts/102', 'pages/201'])
        self.assertEqual(len(self.api.writes()), 3)
        self.assertTrue(result['complete'])
        self.assertEqual(self.api.blog, blog)
        for key, row in self.api.rows.items():
            for field, value in before[key].items():
                if field not in ('content', 'updated', 'etag'):
                    self.assertEqual(row[field], value, (key, field))
            self.assertEqual(row['content'], brand.rewrite(before[key]['content'])[0]
                             if key in result['applied'] else before[key]['content'])
        for call in self.api.writes():
            self.assertEqual(call[1], 'PATCH')
            self.assertEqual(set(call[2]), {'content'})
            self.assertTrue(call[3])
            self.assertEqual(call[4], {})
        self.assertEqual(result['remaining']['content_occurrences'], 2)
        self.assertTrue(brand.load(self.out / 'apply-receipt.json')['complete'])

    def test_existing_same_plan_apply_is_idempotent_no_extra_patch(self):
        self.prepare()
        brand.apply(self.out, self.api)
        count = len(self.api.writes())
        result = brand.apply(self.out, self.api)
        self.assertEqual(len(self.api.writes()), count)
        self.assertEqual(result['idempotent'], ['posts/101', 'posts/102', 'pages/201'])
        self.assertEqual(result['applied'], [])

    def test_new_plan_after_success_has_zero_planned_patches(self):
        self.prepare()
        brand.apply(self.out, self.api)
        next_plan = brand.plan(Path(self.temp.name) / 'next', self.api)
        self.assertEqual(sum(e['action'] == 'patch' for e in next_plan['entries']), 0)
        self.assertEqual(next_plan['counts']['pages']['affected'], 1)  # Trash remains audit-only.

    def test_native_count_gap_stops_plan_and_can_never_be_uploaded_or_applied(self):
        self.api.blog['posts']['totalItems'] = 412
        with patch('sys.stderr', new_callable=StringIO) as error_log:
            with self.assertRaisesRegex(ValueError, 'Incomplete LIVE inventory'):
                brand.plan(self.out, self.api)
        self.assertIn('native=412; unique ADMIN IDs=2', error_log.getvalue())
        self.assertFalse((self.out / 'plan.json').exists())
        self.assertFalse(self.api.writes())

    def test_exact_400_versus_412_counts_never_pass(self):
        entries = [{'collection': 'posts', 'metadata': {'status': 'LIVE'}} for _ in range(400)]
        with patch('sys.stderr', new_callable=StringIO), self.assertRaisesRegex(ValueError, 'Incomplete LIVE inventory'):
            brand.native_live_count({'posts': {'totalItems': 412}}, entries)
        self.assertEqual(brand.native_live_count({'posts': {'totalItems': 400}}, entries), 400)

    def test_missing_native_total_fails_closed(self):
        self.api.blog.pop('posts')
        with self.assertRaisesRegex(ValueError, 'totalItems required'):
            brand.plan(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_native_count_change_since_plan_blocks_before_patch(self):
        self.prepare()
        self.api.blog['posts']['totalItems'] = 3
        with patch('sys.stderr', new_callable=StringIO), self.assertRaisesRegex(ValueError, 'Incomplete LIVE inventory'):
            brand.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_uploaded_full_backup_required_before_any_api(self):
        self.prepare(upload=False)
        self.api.calls.clear()
        with self.assertRaises(FileNotFoundError):
            brand.apply(self.out, self.api)
        self.assertEqual(self.api.calls, [])

    def test_artifact_plan_sha_and_run_attempt_are_all_required(self):
        self.prepare()
        receipt = brand.load(self.out / 'backup-receipt.json')
        for key, value in [('artifact_id', ''), ('plan_sha256', 'wrong'), ('run', {'run_id': 'other'})]:
            brand.dump(self.out / 'backup-receipt.json', dict(receipt, **{key: value}))
            self.api.calls.clear()
            with self.subTest(field=key), self.assertRaisesRegex(ValueError, 'Plan-bound'):
                brand.apply(self.out, self.api)
            self.assertEqual(self.api.calls, [])
        brand.dump(self.out / 'backup-receipt.json', receipt)
        with patch.dict(os.environ, {'GITHUB_RUN_ATTEMPT': '2'}), self.assertRaisesRegex(ValueError, 'exact run/attempt'):
            brand.apply(self.out, self.api)

    def test_any_backup_tamper_or_missing_unaffected_backup_blocks_before_api(self):
        self.prepare()
        path = self.out / 'backup/posts/103.html'
        old = path.read_bytes()
        for value in (b'changed', None):
            if value is None:
                path.unlink()
            else:
                path.write_bytes(value)
            self.api.calls.clear()
            with self.assertRaisesRegex(ValueError, 'backup changed or missing'):
                brand.apply(self.out, self.api)
            self.assertEqual(self.api.calls, [])
            path.write_bytes(old)

    def test_changed_plan_is_not_allowed_by_old_backup_receipt(self):
        self.prepare()
        planned = brand.load(self.out / 'plan.json')
        planned['entries'][0]['after_sha256'] = '0' * 64
        brand.dump(self.out / 'plan.json', planned)
        self.api.calls.clear()
        with self.assertRaisesRegex(ValueError, 'Plan-bound'):
            brand.apply(self.out, self.api)
        self.assertEqual(self.api.calls, [])

    def test_concurrent_metadata_or_body_edits_failclosed(self):
        self.prepare()
        original = copy.deepcopy(self.api.rows['posts/101'])
        for field, value in [('title', 'new title'), ('url', brand.SITE + '/moved'),
                             ('labels', ['changed']), ('published', '2030-01-01T00:00:00Z'),
                             ('author', {'id': '8'}), ('content', 'editorial text')]:
            self.api.rows['posts/101'] = dict(original, **{field: value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                brand.apply(self.out, self.api)
            self.assertFalse(self.api.writes())
        self.api.rows['posts/101'] = original

    def test_status_omission_requires_fresh_matching_admin_list_not_live_guess(self):
        self.prepare()
        self.api.statuses['posts/101'] = 'DRAFT'
        with self.assertRaisesRegex(ValueError, 'ADMIN LIST'):
            brand.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_explicit_changed_status_aborts(self):
        self.api = FakeBlogger(missing_status=False)
        self.prepare()
        self.api.rows['posts/101']['status'] = 'DRAFT'
        with self.assertRaisesRegex(ValueError, 'status changed'):
            brand.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_list_matching_requires_body_and_metadata_not_just_id(self):
        self.prepare()
        real = self.api

        def inconsistent(path='', method='GET', data=None, etag='', **params):
            result = real(path, method, data, etag, **params)
            if path == '/posts' and params.get('status') == 'LIVE':
                for item in result['items']:
                    if item['id'] == '101':
                        item['content'] = '<p>changed listing</p>'
            return result

        with self.assertRaisesRegex(ValueError, 'metadata/status/content'):
            brand.apply(self.out, inconsistent)
        self.assertFalse(real.writes())

    def test_missing_fresh_etag_blocks_even_when_backup_had_etag(self):
        self.prepare()
        self.api.rows['posts/101'].pop('etag')
        with self.assertRaisesRegex(ValueError, 'ETag missing'):
            brand.apply(self.out, self.api)
        self.assertFalse(self.api.writes())

    def test_fresh_etag_not_stale_original_is_used(self):
        self.prepare()
        self.api.rows['posts/101']['etag'] = '"fresh-etag"'
        brand.apply(self.out, self.api)
        self.assertEqual(self.api.writes()[0][3], '"fresh-etag"')

    def test_if_match_race_aborts_without_overwriting_editorial_change(self):
        self.prepare()
        real = self.api

        def race(path='', method='GET', data=None, etag='', **params):
            if method == 'PATCH':
                real.rows[path[1:]]['etag'] = '"race"'
                real.rows[path[1:]]['content'] = '<p>concurrent editorial edit</p>'
            return real(path, method, data, etag, **params)

        with self.assertRaisesRegex(RuntimeError, '412'):
            brand.apply(self.out, race)
        self.assertEqual(len(real.writes()), 1)
        self.assertIn('concurrent editorial edit', real.rows['posts/101']['content'])
        self.assertFalse(brand.load(self.out / 'apply-receipt.json')['complete'])

    def test_each_success_receipted_before_next_api_request(self):
        self.prepare()
        real, writes = self.api, []

        def observe(path='', method='GET', data=None, etag='', **params):
            if writes:
                receipt = brand.load(self.out / 'apply-receipt.json')
                self.assertEqual(len(receipt['writes']), len(writes))
            if method == 'PATCH':
                pending = brand.load(self.out / 'apply-receipt.json')['pending']
                self.assertEqual(pending['key'], path[1:])
                self.assertTrue(any(c[0] == path and c[1] == 'GET' for c in real.calls))
            response = real(path, method, data, etag, **params)
            if method == 'PATCH':
                writes.append(path)
            return response

        brand.apply(self.out, observe)
        self.assertEqual(len(writes), 3)

    def test_unexpected_success_response_still_has_durable_write_receipt(self):
        self.prepare()
        real = self.api

        def unexpected(path='', method='GET', data=None, etag='', **params):
            response = real(path, method, data, etag, **params)
            if method == 'PATCH':
                response['title'] = 'unexpected title'
            return response

        with self.assertRaises(ValueError):
            brand.apply(self.out, unexpected)
        receipt = brand.load(self.out / 'apply-receipt.json')
        self.assertEqual(len(receipt['writes']), 1)
        self.assertEqual(receipt['writes'][0]['response']['title'], 'unexpected title')
        self.assertIn('pending', receipt)
        self.assertFalse(receipt['complete'])

    def test_ambiguous_patch_never_blindly_retried(self):
        self.prepare()
        real, attempts = self.api, []

        def uncertain(path='', method='GET', data=None, etag='', **params):
            if method == 'PATCH':
                attempts.append(path)
                raise TimeoutError('Unknown PATCH outcome')
            return real(path, method, data, etag, **params)

        with self.assertRaises(TimeoutError):
            brand.apply(self.out, uncertain)
        with self.assertRaisesRegex(ValueError, 'never retry automatically'):
            brand.apply(self.out, uncertain)
        self.assertEqual(attempts, ['/posts/101'])

    def test_ambiguous_success_reconciles_expected_body_without_second_patch(self):
        self.prepare()
        real, failed = self.api, False

        def lost_response(path='', method='GET', data=None, etag='', **params):
            nonlocal failed
            response = real(path, method, data, etag, **params)
            if method == 'PATCH' and not failed:
                failed = True
                raise TimeoutError('Response lost after success')
            return response

        with self.assertRaises(TimeoutError):
            brand.apply(self.out, lost_response)
        result = brand.apply(self.out, real)
        self.assertIn('posts/101', result['idempotent'])
        self.assertEqual(sum(call[0] == '/posts/101' for call in real.writes()), 1)
        self.assertEqual(len(real.writes()), 3)

    def test_ambiguous_later_success_can_pass_prior_idempotent_entries_and_reconcile(self):
        self.prepare()
        real, failed = self.api, False

        def lost_later_response(path='', method='GET', data=None, etag='', **params):
            nonlocal failed
            response = real(path, method, data, etag, **params)
            if path == '/posts/102' and method == 'PATCH' and not failed:
                failed = True
                raise TimeoutError('Later successful response lost')
            return response

        with self.assertRaises(TimeoutError):
            brand.apply(self.out, lost_later_response)
        result = brand.apply(self.out, real)
        self.assertEqual(result['idempotent'], ['posts/101', 'posts/102'])
        self.assertEqual(len(real.writes()), 3)
        self.assertNotIn('pending', brand.load(self.out / 'apply-receipt.json'))

    def test_final_fresh_inventory_detects_late_status_change(self):
        self.prepare()
        real, triggered = self.api, False

        def late_status(path='', method='GET', data=None, etag='', **params):
            nonlocal triggered
            if len(real.writes()) == 3 and path == '/posts' and not triggered:
                triggered = True
                real.statuses['posts/101'] = 'DRAFT'
            return real(path, method, data, etag, **params)

        with self.assertRaisesRegex(ValueError, 'Final status inventory'):
            brand.apply(self.out, late_status)
        self.assertFalse(brand.load(self.out / 'apply-receipt.json')['complete'])
        self.assertFalse(brand.load(self.out / 'result.json')['complete'])

    def test_plan_refuses_to_overwrite_previous_run(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, 'already contains a run'):
            brand.plan(self.out, self.api)

    def test_inventory_duplicate_or_missing_body_or_repeated_token_aborts(self):
        for response, message in [({'items': [{'id': '1'}]}, 'omitted a body'),
                                  ({'items': [{'id': '1', 'content': ''}, {'id': '1', 'content': ''}]}, 'duplicate ID')]:
            with self.subTest(response=response), self.assertRaisesRegex(ValueError, message):
                brand.listing(lambda *a, **k: response, 'posts', 'LIVE')
        with self.assertRaisesRegex(ValueError, 'Repeated pagination'):
            brand.listing(lambda *a, **k: {'items': [], 'nextPageToken': 'again'}, 'posts', 'LIVE')

    def test_numeric_artifact_id_and_exact_run_required_for_upload_receipt(self):
        self.prepare(upload=False)
        for ident in (None, '', 'x', 'https://example.test/123'):
            with self.subTest(ident=ident), self.assertRaises(ValueError):
                brand.backup_uploaded(self.out, ident)
        with patch.dict(os.environ, {'GITHUB_RUN_ATTEMPT': '2'}), self.assertRaisesRegex(ValueError, 'exact workflow run'):
            brand.backup_uploaded(self.out, '123')

    def test_fsync_is_used_for_atomic_receipts(self):
        with patch.object(brand.os, 'fsync', wraps=brand.os.fsync) as fsync:
            brand.dump(self.out / 'receipt.json', {'complete': False})
        self.assertEqual(fsync.call_count, 2)  # File and containing directory.


class WireAndWorkflowTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'BLOGGER_BLOG_ID': '987', 'GOOGLE_CLIENT_ID': 'client',
                                     'GOOGLE_CLIENT_SECRET': 'secret', 'GOOGLE_REFRESH_TOKEN': 'refresh'})
        env.start()
        self.addCleanup(env.stop)
        self.api = brand.BloggerAPI()
        self.api.token = 'offline-test-token'

    def test_wire_allowlist_rejects_every_non_content_or_lifecycle_write(self):
        cases = [('/posts', 'POST', {'content': 'x'}, {}),
                 ('/posts/101', 'DELETE', None, {}),
                 ('/pages/201/publish', 'POST', {}, {}),
                 ('', 'PATCH', {'name': 'Footballcia'}, {}),
                 ('/posts/101/revert', 'POST', {}, {}),
                 ('/users/self', 'GET', None, {}),
                 ('/posts/101', 'PATCH', {'content': 'x', 'title': 'y'}, {'etag': 'e'}),
                 ('/posts/101', 'PATCH', {'content': 'x', 'published': 'z'}, {'etag': 'e'}),
                 ('/posts/101', 'PATCH', {'content': 'x'}, {}),
                 ('/posts/101', 'PATCH', {'content': 'x'}, {'etag': 'e', 'isDraft': 'true'}),
                 ('/posts/101', 'GET', {'content': 'x'}, {}),
                 ('/posts', 'GET', None, {'fields': 'items(id)'})]
        with patch.object(brand, 'urlopen') as network:
            for path, method, data, kwargs in cases:
                with self.subTest(path=path, method=method, data=data), self.assertRaises(ValueError):
                    self.api(path, method, data, **kwargs)
            network.assert_not_called()

    def test_conditional_patch_has_if_match_no_publish_params_and_no_retries(self):
        error = HTTPError('https://example.test', 412, 'Precondition failed', {}, None)
        with patch.object(brand, 'urlopen', side_effect=error) as network:
            with self.assertRaisesRegex(RuntimeError, '412'):
                self.api('/posts/101', 'PATCH', {'content': '<p>Footballcia</p>'}, etag='"fresh"')
        self.assertEqual(network.call_count, 1)
        request = network.call_args.args[0]
        self.assertEqual(request.get_method(), 'PATCH')
        self.assertEqual(request.get_header('If-match'), '"fresh"')
        self.assertEqual(set(json.loads(request.data)), {'content'})
        self.assertEqual(request.full_url, 'https://www.googleapis.com/blogger/v3/blogs/987/posts/101')

    def test_timeout_never_retried_or_logged_with_body(self):
        with patch.object(brand, 'urlopen', side_effect=TimeoutError('ambiguous')) as network:
            with self.assertRaises(TimeoutError):
                self.api('/pages/201', 'PATCH', {'content': '<p>Footballcia</p>'}, etag='"fresh"')
        self.assertEqual(network.call_count, 1)

    def test_cli_defaults_to_read_only_plan(self):
        with patch.object(brand, 'plan') as plan, patch.object(brand, 'apply') as apply:
            brand.main([])
        plan.assert_called_once_with(brand.DEFAULT_OUT)
        apply.assert_not_called()

    def test_manual_workflow_main_readonly_permissions_default_dry_and_backup_before_patch(self):
        text = (ROOT / '.github/workflows/brand-identity.yml').read_text()
        for required in ('workflow_dispatch:', "default: '1'", 'contents: read', 'group: seo-posts',
                         'cancel-in-progress: false', 'ref: main', 'persist-credentials: false',
                         "github.event_name == 'workflow_dispatch'", 'if: always()'):
            self.assertIn(required, text)
        for forbidden in ('schedule:', 'push:', 'pull_request:', 'workflow_call:', 'contents: write',
                          'API_FOOTBALL_KEY', 'GEMINI_API_KEY', 'ANTHROPIC_API_KEY', 'git push', 'git commit'):
            self.assertNotIn(forbidden, text)
        self.assertLess(text.index('uses: actions/upload-artifact@v4'), text.index('repair_brand_identity.py backup-uploaded'))
        self.assertLess(text.index('repair_brand_identity.py backup-uploaded'), text.index('repair_brand_identity.py apply'))
        self.assertEqual(text.count("if: success() && inputs.dry == '0' && steps.backup.outputs.artifact-id != ''"), 2)
        for name in ('BLOGGER_BLOG_ID', 'GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'GOOGLE_REFRESH_TOKEN'):
            self.assertEqual(text.count('secrets.' + name + ' '), 1)


if __name__ == '__main__':
    unittest.main()
