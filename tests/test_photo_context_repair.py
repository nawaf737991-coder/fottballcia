import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import photo_context_repair as repair


class CoverRepairTests(unittest.TestCase):
    def setUp(self):
        self.row = {'id': '123', 'url': 'https://www.fottballcia.com/2026/12/article.html',
                    'image_url': repair.BASE + '123.jpg', 'old_image_url': 'https://old.example/photo.jpg',
                    'asset_sha256': 'a' * 64, 'caption_ar': 'صورة أرشيفية للاعب بقميص ناديه',
                    'credit_html': 'الصورة: المصور <a href="https://creativecommons.org/licenses/by/4.0/" rel="license noopener">CC BY 4.0</a>'}
        self.header = '<!-- manual marker --><div class="post-cover" data-ph="1" data-photo-attempts="old" style="display:none"><img src="https://old.example/photo.jpg" alt="Old" srcset="old 2x" width="300" style="border-radius:12px"/>'
        self.credit = '<div style="font-size:12px">صورة توضيحية للموضوع، وليست توثيقًا للحدث الحالي. <a href="https://commons.wikimedia.org/wiki/File:Old.jpg">المصدر القديم</a></div>'
        self.body = '<p>نص المقال الأصلي لا يتغير.</p><iframe src="https://www.youtube.com/embed/EXAMPLE"></iframe><blockquote class="twitter-tweet"><a href="https://x.com/official/status/123">المقطع</a></blockquote><img src="https://other.example/second.jpg">'
        self.schema = '<script type="application/ld+json">{ "@type":"SportsEvent", "name":"المباراة", "image":"https://old.example/photo.jpg", "startDate":"2026-12-02T23:30:00+03:00", "organizer":{"logo":"https://old.example/photo.jpg"}}</script>'
        self.content = self.header + self.credit + '</div>' + self.body + self.schema

    def test_only_cover_credit_and_schema_image_change(self):
        result = repair.rewrite(self.content, self.row)
        self.assertIn(self.body, result)
        self.assertIn('"startDate":"2026-12-02T23:30:00+03:00"', result)
        self.assertIn('"organizer":{"logo":"https://old.example/photo.jpg"}', result)
        self.assertIn('"image":"' + self.row['image_url'] + '"', result)
        self.assertIn('style="display:none"', result)
        self.assertIn('data-ph="1"', result)
        self.assertIn('border-radius:12px', result)
        self.assertNotIn('srcset=', result)
        self.assertNotIn('data-photo-attempts', result)
        self.assertNotIn('المصدر القديم', result)
        self.assertEqual(result.count('class="photo-credit"'), 1)

    def test_idempotent(self):
        result = repair.rewrite(self.content, self.row)
        self.assertEqual(result, repair.rewrite(result, self.row))

    def test_add_credit_to_image_only_wrapper(self):
        result = repair.rewrite(self.header + '</div>' + self.body, self.row)
        self.assertIn('class="photo-credit"', result)
        self.assertIn(self.body, result)

    def test_refuse_article_prose_inside_wrapper(self):
        for prose in ('<p>خبر مهم</p>', '<div>صورة للاعب مع نص <p>خبر</p></div>', '<div>نص عادي</div>'):
            with self.subTest(prose=prose), self.assertRaises(ValueError):
                repair.rewrite(self.header + prose + '</div>' + self.body, self.row)

    def test_refuse_unexpected_cover(self):
        with self.assertRaises(ValueError):
            repair.rewrite(self.content.replace('https://old.example/photo.jpg', 'https://new.example/photo.jpg'), self.row)

    def test_same_image_anchor_updates(self):
        content = self.content.replace('<img ', '<a href="https://old.example/photo.jpg"><img ', 1).replace('/><div style=', '/></a><div style=', 1)
        self.assertIn('<a href="' + self.row['image_url'] + '">', repair.rewrite(content, self.row))

    def test_bad_manifest_rejected(self):
        for key, value in [('image_url', repair.BASE + '124.jpg'), ('caption_ar', '<b>caption</b>'), ('asset_sha256', 'abc'), ('url', 'http://www.fottballcia.com/article.html'), ('credit_html', '<script>bad()</script>')]:
            row = dict(self.row, **{key: value})
            with self.subTest(key=key), self.assertRaises(ValueError):
                repair.validate(row)

    def test_plan_fails_before_api_if_asset_missing(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(repair, 'ready', side_effect=ValueError('missing')), patch.object(repair, 'api') as api:
            with self.assertRaises(ValueError):
                repair.plan({'replacements': [self.row]}, tmp)
            api.assert_not_called()

    def build_plan(self, tmp):
        post = {'id': '123', 'url': self.row['url'], 'title': 'العنوان', 'published': '2026-12-02T23:00:00+03:00', 'labels': ['رياضة'], 'etag': 'current-tag', 'content': self.content}
        with patch.object(repair, 'ready', return_value={'sha256': 'a' * 64}), patch.object(repair, 'api', return_value=post):
            repair.plan({'replacements': [self.row]}, tmp)
        repair.dump(Path(tmp) / 'backup-receipt.json', {'artifact_id': '987', 'plan_sha256': repair.digest((Path(tmp) / 'plan.json').read_bytes())})
        return post

    def test_apply_requires_uploaded_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.build_plan(tmp)
            (Path(tmp) / 'backup-receipt.json').unlink()
            with patch.object(repair, 'api') as api, self.assertRaises(FileNotFoundError):
                repair.apply(tmp)
            api.assert_not_called()

    def test_apply_content_only_no_post_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            post = self.build_plan(tmp)
            state = copy.deepcopy(post)
            calls = []
            def fake(path, method='GET', data=None, etag=''):
                calls.append((method, data, etag))
                if method == 'PATCH':
                    self.assertEqual(set(data), {'content'})
                    self.assertEqual(etag, 'current-tag')
                    state.update(data)
                return copy.deepcopy(state)
            with patch.object(repair, 'ready'), patch.object(repair, 'api', side_effect=fake):
                result = repair.apply(tmp)
                again = repair.apply(tmp)
            self.assertTrue(result['complete'])
            self.assertEqual(again['idempotent'], ['123'])
            self.assertEqual(sum(c[0] == 'PATCH' for c in calls), 1)
            self.assertFalse(any(c[0] == 'POST' for c in calls))
            self.assertEqual(repair.metadata(post), repair.metadata(state))

    def test_concurrent_body_or_metadata_edit_never_patched(self):
        for field, value in [('content', 'edited content'), ('title', 'عنوان جديد')]:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as tmp:
                post = self.build_plan(tmp)
                post[field] = value
                with patch.object(repair, 'ready'), patch.object(repair, 'api', return_value=post) as api:
                    with self.assertRaises(ValueError):
                        repair.apply(tmp)
                    self.assertEqual(len(api.call_args_list), 1)
                    self.assertEqual(api.call_args.args, ('/posts/123',))


if __name__ == '__main__':
    unittest.main()
