import unittest
from unittest.mock import patch
import photo_backfill as p


class PhotoFirstPreservationTests(unittest.TestCase):
    def test_new_and_restored_photo_markers_precede_force_reports(self):
        for quote in ('"', "'"):
            with self.subTest(quote=quote):
                post = {'id': '123', 'title': 'تقرير مباراة', 'labels': ['تقارير المباريات'],
                        'content': '<div class="post-cover" data-cover=' + quote + 'photo-v1' + quote +
                        '><img src="https://nawaf737991-coder.github.io/fottballcia/img/2026/11/existing.jpg"></div>'}
                with patch.object(p, 'all_posts', return_value=iter([post])), \
                     patch.object(p, 'load', return_value={'123': 'photo'}), \
                     patch.object(p, 'save'), patch.object(p, 'FORCE_REPORTS', True), \
                     patch.object(p, 'ask_report') as ask, patch.object(p.sb, 'blogger') as api:
                    p.main()
                    ask.assert_not_called()
                    api.assert_not_called()


if __name__ == '__main__':
    unittest.main()
