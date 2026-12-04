"""Owner-requested result image refresh cannot create articles, videos or X posts."""
import ast
from pathlib import Path
import unittest
from unittest.mock import patch

import previews


class ImagesOnlyModeTests(unittest.TestCase):
    def test_images_only_main_skips_all_other_workers_but_saves_and_renders(self):
        state = {'posts': []}
        with patch.dict('os.environ', {'SOCIAL_IMAGES_ONLY': '1', 'PREVIEWS_ON': '1'}), \
                patch.object(previews, 'DRY', False), \
                patch.object(previews, 'load', return_value=state), \
                patch.object(previews, 'sync_match_pages') as sync, \
                patch.object(previews, 'save') as save, \
                patch.object(previews, 'tweets_page') as page, \
                patch.object(previews, 'update_official', side_effect=AssertionError('no lineup videos')), \
                patch.object(previews, 'run_results', side_effect=AssertionError('no result videos')), \
                patch.object(previews, 'candidates', side_effect=AssertionError('no articles')), \
                patch.object(previews.sb, 'blogger', side_effect=AssertionError('no Blogger')), \
                patch('x_post.tweet', side_effect=AssertionError('no X posting')):
            previews.main()
        sync.assert_called_once_with(state, images_only=True)
        save.assert_called_once_with(state)
        page.assert_called_once_with(state)

    def test_no_new_schedule_and_images_mode_keeps_disabled_publisher_and_lock(self):
        text = (Path(previews.ROOT) / '.github/workflows/previews.yml').read_text()
        self.assertEqual(text.count('cron:'), 1)
        self.assertIn('cron: "47 * * * *"', text)
        self.assertIn("SOCIAL_IMAGES_ONLY: ${{ inputs.images_only || '0' }}", text)
        self.assertIn("SEO_DRAFT: '1'", text)
        self.assertIn("PREVIEWS_ON: '0'", text)
        self.assertIn("MAX_PREVIEWS: '0'", text)
        self.assertIn('group: seo-posts', text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertIn("inputs.images_only != '1'", text)

    def test_cli_blogger_token_is_guarded_out_of_images_only_mode(self):
        tree = ast.parse((Path(previews.ROOT) / 'previews.py').read_text())
        token_guard = next(node for node in ast.walk(tree) if isinstance(node, ast.If)
                           and 'SOCIAL_IMAGES_ONLY' in ast.unparse(node.test)
                           and any(isinstance(call, ast.Call) and ast.unparse(call.func) == 'sb.blogger_token'
                                   for child in node.body for call in ast.walk(child)))
        self.assertIn('!=', ast.unparse(token_guard.test))
        self.assertEqual(len(token_guard.orelse), 0)


if __name__ == '__main__':
    unittest.main()
