"""Pure stdlib regression tests: no network, renderer, API, or publisher imports."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from navy_cover_migrate import (CoverMigrationError, TARGET_BASE, first_cover,
                                migrate_cover)

NEW = TARGET_BASE + "1234567890123456789.jpg"
OLD = "https://example.test/old.jpg"
TITLE = "خبر الكرة & النادي"


def ld(body):
    return '<script type="application/ld+json">' + body + '</script>'


def cover(src=OLD, extra=' alt="قديم"'):
    return '<img src="' + src + '"' + extra + '>'


class InterfaceTests(unittest.TestCase):
    def test_first_cover_contract_and_character_offsets(self):
        prefix = "نص عربي\r\n<!-- <img src='not-real'> -->\n"
        image = '<IMG\n SRC=old.jpg data-cover=legacy width=600 height=400 alt="a&amp;b">'
        info = first_cover(prefix + image + '<img src="later.jpg">')
        self.assertEqual(info["src"], "old.jpg")
        self.assertEqual(info["marker"], "legacy")
        self.assertEqual(info["version"], "legacy")
        self.assertEqual(info["alt"], "a&b")
        self.assertEqual((info["start"], info["end"]), (len(prefix), len(prefix + image)))
        self.assertEqual((info["width"], info["height"]), ("600", "400"))

    def test_first_cover_inherits_post_cover_marker(self):
        html = '<div class="x post-cover y" data-cover="navy-v1"><span>' + cover() + '</span></div>'
        self.assertEqual(first_cover(html)["marker"], "navy-v1")

    def test_absent_image_is_empty_dictionary(self):
        self.assertEqual(first_cover("<p>المحتوى بلا صورة</p>"), {})
        self.assertEqual(first_cover(""), {})

    def test_missing_src_is_supported(self):
        info = first_cover('<img alt="empty">')
        self.assertEqual(info["src"], "")
        result, meta = migrate_cover('<img alt="empty">', NEW, TITLE)
        self.assertEqual(first_cover(result)["src"], NEW)
        self.assertEqual(meta["old_src"], "")

    def test_inputs_must_be_strings(self):
        with self.assertRaises(TypeError):
            first_cover(None)
        with self.assertRaises(TypeError):
            migrate_cover(None, NEW, TITLE)
        with self.assertRaises(TypeError):
            migrate_cover("", NEW, None)

    def test_metadata_is_json_serializable(self):
        result, meta = migrate_cover(cover(), NEW, TITLE)
        self.assertTrue(json.loads(json.dumps(meta))["changed"])
        self.assertEqual(meta["old_src"], OLD)
        self.assertEqual(meta["new_src"], NEW)
        self.assertEqual(meta["action"], "updated")
        self.assertEqual(meta["before"]["src"], OLD)
        self.assertEqual(meta["after"], first_cover(result))
        self.assertEqual((meta["width"], meta["height"]), (1200, 675))


class ImageMigrationTests(unittest.TestCase):
    def test_post_cover_and_every_nonimage_character_preserved(self):
        before = '<!-- header -->\r\n<section dir=rtl><div class="post-cover" style="margin:0 0 16px">'
        image = '<img src="' + OLD + '" alt="لا تبدل العنوان" title="keep" width="640" height="360"/>'
        after = '</div>\n<p  data-x=\'1\'> خبر &amp; نص\t<a href="' + OLD + '">الرابط كما هو</a></p></section>\r\n'
        html = before + image + after
        result, meta = migrate_cover(html, NEW, TITLE)
        expected_before = before.replace('class="post-cover"', 'class="post-cover" data-cover="navy-v1"')
        # Marker is appended to the wrapper start tag, without normalizing its attrs.
        expected_before = before[:-1] + ' data-cover="navy-v1">'
        expected_image = image.replace(OLD, NEW).replace('width="640"', 'width="1200"').replace('height="360"', 'height="675"')
        expected_image = expected_image[:-2] + ' data-cover="navy-v1"/>'
        self.assertEqual(result, expected_before + expected_image + after)
        self.assertTrue(meta["wrapper_updated"])
        self.assertFalse(meta["anchor_updated"])

    def test_later_images_and_their_anchor_are_exactly_unchanged(self):
        rest = '<p>same</p><a href="' + OLD + '"><img src="' + OLD + '" srcset="keep" loading="lazy" /></a>'
        result, _ = migrate_cover(cover() + rest, NEW, TITLE)
        self.assertTrue(result.endswith(rest))
        self.assertEqual(result.count(NEW), 1)

    def test_lazy_and_responsive_attributes_removed_from_first_only(self):
        image = ('<img src="placeholder.gif" srcset="one.jpg 1x, two.jpg 2x" sizes="100vw" '
                 'data-original="' + OLD + '" data-src="' + OLD + '" data-srcset="old" '
                 'data-lazy-src="' + OLD + '" data-lazy-srcset="old" data-sizes="auto" '
                 'data-original-width="500" data-original-height="300" data-ll-status="loaded" '
                 'class="hero lazyload lozad rounded" loading="lazy" data-keep="yes" '
                 'style="width:100%;height:auto;display:none"/>')
        rest = '<img data-src="later.jpg" loading="lazy" class="lazyload">'
        result, meta = migrate_cover(image + rest, NEW, TITLE)
        info = first_cover(result)
        self.assertEqual(info["attributes"]["class"], "hero rounded")
        self.assertEqual(info["attributes"]["data-keep"], "yes")
        self.assertEqual(info["attributes"]["style"], "width:100%;height:auto;display:none")
        for attr in ("srcset", "sizes", "data-original", "data-src", "data-srcset",
                     "data-lazy-src", "data-lazy-srcset", "data-sizes", "loading", "data-ll-status"):
            self.assertNotIn(attr, info["attributes"])
            self.assertIn(attr, meta["removed_attributes"])
        self.assertTrue(result.endswith(rest))

    def test_hidden_matchpage_style_and_markers_preserved(self):
        wrapper = '<div class="post-cover" data-ph="1" data-other="yes" style="margin:0 0 16px;display:none">'
        image = '<img src="' + OLD + '" style="display: none!important;max-width:100%" alt="x">'
        suffix = '</div><div id="mc-root" data-id="123"></div><script src="match.js?v=2"></script>'
        result, _ = migrate_cover(wrapper + image + suffix, NEW, TITLE)
        self.assertIn('data-ph="1" data-other="yes" style="margin:0 0 16px;display:none"', result)
        self.assertIn('style="display: none!important;max-width:100%"', result)
        self.assertTrue(result.endswith(suffix))

    def test_no_image_prepends_escaped_cover_without_touching_original(self):
        original = '\n<!-- keep -->\n<p>no images &amp; text</p>' + ld('{"@type":"NewsArticle","image":"other.jpg"}')
        result, meta = migrate_cover(original, NEW, '"><script>alert(1)</script>&')
        self.assertTrue(result.endswith(original))
        self.assertEqual(meta["action"], "inserted")
        self.assertEqual(meta["jsonld_updates"], 0)
        info = first_cover(result)
        self.assertEqual(info["src"], NEW)
        self.assertEqual(info["alt"], '"><script>alert(1)</script>&')
        self.assertEqual(info["marker"], "navy-v1")
        self.assertIn('&lt;script&gt;', result)
        self.assertEqual(result.count('<script>'), 0)

    def test_all_migration_routes_are_idempotent(self):
        for html in (cover(), "<p>new</p>", '<div class="post-cover">' + cover() + '</div>'):
            with self.subTest(html=html):
                first, _ = migrate_cover(html, NEW, TITLE)
                second, meta = migrate_cover(first, NEW, TITLE)
                self.assertEqual(second, first)
                self.assertFalse(meta["changed"])
                self.assertEqual(meta["action"], "unchanged")

    def test_already_approved_image_is_exactly_unchanged(self):
        html = "<p>before</p><img  SRC='" + NEW + "' data-cover='navy-v1' width='1200' height='675' alt='x' /><p>after</p>"
        result, meta = migrate_cover(html, NEW, TITLE)
        self.assertEqual(result, html)
        self.assertFalse(meta["changed"])

    def test_already_approved_parent_marker_is_exactly_unchanged(self):
        html = ('<div class="post-cover" data-cover="navy-v1" style="display:none">'
                + cover(NEW, ' width="1200" height="675" alt="keep"') + '</div>')
        result, meta = migrate_cover(html, NEW, TITLE)
        self.assertEqual(result, html)
        self.assertFalse(meta["changed"])
        self.assertEqual(first_cover(html)["marker"], "navy-v1")

    def test_existing_wrong_wrapper_marker_is_updated_without_style_change(self):
        html = '<div class="post-cover" data-cover="green-v0" style="display:none">' + cover() + '</div>'
        result, _ = migrate_cover(html, NEW, TITLE)
        self.assertNotIn("green-v0", result)
        self.assertIn('style="display:none"', result)
        self.assertEqual(first_cover(result)["marker"], "navy-v1")

    def test_quote_case_spacing_and_unquoted_attributes_preserved(self):
        html = "<IMG\n SRC = '" + OLD + "' ALT = 'a&amp;b' DATA-X = 'untouched' WIDTH=400 HEIGHT = 200 >TAIL"
        result, _ = migrate_cover(html, NEW, TITLE)
        expected = html.replace(OLD, NEW).replace('WIDTH=400', 'WIDTH="1200"').replace('HEIGHT = 200', 'HEIGHT = "675"')
        expected = expected.replace(' >TAIL', '  data-cover="navy-v1">TAIL')
        self.assertEqual(result, expected)

    def test_duplicate_sources_dimensions_and_markers_are_safely_unified(self):
        html = '<img src="' + OLD + '" SRC="evil.jpg" width=2 WIDTH=3 data-cover=old DATA-COVER=old alt="keep">'
        result, _ = migrate_cover(html, NEW, TITLE)
        self.assertNotIn("evil.jpg", result)
        self.assertEqual(result.lower().count("src="), 1)
        self.assertEqual(result.lower().count("width="), 1)
        self.assertEqual(result.lower().count("data-cover="), 1)
        self.assertEqual(first_cover(result)["src"], NEW)

    def test_boolean_attribute_can_be_replaced(self):
        result, _ = migrate_cover('<img src width height data-cover alt="x">', NEW, TITLE)
        info = first_cover(result)
        self.assertEqual((info["src"], info["width"], info["height"], info["marker"]),
                         (NEW, "1200", "675", "navy-v1"))

    def test_old_team_logo_130px_becomes_responsive_but_stays_hidden(self):
        style = 'width:130px;height:auto;border-radius:12px;display:none'
        html = '<img src="' + OLD + '" width="130" height="130" hidden style="' + style + '">'
        result, meta = migrate_cover(html, NEW, TITLE)
        info = first_cover(result)
        self.assertEqual(info["attributes"]["style"], style.replace('130px', '100%'))
        self.assertIn("hidden", info["attributes"])
        self.assertEqual((info["width"], info["height"]), ("1200", "675"))
        self.assertTrue(meta["style_updated"])
        again, no_op = migrate_cover(result, NEW, TITLE)
        self.assertEqual(again, result)
        self.assertFalse(no_op["style_updated"])

    def test_320_by_180_style_changes_only_dimensions(self):
        style = ' padding: 3px; WIDTH : 320px !important; height:180px ; display: none; color:red '
        expected = style.replace('320px', '100%').replace('180px', 'auto')
        html = '<img src="' + OLD + '" style="' + style + '">'
        result, _ = migrate_cover(html, NEW, TITLE)
        self.assertEqual(first_cover(result)["attributes"]["style"], expected)

    def test_small_max_size_caps_are_lifted_and_dimensions_added(self):
        style = 'max-width:130px;max-height:130px;border:0;display:none'
        html = '<img src="' + OLD + '" style="' + style + '">'
        result, _ = migrate_cover(html, NEW, TITLE)
        expected = 'max-width:100%;max-height:none;border:0;display:none;width:100%;height:auto'
        self.assertEqual(first_cover(result)["attributes"]["style"], expected)
        self.assertEqual(migrate_cover(result, NEW, TITLE)[0], result)

    def test_css_semicolons_in_strings_and_parentheses_are_not_declarations(self):
        style = "width:130px;height:auto;content:';width:130px';background:url(data:a;width:130px);display:none"
        html = '<img src="' + OLD + '" style="' + style + '">'
        result, _ = migrate_cover(html, NEW, TITLE)
        self.assertEqual(first_cover(result)["attributes"]["style"], style.replace('width:130px', 'width:100%', 1))

    def test_fullsize_responsive_and_zero_size_styles_do_not_change(self):
        for style in ('width:100%;height:auto;display:none', 'width:1200px;height:675px',
                      'width:0;height:0;display:none', 'color:red;display:none'):
            with self.subTest(style=style):
                html = '<img src="' + OLD + '" style="' + style + '">'
                result, meta = migrate_cover(html, NEW, TITLE)
                self.assertEqual(first_cover(result)["attributes"]["style"], style)
                self.assertFalse(meta["style_updated"])


class AnchorTests(unittest.TestCase):
    def test_direct_image_anchor_is_updated_but_attrs_are_preserved(self):
        html = '<a target="_blank" href=\'' + OLD + '\' data-x="stay"><span>' + cover() + '</span></a>'
        result, meta = migrate_cover(html, NEW, TITLE)
        self.assertIn('<a target="_blank" href=\'' + NEW + '\' data-x="stay">', result)
        self.assertTrue(meta["anchor_updated"])

    def test_article_link_is_never_changed(self):
        anchor = '<a href="https://www.fottballcia.com/2026/11/article.html" title="keep">'
        result, meta = migrate_cover(anchor + cover() + '</a>', NEW, TITLE)
        self.assertTrue(result.startswith(anchor))
        self.assertFalse(meta["anchor_updated"])

    def test_blogger_separator_fullsize_link_and_thumbnail(self):
        small = 'https://blogger.googleusercontent.com/img/b/R29vZ2xl/ID/s640/cover.jpg'
        large = 'https://blogger.googleusercontent.com/img/b/R29vZ2xl/ID/s1600/cover.jpg'
        html = '<div class="separator" style="clear:both"><a href="' + large + '" imageanchor="1">' + cover(small) + '</a></div>'
        result, meta = migrate_cover(html, NEW, TITLE)
        self.assertEqual(first_cover(result)["anchor_href"], NEW)
        self.assertTrue(meta["anchor_updated"])
        self.assertIn('class="separator" style="clear:both"', result)
        self.assertIn('imageanchor="1"', result)

    def test_blogger_legacy_hosts_and_resize_variants(self):
        for small, large in (
            ('https://1.bp.blogspot.com/-abc/TOKEN/s400/photo.jpg', 'http://2.bp.blogspot.com/-abc/TOKEN/s1600/photo.jpg'),
            ('https://blogger.googleusercontent.com/img/a/ID=w640-h360', 'https://blogger.googleusercontent.com/img/a/ID=s1600'),
            ('https://blogger.googleusercontent.com/img/b/ID/w640-h360-p-k-no-nu/photo.jpg', 'https://blogger.googleusercontent.com/img/b/ID/s0/photo.jpg'),
            ('https://lh3.googleusercontent.com/id=s400', '//lh3.googleusercontent.com/id=w1200-h675'),
            ('https://1.bp.blogspot.com/id/s400/p.jpg?imgmax=400', 'https://1.bp.blogspot.com/id/s1600/p.jpg?imgmax=1600'),
        ):
            with self.subTest(small=small):
                html = '<a href="' + large + '">' + cover(small) + '</a>'
                result, meta = migrate_cover(html, NEW, TITLE)
                self.assertTrue(meta["anchor_updated"])
                self.assertEqual(first_cover(result)["anchor_href"], NEW)

    def test_different_blogger_image_is_not_the_cover(self):
        small = 'https://1.bp.blogspot.com/a/TOKEN/s400/one.jpg'
        large = 'https://1.bp.blogspot.com/a/TOKEN/s1600/two.jpg'
        html = '<a href="' + large + '">' + cover(small) + '</a>'
        result, meta = migrate_cover(html, NEW, TITLE)
        self.assertFalse(meta["anchor_updated"])
        self.assertEqual(first_cover(result)["anchor_href"], large)

    def test_nonblogger_hosts_are_not_heuristically_normalized(self):
        small = 'https://images.example.test/a/s400/cover.jpg'
        large = 'https://images.example.test/a/s1600/cover.jpg'
        html = '<a href="' + large + '">' + cover(small) + '</a>'
        result, meta = migrate_cover(html, NEW, TITLE)
        self.assertFalse(meta["anchor_updated"])
        self.assertEqual(first_cover(result)["anchor_href"], large)

    def test_real_lazy_source_can_match_anchor(self):
        html = '<a href="' + OLD + '"><img src="placeholder.gif" data-original="' + OLD + '"></a>'
        result, meta = migrate_cover(html, NEW, TITLE)
        self.assertTrue(meta["anchor_updated"])
        self.assertEqual(first_cover(result)["anchor_href"], NEW)

    def test_same_tag_can_be_post_cover_wrapper_and_image_anchor(self):
        html = '<a class="post-cover" href="' + OLD + '" style="display:none">' + cover() + '</a>'
        result, meta = migrate_cover(html, NEW, TITLE)
        self.assertTrue(meta["anchor_updated"])
        self.assertTrue(meta["wrapper_updated"])
        self.assertEqual(first_cover(result)["anchor_href"], NEW)
        self.assertEqual(first_cover(result)["marker"], "navy-v1")
        self.assertEqual(migrate_cover(result, NEW, TITLE)[0], result)


class EmbedPreservationTests(unittest.TestCase):
    def test_iframe_twitter_scripts_and_text_are_exact(self):
        suffix = ('\r\n<iframe src="https://video.test/' + OLD + '" title="keep"><img src="iframe.jpg"></iframe>'
                  '<blockquote class="twitter-tweet"><p>' + OLD + '</p><img src="tweet.jpg">'
                  '<a href="https://twitter.com/a/status/123">Tweet &amp; text</a></blockquote>'
                  '<script async src="https://platform.twitter.com/widgets.js" charset="utf-8"></script>'
                  '<script>const x = "<img src=\'fake.jpg\'>"; const old = "' + OLD + '";</script>'
                  '<style>.x:after{content:"<img>"}</style><p>' + OLD + '</p>')
        result, _ = migrate_cover(cover() + suffix, NEW, TITLE)
        self.assertTrue(result.endswith(suffix))

    def test_embedded_or_inert_images_before_real_cover_are_not_selected(self):
        prefix = ('<!-- <img src="comment.jpg"> -->'
                  '<iframe><img src="frame.jpg"></iframe>'
                  '<blockquote class="twitter-tweet"><img src="tweet.jpg"></blockquote>'
                  '<template><img src="template.jpg"></template>'
                  '<textarea><img src="textarea.jpg"></textarea>'
                  '<noscript><img src="noscript.jpg"></noscript>'
                  '<script>"<img src=\'script.jpg\'>"</script>')
        html = prefix + cover()
        self.assertEqual(first_cover(html)["src"], OLD)
        result, _ = migrate_cover(html, NEW, TITLE)
        self.assertTrue(result.startswith(prefix))

    def test_embed_only_content_gets_a_new_cover_without_editing_embed(self):
        original = '<iframe><img src="frame.jpg"></iframe><blockquote class="twitter-tweet"><img src="tweet.jpg"></blockquote>'
        result, meta = migrate_cover(original, NEW, TITLE)
        self.assertTrue(result.endswith(original))
        self.assertEqual(meta["action"], "inserted")


class JsonLDTests(unittest.TestCase):
    def test_only_image_literal_changes_all_other_content_exact(self):
        body = ('{\n "@context" : "https://schema.org", "@type":"NewsArticle",\n'
                ' "headline":"' + OLD + '", "description":"' + OLD + '",\n'
                ' "datePublished" : "2026-01-01T01:02:03+03:00",\n'
                ' "dateModified":"2026-02-02T04:05:06Z", "image" : [ "' + OLD + '" ],\n'
                ' "publisher":{"logo":{"url":"' + OLD + '"}}, "url":"' + OLD + '"\n}')
        original_schema = ld(body)
        html = cover() + '<p>' + OLD + '</p>' + original_schema
        result, meta = migrate_cover(html, NEW, TITLE)
        expected_schema = ld(body.replace('"image" : [ "' + OLD + '" ]', '"image" : [ "' + NEW + '" ]'))
        self.assertTrue(result.endswith('<p>' + OLD + '</p>' + expected_schema))
        self.assertEqual(meta["jsonld_updates"], 1)
        self.assertEqual(meta["warnings"], [])

    def test_graph_sportsevent_imageobject_only_matching_urls(self):
        obj = {
            "@context": "https://schema.org", "@graph": [
                {"@type": ["Thing", "SportsEvent"], "image": [
                    {"@type": "ImageObject", "url": OLD, "contentUrl": OLD,
                     "@id": OLD, "caption": OLD, "description": OLD, "logo": {"url": OLD}},
                    "https://example.test/second.jpg"], "startDate": "2026-01-01T20:00:00Z",
                 "logo": {"@type": "SportsEvent", "image": OLD}},
                {"@type": "NewsArticle", "image": OLD, "headline": "keep"},
                {"@type": "Organization", "image": OLD, "logo": OLD},
            ],
        }
        body = json.dumps(obj, ensure_ascii=False, indent=3)
        result, meta = migrate_cover(cover() + ld(body), NEW, TITLE)
        parsed = json.loads(result.split('application/ld+json">', 1)[1].split('</script>', 1)[0])
        event, news, org = parsed["@graph"]
        image = event["image"][0]
        for key in ("url", "contentUrl", "@id"):
            self.assertEqual(image[key], NEW)
        self.assertEqual(image["caption"], OLD)
        self.assertEqual(image["description"], OLD)
        self.assertEqual(image["logo"]["url"], OLD)
        self.assertEqual(event["image"][1], 'https://example.test/second.jpg')
        self.assertEqual(event["logo"]["image"], OLD)
        self.assertEqual(event["startDate"], obj["@graph"][0]["startDate"])
        self.assertEqual(news["image"], NEW)
        self.assertEqual(org, obj["@graph"][2])
        self.assertEqual(meta["jsonld_updates"], 4)

    def test_escaped_slashes_and_unicode_literals_keep_unrelated_bytes(self):
        escaped = OLD.replace('/', '\\/')
        body = '{ "@type":"NewsArticle", "image":"' + escaped + '", "headline":"\\u062e\\u0628\\u0631", "description":"brace } quote \\\"", "dateModified":"unchanged" }'
        result, meta = migrate_cover(cover() + ld(body), NEW, TITLE)
        self.assertTrue(result.endswith(ld(body.replace('"image":"' + escaped + '"', '"image":' + json.dumps(NEW)))))
        self.assertEqual(meta["jsonld_updates"], 1)

    def test_blogger_fullsize_jsonld_matches_thumbnail(self):
        thumb = 'https://blogger.googleusercontent.com/img/b/ID/s640/x.jpg'
        full = 'https://blogger.googleusercontent.com/img/b/ID/s1600/x.jpg'
        schema = ld('{"@type":"SportsEvent", "image":"' + full + '", "description":"' + full + '"}')
        result, meta = migrate_cover(cover(thumb) + schema, NEW, TITLE)
        self.assertTrue(result.endswith(schema.replace('"image":"' + full + '"', '"image":"' + NEW + '"')))
        self.assertEqual(meta["jsonld_updates"], 1)

    def test_other_image_urls_and_other_schema_types_are_unchanged(self):
        for body in (
            '{"@type":"NewsArticle","image":"https://example.test/other.jpg"}',
            '{"@type":"Organization","image":"' + OLD + '"}',
            '{"image":"' + OLD + '"}',
            '{"@type":"NotNewsArticle","image":"' + OLD + '"}',
        ):
            with self.subTest(body=body):
                schema = ld(body)
                result, meta = migrate_cover(cover() + schema, NEW, TITLE)
                self.assertTrue(result.endswith(schema))
                self.assertEqual(meta["jsonld_updates"], 0)

    def test_invalid_json_duplicate_keys_and_nonstandard_json_are_preserved(self):
        for body in (
            '{"@type":"NewsArticle", "image":"' + OLD + '",}',
            '{"@type":"NewsArticle", "image":"' + OLD + '", "image":"other.jpg"}',
            '{"@type":"NewsArticle", "image":"' + OLD + '", "bad":NaN}',
            '{"@type":"NewsArticle", "image":"' + OLD + '"} trailing',
        ):
            with self.subTest(body=body):
                schema = ld(body)
                result, meta = migrate_cover(cover() + schema, NEW, TITLE)
                self.assertTrue(result.endswith(schema))
                self.assertEqual(meta["jsonld_updates"], 0)
                self.assertEqual(len(meta["warnings"]), 1)

    def test_multiple_scripts_and_mime_case_with_whitespace(self):
        first = '<SCRIPT data-keep="x" TYPE=" Application/LD+JSON; charset=utf-8 ">\n{"@type":"NewsArticle","image":"' + OLD + '"}\n</SCRIPT>'
        second = ld('[{"@type":"https://schema.org/SportsEvent","image":["' + OLD + '"]}]')
        plain = '<script type="application/json">{"@type":"NewsArticle","image":"' + OLD + '"}</script>'
        result, meta = migrate_cover(cover() + first + second + plain, NEW, TITLE)
        self.assertTrue(result.endswith(first.replace(OLD, NEW) + second.replace(OLD, NEW) + plain))
        self.assertEqual(meta["jsonld_updates"], 2)
        again, no_op = migrate_cover(result, NEW, TITLE)
        self.assertEqual(again, result)
        self.assertEqual(no_op["jsonld_updates"], 0)

    def test_jsonld_inside_protected_embed_is_not_modified(self):
        embedded = '<blockquote class="twitter-tweet">' + ld('{"@type":"NewsArticle","image":"' + OLD + '"}') + '</blockquote>'
        result, meta = migrate_cover(cover() + embedded, NEW, TITLE)
        self.assertTrue(result.endswith(embedded))
        self.assertEqual(meta["jsonld_updates"], 0)


class URLSafetyTests(unittest.TestCase):
    def test_malicious_and_unapproved_urls_are_rejected(self):
        bad = (
            'javascript:alert(1)', 'data:image/jpeg;base64,AAA', 'http:' + NEW[6:],
            '//nawaf737991-coder.github.io/fottballcia/img/navy-backfill-v1/123.jpg',
            NEW.replace('nawaf737991-coder.github.io', 'evil.github.io'),
            NEW.replace('.github.io', '.github.io.evil.test'),
            NEW.replace('.github.io', '.github.io:443'),
            NEW.replace('https://', 'https://evil@'),
            NEW.replace('/fottballcia/', '/other/'),
            NEW.replace('/navy-backfill-v1/', '/navy-v1/'),
            NEW.replace('1234567890123456789.jpg', '../123.jpg'),
            NEW.replace('1234567890123456789.jpg', '%31%32%33.jpg'),
            NEW.replace('1234567890123456789.jpg', 'abc.jpg'),
            NEW.replace('.jpg', '.png'), NEW + '#fragment', NEW + '" onerror="alert(1)',
            NEW + '?x=\r\nHost:evil', NEW + '?x=<script>', NEW + '?x=bad%xx',
            ' ' + NEW, NEW + '\x00', None,
        )
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(CoverMigrationError):
                    migrate_cover(cover(), url, TITLE)

    def test_safe_query_is_retained_and_html_escaped(self):
        url = NEW + '?v=1&token=a%2Fb'
        result, _ = migrate_cover(cover(), url, TITLE)
        self.assertEqual(first_cover(result)["src"], url)
        self.assertIn('?v=1&amp;token=a%2Fb', result)
        again, meta = migrate_cover(result, url, TITLE)
        self.assertEqual(again, result)
        self.assertFalse(meta["changed"])


if __name__ == '__main__':
    unittest.main()
