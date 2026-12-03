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


def correction_article():
    prose = '''The coaching staff reviewed the match through several distinct phases rather than treating the final
    score as a complete explanation. Early pressure came from coordinated movement between the forwards,
    while the midfield protected the space behind them. When the opponent moved possession toward the
    touchline, the nearest defender stepped forward and the remaining players narrowed their distances.
    This adjustment reduced easy passing options without requiring a constant high defensive line.
    After the interval, wider positioning created room for a central runner to receive the ball facing goal.
    The resulting attacks depended on timing and support, not simply on individual speed or speculative shots.
    Substitutions changed the balance again as fresh players offered shorter passing routes and more secure
    recovery positions. These observations describe tactical choices visible during the contest, but they do
    not establish what either manager privately intended. A responsible correction distinguishes confirmed
    events from interpretation, retains relevant context, and explains uncertainty instead of adding unsupported
    predictions merely to increase the length of an existing report.'''
    return '<h2>Tactical review</h2><p>' + prose + '</p><ul>' + ''.join(
        '<li><a href="' + m.SITE + '/2026/11/keep-' + str(i) + '.html">Related analysis</a></li>' for i in range(2)) + '</ul>'


def schema_script(node):
    return '<script type="application/ld+json" id="article-data">' + json.dumps(node, ensure_ascii=False) + '</script>'


def metadata_fixture(kind='NewsArticle'):
    context = {'title': 'قراءة فنية للمباراة', 'description': 'ملخص فني دقيق',
               'metadata_modified_at': '2026-12-03T08:30:00Z'}
    node = {'@context': 'https://schema.org', '@type': kind, 'headline': 'Old title',
            'description': 'Old description', 'datePublished': '2026-11-01T12:00:00Z',
            'dateModified': '2026-11-01T12:00:00Z', 'url': m.SITE + '/2026/11/report.html',
            'mainEntityOfPage': {'@id': m.SITE + '/2026/11/report.html'},
            'author': {'@type': 'Person', 'name': 'Editor', 'url': 'https://example.org/editor'},
            'publisher': {'@type': 'Organization', 'name': 'Footballcia', 'url': m.SITE},
            'image': 'https://images.org/cover.jpg'}
    sports = '<script type="application/ld+json"> {"@type":"SportsEvent", "eventStatus":"https://schema.org/EventScheduled", "endDate":"2026-11-01T14:00:00Z", "image":"https://images.org/cover.jpg"} </script>'
    executable = '<script  src="https://platform.twitter.com/widgets.js">/* original bytes */</script>'
    image = '<a href="https://images.org/full.jpg"><img src="https://images.org/cover.jpg" alt="Old title" title="Old title" style="width:100%" width="800" height="450"></a>'
    changed = copy.deepcopy(node)
    changed.update(headline=context['title'], description=context['description'], dateModified=context['metadata_modified_at'])
    desired_image = image.replace('alt="Old title"', 'alt="' + context['title'] + '"').replace(
        'title="Old title"', 'title="' + context['title'] + '"')
    return {'context': context, 'node': node, 'changed': changed, 'image': image,
            'new_image': desired_image, 'sports': sports, 'executable': executable,
            'original': image + schema_script(node) + sports + executable,
            'desired': desired_image + schema_script(changed) + sports + executable}


def reviewed_cover(before=None, after=None):
    return {'before': before or '<div class="separator"><img src="https://images.org/cover.jpg" alt="Old title"></div>',
            'after': after or '<figure><img src="https://commons.wikimedia.org/stadium.jpg" alt="Stadium"><figcaption>Paul2007, CC BY-SA 3.0. <a href="https://commons.wikimedia.org/wiki/File:KC_North_Stand.JPG">Source</a></figcaption></figure>',
            'reason': 'Human-reviewed correction of a misidentified player cover',
            'evidence_urls': ['https://commons.wikimedia.org/wiki/File:KC_North_Stand.JPG']}


