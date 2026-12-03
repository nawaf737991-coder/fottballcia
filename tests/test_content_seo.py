"""Offline tests: no network, migrations, provider calls or publication."""
import contextlib
import io
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import content_seo as cs
import seo_poster as sp


def ld(node, **attrs):
    extra = "".join(f' {key}="{value}"' for key, value in attrs.items())
    return '<script type="application/ld+json"' + extra + '>' + json.dumps(node, ensure_ascii=False) + '</script>'


def schemas(content):
    return [json.loads(value) for value in re.findall(r'<script\b[^>]*>(.*?)</script>', content, re.S)]


class TitleTests(unittest.TestCase):
    def prepare(self, title):
        return cs.prepare_content(title, '<p>فاز الهلال على النصر في المباراة.</p>')[0]

    def test_short_title_is_not_rewritten_and_space_is_normalized(self):
        self.assertEqual(self.prepare('  تقارير:  كريستيانو رونالدو\nيبحث مستقبله مع النصر  '),
                         'تقارير: كريستيانو رونالدو يبحث مستقبله مع النصر')

    def test_title_limit_counts_unicode_codepoints_not_encoded_bytes(self):
        title = 'الهلال ' * 7 + 'يواصل العمل'
        self.assertLessEqual(len(title), 60)
        self.assertGreater(len(title.encode('utf-8')), 60)
        self.assertEqual(self.prepare(title), title)
        self.assertEqual(self.prepare('م' * 60), 'م' * 60)
        with self.assertRaises(ValueError):
            self.prepare('م' * 61)

    def test_removes_only_anchored_marketing_whole_phrases(self):
        factual = 'كريستيانو رونالدو يناقش مستقبله مع النصر السعودي'
        self.assertEqual(self.prepare('عاجل: ' + factual + ' | عالم المستديرة'), factual)
        self.assertEqual(self.prepare(factual + ' - التفاصيل كاملة'), factual)
        self.assertEqual(self.prepare('شاهد: ' + factual + ' | Footballcia'), factual)

    def test_real_names_qualifiers_negation_and_facts_never_dropped_to_fit(self):
        titles = [
            'تقارير: كريستيانو رونالدو لا يوافق على الانتقال من النصر إلى مانشستر يونايتد',
            'مانشستر يونايتد وبوروسيا مونشنغلادباخ يبحثان مستقبل اللاعب كريستيانو رونالدو',
            'مانشستر يونايتد يؤكد أن كريستيانو رونالدو لم يوقع العقد الجديد حتى الآن',
            'تحديثات مستقلة حول محمد صلاح وكريستيانو رونالدو ومانشستر يونايتد وليفربول',
        ]
        for title in titles:
            with self.subTest(title=title), self.assertRaisesRegex(ValueError, '60 Unicode'):
                self.prepare(title)

    def test_removing_promotion_is_not_permission_to_cut_remaining_names(self):
        title = 'عاجل: ' + 'كريستيانو رونالدو يناقش مع مانشستر يونايتد وبوروسيا مونشنغلادباخ مستقبل العقد' + ' | عالم المستديرة'
        with self.assertRaises(ValueError):
            self.prepare(title)

    def test_empty_and_nonstring_titles_rejected(self):
        for title in ('', '  ', None, 123):
            with self.subTest(title=title), self.assertRaises(ValueError):
                self.prepare(title)

    def test_no_global_legacy_keyword_bans_added_here(self):
        self.assertEqual(self.prepare('موعد مباراة الهلال والنصر'), 'موعد مباراة الهلال والنصر')
        self.assertEqual(self.prepare('تقارير: رونالدو لا ينتقل إلى الهلال'), 'تقارير: رونالدو لا ينتقل إلى الهلال')


