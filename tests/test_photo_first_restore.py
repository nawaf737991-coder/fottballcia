import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import photo_first_restore as p
from navy_cover_migrate import migrate_cover, first_cover


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source, self.out = self.root / 'source', self.root / 'out'
        self.original = ('<div class="post-cover"><img src="https://blogger.googleusercontent.com/img/a.jpg" '
                         'width="130" height="250" style="height:250px" alt="exact"/>'
                         '<div>Credit: <a href="https://commons.wikimedia.org/wiki/File:A.jpg">author</a></div></div>\n'
                         '<p>Literal prose &amp; untouched.</p><iframe src="https://video.invalid/embed"></iframe>'
                         '<img src="https://blogger.googleusercontent.com/img/later.jpg"/>'
                         '<script type="application/ld+json">{"@type":"NewsArticle",'
                         '"datePublished":"old-time", "dateModified":"old-time",'
                         '"image":"https://blogger.googleusercontent.com/img/a.jpg"}</script>')
        self.before = dict(id='123', title='Title', url='https://example.blogspot.com/post.html',
                           published='2026-01-01T00:00:00Z', labels=['A'], content=self.original, etag='old')
        self.navy, _ = migrate_cover(self.original, p.nb.ASSET_BASE + '123.jpg', 'Title')
        self.after = dict(self.before, content=self.navy, etag='fresh')
        p.dump(self.source / 'before' / '123.json', self.before)
        p.dump(self.source / 'after' / '123.json', self.after)
        p.dump(self.source / 'plan.json', dict(items=[dict(id='123',
               before_sha256=p.digest(self.original), after_sha256=p.digest(self.navy))]))

    def plan(self, live=None, overrides=None, candidate_manifest=None):
        with patch.object(p, 'all_live', return_value=[live or self.after]), patch.object(p, 'api') as api:
            p.plan_run(self.source, self.out, candidate_manifest, overrides)
            api.assert_not_called()
        return p.load(self.out / 'plan.json')

    def ready(self):
        self.plan()
        with patch.object(p, 'check_asset', return_value=dict(status=200, mime='image/jpeg')):
            p.assets_run(self.out)
        p.backup_receipt(self.out, '42')

    def test_plan_read_only_full_backup(self):
        plan = self.plan()
        self.assertEqual(len(plan['items']), 1)
        self.assertEqual(p.load(self.out / 'before' / 'all-live-posts.json'), [self.after])
        self.assertFalse((self.out / 'journal.jsonl').exists())
        with self.assertRaises(ValueError):
            p.plan_run(self.source, self.out)

    def test_prose_credits_later_images_embeds_times_byte_exact(self):
        restored, url, reason = p.restore_content(self.before, self.after)
        tail = self.original[self.original.index('<div>Credit:'):]
        self.assertTrue(restored.endswith(tail))
        self.assertEqual(first_cover(restored)['src'], first_cover(self.original)['src'])
        self.assertEqual(first_cover(restored)['width'], '130')
        self.assertEqual(first_cover(restored)['height'], '250')
        self.assertIn('max-width:min(100%,130px)', restored)
        self.assertIn('height:auto!important', restored)
        self.assertEqual(first_cover(restored)['marker'], 'photo-v1')

    def test_proof_rejects_nonimage_changes(self):
        broken = dict(self.after, content=self.navy.replace('Literal prose', 'Changed prose'))
        with self.assertRaisesRegex(ValueError, 'image-only'):
            p.restore_content(self.before, broken)

    def test_no_women_policy_skips_without_body_mutation(self):
        for field, value in [('title', 'أخبار كرة القدم للسيدات'),
                             ('content', self.original + '<p>WSL match</p>'),
                             ('url', 'https://example.com/spurs-match-anyone-win-man-city-boosts')]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'policy-no-women'):
                p.restore_content(dict(self.before, **{field: value}), self.after)

    def test_exact_content_guard(self):
        changed = dict(self.after, content=self.navy + ' ')
        plan = self.plan(changed)
        self.assertEqual(plan['items'], [])
        self.assertIn('concurrent', plan['skipped'][0]['reason'])

    def test_metadata_guard(self):
        for key, value in [('title', 'changed'), ('published', 'tomorrow'), ('url', 'other'),
                           ('labels', ['new']), ('status', 'DRAFT')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                p.assert_metadata(self.after, dict(self.after, **{key: value}))

    def test_patch_content_only_fresh_etag_and_idempotence(self):
        self.ready()
        calls = []
        current = copy.deepcopy(self.after)
        def fake(path, method='GET', data=None, etag='', **kw):
            calls.append((method, data, etag))
            if method == 'PATCH':
                self.assertEqual(set(data), {'content'})
                self.assertEqual(etag, 'fresh')
                current.update(data)
            return copy.deepcopy(current)
        with patch.object(p, 'api', side_effect=fake):
            p.apply_run(self.out, 3)
            p.apply_run(self.out)
        self.assertEqual(sum(c[0] == 'PATCH' for c in calls), 1)
        self.assertEqual(p.nb.journal_rows(self.out)[-1]['status'], 'idempotent')

    def test_apply_concurrent_metadata_or_content_never_overwritten(self):
        self.ready()
        for current in (dict(self.after, title='new'), dict(self.after, content=self.navy + 'new')):
            with patch.object(p, 'api', return_value=current) as api:
                p.apply_run(self.out)
                self.assertEqual(api.call_count, 1)
        self.assertTrue(all(r['status'] == 'skipped-concurrent' for r in p.nb.journal_rows(self.out)))

    def test_requires_successful_full_backup_upload(self):
        self.plan()
        with patch.object(p, 'api') as api, self.assertRaises(FileNotFoundError):
            p.apply_run(self.out)
        api.assert_not_called()

    def test_asset_404_skip_no_patch(self):
        self.plan()
        with patch.object(p, 'check_asset', side_effect=urllib.error.HTTPError('u',404,'missing',{},None)):
            p.assets_run(self.out)
        p.backup_receipt(self.out, '42')
        with patch.object(p, 'api', return_value=self.after) as api:
            p.apply_run(self.out)
            self.assertEqual(api.call_count, 1)
        self.assertEqual(p.nb.journal_rows(self.out)[-1]['status'], 'skipped-asset')

    def test_unsupported_urls_and_cross_post_manifest(self):
        for url in ('http://blogger.googleusercontent.com/a', 'https://evil.com/a.jpg',
                    'https://nawaf737991-coder.github.io/other/a.jpg',
                    'https://blogger.googleusercontent.com:443/a',
                    'https://user@blogger.googleusercontent.com/a',
                    'https://media.api-sports.io/football/teams/not-a-number.png'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                p.validate_url(url)
        with self.assertRaisesRegex(ValueError, 'same-post'):
            p.restore_content(self.before, self.after, dict(approved=True, id='999',
                              url=first_cover(self.original)['src']))

    def test_expected_photo_is_idempotent_during_plan(self):
        html, _, _ = p.restore_content(self.before, self.after)
        plan = self.plan(dict(self.after, content=html))
        self.assertTrue(plan['items'][0]['already_restored'])

    def test_audit_manifest_preserved_manual_and_block_generic(self):
        url = first_cover(self.original)['src']
        row = p.manifest_row(dict(id='123', original_url=url, restore_bool=False,
                                 category='manual_blogger_original_unverified',
                                 source='metadata-only', credit='<do-not-inject/>'))
        self.assertTrue(row['approved'])
        html, restored_url, reason = p.restore_content(self.before, self.after, row)
        self.assertEqual(reason, 'preserved-original')
        self.assertNotIn('<do-not-inject/>', html)
        row['kind'] = 'generated_green_generic_text_fallback'
        with self.assertRaisesRegex(ValueError, 'generic green'):
            p.restore_content(self.before, self.after, row)

    def test_public_429_does_not_erase_api_verification(self):
        self.ready()
        html, _, _ = p.restore_content(self.before, self.after)
        p.journal(self.out, id='123', status='applied')
        def fail(*a, **kw):
            self.assertTrue(p.load(self.out / 'verification.json')['api_verified'])
            raise urllib.error.HTTPError('u',429,'limited',{},None)
        with patch.object(p, 'all_live', return_value=[dict(self.after, content=html)]), \
             patch.object(p.urllib.request, 'urlopen', side_effect=fail), patch.object(p.time, 'sleep') as sleep:
            result = p.verify_run(self.out, public=True)
        self.assertTrue(result['api_verified'])
        self.assertEqual(result['public_examples'][0]['status'], 429)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [10,20,40])
        self.assertTrue(p.load(self.out / 'verification.json')['api_verified'])

    def test_partial_canary_resume_verifies_all_and_no_duplicate_patch(self):
        entries = []
        current = {}
        for ident in ('123', '124', '125', '126'):
            before = dict(self.before, id=ident)
            navy, _ = migrate_cover(self.original, p.nb.ASSET_BASE + ident + '.jpg', 'Title')
            after = dict(before, content=navy, etag='etag-' + ident)
            current[ident] = after
            p.dump(self.source / 'before' / (ident + '.json'), before)
            p.dump(self.source / 'after' / (ident + '.json'), after)
            entries.append(dict(id=ident, before_sha256=p.digest(self.original), after_sha256=p.digest(navy)))
        p.dump(self.source / 'plan.json', dict(items=entries))
        # Fifth LIVE post is an untouched fallback and must also be verified.
        current['127'] = dict(self.after, id='127')
        with patch.object(p, 'all_live', side_effect=lambda: list(current.values())):
            p.plan_run(self.source, self.out)
        with patch.object(p, 'check_asset', return_value=dict(status=200)):
            p.assets_run(self.out)
        p.backup_receipt(self.out, '42')
        mutations = []
        def fake(path, method='GET', data=None, etag='', **kw):
            ident = path.rsplit('/', 1)[1]
            if method == 'PATCH':
                self.assertEqual(etag, 'etag-' + ident)
                mutations.append(ident)
                current[ident] = dict(current[ident], **data)
            return copy.deepcopy(current[ident])
        with patch.object(p, 'api', side_effect=fake), \
             patch.object(p, 'all_live', side_effect=lambda: list(current.values())):
            p.apply_run(self.out, 3)
            self.assertEqual(len(mutations), 3)
            canary = p.verify_run(self.out)
            self.assertEqual(canary['restored'], 3)
            self.assertEqual(canary['checked'], 5)
            p.apply_run(self.out)
            final = p.verify_run(self.out)
        self.assertEqual(mutations, ['123', '124', '125', '126'])
        self.assertEqual(final['restored'], 4)
        self.assertTrue(final['api_verified'])

    def test_etag_precondition_is_skipped_without_retry_patch(self):
        self.ready()
        with patch.object(p, 'api', side_effect=[self.after, RuntimeError('HTTP 412 precondition')]) as api:
            p.apply_run(self.out)
        self.assertEqual(api.call_count, 2)
        self.assertEqual(p.nb.journal_rows(self.out)[-1]['status'], 'skipped-concurrent')

    def test_tampered_full_backup_blocks_mutation(self):
        self.ready()
        p.dump(self.out / 'before' / 'all-live-posts.json', [])
        with patch.object(p, 'api') as api, self.assertRaisesRegex(ValueError, 'Backup upload'):
            p.apply_run(self.out)
        api.assert_not_called()

    def test_public_unexpected_error_keeps_api_results(self):
        self.ready()
        html, _, _ = p.restore_content(self.before, self.after)
        p.journal(self.out, id='123', status='applied')
        with patch.object(p, 'all_live', return_value=[dict(self.after, content=html)]), \
             patch.object(p, 'public_check', side_effect=ValueError('public parser unavailable')):
            result = p.verify_run(self.out, public=True)
        self.assertTrue(result['api_verified'])
        self.assertTrue(result['public_examples'][0]['deferred'])

    def test_missing_collection_post_is_verified_by_exact_id_get_only(self):
        self.ready()
        html, _, _ = p.restore_content(self.before, self.after)
        post = dict(self.after, content=html)
        p.journal(self.out, id='123', status='applied')
        with patch.object(p, 'all_live', return_value=[]), patch.object(p, 'api', return_value=post) as api:
            result = p.verify_run(self.out)
        api.assert_called_once_with('/posts/123')
        self.assertTrue(result['api_verified'])
        self.assertEqual(result['restored'], 1)
        self.assertEqual(result['direct_rechecks'], ['123'])

    def override(self, ident='123', **updates):
        return dict(dict(url=p.OVERRIDE_BASE + ident + '.jpg', kind='photo-v1',
                    caption='Archive stadium photo, not a current event.', asset_sha256='a' * 64,
                    credit_html='Archive photo: Author via <a href="https://commons.wikimedia.org/wiki/File:New.jpg" '
                                'rel="nofollow noopener" target="_blank">Commons</a>, '
                                '<a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA</a>.'), **updates)

    def override_file(self, row=None):
        path = self.root / 'overrides.json'
        p.dump(path, {'123': row or self.override()})
        return path

    def test_override_surgical_cover_credit_schema_and_metadata(self):
        before = copy.deepcopy(self.before)
        after = copy.deepcopy(self.after)
        row = self.override()
        html, url, reason = p.restore_content(before, after, override=row)
        self.assertEqual(before, self.before)
        self.assertEqual(after, self.after)
        self.assertEqual(p.metadata(dict(after, content=html)), p.metadata(before))
        self.assertEqual(url, row['url'])
        self.assertEqual(reason, 'validated-photo-v1-override')
        self.assertEqual(first_cover(html)['src'], url)
        self.assertEqual(first_cover(html)['alt'], row['caption'])
        self.assertEqual(first_cover(html)['marker'], 'photo-v1')
        self.assertNotIn('wiki/File:A.jpg', html)
        self.assertEqual(html.count('Archive photo: Author'), 1)
        self.assertIn('class="photo-credit"', html)
        old_url = first_cover(self.original)['src']
        body = self.original[self.original.index('\n<p>'):]
        self.assertTrue(html.endswith(body.replace('"image":"' + old_url + '"', '"image":"' + url + '"')))
        self.assertIn('"datePublished":"old-time", "dateModified":"old-time"', html)
        # The caption is used as alt, not duplicated as extra article prose.
        self.assertEqual(html.count(row['caption']), 1)

    def test_override_must_not_bypass_archived_replay_proof(self):
        broken = dict(self.after, content=self.navy.replace('Literal prose', 'Changed prose'))
        with self.assertRaisesRegex(ValueError, 'image-only'):
            p.restore_content(self.before, broken, override=self.override())

    def test_override_replaces_generic_only_if_validated(self):
        manifest = dict(approved=True, id='123', url=first_cover(self.original)['src'],
                        kind='generated_green_generic_text_fallback')
        html, url, _ = p.restore_content(self.before, self.after, manifest, self.override())
        self.assertEqual(first_cover(html)['src'], self.override()['url'])
        with self.assertRaisesRegex(ValueError, 'generic green'):
            p.restore_content(self.before, self.after, manifest)
        with self.assertRaises(ValueError):
            p.restore_content(self.before, self.after, manifest, self.override(asset_sha256='bad'))

    def test_override_rejects_wrong_id_url_kind_and_hash(self):
        for updates in ({'id': '999'}, {'url': p.OVERRIDE_BASE + '999.jpg'},
                        {'url': p.OVERRIDE_BASE + '123.jpg?x=1'},
                        {'url': p.OVERRIDE_BASE + '123.jpg#credit'},
                        {'url': p.OVERRIDE_BASE.replace('https:', 'http:') + '123.jpg'},
                        {'url': p.OVERRIDE_BASE + '%31%32%33.jpg'},
                        {'kind': 'generated_green_generic_text_fallback'},
                        {'asset_sha256': ''}, {'asset_sha256': 'a' * 63},
                        {'asset_sha256': 'g' * 64}, {'asset_sha256': None}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                p.restore_content(self.before, self.after, override=self.override(**updates))
        with self.assertRaises(ValueError):
            p.validate_override('not-numeric', self.override())
        upper = p.validate_override('123', self.override(asset_sha256='A' * 64))
        self.assertEqual(upper['asset_sha256'], 'a' * 64)

    def test_override_credit_html_is_minimal_safe_anchor_whitelist(self):
        for credit in ('<script>alert(1)</script>', '<img src="https://example.com/a.jpg">',
                       '<a href="javascript:alert(1)">bad</a>',
                       '<a href="https://example.com" onclick="bad()">bad</a>',
                       '<a href="https://example.com" style="color:red">bad</a>',
                       '<a href="https://example.com" target="_blank">bad</a>',
                       '<a href="https://example.com" href="https://other.com">bad</a>',
                       '<a href="https://example.com"><a href="https://other.com">bad</a></a>',
                       '<a href="https://example.com">unclosed', '<!--bad-->',
                       '<!DOCTYPE html>', '<?bad x?>', '<a href="https://example.com"/>',
                       '<a href="https://example.com/%0a">bad</a>'):
            with self.subTest(credit=credit), self.assertRaises(ValueError):
                p.validate_override('123', self.override(credit_html=credit))
        row = p.validate_override('123', self.override(credit_html='Text &lt;safe&gt; &amp; text'))
        self.assertEqual(row['credit_html'], 'Text &lt;safe&gt; &amp; text')

    def test_override_no_credit_does_not_duplicate_body_or_touch_unrelated_schema(self):
        original = ('<div class="post-cover"><img src="https://blogger.googleusercontent.com/img/a.jpg"/>'
                    '<p>Article prose within wrapper.</p></div>'
                    '<p>Article prose after wrapper.</p><img src="https://blogger.googleusercontent.com/img/a.jpg"/>'
                    '<script type="application/ld+json">{"@type":"NewsArticle",'
                    '"image":"https://example.com/unrelated.jpg", "dateModified":"literal"}</script>')
        navy, _ = migrate_cover(original, p.nb.ASSET_BASE + '123.jpg', 'Title')
        html, _, _ = p.restore_content(dict(self.before, content=original), dict(self.after, content=navy),
                                       override=self.override())
        body = original[original.index('<p>'):]
        self.assertTrue(html.endswith(body))
        self.assertEqual(html.count('Article prose within wrapper.'), 1)
        self.assertEqual(html.count('Article prose after wrapper.'), 1)

    def test_override_updates_only_cover_anchor_stale_sources_and_adjacent_credit(self):
        old = first_cover(self.original)['src']
        original = ('<div class="post-cover"><a href="' + old + '"><img src="' + old + '" '
                    'data-src="' + old + '" srcset="' + old + ' 2x" class="kept lazyload"/></a></div>\n'
                    '<p class="image-credit">Credit: previous generic graphic</p>'
                    '<p>Unrelated Credit: previous generic graphic remains literal.</p>'
                    '<a href="' + old + '">Unrelated link</a>')
        navy, _ = migrate_cover(original, p.nb.ASSET_BASE + '123.jpg', 'Title')
        html, _, _ = p.restore_content(dict(self.before, content=original), dict(self.after, content=navy),
                                       override=self.override())
        info = first_cover(html)
        self.assertEqual(info['anchor_href'], self.override()['url'])
        self.assertNotIn('data-src', info['attributes'])
        self.assertNotIn('srcset', info['attributes'])
        self.assertEqual(info['attributes']['class'], 'kept')
        self.assertNotIn('<p class="image-credit">', html)
        self.assertTrue(html.endswith(original[original.index('<p>Unrelated'):]))
        self.assertEqual(html.count('Archive photo: Author'), 1)

    def test_override_policy_blocks_explicit_id_women_and_ambiguity(self):
        cases = [dict(self.before, id='6008205182739872597'),
                 dict(self.before, title='Women football'),
                 dict(self.before, content=self.original + '<p>WSL match</p>'),
                 dict(self.before, url='https://example.com/spurs-match-anyone-win-man-city-boosts')]
        for before in cases:
            with self.subTest(before=before['id']), self.assertRaisesRegex(ValueError, 'policy-no-women'):
                p.restore_content(before, self.after, override=self.override(str(before['id'])))

    def test_override_plan_binds_hash_preserves_backup_and_is_idempotent(self):
        row = self.override()
        html, _, _ = p.restore_content(self.before, self.after, override=row)
        live = dict(self.after, content=html)
        plan = self.plan(live, self.override_file())
        item = plan['items'][0]
        self.assertEqual(item['asset_sha256'], row['asset_sha256'])
        self.assertEqual(item['override']['url'], row['url'])
        self.assertEqual(item['metadata'], p.metadata(self.after))
        self.assertTrue(item['already_restored'])
        self.assertEqual((self.out / 'planned-content/123.html').read_bytes(), html.encode())
        self.assertEqual(p.load(self.out / 'before/all-live-posts.json'), [live])

    def test_override_invalid_document_fails_before_live_read(self):
        path = self.override_file(self.override(asset_sha256='bad'))
        with patch.object(p, 'all_live') as live, self.assertRaises(ValueError):
            p.plan_run(self.source, self.out, overrides=path)
        live.assert_not_called()
        path.write_text('{"123":{},"123":{}}')
        with patch.object(p, 'all_live') as live, self.assertRaisesRegex(ValueError, 'Duplicate override'):
            p.plan_run(self.source, self.out, overrides=path)
        live.assert_not_called()

    def test_override_readiness_sha_mismatch_never_patches_even_if_ready_forged(self):
        self.plan(overrides=self.override_file())
        with patch.object(p, 'check_asset', return_value=dict(status=200, sha256='b' * 64)):
            p.assets_run(self.out)
        readiness = p.load(self.out / 'assets-ready.json')
        self.assertFalse(readiness['items']['123']['ready'])
        self.assertIn('SHA256 mismatch', readiness['items']['123']['reason'])
        p.backup_receipt(self.out, '42')
        for forged in (False, True):
            if forged:
                readiness['items']['123'].update(ready=True, sha256='b' * 64)
                p.dump(self.out / 'assets-ready.json', readiness)
            with patch.object(p, 'api', return_value=self.after) as api:
                p.apply_run(self.out)
            self.assertEqual(api.call_count, 1)
            self.assertEqual(p.nb.journal_rows(self.out)[-1]['status'], 'skipped-asset')

    def test_override_matching_sha_applies_with_fresh_etag_and_is_idempotent(self):
        self.plan(overrides=self.override_file())
        with patch.object(p, 'check_asset', return_value=dict(status=200, sha256='a' * 64)):
            p.assets_run(self.out)
        p.backup_receipt(self.out, '42')
        current = copy.deepcopy(self.after)
        methods = []
        def fake(path, method='GET', data=None, etag='', **kw):
            methods.append(method)
            if method == 'PATCH':
                self.assertEqual(set(data), {'content'})
                self.assertEqual(etag, 'fresh')
                current.update(data)
            return copy.deepcopy(current)
        with patch.object(p, 'api', side_effect=fake):
            p.apply_run(self.out)
            p.apply_run(self.out)
        self.assertEqual(methods, ['GET', 'PATCH', 'GET'])
        self.assertEqual(p.metadata(current), p.metadata(self.after))

    def test_asset_readiness_sorted_with_at_most_four_concurrent_checks(self):
        import threading
        import time
        items = [dict(id=str(i), image_url='https://blogger.googleusercontent.com/' + str(i))
                 for i in (9, 2, 7, 1, 5, 3)]
        p.dump(self.out / 'plan.json', dict(items=items))
        lock = threading.Lock()
        active, maximum = 0, 0
        def fake(url):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.01)
            with lock:
                active -= 1
            return dict(status=200, sha256='a' * 64)
        with patch.object(p, 'check_asset', side_effect=fake):
            p.assets_run(self.out)
        self.assertGreater(maximum, 1)
        self.assertLessEqual(maximum, 4)
        self.assertEqual(list(p.load(self.out / 'assets-ready.json')['items']), ['1', '2', '3', '5', '7', '9'])

    def test_image_retry_is_bounded_and_only_transient(self):
        url = first_cover(self.original)['src']
        result = dict(status=200, sha256='a' * 64)
        errors = [urllib.error.HTTPError(url, 429, 'rate limited', {}, None),
                  urllib.error.URLError(TimeoutError('image timeout')), result]
        with patch.object(p, '_check_asset_once', side_effect=errors) as check, patch.object(p.time, 'sleep') as sleep:
            self.assertEqual(p.check_asset(url), result)
        self.assertEqual(check.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])
        for error, count in ((urllib.error.HTTPError(url, 503, 'busy', {}, None), 3),
                             (urllib.error.HTTPError(url, 404, 'missing', {}, None), 1),
                             (TimeoutError('image timeout'), 3), (ValueError('bad image'), 1)):
            with self.subTest(error=error), patch.object(p, '_check_asset_once', side_effect=error) as check, \
                 patch.object(p.time, 'sleep'), self.assertRaises(type(error)):
                p.check_asset(url)
            self.assertEqual(check.call_count, count)

    def test_workflow_manual_readonly_scopes_and_upload_precedes_apply(self):
        text = (Path(p.__file__).parent / '.github/workflows/photo-first-restore.yml').read_text()
        self.assertIn('workflow_dispatch:', text)
        self.assertNotIn('schedule:', text)
        self.assertIn('contents: read', text)
        self.assertIn('actions: read', text)
        self.assertIn('default: \'1\'', text)
        self.assertLess(text.index('Upload full LIVE backup BEFORE any PATCH'), text.index('Apply at most three'))
        self.assertIn('group: seo-posts', text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertNotIn('API_FOOTBALL_KEY', text)
        self.assertIn('if [[ -f data/photo-first-overrides.json ]]; then', text)
        self.assertIn('args+=(--overrides data/photo-first-overrides.json)', text)
        self.assertLess(text.index('args+=(--candidate-manifest'), text.index('args+=(--overrides'))


if __name__ == '__main__':
    unittest.main()