def checked_update(row, **updates):
    p = m.validate_payload(payload([operation(row, 'update', **updates)]))
    return m.make_entries(p, {row['id']: (row, row['status'])})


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
        self.labels_after_patch = None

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
            if self.labels_after_patch is not None:
                self.rows[ident]['labels'] = copy.deepcopy(self.labels_after_patch)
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

    def test_patch_readback_accepts_server_label_order_without_mutating_request(self):
        requested = ['إيفرتون', 'الدوري الإنجليزي الممتاز', 'تحليل كروي', 'ليفربول']
        returned = [requested[1], requested[0], *requested[2:]]
        self.assertNotEqual(sorted(requested), returned)
        for omit_status in (False, True):
            with self.subTest(omit_status=omit_status), tempfile.TemporaryDirectory() as d:
                self.out = Path(d) / 'out'
                row = post()
                api, planned = self.prepare(FakeAPI([row], omit_status=omit_status), [operation(
                    row, 'update', maintenance_kind='correction', content=correction_article(),
                    title='قراءة فنية للمباراة', labels=requested)])
                api.labels_after_patch = returned
                m.apply(self.out, api)
                m.apply(self.out, api)
                writes = [c for c in api.calls if c[1] == 'PATCH']
                self.assertEqual(len(writes), 1)
                self.assertEqual(writes[0][2], planned['entries'][0]['patch'])
                self.assertEqual(writes[0][2]['labels'], requested)
                self.assertEqual(api.rows['1']['labels'], returned)
                receipt = m.load(self.out / 'apply-receipt.json')
                self.assertTrue(receipt['complete'])
                self.assertNotIn('pending', receipt)
                self.assertEqual(receipt['writes'][0]['response']['labels'], returned)
                self.assertEqual(m.load(self.out / 'verified/posts/1.json')['labels'], returned)

    def test_reordered_labels_lost_response_reconciles_pending_without_second_write(self):
        requested = ['إيفرتون', 'الدوري الإنجليزي الممتاز', 'تحليل كروي', 'ليفربول']
        returned = [requested[1], requested[0], *requested[2:]]
        row = post()
        api, _ = self.prepare(FakeAPI([row]), [operation(
            row, 'update', maintenance_kind='correction', content=correction_article(), labels=requested)])
        api.labels_after_patch = returned
        api.fail, api.fail_after = 'PATCH', True
        with self.assertRaisesRegex(RuntimeError, 'lost response'):
            m.apply(self.out, api)
        receipt = m.load(self.out / 'apply-receipt.json')
        self.assertEqual(receipt['pending']['id'], '1')
        self.assertEqual(receipt['writes'], [])
        api.fail = None
        m.apply(self.out, api)
        self.assertEqual(len([c for c in api.calls if c[1] == 'PATCH']), 1)
        receipt = m.load(self.out / 'apply-receipt.json')
        self.assertTrue(receipt['complete'])
        self.assertNotIn('pending', receipt)
        self.assertEqual([(r['id'], r['outcome']) for r in receipt['reconciled']], [('1', 'desired-proved')])

    def test_patch_label_addition_deletion_and_duplicate_are_rejected(self):
        requested = ['إيفرتون', 'الدوري الإنجليزي الممتاز', 'تحليل كروي', 'ليفربول']
        changed = [requested + ['تصنيف إضافي'], requested[:-1], requested + [requested[0]],
                   [requested[0], requested[0], *requested[2:]]]
        for returned in changed:
            with self.subTest(returned=returned), tempfile.TemporaryDirectory() as d:
                self.out = Path(d) / 'out'
                row = post()
                api, _ = self.prepare(FakeAPI([row]), [operation(
                    row, 'update', maintenance_kind='correction', content=correction_article(), labels=requested)])
                api.labels_after_patch = returned
                with self.assertRaisesRegex(m.Refused, 'METADATA_STATUS_OR_CONTENT_MISMATCH'):
                    m.apply(self.out, api)
                receipt = m.load(self.out / 'apply-receipt.json')
                self.assertFalse(receipt['complete'])
                self.assertEqual(receipt['pending']['id'], '1')
                self.assertEqual(receipt['writes'][0]['response']['labels'], returned)
                self.assertEqual(len([c for c in api.calls if c[1] == 'PATCH']), 1)
                with self.assertRaises(m.Refused):
                    m.apply(self.out, api)
                self.assertEqual(len([c for c in api.calls if c[1] == 'PATCH']), 1)

    def test_concurrent_label_addition_deletion_and_duplicate_block_all_writes(self):
        labels = post()['labels']
        for changed in (labels + ['تصنيف إضافي'], labels[:-1], labels + [labels[0]],
                        [labels[0], labels[0], labels[2]]):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as d:
                self.out = Path(d) / 'out'
                api, _ = self.prepare(FakeAPI([post('1'), post('2')]))
                api.rows['2']['labels'] = changed
                with self.assertRaises(m.Refused):
                    m.apply(self.out, api)
                self.assertTrue(all(c[1] == 'GET' for c in api.calls))

    def test_label_comparison_keeps_exact_strings_and_duplicate_multiplicity(self):
        row = post()
        row['labels'] = ['Analysis', 'é', 'تحليل', 'تحليل']
        entry = {'id': row['id'], 'status': row['status'], 'patch': {}}
        actual = copy.deepcopy(row)
        actual['labels'].reverse()
        before = copy.deepcopy(actual)
        m.check_row(entry, actual, row)
        self.assertEqual(actual, before)
        for labels in (['analysis', 'é', 'تحليل', 'تحليل'],
                       ['Analysis ', 'é', 'تحليل', 'تحليل'],
                       ['Analysis', 'e\u0301', 'تحليل', 'تحليل'],
                       ['Analysis', 'é', 'تحليل'],
                       ['Analysis', 'é', 'é', 'تحليل'],
                       ['Analysis', 'é', 'تحليل', 'تحليل', 'تحليل']):
            with self.subTest(labels=labels), self.assertRaises(m.Refused):
                m.check_row(entry, dict(actual, labels=labels), row)

    def test_reordered_labels_do_not_relax_other_readback_fields(self):
        row = post()
        entry = {'id': row['id'], 'status': row['status'], 'patch': {}}
        actual = copy.deepcopy(row)
        actual['labels'].reverse()
        m.check_row(entry, actual, row)
        for changes in ({'title': row['title'] + ' '}, {'content': row['content'] + ' '},
                        {'url': row['url'] + '?changed=1'}, {'status': 'DRAFT'},
                        {'published': '2026-11-01T12:00:00+00:00'}, {'author': {'id': '45'}},
                        {'blog': {'id': '999'}}, {'customMetaData': 'changed'},
                        {'location': {'name': 'changed'}}, {'trashed': 'changed'},
                        {'unrelated': 'added'}):
            with self.subTest(changes=changes), self.assertRaises(m.Refused):
                m.check_row(entry, dict(actual, **changes), row)

    def test_unknown_pending_not_cleared_by_desired_reordered_labels_blocks_unrelated_patch(self):
        requested = ['إيفرتون', 'الدوري الإنجليزي الممتاز', 'تحليل كروي', 'ليفربول']
        row = post('1')
        api, _ = self.prepare(FakeAPI([row, post('2')]), [operation(
            row, 'update', maintenance_kind='correction', content=correction_article(), labels=requested)])
        api.labels_after_patch = [requested[1], requested[0], *requested[2:]]
        api.fail, api.fail_after = 'PATCH', True
        with self.assertRaises(RuntimeError):
            m.apply(self.out, api)
        receipt = m.load(self.out / 'apply-receipt.json')
        receipt['pending']['id'] = '999'
        m.dump(self.out / 'apply-receipt.json', receipt)
        api.fail = None
        with self.assertRaisesRegex(m.Refused, 'AMBIGUOUS_WRITE_NO_AUTOMATIC_RETRY'):
            m.apply(self.out, api)
        self.assertEqual([(c[0], c[1]) for c in api.calls if c[1] != 'GET'], [('/posts/1', 'PATCH')])
        self.assertEqual(api.rows['2'], post('2'))
        receipt = m.load(self.out / 'apply-receipt.json')
        self.assertEqual(receipt['pending']['id'], '999')
        self.assertFalse(receipt['complete'])
        self.assertNotIn('reconciled', receipt)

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

    def test_correction_short_real_prose_allowed_without_padding(self):
        content = correction_article()
        self.assertGreaterEqual(m.policy.prose_word_count(content), 100)
        self.assertLess(m.policy.prose_word_count(content), 600)
        entries = checked_update(post(), maintenance_kind='correction', content=content)
        self.assertEqual(entries[0]['patch']['content'], content)
        # No timetable exception or policy mutation is necessary for maintenance.
        entries = checked_update(post(), maintenance_kind='correction', content=content.replace('Tactical review', 'Match timetable'))
        self.assertEqual(entries[0]['action'], 'patch')

    def test_short_new_and_default_or_explicit_enrichment_still_refused(self):
        content = correction_article()
        with self.assertRaisesRegex(m.policy.PolicyError, '600'):
            m.policy.prepare_new_post({'title': post()['title'], 'content': content, 'labels': post()['labels']})
        for extra in ({}, {'maintenance_kind': 'enrichment'}):
            with self.subTest(extra=extra), self.assertRaisesRegex(m.Refused, 'EDITORIAL_POLICY'):
                checked_update(post(), content=content, **extra)

    def test_update_kind_and_refresh_schema_are_strict_and_delete_unchanged(self):
        for extra in ({'maintenance_kind': 'other'}, {'maintenance_kind': None}, {'maintenance_kind': True},
                      {'metadata_refresh': 1}, {'metadata_refresh': 'true'},
                      {'metadata_modified_at': '2026-12-03T08:30:00Z'},
                      {'media_replacements': None}, {'media_replacements': {}}):
            with self.subTest(extra=extra), self.assertRaises(m.Refused):
                m.validate_payload(payload([operation(post(), 'update', **extra)]))
        for key, value in [('maintenance_kind', 'correction'), ('metadata_refresh', False),
                           ('metadata_modified_at', '2026-12-03T08:30:00Z'), ('media_replacements', [])]:
            with self.subTest(key=key), self.assertRaisesRegex(m.Refused, 'DELETE_MUST_BE_EXACT'):
                m.validate_payload(payload([operation(post(), **{key: value})]))

    def test_correction_invalid_editorial_fields_are_refused(self):
        content = correction_article()
        for extra in ({'title': ''}, {'title': '&nbsp;'}, {'title': 'x' * 61}, {'title': '<b>Title</b>'},
                      {'labels': ['one']}, {'labels': ['one', 'ONE', 'two']},
                      {'labels': ['one', '', 'three']}, {'labels': ['one', 2, 'three']},
                      {'description': 'x' * 151}, {'title': 'women football'},
                      {'labels': ['سيدات', 'كرة القدم', 'تحليل']}, {'title': 'عالم المستديرة'}):
            with self.subTest(extra=extra), self.assertRaises(m.Refused):
                checked_update(post(), content=content, maintenance_kind='correction', **extra)
        for bad in (content.replace('<h2>Tactical review</h2>', ''),
                    content.replace('<h2>', '<h2 hidden>'),
                    content.replace('<h2>', '<h2 class="sr-only">'),
                    content.replace('<h2>', '<h2 class="source">'),
                    content.replace('https://www.fottballcia.com/', 'http://www.fottballcia.com/'),
                    content.replace('keep-1.html', 'keep-0.html'),
                    content + '<p>women football</p>', content + '<p>عالم المستديرة</p>',
                    content + '<meta name="description" content="' + 'x' * 151 + '">'):
            with self.subTest(bad=bad[-120:]), self.assertRaises(m.Refused):
                checked_update(post(), content=bad, maintenance_kind='correction')

    def test_correction_true_prose_excludes_lists_hidden_and_repetition(self):
        content = correction_article()
        for bad in (content.replace('<p>', '<ul><li>').replace('</p>', '</li></ul>'),
                    content.replace('<p>', '<p hidden>'),
                    '<h2>Analysis</h2><p>' + 'Useful tactical context matters for every football report. ' * 100 + '</p>' + content[content.index('<ul>'):]):
            with self.subTest(bad=bad[:80]), self.assertRaisesRegex(m.Refused, 'EDITORIAL_POLICY'):
                checked_update(post(), content=bad, maintenance_kind='correction')

    def test_correction_links_in_lists_allowed_but_hidden_media_and_sources_ignored(self):
        content = correction_article()
        checked_update(post(), content=content, maintenance_kind='correction')
        beginning, links = content.split('<ul>', 1)
        links = '<ul>' + links
        for hidden in ('<div hidden>' + links + '</div>', '<figure>' + links + '</figure>',
                       '<figcaption>' + links + '</figcaption>', '<div class="source">' + links + '</div>',
                       '<div style="display:none">' + links + '</div>', '<div aria-hidden="true">' + links + '</div>',
                       links.replace('Related analysis', '<img src="https://images.org/related.jpg">')):
            with self.subTest(hidden=hidden[:80]), self.assertRaisesRegex(m.Refused, 'EDITORIAL_POLICY'):
                # Original media matches; refusal must be editorial, not media preservation.
                checked_update(post(content=beginning + hidden), content=beginning + hidden, maintenance_kind='correction')

    def test_correction_unsafe_html_rejected_even_if_originally_present(self):
        for unsafe in ('<a href="data:text/html,evil">bad</a>', '<div onclick="alert(1)">bad</div>',
                       '<div style="background:url(javascript:alert(1))">bad</div>',
                       '<style>body{display:none}</style>', '<a href="https://example.org" href="javascript:alert(1)">bad</a>'):
            content = correction_article() + unsafe
            with self.subTest(unsafe=unsafe), self.assertRaises(m.Refused):
                checked_update(post(content=content), content=content, maintenance_kind='correction')

    def test_metadata_refresh_exact_title_description_date_and_old_newsarticle(self):
        for kind in ('NewsArticle', 'Article'):
            f = metadata_fixture(kind)
            with self.subTest(kind=kind):
                m.media_safe(f['original'], f['desired'], set(), metadata_context=f['context'])
                with self.assertRaises(m.Refused):
                    m.media_safe(f['original'], f['desired'], set())

    def test_metadata_refresh_fallback_title_and_validation_only_fields(self):
        f = metadata_fixture()
        row = post(content=correction_article() + f['original'])
        row['title'] = f['context']['title']
        op = operation(row, 'update', maintenance_kind='correction', metadata_refresh=True,
                       metadata_modified_at=f['context']['metadata_modified_at'], description=f['context']['description'],
                       content=correction_article() + f['desired'])
        api, planned = self.prepare(FakeAPI([row]), [op])
        self.assertEqual(set(planned['entries'][0]['patch']), {'content'})
        m.apply(self.out, api)
        self.assertEqual(api.rows['1']['content'], op['content'])
        self.assertEqual(api.rows['1']['published'], row['published'])
        self.assertFalse({'maintenance_kind', 'metadata_refresh', 'metadata_modified_at', 'description', 'media_replacements'} & set(api.rows['1']))
        self.assertTrue(all(set(call[2]) <= {'content', 'title', 'labels'} for call in api.calls if call[1] == 'PATCH'))

    def test_metadata_refresh_requires_explicit_valid_iso_instant(self):
        for stamp in (None, '', 'today', '2026-12-03', '2026-12-03T08:30:00',
                      '2026-13-03T08:30:00Z', '2026-12-03T25:30:00Z'):
            op = operation(post(), 'update', metadata_refresh=True)
            if stamp is not None:
                op['metadata_modified_at'] = stamp
            with self.subTest(stamp=stamp), self.assertRaisesRegex(m.Refused, 'ISO_METADATA'):
                m.validate_payload(payload([op]))

    def test_metadata_refresh_no_description_op_keeps_original_description(self):
        f = metadata_fixture()
        f['context'].pop('description')
        f['changed']['description'] = f['node']['description']
        desired = f['new_image'] + schema_script(f['changed']) + f['sports'] + f['executable']
        m.media_safe(f['original'], desired, set(), metadata_context=f['context'])
        with self.assertRaises(m.Refused):
            m.media_safe(f['original'], f['desired'], set(), metadata_context=f['context'])

    def test_metadata_refresh_other_newsarticle_properties_and_uris_blocked(self):
        f = metadata_fixture()
        mutations = [{'headline': 'Wrong headline'}, {'description': 'Wrong description'},
                     {'dateModified': '2026-12-04T08:30:00Z'}, {'datePublished': '2026-12-03T08:30:00Z'},
                     {'@type': 'Article'}, {'url': 'https://example.org/replacement'},
                     {'image': 'https://images.org/unreviewed.jpg'},
                     {'author': {'@type': 'Person', 'name': 'New author'}},
                     {'publisher': {'@type': 'Organization', 'name': 'Other publisher'}},
                     {'mainEntityOfPage': {'@id': 'https://example.org/elsewhere'}}, {'extra': 'new wrapper property'}]
        for changes in mutations:
            node = copy.deepcopy(f['changed'])
            node.update(changes)
            desired = f['new_image'] + schema_script(node) + f['sports'] + f['executable']
            with self.subTest(changes=changes), self.assertRaises(m.Refused):
                m.media_safe(f['original'], desired, set(), metadata_context=f['context'])
        for raw in (schema_script({'@graph': [f['changed']]}),
                    schema_script(f['changed']).replace('id="article-data"', 'id="new-id"'),
                    schema_script(f['changed']).replace('"headline":', '"headline":"duplicate", "headline":')):
            with self.subTest(raw=raw[:100]), self.assertRaises(m.Refused):
                m.media_safe(f['original'], f['new_image'] + raw + f['sports'] + f['executable'], set(), metadata_context=f['context'])

    def test_metadata_refresh_graph_changes_only_existing_article_nodes(self):
        f = metadata_fixture()
        organization = {'@type': 'Organization', 'name': 'Footballcia', 'url': m.SITE}
        old = {'@context': 'https://schema.org', '@graph': [f['node'], organization]}
        new = {'@context': 'https://schema.org', '@graph': [f['changed'], organization]}
        m.media_safe(schema_script(old), schema_script(new), set(), metadata_context=f['context'])
        new['@graph'][1] = {'@type': 'Organization', 'name': 'Changed', 'url': m.SITE}
        with self.assertRaises(m.Refused):
            m.media_safe(schema_script(old), schema_script(new), set(), metadata_context=f['context'])

    def test_metadata_refresh_sportsevent_and_executable_scripts_byte_exact(self):
        f = metadata_fixture()
        for desired in (f['desired'].replace('EventScheduled', 'EventCompleted'),
                        f['desired'].replace('"endDate":"2026-11-01', '"endDate":"2026-11-02'),
                        f['desired'].replace('/* original bytes */', '/* changed bytes */'),
                        f['desired'].replace('<script  src=', '<script src='),
                        f['desired'].replace(f['sports'], f['sports'].replace(' {', '{')),
                        f['desired'] + schema_script({'@type': 'NewsArticle', 'url': 'https://example.org/new'}),
                        f['desired'] + '<script>alert(1)</script>'):
            with self.subTest(desired=desired[-200:]), self.assertRaises(m.Refused):
                m.media_safe(f['original'], desired, set(), metadata_context=f['context'])
        # An entire script containing SportsEvent stays verbatim, even with an Article sibling.
        combined = schema_script({'@graph': [f['node'], {'@type': 'SportsEvent', 'eventStatus': 'https://schema.org/EventScheduled'}]})
        m.media_safe(combined, combined, set(), metadata_context=f['context'])
        with self.assertRaises(m.Refused):
            m.media_safe(combined, combined.replace('Old title', f['context']['title']), set(), metadata_context=f['context'])

    def test_metadata_refresh_image_changes_only_existing_alt_title_to_effective_title(self):
        f = metadata_fixture()
        for desired in (f['desired'].replace('cover.jpg', 'other.jpg', 1),
                        f['desired'].replace('full.jpg', 'other.jpg', 1),
                        f['desired'].replace('width:100%', 'width:80%', 1),
                        f['desired'].replace('width="800"', 'width="600"', 1),
                        f['desired'].replace('alt="' + f['context']['title'] + '"', 'alt="Unrelated"', 1),
                        f['desired'].replace('<img ', '<img onerror="alert(1)" ', 1),
                        f['desired'].replace('<img ', '<img data-extra="x" ', 1)):
            with self.subTest(desired=desired[:200]), self.assertRaises(m.Refused):
                m.media_safe(f['original'], desired, set(), metadata_context=f['context'])
        with self.assertRaises(m.Refused):
            m.media_safe('<img src="https://images.org/a.jpg">', '<img src="https://images.org/a.jpg" alt="' + f['context']['title'] + '">', set(), metadata_context=f['context'])

    def test_metadata_refresh_image_title_uses_decoded_text_not_active_markup(self):
        context = {'title': 'A & "B"', 'metadata_modified_at': '2026-12-03T08:30:00+03:00'}
        m.media_safe('<img src="https://images.org/a.jpg" alt="Old">',
                     '<img src="https://images.org/a.jpg" alt="A &amp; &quot;B&quot;">', set(), metadata_context=context)

    def test_reviewed_cover_exact_replacement_with_public_attribution_allowed(self):
        cover = reviewed_cover()
        row = post(content=correction_article() + cover['before'])
        desired = correction_article() + cover['after']
        entries = checked_update(row, maintenance_kind='correction', content=desired, media_replacements=[cover])
        self.assertEqual(entries[0]['patch'], {'content': desired})
        with self.assertRaises(m.Refused):
            m.media_safe(row['content'], desired, set())

    def test_reviewed_cover_does_not_automatically_rewrite_proposed_content(self):
        cover = reviewed_cover()
        row = post(content=correction_article() + cover['before'])
        with self.assertRaisesRegex(m.Refused, 'EXACT_REVIEWED_COVER_AFTER'):
            checked_update(row, maintenance_kind='correction', content=row['content'], media_replacements=[cover])
        with self.assertRaisesRegex(m.Refused, 'EXACT_REVIEWED_COVER_AFTER'):
            m.media_safe(row['content'], correction_article() + '<img src="https://commons.wikimedia.org/stadium.jpg" alt="Stadium">',
                         set(), media_replacements=[cover])

    def test_reviewed_cover_accepts_passive_blogger_cover_attributes(self):
        original = '<div class="separator" style="clear:both;text-align:center"><a href="https://images.org/full.jpg" imageanchor="1" style="margin-left:1em;margin-right:1em"><img border="0" data-original-height="600" data-original-width="800" width="800" height="600" src="https://images.org/cover.jpg"></a></div>'
        cover = reviewed_cover(before=original)
        m.media_safe(original, cover['after'], set(), media_replacements=[cover])

    def test_reviewed_cover_before_must_match_exactly_once(self):
        cover = reviewed_cover()
        for original in ('<img src="https://images.org/other.jpg">', cover['before'] * 2,
                         cover['before'].replace('class="separator"', 'class="other"')):
            with self.subTest(original=original), self.assertRaisesRegex(m.Refused, 'BEFORE_MUST_OCCUR_ONCE'):
                m.media_safe(original, cover['after'], set(), media_replacements=[cover])

    def test_reviewed_cover_schema_and_review_evidence_fail_closed(self):
        cover = reviewed_cover()
        for changes in ({'reason': ''}, {'evidence_urls': []}, {'evidence_urls': ['http://example.org/source']},
                        {'before': ''}, {'after': ''}, {'after': cover['before']}, {'extra': True}):
            item = dict(cover, **changes)
            with self.subTest(changes=changes), self.assertRaises(m.Refused):
                m.validate_payload(payload([operation(post(), 'update', media_replacements=[item])]))
        with self.assertRaisesRegex(m.Refused, 'ONE_REVIEWED_COVER_ONLY'):
            m.validate_payload(payload([operation(post(), 'update', media_replacements=[cover, cover])]))

    def test_reviewed_cover_unsafe_active_and_non_https_content_forbidden(self):
        cover = reviewed_cover()
        for after in ('<p>No image</p>', '<img src="http://images.org/a.jpg">', '<img src="data:image/png,AAAA">',
                      '<img src="javascript:alert(1)">', '<img src="https://images.org/a.jpg" onerror="alert(1)">',
                      '<img src="https://images.org/a.jpg" srcset="javascript:alert(1)">',
                      '<img src="https://images.org/a.jpg" style="background:url(javascript:alert(1))">',
                      '<a href="javascript:alert(1)"><img src="https://images.org/a.jpg"></a>',
                      '<img src="https://images.org/a.jpg"><script>alert(1)</script>',
                      '<img src="https://images.org/a.jpg"><iframe src="https://example.org"></iframe>',
                      '<blockquote><img src="https://images.org/a.jpg"></blockquote>',
                      '<video><img src="https://images.org/a.jpg"></video>',
                      '<audio><img src="https://images.org/a.jpg"></audio>',
                      '<object><img src="https://images.org/a.jpg"></object>',
                      '<embed src="https://images.org/a.jpg"><img src="https://images.org/a.jpg">',
                      '<div><img src="https://images.org/a.jpg">',
                      '<img src="https://images.org/a.jpg"><script',
                      '<img src="https://images.org/a.jpg"><![CDATA[hidden]]>'):
            with self.subTest(after=after), self.assertRaises(m.Refused):
                m.validate_payload(payload([operation(post(), 'update', media_replacements=[dict(cover, after=after)])]))
        with self.assertRaises(m.Refused):
            m.validate_replacements([dict(cover, before=cover['before'] + '<script>alert(1)</script>')])

    def test_reviewed_cover_cannot_authorize_extra_media_or_active_html(self):
        cover = reviewed_cover()
        for extra in ('<img src="https://images.org/extra.jpg">', '<iframe src="https://example.org"></iframe>',
                      '<img src="https://images.org/extra.jpg" onerror="alert(1)">',
                      '<a href="javascript:alert(1)">Unsafe</a>', '<div onclick="alert(1)">Unsafe</div>',
                      '<script>alert(1)</script>'):
            with self.subTest(extra=extra), self.assertRaises(m.Refused):
                m.media_safe(cover['before'], cover['after'] + extra, set(), media_replacements=[cover])

    def test_metadata_newsarticle_image_change_requires_derived_reviewed_cover_mapping(self):
        f = metadata_fixture()
        cover = reviewed_cover(before=f['image'], after=f['new_image'].replace(
            'https://images.org/cover.jpg', 'https://commons.wikimedia.org/stadium.jpg'))
        changed = dict(f['changed'], image='https://commons.wikimedia.org/stadium.jpg')
        desired = cover['after'] + schema_script(changed) + f['sports'] + f['executable']
        m.media_safe(f['original'], desired, set(), metadata_context=f['context'], media_replacements=[cover])
        # No declaration, a different URL, or replacing an unrelated URI must fail.
        with self.assertRaises(m.Refused):
            m.media_safe(f['original'], desired, set(), metadata_context=f['context'])
        for changes in ({'image': 'https://images.org/unreviewed.jpg'},
                        {'url': 'https://commons.wikimedia.org/stadium.jpg'},
                        {'author': {'@type': 'Person', 'name': 'Editor', 'url': 'https://commons.wikimedia.org/stadium.jpg'}}):
            node = dict(changed, **changes)
            with self.subTest(changes=changes), self.assertRaises(m.Refused):
                m.media_safe(f['original'], cover['after'] + schema_script(node) + f['sports'] + f['executable'],
                             set(), metadata_context=f['context'], media_replacements=[cover])
        with self.assertRaises(m.Refused):
            m.media_safe(f['original'], desired.replace(f['sports'], f['sports'].replace(
                'https://images.org/cover.jpg', 'https://commons.wikimedia.org/stadium.jpg')),
                set(), metadata_context=f['context'], media_replacements=[cover])

    def test_metadata_newsarticle_image_objects_and_lists_preserve_other_fields(self):
        f = metadata_fixture()
        cover = reviewed_cover(before=f['image'], after=f['new_image'].replace(
            'https://images.org/cover.jpg', 'https://commons.wikimedia.org/stadium.jpg'))
        old_image = [{'@type': 'ImageObject', 'url': 'https://images.org/cover.jpg',
                      'contentUrl': 'https://images.org/cover.jpg', 'width': 800, 'creditText': 'Original credit'},
                     'https://images.org/unrelated.jpg']
        new_image = copy.deepcopy(old_image)
        new_image[0].update(url='https://commons.wikimedia.org/stadium.jpg', contentUrl='https://commons.wikimedia.org/stadium.jpg')
        old = cover['before'] + schema_script(dict(f['node'], image=old_image))
        new = cover['after'] + schema_script(dict(f['changed'], image=new_image))
        m.media_safe(old, new, set(), metadata_context=f['context'], media_replacements=[cover])
        new_image[0]['width'] = 1200
        with self.assertRaises(m.Refused):
            m.media_safe(old, cover['after'] + schema_script(dict(f['changed'], image=new_image)),
                         set(), metadata_context=f['context'], media_replacements=[cover])

    def test_metadata_article_image_not_authorized_by_newsarticle_image_exception(self):
        f = metadata_fixture('Article')
        cover = reviewed_cover(before=f['image'], after=f['new_image'].replace(
            'https://images.org/cover.jpg', 'https://commons.wikimedia.org/stadium.jpg'))
        # Reviewed cover is allowed, but the additional image-field exception is NewsArticle-only.
        desired = cover['after'] + schema_script(f['changed']) + f['sports'] + f['executable']
        m.media_safe(f['original'], desired, set(), metadata_context=f['context'], media_replacements=[cover])
        with self.assertRaises(m.Refused):
            m.media_safe(f['original'], desired.replace('"image": "https://images.org/cover.jpg"',
                '"image": "https://commons.wikimedia.org/stadium.jpg"'), set(),
                metadata_context=f['context'], media_replacements=[cover])

    def test_metadata_refresh_non_article_scripts_have_no_semantic_edit_permission(self):
        f = metadata_fixture()
        original = schema_script({'@type': 'Organization', 'name': 'Footballcia', 'url': m.SITE})
        m.media_safe(original, original, set(), metadata_context=f['context'])
        for desired in (original.replace('Footballcia', 'Other name'), original.replace('> {', '>{'),
                        original.replace('{', '{ ', 1)):
            if desired != original:
                with self.subTest(desired=desired), self.assertRaises(m.Refused):
                    m.media_safe(original, desired, set(), metadata_context=f['context'])

    def test_metadata_refresh_does_not_rewrite_missing_expected_schema_fields(self):
        f = metadata_fixture()
        with self.assertRaises(m.Refused):
            m.media_safe(f['original'], f['original'], set(), metadata_context=f['context'])
        changed = copy.deepcopy(f['changed'])
        changed.pop('dateModified')
        with self.assertRaises(m.Refused):
            m.media_safe(f['original'], f['new_image'] + schema_script(changed) + f['sports'] + f['executable'],
                         set(), metadata_context=f['context'])

    def test_correction_keeps_global_policy_and_new_validator_unchanged(self):
        before = m.policy.POLICY_PATH.read_bytes()
        validator = m.policy.validate_article
        checked_update(post(), maintenance_kind='correction', content=correction_article())
        self.assertEqual(m.policy.POLICY_PATH.read_bytes(), before)
        self.assertIs(m.policy.validate_article, validator)
        self.assertEqual(m.policy.load_policy()['min_original_prose_words'], 600)
        with self.assertRaisesRegex(m.policy.PolicyError, '600'):
            validator({'title': post()['title'], 'labels': post()['labels'], 'content': correction_article()})

    def test_reviewed_cover_existing_photo_first_styles_are_passive(self):
        cover = ('<div class="post-cover" data-ph="1" data-cover="photo-v1">'
                 '<img src="https://images.org/photo.jpg" alt="نص" width="1200" height="675" '
                 'style="width:100%;height:auto;border-radius:12px;width:auto!important;'
                 'max-width:min(100%,1200px)!important;height:auto!important;object-fit:contain" '
                 'data-cover="photo-v1"/></div>')
        self.assertEqual(m.SafeCover(cover).images, 1)
        for function in ('url(evil)', 'image-set(evil)', 'expression(evil)'):
            with self.subTest(function=function), self.assertRaises(m.Refused):
                m.SafeCover(cover.replace('min(100%,1200px)', function))

    def test_correction_preserves_existing_blogger_video_object_only(self):
        video = '<object class="BLOG_video_class" contentid="existing" width="320" height="266"></object>'
        row = post(content='<p>نص قديم</p>' + video)
        checked_update(row, maintenance_kind='correction', content=correction_article() + video)
        with self.assertRaises(m.Refused):
            checked_update(row, maintenance_kind='correction', content=correction_article() + video + video)
        with self.assertRaises(m.Refused):
            m.validate_correction({'title': row['title'], 'labels': row['labels'],
                                   'content': correction_article() + video})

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