class DescriptionTests(unittest.TestCase):
    title = 'الهلال يستعد للمباراة'

    def test_explicit_description_has_precedence_and_normalizes_whitespace(self):
        body = '<p>مقدمة المقال الحقيقية.</p>' + ld({'@type': 'NewsArticle', 'headline': self.title, 'description': 'وصف قديم'})
        title, content, desc = cs.prepare_content(self.title, body, '  أعد الهلال\n تدريباته  استعدادًا للمباراة. ')
        self.assertEqual(desc, 'أعد الهلال تدريباته استعدادًا للمباراة.')
        self.assertEqual(schemas(content)[0]['description'], desc)
        self.assertIn('<p>مقدمة المقال الحقيقية.</p>', content)
        self.assertEqual(content.count('<p>'), 1)
        self.assertEqual(title, self.title)

    def test_existing_identifiable_article_description_precedes_intro(self):
        body = '<p>مقدمة صحيحة.</p>' + ld({'@type': 'NewsArticle', 'headline': self.title, 'description': 'وصف المقال الموجود'})
        self.assertEqual(cs.prepare_content(self.title, body)[2], 'وصف المقال الموجود')

    def test_uses_real_intro_not_cover_caption_byline_source_or_read_more(self):
        body = ('<div class="post-cover"><p>صورة توضيحية للاعب.</p></div>'
                '<figure><p>Image caption</p></figure><p><small>المصدر: موقع المصدر</small></p>'
                '<p>بقلم: فريق التحرير</p><p><a href="/p/match.html">اقرأ المزيد</a></p>'
                '<p><strong>واصل الهلال تدريباته</strong> استعدادًا للمباراة المقبلة.</p>'
                '<p>تفاصيل لاحقة.</p>')
        _, content, desc = cs.prepare_content(self.title, body)
        self.assertEqual(desc, 'واصل الهلال تدريباته استعدادًا للمباراة المقبلة.')
        self.assertEqual(content.count('واصل الهلال تدريباته'), 1)
        self.assertNotIn('<meta', content)
        self.assertNotIn('fc-search-summary', content)
        self.assertNotIn('fc-description', content)

    def test_explicit_intro_class_is_preferred_over_generic_paragraph(self):
        body = '<p>معلومات عامة.</p><p class="intro">الهلال يعود إلى التدريبات.</p>'
        self.assertEqual(cs.prepare_content(self.title, body)[2], 'الهلال يعود إلى التدريبات.')

    def test_whole_word_155_limit_does_not_invent_claim_or_ellipsis(self):
        intro = 'واصل الهلال تدريباته استعدادًا للمباراة المقبلة. ' * 8
        _, _, desc = cs.prepare_content(self.title, '<p>' + intro + '</p>')
        self.assertLessEqual(len(desc), 155)
        self.assertTrue(intro.startswith(desc + ' '))
        self.assertNotIn('…', desc)
        self.assertNotIn('...', desc)
        self.assertEqual(desc.split(), intro.split()[:len(desc.split())])

    def test_exact_155_boundary(self):
        desc = 'أ' * 150 + ' خبر'
        self.assertEqual(len(desc), 154)
        self.assertEqual(cs.prepare_content(self.title, '', desc)[2], desc)
        exact = 'أ' * 151 + ' خبر'
        self.assertEqual(len(exact), 155)
        self.assertEqual(cs.prepare_content(self.title, '', exact)[2], exact)

    def test_blank_description_falls_back_but_never_fabricates_missing_intro(self):
        self.assertEqual(cs.prepare_content(self.title, '<p>الهلال يواصل العمل.</p>', ' ')[2], 'الهلال يواصل العمل.')
        self.assertEqual(cs.prepare_content(self.title, '<h2>المباراة</h2>')[2], '')
        for desc in (False, 123, {}):
            with self.subTest(desc=desc), self.assertRaises(ValueError):
                cs.prepare_content(self.title, '', desc)

    def test_unbreakable_overlong_description_fails_without_cutting_word(self):
        with self.assertRaises(ValueError):
            cs.prepare_content(self.title, '', 'أ' * 156)

    def test_description_entities_are_real_unicode_and_json_is_script_safe(self):
        node = {'@type': 'Article', 'headline': self.title}
        desc = 'خبر الهلال &amp; النصر </script><script>bad</script>'
        _, content, actual = cs.prepare_content(self.title, ld(node), desc)
        self.assertEqual(actual, 'خبر الهلال & النصر </script><script>bad</script>')
        self.assertEqual(content.count('</script>'), 1)
        self.assertEqual(schemas(content)[0]['description'], actual)


