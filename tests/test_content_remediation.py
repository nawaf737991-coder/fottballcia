import copy
import json
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from tools import remediate_content as m


def post(ident='1', content=None, status='LIVE'):
    return {'id': ident, 'title': 'تحليل مباراة كرة القدم',
            'url': m.SITE + '/2026/11/post-' + ident + '.html',
            'content': content if content is not None else '<p>نص قصير <a href="' + m.BROKEN[0] + '">رابط <b>قديم</b></a></p>',
            'status': status, 'labels': ['كرة القدم', 'تحليل', 'أخبار'],
            'published': '2026-11-01T12:00:00Z', 'updated': '2026-11-01T12:00:00Z',
            'etag': 'original-' + ident, 'blog': {'id': m.BLOG_ID}, 'author': {'id': '44'}}


def article():
    rng = random.Random(42)
    words = [''.join(rng.choice('ابتثجحخدذرزسشصضطظعغفقكلمنهوي') for _ in range(9)) for _ in range(680)]
    return '<h2>التحليل الفني</h2><p>' + ' '.join(words) + '</p>' + ''.join(
        '<p><a href="' + m.SITE + '/2026/11/keep-' + str(i) + '.html">تحليل مفصل</a></p>' for i in range(2))


def payload(ops=None):
    return {'schema': 1, 'blog_id': m.BLOG_ID, 'broken_internal_urls': list(m.BROKEN), 'operations': ops or []}


def operation(row, action='delete', **updates):
    result = {'id': row['id'], 'url': row['url'], 'action': action,
              'before_content_sha256': m.digest(row['content']), 'original_title': row['title'],
              'reason': 'Reviewed exact identified Post', 'evidence_urls': ['https://example.org/source']}
    result.update(updates)
    return result


class FakeAPI:
    def __init__(self, rows=None, omit_status=False):
        self.rows = {r['id']: copy.deepcopy(r) for r in (rows or [post()])}
        self.calls = []
        self.omit_status = omit_status
        self.fail = None
        self.fail_after = False
        self.out = None
        self.count_delta = 0
        self.limit = 100

    def __call__(self, path='', method='GET', data=None, etag='', **params):
        self.calls.append((path, method, copy.deepcopy(data), etag, params))
        if path == '':
            return {'id': m.BLOG_ID, 'url': m.SITE, 'posts': {'totalItems': sum(r['status'] == 'LIVE' for r in self.rows.values()) + self.count_delta}}
        if path == '/posts':
            assert params['view'] == 'ADMIN' and params['orderBy'] == 'updated'
            assert params['maxResults'] == 100 and params['fetchBodies'] == 'true'
            all_rows = [copy.deepcopy(r) for r in self.rows.values() if r['status'] == params['status']]
            offset = int(params.get('pageToken', '0'))
            result = {'items': all_rows[offset:offset + self.limit]}
            if offset + self.limit < len(all_rows):
                result['nextPageToken'] = str(offset + self.limit)
            return result
        ident = path.split('/')[-1]
        if method == 'GET':
            if ident not in self.rows:
                raise m.NotFound(path)
            row = copy.deepcopy(self.rows[ident])
            if self.omit_status:
                row.pop('status')
            return row
        assert method in ('PATCH', 'DELETE') and ident in self.rows
        assert etag and etag == self.rows[ident]['etag'] and not params
        if self.out:
            receipt = m.load(self.out / 'apply-receipt.json')
            assert receipt['pending']['id'] == ident and receipt['pending']['method'] == method
        if self.fail == method and not self.fail_after:
            raise RuntimeError('simulated ambiguous write')
        if method == 'PATCH':
            assert set(data) <= {'content', 'title', 'labels'}
            self.rows[ident].update(copy.deepcopy(data))
            self.rows[ident]['etag'] = 'new-' + ident
            result = copy.deepcopy(self.rows[ident])
            if self.omit_status:
                result.pop('status')
        else:
            del self.rows[ident]
            result = {'http_status': 204, 'body': ''}
        if self.fail == method and self.fail_after:
            raise RuntimeError('simulated lost response')
        return result


class RemediationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / 'out'
        self.input = self.root / 'input.json'
        self.env = patch.dict(os.environ, {'GITHUB_RUN_ID': '12345', 'GITHUB_RUN_ATTEMPT': '1'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def prepare(self, api=None, ops=None):
        api = api or FakeAPI()
        m.dump(self.input, payload(ops))
        planned = m.plan(self.input, self.out, api)
        api.out = self.out
        m.backup_uploaded(self.out, '987654')
        return api, planned

    def test_nested_markup_exact_source_unwrap(self):
        html = 'A\n<a  href="http://fottballcia.com/2026/08/blog-post_315.html?x=1&amp;y=2#x" class="x"><b>نص</b><img src="x"></a>\nZ'
        actual, count = m.unwrap(html, {m.normalize_url(u) for u in m.BROKEN})
        self.assertEqual(actual, 'A\n<b>نص</b><img src="x">\nZ')
        self.assertEqual(count, 1)

    def test_normalization_does_not_guess_other_hosts_paths(self):
        self.assertIsNone(m.normalize_url('https://www.fottballcia.com.evil.org/a'))
        self.assertIsNone(m.normalize_url('https://evil@www.fottballcia.com/a'))
        source = '<a href="https://other.org/x">x</a><a href="' + m.BROKEN[1] + '-extra">y</a>'
        self.assertEqual(m.unwrap(source, {m.normalize_url(u) for u in m.BROKEN})[0], source)

    def test_payload_requires_exact_three(self):
        p = payload()
        p['broken_internal_urls'].append('https://example.org/x')
        with self.assertRaises(m.Refused):
            m.validate_payload(p)

    def test_delete_requires_reason_evidence_and_no_extra_fields(self):
        for key, value in [('reason', ''), ('evidence_urls', []), ('title', 'extra')]:
            op = operation(post())
            op[key] = value
            with self.subTest(key=key), self.assertRaises(m.Refused):
                m.validate_payload(payload([op]))

    def test_duplicate_operation_rejected(self):
        op = operation(post())
        with self.assertRaises(m.Refused):
            m.validate_payload(payload([op, op]))

    def test_plan_read_only_all_statuses_and_exact_backup(self):
        api = FakeAPI([post('1'), post('2', status='DRAFT'), post('3', status='SCHEDULED')])
        api, plan = self.prepare(api)
        self.assertEqual(plan['counts']['scanned'], 3)
        self.assertTrue(all(c[1] == 'GET' for c in api.calls))
        for row in api.rows.values():
            self.assertEqual((self.out / ('backup/posts/' + row['id'] + '.html')).read_bytes(), row['content'].encode())
            self.assertEqual(m.load(self.out / ('backup/posts/' + row['id'] + '.json')), row)
        self.assertEqual(len(list((self.out / 'backup/lists').glob('*.json'))), 3)

    def test_native_count_mismatch_stops(self):
        api = FakeAPI()
        api.count_delta = 12
        with self.assertRaisesRegex(m.Refused, 'NATIVE_LIVE_COUNT'):
            self.prepare(api)
        self.assertTrue(all(c[1] == 'GET' for c in api.calls))

    def test_updated_pagination_includes_ties(self):
        api = FakeAPI([post(str(i)) for i in range(1, 14)])
        api.limit = 2
        _, p = self.prepare(api)
        self.assertEqual(p['counts']['scanned'], 13)
        self.assertGreater(len(list((self.out / 'backup/lists').glob('*.json'))), 3)

    def test_link_only_short_posts_allowed_no_title_labels_status_changes(self):
        api, _ = self.prepare(FakeAPI([post('1'), post('2', status='DRAFT')]))
        original = copy.deepcopy(api.rows)
        m.apply(self.out, api)
        for ident, row in api.rows.items():
            self.assertEqual(row['title'], original[ident]['title'])
            self.assertEqual(row['labels'], original[ident]['labels'])
            self.assertEqual(row['status'], original[ident]['status'])
            self.assertEqual(row['published'], original[ident]['published'])
        self.assertEqual(len([c for c in api.calls if c[1] == 'PATCH']), 2)
        receipt = m.load(self.out / 'apply-receipt.json')
        self.assertTrue(receipt['complete'])
        self.assertIn('content', receipt['writes'][0]['response'])

    def test_missing_get_status_proven_by_admin_list(self):
        api, _ = self.prepare(FakeAPI(omit_status=True))
        m.apply(self.out, api)
        self.assertTrue(m.load(self.out / 'apply-receipt.json')['complete'])

    def test_missing_etag_no_write(self):
        api = FakeAPI()
        api.rows['1'].pop('etag')
        self.prepare(api)
        with self.assertRaisesRegex(m.Refused, 'FRESH_ETAG'):
            m.apply(self.out, api)
        self.assertFalse(any(c[1] != 'GET' for c in api.calls))

    def test_backup_required_before_network(self):
        api, _ = self.prepare()
        (self.out / 'backup-receipt.json').unlink()
        n = len(api.calls)
        with self.assertRaises(FileNotFoundError):
            m.apply(self.out, api)
        self.assertEqual(n, len(api.calls))

    def test_backup_changed_refuses_before_network(self):
        api, _ = self.prepare()
        (self.out / 'backup/posts/1.html').write_text('changed')
        n = len(api.calls)
        with self.assertRaises(m.Refused):
            m.apply(self.out, api)
        self.assertEqual(n, len(api.calls))

    def test_plan_changed_refuses_before_network(self):
        api, p = self.prepare()
        p['entries'][0]['patch']['title'] = 'tampered'
        m.dump(self.out / 'plan.json', p)
        n = len(api.calls)
        with self.assertRaises(m.Refused):
            m.apply(self.out, api)
        self.assertEqual(n, len(api.calls))

    def test_attempt_mismatch(self):
        api, _ = self.prepare()
        with patch.dict(os.environ, {'GITHUB_RUN_ATTEMPT': '2'}), self.assertRaises(m.Refused):
            m.apply(self.out, api)

    def test_numeric_artifact_required(self):
        for ident in ('', 'abc', None):
            with self.subTest(ident=ident), self.assertRaises(m.Refused):
                m.backup_uploaded(self.out, ident)

    def test_concurrent_content_blocks(self):
        api, _ = self.prepare()
        api.rows['1']['content'] += ' edit'
        with self.assertRaises(ValueError):
            m.apply(self.out, api)
        self.assertTrue(all(c[1] == 'GET' for c in api.calls))

    def test_concurrent_metadata_status_or_new_post_blocks(self):
        for change in ('published', 'status', 'new'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as d:
                self.out = Path(d) / 'out'
                api, _ = self.prepare()
                if change == 'new':
                    api.rows['2'] = post('2')
                else:
                    api.rows['1'][change] = 'DRAFT' if change == 'status' else 'changed'
                with self.assertRaises(ValueError):
                    m.apply(self.out, api)
                self.assertTrue(all(c[1] == 'GET' for c in api.calls))

    def test_complete_update_editorial_policy_and_explicit_fields(self):
        row = post()
        api, p = self.prepare(FakeAPI([row]), [operation(row, 'update', content=article(), title='قراءة فنية للمباراة', labels=['تحليل', 'كرة القدم', 'مباراة'], description='ملخص فني')])
        self.assertEqual(p['counts']['patch'], 1)
        m.apply(self.out, api)
        self.assertEqual(api.rows['1']['title'], 'قراءة فنية للمباراة')
        self.assertNotIn('description', api.rows['1'])
        self.assertNotIn('published', [c for c in api.calls if c[1] == 'PATCH'][0][2])

    def test_short_update_refused_no_padding(self):
        row = post()
        with self.assertRaisesRegex(m.Refused, 'EDITORIAL_POLICY'):
            self.prepare(FakeAPI([row]), [operation(row, 'update', content='<h2>عنوان</h2><p>قصير</p>')])

    def test_bad_editorial_fields_refused(self):
        row = post()
        for extra in ({'title': 'x' * 61}, {'labels': ['one']}, {'description': 'x' * 151}, {'title': 'women football'}, {'title': 'عالم المستديرة'}):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as d:
                self.out = Path(d) / 'out'
                with self.assertRaises(m.Refused):
                    self.prepare(FakeAPI([row]), [operation(row, 'update', content=article(), **extra)])

    def test_media_and_sportsevent_retained(self):
        media = '<a href="https://images.org/full.jpg"><img src="https://images.org/a.jpg"></a><iframe src="https://youtube.com/embed/abc"></iframe><blockquote class="twitter-tweet">tweet</blockquote><script type="application/ld+json">{"@type":"SportsEvent"}</script><script src="https://platform.twitter.com/widgets.js"></script>'
        m.media_safe(media, article() + media, set())
        for old, new in [('a.jpg', 'b.jpg'), ('/abc', '/def'), ('tweet</blockquote>', 'other</blockquote>'), ('SportsEvent', 'Thing')]:
            with self.subTest(old=old), self.assertRaises(m.Refused):
                m.media_safe(media, article() + media.replace(old, new), set())

    def test_security_new_scripts_iframe_and_javascript_refused(self):
        for evil in ('<script>alert(1)</script>', '<script type="text/javascript" type="application/ld+json">{}</script>', '<iframe src="https://evil.org"></iframe>', '<a href="java&#115;cript:alert(1)">x</a>', '<img src="x" onerror="alert(1)">', '<div onclick="alert(1)">x</div>'):
            with self.subTest(evil=evil), self.assertRaises(m.Refused):
                m.media_safe('', article() + evil, set())
        m.media_safe('', article() + '<script type="application/ld+json">{"@type":"NewsArticle"}</script>', set())

    def test_delete_links_removed_before_delete_and_404_proved(self):
        remove = post('2')
        keep = post('1', '<p>keep <a href="' + remove['url'].replace('https://www.', 'http://') + '?x=1#f"><em>text</em></a></p>')
        api, _ = self.prepare(FakeAPI([keep, remove]), [operation(remove)])
        m.apply(self.out, api)
        writes = [c for c in api.calls if c[1] != 'GET']
        self.assertEqual([c[1] for c in writes], ['PATCH', 'DELETE'])
        self.assertEqual(api.rows['1']['content'], '<p>keep <em>text</em></p>')
        self.assertNotIn('2', api.rows)
        self.assertTrue(m.load(self.out / 'apply-receipt.json')['complete'])
        n = len(writes)
        m.apply(self.out, api)
        self.assertEqual(n, len([c for c in api.calls if c[1] != 'GET']))

    def test_wrong_allowlist_digest_title_url_or_id_refused(self):
        row = post()
        for extra in ({'before_content_sha256': '0' * 64}, {'original_title': 'wrong'}, {'url': m.BROKEN[0]}, {'id': '999'}):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as d:
                self.out = Path(d) / 'out'
                op = operation(row)
                op.update(extra)
                with self.assertRaises(m.Refused):
                    self.prepare(FakeAPI([row]), [op])

    def test_ambiguous_patch_no_retry_and_response_loss_reconciles(self):
        for after in (False, True):
            with self.subTest(after=after), tempfile.TemporaryDirectory() as d:
                self.out = Path(d) / 'out'
                api, _ = self.prepare()
                api.fail, api.fail_after = 'PATCH', after
                with self.assertRaises(RuntimeError):
                    m.apply(self.out, api)
                api.fail = None
                if after:
                    m.apply(self.out, api)
                else:
                    with self.assertRaises(m.Refused):
                        m.apply(self.out, api)
                self.assertEqual(len([c for c in api.calls if c[1] == 'PATCH']), 1)

    def test_ambiguous_delete_no_retry_and_404_reconciles(self):
        for after in (False, True):
            with self.subTest(after=after), tempfile.TemporaryDirectory() as d:
                self.out = Path(d) / 'out'
                row = post()
                api, _ = self.prepare(FakeAPI([row]), [operation(row)])
                api.fail, api.fail_after = 'DELETE', after
                with self.assertRaises(RuntimeError):
                    m.apply(self.out, api)
                api.fail = None
                if after:
                    m.apply(self.out, api)
                else:
                    with self.assertRaises(m.Refused):
                        m.apply(self.out, api)
                self.assertEqual(len([c for c in api.calls if c[1] == 'DELETE']), 1)

    def test_idempotent_apply_does_not_write_twice(self):
        api, _ = self.prepare()
        m.apply(self.out, api)
        m.apply(self.out, api)
        self.assertEqual(len([c for c in api.calls if c[1] == 'PATCH']), 1)

    def test_apply_cannot_bind_empty_workflow_identity(self):
        self.prepare()
        with patch.dict(os.environ, {'GITHUB_RUN_ID': '', 'GITHUB_RUN_ATTEMPT': ''}), self.assertRaises(m.Refused):
            m.backup_uploaded(self.out, '123')

    def test_transport_delete_204_empty_body_and_if_match(self):
        from unittest.mock import MagicMock
        api = m.BloggerAPI.__new__(m.BloggerAPI)
        api.oauth = MagicMock()
        api.oauth.access_token.return_value = 'offline-token'
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 204
        response.read.return_value = b''
        with patch.object(m, 'urlopen', return_value=response) as transport:
            result = api('/posts/1', 'DELETE', etag='fresh-etag')
        self.assertEqual(result, {'http_status': 204, 'body': ''})
        request = transport.call_args.args[0]
        self.assertEqual(request.get_header('If-match'), 'fresh-etag')
        self.assertIsNone(request.data)
        self.assertEqual(transport.call_count, 1)

    def test_transport_forbids_create_pages_lifecycle_timestamps_and_url(self):
        api = m.BloggerAPI.__new__(m.BloggerAPI)
        forbidden = [('/posts', 'POST', {'title': 'x'}, {}),
                     ('/pages/1', 'DELETE', None, {}),
                     ('/posts/1/publish', 'POST', None, {}),
                     ('/posts/1', 'PATCH', {'published': 'now'}, {}),
                     ('/posts/1', 'PATCH', {'url': 'https://example.org'}, {}),
                     ('/posts/1', 'PATCH', {'content': 'x'}, {'publishDate': 'now'}),
                     ('/posts/1', 'PATCH', {'status': 'LIVE'}, {})]
        with patch.object(m, 'urlopen') as transport:
            for path, method, data, params in forbidden:
                with self.subTest(path=path, data=data), self.assertRaises(m.Refused):
                    api(path, method, data, etag='fresh', **params)
            transport.assert_not_called()

    def test_transport_412_no_retry(self):
        from unittest.mock import MagicMock
        from urllib.error import HTTPError
        api = m.BloggerAPI.__new__(m.BloggerAPI)
        api.oauth = MagicMock()
        api.oauth.access_token.return_value = 'offline-token'
        with patch.object(m, 'urlopen', side_effect=HTTPError('https://example.org', 412, 'private body', {}, None)) as transport:
            with self.assertRaisesRegex(m.Refused, 'HTTP_412_PATCH_/posts/1_NO_RETRY'):
                api('/posts/1', 'PATCH', {'content': 'x'}, etag='fresh')
            self.assertEqual(transport.call_count, 1)

    def test_workflow_manual_dry_shared_lock_and_upload_first(self):
        text = (Path(__file__).resolve().parents[1] / '.github/workflows/content-remediation.yml').read_text()
        self.assertIn('workflow_dispatch:', text)
        self.assertIn("default: '1'", text)
        self.assertIn('group: seo-posts', text)
        self.assertIn('contents: read', text)
        self.assertIn('ref: main', text)
        self.assertLess(text.index('actions/upload-artifact@v4'), text.index('remediate_content.py apply'))
        self.assertNotIn('schedule:', text)


if __name__ == '__main__':
    unittest.main()