class MetadataTests(unittest.TestCase):
    title = 'رونالدو يناقش مستقبله'

    def test_only_current_article_description_changed_and_sports_event_untouched(self):
        event = {'@type': 'SportsEvent', 'name': 'الهلال والنصر', 'description': 'وصف الحدث الأصلي', 'startDate': '2026-12-02T20:00:00+03:00'}
        article = {'@context': 'https://schema.org', '@type': 'NewsArticle', 'headline': self.title,
                   'description': 'قديم', 'dateModified': '2026-12-01', 'image': ['https://example.invalid/photo.jpg']}
        body = '<p>ناقش رونالدو مستقبله مع فريقه.</p>' + ld(event) + ld(article, id='article-schema')
        _, content, desc = cs.prepare_content(self.title, body, 'وصف المقال الجديد')
        expected = dict(article, description=desc)
        self.assertEqual(schemas(content), [event, expected])
        self.assertIn(ld(event), content)
        self.assertEqual(content.count('SportsEvent'), 1)
        self.assertNotIn('<meta', content)
        self.assertNotIn('searchDescription', content)
        self.assertNotIn('customMetaData', content)

    def test_no_schema_or_summary_paragraph_created_for_plain_html(self):
        body = '<p>رونالدو يناقش مستقبله.</p><!-- existing marker -->'
        self.assertEqual(cs.prepare_content(self.title, body), (self.title, body, 'رونالدو يناقش مستقبله.'))
        self.assertFalse(cs.NATIVE_SEARCH_DESCRIPTION_SUPPORTED)
        self.assertIn('no native searchDescription', cs.NATIVE_SEARCH_DESCRIPTION_LIMITATION)

    def test_types_arrays_graph_and_main_article_selected_without_nested_related_edits(self):
        related = {'@type': 'NewsArticle', 'headline': 'خبر آخر', 'description': 'لا تغيرني'}
        article = {'@type': ['Thing', 'https://schema.org/NewsArticle'], 'headline': self.title,
                   'description': 'قديم', 'hasPart': related}
        graph = {'@context': 'https://schema.org', '@graph': [related.copy(), article]}
        _, content, desc = cs.prepare_content(self.title, ld(graph), 'وصف جديد')
        actual = schemas(content)[0]
        self.assertEqual(actual['@graph'][0], related)
        self.assertEqual(actual['@graph'][1]['hasPart'], related)
        self.assertEqual(actual['@graph'][1]['description'], desc)

    def test_different_or_ambiguous_article_nodes_unchanged(self):
        for nodes in (
            [{'@type': 'Article', 'headline': 'ليس هذا المقال', 'description': 'لا تغيرني'}],
            [{'@type': 'Article', 'description': 'وصف أول'}, {'@type': 'Article', 'description': 'وصف ثان'}],
            [{'@type': 'Article', 'headline': self.title}, {'@type': 'Article', 'headline': self.title}],
        ):
            body = '<p>مقدمة حقيقية.</p>' + ld(nodes)
            with self.subTest(nodes=nodes):
                self.assertEqual(cs.prepare_content(self.title, body)[1], body)
                self.assertEqual(cs.prepare_content(self.title, body)[2], 'مقدمة حقيقية.')

    def test_headline_not_changed_when_marketing_title_cleaned(self):
        original = self.title + ' | عالم المستديرة'
        _, content, _ = cs.prepare_content(original, ld({'@type': 'NewsArticle', 'headline': original}), 'وصف صحيح')
        self.assertEqual(schemas(content)[0]['headline'], original)

    def test_malformed_json_and_nonarticle_schemas_preserved_verbatim(self):
        body = ('<p>مقدمة صحيحة.</p><script type="application/ld+json">{not json}</script>'
                + ld({'@type': 'SportsEvent', 'description': 'وصف الحدث'})
                + '<script>const href="http://www.fottballcia.com/p/old.html";</script>')
        self.assertEqual(cs.prepare_content(self.title, body)[1], body)

    def test_preparation_is_idempotent(self):
        body = '<p>رونالدو يناقش مستقبله.</p><a href="/p/news.html">أخبار</a>' + ld({'@type': 'Article', 'headline': self.title})
        first = cs.prepare_content(self.title, body)
        self.assertEqual(cs.prepare_content(first[0], first[1], first[2]), first)


class InternalHttpsTests(unittest.TestCase):
    def prepare(self, body):
        return cs.prepare_content('الهلال يستعد للمباراة', body)[1]

    def test_all_url_attribute_styles_and_owned_hosts(self):
        body = ('<a HREF = \'http://www.fottballcia.com/2026/12/a.html?x=1&amp;y=2#goal\'>خبر</a>\n'
                '<a href="//fottballcia.com/p/match.html">مباراة</a>'
                '<img src=/img/photo.jpg data-src="//www.fottballcia.com/img/lazy.jpg">'
                '<form action="http://fottballcia.com/search"><button formaction="/search?q=x">بحث</button></form>'
                '<video poster="/img/poster.jpg"><source src="http://www.fottballcia.com/video.mp4"></video>'
                '<blockquote cite="/news"><object data="/file"></object></blockquote>'
                '<a data-target-url="http://www.fottballcia.com/p/a.html">خبر</a>')
        content = self.prepare(body)
        self.assertNotIn('http://', content)
        self.assertNotIn('"//', content)
        self.assertIn("HREF = 'https://www.fottballcia.com/2026/12/a.html?x=1&amp;y=2#goal'", content)
        self.assertIn('src=https://www.fottballcia.com/img/photo.jpg', content)
        self.assertIn('formaction="https://www.fottballcia.com/search?q=x"', content)
        self.assertIn('data-target-url="https://www.fottballcia.com/p/a.html"', content)

    def test_srcset_ping_and_inline_css_keep_descriptors_and_external_urls(self):
        body = ('<img srcset="/a.jpg 1x, http://fottballcia.com/b.jpg 2x, https://cdn.invalid/c.jpg 3x" '
                'style="background-image:url(\'/img/bg.jpg\');color:#fff">'
                '<a ping="/ping http://www.fottballcia.com/ping2 https://tracker.invalid/ping">خبر</a>')
        content = self.prepare(body)
        self.assertIn('https://www.fottballcia.com/a.jpg 1x, https://www.fottballcia.com/b.jpg 2x, https://cdn.invalid/c.jpg 3x', content)
        self.assertIn("url('https://www.fottballcia.com/img/bg.jpg')", content)
        self.assertIn('https://www.fottballcia.com/ping https://www.fottballcia.com/ping2 https://tracker.invalid/ping', content)

    def test_external_fragment_text_scripts_comments_and_nonurl_attrs_unchanged(self):
        body = ('<p>http://www.fottballcia.com/old is a quoted source URL.</p>'
                '<a href="http://www.fottballcia.com.evil.invalid/a" title="/not-a-link">خبر</a>'
                '<img src="//external.invalid/a.jpg"><a href="#goal">هدف</a>'
                '<a href="mailto:editor@example.invalid">البريد</a>'
                '<a href="?q=x">بحث</a><a href="relative.html">نسبي</a>'
                '<script>var x="http://www.fottballcia.com/a";</script>'
                '<!-- <a href="http://www.fottballcia.com/a">old</a> -->')
        self.assertEqual(self.prepare(body), body)

    def test_path_query_and_fragment_are_not_rewritten_or_urlencoded(self):
        body = '<a href="HTTP://WWW.FOTTBALLCIA.COM/2026/12/a%20b.html?q=%D8%A7&amp;page=2#نهاية">خبر</a>'
        self.assertIn('https://www.fottballcia.com/2026/12/a%20b.html?q=%D8%A7&amp;page=2#نهاية', self.prepare(body))

    def test_owned_urls_with_credentials_fail_closed(self):
        with self.assertRaises(ValueError):
            self.prepare('<a href="http://user:secret@www.fottballcia.com/a">خبر</a>')


class GulfPriorityTests(unittest.TestCase):
    def test_focus_priority_is_deterministic_and_stable(self):
        items = [
            {'title': 'أخبار أوروبية'}, {'title': 'صفقة جديدة'},
            {'title': 'رونالدو يتحدث'}, {'title': 'كأس آسيا للمنتخبات'},
            {'title': 'الدوري السعودي للمحترفين'}, {'title': 'خبر آخر من الدوري السعودي'},
        ]
        self.assertEqual([cs.gulf_priority(item) for item in items], [4, 3, 2, 1, 0, 0])
        ordered = sorted(items, key=cs.gulf_priority)
        self.assertEqual(ordered, [items[4], items[5], items[3], items[2], items[1], items[0]])
        self.assertEqual(ordered, sorted(items, key=cs.gulf_priority))

    def test_accepts_known_shapes_english_and_no_substring_false_positive(self):
        self.assertEqual(cs.gulf_priority({'competition': {'name': 'Saudi Pro League'}}), 0)
        self.assertEqual(cs.gulf_priority({'tags': ['AFC Asian Cup']}), 1)
        self.assertEqual(cs.gulf_priority((3, 'https://saudi.example.invalid', 'id', 'Ronaldo discusses future', 'News')), 2)
        self.assertEqual(cs.gulf_priority({'category': 'transfer'}), 3)
        self.assertEqual(cs.gulf_priority('unrelated transfersomething'), 4)
        self.assertEqual(cs.gulf_priority(None), 4)


class NewPublisherIntegrationTests(unittest.TestCase):
    def test_new_post_prepared_before_provider_and_cache_preserves_post(self):
        post = {'id': 'new-only', 'url': 'https://www.fottballcia.com/2026/12/new.html'}
        with patch.object(sp, 'DRY', False), patch.object(sp.sb, 'publish', return_value=post) as publish, \
                patch.object(sp.sb, 'blogger', return_value=post) as api, patch.dict(sp._last, {'unrelated': 'keep'}, clear=True):
            result = sp.publish('عاجل: الهلال يستعد للمباراة', '<p>واصل الهلال العمل.</p><a href="/p/match.html">مباراة</a>', ['الهلال'], draft=True)
            self.assertIsNone(result)
            self.assertEqual(sp._last['description'], 'واصل الهلال العمل.')
            self.assertFalse(sp._last['native_search_description_supported'])
            self.assertIs(sp._last['post'], post)
            self.assertEqual(sp._last['unrelated'], 'keep')
        publish.assert_not_called()
        api.assert_called_once_with('/posts/', 'POST', {'title': 'الهلال يستعد للمباراة', 'content': '<p>واصل الهلال العمل.</p><a href="https://www.fottballcia.com/p/match.html">مباراة</a>', 'labels': ['الهلال'], 'status': 'DRAFT'}, isDraft='true', article_kind='standard')

    def test_dry_run_is_prepared_and_never_changes_last_post_or_publishes(self):
        out = io.StringIO()
        with patch.object(sp, 'DRY', True), patch.object(sp.sb, 'publish') as publish, \
                patch.object(sp.sb, 'blogger') as api, patch.dict(sp._last, {'post': {'id': 'old-cache-only'}}, clear=True), \
                contextlib.redirect_stdout(out):
            sp.publish('الهلال يستعد للمباراة | عالم المستديرة', '<p>واصل الهلال العمل.</p><a href="http://fottballcia.com/p/a.html">خبر</a>', [], description=' وصف يدوي ')
            self.assertEqual(sp._last['description'], 'وصف يدوي')
            self.assertEqual(sp._last['post'], {'id': 'old-cache-only'})
        self.assertIn('https://www.fottballcia.com/p/a.html', out.getvalue())
        self.assertNotIn('| عالم المستديرة', out.getvalue())
        publish.assert_not_called()
        api.assert_not_called()

    def test_long_unsafe_title_and_long_permalink_title_rejected_even_in_dry_run(self):
        for title, slug in [('كلمة ' * 20, ''), ('الهلال يستعد للمباراة', 'longslug ' * 10)]:
            with self.subTest(title=title, slug=slug), patch.object(sp, 'DRY', True), \
                    patch.object(sp.sb, 'publish') as publish, patch.object(sp.sb, 'blogger') as api, \
                    self.assertRaises(ValueError):
                sp.publish(title, '<p>مقدمة صحيحة.</p>', [], slug=slug)
            publish.assert_not_called()
            api.assert_not_called()

    def test_permalink_hint_keeps_final_arabic_title_and_never_patches_or_reverts(self):
        post = {'id': 'created-now', 'url': 'https://www.fottballcia.com/2026/12/club.html'}
        for draft in (True, False):
            with self.subTest(draft=draft), patch.object(sp, 'DRY', False), \
                    patch.object(sp.sb, 'publish', return_value=post) as publish, \
                    patch.object(sp.sb, 'blogger', return_value=post) as api, patch.dict(sp._last, {}, clear=True):
                sp.publish('الهلال يستعد للمباراة', '<p>واصل الهلال العمل.</p>', ['الهلال'], slug='al hilal prepares', draft=draft)
            publish.assert_not_called()
            api.assert_called_once_with('/posts/', 'POST', {'title': 'الهلال يستعد للمباراة', 'content': '<p>واصل الهلال العمل.</p>', 'labels': ['الهلال'], 'status': 'DRAFT'}, isDraft='true', article_kind='standard')
            self.assertNotIn('customMetaData', repr(api.call_args_list))
            self.assertNotIn('searchDescription', repr(api.call_args_list))

    def test_default_draft_is_unchanged(self):
        with patch.object(sp, 'DRY', False), patch.object(sp, 'DRAFT', True), \
                patch.object(sp.sb, 'publish', return_value={'id': 'new', 'url': 'https://example.invalid/new'}) as publish, \
                patch.object(sp.sb, 'blogger') as api, patch.dict(sp._last, {}, clear=True):
            sp.publish('الهلال يستعد للمباراة', '<p>واصل الهلال العمل.</p>', [])
        publish.assert_not_called()
        self.assertEqual(api.call_args.args[2]['status'], 'DRAFT')
        self.assertEqual(api.call_args.kwargs, {'isDraft': 'true', 'article_kind': 'standard'})


if __name__ == '__main__':
    unittest.main()
